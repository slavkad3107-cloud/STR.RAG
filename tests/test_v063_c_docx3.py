# -*- coding: utf-8 -*-
"""v0.63, линза C, допроверка круга 2 (R_C) — том из Word: где стоят подписи таблиц.

Р2-05. «Подписи под таблицами» — свойство документа в целом, и решает его перевес голосов. Голос «под» давал любой
абзац сразу после таблицы, начинающийся с «Таблица N», — в том числе фраза О таблице («Таблица 3 показывает, что …»).
В небольшом документе (одна подпись над таблицей, два таких абзаца) весь документ читался как «подписи под»: таблицам
ставилась «подпись» из фразы о ДРУГОЙ таблице, своя подпись над таблицей в единицу не попадала.
Р2-06. Разбор «подписи из одного номера» шёл перебором на абзаце «Таблица 5.10» + тысячи пробелов + знак."""
from __future__ import annotations

import time

import pytest


def _doc(tmp_path, blocks):
    """blocks: строка — абзац, список строк — таблица."""
    import docx
    d = docx.Document()
    for b in blocks:
        if isinstance(b, str):
            d.add_paragraph(b)
        else:
            t = d.add_table(rows=len(b), cols=len(b[0]))
            for r, vals in zip(t.rows, b):
                for c, v in zip(r.cells, vals):
                    c.text = v
    p = tmp_path / "том.docx"
    d.save(str(p))
    return p


WASTE = [["№", "Наименование отхода", "Код по ФККО", "Класс опасности", "Количество, т"],
         ["1", "Лом асфальтовых и асфальтобетонных покрытий", "8 30 200 01 71 4", "4", "120,5"],
         ["2", "Мусор от офисных и бытовых помещений", "7 33 100 01 72 4", "4", "3,2"]]
SMALL = [["Показатель", "Ед. изм.", "Значение"], ["Площадь", "га", "12,4"], ["Длина", "км", "16,8"]]
TEXT = [f"Абзац текста {k}: отходы передаются лицензированным организациям." for k in range(8)]


def test_sentence_about_a_table_is_not_a_caption_under_it(tmp_path):
    from pmoos.ingest import loaders as L
    blocks = (["Таблица 5.10 – Перечень отходов, образующихся в период строительства", WASTE] + TEXT
              + [SMALL, "Таблица 1 составлена по данным инженерных изысканий и уточняется."] + TEXT
              + [SMALL, "Таблица 2 приведена справочно, по данным заказчика.", "Конец."])
    texts = [b if isinstance(b, str) else None for b in blocks]
    assert L._docx_captions_below(texts) is False                # до правки: True (два «под» против одного «над»)
    tabs = [u for u in L.extract_docx(_doc(tmp_path, blocks)) if u["is_table"]]
    assert tabs[0]["text"].startswith("Таблица 5.10 – Перечень отходов")      # своя подпись — над таблицей
    assert not tabs[1]["text"].startswith("Таблица 1 составлена")             # фраза о таблице 1 — не подпись таблицы 2
    assert tabs[1]["text"].startswith("Показатель | Ед. изм. | Значение")
    # круг 3: фраза о таблице 1 стоит в двух абзацах НАД таблицей 2 — её подписью не становится (чужой номер)
    near = (["Таблица 5.10 – Перечень отходов, образующихся в период строительства", WASTE] + TEXT[:2]
            + ["Таблица 1 показывает состав отходов.", "Пояснение.", SMALL] + TEXT + ["Таблица 5.11 – Показатели", SMALL])
    tabs = [u for u in L.extract_docx(_doc(tmp_path, near)) if u["is_table"]]
    assert tabs[1]["text"].startswith("Показатель | Ед. изм. | Значение")      # на коде 4be6a3d — «Таблица 1 показывает…»
    assert tabs[2]["text"].startswith("Таблица 5.11 – Показатели")
    assert L._caption_of(["Таблица 3 показывает, что нормативы соблюдаются.", "строка"]) == ""
    assert L._caption_of(["Таблица 3 показывает динамику.", "Таблица 4 – Нормативы"]) == "Таблица 4 – Нормативы"


def test_real_captions_under_tables_are_still_read(tmp_path):
    from pmoos.ingest import loaders as L
    blocks = ([WASTE, "Таблица 5.10 – Перечень отходов, образующихся в период строительства"] + TEXT
              + [SMALL, "Таблица 5.11. Показатели участка"] + TEXT + [SMALL, "Таблица 5.12", "Размеры полосы отвода", "Конец."])
    texts = [b if isinstance(b, str) else None for b in blocks]
    assert L._docx_captions_below(texts) is True
    tabs = [u for u in L.extract_docx(_doc(tmp_path, blocks)) if u["is_table"]]
    assert tabs[0]["text"].startswith("Таблица 5.10 – Перечень отходов")
    assert tabs[1]["text"].startswith("Таблица 5.11. Показатели участка")
    assert tabs[2]["text"].startswith("Таблица 5.12 Размеры полосы отвода")


@pytest.mark.parametrize("s, ok", [
    ("Таблица 5.10", True), ("Таблица 5.10.", True), ("  Таблица № 3 –  ", True), ("таблица 7:", True),
    ("Таблица 5.10 .", True), ("Таблица 5.10 – Перечень", False), ("Таблица 5.10..", False), ("Таблица", False),
    ("Таблица 5.10 x", False), ("Продолжение таблицы 5.10", False),
])
def test_bare_caption_pattern_means_the_same(s, ok):
    from pmoos.ingest import loaders as L
    assert bool(L._T_BARE_CAPTION_RX.fullmatch(s)) is ok


def test_bare_caption_pattern_is_linear_on_long_blank_run():
    from pmoos.ingest import loaders as L
    s = "Таблица 5.10" + " " * 40000 + "x"
    t0 = time.perf_counter()
    assert L._T_BARE_CAPTION_RX.fullmatch(s) is None
    assert time.perf_counter() - t0 < 1.0                        # до правки — около 15 с (рост вчетверо на удвоение)


# ───────────── круг 3: соседи Р2-05 ─────────────
def test_sentence_about_a_table_votes_neither_way_and_is_never_a_caption_under(tmp_path):
    from pmoos.ingest import loaders as L
    T, txt = None, "Абзац текста раздела, который к таблицам не относится."
    # фраза перед таблицей — не голос «над»: документ с подписями под таблицами остаётся «под»
    assert L._docx_captions_below([T, "Таблица 5.10 – Перечень отходов", txt, "Таблица 2 показывает итог расчёта.", T,
                                   "Таблица 5.11 – Плата", txt, txt, txt, txt, txt, txt, txt]) is True
    # фраза после таблицы — не голос «под»; подпись с тире и строчной буквой — подпись
    assert L._docx_captions_below([T, "Таблица 1 составлена по данным изысканий.", txt]) is False
    assert L._docx_captions_below([T, "Таблица 1 – перечень отходов", txt]) is True
    assert L._docx_captions_below([T, "ТАБЛИЦА 1 ПЕРЕЧЕНЬ ОТХОДОВ", txt]) is True
    # в документе с подписями под таблицами фраза о таблице под таблицей — не её подпись
    assert L._docx_caption_under([T, "Таблица 3 показывает, что нормативы соблюдаются.", txt], 0) == ""
    assert L._docx_caption_under([T, "Таблица 3. Нормативы", txt], 0) == "Таблица 3. Нормативы"
    blocks = ([WASTE, "Таблица 5.10 – Перечень отходов, образующихся в период строительства"] + TEXT
              + [SMALL, "Таблица 2 приведена справочно, по данным заказчика."] + TEXT
              + [SMALL, "Таблица 5.12 – Показатели участка"] + TEXT)
    assert L._docx_captions_below([b if isinstance(b, str) else None for b in blocks]) is True
    tabs = [u for u in L.extract_docx(_doc(tmp_path, blocks)) if u["is_table"]]
    assert tabs[0]["text"].startswith("Таблица 5.10 – Перечень отходов")
    assert tabs[1]["text"].startswith("Показатель | Ед. изм. | Значение")        # фраза подписью не стала
    assert tabs[2]["text"].startswith("Таблица 5.12 – Показатели участка")


# ───────────── круг 3: Р2-06 — длинный сбойный абзац ─────────────
_LONG_CASES = {
    "пробелы и буква": lambda: "Таблица 5.10" + " " * 50000 + "x",
    "пробелы и точка": lambda: "Таблица 5.10" + " " * 50000 + ".",
    "пробелы перед номером": lambda: "Таблица" + " " * 50000 + "5",
    "одни пробелы": lambda: "Таблица" + " " * 50000,
    "пробелы в начале": lambda: " " * 50000 + "Таблица 5.10 –",
    "знак номера и пробелы": lambda: "Таблица № " + " " * 50000 + "x",
    "длинный номер": lambda: "Таблица 5." + "1." * 20000,
    "разные пробелы": lambda: "Таблица 5.10" + "\t \u00a0" * 15000 + "–",
}


@pytest.mark.parametrize("case", sorted(_LONG_CASES))
def test_caption_patterns_are_fast_on_long_broken_paragraphs(case):
    from pmoos.ingest import loaders as L
    T, s = None, _LONG_CASES[case]()
    assert 20000 <= len(s) <= 60000
    t0 = time.perf_counter()
    L._T_BARE_CAPTION_RX.fullmatch(s)
    if hasattr(L, "_T_REF_SENTENCE_RX"):
        L._T_REF_SENTENCE_RX.match(s)
    L._T_CAPTION_RX.match(s)
    L._docx_captions_below([T, s, "текст", T, s] * 20)
    L._docx_caption_under([T, s, "Название таблицы"], 0)
    L._caption_of([s, "строка названия"])
    # на коде 4be6a3d медленный случай один — «пробелы и буква» (пробелы после номера, и абзац не подпись): десятки
    # секунд; остальные семь и до правки разбирались быстро — они сторожат соседние выражения
    assert time.perf_counter() - t0 < 2.0


# ───────────── круг 3: Р2-07 — часть таблиц вида собрана, одна — нет ─────────────
VOL = "Раздел ПД №6_ООС_том 6.1.docx"
W2 = [["№ п.п.", "Наименование образующихся отходов", "Код по ФККО", "Класс опасности (I-V)", "Количество, м3", "Количество, т"],
      ["1", "Мусор от офисных и бытовых помещений организаций несортированный", "7 33 100 01 72 4", "4", "1,500", "1,700"],
      ["2", "Отходы (мусор) от строительных и ремонтных работ", "8 90 000 01 72 4", "4", "2,000", "3,000"],
      ["Итого:", "", "", "", "3,500", "4,700"]]
W3 = [W2[0], ["1", "Смет с территории предприятия малоопасный", "7 33 390 01 71 4", "4", "0,500", "0,700"],
      ["Итого:", "", "", "", "0,500", "0,700"]]
LONG = "Текст раздела с описанием проектных решений и природоохранных мероприятий на участке работ. " * 4


def _vt(tmp_path, blocks):
    from pmoos.ingest import chunking, loaders
    from pmoos.pipeline import volume_tables as VT
    import docx
    d = docx.Document()
    for b in blocks:
        if isinstance(b, str):
            d.add_paragraph(b)
        else:
            t = d.add_table(rows=len(b), cols=len(b[0]))
            for r, vals in zip(t.rows, b):
                for c, v in zip(r.cells, vals):
                    if v:
                        c.text = v
    p = tmp_path / VOL
    d.save(str(p))
    ch = chunking.build_chunks(project="X", file_rel=VOL, section_code="OOS", doc_sha="0", pages=loaders.extract_docx(p))
    return VT.collect("X", {"1": VOL}, chunks=[dict(c["payload"], text=c["text"]) for c in ch])


def test_one_of_two_waste_tables_assembled_is_said_aloud(tmp_path):
    from pmoos.pipeline import volume_tables as VT
    # две таблицы отходов: у первой подпись над таблицей, у второй — под (в томе с подписями «над»): вторая не собрана.
    # На коде 4be6a3d — молча (пояснение было только когда не собрано ни одной)
    blocks = ["5.2. Отходы периода реконструкции", "Таблица 5.10 – Перечень отходов, образующихся при реконструкции автомобильной дороги",
              W2, LONG, "Таблица 5.3 – Показатели участка", SMALL, LONG, "5.3. Отходы периода эксплуатации", W3,
              "Таблица 5.16 – Перечень отходов, образующихся на объекте в период эксплуатации", LONG, LONG]
    V = _vt(tmp_path, blocks)
    got = [t["table_no"] for ts in V.waste.values() for t in ts]
    assert got == ["5.10"]
    note = V.notes[("waste", "1")]
    assert note.startswith("таблица тома DOCX с графой «Код по ФККО» (абз. ~6 (таблица 3)) в таблицы отходов программы не вошла")
    assert "нет подписи «Таблица N …»" in note and "загрузите том заново" in note and len(note) < 330
    (t,) = [t for ts in V.waste.values() for t in ts]
    assert t["src_locs"] == ["абз. ~2 (таблица 1)"]             # откуда взяты строки собранной таблицы


def test_no_false_note_when_all_tables_are_assembled(tmp_path):
    # обе таблицы с подписями над ними; вторая разорвана на две таблицы Word (продолжение — без подписи и без шапки):
    # строки продолжения вошли в таблицу программы — пояснения нет
    cont = [["3", "Лом асфальтовых и асфальтобетонных покрытий", "8 30 200 01 71 4", "4", "5,000", "9,000"],
            ["Итого:", "", "", "", "8,500", "13,700"]]
    blocks = ["Таблица 5.10 – Перечень отходов, образующихся при реконструкции автомобильной дороги", W2[:3], cont, LONG,
              "Таблица 5.16 – Перечень отходов, образующихся на объекте в период эксплуатации", W3, LONG]
    V = _vt(tmp_path, blocks)
    assert sorted(t["table_no"] for ts in V.waste.values() for t in ts) == ["5.10", "5.16"]
    assert V.notes == {}
    w = [t for ts in V.waste.values() for t in ts if t["table_no"] == "5.10"][0]
    assert sum(1 for it in w["items"] if it["type"] == "row") == 3 and len(w["src_locs"]) == 2
    # таблица с графой «Код по ФККО» со СВОЕЙ подписью, которую разбор не берёт (не перечень отходов), — без пояснения
    other = [["Наименование отхода", "Код по ФККО", "Количество, т", "Способ обращения"], ["Мусор", "7 33 100 01 72 4", "1,7", "размещение"]]
    V = _vt(tmp_path, blocks + ["Таблица 5.20 – Способы обращения с отходами", other, LONG])
    assert V.notes == {}


def test_pdf_tables_carry_no_source_mark():
    # у томов PDF поля src_locs нет — таблицы программы те же, что были (сдаточные не меняются)
    from pmoos.pipeline import volume_tables as VT
    text = ("Таблица 5.10. Перечень отходов, образующихся при реконструкции\n№\nп.п.\nНаименование образующихся отходов\n"
            "Код по ФККО\nКласс опасности\nКоличество, т\n1\nМусор от офисных и бытовых помещений\n7 33 100 01 72 4\n4\n1,700\n"
            "Итого:\n1,700\n")
    (t,) = VT.parse_waste_tables([(73, text, False, "стр. 73")])
    assert "src_locs" not in t and "_src" not in t
