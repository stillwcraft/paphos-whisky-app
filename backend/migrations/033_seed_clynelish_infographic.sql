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
    clynelish_id integer;
    timeline jsonb := $clynelish_data$
{
  "steps": [
    {
      "id": "founding-1819",
      "badge": null,
      "title": {
        "en": "Original distillery founded",
        "ru": "Основание оригинальной винокурни",
        "uk": "Заснування оригінальної винокурні"
      },
      "subtitle": "",
      "dateOrYear": "1819",
      "description": {
        "en": "The Marquess of Stafford founds the original distillery in Brora to create a legal barley market and curb illicit distilling.",
        "ru": "Маркиз Стаффорд основывает оригинальную винокурню в Броре для легального сбыта местного ячменя и борьбы с подпольным самогоноварением.",
        "uk": "Маркіз Стаффорд засновує оригінальну винокурню у Брорі для легального збуту місцевого ячменю та боротьби з підпільним самогоноварінням."
      }
    },
    {
      "id": "production-starts-1820",
      "badge": null,
      "title": {
        "en": "Production begins",
        "ru": "Запуск производства",
        "uk": "Запуск виробництва"
      },
      "subtitle": "",
      "dateOrYear": "1820",
      "description": {
        "en": "James Harper becomes the first manager, drawing water from the gold-bearing Clynemilton Burn.",
        "ru": "Запуск производства под управлением Джеймса Харпера на воде из ручья Клайнемилтон, протекающего через золотоносные породы.",
        "uk": "Запуск виробництва під керівництвом Джеймса Харпера на воді зі струмка Клайнемілтон, що протікає крізь золотоносні породи."
      }
    },
    {
      "id": "early-tenants-1827-1846",
      "badge": null,
      "title": {
        "en": "Building a reputation",
        "ru": "Формирование репутации",
        "uk": "Формування репутації"
      },
      "subtitle": "",
      "dateOrYear": "1827–1846",
      "description": {
        "en": "Successive tenants, including John Matheson and Andrew Ross, establish Clynelish's reputation for exceptional spirit quality.",
        "ru": "Смена нескольких арендаторов (Джон Мэтесон, Эндрю Росс). Винокурня завоевывает репутацию производителя исключительного спирта.",
        "uk": "Зміна кількох орендарів (Джон Метесон, Ендрю Росс). Винокурня здобуває репутацію виробника виняткового спирту."
      }
    },
    {
      "id": "george-lawson-era-1846-1896",
      "badge": null,
      "title": {
        "en": "George Lawson's golden age",
        "ru": "«Золотой век» Джорджа Лоусона",
        "uk": "«Золотий вік» Джорджа Лоусона"
      },
      "subtitle": "",
      "dateOrYear": "1846–1896",
      "description": {
        "en": "During George Lawson's 50-year tenure, Clynelish becomes one of Scotland's most prestigious whiskies, sold largely to private clients and elite clubs.",
        "ru": "За 50 лет управления Джорджа Лоусона Clynelish становится одним из самых престижных виски Шотландии для частных клиентов и элитных клубов.",
        "uk": "За 50 років управління Джорджа Лоусона Clynelish стає одним із найпрестижніших віскі Шотландії для приватних клієнтів та елітних клубів."
      }
    },
    {
      "id": "alfred-barnard-visit-1886",
      "badge": null,
      "title": {
        "en": "Alfred Barnard's acclaim",
        "ru": "Визит Альфреда Барнарда",
        "uk": "Візит Альфреда Барнарда"
      },
      "subtitle": "",
      "dateOrYear": "1886",
      "description": {
        "en": "Whisky chronicler Alfred Barnard visits and notes that demand is so high stocks are sold before fully maturing.",
        "ru": "Виски-критик Альфред Барнард отмечает, что спрос на Clynelish настолько велик, что запасы раскупаются еще до полного созревания.",
        "uk": "Віскі-критик Альфред Барнард зазначає, що попит на Clynelish настільки великий, що запаси розкуповуються ще до повного дозрівання."
      }
    },
    {
      "id": "ainslie-risk-rebuild-1896",
      "badge": null,
      "title": {
        "en": "Ainslie & Risk reconstruction",
        "ru": "Реконструкция Ainslie и Риска",
        "uk": "Реконструкція Ainslie та Ріска"
      },
      "subtitle": "",
      "dateOrYear": "1896",
      "description": {
        "en": "James Ainslie & Co. and John Risk acquire the distillery after Lawson's death, building new warehouses and expanding capacity.",
        "ru": "После смерти Лоусона винокурню выкупают James Ainslie & Co. и Джон Риск, строят новые склады и расширяют перегонный цех.",
        "uk": "Після смерті Лоусона винокурню викуповують James Ainslie & Co. та Джон Ріск, будують нові склади та розширюють перегонний цех."
      }
    },
    {
      "id": "dcl-stake-1912",
      "badge": null,
      "title": {
        "en": "DCL acquires 50% stake",
        "ru": "DCL выкупает 50% акций",
        "uk": "DCL викуповує 50% акцій"
      },
      "subtitle": "",
      "dateOrYear": "1912",
      "description": {
        "en": "Following James Ainslie & Co.'s liquidation, The Distillers Company Limited (DCL) buys 50% of Clynelish alongside John Risk.",
        "ru": "После банкротства James Ainslie & Co. 50% акций винокурни выкупает гигант DCL, а вторые 50% остаются у Джона Риска.",
        "uk": "Після банкрутства James Ainslie & Co. 50% акцій винокурні викуповує гігант DCL, а другі 50% залишаються у Джона Ріска."
      }
    },
    {
      "id": "dcl-full-control-1925-1930",
      "badge": null,
      "title": {
        "en": "Full DCL ownership",
        "ru": "Полный контроль DCL",
        "uk": "Повний контроль DCL"
      },
      "subtitle": "",
      "dateOrYear": "1925–1930",
      "description": {
        "en": "After John Risk's death in 1925, DCL gradually acquires his shares, gaining 100% control via Scottish Malt Distillers by 1930.",
        "ru": "После смерти Джона Риска его доля переходит к DCL, и к 1930 году концерн получает 100% контроль над Clynelish.",
        "uk": "Після смерті Джона Ріска його частка переходить до DCL, і до 1930 року концерн отримує 100% контроль над Clynelish."
      }
    },
    {
      "id": "depression-closure-1931-1939",
      "badge": null,
      "title": {
        "en": "Depression & Prohibition closure",
        "ru": "Консервация в 1930-х",
        "uk": "Консервація у 1930-х"
      },
      "subtitle": "",
      "dateOrYear": "1931–1939",
      "description": {
        "en": "Production is mothballed for eight years due to the Great Depression and US Prohibition.",
        "ru": "Производство законсервировано на восемь лет из-за Великой депрессии и «сухого закона» в США.",
        "uk": "Виробництво законсервовано на вісім років через Велику депресію та «сухий закон» у США."
      }
    },
    {
      "id": "ww2-shutdown-1941-1945",
      "badge": null,
      "title": {
        "en": "Wartime shutdown",
        "ru": "Остановка в годы войны",
        "uk": "Зупинка в роки війни"
      },
      "subtitle": "",
      "dateOrYear": "1941–1945",
      "description": {
        "en": "Distilling halts again during World War II due to strict government restrictions on barley usage.",
        "ru": "Повторная остановка винокурни во время Второй мировой войны из-за жестких государственных квот на ячмень.",
        "uk": "Повторна зупинка винокурні під час Другої світової війни через жорсткі державні квоти на ячмінь."
      }
    },
    {
      "id": "electrification-steam-1960",
      "badge": null,
      "title": {
        "en": "Electricity & steam heating",
        "ru": "Электрификация и паровой обогрев",
        "uk": "Електрифікація та паровий обігрів"
      },
      "subtitle": "",
      "dateOrYear": "1960",
      "description": {
        "en": "Electricity is installed at the distillery, soon followed by converting the stills from direct coal firing to steam heating.",
        "ru": "На винокурне проводят электричество, а прямой угольный обогрев кубов заменяют на паровой.",
        "uk": "На винокурні проводять електрику, а прямий вугільний обігрів кубів замінюють на паровий."
      }
    },
    {
      "id": "new-clynelish-built-1967-1968",
      "badge": null,
      "title": {
        "en": "New Clynelish distillery built",
        "ru": "Строительство нового завода",
        "uk": "Будівництво нового заводу"
      },
      "subtitle": "",
      "dateOrYear": "1967–1968",
      "description": {
        "en": "DCL builds a modern 6-still distillery across the road, replicating the old still shapes to preserve the signature waxy character.",
        "ru": "Через дорогу от старого завода DCL строит новую винокурню с 6 кубами, точно копирующими форму старых для сохранения воскового стиля.",
        "uk": "Через дорогу від старого заводу DCL будує нову винокурню з 6 кубами, що точно копіюють форму старих для збереження воскового стилю."
      }
    },
    {
      "id": "clynelish-a-and-b-1968-1969",
      "badge": null,
      "title": {
        "en": "Clynelish A and Clynelish B",
        "ru": "Разделение на Clynelish A и B",
        "uk": "Поділ на Clynelish A та B"
      },
      "subtitle": "",
      "dateOrYear": "1968–1969",
      "description": {
        "en": "The original distillery reopens in May 1969 to produce peated malt during Islay shortages; the sites are dubbed Clynelish A and B.",
        "ru": "Старый завод перезапускают для выпуска торфяного спирта из-за дефицита на Айлее; заводы называют Clynelish A и Clynelish B.",
        "uk": "Старий завод перезапускають для випуску торф'яного спирту через дефіцит на Айлеї; заводи називають Clynelish A та Clynelish B."
      }
    },
    {
      "id": "renamed-brora-1975",
      "badge": null,
      "title": {
        "en": "Original site becomes Brora",
        "ru": "Переименование старой в Brora",
        "uk": "Перейменування старої на Brora"
      },
      "subtitle": "",
      "dateOrYear": "1975",
      "description": {
        "en": "Under SWA rules, the 1819 distillery is officially renamed Brora, while the 1967 facility retains the Clynelish name.",
        "ru": "По правилам SWA историческая винокурня 1819 года переименовывается в Brora, а имя Clynelish закрепляется за новым заводом.",
        "uk": "За правилами SWA історична винокурня 1819 року перейменовується на Brora, а ім'я Clynelish закріплюється за новим заводом."
      }
    },
    {
      "id": "brora-closes-1983",
      "badge": null,
      "title": {
        "en": "Brora closes in Whisky Loch",
        "ru": "Закрытие Brora",
        "uk": "Закриття Brora"
      },
      "subtitle": "",
      "dateOrYear": "1983",
      "description": {
        "en": "Amid the 'Whisky Loch' overproduction crisis, DCL closes Brora, leaving the newer Clynelish as the sole operating distillery on site.",
        "ru": "В разгар кризиса перепроизводства DCL закрывает Brora. Новый Clynelish остается единственным действующим заводом на площадке.",
        "uk": "У розпал кризи перевиробництва DCL закриває Brora. Новий Clynelish залишається єдиним діючим заводом на майданчику."
      }
    },
    {
      "id": "gold-label-cult-status-1980s-1990s",
      "badge": null,
      "title": {
        "en": "Gold Label heart & cult following",
        "ru": "Сердце Gold Label и культовый статус",
        "uk": "Серце Gold Label та культовий статус"
      },
      "subtitle": "",
      "dateOrYear": "1980s–1990s",
      "description": {
        "en": "Clynelish becomes the core of Johnnie Walker Gold Label while independent bottlings build a cult following for its beeswax profile.",
        "ru": "Спирты Clynelish становятся основой Johnnie Walker Gold Label, а независимые релизы формируют культ вокруг его медово-воскового стиля.",
        "uk": "Спирти Clynelish стають основою Johnnie Walker Gold Label, а незалежні релізи формують культ навколо його медово-воскового стилю."
      }
    },
    {
      "id": "flora-and-fauna-1991",
      "badge": null,
      "title": {
        "en": "Flora & Fauna 14 Year Old",
        "ru": "Релиз 14 YO в Flora & Fauna",
        "uk": "Реліз 14 YO у Flora & Fauna"
      },
      "subtitle": "",
      "dateOrYear": "1991",
      "description": {
        "en": "Clynelish 14 Year Old debuts as an official regular bottling in United Distillers' celebrated Flora & Fauna series.",
        "ru": "Первый регулярный официальный розлив новой эры: Clynelish 14 Year Old выходит в знаменитой серии Flora & Fauna.",
        "uk": "Перший регулярний офіційний розлив нової ери: Clynelish 14 Year Old виходить у знаменитій серії Flora & Fauna."
      }
    },
    {
      "id": "diageo-formed-1997",
      "badge": null,
      "title": {
        "en": "Formation of Diageo",
        "ru": "Образование концерна Diageo",
        "uk": "Утворення концерну Diageo"
      },
      "subtitle": "",
      "dateOrYear": "1997",
      "description": {
        "en": "Guinness (United Distillers) and Grand Metropolitan merge to create Diageo, Clynelish's current owner.",
        "ru": "В результате слияния Guinness и Grand Metropolitan образуется корпорация Diageo — нынешний владелец винокурни.",
        "uk": "У результаті злиття Guinness та Grand Metropolitan утворюється корпорація Diageo — нинішній власник винокурні."
      }
    },
    {
      "id": "wildcat-rebrand-2002",
      "badge": null,
      "title": {
        "en": "Wildcat emblem & Classic Malts",
        "ru": "Ребрендинг и дикая кошка",
        "uk": "Ребрендинг та дика кішка"
      },
      "subtitle": "",
      "dateOrYear": "2002",
      "description": {
        "en": "Clynelish 14 YO joins the Classic Malts Selection, introducing the Scottish Wildcat emblem honoring the Sutherland clan crest.",
        "ru": "Clynelish 14 YO переходит в линейку Hidden / Classic Malts, а на этикетке появляется символ шотландской дикой кошки.",
        "uk": "Clynelish 14 YO переходить до лінійки Hidden / Classic Malts, а на етикетці з'являється символ шотландської дикої кішки."
      }
    },
    {
      "id": "distillers-edition-2009",
      "badge": null,
      "title": {
        "en": "Distillers Edition debut",
        "ru": "Дебют Distillers Edition",
        "uk": "Дебют Distillers Edition"
      },
      "subtitle": "",
      "dateOrYear": "2009",
      "description": {
        "en": "Launch of the annual Clynelish Distillers Edition, finished in dry Oloroso Seco sherry casks.",
        "ru": "Дебют ежегодного релиза Clynelish Distillers Edition с финишной довыдержкой в бочках из-под сухого хереса Oloroso Seco.",
        "uk": "Дебют щорічного релізу Clynelish Distillers Edition із фінішною довитримкою у бочках з-під сухого хересу Oloroso Seco."
      }
    },
    {
      "id": "select-reserve-2014",
      "badge": null,
      "title": {
        "en": "Select Reserve Special Release",
        "ru": "Релиз Select Reserve",
        "uk": "Реліз Select Reserve"
      },
      "subtitle": "",
      "dateOrYear": "2014",
      "description": {
        "en": "Release of Clynelish Select Reserve, the distillery's first No Age Statement expression in Diageo's Special Releases.",
        "ru": "Выпуск первого релиза без указания возраста Clynelish Select Reserve в престижной серии Diageo Special Releases.",
        "uk": "Випуск першого релізу без зазначення віку Clynelish Select Reserve у престижній серії Diageo Special Releases."
      }
    },
    {
      "id": "waxy-secret-maintenance-2016",
      "badge": null,
      "title": {
        "en": "Maintenance & the waxy secret",
        "ru": "Секрет «воскового» вкуса",
        "uk": "Секрет «воскового» смаку"
      },
      "subtitle": "",
      "dateOrYear": "2016",
      "description": {
        "en": "Major still maintenance highlights the secret behind Clynelish's waxy texture: preserved wax buildup inside the feints receiver.",
        "ru": "Во время техобслуживания подтверждается секрет воскового стиля: особый налет на стенках резервуара хвостовых фракций, который не счищают.",
        "uk": "Під час техобслуговування підтверджується секрет воскового стилю: особливий наліт на стінках резервуара хвостових фракцій, який не зчищають."
      }
    },
    {
      "id": "four-corners-2018",
      "badge": null,
      "title": {
        "en": "Highland Home of Johnnie Walker",
        "ru": "Дом Хайленда для Johnnie Walker",
        "uk": "Дім Хайленду для Johnnie Walker"
      },
      "subtitle": "",
      "dateOrYear": "2018",
      "description": {
        "en": "Selected as the official Highland home in Diageo's £185m Four Corners of Johnnie Walker whisky tourism investment program.",
        "ru": "Clynelish выбирают официальным «домом Хайленда» в инвестиционной программе Four Corners of Johnnie Walker (£185 млн).",
        "uk": "Clynelish обирають офіційним «домом Хайленду» в інвестиційній програмі Four Corners of Johnnie Walker (£185 млн)."
      }
    },
    {
      "id": "visitor-centre-brora-2021",
      "badge": null,
      "title": {
        "en": "New Visitor Centre & Brora rebirth",
        "ru": "Новый визит-центр и запуск Brora",
        "uk": "Новий візит-центр та запуск Brora"
      },
      "subtitle": "",
      "dateOrYear": "2021",
      "description": {
        "en": "A modern Visitor Centre opens as capacity reaches ~4.8m liters/year, coinciding with Brora's rebirth across the road.",
        "ru": "Открытие нового Центра посетителей и рост мощности до 4,8 млн л/год одновременно с возрождением Brora через дорогу.",
        "uk": "Відкриття нового Центру відвідувачів та зростання потужності до 4,8 млн л/рік одночасно з відродженням Brora через дорогу."
      }
    },
    {
      "id": "special-releases-2022-2025",
      "badge": null,
      "title": {
        "en": "Experimental Special Releases",
        "ru": "Экспериментальные релизы",
        "uk": "Експериментальні релізи"
      },
      "subtitle": "",
      "dateOrYear": "2022–2025",
      "description": {
        "en": "Diageo Special Releases feature Clynelish 12 YO (2022), 10 YO The Jazz Crescendo (2023), and Waxen Sun (2025).",
        "ru": "Яркие релизы в серии Diageo Special Releases: Clynelish 12 YO (2022), 10 YO The Jazz Crescendo (2023) и Waxen Sun (2025).",
        "uk": "Яскраві релізи у серії Diageo Special Releases: Clynelish 12 YO (2022), 10 YO The Jazz Crescendo (2023) та Waxen Sun (2025)."
      }
    },
    {
      "id": "visitor-centre-closure-2026",
      "badge": null,
      "title": {
        "en": "Visitor Centre closes",
        "ru": "Закрытие Центра посетителей",
        "uk": "Закриття Центру відвідувачів"
      },
      "subtitle": "",
      "dateOrYear": "2026",
      "description": {
        "en": "Diageo closes the Clynelish Visitor Centre in March 2026 amid market cost optimizations, while full-scale whisky production continues.",
        "ru": "В марте 2026 года Diageo закрывает туристический центр Clynelish для оптимизации расходов, сохраняя производство в полном объеме.",
        "uk": "У березні 2026 року Diageo закриває туристичний центр Clynelish для оптимізації витрат, зберігаючи виробництво у повному обсязі."
      }
    },
    {
      "id": "waxy-benchmark-2027",
      "badge": null,
      "title": {
        "en": "Benchmark of waxy Highland malt",
        "ru": "Эталон воскового стиля Хайленда",
        "uk": "Еталон воскового стилю Хайленду"
      },
      "subtitle": "",
      "dateOrYear": "2027",
      "description": {
        "en": "Clynelish remains a strategic pillar for Diageo and the gold standard for waxy, honeyed, fruit-forward Highland single malt.",
        "ru": "Clynelish остаётся стратегической винокурней Diageo и мировым эталоном воскового, фруктово-медового стиля Хайленда.",
        "uk": "Clynelish залишається стратегічною винокурнею Diageo та світовим еталоном воскового, фруктово-медового стилю Хайленду."
      }
    }
  ]
}
$clynelish_data$::jsonb;
    existing_type text;
    existing_schema jsonb;
BEGIN
    SELECT id INTO STRICT clynelish_id
    FROM distilleries
    WHERE lower(name) LIKE '%clynelish%';

    IF jsonb_typeof(timeline->'steps') <> 'array' OR jsonb_array_length(timeline->'steps') <> 27 THEN
        RAISE EXCEPTION 'Expected 27 Clynelish timeline steps';
    END IF;

    SELECT type, schema_data INTO existing_type, existing_schema
    FROM infographics WHERE distillery_id = clynelish_id FOR UPDATE;
    IF FOUND THEN
        IF existing_type <> 'timeline' OR existing_schema <> timeline THEN
            RAISE EXCEPTION 'Clynelish already has a different infographic; refusing to overwrite';
        END IF;
    ELSE
        INSERT INTO infographics (id, title, type, schema_data, distillery_id, created_at, updated_at)
        VALUES (gen_random_uuid(), 'Clynelish History', 'timeline', timeline, clynelish_id, now(), now());
    END IF;
END $seed$;

COMMIT;

SELECT i.id, i.distillery_id, i.type, jsonb_array_length(i.schema_data->'steps') AS steps
FROM infographics i JOIN distilleries d ON d.id = i.distillery_id
WHERE lower(d.name) LIKE '%clynelish%';
