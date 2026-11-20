# -*- coding: utf-8 -*-
"""v0.63, линза C (таблицы и загрузка), C-09 — том в формате DOCX.

До v0.63 загрузчик DOCX ставил все таблицы после всего текста, без подписи и с повтором объединённых ячеек: программа не
могла связать таблицу тома с её названием и периодом — таблицы отходов и платы не строились вовсе, таблица выбросов
получала «период не указан», выгрузка УПРЗА не находила «Параметры источников выбросов». Теперь: тело документа
читается по порядку, подпись («Таблица N …») — первой строкой таблицы, место таблицы — «абз. ~N (таблица K)»,
объединённая ячейка даёт текст один раз; разборщики читают том DOCX одним потоком, как текст PDF. Индекс, собранный
прежним загрузчиком (место «таблица K»), читается, как раньше."""
from __future__ import annotations

import pytest

VOL = "Раздел ПД №6_ООС_том 6.1.docx"
LONG = "Текст раздела с описанием проектных решений и природоохранных мероприятий на участке работ. "


def _table(doc, rows, merges=()):
    """rows — [[текст, …]]; merges — [(r0, c0, r1, c1)] объединения ячеек."""
    t = doc.add_table(rows=len(rows), cols=max(len(r) for r in rows))
    t.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v:
                t.cell(r, c).text = v
    for r0, c0, r1, c1 in merges:
        t.cell(r0, c0).merge(t.cell(r1, c1))
    return t


E_HEAD = [["Вещество", "", "Использ. критерий", "Значение критерия, мг/м3", "Класс опасности", "Выброс загрязняющего вещества", ""],
          ["Код", "Наименование", "", "", "", "г/с", "т/год"]]
E_MERGE = [(0, 0, 0, 1), (0, 2, 1, 2), (0, 3, 1, 3), (0, 4, 1, 4), (0, 5, 0, 6)]
E_ROWS = [["0301", "Азота диоксид (Двуокись азота; пероксид азота)", "ПДК м/р", "0,20000", "3", "0,1000000", "1,000000"],
          ["0304", "Азот (II) оксид (Азот монооксид)", "ПДК м/р", "0,40000", "3", "0,2000000", "2,000000"],
          ["0337", "Углерода оксид (Углерод окись; углерод моноокись; угарный газ)", "ПДК м/р", "5,00000", "4", "0,0500000", "0,500000"]]
E_TOTAL = ["Всего веществ : 3", "", "", "", "", "0,3500000", "3,500000"]


def _emis(doc, stage="Земляные работы + проезд строительной техники"):
    rows = E_HEAD + [[stage] + [""] * 6] + E_ROWS + [E_TOTAL]
    n = len(rows) - 1
    return _table(doc, rows, E_MERGE + [(2, 0, 2, 6), (n, 0, n, 1)])


W_ROWS = [["№ п.п.", "Наименование образующихся отходов", "Код по ФККО", "Класс опасности (I-V)",
           "Количество (за весь период реконструкции)", ""],
          ["", "", "", "", "м3", "т"],
          ["1", "Мусор от офисных и бытовых помещений организаций несортированный", "7 33 100 01 72 4", "4", "1,500", "1,500"],
          ["2", "Отходы (мусор) от строительных и ремонтных работ", "8 90 000 01 72 4", "4", "2,000", "3,000"],
          ["Итого 4-го класса опасности", "", "", "", "3,500", "4,500"],
          ["3", "Лом бетонных изделий, отходы бетона в кусковой форме", "8 22 201 01 21 5", "5", "10,00", "20,00"],
          ["Итого 5-го класса опасности", "", "", "", "10,00", "20,00"],
          ["Итого:", "", "", "", "13,500", "24,500"]]
W_MERGE = [(0, 0, 1, 0), (0, 1, 1, 1), (0, 2, 1, 2), (0, 3, 1, 3), (0, 4, 0, 5), (4, 0, 4, 3), (6, 0, 6, 3), (7, 0, 7, 3)]

F_ROWS = [["N п. п.", "Наименование отходов", "Класс опасности", "Количество образующихся отходов, т/период",
           "Ставка платы, руб./т", "Коэффициент", "Плата, руб./период"],
          ["Период реконструкции. Отходы, не относящиеся к твердым коммунальным отходам", "", "", "", "", "", ""],
          ["1", "Отходы (мусор) от строительных и ремонтных работ", "4", "3,000", "663,2", "1,19", "2367,62"],
          ["2", "Лом бетонных изделий, отходы бетона в кусковой форме", "5", "20,00", "17,3", "1,19", "411,74"],
          ["ИТОГО за период реконструкции:", "", "", "", "", "", "2779,36"]]
F_MERGE = [(1, 0, 1, 6), (4, 0, 4, 5)]


def _volume(tmp_path, split_emis=False):
    """Том DOCX: таблицы — таблицами Word, подписи — абзацами над ними (как в томе)."""
    from docx import Document
    d = Document()
    for t in ["1. Общие сведения", LONG * 3,
              "3.3. Воздействие объекта на атмосферный воздух в период реконструкции", LONG,
              "Таблица 3.4.",
              "Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции автомобильной дороги"]:
        d.add_paragraph(t)
    if split_emis:        # том после конвертера PDF→DOCX: таблица на каждой странице своя, шапка повторена,
        #                   наименование последней строки разорвано страницей
        r2 = list(E_ROWS[1])
        r2[1] = "Азот (II) оксид (Азот"
        _table(d, E_HEAD + [["Земляные работы + проезд строительной техники"] + [""] * 6, E_ROWS[0], r2],
               E_MERGE + [(2, 0, 2, 6)])
        _table(d, E_HEAD + [["", "монооксид)", "", "", "", "", ""], E_ROWS[2], E_TOTAL], E_MERGE + [(4, 0, 4, 1)])
    else:
        _emis(d)
    for t in [LONG, "3.5. Воздействие объекта на атмосферный воздух в период эксплуатации", LONG * 2,
              "Таблица 3.7. Перечень загрязняющих веществ, выбрасываемых в атмосферу"]:
        d.add_paragraph(t)
    _emis(d, stage="2045 год")
    for t in [LONG, "5.2. Оценка класса опасности отходов", "Таблица 5.10.",
              "Перечень отходов, образующихся при реконструкции автомобильной дороги"]:
        d.add_paragraph(t)
    _table(d, W_ROWS, W_MERGE)
    for t in [LONG, "Таблица 7.5. Расчет платы за негативное воздействие на окружающую среду от размещения отходов "
                    "на период реконструкции автомобильной дороги"]:
        d.add_paragraph(t)
    _table(d, F_ROWS, F_MERGE)
    d.add_paragraph(LONG)
    p = tmp_path / VOL
    d.save(str(p))
    return p


def _chunks(path):
    from pmoos.ingest import chunking, loaders
    pages = loaders.extract_docx(path)
    ch = chunking.build_chunks(project="X", file_rel=VOL, section_code="OOS", doc_sha="0", pages=pages)
    return pages, [dict(c["payload"], text=c["text"]) for c in ch]


def test_c09_tables_stand_in_document_order_with_caption(tmp_path):
    # на main: сначала все абзацы, потом все таблицы («таблица 1»…), подписи в таблице нет
    pages, _ = _chunks(_volume(tmp_path))
    kinds = [p["is_table"] for p in pages]
    assert kinds == [False, True, False, True, False, True, False, True, False], [p["loc"] for p in pages]
    t34, t37, t510, t75 = [p for p in pages if p["is_table"]]
    assert t34["loc"].startswith("абз. ~") and t34["loc"].endswith("(таблица 1)") and t75["loc"].endswith("(таблица 4)")
    assert t34["text"].splitlines()[0] == ("Таблица 3.4. Перечень загрязняющих веществ, выбрасываемых в атмосферу при "
                                           "реконструкции автомобильной дороги")
    assert t37["text"].splitlines()[0].startswith("Таблица 3.7. Перечень загрязняющих веществ")
    assert t510["text"].splitlines()[0].startswith("Таблица 5.10. Перечень отходов")
    # номер абзаца в месте таблицы — абзац перед ней (тот же, чем кончается единица текста над таблицей)
    i = pages.index(t34)
    assert pages[i - 1]["loc"] == t34["loc"].split(" (")[0]


def test_c09_merged_cells_once_and_columns_kept(tmp_path):
    # на main: «Вещество | Вещество | …» (объединённая ячейка повторена), «Количество … | Количество …»
    pages, _ = _chunks(_volume(tmp_path))
    t34 = next(p for p in pages if p["is_table"])
    ls = t34["text"].splitlines()
    assert ls[1] == "Вещество |  | Использ. критерий | Значение критерия, мг/м3 | Класс опасности | Выброс загрязняющего вещества"
    assert ls[2] == "Код | Наименование |  |  |  | г/с | т/год"
    assert ls[3] == "Земляные работы + проезд строительной техники"
    assert ls[4].startswith("0301 | Азота диоксид") and ls[4].count("|") == 6
    assert ls[-1] == "Всего веществ : 3 |  |  |  |  | 0,3500000 | 3,500000"
    # шапка от загрузчика: подпись + обе строки шапки — её получит продолжение разрезанной таблицы
    assert t34["header"].splitlines()[1:] == ls[1:3] and t34["header"].startswith("Таблица 3.4.")
    w = [p for p in pages if p["is_table"]][2]["text"].splitlines()
    assert w[1].endswith("Количество (за весь период реконструкции)")      # объединённая шапка — один раз
    assert w[2] == " |  |  |  | м3 | т"                                    # под объединёнными по вертикали — пусто
    assert w[3].endswith("| 4 | 1,500 | 1,500")


def test_c09_cell_paragraphs_and_nested_table(tmp_path):
    from docx import Document
    from pmoos.ingest import loaders
    d = Document()
    d.add_paragraph("Таблица 1 – Сведения")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Показатель", "Значение"
    c = t.cell(1, 0)
    c.text = "Первая строка ячейки"
    c.add_paragraph("вторая строка ячейки")
    inner = t.cell(1, 1).add_table(rows=1, cols=2)
    inner.cell(0, 0).text, inner.cell(0, 1).text = "вложенная А", "вложенная Б"
    p = tmp_path / "x.docx"
    d.save(str(p))
    (unit,) = [u for u in loaders.extract_docx(p) if u["is_table"]]
    ls = unit["text"].splitlines()
    assert ls[0] == "Таблица 1 – Сведения" and ls[1] == "Показатель | Значение"
    # на main перевод строки внутри ячейки рвал строку таблицы надвое, вложенная таблица не читалась
    assert ls[2] == "Первая строка ячейки вторая строка ячейки | вложенная А / вложенная Б", ls


@pytest.mark.parametrize("above, cap", [
    (["Таблица 2.1 – Характеристика отходов"], "Таблица 2.1 – Характеристика отходов"),
    (["Таблица 2.1", "Характеристика отходов"], "Таблица 2.1 Характеристика отходов"),
    (["Таблица 2.1.", "Перечень отходов, образующихся при реконструкции автомобильной до-",
      "роги Опочка – Дубровка – граница с Республикой Белоруссия на участке км 35+200 –",
      "км 52+000 в Себежском районе Псковской области"],
     "Таблица 2.1. Перечень отходов, образующихся при реконструкции автомобильной дороги Опочка – Дубровка – граница с "
     "Республикой Белоруссия на участке км 35+200 – км 52+000 в Себежском районе Псковской области"),
    (["Продолжение таблицы 2.1"], "Продолжение таблицы 2.1"),
    (["Характеристика отходов приведена ниже."], ""),                       # строки «Таблица N» нет — подписи нет
    (["Таблица 2.1 – Характеристика", LONG * 5], ""),                       # между подписью и таблицей — абзац текста
])
def test_c09_caption_rules(tmp_path, above, cap):
    from docx import Document
    from pmoos.ingest import loaders
    d = Document()
    d.add_paragraph(LONG)
    for a in above:
        d.add_paragraph(a)
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "Наименование", "Количество", "Отход", "5"
    p = tmp_path / "x.docx"
    d.save(str(p))
    (unit,) = [u for u in loaders.extract_docx(p) if u["is_table"]]
    assert unit["text"].splitlines()[0] == (cap or "Наименование | Количество")


def test_c09_program_tables_from_docx_volume(tmp_path):
    # на main: отходы и плата — пусто, у табл. 3.7 «период не указан», номера таблиц тома нет
    from pmoos.pipeline import volume_tables as VT
    _pages, chunks = _chunks(_volume(tmp_path))
    V = VT.collect("X", {"1": VOL}, chunks=chunks)
    assert not V.error
    (e_c,) = V.emis[("1", VT.PER_C)]
    assert e_c["table_no"] == "3.4" and e_c["ok"], e_c["problems"]
    (b,) = e_c["blocks"]
    assert b["head"] == "Земляные работы + проезд строительной техники"
    assert [(r["code"], r["g_s_text"], r["t_year_text"], r["class"], r["criterion"], r["criterion_value_text"])
            for r in b["rows"]] == [("0301", "0,1000000", "1,000000", "3", "ПДК м/р", "0,20000"),
                                    ("0304", "0,2000000", "2,000000", "3", "ПДК м/р", "0,40000"),
                                    ("0337", "0,0500000", "0,500000", "4", "ПДК м/р", "5,00000")]
    assert b["rows"][0]["name"] == "Азота диоксид (Двуокись азота; пероксид азота)"
    assert b["total"]["n"] == 3 and b["status"].startswith("сверено")
    # период табл. 3.7 — из текста над таблицей («в период эксплуатации»): в подписи его нет
    (e_o,) = V.emis[("1", VT.PER_O)]
    assert e_o["table_no"] == "3.7" and e_o["year"] == "2045" and e_o["ok"]
    (w,) = V.waste[("1", VT.PER_C)]
    rows = [it for it in w["items"] if it["type"] == "row"]
    assert w["table_no"] == "5.10" and w["units"] == ["м3", "т"] and w["ok"], w["status"]
    assert [(r["no"], r["code"], r["class"], r["vals"]) for r in rows] == [
        ("1", "7 33 100 01 72 4", "4", ["1,500", "1,500"]),            # одинаковые соседние значения — оба на месте
        ("2", "8 90 000 01 72 4", "4", ["2,000", "3,000"]), ("3", "8 22 201 01 21 5", "5", ["10,00", "20,00"])]
    assert [it["label"] for it in w["items"] if it["type"] == "total"] == [
        "Итого 4-го класса опасности", "Итого 5-го класса опасности", "Итого:"]
    (f,) = [t for ts in V.fee.values() for t in ts]
    frows = [it for it in f["items"] if it["type"] == "row"]
    assert f["table_no"] == "7.5" and f["ok"], f["status"]
    assert [(r["no"], r["class"], r["vals"]) for r in frows] == [("1", "4", ["3,000", "663,2", "1,19", "2367,62"]),
                                                               ("2", "5", ["20,00", "17,3", "1,19", "411,74"])]
    assert f["caption"].startswith("Расчет платы за негативное воздействие")      # шапка не ушла в подпись


def test_c09_list_table_split_into_word_tables_reads_as_one(tmp_path):
    # том после конвертера: таблица на каждой странице своя (шапка повторена), наименование разорвано страницей
    from pmoos.pipeline import volume_tables as VT
    _pages, chunks = _chunks(_volume(tmp_path, split_emis=True))
    V = VT.collect("X", {"1": VOL}, chunks=chunks)
    (e_c,) = V.emis[("1", VT.PER_C)]
    (b,) = e_c["blocks"]
    assert e_c["table_no"] == "3.4" and e_c["ok"], e_c["problems"]
    assert [r["code"] for r in b["rows"]] == ["0301", "0304", "0337"] and b["total"]["n"] == 3
    assert b["rows"][1]["name"] == "Азот (II) оксид (Азот монооксид)"
    assert b["head"] == "Земляные работы + проезд строительной техники"


def test_c09_caption_in_text_far_from_table_is_still_used(tmp_path):
    # между подписью и таблицей — абзац текста: загрузчик подпись к таблице не прикладывает (не уверен), но разбор
    # читает подпись из текста над таблицей, как в томе PDF
    from docx import Document
    from pmoos.ingest import chunking, loaders
    from pmoos.output import uprza_emissions as ue
    d = Document()
    d.add_paragraph("Таблица 3.9. Выбросы загрязняющих веществ в период эксплуатации автомобильной дороги")
    d.add_paragraph("Значения приведены по результатам расчёта, выполненного в программе, для расчётного срока. " * 4)
    _emis(d, stage="2045 год")
    p = tmp_path / VOL
    d.save(str(p))
    pages = loaders.extract_docx(p)
    assert not [u for u in pages if u["is_table"]][0]["text"].startswith("Таблица")
    ch = chunking.build_chunks(project="X", file_rel=VOL, section_code="OOS", doc_sha="0", pages=pages)
    _s, info = ue.collect_from_chunks([dict(c["payload"], text=c["text"]) for c in ch], [VOL])
    rows = [r for r in info["rows"] if r["kind"] == ue.KIND_LIST]
    assert len(rows) == 3 and all(r["table_no"] == "3.9" and r["year"] == "2045" for r in rows)
    assert all(ue.period_key(r["period"]) == "эксплуатация" and r["status"].startswith("сверено") for r in rows)


def test_c09_table_without_any_caption_is_named_by_place(tmp_path):
    # подписи нет вовсе: таблица-перечень разбирается, называется местом в документе, период — из текста над ней
    from docx import Document
    from pmoos.ingest import chunking, loaders
    from pmoos.output import uprza_emissions as ue
    d = Document()
    d.add_paragraph("3.3. Воздействие объекта на атмосферный воздух в период реконструкции")
    d.add_paragraph(LONG * 3)
    _emis(d)
    p = tmp_path / VOL
    d.save(str(p))
    ch = chunking.build_chunks(project="X", file_rel=VOL, section_code="OOS", doc_sha="0", pages=loaders.extract_docx(p))
    _s, info = ue.collect_from_chunks([dict(c["payload"], text=c["text"]) for c in ch], [VOL])
    rows = [r for r in info["rows"] if r["kind"] == ue.KIND_LIST]
    assert len(rows) == 3 and all(r["table"] == "абз. ~2 (таблица 1) (отдельная таблица файла)" for r in rows)
    assert all(ue.period_key(r["period"]) == "строительство" for r in rows)       # на main — «период не указан»
    (t,) = info["tables"]
    assert t["placed"] and t["parsed"] and t["rows"] == 3 and t["caption"] == ""


def test_c09_uprza_rows_and_source_params_from_docx(tmp_path):
    # «Параметры источников выбросов» в таблице Word: на main номер ИЗА оставался «не найден в приложении»
    from docx import Document
    from pmoos.ingest import chunking, loaders
    from pmoos.output import uprza_emissions as ue
    d = Document()
    d.add_paragraph("Приложение 3.1. Расчет выбросов на период реконструкции")
    d.add_paragraph("Параметры источников выбросов")
    _table(d, [["Учет при расч.", "№ ист.", "Наименование источника", "Вар.", "Тип", "Высота ист. (м)"],
               ["+", "6501", "Земляные работы", "1", "3", "5"]])
    _table(d, [["Код в-ва", "Наименование вещества", "Выброс, (г/с)", "Выброс, (т/г)"],
               ["0301", "Азота диоксид (Двуокись азота; пероксид азота)", "0,1000000", "1,000000"]])
    d.add_paragraph(LONG)
    p = tmp_path / VOL
    d.save(str(p))
    ch = chunking.build_chunks(project="X", file_rel=VOL, section_code="OOS", doc_sha="0", pages=loaders.extract_docx(p))
    _summ, info = ue.collect_from_chunks([dict(c["payload"], text=c["text"]) for c in ch], [VOL])
    (z,) = [x for x in info["iza"] if x["iza"] == "6501"]
    assert z["in_params"] and z["name"] == "Земляные работы"
    assert z["note"].startswith("параметры — в приложении тома")


def test_c09_wind_rose_table_from_docx_keeps_caption(tmp_path):
    # роза ветров строится из таблицы источника; подпись «Таблица 3.1.15 …» нужна, чтобы назвать таблицу и документ
    from docx import Document
    from pmoos.ingest import loaders
    from pmoos.pipeline import section_gen as G
    d = Document()
    d.add_paragraph(LONG)
    d.add_paragraph("Таблица 3.1.15 – Повторяемость направлений ветра и штилей по данным справки Псковского ЦГМС, %")
    _table(d, [["Период", "С", "СВ", "В", "ЮВ", "Ю", "ЮЗ", "З", "СЗ", "Штиль"],
               ["год", "10", "9", "8", "14", "22", "16", "12", "9", "4"]])
    p = tmp_path / "ИЭИ.docx"
    d.save(str(p))
    (unit,) = [u for u in loaders.extract_docx(p) if u["is_table"]]
    (t,) = G._wd_src_tables(unit["text"])
    assert t["no"] == "3.1.15" and t["calm"] and t["rows"][0][1] == ["10", "9", "8", "14", "22", "16", "12", "9", "4"]
    assert "ЦГМС" in t["title"] + t["ctx"]


# ───────────── совместимость: индекс, собранный прежним загрузчиком ─────────────
def _old_units():
    """Единицы тома DOCX, как их давал загрузчик до v0.63: текст, затем таблицы «таблица K» без подписи, объединённые
    ячейки повторены."""
    text = "\n".join(["3.3. Воздействие объекта на атмосферный воздух в период реконструкции",
                      "Таблица 3.4. Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции", LONG])
    tab = "\n".join(["Вещество | Вещество | Использ. критерий | Значение критерия, мг/м3 | Класс опасности | "
                     "Выброс загрязняющего вещества | Выброс загрязняющего вещества",
                     "Код | Наименование | Использ. критерий | Значение критерия, мг/м3 | Класс опасности | г/с | т/год",
                     "Земляные работы | Земляные работы | Земляные работы | Земляные работы | Земляные работы | "
                     "Земляные работы | Земляные работы"]
                    + [" | ".join(r) for r in E_ROWS] + ["Всего веществ : 3 | Всего веществ : 3 |  |  |  | 0,3500000 | 3,500000"])
    return [(None, text, False, "абз. ~3"), (None, tab, True, "таблица 1")]


def test_c09_old_index_reads_as_before():
    # охрана: таблица прежнего индекса — отдельная таблица файла без места: строки те же, период «не указан»
    from pmoos.output import uprza_emissions as ue
    res = ue.scan_document(_old_units())
    rows = [r for r in res["rows"] if r["kind"] == ue.KIND_LIST]
    assert [(r["code"], r["g_s_text"], r["t_year_text"]) for r in rows] == [
        ("0301", "0,1000000", "1,000000"), ("0304", "0,2000000", "2,000000"), ("0337", "0,0500000", "0,500000")]
    assert all(r["stage"] == "Земляные работы" and r["table"] == "таблица 1 (отдельная таблица файла)" for r in rows)
    assert all(ue.period_key(r["period"]) == "период не указан" for r in rows)
    assert all(r["status"].startswith("сверено") for r in rows)
    assert res["tables"] == [{"loc": "таблица 1", "page": None, "code_rows": 3, "parsed": True, "rows": 3}]


def test_c09_xlsx_equal_neighbour_values_are_not_merged():
    # лист XLSX: «0,5000000 | 0,5000000» — два значения, а не повтор объединённой ячейки (на main второе пропадало,
    # и строка вещества не разбиралась)
    from pmoos.output import uprza_emissions as ue
    tab = "\n".join(["Перечень загрязняющих веществ, выбрасываемых в атмосферу в период эксплуатации",
                     "Код | Наименование | Класс опасности | г/с | т/год",
                     "0301 | Азота диоксид | 3 | 0,5000000 | 0,5000000", "0337 | Углерода оксид | 4 | 0,1000000 | 0,2000000",
                     "Всего веществ : 2 |  |  | 0,6000000 | 0,7000000"])
    res = ue.scan_document([(None, tab, True, "лист 'Выбросы'")])
    assert [(r["code"], r["g_s_text"], r["t_year_text"]) for r in res["rows"]] == [
        ("0301", "0,5000000", "0,5000000"), ("0337", "0,1000000", "0,2000000")]
    assert ue.merged_repeats("таблица 7") and ue.merged_repeats("") and not ue.merged_repeats("лист 'Выбросы'")
    assert not ue.merged_repeats("абз. ~492 (таблица 13)")


def test_c09_contacts_read_title_tables_of_docx(tmp_path):
    # таблицы титула стоят между абзацами: первые «страницы» DOCX — с прежним объёмом текста и с таблицами
    from docx import Document
    from pmoos.ingest import contacts
    d = Document()
    d.add_paragraph("ООО «Проектная организация»")
    _table(d, [["Должность", "ФИО"], ["Разработал", "Петров П.П."]])
    for _k in range(8):
        d.add_paragraph(LONG * 6)
    d.add_paragraph("ГИП Иванов И.И.")
    p = tmp_path / "том.docx"
    d.save(str(p))

    class Cfg(dict):
        def get(self, k, default=None):
            return default
    txt = contacts._first_pages_text(p, Cfg())
    assert "Петров П.П." in txt and "ООО «Проектная организация»" in txt
    assert len(txt) >= 4500
