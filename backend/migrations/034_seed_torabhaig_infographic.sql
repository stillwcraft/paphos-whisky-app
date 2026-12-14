BEGIN;

CREATE TABLE IF NOT EXISTS infographics (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    title text NOT NULL,
    type varchar(20) NOT NULL CHECK (type IN ('chart', 'timeline', 'map_overlay')),
    schema_data jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE infographics
    ADD COLUMN IF NOT EXISTS distillery_id integer REFERENCES distilleries(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ix_infographics_distillery_id_unique
    ON infographics (distillery_id);

DO $seed$
DECLARE
    torabhaig_id integer;
    timeline jsonb := $torabhaig_data$
{
  "steps": [
    {
      "id": "caisteal-chamuis-1630-1632",
      "badge": null,
      "title": {
        "en": "Caisteal Chamuis castle records",
        "ru": "Упоминания о замке Кастел-Хамуш",
        "uk": "Згадки про замок Кастел-Хамуш"
      },
      "subtitle": "",
      "dateOrYear": "1630–1632",
      "description": {
        "en": "Last historical records of Caisteal Chamuis (Knock Castle) under Clan Donald on Skye's Sleat peninsula before falling into ruin.",
        "ru": "Последнее упоминание в хрониках о замке Кастел-Хамуш (замок Нок) клана Макдональдов на полуострове Слит перед его упадком.",
        "uk": "Остання згадка у хроніках про замок Кастел-Хамуш (замок Нок) клану Макдональдів на півострові Сліт перед його занепадом."
      }
    },
    {
      "id": "torabhaig-farmhouse-1760-1763",
      "badge": null,
      "title": {
        "en": "Torabhaig farmhouse built",
        "ru": "Строительство фермерского дома",
        "uk": "Будівництво фермерського будинку"
      },
      "subtitle": "",
      "dateOrYear": "1760–1763",
      "description": {
        "en": "Torabhaig farmhouse is constructed in the township of Teangue on the site of the future distillery.",
        "ru": "На месте будущего производства в поселке Тианг (Teangue) строится фермерский дом Торабайг.",
        "uk": "На місці майбутнього виробництва у селищі Тіанг (Teangue) будується фермерський будинок Торабайг."
      }
    },
    {
      "id": "stone-steading-1820",
      "badge": null,
      "title": {
        "en": "Stone steading built from castle ruins",
        "ru": "Возведение каменного двора",
        "uk": "Зведення кам'яного двору"
      },
      "subtitle": "",
      "dateOrYear": "1820",
      "description": {
        "en": "A stone steading is constructed using stones taken from the ruins of neighboring Caisteal Chamuis, later becoming the distillery building.",
        "ru": "Из камней руин замка Caisteal Chamuis возводится фермерский двор (steading), ставший спустя два века зданием винокурни.",
        "uk": "З каміння руїн замку Caisteal Chamuis зводиться фермерський двір (steading), що через два століття став будівлею винокурні."
      }
    },
    {
      "id": "praban-na-linne-1976",
      "badge": null,
      "title": {
        "en": "Sir Iain Noble & Pràban na Linne",
        "ru": "Основание Pràban na Linne",
        "uk": "Заснування Pràban na Linne"
      },
      "subtitle": "",
      "dateOrYear": "1976",
      "description": {
        "en": "Businessman and Gaelic culture patron Sir Iain Noble founds independent whisky company Pràban na Linne on Skye.",
        "ru": "Меценат сэр Иэн Нобл, возрождающий гэльскую культуру на острове Скай, основывает виски-компанию Pràban na Linne.",
        "uk": "Меценат сер Іен Нобл, який відроджував ґельську культуру на острові Скай, засновує віскі-компанію Pràban na Linne."
      }
    },
    {
      "id": "planning-permission-2002",
      "badge": null,
      "title": {
        "en": "Distillery planning permission",
        "ru": "Разрешение на строительство",
        "uk": "Дозвіл на будівництво"
      },
      "subtitle": "",
      "dateOrYear": "2002",
      "description": {
        "en": "Sir Iain Noble obtains planning permission to build Skye's second legal distillery (after Talisker) at the Torabhaig steading.",
        "ru": "Сэр Иэн Нобл получает разрешение на строительство второй легальной дистиллерии на острове Скай (после Talisker) в Торабайге.",
        "uk": "Сер Іен Нобл отримує дозвіл на будівництво другої легальної дистилерії на острові Скай (після Talisker) у Торабайгу."
      }
    },
    {
      "id": "mossburn-acquisition-2010-2012",
      "badge": null,
      "title": {
        "en": "Mossburn Distillers acquires project",
        "ru": "Покупка проекта Mossburn Distillers",
        "uk": "Купівля проєкту Mossburn Distillers"
      },
      "subtitle": "",
      "dateOrYear": "2010–2012",
      "description": {
        "en": "Following Sir Iain Noble's passing in 2010, Mossburn Distillers (Marussia Beverages) acquires the project in 2012 to realize his vision.",
        "ru": "После смерти Иэна Нобла в 2010 году компания Mossburn Distillers (Marussia Beverages) в 2012 выкупает проект для его реализации.",
        "uk": "Після смерті Іена Нобла у 2010 році компанія Mossburn Distillers (Marussia Beverages) у 2012 викуповує проєкт для його втілення."
      }
    },
    {
      "id": "restoration-starts-2014",
      "badge": null,
      "title": {
        "en": "Restoration of the historic steading",
        "ru": "Реставрация каменного двора",
        "uk": "Реставрація кам'яного двору"
      },
      "subtitle": "",
      "dateOrYear": "2014",
      "description": {
        "en": "Major £5m+ restoration of the 19th-century stone steading begins under conservation architects Simpson & Brown.",
        "ru": "Старт реставрации каменного двора XIX века по проекту Simpson & Brown (бюджет более £5 млн).",
        "uk": "Старт реставрації кам'яного двору XIX століття за проєктом Simpson & Brown (бюджет понад £5 млн)."
      }
    },
    {
      "id": "forsyths-equipment-2016",
      "badge": null,
      "title": {
        "en": "Bespoke Forsyths equipment installed",
        "ru": "Установка оборудования Forsyths",
        "uk": "Встановлення обладнання Forsyths"
      },
      "subtitle": "",
      "dateOrYear": "2016",
      "description": {
        "en": "Forsyths of Rothes manufactures and installs two custom copper pot stills and eight traditional Douglas fir washbacks.",
        "ru": "Компания Forsyths of Rothes устанавливает два индивидуальных медных куба и восемь бродильных чанов из дугласовой пихты.",
        "uk": "Компанія Forsyths of Rothes встановлює два індивідуальні мідні куби та вісім бродильних чанів із дугласової ялиці."
      }
    },
    {
      "id": "distillation-begins-2017",
      "badge": null,
      "title": {
        "en": "Distillation begins after 187 years",
        "ru": "Запуск дистилляции на Скае",
        "uk": "Запуск дистиляції на Скаї"
      },
      "subtitle": "",
      "dateOrYear": "Jan 2017",
      "description": {
        "en": "Skye's second legal distillery begins distilling (500,000L capacity) under Whisky Maker Neil Macleod Mathieson, training local Journeyman distillers.",
        "ru": "Спустя 187 лет после Talisker запускается вторая дистиллерия на Скае (500 тыс. л/год) под руководством Нила Маклауда Мэтисона.",
        "uk": "Через 187 років після Talisker запускається друга дистилерія на Скаї (500 тис. л/рік) під керівництвом Ніла Маклауда Метісона."
      }
    },
    {
      "id": "visitor-centre-goaty-2018-2019",
      "badge": null,
      "title": {
        "en": "Visitor Centre & Goaty mascot",
        "ru": "Визит-центр и талисман Goaty",
        "uk": "Візит-центр та талісман Goaty"
      },
      "subtitle": "",
      "dateOrYear": "2018–2019",
      "description": {
        "en": "Opening of the Visitor Centre, café, and local craft shop; in April 2019 the distillery adopts a young goat named Goaty as its mascot.",
        "ru": "Открытие Центра посетителей с кафе и магазином ремесленников. В апреле 2019 года козленок Goaty становится талисманом винокурни.",
        "uk": "Відкриття Центру відвідувачів із кафе та крамницею ремісників. У квітні 2019 року козеня Goaty стає талісманом винокурні."
      }
    },
    {
      "id": "legacy-2017-debut-feb-2021",
      "badge": null,
      "title": {
        "en": "Inaugural Legacy Series 2017",
        "ru": "Дебют Torabhaig Legacy 2017",
        "uk": "Дебют Torabhaig Legacy 2017"
      },
      "subtitle": "",
      "dateOrYear": "Feb 2021",
      "description": {
        "en": "Inaugural limited release of Torabhaig Legacy Series 2017 (55–60 ppm), introducing the distillery's signature 'Smoke with Taste' philosophy.",
        "ru": "Дебют первого виски Torabhaig Legacy Series 2017 (55–60 ppm), воплотившего философию мягкого торфа «Smoke with Taste».",
        "uk": "Дебют першого віскі Torabhaig Legacy Series 2017 (55–60 ppm), що втілив філософію м'якого торфу «Smoke with Taste»."
      }
    },
    {
      "id": "allt-gleann-summer-2021",
      "badge": null,
      "title": {
        "en": "Legacy Chapter 2: Allt Gleann",
        "ru": "Вторая глава: Allt Gleann",
        "uk": "Другий розділ: Allt Gleann"
      },
      "subtitle": "",
      "dateOrYear": "Summer 2021",
      "description": {
        "en": "Release of Allt Gleann (46% ABV), the second chapter in the Legacy Series, followed later by a Batch Strength edition.",
        "ru": "Выпуск второй главы серии Legacy — Allt Gleann (46% ABV), за которой позже следует версия бочковой крепости Batch Strength.",
        "uk": "Випуск другого розділу серії Legacy — Allt Gleann (46% ABV), за якою пізніше слідує версія бочкової міцності Batch Strength."
      }
    },
    {
      "id": "national-museum-scotland-2022",
      "badge": null,
      "title": {
        "en": "National Museum of Scotland collection",
        "ru": "Коллекция Национального музея",
        "uk": "Колекція Національного музею"
      },
      "subtitle": "",
      "dateOrYear": "2022",
      "description": {
        "en": "The National Museum of Scotland adds Torabhaig bottles to its permanent collection as a symbol of 21st-century whisky renaissance.",
        "ru": "Национальный музей Шотландии отбирает бутылки Torabhaig в постоянную коллекцию как символ ренессанса шотландского виски XXI века.",
        "uk": "Національний музей Шотландії відбирає пляшки Torabhaig до постійної колекції як символ ренесансу шотландського віскі XXI століття."
      }
    },
    {
      "id": "cnoc-na-moine-mar-2024",
      "badge": null,
      "title": {
        "en": "Legacy Chapter 3: Cnoc Na Mòine",
        "ru": "Третья глава: Cnoc Na Mòine",
        "uk": "Третій розділ: Cnoc Na Mòine"
      },
      "subtitle": "",
      "dateOrYear": "Mar 2024",
      "description": {
        "en": "Release of Cnoc Na Mòine (bourbon, Oloroso, and PX sherry casks), winning a Gold Medal at the San Francisco World Spirits Competition.",
        "ru": "Выход третьей главы серии Legacy — Cnoc Na Mòine (бочки бурбона, Oloroso и PX), завоевавшей золото на конкурсе SFWSC.",
        "uk": "Вихід третього розділу серії Legacy — Cnoc Na Mòine (бочки бурбону, Oloroso та PX), що здобув золото на конкурсі SFWSC."
      }
    },
    {
      "id": "sound-of-sleat-2025",
      "badge": null,
      "title": {
        "en": "Legacy Chapter 4: Sound of Sleat",
        "ru": "Финал Legacy: Sound of Sleat",
        "uk": "Фінал Legacy: Sound of Sleat"
      },
      "subtitle": "",
      "dateOrYear": "2025",
      "description": {
        "en": "Release of the final Legacy chapter, Sound of Sleat (78 ppm malt, virgin American oak & bourbon casks), ranked #9 in Whisky Advocate Top 20.",
        "ru": "Релиз финальной главы Legacy — Sound of Sleat (78 ppm, свежий американский дуб и бурбон), занявший 9-е место в Whisky Advocate Top 20.",
        "uk": "Реліз фінального розділу Legacy — Sound of Sleat (78 ppm, свіжий американський дуб та бурбон), що посів 9-те місце у Whisky Advocate Top 20."
      }
    },
    {
      "id": "torabhaig-taigh-apr-2026",
      "badge": null,
      "title": {
        "en": "Torabhaig Taigh & Whisky of the Year",
        "ru": "Torabhaig Taigh — Виски года",
        "uk": "Torabhaig Taigh — Віскі року"
      },
      "subtitle": "",
      "dateOrYear": "Apr 2026",
      "description": {
        "en": "Launch of Torabhaig Taigh, the first permanent core single malt, named Whisky Advocate's #1 Whisky of the Year (96 points).",
        "ru": "Запуск первого регулярного виски Torabhaig Taigh, получившего высший титул «Виски года» (№1, 96 баллов) по версии Whisky Advocate.",
        "uk": "Запуск першого регулярного віскі Torabhaig Taigh, що отримав найвищий титул «Віскі року» (№1, 96 балів) за версією Whisky Advocate."
      }
    },
    {
      "id": "distillers-series-aug-sep-2026",
      "badge": null,
      "title": {
        "en": "The Distillers' Series launch",
        "ru": "Запуск The Distillers' Series",
        "uk": "Запуск The Distillers' Series"
      },
      "subtitle": "",
      "dateOrYear": "Aug–Sep 2026",
      "description": {
        "en": "Young distillers take creative control to release limited cask-strength editions: Iona's First Edition (60.9% ABV) and Niall's First Edition (59.3% ABV).",
        "ru": "Молодые дистиллеры получают творческий контроль: выходят релизы бочковой крепости Iona's First Edition и Niall's First Edition.",
        "uk": "Молоді дистилери отримують творчий контроль: виходять релізи бочкової міцності Iona's First Edition та Niall's First Edition."
      }
    },
    {
      "id": "jedburgh-complex-2026",
      "badge": null,
      "title": {
        "en": "Jedburgh maturation & bottling hub",
        "ru": "Комплекс в Шотландских границах",
        "uk": "Комплекс у Шотландських кордонах"
      },
      "subtitle": "",
      "dateOrYear": "2026",
      "description": {
        "en": "Parent company Mossburn Distillers completes a major 50-acre maturation, blending, and bottling facility near Jedburgh to support Torabhaig.",
        "ru": "Mossburn Distillers завершает строительство комплекса на 50 акров возле Джедборо для выдержки и розлива спиртов Torabhaig.",
        "uk": "Mossburn Distillers завершує будівництво комплексу на 50 акрів біля Джедборо для витримки та розливу спиртів Torabhaig."
      }
    },
    {
      "id": "tenth-anniversary-10yo-2027",
      "badge": null,
      "title": {
        "en": "10th Anniversary & Torabhaig 10 YO",
        "ru": "10-летие и Torabhaig 10 Year Old",
        "uk": "10-річчя та Torabhaig 10 Year Old"
      },
      "subtitle": "",
      "dateOrYear": "2027",
      "description": {
        "en": "Celebrating 10 years of distillation (2017–2027), culminating the Legacy Series with the long-awaited Torabhaig 10 Year Old.",
        "ru": "10-летний юбилей дистилляции и кульминация серии Legacy — долгожданный выпуск первого виски с возрастом Torabhaig 10 Year Old.",
        "uk": "10-річний ювілей дистиляції та кульмінація серії Legacy — довгоочікуваний випуск першого віскі із віком Torabhaig 10 Year Old."
      }
    }
  ]
}
$torabhaig_data$::jsonb;
    existing_type text;
    existing_schema jsonb;
BEGIN
    SELECT id INTO STRICT torabhaig_id
    FROM distilleries
    WHERE lower(name) LIKE '%torabhaig%';

    IF jsonb_typeof(timeline->'steps') <> 'array' OR jsonb_array_length(timeline->'steps') <> 19 THEN
        RAISE EXCEPTION 'Expected 19 Torabhaig timeline steps';
    END IF;

    SELECT type, schema_data INTO existing_type, existing_schema
    FROM infographics WHERE distillery_id = torabhaig_id FOR UPDATE;
    IF FOUND THEN
        IF existing_type <> 'timeline' OR existing_schema <> timeline THEN
            RAISE EXCEPTION 'Torabhaig already has a different infographic; refusing to overwrite';
        END IF;
    ELSE
        INSERT INTO infographics (id, title, type, schema_data, distillery_id, created_at, updated_at)
        VALUES (gen_random_uuid(), 'Torabhaig History', 'timeline', timeline, torabhaig_id, now(), now());
    END IF;
END $seed$;

COMMIT;

SELECT i.id, i.distillery_id, i.type, jsonb_array_length(i.schema_data->'steps') AS steps
FROM infographics i JOIN distilleries d ON d.id = i.distillery_id
WHERE lower(d.name) LIKE '%torabhaig%';
