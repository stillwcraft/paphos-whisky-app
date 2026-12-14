import hashlib
import hmac
import json
import logging
import os
import threading
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import parse_qsl

import requests
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from security import install_security, rate_limit
from sqlalchemy import case, func, inspect, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from pydantic import BaseModel, Field, field_validator, model_validator

import models
from card_generator import CardGenerationError, ReviewCardData, render_review_card
from database import engine, get_db
from routers.infographics import admin_router as infographics_admin_router
from routers.infographics import distillery_router as distillery_infographics_router
from routers.infographics import router as infographics_router
from schemas.article import ArticleBase, ArticleCreate, ArticleResponse, ArticleUpdate, InteractiveSlide
from presentation import create_presentation_router

# Автоматически создаем таблицы в Supabase при старте, если их еще нет
models.Base.metadata.create_all(bind=engine)


BottleLabel = Literal["bottle", "samples", "event"]
ArticleLanguage = Literal["ru", "en", "uk"]
CardLanguage = Literal["en", "ru", "uk"]
I18nString = Dict[str, str]
TELEGRAM_INIT_DATA_DEFAULT_MAX_AGE = timedelta(hours=6)
TELEGRAM_INIT_DATA_MIN_MAX_AGE = timedelta(minutes=5)
TELEGRAM_INIT_DATA_LIMIT_MAX_AGE = timedelta(days=7)
TELEGRAM_INIT_DATA_FUTURE_SKEW = timedelta(minutes=5)


def telegram_init_data_max_age() -> timedelta:
    """How long a signed initData stays valid; a stolen token is only useful for this long.

    Telegram does not refresh initData while the app is open, so a member who keeps it open longer
    has to reopen it. TELEGRAM_INIT_DATA_MAX_AGE_SECONDS tunes this (5 minutes to 7 days).
    """
    try:
        configured = timedelta(seconds=int(os.getenv("TELEGRAM_INIT_DATA_MAX_AGE_SECONDS", "")))
    except ValueError:
        return TELEGRAM_INIT_DATA_DEFAULT_MAX_AGE
    return min(max(configured, TELEGRAM_INIT_DATA_MIN_MAX_AGE), TELEGRAM_INIT_DATA_LIMIT_MAX_AGE)


def get_table_columns(bind, table_name: str) -> dict[str, dict]:
    return {
        column["name"]: column for column in inspect(bind).get_columns(table_name)
    }


def rebuild_sqlite_bottles_table(
    connection,
    bottle_columns: dict[str, dict],
    *,
    cast_age_to_text: bool,
) -> None:
    legacy_table_name = "bottles_legacy_schema"
    bottle_indexes = inspect(connection).get_indexes("bottles")

    connection.execute(text(f"ALTER TABLE bottles RENAME TO {legacy_table_name}"))
    for index in bottle_indexes:
        index_name = index.get("name")
        if index_name:
            connection.execute(text(f"DROP INDEX IF EXISTS {index_name}"))

    models.Bottle.__table__.create(bind=connection)

    insert_columns = []
    select_columns = []
    for column in models.Bottle.__table__.columns:
        insert_columns.append(column.name)
        if column.name == "label":
            if column.name in bottle_columns:
                select_columns.append("COALESCE(label, 'bottle') AS label")
            else:
                select_columns.append("'bottle' AS label")
        elif column.name == "age" and cast_age_to_text and column.name in bottle_columns:
            select_columns.append("CAST(age AS TEXT) AS age")
        elif column.name in bottle_columns:
            select_columns.append(column.name)
        elif column.name in {"favorites_count", "tried_count"}:
            select_columns.append(f"0 AS {column.name}")
        else:
            select_columns.append(f"NULL AS {column.name}")

    connection.execute(
        text(
            f"""
            INSERT INTO bottles ({", ".join(insert_columns)})
            SELECT {", ".join(select_columns)}
            FROM {legacy_table_name}
            """
        )
    )
    connection.execute(text(f"DROP TABLE {legacy_table_name}"))


def ensure_event_schema() -> None:
    event_columns = get_table_columns(engine, "events")
    with engine.begin() as connection:
        if "location" not in event_columns:
            connection.execute(text("ALTER TABLE events ADD COLUMN location VARCHAR"))
        coordinate_type = "DOUBLE PRECISION" if engine.dialect.name == "postgresql" else "FLOAT"
        for column_name in ("latitude", "longitude"):
            if column_name not in event_columns:
                connection.execute(
                    text(f"ALTER TABLE events ADD COLUMN {column_name} {coordinate_type}")
                )
        if "distillery_id" not in event_columns:
            connection.execute(
                text("ALTER TABLE events ADD COLUMN distillery_id INTEGER")
            )
        for column_name in ("image_url_left", "image_url_right", "media_url"):
            if column_name not in event_columns:
                connection.execute(
                    text(f"ALTER TABLE events ADD COLUMN {column_name} VARCHAR")
                )
        if "has_samples" not in event_columns:
            connection.execute(
                text(
                    "ALTER TABLE events "
                    "ADD COLUMN has_samples BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )
        if "show_participants" not in event_columns:
            connection.execute(
                text(
                    "ALTER TABLE events "
                    "ADD COLUMN show_participants BOOLEAN NOT NULL DEFAULT TRUE"
                )
            )
        if "samples_price" not in event_columns:
            samples_price_type = (
                "DOUBLE PRECISION"
                if engine.dialect.name == "postgresql"
                else "FLOAT"
            )
            connection.execute(
                text(
                    "ALTER TABLE events "
                    f"ADD COLUMN samples_price {samples_price_type} NULL"
                )
            )


def ensure_infographic_schema() -> None:
    with engine.begin() as connection:
        if "distillery_id" not in get_table_columns(connection, "infographics"):
            connection.execute(text(
                "ALTER TABLE infographics ADD COLUMN distillery_id INTEGER "
                "REFERENCES distilleries(id) ON DELETE SET NULL"
            ))
        connection.execute(text(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_infographics_distillery_id_unique "
            "ON infographics (distillery_id)"
        ))


def ensure_catalog_schema() -> None:
    with engine.begin() as connection:
        bottle_columns = get_table_columns(connection, "bottles")
        if "distillery_id" not in bottle_columns:
            connection.execute(
                text("ALTER TABLE bottles ADD COLUMN distillery_id INTEGER")
            )

            if "distillery" in bottle_columns:
                legacy_bottles = connection.execute(
                    text("SELECT id, distillery FROM bottles")
                ).mappings()
                distillery_ids: dict[str, int] = {}

                for bottle in legacy_bottles:
                    distillery_name = (bottle["distillery"] or "Unspecified").strip()
                    if distillery_name not in distillery_ids:
                        existing_distillery = connection.execute(
                            text("SELECT id FROM distilleries WHERE name = :name"),
                            {"name": distillery_name},
                        ).mappings().first()

                        if existing_distillery:
                            distillery_ids[distillery_name] = existing_distillery["id"]
                        else:
                            connection.execute(
                                text("INSERT INTO distilleries (name) VALUES (:name)"),
                                {"name": distillery_name},
                            )
                            created_distillery = connection.execute(
                                text("SELECT id FROM distilleries WHERE name = :name"),
                                {"name": distillery_name},
                            ).mappings().first()
                            distillery_ids[distillery_name] = created_distillery["id"]

                    connection.execute(
                        text(
                            "UPDATE bottles SET distillery_id = :distillery_id "
                            "WHERE id = :bottle_id"
                        ),
                        {
                            "distillery_id": distillery_ids[distillery_name],
                            "bottle_id": bottle["id"],
                        },
                    )

        distillery_columns = get_table_columns(connection, "distilleries")
        if "description" not in distillery_columns:
            connection.execute(
                text("ALTER TABLE distilleries ADD COLUMN description TEXT")
            )
        if "logo_url" not in distillery_columns:
            connection.execute(
                text("ALTER TABLE distilleries ADD COLUMN logo_url VARCHAR")
            )
        if "card_logo_url" not in distillery_columns:
            connection.execute(
                text("ALTER TABLE distilleries ADD COLUMN card_logo_url VARCHAR")
            )
        if "latitude" not in distillery_columns:
            connection.execute(
                text("ALTER TABLE distilleries ADD COLUMN latitude FLOAT")
            )
        if "longitude" not in distillery_columns:
            connection.execute(
                text("ALTER TABLE distilleries ADD COLUMN longitude FLOAT")
            )
        if "show_on_map" not in distillery_columns:
            connection.execute(
                text(
                    "ALTER TABLE distilleries "
                    "ADD COLUMN show_on_map BOOLEAN NOT NULL DEFAULT TRUE"
                )
            )
        if "region" not in distillery_columns:
            connection.execute(
                text("ALTER TABLE distilleries ADD COLUMN region VARCHAR(100)")
            )

        bottle_columns = get_table_columns(connection, "bottles")
        if "abv" not in bottle_columns:
            connection.execute(text("ALTER TABLE bottles ADD COLUMN abv TEXT"))
        if "cask" not in bottle_columns:
            connection.execute(text("ALTER TABLE bottles ADD COLUMN cask TEXT"))
        if "bottles" not in bottle_columns:
            connection.execute(text("ALTER TABLE bottles ADD COLUMN bottles TEXT"))
        if "favorites_count" not in bottle_columns:
            connection.execute(
                text(
                    "ALTER TABLE bottles ADD COLUMN favorites_count "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            )
        if "tried_count" not in bottle_columns:
            connection.execute(
                text(
                    "ALTER TABLE bottles ADD COLUMN tried_count "
                    "INTEGER NOT NULL DEFAULT 0"
                )
            )
        if "label" not in bottle_columns:
            connection.execute(
                text(
                    "ALTER TABLE bottles ADD COLUMN label "
                    "VARCHAR NOT NULL DEFAULT 'bottle'"
                )
            )
        if "background_url" not in bottle_columns:
            connection.execute(text("ALTER TABLE bottles ADD COLUMN background_url VARCHAR"))
        if "wax_seal_url" not in bottle_columns:
            connection.execute(text("ALTER TABLE bottles ADD COLUMN wax_seal_url VARCHAR"))

        bottle_columns = get_table_columns(connection, "bottles")
        age_column = bottle_columns.get("age")
        distillery_column = bottle_columns.get("distillery_id")

        if engine.dialect.name == "postgresql":
            if age_column and "INT" in str(age_column["type"]).upper():
                connection.execute(
                    text(
                        "ALTER TABLE bottles ALTER COLUMN age TYPE VARCHAR "
                        "USING age::VARCHAR"
                    )
                )
            if distillery_column and not distillery_column.get("nullable", True):
                connection.execute(
                    text("ALTER TABLE bottles ALTER COLUMN distillery_id DROP NOT NULL")
                )
        elif engine.dialect.name == "sqlite":
            if (
                age_column
                and "INT" in str(age_column["type"]).upper()
            ) or (
                distillery_column and not distillery_column.get("nullable", True)
            ):
                rebuild_sqlite_bottles_table(
                    connection,
                    bottle_columns,
                    cast_age_to_text=bool(
                        age_column and "INT" in str(age_column["type"]).upper()
                    ),
                )


def normalize_legacy_article_translation(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {
            language: text
            for language, text in value.items()
            if isinstance(language, str) and isinstance(text, str)
        }
    if isinstance(value, str) and value:
        return {"ru": value}
    return {}


def rebuild_sqlite_articles_table(connection, article_columns: dict[str, dict]) -> None:
    legacy_table_name = "articles_legacy_schema"
    article_indexes = inspect(connection).get_indexes("articles")
    connection.execute(text(f"ALTER TABLE articles RENAME TO {legacy_table_name}"))
    for index in article_indexes:
        index_name = index.get("name")
        if index_name:
            connection.execute(text(f"DROP INDEX IF EXISTS {index_name}"))

    models.Article.__table__.create(bind=connection)
    articles = connection.execute(
        text(f"SELECT * FROM {legacy_table_name}")
    ).mappings().all()
    rows = []
    for article in articles:
        row = {
            column.name: article[column.name] if column.name in article_columns else None
            for column in models.Article.__table__.columns
        }
        row["title"] = normalize_legacy_article_translation(article["title"])
        row["content"] = normalize_legacy_article_translation(article["content"])
        if "format" not in article_columns:
            row["format"] = "standard"
        if "background_config" not in article_columns:
            row["background_config"] = {"type": "color", "value": "#0a0a0c", "overlay_opacity": None}
        if "slides_data" not in article_columns:
            row["slides_data"] = []
        rows.append(row)
    if rows:
        connection.execute(models.Article.__table__.insert(), rows)
    connection.execute(text(f"DROP TABLE {legacy_table_name}"))


def ensure_articles_schema() -> None:
    with engine.begin() as connection:
        article_columns = get_table_columns(connection, "articles")
        title_type = str(article_columns["title"]["type"]).upper()
        content_type = str(article_columns["content"]["type"]).upper()
        if "JSON" not in title_type or "JSON" not in content_type:
            if engine.dialect.name == "postgresql":
                for column_name in ("title", "content"):
                    connection.execute(
                        text(
                            f"ALTER TABLE articles ALTER COLUMN {column_name} "
                            f"TYPE JSONB USING jsonb_build_object('ru', {column_name})"
                        )
                    )
            elif engine.dialect.name == "sqlite":
                rebuild_sqlite_articles_table(connection, article_columns)
                article_columns = get_table_columns(connection, "articles")

        json_type = "JSONB" if engine.dialect.name == "postgresql" else "JSON"
        missing_columns = {
            "format": "VARCHAR(32) NOT NULL DEFAULT 'standard'",
            "background_config": f"{json_type} DEFAULT '{{\"type\":\"color\",\"value\":\"#0a0a0c\",\"overlay_opacity\":null}}'",
            "slides_data": f"{json_type} NOT NULL DEFAULT '[]'",
        }
        for column_name, definition in missing_columns.items():
            if column_name not in article_columns:
                connection.exec_driver_sql(f"ALTER TABLE articles ADD COLUMN {column_name} {definition}")


def ensure_i18n_schema() -> None:
    json_type = "JSONB" if engine.dialect.name == "postgresql" else "JSON"
    i18n_columns = {
        "events": ("name_i18n", "description_i18n"),
        "tasting_tags": ("name_i18n", "description_i18n"),
        "bottles": ("name_i18n", "description_i18n"),
        "distilleries": ("name_i18n", "description_i18n"),
    }

    with engine.begin() as connection:
        for table_name, columns in i18n_columns.items():
            existing_columns = get_table_columns(connection, table_name)
            for column_name in columns:
                if column_name not in existing_columns:
                    connection.execute(
                        text(
                            f"ALTER TABLE {table_name} "
                            f"ADD COLUMN {column_name} {json_type}"
                        )
                    )


def ensure_user_bottle_action_schema() -> None:
    inspector = inspect(engine)
    if "user_bottle_actions" not in inspector.get_table_names():
        return

    indexes = inspector.get_indexes("user_bottle_actions")
    unique_constraints = inspector.get_unique_constraints("user_bottle_actions")
    index_names = {index["name"] for index in indexes}
    has_pair_uniqueness = any(
        set(constraint.get("column_names") or []) == {"telegram_id", "bottle_id"}
        for constraint in unique_constraints
    ) or any(
        index.get("unique")
        and set(index.get("column_names") or []) == {"telegram_id", "bottle_id"}
        for index in indexes
    )

    with engine.begin() as connection:
        if "ix_user_bottle_actions_telegram_id" not in index_names:
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_bottle_actions_telegram_id "
                    "ON user_bottle_actions (telegram_id)"
                )
            )
        if "ix_user_bottle_actions_bottle_id" not in index_names:
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_bottle_actions_bottle_id "
                    "ON user_bottle_actions (bottle_id)"
                )
            )
        if not has_pair_uniqueness:
            duplicate_rows = connection.execute(
                text(
                    """
                    SELECT
                        telegram_id,
                        bottle_id,
                        MIN(id) AS keep_id,
                        MAX(CASE WHEN is_favorite THEN 1 ELSE 0 END) AS is_favorite,
                        MAX(CASE WHEN is_tried THEN 1 ELSE 0 END) AS is_tried
                    FROM user_bottle_actions
                    GROUP BY telegram_id, bottle_id
                    HAVING COUNT(*) > 1
                    """
                )
            ).mappings().all()

            for row in duplicate_rows:
                connection.execute(
                    text(
                        """
                        UPDATE user_bottle_actions
                        SET is_favorite = :is_favorite, is_tried = :is_tried
                        WHERE id = :keep_id
                        """
                    ),
                    {
                        "keep_id": row["keep_id"],
                        "is_favorite": row["is_favorite"],
                        "is_tried": row["is_tried"],
                    },
                )
                connection.execute(
                    text(
                        """
                        DELETE FROM user_bottle_actions
                        WHERE telegram_id = :telegram_id
                          AND bottle_id = :bottle_id
                          AND id != :keep_id
                        """
                    ),
                    {
                        "telegram_id": row["telegram_id"],
                        "bottle_id": row["bottle_id"],
                        "keep_id": row["keep_id"],
                    },
                )

            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uq_user_bottle_action_telegram_bottle_idx "
                    "ON user_bottle_actions (telegram_id, bottle_id)"
                )
            )


def ensure_event_bottles_schema() -> None:
    """Create event_bottles association table if absent (SQLite/startup safety)."""
    if engine.dialect.name != "sqlite":
        return
    inspector = inspect(engine)
    if "event_bottles" not in inspector.get_table_names():
        models.event_bottles_table.create(bind=engine)


ensure_event_schema()
ensure_infographic_schema()
ensure_catalog_schema()
ensure_articles_schema()
ensure_i18n_schema()
ensure_user_bottle_action_schema()
ensure_event_bottles_schema()


def ensure_user_review_schema() -> None:
    with engine.begin() as connection:
        all_tables = set(inspect(connection).get_table_names())
        if "user_reviews" not in all_tables:
            models.UserReview.__table__.create(bind=connection)
            all_tables.add("user_reviews")

        review_columns = get_table_columns(connection, "user_reviews")
        for col_name in ("nose", "taste", "finish"):
            if col_name not in review_columns:
                connection.execute(
                    text(
                        f"ALTER TABLE user_reviews "
                        f"ADD COLUMN {col_name} INTEGER NOT NULL DEFAULT 80"
                    )
                )
        for col_name in ("author_name", "author_username"):
            if col_name not in review_columns:
                connection.execute(
                    text(f"ALTER TABLE user_reviews ADD COLUMN {col_name} VARCHAR")
                )

        review_inspector = inspect(connection)
        review_indexes = review_inspector.get_indexes("user_reviews")
        review_index_names = {idx["name"] for idx in review_indexes}
        if "ix_user_reviews_telegram_id" not in review_index_names:
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_reviews_telegram_id "
                    "ON user_reviews (telegram_id)"
                )
            )
        if "ix_user_reviews_bottle_id" not in review_index_names:
            connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_user_reviews_bottle_id "
                    "ON user_reviews (bottle_id)"
                )
            )

        review_unique = review_inspector.get_unique_constraints("user_reviews")
        has_review_pair_unique = any(
            set(c.get("column_names") or []) == {"telegram_id", "bottle_id"}
            for c in review_unique
        ) or any(
            idx.get("unique")
            and set(idx.get("column_names") or []) == {"telegram_id", "bottle_id"}
            for idx in review_indexes
        )
        if not has_review_pair_unique:
            dup_reviews = connection.execute(
                text(
                    """
                    SELECT telegram_id, bottle_id, MIN(id) AS keep_id
                    FROM user_reviews
                    GROUP BY telegram_id, bottle_id
                    HAVING COUNT(*) > 1
                    """
                )
            ).mappings().all()
            for row in dup_reviews:
                if "user_review_tags" in all_tables:
                    connection.execute(
                        text(
                            """
                            DELETE FROM user_review_tags
                            WHERE review_id != :keep_id
                              AND review_id IN (
                                  SELECT id
                                  FROM user_reviews
                                  WHERE telegram_id = :telegram_id
                                    AND bottle_id = :bottle_id
                              )
                            """
                        ),
                        {
                            "telegram_id": row["telegram_id"],
                            "bottle_id": row["bottle_id"],
                            "keep_id": row["keep_id"],
                        },
                    )
                connection.execute(
                    text(
                        """
                        DELETE FROM user_reviews
                        WHERE telegram_id = :telegram_id
                          AND bottle_id = :bottle_id
                          AND id != :keep_id
                        """
                    ),
                    {
                        "telegram_id": row["telegram_id"],
                        "bottle_id": row["bottle_id"],
                        "keep_id": row["keep_id"],
                    },
                )
            connection.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uq_user_review_telegram_bottle_idx "
                    "ON user_reviews (telegram_id, bottle_id)"
                )
            )

        if "user_review_tags" not in all_tables:
            models.UserReviewTag.__table__.create(bind=connection)
        else:
            tag_columns = get_table_columns(connection, "user_review_tags")
            if "intensity" not in tag_columns:
                connection.execute(
                    text(
                        "ALTER TABLE user_review_tags "
                        "ADD COLUMN intensity INTEGER NOT NULL DEFAULT 1"
                    )
                )
            tag_inspector = inspect(connection)
            tag_indexes = tag_inspector.get_indexes("user_review_tags")
            tag_index_names = {idx["name"] for idx in tag_indexes}
            if "ix_user_review_tags_review_id" not in tag_index_names:
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_user_review_tags_review_id "
                        "ON user_review_tags (review_id)"
                    )
                )
            if "ix_user_review_tags_tasting_tag_id" not in tag_index_names:
                connection.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_user_review_tags_tasting_tag_id "
                        "ON user_review_tags (tasting_tag_id)"
                    )
                )

            tag_unique = tag_inspector.get_unique_constraints("user_review_tags")
            tag_primary_key = set(
                tag_inspector.get_pk_constraint("user_review_tags").get("constrained_columns") or []
            )
            has_tag_pair_unique = any(
                set(c.get("column_names") or []) == {"review_id", "tasting_tag_id"}
                for c in tag_unique
            ) or any(
                idx.get("unique")
                and set(idx.get("column_names") or []) == {"review_id", "tasting_tag_id"}
                for idx in tag_indexes
            ) or tag_primary_key == {"review_id", "tasting_tag_id"}
            if not has_tag_pair_unique:
                dup_tags = connection.execute(
                    text(
                        """
                        SELECT review_id, tasting_tag_id, MIN(id) AS keep_id
                        FROM user_review_tags
                        GROUP BY review_id, tasting_tag_id
                        HAVING COUNT(*) > 1
                        """
                    )
                ).mappings().all()
                for row in dup_tags:
                    connection.execute(
                        text(
                            """
                            DELETE FROM user_review_tags
                            WHERE review_id = :review_id
                              AND tasting_tag_id = :tasting_tag_id
                              AND id != :keep_id
                            """
                        ),
                        {
                            "review_id": row["review_id"],
                            "tasting_tag_id": row["tasting_tag_id"],
                            "keep_id": row["keep_id"],
                        },
                    )
                connection.execute(
                    text(
                        "CREATE UNIQUE INDEX IF NOT EXISTS "
                        "uq_user_review_tag_review_tasting_idx "
                        "ON user_review_tags (review_id, tasting_tag_id)"
                    )
                )


ensure_user_review_schema()


def api_docs_enabled() -> bool:
    return os.getenv("ENABLE_API_DOCS", "").strip().lower() in {"1", "true", "yes", "on"}


# Swagger UI, ReDoc and openapi.json describe every route (admin ones included), so they are
# served only when ENABLE_API_DOCS is set, e.g. on a developer machine.
_docs = api_docs_enabled()
app = FastAPI(
    title="Paphos Whisky Club API",
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

def cors_settings() -> dict:
    """CORS for the Mini App frontend.

    Authentication uses the Authorization header, never cookies, so credentials are not needed.
    Set CORS_ALLOWED_ORIGINS (comma-separated, e.g. https://club.example.com) in production;
    CORS_ALLOWED_ORIGIN_REGEX can additionally allow tunnel hosts during development.
    Without any of them every origin is still allowed, to keep existing deployments working.
    """
    origins = [item.strip().rstrip("/") for item in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",") if item.strip()]
    origin_regex = os.getenv("CORS_ALLOWED_ORIGIN_REGEX", "").strip() or None
    if not origins and not origin_regex:
        logging.getLogger(__name__).warning(
            "CORS_ALLOWED_ORIGINS is not set: allowing every origin. Restrict it in production.")
        origins = ["*"]
    return {
        "allow_origins": origins,
        "allow_origin_regex": origin_regex,
        "allow_credentials": False,
        "allow_methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        "allow_headers": ["Authorization", "Content-Type"],
        "max_age": 600,
    }


app.add_middleware(CORSMiddleware, **cors_settings())
install_security(app, _docs)


class TelegramAuthContext(BaseModel):
    telegram_id: int
    user: dict


def get_localized_string(
    i18n_dict: Optional[I18nString],
    lang: str,
    default_text: Optional[str],
) -> str:
    values: Any = i18n_dict
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except (TypeError, json.JSONDecodeError):
            values = None

    normalized_lang = (lang or "").strip().lower().replace("_", "-").split("-", 1)[0]
    requested_lang = normalized_lang if normalized_lang in {"en", "ru", "uk"} else None
    if isinstance(values, dict):
        for locale in (requested_lang, "en", "ru"):
            value = values.get(locale) if locale else None
            if isinstance(value, str) and value.strip():
                return value

    return default_text if isinstance(default_text, str) else ""


def get_bot_token() -> str:
    bot_token = os.getenv("BOT_TOKEN")
    if not bot_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram auth is not configured: BOT_TOKEN is missing",
        )
    return bot_token


def parse_authorization_header(authorization: Optional[str]) -> str:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
        )

    scheme, _, credentials = authorization.partition(" ")
    if not credentials or scheme.lower() not in {"tma", "bearer"}:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authorization header must be formatted as 'tma <initData>'",
        )

    raw_init_data = credentials.strip()
    if not raw_init_data:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram initData is missing",
        )
    return raw_init_data


def parse_telegram_user_id(user_payload: dict) -> int:
    telegram_id = user_payload.get("id")
    if isinstance(telegram_id, bool):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram user id is invalid",
        )

    try:
        parsed_id = int(telegram_id)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram user id is invalid",
        ) from None

    return parsed_id


def validate_telegram_init_data(raw_init_data: str, bot_token: str) -> TelegramAuthContext:
    try:
        init_data_pairs = parse_qsl(
            raw_init_data,
            keep_blank_values=True,
            strict_parsing=True,
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram initData is malformed",
        ) from None

    provided_hash = None
    data_check_pairs: list[tuple[str, str]] = []

    for key, value in init_data_pairs:
        if key == "hash":
            if provided_hash is not None:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Telegram initData hash is invalid",
                )
            provided_hash = value
            continue
        data_check_pairs.append((key, value))

    if not provided_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram initData hash is missing",
        )

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(data_check_pairs, key=lambda item: item[0])
    )
    secret_key = hmac.new(
        key=b"WebAppData",
        msg=bot_token.encode(),
        digestmod=hashlib.sha256,
    ).digest()
    expected_hash = hmac.new(
        key=secret_key,
        msg=data_check_string.encode(),
        digestmod=hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_hash, provided_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram initData hash is invalid",
        )

    init_data = dict(data_check_pairs)
    auth_date_raw = init_data.get("auth_date")
    try:
        auth_timestamp = int(auth_date_raw) if auth_date_raw is not None else None
    except (TypeError, ValueError):
        auth_timestamp = None

    if auth_timestamp is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram auth_date is invalid",
        )

    auth_datetime = datetime.fromtimestamp(auth_timestamp, tz=timezone.utc)
    now_utc = datetime.now(timezone.utc)
    if auth_datetime > now_utc + TELEGRAM_INIT_DATA_FUTURE_SKEW:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram initData auth_date is in the future",
        )
    if now_utc - auth_datetime > telegram_init_data_max_age():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram initData has expired",
        )

    user_raw = init_data.get("user")
    if not user_raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram user payload is missing",
        )

    try:
        user_payload = json.loads(user_raw)
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram user payload is invalid",
        ) from None

    if not isinstance(user_payload, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Telegram user payload is invalid",
        )

    return TelegramAuthContext(
        telegram_id=parse_telegram_user_id(user_payload),
        user=user_payload,
    )


def get_authenticated_telegram_user(
    authorization: Optional[str] = Header(default=None),
) -> TelegramAuthContext:
    raw_init_data = parse_authorization_header(authorization)
    return validate_telegram_init_data(raw_init_data, get_bot_token())


def member_limit(scope: str, limit: int, window: float):
    return Depends(rate_limit(scope, limit, window, get_authenticated_telegram_user))


def ensure_telegram_id_matches(authenticated_user: TelegramAuthContext, telegram_id: Optional[int]) -> int:
    if telegram_id is not None and telegram_id != authenticated_user.telegram_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated Telegram user does not match requested telegram_id",
        )
    return authenticated_user.telegram_id


def require_admin(
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
) -> TelegramAuthContext:
    admin_telegram_id = os.getenv("ADMIN_TELEGRAM_ID")
    if not admin_telegram_id:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="ADMIN_TELEGRAM_ID is not configured",
        )

    try:
        parsed_admin_id = int(admin_telegram_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="ADMIN_TELEGRAM_ID is invalid",
        ) from None

    if authenticated_user.telegram_id != parsed_admin_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )

    return authenticated_user


app.include_router(infographics_router)
app.include_router(distillery_infographics_router)
app.include_router(infographics_admin_router, dependencies=[Depends(require_admin)])
from routers.social import router as social_router
app.include_router(social_router)
from routers.whisky_trail import router as whisky_trail_router
app.include_router(whisky_trail_router)
app.include_router(create_presentation_router(get_authenticated_telegram_user, require_admin))


# --- Схемы валидации данных (Pydantic) ---
class EventCreate(BaseModel):
    title: str
    title_i18n: Optional[I18nString] = None
    name_i18n: Optional[I18nString] = None
    date: str
    location: Optional[str] = None
    latitude: Optional[float] = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    description: str = ""
    description_i18n: Optional[I18nString] = None
    price: float
    samples_price: Optional[float] = None
    distillery_id: Optional[int] = None
    image_url_left: Optional[str] = None
    image_url: Optional[str] = None
    image_url_right: Optional[str] = None
    media_url: Optional[str] = None
    has_samples: bool = False
    show_participants: bool = True
    bottle_ids: List[int] = Field(default_factory=list)

    @field_validator("media_url")
    @classmethod
    def validate_media_url(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip()
        if not value:
            return None
        if value.startswith("/") and not value.startswith("//"):
            return value
        if value.startswith("https://"):
            return value
        raise ValueError("media_url must be an https:// URL or a /path on this site")

    @model_validator(mode="after")
    def validate_coordinates(self):
        if ("latitude" in self.model_fields_set) != ("longitude" in self.model_fields_set):
            raise ValueError("latitude and longitude must be supplied together")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must both be set or both be null")
        return self


class EventUpdate(EventCreate):
    pass


class ArticleClientResponse(BaseModel):
    id: int
    title: str
    content: str
    type: str
    format: Literal["standard", "interactive_presentation"] = "standard"
    image_urls: List[str]
    is_published: bool
    background_config: Optional[dict] = None
    slides_data: List[dict] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class DistilleryCreate(BaseModel):
    name: str
    name_i18n: Optional[I18nString] = None
    image_url: Optional[str] = None
    logo_url: Optional[str] = None
    card_logo_url: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    show_on_map: bool = True
    region: Optional[str] = None
    description: Optional[str] = None
    description_i18n: Optional[I18nString] = None


class DistilleryResponse(DistilleryCreate):
    id: int

    class Config:
        from_attributes = True


class DistilleryMapResponse(BaseModel):
    id: int
    name: str
    latitude: float
    longitude: float
    image_url: Optional[str] = None
    logo_url: Optional[str] = None
    region: Optional[str] = None
    bottle_count: int = 0


class TastingTagCreate(BaseModel):
    name: str
    name_i18n: Optional[I18nString] = None
    description_i18n: Optional[I18nString] = None
    icon_url: str


class TastingTagResponse(TastingTagCreate):
    id: int

    class Config:
        from_attributes = True


class BottleBackgroundCreate(BaseModel):
    name: str
    image_url: str


class BottleBackgroundResponse(BottleBackgroundCreate):
    id: int

    class Config:
        from_attributes = True


class BottleCreate(BaseModel):
    name: str
    name_i18n: Optional[I18nString] = None
    distillery_id: Optional[int] = None
    label: Optional[BottleLabel] = "bottle"
    age: Optional[str] = None
    abv: Optional[str] = None
    cask: Optional[str] = None
    bottles: Optional[str] = None
    price_per_sample: float
    description: str = ""
    description_i18n: Optional[I18nString] = None
    image_url: Optional[str] = None
    background_url: Optional[str] = None
    wax_seal_url: Optional[str] = None


class BottleUpdate(BottleCreate):
    cask: Optional[str] = None
    bottles: Optional[str] = None


class BottleResponse(BottleCreate):
    cask: Optional[str] = None
    bottles: Optional[str] = None
    id: int
    favorites_count: int
    tried_count: int

    class Config:
        from_attributes = True


class EventDetailResponse(BaseModel):
    id: int
    title: str
    title_i18n: Optional[I18nString] = None
    name_i18n: Optional[I18nString] = None
    date: str
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    description: str
    description_i18n: Optional[I18nString] = None
    price: float
    samples_price: Optional[float] = None
    distillery_id: Optional[int] = None
    distillery_logo_url: Optional[str] = None
    event_date_formatted: str
    image_url_left: Optional[str] = None
    image_url: Optional[str] = None
    image_url_right: Optional[str] = None
    media_url: Optional[str] = None
    has_samples: bool = False
    show_participants: bool = True
    registered_count: int
    samples_count: int
    bottles: List[BottleResponse] = Field(default_factory=list)

    class Config:
        from_attributes = True


EventResponse = EventDetailResponse


class EventSummaryResponse(BaseModel):
    id: int
    title: str
    title_i18n: Optional[I18nString] = None
    name_i18n: Optional[I18nString] = None
    date: str
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    price: float
    samples_price: Optional[float] = None
    distillery_id: Optional[int] = None
    distillery_logo_url: Optional[str] = None
    event_date_formatted: str
    image_url_left: Optional[str] = None
    image_url: Optional[str] = None
    image_url_right: Optional[str] = None
    media_url: Optional[str] = None
    has_samples: bool = False
    show_participants: bool = True
    registered_count: int
    samples_count: int
    bottle_count: int


class PaginationMetadata(BaseModel):
    total: int
    limit: int
    offset: int
    has_more: bool


class ArticlePageResponse(PaginationMetadata):
    items: List[ArticleClientResponse]


class EventPageResponse(PaginationMetadata):
    items: List[EventSummaryResponse]


class EventMapResponse(BaseModel):
    id: int
    title: str
    date: str
    location: Optional[str]
    latitude: float
    longitude: float


class BottleTagStatResponse(BaseModel):
    id: int
    name: str
    icon_url: str
    count: int


class BottleTagStatsResponse(BaseModel):
    club_rating: Optional[float]
    tags: List[BottleTagStatResponse]


class DistillerySummaryResponse(DistilleryResponse):
    bottle_count: int


class DistilleryPageResponse(PaginationMetadata):
    items: List[DistillerySummaryResponse]


class BottlePageResponse(PaginationMetadata):
    items: List[BottleResponse]


class FavoriteBottleResponse(BottleResponse):
    distillery_name: Optional[str] = None


class FavoriteBottlePageResponse(PaginationMetadata):
    items: List[FavoriteBottleResponse]


class BottleActionToggleRequest(BaseModel):
    telegram_id: int
    action_type: Literal["favorite", "tried"]


class UserBottleStateResponse(BaseModel):
    bottle_id: int
    is_favorite: bool
    is_tried: bool

    class Config:
        from_attributes = True


class BottleActionToggleResponse(UserBottleStateResponse):
    favorites_count: int
    tried_count: int


class ReviewCreate(BaseModel):
    telegram_id: int
    bottle_id: int
    nose: int = Field(default=80, ge=0, le=100)
    taste: int = Field(default=80, ge=0, le=100)
    finish: int = Field(default=80, ge=0, le=100)
    tag_ids: List[int] = Field(default_factory=list)
    tag_intensities: List["ReviewTagIntensity"] = Field(default_factory=list)


class ReviewTagIntensity(BaseModel):
    tasting_tag_id: int
    intensity: int = Field(ge=1, le=3)


class ReviewQuery(BaseModel):
    telegram_id: int
    bottle_id: int


class ReviewResponse(BaseModel):
    id: Optional[int]
    telegram_id: int
    bottle_id: int
    nose: int
    taste: int
    finish: int
    tag_ids: List[int]
    tag_intensities: List[ReviewTagIntensity]

    class Config:
        from_attributes = True


class ReviewShareRequest(BaseModel):
    thread_id: Optional[int] = Field(default=None, gt=0)
    language: CardLanguage = "en"


class RegistrationBase(BaseModel):
    telegram_id: int
    username: Optional[str] = None
    first_name: Optional[str] = None


class RegistrationRequest(RegistrationBase):
    registered: bool


class SamplesRequest(RegistrationBase):
    samples: bool


class RegistrationResponse(RegistrationBase):
    id: int
    event_id: int
    registered: bool
    samples: bool

    class Config:
        from_attributes = True


class MemberResponse(BaseModel):
    id: int
    registered: bool
    samples: bool

    class Config:
        from_attributes = True


class MemberPageResponse(PaginationMetadata):
    items: List[MemberResponse]


class UserBottleStatePageResponse(PaginationMetadata):
    items: List[UserBottleStateResponse]


class UserStatsResponse(BaseModel):
    tastings_attended: int
    tested_releases: int


def get_event_or_404(event_id: int, db: Session) -> models.Event:
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    return event


def bind_registration_to_authenticated_user(
    registration_data: RegistrationBase,
    authenticated_user: TelegramAuthContext,
) -> RegistrationBase:
    ensure_telegram_id_matches(authenticated_user, registration_data.telegram_id)
    return registration_data.model_copy(update={"telegram_id": authenticated_user.telegram_id})


def get_or_create_registration(
    event_id: int,
    registration_data: RegistrationBase,
    db: Session,
) -> models.Registration:
    registration = db.query(models.Registration).filter(
        models.Registration.event_id == event_id,
        models.Registration.telegram_id == registration_data.telegram_id,
    ).first()

    if registration:
        registration.username = registration_data.username
        registration.first_name = registration_data.first_name
        return registration

    registration = models.Registration(
        event_id=event_id,
        telegram_id=registration_data.telegram_id,
        username=registration_data.username,
        first_name=registration_data.first_name,
    )
    db.add(registration)
    return registration


def recompute_bottle_counts(bottle: models.Bottle, db: Session) -> None:
    favorites_count, tried_count = db.query(
        func.coalesce(
            func.sum(
                case((models.UserBottleAction.is_favorite.is_(True), 1), else_=0)
            ),
            0,
        ),
        func.coalesce(
            func.sum(case((models.UserBottleAction.is_tried.is_(True), 1), else_=0)),
            0,
        ),
    ).filter(models.UserBottleAction.bottle_id == bottle.id).one()
    bottle.favorites_count = favorites_count
    bottle.tried_count = tried_count


def parse_event_date_to_utc(date_value: Optional[str]) -> Optional[datetime]:
    if not date_value:
        return None

    normalized_value = date_value.strip()
    if not normalized_value:
        return None

    if normalized_value.endswith(("Z", "z")):
        normalized_value = f"{normalized_value[:-1]}+00:00"

    try:
        parsed_date = datetime.fromisoformat(normalized_value)
    except ValueError:
        return None

    if parsed_date.tzinfo is None:
        return parsed_date.replace(tzinfo=timezone.utc)

    return parsed_date.astimezone(timezone.utc)


def format_event_date(date_value: str) -> str:
    parsed_date = parse_event_date_to_utc(date_value)
    return parsed_date.strftime("%d.%m.%Y") if parsed_date else date_value


def build_event_response(
    event: models.Event,
    *,
    lang: str = "en",
    registered_count: int = 0,
    samples_count: int = 0,
    bottles: Optional[List[models.Bottle]] = None,
) -> EventResponse:
    title_i18n = event.title_i18n
    return EventResponse(
        id=event.id,
        title=get_localized_string(title_i18n, lang, event.title),
        title_i18n=title_i18n,
        name_i18n=title_i18n,
        date=event.date,
        location=event.location,
        latitude=event.latitude,
        longitude=event.longitude,
        description=get_localized_string(
            event.description_i18n,
            lang,
            event.description,
        ),
        description_i18n=event.description_i18n,
        price=event.price,
        samples_price=event.samples_price,
        distillery_id=event.distillery_id,
        distillery_logo_url=(
            event.distillery.logo_url if event.distillery is not None else None
        ),
        event_date_formatted=format_event_date(event.date),
        image_url_left=event.image_url_left,
        image_url=event.image_url,
        image_url_right=event.image_url_right,
        media_url=event.media_url,
        has_samples=event.has_samples,
        show_participants=event.show_participants,
        registered_count=int(registered_count),
        samples_count=int(samples_count),
        bottles=[build_bottle_response(b, lang=lang) for b in (bottles or [])],
    )


def build_event_summary_response(
    event: models.Event,
    *,
    lang: str = "en",
    registered_count: int = 0,
    samples_count: int = 0,
    bottle_count: int = 0,
) -> EventSummaryResponse:
    title_i18n = event.title_i18n
    return EventSummaryResponse(
        id=event.id,
        title=get_localized_string(title_i18n, lang, event.title),
        title_i18n=title_i18n,
        name_i18n=title_i18n,
        date=event.date,
        location=event.location,
        latitude=event.latitude,
        longitude=event.longitude,
        price=event.price,
        samples_price=event.samples_price,
        distillery_id=event.distillery_id,
        distillery_logo_url=(
            event.distillery.logo_url if event.distillery is not None else None
        ),
        event_date_formatted=format_event_date(event.date),
        image_url_left=event.image_url_left,
        image_url=event.image_url,
        image_url_right=event.image_url_right,
        media_url=event.media_url,
        has_samples=event.has_samples,
        show_participants=event.show_participants,
        registered_count=int(registered_count),
        samples_count=int(samples_count),
        bottle_count=int(bottle_count),
    )


def build_tasting_tag_response(
    tag: models.TastingTag,
    *,
    lang: str = "en",
) -> TastingTagResponse:
    return TastingTagResponse(
        id=tag.id,
        name=get_localized_string(tag.name_i18n, lang, tag.name),
        name_i18n=tag.name_i18n,
        description_i18n=tag.description_i18n,
        icon_url=tag.icon_url,
    )


def build_bottle_response(
    bottle: models.Bottle,
    *,
    lang: str = "en",
) -> BottleResponse:
    return BottleResponse(
        id=bottle.id,
        name=get_localized_string(bottle.name_i18n, lang, bottle.name),
        name_i18n=bottle.name_i18n,
        distillery_id=bottle.distillery_id,
        label=bottle.label,
        age=bottle.age,
        abv=bottle.abv,
        cask=bottle.cask,
        bottles=bottle.bottles,
        price_per_sample=bottle.price_per_sample,
        description=get_localized_string(
            bottle.description_i18n,
            lang,
            bottle.description,
        ),
        description_i18n=bottle.description_i18n,
        image_url=bottle.image_url,
        background_url=bottle.background_url,
        wax_seal_url=bottle.wax_seal_url,
        favorites_count=bottle.favorites_count,
        tried_count=bottle.tried_count,
    )


def build_favorite_bottle_response(
    bottle: models.Bottle,
    *,
    lang: str = "en",
) -> FavoriteBottleResponse:
    return FavoriteBottleResponse(
        **build_bottle_response(bottle, lang=lang).model_dump(),
        distillery_name=(
            get_localized_string(
                bottle.distillery.name_i18n,
                lang,
                bottle.distillery.name,
            )
            if bottle.distillery is not None
            else None
        ),
    )


def build_distillery_response(
    distillery: models.Distillery,
    *,
    lang: str = "en",
) -> DistilleryResponse:
    return DistilleryResponse(
        id=distillery.id,
        name=get_localized_string(distillery.name_i18n, lang, distillery.name),
        name_i18n=distillery.name_i18n,
        image_url=distillery.image_url,
        logo_url=distillery.logo_url,
        card_logo_url=distillery.card_logo_url,
        latitude=distillery.latitude,
        longitude=distillery.longitude,
        show_on_map=distillery.show_on_map,
        region=distillery.region,
        description=get_localized_string(
            distillery.description_i18n,
            lang,
            distillery.description,
        ),
        description_i18n=distillery.description_i18n,
    )


def build_paginated_response(
    items: list[Any],
    total: int,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    return {
        "items": items,
        "total": int(total),
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(items) < total,
    }


def build_event_payload(event_data: EventCreate, *, exclude_unset: bool) -> dict:
    payload = event_data.model_dump(exclude_unset=exclude_unset)
    payload.pop("bottle_ids", None)  # managed separately via event_bottles table
    if "title_i18n" in event_data.model_fields_set:
        payload["name_i18n"] = payload.pop("title_i18n", None)
    else:
        payload.pop("title_i18n", None)
    return payload


def validate_bottle_ids(bottle_ids: List[int], db: Session) -> List[int]:
    """Deduplicate and validate bottle IDs. Returns ordered deduped list; raises 422 on unknown."""
    deduped = list(dict.fromkeys(bottle_ids))
    if deduped:
        found = {
            bid
            for (bid,) in db.query(models.Bottle.id)
            .filter(models.Bottle.id.in_(deduped))
            .all()
        }
        unknown = [bid for bid in deduped if bid not in found]
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown bottle IDs: {unknown}",
            )
    return deduped


def validate_event_distillery_id(
    distillery_id: Optional[int],
    db: Session,
) -> Optional[int]:
    if distillery_id is not None and not db.query(models.Distillery.id).filter(
        models.Distillery.id == distillery_id
    ).first():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown distillery ID: {distillery_id}",
        )
    return distillery_id


def load_event_bottles(event_id: int, db: Session) -> List[models.Bottle]:
    """Load all bottles for a single event in one query."""
    return (
        db.query(models.Bottle)
        .join(
            models.event_bottles_table,
            models.Bottle.id == models.event_bottles_table.c.bottle_id,
        )
        .filter(models.event_bottles_table.c.event_id == event_id)
        .all()
    )


def load_bottles_for_events(event_ids: List[int], db: Session) -> Dict[int, List[models.Bottle]]:
    """Load all bottles for multiple events in a single query (no N+1)."""
    if not event_ids:
        return {}
    rows = (
        db.query(models.event_bottles_table.c.event_id, models.Bottle)
        .select_from(models.event_bottles_table)
        .join(models.Bottle, models.Bottle.id == models.event_bottles_table.c.bottle_id)
        .filter(models.event_bottles_table.c.event_id.in_(event_ids))
        .all()
    )
    result: Dict[int, List[models.Bottle]] = {eid: [] for eid in event_ids}
    for event_id, bottle in rows:
        result[event_id].append(bottle)
    return result


def get_event_counts_subquery(db: Session):
    return (
        db.query(
            models.Registration.event_id.label("event_id"),
            func.coalesce(
                func.sum(
                    case((models.Registration.registered.is_(True), 1), else_=0)
                ),
                0,
            ).label("registered_count"),
            func.coalesce(
                func.sum(case((models.Registration.samples.is_(True), 1), else_=0)),
                0,
            ).label("samples_count"),
        )
        .group_by(models.Registration.event_id)
        .subquery()
    )


def get_event_bottle_counts_subquery(db: Session):
    return (
        db.query(
            models.event_bottles_table.c.event_id.label("event_id"),
            func.count(models.event_bottles_table.c.bottle_id).label("bottle_count"),
        )
        .group_by(models.event_bottles_table.c.event_id)
        .subquery()
    )


# --- ЭНДПОИНТЫ ДЛЯ СОБЫТИЙ (EVENTS) ---

def article_translation(article: models.Article, language: ArticleLanguage) -> ArticleClientResponse:
    title = article.title.get(language, "") if isinstance(article.title, dict) else ""
    content = article.content.get(language, "") if isinstance(article.content, dict) else ""
    return ArticleClientResponse(
        id=article.id,
        title=title,
        content=content,
        type=article.type,
        format=article.format,
        image_urls=article.image_urls,
        is_published=article.is_published,
        background_config=article.background_config,
        slides_data=[InteractiveSlide.model_validate(slide).model_dump() for slide in article.slides_data],
        created_at=article.created_at,
        updated_at=article.updated_at,
    )


def articles_with_translation(
    db: Session,
    language: ArticleLanguage,
    *,
    published_only: bool,
):
    query = db.query(models.Article)
    if published_only:
        query = query.filter(models.Article.is_published.is_(True))

    if engine.dialect.name == "postgresql":
        title = models.Article.title.cast(JSONB)
        content = models.Article.content.cast(JSONB)
        query = query.filter(
            title.has_key(language),
            title[language].astext != "",
            (models.Article.format == "interactive_presentation")
            | (content.has_key(language) & (content[language].astext != "")),
        )
    else:
        title = func.json_extract(models.Article.title, f"$.{language}")
        content = func.json_extract(models.Article.content, f"$.{language}")
        query = query.filter(
            title.is_not(None),
            title != "",
            (models.Article.format == "interactive_presentation")
            | (content.is_not(None) & (content != "")),
        )
    return query


@app.get("/api/articles", response_model=ArticlePageResponse)
def get_articles(
    lang: ArticleLanguage = "ru",
    limit: int = Query(default=3, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    query = articles_with_translation(db, lang, published_only=True)
    total = query.count()
    articles = (
        query
        .order_by(models.Article.created_at.desc(), models.Article.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return build_paginated_response(
        [article_translation(article, lang) for article in articles],
        total,
        limit,
        offset,
    )


@app.get("/api/admin/articles", response_model=List[ArticleResponse])
def get_admin_articles(
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    return (
        db.query(models.Article)
        .order_by(models.Article.created_at.desc(), models.Article.id.desc())
        .all()
    )


@app.get("/api/articles/{article_id}", response_model=ArticleClientResponse)
def get_article(
    article_id: int,
    lang: ArticleLanguage = "ru",
    db: Session = Depends(get_db),
):
    article = (
        articles_with_translation(db, lang, published_only=True)
        .filter(models.Article.id == article_id)
        .first()
    )
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    return article_translation(article, lang)


@app.post(
    "/api/admin/articles",
    response_model=ArticleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_article(
    article_data: ArticleCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    article = models.Article(**article_data.model_dump())
    db.add(article)
    db.commit()
    db.refresh(article)
    return article


@app.put("/api/admin/articles/{article_id}", response_model=ArticleResponse)
@app.patch("/api/admin/articles/{article_id}", response_model=ArticleResponse)
def update_article(
    article_id: int,
    article_data: ArticleUpdate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    article = db.query(models.Article).filter(models.Article.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")

    updates = article_data.model_dump(exclude_unset=True)
    if any(value is None for field, value in updates.items() if field != "background_config"):
        raise HTTPException(status_code=422, detail="Article fields cannot be null")
    for field in ("title", "content"):
        if field in updates:
            existing_translations = getattr(article, field)
            updates[field] = {
                **(existing_translations if isinstance(existing_translations, dict) else {}),
                **updates[field],
            }

    for field, value in updates.items():
        setattr(article, field, value)
    db.commit()
    db.refresh(article)
    return article


@app.delete("/api/admin/articles/{article_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_article(
    article_id: int,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    article = db.query(models.Article).filter(models.Article.id == article_id).first()
    if not article:
        raise HTTPException(status_code=404, detail="Article not found")
    db.delete(article)
    db.commit()
    return


def recent_event_date_filter(current_time: datetime):
    # An event dated yesterday in a western timezone can still be active in UTC.
    return (func.substr(func.trim(models.Event.date), 1, 10)
            >= (current_time - timedelta(days=1)).date().isoformat())


def event_is_current_or_upcoming(date: str, current_time: datetime) -> Optional[datetime]:
    start = parse_event_date_to_utc(date)
    return start if start is not None and start + timedelta(hours=2) > current_time else None


@app.get("/api/events", response_model=EventPageResponse)
def get_events(
    lang: str = "en",
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    upcoming: bool = False,
    timeline: Optional[Literal["start", "page"]] = None,
    db: Session = Depends(get_db),
):
    event_counts = get_event_counts_subquery(db)
    bottle_counts = get_event_bottle_counts_subquery(db)
    page_ids = None
    if timeline is not None:
        # Sort by the actual instant rather than by the stored timezone suffix.
        undated_ids = []
        dated_ids = []
        for event_id, date in db.query(models.Event.id, models.Event.date):
            parsed = parse_event_date_to_utc(date)
            if parsed is None:
                undated_ids.append(event_id)
            else:
                dated_ids.append((parsed, event_id))
        dated_ids.sort()
        ordered_ids = sorted(undated_ids) + [event_id for _, event_id in dated_ids]
        total = len(ordered_ids)
        if timeline == "start" and dated_ids:
            current_cutoff = datetime.now(timezone.utc) - timedelta(hours=2)
            current_index = next(
                (index for index, (date, _) in enumerate(dated_ids) if date > current_cutoff),
                len(dated_ids),
            )
            offset = len(undated_ids) + max(0, current_index - 3)
        page_ids = ordered_ids[offset:offset + limit]
    elif upcoming:
        current_time = datetime.now(timezone.utc)
        candidate_dates = db.query(models.Event.id, models.Event.date).filter(
            recent_event_date_filter(current_time)
        ).all()
        dated_ids = sorted(
            ((parsed, event_id) for event_id, date in candidate_dates
             if (parsed := event_is_current_or_upcoming(date, current_time)) is not None)
        )
        total = len(dated_ids)
        page_ids = [event_id for _, event_id in dated_ids[offset:offset + limit]]
    else:
        total = db.query(func.count(models.Event.id)).scalar() or 0
    if page_ids == []:
        return build_paginated_response([], total, limit, offset)
    events = (
        db.query(
            models.Event,
            func.coalesce(event_counts.c.registered_count, 0).label("registered_count"),
            func.coalesce(event_counts.c.samples_count, 0).label("samples_count"),
            func.coalesce(bottle_counts.c.bottle_count, 0).label("bottle_count"),
        )
        .options(joinedload(models.Event.distillery))
        .outerjoin(event_counts, models.Event.id == event_counts.c.event_id)
        .outerjoin(bottle_counts, models.Event.id == bottle_counts.c.event_id)
    )
    if page_ids is not None:
        events = events.filter(models.Event.id.in_(page_ids)).all()
        event_order = {event_id: index for index, event_id in enumerate(page_ids)}
        events.sort(key=lambda row: event_order[row[0].id])
    else:
        events = events.order_by(models.Event.date.asc(), models.Event.id.asc()).offset(offset).limit(limit).all()
    return build_paginated_response(
        [
            build_event_summary_response(
                event,
                lang=lang,
                registered_count=registered_count,
                samples_count=samples_count,
                bottle_count=bottle_count,
            )
            for event, registered_count, samples_count, bottle_count in events
        ],
        total,
        limit,
        offset,
    )


@app.get("/api/events/map", response_model=List[EventMapResponse])
def get_map_events(lang: str = "en", db: Session = Depends(get_db)):
    current_time = datetime.now(timezone.utc)
    rows = db.query(
        models.Event.id, models.Event.title, models.Event.name_i18n,
        models.Event.date, models.Event.location, models.Event.latitude,
        models.Event.longitude,
    ).filter(
        models.Event.latitude.is_not(None), models.Event.longitude.is_not(None),
        recent_event_date_filter(current_time),
    ).all()
    active = sorted(
        ((start, row.id, row) for row in rows
         if (start := event_is_current_or_upcoming(row.date, current_time)) is not None)
    )
    return [
        {
            "id": row.id, "title": get_localized_string(row.name_i18n, lang, row.title),
            "date": row.date, "location": row.location,
            "latitude": row.latitude, "longitude": row.longitude,
        }
        for _, _, row in active
    ]


@app.get("/api/events/{event_id}", response_model=EventDetailResponse)
def get_event_detail(
    event_id: int,
    lang: str = "en",
    db: Session = Depends(get_db),
):
    event_counts = get_event_counts_subquery(db)
    result = (
        db.query(
            models.Event,
            func.coalesce(event_counts.c.registered_count, 0).label("registered_count"),
            func.coalesce(event_counts.c.samples_count, 0).label("samples_count"),
        )
        .options(joinedload(models.Event.distillery))
        .outerjoin(event_counts, models.Event.id == event_counts.c.event_id)
        .filter(models.Event.id == event_id)
        .first()
    )
    if not result:
        raise HTTPException(status_code=404, detail="Event not found")

    event, registered_count, samples_count = result
    return build_event_response(
        event,
        lang=lang,
        registered_count=registered_count,
        samples_count=samples_count,
        bottles=load_event_bottles(event.id, db),
    )


MAX_STORY_BYTES = 2 * 1024 * 1024


class StoryUpload(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    html: str = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be empty")
        return value

    @field_validator("html")
    @classmethod
    def validate_html(cls, value: str) -> str:
        if len(value.encode("utf-8")) > MAX_STORY_BYTES:
            raise ValueError("HTML file is too large (max 2 MB)")
        if "<html" not in value[:4096].lower() and "<!doctype" not in value[:4096].lower():
            raise ValueError("File does not look like an HTML page")
        return value


@app.get("/api/admin/stories")
def list_event_stories(
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    rows = db.query(models.EventStory.id, models.EventStory.name, models.EventStory.created_at).order_by(
        models.EventStory.created_at.desc()
    ).all()
    return [{"id": r.id, "name": r.name, "path": f"/api/stories/{r.id}"} for r in rows]


@app.post("/api/admin/stories", status_code=status.HTTP_201_CREATED)
def upload_event_story(
    data: StoryUpload,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    story = models.EventStory(name=data.name, html=data.html)
    db.add(story)
    db.commit()
    return {"id": story.id, "name": story.name, "path": f"/api/stories/{story.id}"}


@app.delete("/api/admin/stories/{story_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event_story(
    story_id: str,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    story = db.get(models.EventStory, story_id)
    if story is None:
        raise HTTPException(status_code=404, detail="Story not found")
    if db.query(models.Event.id).filter(models.Event.media_url.like(f"%/api/stories/{story_id}")).first():
        raise HTTPException(status_code=409, detail="Story is used by an event; remove it from the event first")
    db.delete(story)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/stories/{story_id}", response_class=HTMLResponse)
def get_event_story(story_id: str, db: Session = Depends(get_db)):
    story = db.get(models.EventStory, story_id)
    if story is None:
        raise HTTPException(status_code=404, detail="Story not found")
    return HTMLResponse(
        story.html,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=300"},
    )


@app.post("/api/events", response_model=EventResponse, status_code=status.HTTP_201_CREATED)
def create_event(
    event_data: EventCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    bottle_ids = validate_bottle_ids(event_data.bottle_ids, db)
    validate_event_distillery_id(event_data.distillery_id, db)
    new_event = models.Event(**build_event_payload(event_data, exclude_unset=False))
    db.add(new_event)
    db.flush()
    if bottle_ids:
        db.execute(
            models.event_bottles_table.insert(),
            [{"event_id": new_event.id, "bottle_id": bid} for bid in bottle_ids],
        )
    db.commit()
    db.refresh(new_event)
    bottles = load_event_bottles(new_event.id, db)
    return build_event_response(new_event, bottles=bottles)


@app.put("/api/events/{event_id}", response_model=EventResponse)
def update_event(
    event_id: int,
    event_data: EventUpdate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")

    bottle_ids = validate_bottle_ids(event_data.bottle_ids, db)
    validate_event_distillery_id(event_data.distillery_id, db)

    for field, value in build_event_payload(event_data, exclude_unset=True).items():
        setattr(event, field, value)

    # Atomically replace bottle lineup: clear existing, insert new (deduped, verified)
    db.execute(
        models.event_bottles_table.delete().where(
            models.event_bottles_table.c.event_id == event_id
        )
    )
    if bottle_ids:
        db.execute(
            models.event_bottles_table.insert(),
            [{"event_id": event_id, "bottle_id": bid} for bid in bottle_ids],
        )

    db.commit()
    db.refresh(event)
    event_counts = get_event_counts_subquery(db)
    registered_count, samples_count = (
        db.query(
            func.coalesce(event_counts.c.registered_count, 0),
            func.coalesce(event_counts.c.samples_count, 0),
        )
        .select_from(models.Event)
        .outerjoin(event_counts, models.Event.id == event_counts.c.event_id)
        .filter(models.Event.id == event_id)
        .one()
    )
    bottles = load_event_bottles(event_id, db)
    return build_event_response(
        event,
        registered_count=registered_count,
        samples_count=samples_count,
        bottles=bottles,
    )


@app.delete("/api/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_event(
    event_id: int,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    event = db.query(models.Event).filter(models.Event.id == event_id).first()
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    db.execute(
        models.event_bottles_table.delete().where(
            models.event_bottles_table.c.event_id == event_id
        )
    )
    db.delete(event)
    db.commit()
    return


@app.get("/api/tasting-tags", response_model=List[TastingTagResponse])
def get_tasting_tags(lang: str = "en", db: Session = Depends(get_db)):
    tags = db.query(models.TastingTag).order_by(models.TastingTag.name).all()
    return [build_tasting_tag_response(tag, lang=lang) for tag in tags]


@app.post(
    "/api/admin/tasting-tags",
    response_model=TastingTagResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_tasting_tag(
    tag_data: TastingTagCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    tag = models.TastingTag(**tag_data.model_dump())
    db.add(tag)
    db.commit()
    db.refresh(tag)
    return build_tasting_tag_response(tag)


@app.put("/api/admin/tasting-tags/{tag_id}", response_model=TastingTagResponse)
def update_tasting_tag(
    tag_id: int,
    tag_data: TastingTagCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    tag = db.query(models.TastingTag).filter(models.TastingTag.id == tag_id).first()
    if not tag:
        raise HTTPException(status_code=404, detail="Tasting tag not found")

    for field, value in tag_data.model_dump(exclude_unset=True).items():
        setattr(tag, field, value)

    db.commit()
    db.refresh(tag)
    return build_tasting_tag_response(tag)


@app.delete(
    "/api/admin/tasting-tags/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_tasting_tag(
    tag_id: int,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    tag = db.query(models.TastingTag).filter(models.TastingTag.id == tag_id).first()
    if not tag:
        raise HTTPException(status_code=404, detail="Tasting tag not found")
    db.query(models.UserReviewTag).filter(
        models.UserReviewTag.tasting_tag_id == tag_id
    ).delete(synchronize_session=False)
    db.delete(tag)
    db.commit()
    return


@app.get(
    "/api/admin/bottle-backgrounds",
    response_model=List[BottleBackgroundResponse],
)
def get_bottle_backgrounds(
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    return db.query(models.BottleBackground).order_by(
        models.BottleBackground.name
    ).all()


@app.post(
    "/api/admin/bottle-backgrounds",
    response_model=BottleBackgroundResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_bottle_background(
    background_data: BottleBackgroundCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    background = models.BottleBackground(**background_data.model_dump())
    db.add(background)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Bottle background name already exists",
        ) from None
    db.refresh(background)
    return background


@app.delete(
    "/api/admin/bottle-backgrounds/{background_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_bottle_background(
    background_id: int,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    background = (
        db.query(models.BottleBackground)
        .filter(models.BottleBackground.id == background_id)
        .first()
    )
    if not background:
        raise HTTPException(status_code=404, detail="Bottle background not found")
    db.delete(background)
    db.commit()
    return


@app.post(
    "/api/events/{event_id}/register",
    response_model=RegistrationResponse,
    dependencies=[member_limit("register", 30, 60)],
)
def register_for_event(
    event_id: int,
    registration_data: RegistrationRequest,
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    get_event_or_404(event_id, db)
    bound_registration = bind_registration_to_authenticated_user(
        registration_data,
        authenticated_user,
    )
    registration = get_or_create_registration(event_id, bound_registration, db)
    registration.registered = bound_registration.registered
    db.commit()
    db.refresh(registration)
    return registration


@app.post(
    "/api/events/{event_id}/samples",
    response_model=RegistrationResponse,
    dependencies=[member_limit("samples", 30, 60)],
)
def reserve_samples(
    event_id: int,
    samples_data: SamplesRequest,
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    get_event_or_404(event_id, db)
    bound_samples = bind_registration_to_authenticated_user(
        samples_data,
        authenticated_user,
    )
    registration = get_or_create_registration(event_id, bound_samples, db)
    registration.samples = bound_samples.samples
    db.commit()
    db.refresh(registration)
    return registration


@app.get("/api/events/{event_id}/members", response_model=MemberPageResponse)
def get_event_members(
    event_id: int,
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    get_event_or_404(event_id, db)
    query = db.query(models.Registration).filter(
        models.Registration.event_id == event_id
    )
    total = query.count()
    members = query.order_by(models.Registration.id).offset(offset).limit(limit).all()
    return build_paginated_response(members, total, limit, offset)


@app.get("/api/users/{telegram_id}/stats", response_model=UserStatsResponse)
def get_user_stats(
    telegram_id: int,
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    telegram_id = ensure_telegram_id_matches(authenticated_user, telegram_id)
    now_utc = datetime.utcnow().replace(tzinfo=timezone.utc)
    attended_tastings = 0

    registered_event_dates = (
        db.query(models.Event.date)
        .join(models.Registration, models.Registration.event_id == models.Event.id)
        .filter(
            models.Registration.telegram_id == telegram_id,
            models.Registration.registered.is_(True),
        )
        .all()
    )

    for (event_date,) in registered_event_dates:
        parsed_event_date = parse_event_date_to_utc(event_date)
        if parsed_event_date and parsed_event_date <= now_utc:
            attended_tastings += 1

    tested_releases = (
        db.query(func.count(models.UserBottleAction.id))
        .filter(
            models.UserBottleAction.telegram_id == telegram_id,
            models.UserBottleAction.is_tried.is_(True),
        )
        .scalar()
        or 0
    )

    return UserStatsResponse(
        tastings_attended=attended_tastings,
        tested_releases=int(tested_releases),
    )


# --- ЭНДПОИНТЫ ДЛЯ БУТЫЛОК (BOTTLES) ---

def get_distillery_bottle_counts_subquery(db: Session):
    return (
        db.query(
            models.Bottle.distillery_id.label("distillery_id"),
            func.count(models.Bottle.id).label("bottle_count"),
        )
        .filter(models.Bottle.distillery_id.is_not(None))
        .group_by(models.Bottle.distillery_id)
        .subquery()
    )


@app.get("/api/distilleries", response_model=DistilleryPageResponse)
def get_distilleries(
    lang: str = "en",
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    bottle_counts = get_distillery_bottle_counts_subquery(db)
    total = db.query(func.count(models.Distillery.id)).scalar() or 0
    rows = (
        db.query(
            models.Distillery,
            func.coalesce(bottle_counts.c.bottle_count, 0).label("bottle_count"),
        )
        .outerjoin(bottle_counts, models.Distillery.id == bottle_counts.c.distillery_id)
        .order_by(models.Distillery.name.asc(), models.Distillery.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return build_paginated_response(
        [
            DistillerySummaryResponse(
                **build_distillery_response(distillery, lang=lang).model_dump(),
                bottle_count=int(bottle_count),
            )
            for distillery, bottle_count in rows
        ],
        total,
        limit,
        offset,
    )


@app.get("/api/distilleries/map", response_model=List[DistilleryMapResponse])
def get_map_distilleries(lang: str = "en", db: Session = Depends(get_db)):
    distilleries = (
        db.query(models.Distillery)
        .filter(
            models.Distillery.show_on_map.is_(True),
            models.Distillery.latitude.is_not(None),
            models.Distillery.longitude.is_not(None),
        )
        .order_by(models.Distillery.name.asc(), models.Distillery.id.asc())
        .all()
    )
    bottle_counts = dict(
        db.query(models.Bottle.distillery_id, func.count(models.Bottle.id))
        .filter(models.Bottle.distillery_id.in_([distillery.id for distillery in distilleries]))
        .group_by(models.Bottle.distillery_id)
        .all()
    ) if distilleries else {}
    return [
        DistilleryMapResponse(
            id=distillery.id,
            name=get_localized_string(
                distillery.name_i18n,
                lang,
                distillery.name,
            ),
            latitude=distillery.latitude,
            longitude=distillery.longitude,
            image_url=distillery.image_url,
            logo_url=distillery.logo_url,
            region=distillery.region,
            bottle_count=bottle_counts.get(distillery.id, 0),
        )
        for distillery in distilleries
    ]


@app.get("/api/distilleries/{distillery_id}", response_model=DistillerySummaryResponse)
def get_distillery(
    distillery_id: int,
    lang: str = "en",
    db: Session = Depends(get_db),
):
    bottle_counts = get_distillery_bottle_counts_subquery(db)
    row = (
        db.query(
            models.Distillery,
            func.coalesce(bottle_counts.c.bottle_count, 0).label("bottle_count"),
        )
        .outerjoin(bottle_counts, models.Distillery.id == bottle_counts.c.distillery_id)
        .filter(models.Distillery.id == distillery_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Distillery not found")
    distillery, bottle_count = row
    return DistillerySummaryResponse(
        **build_distillery_response(distillery, lang=lang).model_dump(),
        bottle_count=int(bottle_count),
    )


@app.get("/api/distilleries/{distillery_id}/bottles", response_model=BottlePageResponse)
def get_distillery_bottles(
    distillery_id: int,
    lang: str = "en",
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    get_distillery_or_404 = db.query(models.Distillery.id).filter(
        models.Distillery.id == distillery_id
    ).first()
    if not get_distillery_or_404:
        raise HTTPException(status_code=404, detail="Distillery not found")
    query = db.query(models.Bottle).filter(models.Bottle.distillery_id == distillery_id)
    total = query.count()
    bottles = query.order_by(models.Bottle.name.asc(), models.Bottle.id.asc()).offset(offset).limit(limit).all()
    return build_paginated_response(
        [build_bottle_response(bottle, lang=lang) for bottle in bottles],
        total,
        limit,
        offset,
    )


@app.get("/api/admin/distilleries", response_model=List[DistilleryResponse])
def get_admin_distilleries(
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    return [
        build_distillery_response(distillery)
        for distillery in db.query(models.Distillery).order_by(
            models.Distillery.name.asc(),
            models.Distillery.id.asc(),
        ).all()
    ]


@app.post(
    "/api/admin/distilleries",
    response_model=DistilleryResponse,
    status_code=status.HTTP_201_CREATED,
)
@app.post(
    "/api/distilleries",
    response_model=DistilleryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_distillery(
    distillery_data: DistilleryCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    existing_distillery = db.query(models.Distillery).filter(
        models.Distillery.name == distillery_data.name
    ).first()
    if existing_distillery:
        raise HTTPException(status_code=409, detail="Distillery already exists")

    distillery = models.Distillery(**distillery_data.model_dump())
    db.add(distillery)
    db.commit()
    db.refresh(distillery)
    return build_distillery_response(distillery)


@app.put("/api/admin/distilleries/{distillery_id}", response_model=DistilleryResponse)
@app.put("/api/distilleries/{distillery_id}", response_model=DistilleryResponse)
def update_distillery(
    distillery_id: int,
    distillery_data: DistilleryCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    distillery = db.query(models.Distillery).filter(
        models.Distillery.id == distillery_id
    ).first()
    if not distillery:
        raise HTTPException(status_code=404, detail="Distillery not found")

    same_name_distillery = db.query(models.Distillery).filter(
        models.Distillery.name == distillery_data.name,
        models.Distillery.id != distillery_id,
    ).first()
    if same_name_distillery:
        raise HTTPException(status_code=409, detail="Distillery already exists")

    for field, value in distillery_data.model_dump(exclude_unset=True).items():
        setattr(distillery, field, value)

    db.commit()
    db.refresh(distillery)
    return build_distillery_response(distillery)


@app.delete("/api/distilleries/{distillery_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_distillery(
    distillery_id: int,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    distillery = db.query(models.Distillery).filter(
        models.Distillery.id == distillery_id
    ).first()
    if not distillery:
        raise HTTPException(status_code=404, detail="Distillery not found")

    bottle_ids = [
        bottle_id
        for (bottle_id,) in db.query(models.Bottle.id).filter(
            models.Bottle.distillery_id == distillery_id
        ).all()
    ]
    if bottle_ids:
        review_ids = [
            review_id
            for (review_id,) in db.query(models.UserReview.id).filter(
                models.UserReview.bottle_id.in_(bottle_ids)
            ).all()
        ]
        db.query(models.UserBottleAction).filter(
            models.UserBottleAction.bottle_id.in_(bottle_ids)
        ).delete(synchronize_session=False)
        if review_ids:
            db.query(models.UserReviewTag).filter(
                models.UserReviewTag.review_id.in_(review_ids)
            ).delete(synchronize_session=False)
        db.query(models.UserReview).filter(
            models.UserReview.bottle_id.in_(bottle_ids)
        ).delete(synchronize_session=False)
    db.query(models.Bottle).filter(
        models.Bottle.distillery_id == distillery_id
    ).delete(synchronize_session=False)
    db.query(models.Event).filter(
        models.Event.distillery_id == distillery_id
    ).update({models.Event.distillery_id: None}, synchronize_session=False)
    db.delete(distillery)
    db.commit()


@app.get("/api/bottles", response_model=BottlePageResponse)
def get_bottles(
    lang: str = "en",
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    distillery_id: Optional[int] = None,
    independent_only: bool = False,
    db: Session = Depends(get_db),
):
    query = db.query(models.Bottle)
    if distillery_id is not None:
        query = query.filter(models.Bottle.distillery_id == distillery_id)
    if independent_only:
        query = query.filter(models.Bottle.distillery_id.is_(None))
    total = query.count()
    bottles = query.order_by(models.Bottle.name.asc(), models.Bottle.id.asc()).offset(offset).limit(limit).all()
    return build_paginated_response(
        [build_bottle_response(bottle, lang=lang) for bottle in bottles],
        total,
        limit,
        offset,
    )


@app.get("/api/bottles/favorites", response_model=FavoriteBottlePageResponse)
def get_favorite_bottles(
    telegram_id: Optional[int] = None,
    lang: str = "en",
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    telegram_id = ensure_telegram_id_matches(authenticated_user, telegram_id)
    query = (
        db.query(models.Bottle)
        .options(joinedload(models.Bottle.distillery))
        .join(models.UserBottleAction)
        .filter(
            models.UserBottleAction.telegram_id == telegram_id,
            models.UserBottleAction.is_favorite.is_(True),
        )
    )
    total = query.count()
    bottles = query.order_by(models.Bottle.name.asc(), models.Bottle.id.asc()).offset(offset).limit(limit).all()
    return build_paginated_response(
        [build_favorite_bottle_response(bottle, lang=lang) for bottle in bottles],
        total,
        limit,
        offset,
    )


@app.get(
    "/api/bottles/{bottle_id}/tag-stats",
    response_model=BottleTagStatsResponse,
)
def get_bottle_tag_stats(
    bottle_id: int,
    db: Session = Depends(get_db),
    lang: str = "en",
) -> BottleTagStatsResponse:
    bottle_exists = db.query(models.Bottle.id).filter(
        models.Bottle.id == bottle_id
    ).first()
    if not bottle_exists:
        raise HTTPException(status_code=404, detail="Bottle not found")

    tag_stats = (
        db.query(
            models.TastingTag.id.label("id"),
            models.TastingTag.name.label("name"),
            models.TastingTag.name_i18n.label("name_i18n"),
            models.TastingTag.icon_url.label("icon_url"),
            func.count(models.UserReviewTag.review_id).label("count"),
        )
        .join(
            models.UserReviewTag,
            models.UserReviewTag.tasting_tag_id == models.TastingTag.id,
        )
        .join(
            models.UserReview,
            models.UserReview.id == models.UserReviewTag.review_id,
        )
        .filter(models.UserReview.bottle_id == bottle_id)
        .group_by(
            models.TastingTag.id,
            models.TastingTag.name,
            models.TastingTag.name_i18n,
            models.TastingTag.icon_url,
        )
        .order_by(
            func.count(models.UserReviewTag.review_id).desc(),
            models.TastingTag.name.asc(),
            models.TastingTag.id.asc(),
        )
        .limit(10)
        .all()
    )
    rating = db.query(
        func.avg(
            (models.UserReview.nose + models.UserReview.taste + models.UserReview.finish)
            / 3.0
        )
    ).filter(models.UserReview.bottle_id == bottle_id).scalar()

    return BottleTagStatsResponse(
        club_rating=round(float(rating), 2) if rating is not None else None,
        tags=[
            BottleTagStatResponse(
                id=tag_id,
                name=get_localized_string(name_i18n, lang, name),
                icon_url=icon_url,
                count=int(count),
            )
            for tag_id, name, name_i18n, icon_url, count in tag_stats
        ],
    )


@app.post("/api/bottles", response_model=BottleResponse, status_code=status.HTTP_201_CREATED)
def create_bottle(
    bottle_data: BottleCreate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    if bottle_data.distillery_id is not None:
        distillery = db.query(models.Distillery).filter(
            models.Distillery.id == bottle_data.distillery_id
        ).first()
        if not distillery:
            raise HTTPException(status_code=404, detail="Distillery not found")

    bottle_payload = bottle_data.model_dump()
    if bottle_payload["label"] is None:
        bottle_payload["label"] = "bottle"

    new_bottle = models.Bottle(**bottle_payload)
    db.add(new_bottle)
    db.commit()
    db.refresh(new_bottle)
    return build_bottle_response(new_bottle)


@app.put("/api/bottles/{bottle_id}", response_model=BottleResponse)
def update_bottle(
    bottle_id: int,
    bottle_data: BottleUpdate,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    bottle = db.query(models.Bottle).filter(
        models.Bottle.id == bottle_id
    ).first()
    if not bottle:
        raise HTTPException(status_code=404, detail="Bottle not found")

    if bottle_data.distillery_id is not None:
        distillery = db.query(models.Distillery).filter(
            models.Distillery.id == bottle_data.distillery_id
        ).first()
        if not distillery:
            raise HTTPException(status_code=404, detail="Distillery not found")

    bottle_payload = bottle_data.model_dump(exclude_unset=True)
    if bottle_payload.get("label") is None and "label" in bottle_payload:
        bottle_payload["label"] = "bottle"

    for field, value in bottle_payload.items():
        setattr(bottle, field, value)

    db.commit()
    db.refresh(bottle)
    return build_bottle_response(bottle)


@app.delete("/api/bottles/{bottle_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bottle(
    bottle_id: int,
    db: Session = Depends(get_db),
    _: TelegramAuthContext = Depends(require_admin),
):
    bottle = db.query(models.Bottle).filter(models.Bottle.id == bottle_id).first()
    if not bottle:
        raise HTTPException(status_code=404, detail="Bottle not found")
    review_ids = [
        review_id
        for (review_id,) in db.query(models.UserReview.id).filter(
            models.UserReview.bottle_id == bottle_id
        ).all()
    ]
    db.query(models.UserBottleAction).filter(
        models.UserBottleAction.bottle_id == bottle_id
    ).delete(synchronize_session=False)
    if review_ids:
        db.query(models.UserReviewTag).filter(
            models.UserReviewTag.review_id.in_(review_ids)
        ).delete(synchronize_session=False)
    db.query(models.UserReview).filter(
        models.UserReview.bottle_id == bottle_id
    ).delete(synchronize_session=False)
    db.execute(
        models.event_bottles_table.delete().where(
            models.event_bottles_table.c.bottle_id == bottle_id
        )
    )
    db.delete(bottle)
    db.commit()
    return


@app.post(
    "/api/bottles/{bottle_id}/toggle-action",
    response_model=BottleActionToggleResponse,
    dependencies=[member_limit("toggle-action", 60, 60)],
)
def toggle_bottle_action(
    bottle_id: int,
    action_data: BottleActionToggleRequest,
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    telegram_id = ensure_telegram_id_matches(authenticated_user, action_data.telegram_id)
    bottle = db.query(models.Bottle).filter(
        models.Bottle.id == bottle_id
    ).with_for_update().first()
    if not bottle:
        raise HTTPException(status_code=404, detail="Bottle not found")

    action_field = (
        "is_favorite" if action_data.action_type == "favorite" else "is_tried"
    )
    action = db.query(models.UserBottleAction).filter(
        models.UserBottleAction.telegram_id == telegram_id,
        models.UserBottleAction.bottle_id == bottle_id,
    ).first()

    current_value = getattr(action, action_field) if action else False
    target_value = not current_value

    if action is None:
        action = models.UserBottleAction(
            telegram_id=telegram_id,
            bottle_id=bottle_id,
        )
        db.add(action)

    setattr(action, action_field, target_value)

    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        bottle = db.query(models.Bottle).filter(
            models.Bottle.id == bottle_id
        ).with_for_update().first()
        if not bottle:
            raise HTTPException(status_code=404, detail="Bottle not found")
        action = db.query(models.UserBottleAction).filter(
            models.UserBottleAction.telegram_id == telegram_id,
            models.UserBottleAction.bottle_id == bottle_id,
        ).first()
        if action is None:
            raise HTTPException(
                status_code=409,
                detail="Failed to persist bottle action",
            )
        setattr(action, action_field, target_value)
        db.flush()

    recompute_bottle_counts(bottle, db)
    db.commit()
    db.refresh(action)
    db.refresh(bottle)

    return BottleActionToggleResponse(
        bottle_id=bottle.id,
        is_favorite=action.is_favorite,
        is_tried=action.is_tried,
        favorites_count=bottle.favorites_count,
        tried_count=bottle.tried_count,
    )


@app.get(
    "/api/bottles/user-states",
    response_model=UserBottleStatePageResponse,
)
def get_user_bottle_states(
    telegram_id: Optional[int] = None,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    telegram_id = ensure_telegram_id_matches(authenticated_user, telegram_id)
    query = db.query(models.UserBottleAction).filter(
        models.UserBottleAction.telegram_id == telegram_id,
        (models.UserBottleAction.is_favorite.is_(True))
        | (models.UserBottleAction.is_tried.is_(True)),
    )
    total = query.count()
    states = query.order_by(models.UserBottleAction.bottle_id).offset(offset).limit(limit).all()
    return build_paginated_response(states, total, limit, offset)


@app.get("/api/bottles/{bottle_id}", response_model=BottleResponse)
def get_bottle(
    bottle_id: int,
    lang: str = "en",
    db: Session = Depends(get_db),
):
    bottle = db.query(models.Bottle).filter(models.Bottle.id == bottle_id).first()
    if not bottle:
        raise HTTPException(status_code=404, detail="Bottle not found")
    return build_bottle_response(bottle, lang=lang)


def build_review_response(review: models.UserReview) -> ReviewResponse:
    return ReviewResponse(
        id=review.id,
        telegram_id=review.telegram_id,
        bottle_id=review.bottle_id,
        nose=review.nose,
        taste=review.taste,
        finish=review.finish,
        tag_ids=[review_tag.tasting_tag_id for review_tag in review.review_tags],
        tag_intensities=[
            ReviewTagIntensity(
                tasting_tag_id=review_tag.tasting_tag_id,
                intensity=review_tag.intensity,
            )
            for review_tag in review.review_tags
        ],
    )


def get_score_verdict(score: int, language: CardLanguage) -> tuple[str, str]:
    verdicts = {
        "en": (
            ("A True Masterpiece.", "Impeccable balance and an endless finish."),
            ("Crown Jewel.", "Vibrant character and top-tier quality."),
            ("A Solid Classic.", "An excellent choice for a fine evening."),
            ("An Acquired Taste.", "A bit rough with compromised balance."),
            ("Better to Skip.", "Clear flaws and a harsh spirity bite."),
        ),
        "ru": (
            ("Истинный шедевр.", "Безупречный баланс и бесконечный финиш."),
            ("Жемчужина коллекции.", "Яркий характер и высший класс."),
            ("Достойная классика.", "Отличный выбор для хорошего вечера."),
            ("На любителя.", "Резковатый профиль с хромающим балансом."),
            ("Лучше пропустить.", "Явные дефекты и резкий спирт."),
        ),
        "uk": (
            ("Справжній шедевр.", "Бездоганний баланс і нескінченний фініш."),
            ("Перлина колекції.", "Яскравий характер і вищий клас."),
            ("Гідна класика.", "Чудовий вибір для гарного вечора."),
            ("На любителя.", "Різкуватий профіль із хитким балансом."),
            ("Краще пропустити.", "Явні дефекти та різкий спирт."),
        ),
    }
    index = 0 if score >= 95 else 1 if score >= 90 else 2 if score >= 80 else 3 if score >= 70 else 4
    return verdicts[language][index]


def get_review_card_data(
    review_id: int,
    db: Session,
    language: CardLanguage = "en",
) -> ReviewCardData:
    review = (
        db.query(models.UserReview)
        .options(
            joinedload(models.UserReview.bottle).joinedload(models.Bottle.distillery),
        )
        .filter(models.UserReview.id == review_id)
        .first()
    )
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")

    bottle = review.bottle
    if bottle is None:
        raise HTTPException(status_code=404, detail="Bottle not found")
    distillery = bottle.distillery
    score = round((review.nose + review.taste + review.finish) / 3)
    verdict, verdict_subtitle = get_score_verdict(score, language)
    return ReviewCardData(
        bottle_name=bottle.name or "Whisky",
        bottle_image_url=bottle.image_url,
        distillery_name=distillery.name if distillery else "Paphos Whisky Club",
        distillery_logo_url=(
            distillery.card_logo_url or distillery.logo_url
            if distillery
            else None
        ),
        abv=bottle.abv,
        age=bottle.age,
        cask=bottle.cask,
        bottles=bottle.bottles,
        score=score,
        verdict=verdict,
        verdict_subtitle=verdict_subtitle,
        author_name=review.author_name or "Club member",
        author_username=review.author_username,
        channel_handle=os.getenv("CLUB_CHANNEL_HANDLE", "CyprusWhiskyClub"),
    )


def render_review_card_or_503(
    review_id: int,
    db: Session,
    language: CardLanguage = "en",
) -> bytes:
    try:
        return render_review_card(get_review_card_data(review_id, db, language))
    except CardGenerationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Review card renderer is unavailable",
        ) from exc


CARD_LINK_TTL_SECONDS = 3600


def review_card_signature(review_id: int, expires: int) -> str:
    # Derived from the bot token, so no extra secret has to be provisioned.
    key = hmac.new(b"review-card-link", get_bot_token().encode(), hashlib.sha256).digest()
    return hmac.new(key, f"{review_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def require_review_card_link(review_id: int, exp: int = Query(default=0), sig: str = Query(default="")) -> None:
    """The card is fetched by <img>, downloadFile and the browser, which cannot send Authorization,
    so access is granted by a short-lived signature issued to the review's owner."""
    if exp < int(datetime.now(timezone.utc).timestamp()):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Review card link is missing or expired")
    if not hmac.compare_digest(review_card_signature(review_id, exp), sig):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Review card link is invalid")


class ReviewCardLinkResponse(BaseModel):
    exp: int
    sig: str


@app.post("/api/reviews/{review_id}/card-link", response_model=ReviewCardLinkResponse,
          dependencies=[member_limit("card-link", 30, 60)])
def create_review_card_link(
    review_id: int,
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    review = db.query(models.UserReview).filter(models.UserReview.id == review_id).first()
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")
    ensure_telegram_id_matches(authenticated_user, review.telegram_id)
    expires = int(datetime.now(timezone.utc).timestamp()) + CARD_LINK_TTL_SECONDS
    return ReviewCardLinkResponse(exp=expires, sig=review_card_signature(review_id, expires))


@app.get("/api/reviews/{review_id}/card.png", response_class=Response)
def get_review_card(
    review_id: int,
    download: bool = False,
    lang: CardLanguage = "en",
    db: Session = Depends(get_db),
    _link: None = Depends(require_review_card_link),
):
    headers = {
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    if download:
        headers["Content-Disposition"] = (
            f'attachment; filename="whisky-review-{review_id}.png"'
        )
    return Response(
        content=render_review_card_or_503(review_id, db, lang),
        media_type="image/png",
        headers=headers,
    )


SHARES_PER_HOUR = 5
SHARE_REPEAT_COOLDOWN = timedelta(hours=24)
_share_lock = threading.Lock()
_share_history: dict[int, deque] = {}
_shared_reviews: dict[tuple[int, int], datetime] = {}


def resolve_share_thread(requested: Optional[int]) -> Optional[int]:
    """Clients may only pick a topic the operator allowed; otherwise the configured default is used."""
    default = os.getenv("CLUB_THREAD_ID", "").strip()
    allowed = {item.strip() for item in os.getenv("CLUB_ALLOWED_THREAD_IDS", "").split(",") if item.strip()}
    if default:
        allowed.add(default)
    if requested is not None:
        if str(requested) not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This club topic is not allowed")
        return requested
    return int(default) if default.isdigit() else None


def claim_share_slot(telegram_id: int, review_id: int) -> None:
    """Per-process abuse guard: a review is published once a day and a member 5 times an hour."""
    current = datetime.now(timezone.utc)
    with _share_lock:
        for key, shared_at in list(_shared_reviews.items()):
            if current - shared_at > SHARE_REPEAT_COOLDOWN:
                del _shared_reviews[key]
        if (telegram_id, review_id) in _shared_reviews:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This review was already shared")
        history = _share_history.setdefault(telegram_id, deque())
        while history and current - history[0] > timedelta(hours=1):
            history.popleft()
        if len(history) >= SHARES_PER_HOUR:
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many shares, try later")
        history.append(current)
        _shared_reviews[(telegram_id, review_id)] = current


def release_share_slot(telegram_id: int, review_id: int) -> None:
    with _share_lock:
        _shared_reviews.pop((telegram_id, review_id), None)
        history = _share_history.get(telegram_id)
        if history:
            history.pop()


@app.post("/api/reviews/{review_id}/share", status_code=status.HTTP_204_NO_CONTENT)
def share_review_card(
    review_id: int,
    share_request: ReviewShareRequest,
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    review = (
        db.query(models.UserReview)
        .filter(models.UserReview.id == review_id)
        .first()
    )
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found")
    ensure_telegram_id_matches(authenticated_user, review.telegram_id)

    club_chat_id = os.getenv("CLUB_CHAT_ID")
    if not club_chat_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Club sharing is not configured: CLUB_CHAT_ID is missing",
        )

    thread_id = resolve_share_thread(share_request.thread_id)
    claim_share_slot(authenticated_user.telegram_id, review_id)
    payload: dict[str, str | int] = {
        "chat_id": club_chat_id,
        "caption": "New club review",
    }
    if thread_id is not None:
        payload["message_thread_id"] = thread_id

    try:
        try:
            telegram_response = requests.post(
                f"https://api.telegram.org/bot{get_bot_token()}/sendPhoto",
                data=payload,
                files={
                    "photo": (
                        f"whisky-review-{review_id}.png",
                        render_review_card_or_503(review_id, db, share_request.language),
                        "image/png",
                    )
                },
                timeout=30,
            )
            telegram_response.raise_for_status()
            telegram_payload = telegram_response.json()
        except requests.RequestException as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Telegram could not publish the review card",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Telegram returned an invalid response",
            ) from exc

        if not telegram_payload.get("ok"):
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Telegram rejected the review card",
            )
    except BaseException:
        # A failed publication must not consume the member's quota.
        release_share_slot(authenticated_user.telegram_id, review_id)
        raise


@app.get("/api/reviews", response_model=ReviewResponse)
def get_review(
    review_query: ReviewQuery = Depends(),
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    telegram_id = ensure_telegram_id_matches(
        authenticated_user,
        review_query.telegram_id,
    )
    review = (
        db.query(models.UserReview)
        .options(joinedload(models.UserReview.tags))
        .filter(
            models.UserReview.telegram_id == telegram_id,
            models.UserReview.bottle_id == review_query.bottle_id,
        )
        .first()
    )
    if review is None:
        return ReviewResponse(
            id=None,
            telegram_id=telegram_id,
            bottle_id=review_query.bottle_id,
            nose=80,
            taste=80,
            finish=80,
            tag_ids=[],
            tag_intensities=[],
        )
    return build_review_response(review)


@app.post("/api/reviews", response_model=ReviewResponse, dependencies=[member_limit("review", 30, 60)])
def upsert_review(
    review_data: ReviewCreate,
    db: Session = Depends(get_db),
    authenticated_user: TelegramAuthContext = Depends(get_authenticated_telegram_user),
):
    telegram_id = ensure_telegram_id_matches(authenticated_user, review_data.telegram_id)
    bottle_id = review_data.bottle_id

    bottle = (
        db.query(models.Bottle)
        .filter(models.Bottle.id == bottle_id)
        .with_for_update()
        .first()
    )
    if not bottle:
        raise HTTPException(status_code=404, detail="Bottle not found")

    tag_intensity_by_id = {
        tag.tasting_tag_id: tag.intensity for tag in review_data.tag_intensities
    }
    if not tag_intensity_by_id:
        tag_intensity_by_id = {tag_id: 1 for tag_id in review_data.tag_ids}
    unique_tag_ids = list(tag_intensity_by_id)
    if unique_tag_ids:
        found_ids = {
            tag_id
            for (tag_id,) in db.query(models.TastingTag.id)
            .filter(models.TastingTag.id.in_(unique_tag_ids))
            .all()
        }
        unknown_ids = [tid for tid in unique_tag_ids if tid not in found_ids]
        if unknown_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown tasting tag IDs: {unknown_ids}",
            )

    review = db.query(models.UserReview).filter(
        models.UserReview.telegram_id == telegram_id,
        models.UserReview.bottle_id == bottle_id,
    ).first()

    author_name = str(
        authenticated_user.user.get("first_name")
        or authenticated_user.user.get("username")
        or "Club member"
    ).strip() or "Club member"
    raw_username = authenticated_user.user.get("username")
    author_username = str(raw_username).strip() if raw_username else None

    if review is None:
        review = models.UserReview(
            telegram_id=telegram_id,
            bottle_id=bottle_id,
            nose=review_data.nose,
            taste=review_data.taste,
            finish=review_data.finish,
            author_name=author_name,
            author_username=author_username,
        )
        db.add(review)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            # Race condition: re-acquire lock and load existing row.
            bottle = (
                db.query(models.Bottle)
                .filter(models.Bottle.id == bottle_id)
                .with_for_update()
                .first()
            )
            if not bottle:
                raise HTTPException(status_code=404, detail="Bottle not found")
            review = db.query(models.UserReview).filter(
                models.UserReview.telegram_id == telegram_id,
                models.UserReview.bottle_id == bottle_id,
            ).first()
            if review is None:
                raise HTTPException(
                    status_code=409,
                    detail="Failed to create review",
                )
            review.nose = review_data.nose
            review.taste = review_data.taste
            review.finish = review_data.finish
            review.author_name = author_name
            review.author_username = author_username
    else:
        review.nose = review_data.nose
        review.taste = review_data.taste
        review.finish = review_data.finish
        review.author_name = author_name
        review.author_username = author_username
        db.flush()

    # Use the current Session transaction so the flushed review ID is visible.
    db.execute(
        text("DELETE FROM user_review_tags WHERE review_id = :review_id"),
        {"review_id": review.id},
    )
    if unique_tag_ids:
        db.execute(
            text(
                """
                INSERT INTO user_review_tags (review_id, tasting_tag_id, intensity)
                VALUES (:review_id, :tasting_tag_id, :intensity)
                """
            ),
            [
                {
                    "review_id": review.id,
                    "tasting_tag_id": tag_id,
                    "intensity": tag_intensity_by_id[tag_id],
                }
                for tag_id in unique_tag_ids
            ],
        )


    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Selected tasting tags are no longer available",
        ) from None

    return ReviewResponse(
        id=review.id,
        telegram_id=review.telegram_id,
        bottle_id=review.bottle_id,
        nose=review.nose,
        taste=review.taste,
        finish=review.finish,
        tag_ids=unique_tag_ids,
        tag_intensities=[
            ReviewTagIntensity(
                tasting_tag_id=tag_id,
                intensity=tag_intensity_by_id[tag_id],
            )
            for tag_id in unique_tag_ids
        ],
    )