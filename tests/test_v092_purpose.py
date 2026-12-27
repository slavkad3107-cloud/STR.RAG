"""Назначение числа и комплекс книги в черновике раздела."""
import pytest

from pmoos.pipeline import section_gen as gen


BOOK = "Раздел ПД №6_ООС_том 6.2.pdf"
OTHER = "Раздел ПД №5_ПОС_том 5.1.1.1.pdf"
SITE = f"[{BOOK}, стр. 17]"
FOREIGN = f"[{OTHER}, стр. 28]"
PKS = {"1", "2"}
PAGE = ("F – площадь покрытия территории (обочина в обоих направлениях) 18 250 м2; "
        "Мсм = 72,80 т/год. Количество отходов «Смет с территории предприятия "
        "практически неопасный» при уборке дороги составит – 72,80 т/год (116,48 м3/год).")
MASS = "в источнике смёт при уборке дороги"
LAND = "в источнике площадь обочин"
OTHER_PK = "в строке ПК 2 том 5.1.1.1 относится к ПК 1"
CHAPTER = "Перечень и характеристики отходов периода строительства"


def check(text, page=PAGE, extra=None, chapter="", mapping=True):
    pages = {(BOOK, "17"): [page], (OTHER, "28"): ["Раздел 3."], **(extra or {})}
    src = gen._Src("", pages, PKS)
    if mapping:
        src._pk.update({BOOK: "2", OTHER: "1"})
    return gen.mark_value_sources(text, "", src=src, valid_pks=PKS, pages=pages, chapter=chapter)


def table(pk="ПК 2 (том 6.2)", extra="", head="Источник", label="Площадь землеотвода"):
    return (f"| Пусковой комплекс | {label}, м² | Объём отходов, т/год | {head} |\n"
            "| --- | --- | --- | --- |\n"
            f"| {pk} | 18 250 | 72,8 | {SITE} {extra} |")


def test_table_keeps_cells_and_inconsistent_links():
    marked = check(table(extra=FOREIGN), chapter=CHAPTER)
    cells = marked.splitlines()[-1].split("|")
    assert len(cells) == 6
    assert "18 250 ◈ " + LAND in cells[2]
    assert "72,8 ◈ " + MASS in cells[3]
    assert cells[4].strip().startswith(f"{SITE} {FOREIGN} ◈ {OTHER_PK}")
    assert marked.count("том 6.2, стр. 17") == 2


@pytest.mark.parametrize("title", ["Объём отходов ПСП", "Плодородный слой почвы", "Масса грунта",
                                   "Строительные отходы (крошка, металлы)", "Отходы строительства"])
def test_sentences(title):
    original = f"{title} для ПК 2 — 72,8 т/год {SITE}."
    out = check(original)
    assert MASS in out and "том 6.2, стр. 17" in out and SITE in out


@pytest.mark.parametrize("page", [
    PAGE.replace("Смет", "Смёт").replace("составит –", "составит:"),
    PAGE.replace("Смет", "СМЕТ").replace("72,80", "72.800").replace(" ", "\u00a0"),
])
def test_typography(page):
    assert MASS in check(f"Отходы ПСП для ПК 2 — 72,8 т/год {SITE}.", page)


@pytest.mark.parametrize("page", [
    PAGE.replace("72,80", "172,80"), PAGE.replace("72,80", "72,805"),
    PAGE.replace("т/год", "кг/год"), PAGE.replace("т/год", "т/сут"),
    "Рассчитан смёт при уборке дороги. Масса грунта — 72,8 т/год.",
    "Смёт при уборке дороги … 72,8 т/год.", "Мсм = 72,8 т/год.",
    PAGE + " Масса грунта 72,8 т/год.",
])
def test_unrelated_or_ambiguous_value(page):
    assert MASS not in check(f"Масса грунта для ПК 2 — 72,8 т/год {SITE}.", page)


def test_no_label_transfer_or_neighboring_page():
    query = "Отходы ПСП для ПК 2 — 72,8 т/год "
    assert MASS not in check(query + SITE, "Данные проекта.", {(BOOK, "18"): [PAGE]})
    assert MASS not in check(query + SITE + f" [{BOOK}, стр. 18].",
                             extra={(BOOK, "18"): ["Отходы ПСП 72,8 т/год."]})


@pytest.mark.parametrize("text", ["Количество смёта при уборке дороги для ПК 2 — 72,8 т/год",
                                  "Площадь обочин ПК 2 — 18 250 м²",
                                  "Площадь обочин в полосе отвода ПК 2 — 18 250 м²"])
def test_supported(text):
    assert "◈" not in check(f"{text} {SITE}.")


def test_correct_period_or_area():
    out = check(table(label="Площадь обочин"), chapter="Отходы периода эксплуатации")
    assert MASS not in out and LAND not in out and OTHER_PK not in out


def test_other_pk_requires_scheme_and_single_pk(monkeypatch):
    monkeypatch.setattr(gen, "_pk_from_token", lambda *args: None)
    assert OTHER_PK not in check(table(extra=FOREIGN), mapping=False)
    assert OTHER_PK not in check(table(pk="ПК 2 и ПК 1", extra=FOREIGN))
    assert OTHER_PK not in check(table(extra=FOREIGN, head="Источник для ПК 1"))
    assert OTHER_PK in check(table(extra=FOREIGN, head="Ссылка на том"))


def test_postprocessing_preserves_warning(monkeypatch):
    monkeypatch.setattr(gen, "_pk_from_token", lambda t, *args: {"6.2": "2", "5.1.1.1": "1"}.get(t))
    out = gen.finalize_unit_text(table(extra=FOREIGN), "9.1", CHAPTER, context=f"{SITE} {PAGE}",
                                 valid_pks=PKS, pages={(BOOK, "17"): [PAGE], (OTHER, "28"): ["Проект"]},
                                 files={BOOK, OTHER}, vtables={})
    assert all(w in out for w in (MASS, LAND, OTHER_PK, SITE, FOREIGN))


@pytest.mark.parametrize("text,warning", [
    ("Площадь землеотвода — 18 250 м², ширина обочин указана отдельно", LAND),
    ("Масса строительных отходов — 72,8 т/год, без учёта смёта", MASS),
    ("Строительные отходы — 72,8 т/год, смета представлена отдельно", MASS),
    ("Строительные отходы (щебень, металлы) вывозятся в объёме, соответствующем "
     "ежегодному образованию отходов — 72,8 т/год", MASS),
])
def test_separate_subjects(text, warning):
    assert warning in check(f"Для ПК 2 {text} {SITE}.")


def test_unrelated_soil_clause():
    text = "Для ПК 2 при эксплуатации масса отходов очистки дороги — 72,8 т/год, грунт не вывозится"
    assert MASS not in check(f"{text} {SITE}.")


def test_other_area_and_other_pk_cannot_validate_a_claim():
    target = f"Площадь землеотвода ПК 2 — 18 250 м² {SITE}."
    for other in ("Площадь землеотвода — 46 000 м², площадь покрытия дороги — 18 250 м².",
                  "Землеотвод ПК 1 — 18 250 м²."):
        assert LAND in check(target, PAGE + " " + other)
    assert LAND not in check(target, PAGE + " 18 250 м² — площадь землеотвода.")
    assert LAND in check(table(extra=FOREIGN), extra={(OTHER, "28"): ["Землеотвод 18 250 м²."]})


@pytest.mark.parametrize("pk", ["ПК II", "II пусковой комплекс", "Пусковой комплекс II"])
def test_roman_pk(pk):
    out = check(table(pk=pk, head="Основание", extra=FOREIGN), chapter=CHAPTER)
    assert all(w in out for w in (pk, MASS, LAND, OTHER_PK))


def test_alternate_labels_and_units():
    text = f"Площадь земельного отвода для ПК 2 — 18 250 м² {SITE}."
    source = "Площадь обочин составляет 18 250 кв. м."
    assert LAND in check(text, source)
    assert LAND not in check(text, source + " Площадь земельного отвода — 18 250 кв. м.")
    assert MASS in check(f"Масса отходов во время строительства ПК 2 — 72,8 т/год {SITE}.",
                         "Смёт от уборки дороги — 72,8 т/год.")


def test_period_and_subject_together(monkeypatch):
    monkeypatch.setattr(gen._Src, "occ_periods", lambda *args: [("эксплуатации", "", BOOK, 17)])
    out = check(table(), chapter=CHAPTER)
    assert MASS in out and LAND in out
    assert out.count("значение другого периода — в источнике период эксплуатации") == 2


def _comparison():
    return [
        ["Пусковой комплекс", "Длина, км", "Срок, мес.", "Человек", "Землеотвод, м²", "Масса, т/год", "Источники"],
        ["ПК 1 (том 6.1)", "15", "6", "43", "12 000", "60", f"{FOREIGN} {SITE}"],
        ["ПК 2 (том 6.2)", "16", "7", "55", "18 250 ◈ " + LAND + " — перепроверьте указанную площадь",
         "72,8 ◈ " + MASS, f"{SITE} [◈ ПРОВЕРИТЬ: архивное издание] {FOREIGN}"],
    ]


def test_comparison_docx(tmp_path):
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    rows = _comparison()
    doc = Document()
    gen._add_table(doc, rows)
    doc.save(tmp_path / "compare.docx")
    saved = Document(tmp_path / "compare.docx")
    tb = saved.tables[0]
    assert len(tb.columns) == 3 and len(tb.rows) == 7
    assert tb.rows[0]._tr.xpath("./w:trPr/w:tblHeader")
    assert tb.cell(4, 2).text == "18 250 ◈ 2"
    assert tb.cell(5, 2).text == "72,8 ◈ 3"
    assert tb.cell(6, 1).text == "см. 1" and tb.cell(6, 2).text == "◈ 4"
    assert tb.cell(2, 1).text == "6"
    assert saved.paragraphs[1].text.endswith(rows[1][-1])
    for i, j in enumerate((4, 5, 6), 2):
        p = saved.paragraphs[i]
        assert p.text.startswith(f"{i}. {rows[2][0]} · {rows[0][j]}. ")
        assert p.text.endswith(rows[2][j])
        assert p.runs[-1].font.highlight_color == WD_COLOR_INDEX.YELLOW
    assert rows == _comparison()


@pytest.mark.parametrize("kind", ["sub", "repeat", "long", "total", "empty", "no_notes"])
def test_comparison_preserves_other_tables(kind):
    rows = _comparison()
    if kind == "sub":
        rows[0].pop()
    elif kind == "repeat":
        rows[2][0] = "ПК I"
    elif kind == "long":
        rows.extend([rows[1], rows[2]])
    elif kind == "total":
        rows[2][0] = "Итого"
    elif kind == "empty":
        rows[0][3] = ""
    else:
        rows = [[c.split("◈")[0] for c in r] for r in rows]
    assert gen._comparison_view(rows) == (rows, [])
