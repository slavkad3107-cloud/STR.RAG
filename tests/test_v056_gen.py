"""v0.56 — ГЕНЕРАЦИЯ РАЗДЕЛА по приёмке Т7 (прогон 5, 28.10.2026): сторож чисел, значения одного пускового
комплекса, значения тома самого раздела (период), повторный запрос при «недостаточно», правила промпта и проверки
кодом (ИЗА, ‰), подсказки линейного объекта, ссылки на файлы базы, служебные остатки, форма docx (Заголовки 1–3).
ИИ везде — заглушка chat; данные — синтетика по образцу объекта ОПОЧКА."""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
pytestmark = pytest.mark.usefixtures("opochka_title_pks")   # v0.62 (A-10): ПК томов — по титулам Опочки


@pytest.fixture()
def G():
    from pmoos.pipeline import section_gen
    return section_gen


# ─────────────── 1. Сторож чисел ───────────────
CTX = ("[Раздел ПД №3_ТКР.АД_том 3.1.1.pdf, стр. 24] Протяжённость участка ПК 1 составляет 7,3 км. "
       "[Раздел ПД №3_ТКР.АД_том 3.1.2.pdf, стр. 22] Протяжённость 5,92 км. "
       "[Раздел ПД №3_ТКР.АД_том 3.1.3.pdf, стр. 23] Протяжённость 3,82705 км. "
       "[Раздел ПД №6_ООС_том 6.1.pdf, стр. 95] Отходы (мусор) от строительных и ремонтных работ 0,57067 т, "
       "ставка 663,2 руб./т, коэффициент 1,19, плата 450,38 руб. Лом бетонных изделий 147,69 т, плата 116 558,13 руб. "
       "[Раздел ПД №6_ООС_том 6.3.pdf, стр. 35] 0703 Бенз/а/пирен ПДК с/с 0,000001 1 1,2721000E- 08 4,011700E-07 "
       "Численность работающих 48 чел.")


def test_number_watchdog_marks_invented_totals_keeps_supported(G):
    text = ("Протяжённость ПК 1 — 7,3 км [Раздел ПД №3_ТКР.АД_том 3.1.1.pdf, стр. 24], ПК 3 — 3,827 км.\n"
            "Полная реконструкция участка длиной ≈ 16,9 км (сумма протяжённостей всех ПК).\n"
            "Итоговые суммы: — ПК 1 – 125 951,92 руб.;\n"
            "| Наименование | Количество, т | Ставка | Платёж, руб. |\n|---|---|---|---|\n"
            "| Отходы (мусор) от строительных и ремонтных работ | 0,57067 | 663,2 | 450,38 |\n"
            "| Лом бетонных изделий | 147,69 | 663,2 | 116 558,13 |\n"
            "| Итого | — | — | 125 951,92 |\n\n"
            "| Вещество | Выброс, г/с |\n|---|---|\n"
            "| Бенз(а)пирен (0703) | 1,2721 × 10⁻⁸ г/с |\n| Бенз(а)пирен (0703) | 2,1 × 10⁻⁷ г/с |\n"
            "Численность работающих ПК 3 — 48 чел.")
    m = G.mark_unsupported_numbers(text, CTX)
    lines = m.split("\n")
    assert "◈" not in lines[0]                                   # 7,3 км — в источнике; 3,827 — округление 3,82705
    assert "число 16,9 км не найдено" in lines[1] and "итог или пересчёт" in lines[1]
    # «ПК 1 – 125 951,92»: номер ПК не съедает начало суммы
    assert "число 125 951,92 руб не найдено" in lines[2]
    rows = {l.split("|")[1].strip(): l for l in lines if l.count("|") >= 2}
    assert "◈" not in rows["Отходы (мусор) от строительных и ремонтных работ"]
    assert "◈" not in rows["Лом бетонных изделий"]               # 116 558,13 с разрядами — найдено
    assert "125 951,92 ◈ число не найдено в источниках (похоже на итог ИИ)" in rows["Итого"]
    bp = [l for l in lines if l.startswith("| Бенз(а)пирен")]
    assert "◈" not in bp[0]                                       # «1,2721000E- 08» в PDF = 1,2721 × 10⁻⁸
    assert "2,1 × 10⁻⁷ г/с ◈ число не найдено в источниках |" in bp[1]
    assert "(0703) ◈" not in m                                    # код вещества — не значение
    assert "◈" not in lines[-1]
    assert G.mark_unsupported_numbers(text, "") == text           # нет контекста — не судим


def test_number_watchdog_ignores_refs_dates_codes(G):
    ctx = "[ИЭИ.pdf, стр. 38] Коэффициент A = 160. Скорость ветра 7 м/с. Выброс 0,0824082 г/с."
    text = ("Коэффициент A = 160, скорость ветра 7 м/с [ИЭИ.pdf, стр. 38] (СП 131.13330.2020, ГОСТ 17.5.3.04-83, "
            "приказ № 238 от 06.05.2020, табл. 3, 5, км 35+200, код ФККО 7 33 100 01 72 4).")
    assert G.mark_unsupported_numbers(text, ctx) == text
    # нумерация строк и коды в колонках «№ п/п», «Код» — не значения
    tbl = "| № п/п | Код | Вещество | Выброс, г/с |\n|---|---|---|---|\n| 12 | 2732 | Керосин | 0,0824082 |"
    assert G.mark_unsupported_numbers(tbl, ctx) == tbl


# ─────────────── 2. Значения одного пускового комплекса ───────────────
PKV = [("200455", "м²", "3", "2.3"), ("50.96", "т/год", "3", "6.3")]


def test_pk_only_values_text_and_tables(G):
    t = ("Общая площадь земельного отвода составляет 200 455 м² [Раздел ПД №2_ППО_том 2.3.pdf, стр. 20].\n"
         "Объём отходов, образующихся в Пусковом комплексе 3, – 50,96 т/год [Раздел ПД №6_ООС_том 6.3.pdf, стр. 95].\n"
         "| Пусковой комплекс | Протяжённость, км | Площадь |\n|---|---|---|\n"
         "| ПК 3 (том 6.3) | 3,82705 | 200 455 |\n| Объект в целом | – | 200 455 (общая площадь) |")
    m = G.mark_pk_only_values(t, PKV).split("\n")
    assert "◈ ПРОВЕРИТЬ: 200 455 м² — показатель только пускового комплекса 3" in m[0]
    assert "◈" not in m[1]                     # «в Пусковом комплексе 3,» — ПК назван (запятая после номера)
    assert "(только ПК" not in m[4]            # строка ПК 3
    assert "200 455 (общая площадь) (только ПК 3)" in m[5]


def test_pk_token_and_indicator_lines(G, tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    assert G._pk_from_token("5.1.1.2") == "1"            # СВСУ ПК 1, а не ПК 2
    assert G._pk_from_token("2.3") == "3" and G._pk_from_token("3.1.3") == "3"
    # v0.62 (A-10): ПК — по титулу тома: ЖД «том 3.9» — III пусковой комплекс (раньше по номеру — «без ПК»)
    assert G._pk_from_token("3.9") == "3" and G._pk_from_token("10.2") is None
    from pmoos.projects import register_project
    register_project("ПокПК")
    G._corpus_pages("ПокПК", corpus=SimpleNamespace(
        texts=["Площадь полосы отвода составила 200455 м2 (20,05 га).",
               "Отходы при эксплуатации автомобильной дороги. 2 415 01 52 4 4 0,050 0,035 2 Отходы (мусор) от уборки "
               "полосы от- вода и придорожной полосы автомо- бильных дорог 7 39 911 01 72 4 4 81,54 50,96 Итого 4-го "
               "класса опасности 81,59 50,99"],
        payloads=[{"file": "Раздел ПД №2_ППО_том 2.3.pdf", "loc": "стр. 20"},
                  {"file": "Раздел ПД №6_ООС_том 6.3.pdf", "loc": "стр. 95 (таблица)"}]))
    quote, period = G._value_quote("ПокПК", "Раздел ПД №6_ООС_том 6.3.pdf", "стр. 95", "50.96")
    assert period == "эксплуатации" and quote.startswith("Отходы (мусор) от уборки полосы отвода")
    assert "автомобильных" in quote
    recs = [{"key": "area_plot", "label": "Площадь участка (землеотвода)", "value": "200455", "unit": "м²",
             "file": "Раздел ПД №2_ППО_том 2.3.pdf", "loc": "стр. 20", "section": "PPO", "pk": "3", "tok": "2.3",
             "own": False, "conflict": False, "source": "auto", "variants": []},
            {"key": "waste", "label": "Количество отходов", "value": "50.96", "unit": "т/год",
             "file": "Раздел ПД №6_ООС_том 6.3.pdf", "loc": "стр. 95", "section": "OOS", "pk": "3", "tok": "6.3",
             "own": True, "conflict": True, "source": "auto",
             "variants": [{"value": "109.5", "unit": "т/год", "file": "Раздел ПД №6_ООС_том 6.1.pdf", "loc": "стр. 98",
                           "pk": "1", "tok": "6.1", "own": True}]}]
    main = G._indicators_text("ПокПК", records=recs)
    # находка 2: метка ПК у значения одного ПК ВСЕГДА (conflict=False), со смыслом из источника
    assert "200 455 м²" in main and "только пусковой комплекс 3" in main and "Площадь полосы отвода" in main
    # находка 3: значение тома самого раздела (ООС) в основной промпт не идёт
    assert "50,96" not in main and "109,5" not in main
    tgt = G._indicators_text("ПокПК", for_target=True, records=recs)
    assert "50,96 т/год" in tgt and "из существующего тома ООС" in tgt and "период эксплуатации" in tgt
    assert "смысл в источнике: «Отходы (мусор) от уборки полосы отвода" in tgt
    app = "\n".join(G.indicators_appendix("ПокПК", records=recs))
    assert "относится только к пусковому комплексу 3" in app and "в основной текст не подавалось" in app
    assert "ЗНАЧЕНИЕ ОТНОСИТСЯ" not in app and "РАСХОЖДЕНИЕ" not in app


def test_period_mismatch_marks_operation_value_in_construction_text(G):
    mn = [{"rx": G._value_rx("50.96", "т/год"), "val": "50,96 т/год", "period": "эксплуатации", "tok": "6.3",
           "loc": "стр. 95", "quote": "Отходы (мусор) от уборки полосы отвода и придорожной полосы"}]
    t = ("Суммарный объём строительных отходов составляет 255,71 т/год (109,5 + 95,25 + 50,96 т/год).\n"
         "В период эксплуатации ПК 3 образуется 50,96 т/год смёта.\n"
         "| Отходы строительные (масса 50,96 т/год) | Склад |")
    m = G.mark_period_mismatch(t, mn).split("\n")
    assert "50,96 т/год в томе 6.3 (стр. 95) — значение периода эксплуатации" in m[0]
    assert "◈" not in m[1]
    assert "(в томе 6.3 — период эксплуатации)" in m[2]


# ─────────────── 4. Окно фрагмента, повторный запрос, честная заглушка ───────────────
def test_fragment_window_shows_found_chunk_not_previous(G):
    prev = "Предыдущий чанк о другом. " * 70
    own = "Коэффициент, зависящий от стратификации атмосферы, A = 160."
    h = {"payload": {"file": "116-25С-ИЭИ.pdf", "loc": "стр. 38", "text": own},
         "text": prev + "\n…\n" + own + "\n…\nСледующий чанк."}
    frag = G._fragments_text([h])
    assert "A = 160" in frag and frag.startswith("[116-25С-ИЭИ.pdf, стр. 38]")


def test_retry_partial_text_and_honest_placeholder(G, tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    register_project("Повтор")
    prev = "Предыдущий чанк о другом. " * 70
    own = "Коэффициент, зависящий от стратификации атмосферы, A = 160. Скорость ветра 5 % обеспеченности 7 м/с."

    def retrieve(q):
        if "Климат" in q:
            return [{"payload": {"file": "116-25С-ИЭИ.pdf", "loc": "стр. 38", "text": own},
                     "text": prev + "\n…\n" + own}]
        if "рельеф" in q:
            return [{"payload": {"file": "ИЭИ.pdf", "loc": f"стр. {i}", "text": "общие сведения"}} for i in range(1, 8)]
        return []
    prompts: list[str] = []

    def chat(cfg, msgs, **kw):
        u = msgs[1]["content"]
        prompts.append(u)
        if "ПОВТОРНЫЙ ЗАПРОС" in u and "Климат" in u:
            return ("СТАТУС: ЧАСТИЧНО\nКоэффициент, зависящий от стратификации атмосферы, A = 160 "
                    "[116-25С-ИЭИ.pdf, стр. 38]. Скорость ветра, повторяемость превышения которой составляет 5 %, "
                    "равна 7 м/с [116-25С-ИЭИ.pdf, стр. 38].\n"
                    "◈ ВНЕСТИ: средние температуры наиболее холодного и жаркого месяцев (ИГМИ или справка ЦГМС).")
        if "ПОВТОРНЫЙ ЗАПРОС" in u:      # «недостаточно» + рассуждения о фрагментах — это не текст подраздела
            return ("СТАТУС: НЕДОСТАТОЧНО — нужно: топографический план\n"
                    + "Во фрагментах нет сведений о рельефе участка, приведены общие сведения [ИЭИ.pdf, стр. 1]. " * 4)
        return "СТАТУС: НЕДОСТАТОЧНО — нужно: справка ЦГМС [раздел, место]"
    out = G.run_section_gen("Повтор", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    first = next(p for p in prompts if "Климат" in p)
    assert "A = 160" in first                                   # окно — вокруг найденного чанка
    retry = [p for p in prompts if "ПОВТОРНЫЙ ЗАПРОС" in p]
    assert len(retry) == 2 and all("нужно: справка ЦГМС" in p for p in retry)
    assert len(prompts) == 4                                     # по 2 вызова на 2 подраздела с фрагментами
    from docx import Document
    d = Document(str(out))
    txt = "\n".join(p.text for p in d.paragraphs)
    assert "сформирован ЧАСТИЧНО" in txt and "A = 160 [116-25С-ИЭИ.pdf, стр. 38]" in txt
    assert "в источниках подраздела" not in txt                  # 160, 7 м/с, 5 % — из фрагмента
    assert "◈ ВНЕСТИ: средние температуры" in txt
    assert "Ведомость недостающих данных" not in txt
    rows = G.read_state("Повтор")["report"]["rows"]
    assert any("Подраздел 2.2: ◈ ВНЕСТИ: средние температуры" in row["details"] for row in rows)
    # 2.1: повтор тоже «недостаточно» → честная заглушка: все просмотренные страницы, что не так
    assert "повторный запрос «напишите только подтверждённое» тоже не дал текста" in txt
    assert "ИИ счёл найденные фрагменты (7) недостаточными" in txt and "ИИ не нашёл" not in txt
    assert "Просмотренные страницы базы" in txt and "ИЭИ.pdf — стр. 1, 2, 3, 4, 5, 6, 7" in txt
    assert "Чего не хватает (по ответу ИИ): справка ЦГМС." in txt and "[раздел, место]" not in txt
    assert "Во фрагментах нет сведений" not in txt
    assert G.read_state("Повтор")["status"] == "done"


# ─────────────── 5. Правила промпта и проверки кодом ───────────────
def test_prompt_rules_present(G):
    s = G._SYS
    for rule in ("ИЗА — источник загрязнения атмосферы", "ПСП — плодородный слой почвы", "промилле (‰)",
                 "не распространяй на весь объект", "подписывай период", "Не вычисляй итоги",
                 "Мероприятия, программы, графики и периодичность контроля приводи только те",
                 "без LaTeX", "БЕЗ номера", "опасные процессы"):
        assert rule in s, rule
    assert "СТАТУС: ЧАСТИЧНО" in G._USER_PARTIAL and "◈ ВНЕСТИ" in G._USER_PARTIAL
    ok, need, rest = G._parse_status("**СТАТУС: ЧАСТИЧНО**\nТекст по данным [ПЗ.docx, с. 1].")
    assert ok and rest.startswith("Текст")


def test_abbr_and_permille_fixed_by_code(G):
    t = G._fix_abbr("Ниже приведён перечень веществ, для которых определены индивидуальные зоны допуска (ИЗА).")
    assert "источники загрязнения атмосферы (ИЗА)" in t and "индивидуальные зоны допуска (ИЗА)" not in t
    assert "◈ ПРОВЕРИТЬ: ИЗА — источник загрязнения атмосферы" in t
    t2 = G._fix_abbr("Количество ИЗА (индивидуальные зоны допуска) — 12.")
    assert "ИЗА (источник загрязнения атмосферы)" in t2
    assert G._fix_abbr("Снятие ПСП (плодородного слоя почвы) [ПОС, с. 3].") == \
        "Снятие ПСП (плодородного слоя почвы) [ПОС, с. 3]."
    t3 = G._fix_abbr("Хранение ПСП (почвенно-строительные породы) в отвалах.")
    assert "ПСП (плодородный слой почвы)" in t3 and "исправлено" in t3
    # пояснение в скобках после сокращения — не расшифровка: не трогаем (приёмка: «ПСП (уклон ≤ 3°, K = 0,6)»)
    for keep in ("| Площадки для ПСП (уклон ≤ 3°, K = 0,6) | ПК 1 |", "Утилизация ПСП (по проекту)."):
        assert G._fix_abbr(keep) == keep
    ctx = "Продольный уклон дна канав не менее 3„ и не более 50„; до 20‰ — засев трав. Влажность 20 %."
    p = G._fix_permille("— Продольный уклон дна ≥ 3 % и ≤ 50 %; до 20 % уклона — засев травой.", ctx)
    assert "3 ‰" in p and "50 ‰" in p and "20 ‰" in p and "%" not in p.split("◈")[0]
    assert "ИИ записал их процентами" in p
    assert G._fix_permille("Влажность почвы 20 %.", ctx) == "Влажность почвы 20 %."


# ─────────────── 6. Подсказки и ведомость для линейного объекта ───────────────
def test_needs_for_linear_object_and_vedomost(G, tmp_path, monkeypatch):
    bad = re.compile(r"котельн|вентиляц|стоянк|трансформатор|обеззараж|материалы труб", re.I)
    for u in G.form_units("OOS"):
        assert not bad.search(G._needs_for(u, "линейный")), u["n"]
    assert "котельн" in G._needs_for(next(u for u in G.form_units("OOS") if u["n"] == "5.2"), "площадной")
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    register_project("Линия")
    out = G.run_section_gen("Линия", "OOS", retrieve=lambda q: [], chat=lambda *a, **k: "",
                            object_type="линейный")
    from docx import Document
    d = Document(str(out))
    # Уточнение ТЗ от 28.09. Ведомость теперь в программе, в Word остаются локальные пометки.
    assert not any("Что добавить в базу проекта" in c.text for t in d.tables for r in t.rows for c in r.cells)
    rows = [r for r in G.read_state("Линия")["report"]["rows"] if r["kind"] == "search"]
    ved = "\n".join(r["details"] for r in rows)
    assert len(rows) == 31 and not bad.search(ved) and ".." not in ved
    assert "поверхностный сток с проезжей части" in ved           # 6.2 у дороги — водоотвод, а не ВК


# ─────────────── 7. Ссылки на файлы базы ───────────────
def test_refs_normalized_to_base_files(G):
    files = {"Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf", "Раздел ПД №2_ППО_том 2.3.pdf", "116-25С-ИЭИ.pdf"}
    t = ("А [Том 5.1.1.1_717‑14‑15‑П‑1‑ПОС1.pdf, стр. 126]. "
         "Б [Раздел ПД №5_ПОС1_том 5.1.1.1.pdf, стр. 20; 116-25С-ИЭИ.pdf, стр. 38]. "
         "В [Несуществующий том 9.9.pdf, стр. 1]. Г [ПЗ, место без файла].")
    m = G._fix_refs(G._norm_chars(t), files)
    assert "[Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf, стр. 126]" in m
    # Т7, §9.1: титулы 2024 и 2022, номера ООС различаются. Совпадения номера тома недостаточно.
    assert "[116-25С-ИЭИ.pdf, стр. 38]" in m
    assert "ПОС1.pdf, стр. 20" not in m
    assert "◈ ПРОВЕРИТЬ: источник «Раздел ПД №5_ПОС1_том 5.1.1.1.pdf, стр. 20»" in m
    assert "◈ ПРОВЕРИТЬ: источник «Несуществующий том 9.9.pdf, стр. 1»" in m
    assert "[ПЗ, место без файла]" in m
    fs = G._Files(files)
    hits = [{"payload": {"file": "Раздел ПД №5_ПОС1_том 5.1.1.1.pdf", "loc": "стр. 3"}},
            {"payload": {"file": "Удалённый.pdf", "loc": "стр. 1"}}]
    assert G._sources_of(hits, fs) == []


# ─────────────── 8. Служебные остатки, символы ───────────────
def test_service_leftovers_and_chars_cleaned(G):
    t = G._clean_service("Нужно: протоколы [раздел, место]; климат [источник — справка ЦГМС] и "
                         "[соответствующие источники]; значение — в тексте использовать основное значение.")
    assert "[раздел, место]" not in t and "(источник: справка ЦГМС)" in t
    assert "соответствующие источники" not in t and "основное значение" not in t
    assert G._fix_mixed_script("Расчёт в АERMOD, источники [IЗA], уровень LAэкв") == \
        "Расчёт в AERMOD, источники [ИЗА], уровень LAэкв"
    assert G._norm_chars("717‑14 и 1 153 м") == "717-14 и 1 153 м"
    assert G._tidy("нужно: протоколы.; данные..") == "нужно: протоколы; данные"
    assert "\\" not in G._delatex(r"\[ Платёж = Количество\;(\text{т}) \times Ставка \]")
    assert G._delatex(r"М = 2{,}5 \cdot 10^{-3}").replace(" ", "") == "М=2,5·10⁻³"
    t2 = G.finalize_unit_text("Значение 3,827 05 км [Раздел ПД №3_ТКР.АД_том 3.1.3.pdf, стр. 23].", "3", "Проектные решения",
                              context="Протяжённость 3,82705 км.")
    assert "3,82705 км" in t2 and "◈" not in t2


# ─────────────── 9. Форма docx ───────────────
def test_docx_headings_numbering_and_cleanup(G, tmp_path):
    chapter = "Оценка воздействия на атмосферный воздух в период строительства"
    raw = ("Оценка воздействия на атмосферный воздух в период строительства\n"
           "### 1. Источники выбросов\nИсточниками являются дорожная техника и сварка [ПОС.pdf, стр. 3].\n"
           "1. Первый пункт перечня.\n2. Второй пункт перечня.\n"
           "2. Расчёт платы\nФормула:\n\\[\nП = М \\times Н_{пл} \\times 1{,}19\n\\]\n"
           "*Примечание: " + "длинное пояснение " * 30 + "*\n"
           "Сноска \\* к таблице.")
    text = G.finalize_unit_text(raw, "5.1", chapter, context="[ПОС.pdf, стр. 3] техника, сварка, 1,19")
    res = [{"n": "5.1", "chapter": chapter, "level": 2, "chapter_title": "Охрана атмосферного воздуха",
            "chapter_n": "5", "sources": ["ПОС.pdf стр. 3"], "placeholder": False, "text": text},
           {"n": "2.3", "chapter": "Геолого-гидрогеологическая характеристика территории", "level": 2,
            "chapter_title": "", "chapter_n": "2", "sources": [], "placeholder": False,
            "text": G.finalize_unit_text("Геолого‑гидрогеологическая характеристика территории\nГрунты — суглинки "
                                         "[ИГИ.pdf, стр. 5].", "2.3",
                                         "Геолого-гидрогеологическая характеристика территории")}]
    out = G._write_docx("Форма", "OOS", "ПМООС", res, "", out_path=tmp_path / "g.docx", appendix=["Показатель: 1 шт."])
    from docx import Document
    d = Document(str(out))
    st = [(p.style.name, p.text) for p in d.paragraphs if p.text.strip()]
    assert ("Heading 1", "5. Охрана атмосферного воздуха") in st
    assert ("Heading 2", "5.1. " + chapter) in st
    assert ("Heading 3", "5.1.1. Источники выбросов") in st and ("Heading 3", "5.1.2. Расчёт платы") in st
    body = [t for s, t in st if s == "Normal"]
    assert chapter not in body and "Геолого-гидрогеологическая характеристика территории" not in body
    assert "1) Первый пункт перечня." in body and not any(re.match(r"^\d+\.\s", t) for t in body)
    assert not any("\\" in t for t in body)
    assert not any(re.search(r"(?<![\\])\*(?=\S)", t) for t in body if not t.startswith("Сноска"))
    assert any(t.startswith("Примечание: длинное пояснение") for t in body)
    assert "Сноска * к таблице." in body
    xml = d.element.body.xml
    assert "fldSimple" in xml and "TOC \\o" in xml
    assert d.styles["Heading 1"].font.name == "Arial"


def test_strip_own_heading_variants(G):
    s = G._strip_own_heading
    assert s("Геолого‑гидрогеологическая характеристика территории\nТекст.", "2.3",
             "Геолого-гидрогеологическая характеристика территории") == "Текст."
    assert s("Программа экологического контроля (ПЭК) в период строительства\nТекст.", "11.1",
             "Программа ПЭК в период строительства") == "Текст."
    assert s("Введение\nТекст.", "1", "Введение (основание, цель, состав исходных данных)") == "Текст."
    assert s("Площадь участка 2,5 га [ПЗ, с. 3].\nТекст.", "4.1", "Оценка воздействия объекта на земельные ресурсы") \
        .startswith("Площадь участка")


def test_vedomost_gaps_from_tables(G):
    r = {"n": "11.2", "text": "| Атмосферный воздух | Расчётные точки | ◈ ВНЕСТИ: периодичность |\nТекст ◈ ВНЕСТИ: что-то"}
    assert G._gaps_of(r) == ["Подраздел 11.2, таблица: «Атмосферный воздух» — ◈ ВНЕСТИ: периодичность",
                             "Подраздел 11.2: Текст ◈ ВНЕСТИ: что-то"]


# ─────────────── 2+3. Постфактум-разметка готового docx ───────────────
def test_remark_generated_docx(G, tmp_path, monkeypatch):
    monkeypatch.setattr(G, "pk_only_values", lambda project: list(PKV))
    monkeypatch.setattr(G, "indicator_records", lambda project, target="OOS": [])
    monkeypatch.setattr(G, "_own_meanings", lambda project, records: [
        {"rx": G._value_rx("50.96", "т/год"), "val": "50,96 т/год", "period": "эксплуатации", "tok": "6.3",
         "loc": "стр. 95", "quote": "Отходы (мусор) от уборки полосы отвода"}])
    from docx import Document
    d = Document()
    d.add_paragraph("Площадь отвода составляет 200 455 м² [Раздел ПД №2_ППО_том 2.3.pdf, стр. 20].")
    d.add_paragraph("Для ПК 3 площадь 200 455 м².")
    d.add_paragraph("Строительные отходы ПК 3 — 50,96 т/год.")
    tb = d.add_table(rows=3, cols=3)
    for i, row in enumerate([["Пусковой комплекс", "Протяжённость, км", "Площадь, м²"],
                             ["ПК 3", "3,82705", "200 455"], ["Объект в целом", "–", "200 455 (общая площадь)"]]):
        for j, v in enumerate(row):
            tb.cell(i, j).text = v
    d.add_paragraph("Показатели проекта, использованные при генерации")
    d.add_paragraph("Площадь 200 455 м².")
    p = tmp_path / "r.docx"
    d.save(str(p))
    assert G.remark_generated_docx(p, "Любой") == 3
    d2 = Document(str(p))
    ps = [x.text for x in d2.paragraphs]
    assert "показатель только пускового комплекса 3" in ps[0] and "◈" not in ps[1]
    assert "значение периода эксплуатации" in ps[2] and "◈" not in ps[-1]
    assert d2.tables[0].cell(2, 2).text.endswith("(только ПК 3)") and "(только" not in d2.tables[0].cell(1, 2).text


# ═══════════════ доработка по двум ревью (06.11.2026) ═══════════════
SMET = "Количество отходов «Смет с территории предприятия практически неопасный» при уборке дороги составит – 50,96 т/год"


def _mn(G, quote=SMET, stems=None):
    return [{"rx": G._value_rx("50.96", "т/год"), "bare": G._value_rx("50.96"), "unit": "т/год", "specific": True,
             "val": "50,96 т/год", "period": "эксплуатации", "tok": "6.3", "loc": "стр. 95", "quote": quote,
             "stems": G._meaning_stems(quote) if stems is None else stems}]


def test_period_watchdog_chapter_heading_and_meaning(G):
    # ревью 1: смёт эксплуатации ПК 3 как «отходы ПСП», как строительные отходы (без слова «строительн» в предложении),
    # «50,96 т» без «/год», ячейка без единицы — помечался в 3 местах из ~10
    st = G._meaning_stems(SMET)
    assert "смет" in st and "уборк" in st and not {"колич", "отход", "предп", "практ", "неопа"} & set(st)
    mn = _mn(G)
    note = "50,96 т/год в томе 6.3 (стр. 95) — значение периода эксплуатации"
    t = ("Ежегодный объём отходов ПСП для ПК 3 составляет 50,96 т/год.\n"
         "Смёт от уборки полосы отвода ПК 3 — 50,96 т/год.\n"
         "В период эксплуатации ПК 3 образуется 50,96 т/год.")
    m = G.mark_period_mismatch(t, mn, "Мероприятия по охране земельных ресурсов").split("\n")
    assert note in m[0] and '"Смет с территории' in m[0]      # смысл не назван → пометка с цитатой тома
    assert "◈" not in m[1] and "◈" not in m[2]                # смысл назван / период назван
    con = "Перечень и характеристики отходов периода строительства"
    t2 = ("Для ПК 3 ежегодный объём отходов составляет 50,96 т, ежемесячный вывоз ≈ 4,25 т.\n"
          "| Пусковой комплекс | Наименование отходов | Кол-во (т) |\n|---|---|---|\n"
          "| ПК 3 | Смет (уборка дороги) | 50,96 |\n\n"
          "### Отходы периода эксплуатации\nСмёт ПК 3 — 50,96 т/год.")
    m2 = G.mark_period_mismatch(t2, mn, con)
    assert note in m2.split("\n")[0]                           # период — из названия подраздела
    assert "| 50,96 (в томе 6.3 — период эксплуатации) |" in m2  # единица только в шапке колонки
    assert "◈" not in m2.split("\n")[-1]                       # внутренний заголовок ИИ задал период
    assert G.mark_period_mismatch(m2, mn, con) == m2           # повторный проход ничего не добавляет
    t3 = "| ПК | Вид | Масса, т/год |\n|---|---|---|\n| ПК 3 | Мусор от уборки | 50,96 |"
    assert G.mark_period_mismatch(t3, mn, "Перечень и характеристики отходов периода эксплуатации") == t3
    assert G._chapter_period("Проектные решения (краткая характеристика объекта, технологии, "
                             "организация строительства)") == ""
    assert G._chapter_period("Мероприятия по снижению воздействия строительных отходов") == "строительства"
    assert G._chapter_period("Оценка акустического воздействия при эксплуатации объекта") == "эксплуатации"


def test_remark_uses_subsection_period(G, tmp_path, monkeypatch):
    monkeypatch.setattr(G, "pk_only_values", lambda project: [])
    monkeypatch.setattr(G, "indicator_records", lambda project, target="OOS": [])
    monkeypatch.setattr(G, "_own_meanings", lambda project, records: _mn(G))
    from docx import Document
    d = Document()
    d.add_paragraph("9.1. Перечень и характеристики отходов периода строительства")
    d.add_paragraph("Для ПК 3 ежегодный объём отходов составляет 50,96 т.")
    tb = d.add_table(rows=2, cols=2)
    for i, row in enumerate([["Наименование", "Кол-во, т/год"], ["Смет (уборка дороги)", "50,96"]]):
        for j, v in enumerate(row):
            tb.cell(i, j).text = v
    d.add_paragraph("9.3. Перечень и характеристики отходов периода эксплуатации")
    d.add_paragraph("Для ПК 3 ежегодный объём отходов составляет 50,96 т.")
    p = tmp_path / "п.docx"
    d.save(str(p))
    assert G.remark_generated_docx(p, "Любой") == 2
    d2 = Document(str(p))
    assert "значение периода эксплуатации" in d2.paragraphs[1].text and "◈" not in d2.paragraphs[3].text
    assert d2.tables[0].cell(1, 1).text == "50,96 (в томе 6.3 — период эксплуатации)"
    assert G.remark_generated_docx(p, "Любой") == 0             # повторный запуск — без новых пометок


def test_value_quote_skips_formulas_and_takes_row_name(G, tmp_path, monkeypatch):
    # ревью: смыслом «7,3 км» и «48 чел.» были формулы, у «50,96» — код ФККО и колонки чисел
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    register_project("Цитаты")
    G._corpus_pages("Цитаты", corpus=SimpleNamespace(
        texts=["Таким образом, продолжительность работ составит: Т=((11мес-9мес)/(10км-5км))*(7,3км-5км)+9мес≈10,0мес; "
               "Автомобильная дорога Протяженность реконструируемой автомобильной дороги III категории составляет 7,3км.",
               "ценах 1984г; Р= 122,11/194/(0,02*0,667)=48 чел.",
               "Отходы при эксплуатации автомобильной дороги. 2 415 01 52 4 4 0,050 0,035 2 Отходы (мусор) от уборки "
               "полосы от- вода и придорожной полосы 7 39 911 01 72 4 4 81,54 50,96 Итого 4-го класса опасности 81,59"],
        payloads=[{"file": "ПОС1.pdf", "loc": "стр. 126"}, {"file": "ПОС3.pdf", "loc": "стр. 100"},
                  {"file": "ООС 6.3.pdf", "loc": "стр. 95 (таблица)"}]))
    q, _ = G._value_quote("Цитаты", "ПОС1.pdf", "стр. 126", "7.3", "км", "Протяжённость трассы")
    assert q.startswith("Автомобильная дорога") and "Т=" not in q
    assert G._value_quote("Цитаты", "ПОС3.pdf", "стр. 100", "48", "чел.", "Численность работающих")[0] == ""
    q3, per = G._value_quote("Цитаты", "ООС 6.3.pdf", "стр. 95", "50.96", "т/год", "Количество отходов")
    assert q3 == "Отходы (мусор) от уборки полосы отвода и придорожной полосы" and per == "эксплуатации"


def test_pk_short_values_need_terms_and_hectares(G):
    # ревью: «Срок мониторинга 8 мес.», «Работы ведут 15 человек» получали «только ПК N»; «20,05 га» не ловилось
    pkv = [("8", "мес.", "3", "5.1.3"), ("48", "чел.", "3", "5.1.3"), ("200455", "м²", "3", "2.3")]
    t = ("Срок мониторинга 8 мес. после завершения работ.\n"
         "Продолжительность строительства составляет 8 мес.\n"
         "Работы ведут 48 человек.\n"
         "Численность работающих 48 чел.\n"
         "Под объект отведено 20,05 га.\n"
         "| Пусковой комплекс | Продолжительность строительства, мес. |\n|---|---|\n| Объект в целом | 8 |\n\n"
         "| Показатель | Срок мониторинга, мес. |\n|---|---|\n| Объект в целом | 8 |")
    m = G.mark_pk_only_values(t, pkv).split("\n")
    assert "◈" not in m[0] and "◈" not in m[2]
    assert "8 мес. — показатель только пускового комплекса 3" in m[1]
    assert "48 чел. — показатель только пускового комплекса 3" in m[3]
    assert "20,05 га — показатель только пускового комплекса 3" in m[4]
    assert m[7] == "| Объект в целом | 8 (только ПК 3) |" and "(только" not in m[-1]


def test_number_watchdog_unit_conversions_and_idempotent(G):
    # ревью 1: пересчёт единиц помечался «не найдено»; ревью 2: повторный проход дописывал пометку ещё раз
    ctx = ("Протяжённость трассы 3,82705 км. Площадь полосы отвода 200455 м2. Выброс 0,0824082 г/с, 0,338152 т/год. "
           "Максимальная концентрация 0,35 ПДК. Расстояние до жилой застройки 350 м. Затраты 1 250 тыс. руб. "
           "Площадь 2,5 га.")
    for ok in ("Протяжённость трассы 3 827 м.", "Выброс 82,4 мг/с.", "Расстояние 0,35 км.", "Затраты 1,25 млн руб.",
               "Затраты 1 250 000 руб.", "Площадь 25 000 м².", "Площадь 20,0455 га.", "Концентрация 35 % ПДК.",
               "Выброс 338,152 кг/год."):
        assert G.mark_unsupported_numbers(ok, ctx) == ok, ok
    for bad in ("Протяжённость 16,9 км.", "Затраты 4,5 млн руб.", "Выброс 0,57 г/с."):
        assert "◈ ПРОВЕРИТЬ: число" in G.mark_unsupported_numbers(bad, ctx), bad
    t = "Протяжённость 9,9 км, срок 11 мес.\n| Вещество | Выброс, г/с |\n|---|---|\n| Сажа | 0,57 |"
    once = G.mark_unsupported_numbers(t, ctx)
    assert once.count("◈") == 2 and G.mark_unsupported_numbers(once, ctx) == once


def test_finalize_quote_numbers_not_checked_and_pk_kept(G):
    # ревью 2: числа цитаты тома внутри пометки («…отвода. Итого 81,59 50,99 и 4,25 т») проверялись как текст ИИ;
    # сторож ПК пропускал предложения, где уже была пометка другого сторожа
    pkv = [("200455", "м²", "3", "2.3"), ("50.96", "т/год", "3", "6.3")]
    mn = _mn(G, quote="Отходы (мусор) от уборки полосы отвода. Итого 4-го класса опасности 81,59 50,99 и 4,25 т",
             stems=["мусор", "уборк"])
    ctx = "[ПОС.pdf, стр. 3] Протяжённость 7,3 км. 200455 м2. 50,96 т/год."
    t = "Строительные отходы составляют 50,96 т/год. Площадь 200 455 м² и 9,9 км."
    r = G.finalize_unit_text(t, "9.1", "Перечень и характеристики отходов периода строительства", context=ctx,
                             pk_vals=pkv, meanings=mn)
    assert "81,59 50,99 и 4,25 т" in r and "81,59;" not in r and "числа 81,59" not in r
    assert "значение периода эксплуатации" in r
    s2 = next(s for s in G._split_sentences(r) if s.startswith("Площадь"))
    assert "число 9,9 км не найдено" in s2 and "200 455 м² — показатель только пускового комплекса 3" in s2


def test_ai_failure_on_retry_or_second_pass_not_cached(G, tmp_path, monkeypatch):
    # ревью 2: ECONNRESET во втором заходе/повторном запросе проглатывался — заглушка «тоже не дал текста»
    # попадала в section_gen_partial.json и после обрыва не перегенерировалась
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    register_project("Связь")
    state = {"crash": True}
    calls: list[tuple[str, str]] = []

    def retrieve(q):
        if "Геолого" in q and state["crash"]:
            raise RuntimeError("процесс убит")
        if any(w in q for w in ("Климат", "рельеф", "Введение")):
            return [{"payload": {"file": "ИЭИ.pdf", "loc": "стр. 38", "text": "сведения"}}]
        return []

    def target(q):
        return [{"payload": {"file": "ООС 6.1.pdf", "loc": "стр. 40", "text": "ТОМ ООС: сведения"}}] if "рельеф" in q else []
    retrieve.target = target

    def chat(cfg, msgs, **kw):
        u = msgs[1]["content"]
        kind = "retry" if "ПОВТОРНЫЙ ЗАПРОС" in u else ("pass2" if "ТОМ ООС" in u else "main")
        topic = next((w for w in ("Климат", "рельеф", "Введение") if w in u), "")
        calls.append((kind, topic))
        if topic == "Введение":
            return "СТАТУС: ДОСТАТОЧНО\nТекст введения [ИЭИ.pdf, стр. 38]."
        if (kind == "retry" and topic == "Климат") or kind == "pass2":
            raise ConnectionError("ECONNRESET")
        return "СТАТУС: НЕДОСТАТОЧНО — нужно: справка"
    with pytest.raises(RuntimeError):
        G.run_section_gen("Связь", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    import json
    saved = json.loads(G._partial_path("Связь").read_text(encoding="utf-8"))["units"]
    assert "1" in saved and "2.1" not in saved and "2.2" not in saved
    state["crash"] = False
    before = len(calls)
    out = G.run_section_gen("Связь", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    again = calls[before:]
    assert ("main", "Климат") in again and ("main", "рельеф") in again and ("main", "Введение") not in again
    from docx import Document
    txt = "\n".join(p.text for p in Document(str(out)).paragraphs)
    assert "повторный запрос не выполнен — ИИ был недоступен (ECONNRESET)" in txt                    # 2.2
    assert "тоже не дал текста; второй заход по тому раздела не выполнен — ИИ был недоступен" in txt   # 2.1
    # что видел ИИ — сохранено для контрольной проверки сторожа чисел
    ctxf = json.loads(G.context_path("Связь").read_text(encoding="utf-8"))
    assert ctxf["units"]["1"]["fragments"].startswith("[ИЭИ.pdf, стр. 38]") and ctxf["units"]["1"]["mode"] == "main"
    assert "indicators" in ctxf and "2.2" in ctxf["units"]


def test_placeholder_pages_grouped_and_need_cleaned(G):
    # ревью 1: «стр. 38 (таблица); … стр. 38», «[ИЗА] (источник — …)», «ЗОУИТ (зоны ограничений …)», «ИИ не нашёл»
    srcs = ["116-25С-ИЭИ.pdf стр. 38 (таблица)", "116-25С-ИЭИ.pdf стр. 38", "116-25С-ИЭИ.pdf стр. 64",
            "Раздел ПД №5_ПОС1_том 5.1.3.pdf стр. 100"]
    assert G._pages_by_file(srcs) == "116-25С-ИЭИ.pdf — стр. 38, 64; Раздел ПД №5_ПОС1_том 5.1.3.pdf — стр. 100"
    need = G._clean_need("сведения о ЗОУИТ (зоны ограничений использования и территориального планирования); "
                         "перечень [ИЗА] (источник — раздел «Техника и объёмы работ»)")
    assert "ЗОУИТ (зоны с особыми условиями использования территорий)" in need
    assert "[ИЗА]" not in need and "перечень ИЗА" in need and "◈" not in need
    ph = G.placeholder_text({"n": "2.8", "title": "ООПТ", "needs": "ИЭИ: ООПТ"}, need, hits=4, sources=srcs,
                            retried=True)
    assert "ИИ счёл найденные фрагменты (4) недостаточными" in ph and "ИИ не нашёл" not in ph
    assert ph.count("стр. 38") == 1


def test_docx_internal_headings_sequential_and_lists(G, tmp_path):
    # ревью: номера ИИ повторялись (7.1.2–7.1.6 дважды), 16 заголовков без номера, пункт «Утилизация –» стал заголовком
    raw = ("1. Источники выбросов\nТекст про источники [ПОС.pdf, стр. 3].\n"
           "2. Расчёт\nТекст про расчёт.\n"
           "### Выводы\nТекст выводов.\n"
           "1. Мероприятия\nТекст про мероприятия.\n"
           "2. Контроль\nТекст про контроль.\n"
           "1. Сбор\n2. Вывоз\n"
           "3. Утилизация/переработка –\nпередача лицензированной организации.")
    res = [{"n": "5.1", "chapter": "Оценка", "level": 2, "chapter_title": "", "chapter_n": "5",
            "sources": [], "placeholder": False, "text": raw},
           {"n": "3", "chapter": "Проектные решения", "level": 1, "chapter_title": "", "chapter_n": "3",
            "sources": [], "placeholder": False, "text": "Состав объекта\nТекст [ПЗ.pdf, стр. 1].\nСроки\nТекст."}]
    out = G._write_docx("Форма", "OOS", "ПМООС", res, "", out_path=tmp_path / "h.docx", appendix=[])
    from docx import Document
    st = [(p.style.name, p.text) for p in Document(str(out)).paragraphs if p.text.strip()]
    assert [t for s, t in st if s == "Heading 3"] == ["5.1.1. Источники выбросов", "5.1.2. Расчёт", "5.1.3. Выводы",
                                                      "5.1.4. Мероприятия", "5.1.5. Контроль"]
    body = [t for s, t in st if s == "Normal"]
    assert "1) Сбор" in body and "2) Вывоз" in body and "3) Утилизация/переработка –" in body
    assert ("Heading 2", "3.1. Состав объекта") in st and ("Heading 2", "3.2. Сроки") in st
