"""Автономные проверки на настоящей векторной сетке с текстом PDF."""
import json

import pytest

from pmoos.output import waste_tables

fitz = pytest.importorskip("fitz")
extract = waste_tables.extract

_CAPTION = "Таблица 12.30. Бытовые отходы, образующиеся на объекте"
_X = (30, 155, 282, 368, 444, 524, 624, 720)
_Y = (0, 60, 82, 116, 150, 184)
_TEXT = {
    (0, 0): "Удельная норма\nнакопления бытовых\nотходов N, м3/год",
    (0, 1): "К - коэффициент,\nучитывающий фактическое\nколичество рабочих дней",
    (0, 2): "Расчётная\nединица mj",
    (0, 3): "Плотность ρ,\nт/м3",
    (0, 4): "Общее количество\nрасчетных\nединиц mj",
    (0, 5): "Количество бытовых отходов М",
    (1, 5): "м3",
    (1, 6): "т",
    (2, 0): "Рабочие 0,30\n(120 раб. дней)",
    (2, 1): "120/240",
    (2, 2): "на 1 рабочего",
    (2, 3): "0,135",
    (2, 4): "11",
    (2, 5): "1,650",
    (2, 6): "0,223",
    (3, 0): "Сотрудники 1,20\n(120 рабочих дней)",
    (3, 1): "120/240=0,50",
    (3, 2): "на 1 сотрудника",
    (3, 3): "0,1",
    (3, 4): "2",
    (3, 5): "1,200",
    (3, 6): "0,120",
    (4, 0): "Итого по строительству:",
    (4, 5): "2,850\n(0,024 м3 в день)",
    (4, 6): "0,343\n(0,003 т в день)",
}


def _draw(page, *, top=65, caption=_CAPTION, changes=None, mode=None, hide=None, skip=None):
    """Доступный в PyMuPDF шрифт с кириллицей, без шрифтов компьютера."""
    font = "Fixture"
    page.insert_font(fontname=font, fontbuffer=fitz.Font("helv").buffer)
    if caption:
        page.insert_text((_X[0], top - 8), caption, fontsize=10, fontname=font,
                         render_mode=3 if hide == "caption" else 0)
    for i, dy in enumerate(_Y):
        page.draw_line((_X[5 if i == 1 else 0], top + dy), (_X[-1], top + dy), width=.55)
    for j, x in enumerate(_X):
        if j != skip:
            page.draw_line((x, top + (_Y[1] if j == 6 else 0)),
                           (x, top + _Y[4 if 1 <= j <= 4 else 5]), width=.55)
    for (i, j), text in {**_TEXT, **(changes or {})}.items():
        if not text:
            continue
        x, y = _X[j] + 4, top + _Y[i] + 13
        key = (i, j)
        if key == (2, 4) and mode == "boundary":
            x = _X[5] - 8
        colored = key == (2, 4) and mode == "white"
        page.insert_text((x, y), text, fontsize=8, fontname=font,
                         color=(1, 1, 1) if colored else (0, 0, 0),
                         render_mode=3 if key == hide else 0)
        if key == (2, 4) and mode == "twice":
            page.insert_text((x, y), text, fontsize=8, fontname=font)
    cover = fitz.Rect(_X[4] + 2, top + _Y[2] + 3, _X[4] + 17, top + _Y[2] + 18)
    if mode == "title":
        page.draw_rect(fitz.Rect(128, top - 20, 230, top - 5), color=None, fill=(1, 1, 1))
    if mode == "fill":
        page.draw_rect(cover, color=None, fill=(1, 1, 1))
    if mode == "image":
        page.insert_image(cover, stream=page.get_pixmap(clip=cover).tobytes())
    if mode == "mark":
        page.add_redact_annot(cover)
    if mode == "strike":
        page.draw_line((cover.x0, cover.y0 + 7), (cover.x1, cover.y0 + 7), width=1.5)


def _pdf(second=None, **options):
    with fitz.open() as doc:
        page = doc.new_page(width=750, height=610)
        _draw(page, **options)
        if second is not None:
            _draw(page, top=350, **second)
        return doc.tobytes()


def _extract(**kwargs):
    with fitz.open(stream=_pdf(**kwargs), filetype="pdf") as doc:
        return extract(doc, 1)


def test_full_grid_and_printed_precision():
    t, = _extract()
    assert t["number"] == "12.30" and t["page"] == 1 and t["caption"] == _CAPTION
    assert t["page_size"] == [750, 610] and not t["issues"]
    assert t["bbox"] == pytest.approx((30, 65, 720, 249), abs=.1)
    first, second = t["rows"]
    assert [first[k] for k in ("role", "N", "days", "K", "K_printed", "rho", "people", "V", "M")] == [
        "Рабочие", "0,30", "120", "120/240", "", "0,135", "11", "1,650", "0,223"]
    assert first["precision"]["N"] == 2 and first["precision"]["people"] == 0
    assert "K_printed" not in first["positions"] and "K_printed" not in first["precision"]
    assert second["role"] == "Сотрудники" and second["days"] == "120"
    assert (second["K"], second["K_raw"], second["K_printed"]) == ("120/240", "120/240=0,50", "0,50")
    assert (second["V"], second["precision"]["V"], second["precision"]["K_printed"]) == ("1,200", 3, 2)
    assert second["positions"]["K"][2] < second["positions"]["K_printed"][0]
    assert second["raw"][0] == "Сотрудники 1,20 (120 рабочих дней)"
    assert second["boxes"][3] == pytest.approx((368, 181, 444, 215), abs=.1)
    total = t["total"]
    assert [total[k] for k in ("V", "M", "V_per_day", "M_per_day")] == ["2,850", "0,343", "0,024", "0,003"]
    assert total["positions"]["V"][3] <= total["positions"]["V_per_day"][1] + .01
    assert total["boxes"][0] == pytest.approx((30, 215, 524, 249), abs=.1)
    assert total["boxes"][1:5] == [None] * 4
    for i, row in enumerate((first, second, total), 2):
        assert row["page"] == 1 and row["line"] == i + 1
        assert t["raw"][i] == row["raw"] and t["boxes"][i] == row["boxes"]
    assert json.loads(json.dumps(t)) == t


def test_separate_printed_values_are_not_recalculated():
    t, = _extract(caption="Таблица №9 — ТКО",
                  changes={(2, 1): "121 / 240 = 0.50", (2, 4): "10",
                           (4, 5): "150", (4, 6): "2.0"})
    assert t["number"] == "9"
    row = t["rows"][0]
    assert (row["days"], row["K"], row["K_printed"], row["K_raw"]) == (
        "120", "121/240", "0.50", "121 / 240 = 0.50")
    assert t["total"]["V"] == "150" and t["total"]["M"] == "2.0"
    assert t["total"]["M_per_day"] == t["total"]["V_per_day"] == ""
    assert t["total"]["precision"] == {"V": 0, "M": 1}


@pytest.mark.parametrize("i, j, change", [
    (0, 0, "Удельная норма\nнакопления бытовых\nотходов N, м3/день"),
    (0, 1, "К - коэффициент территории"),
    (0, 2, "Код ФККО"),
    (0, 3, "Плотность ρ,\nкг/м3"),
    (0, 4, "Общая масса"),
    (0, 5, "Стоимость"),
    (1, 5, "т"), (1, 6, "м3"),
    (2, 0, "Оплата 0,30\n(120 раб. дней)"),
    (2, 0, "Рабочие 0,30\n(12 месяцев)"),
    (2, 1, "120*240"), (2, 1, "120/240=0,5=0,6"), (2, 1, "120/000"), (2, 1, "0/240"),
    (2, 1, "0,5"), (2, 1, "120/240=50%"), (2, 1, "-120/240"),
    (2, 2, "на 1 сотрудника"), (2, 2, "на 10 рабочих"),
    (2, 3, "0,13 0,15"), (2, 4, "11,1"), (2, 4, "1 1"),
    (2, 5, "1,2.3"), (2, 5, "-2,6"), (2, 6, ""), (3, 3, "—"),
    (3, 6, "1E2"), (4, 0, "Итого за месяц"), (4, 5, "1,2 (2 т в день)"),
    (4, 6, "1 (0,1 кг в день)"), (4, 6, "0,343"),
])
def test_bad_unit_ambiguous_value_or_missing_cell(i, j, change):
    assert not _extract(changes={(i, j): change})


@pytest.mark.parametrize("caption", [
    "", "Таблица 12.30. Расчет платы", "Таблица 12.30. Уровни шума",
    "Таблица Бытовые отходы", "Таблица 5.1. Бытовые отходы. Таблица 5.2",
    "Таблица 5.1. Бытовые отходы, кг/сутки", "Таблица 5.1-5.3. Бытовые отходы",
])
def test_caption_must_identify_one_table(caption):
    assert not _extract(caption=caption)


@pytest.mark.parametrize("mode", ["boundary", "white", "twice", "fill", "title", "image", "mark", "strike"])
def test_obscured_duplicated_or_crossing_grid(mode):
    assert not _extract(mode=mode)


@pytest.mark.parametrize("hide", ["caption", (0, 3), (2, 4), (4, 5)])
def test_invisible_text(hide):
    assert not _extract(hide=hide)


def test_wrong_grid_or_repeated_role():
    assert not _extract(skip=3)
    assert not _extract(changes={(3, 0): _TEXT[2, 0], (3, 2): _TEXT[2, 2]})


def test_duplicate_number_cannot_select_first_grid_even_when_second_is_invalid():
    assert not _extract(second={})
    assert not _extract(second={"changes": {(2, 3): "0,2 0,1"}})
    first, second = _extract(second={"caption": "Таблица 2.4. ТКО"})
    assert [first["number"], second["number"]] == ["12.30", "2.4"]


def test_boundaries_and_repeat_on_another_page():
    with fitz.open(stream=_pdf(), filetype="pdf") as doc:
        doc.new_page(pno=0)
        assert not extract(doc, 1)
        assert extract(doc, 2)[0]["rows"][0]["page"] == 2
        for bad in (False, 0, -1, 1.0, "2", 3):
            with pytest.raises(ValueError):
                extract(doc, bad)
        doc[1].set_rotation(90)
        assert not extract(doc, 2)
    with pytest.raises(ValueError):
        extract(doc, 1)


def _outside(rows, second=None):
    """Текст независимо от того, удалось ли найти сетку для него."""
    with fitz.open(stream=_pdf(second=second), filetype="pdf") as doc:
        page = doc[0]
        for x, y, text in rows:
            page.insert_text((x, y), text, fontname="Fixture", fontsize=8)
        return extract(doc, 1)


@pytest.mark.parametrize("text", [
    "Таблица 12.30.", "Таблица №12.30. ТКО", "Продолжение таблицы 12.30",
    "Окончание таблицы №12.30", _CAPTION,
])
def test_second_title_without_grid(text):
    assert not _outside([(30, 328, text)])


@pytest.mark.parametrize("extra", [
    [], [(34, 269, "Продолжение таблицы 12.30")],
    [(34, 269, "Сотрудники 1,20"), (448, 269, "22")],
])
def test_conflicting_total_or_overprinted_row_outside_grid(extra):
    total = [(34, 269, "Итого по строительству:"), (528, 269, "9,999"), (628, 269, "1,000")]
    assert not _outside(extra + total)
    assert not _outside([(34, 269, "Сотрудники 1,20"), (448, 269, "22")])
    assert not _outside([(34, 269, "Итого: 9,999 1,000")])


@pytest.mark.parametrize("phrase", [
    "См. таблицу 12.30.", "Сводка (таблица 12.30) подтверждает расчёт.",
    "Таблица 12.30 показывает расчёт для данного участка.",
    "Таблица 12.30 содержит два вида исходных данных.",
    "Итого по строительству получено 0,343 т отходов.", "Таблица 12.301. ТКО",
])
def test_prose_and_other_table_numbers_are_not_duplicates(phrase):
    t, = _outside([(34, 269, phrase)])
    assert t["number"] == "12.30"


def test_ambiguous_grid_does_not_hide_valid_other_grid():
    other = {"caption": "Таблица 4.1. ТКО"}
    for rows in ([(34, 269, _CAPTION)], [(34, 269, "Итого:"), (528, 269, "9,999")]):
        table, = _outside(rows, second=other)
        assert table["number"] == "4.1"


@pytest.mark.parametrize("edge", [449, 454, 456])
def test_clipped_digit(edge):
    # Область вывода отдельной текстовой команды обрезает часть напечатанного 11.
    with fitz.open(stream=_pdf(), filetype="pdf") as doc:
        page = doc[0]
        commands = [ref for ref in page.get_contents() if b"448 450" in doc.xref_stream(ref)]
        ref, = commands
        clip = f"q 0 0 {edge} 610 re W n\n".encode()
        doc.update_stream(ref, clip + doc.xref_stream(ref) + b"\nQ")
        assert not extract(doc, 1)


@pytest.mark.parametrize("width", [5, 11])
def test_digit_has_to_be_visible_on_the_actual_background(width):
    with fitz.open(stream=_pdf(), filetype="pdf") as doc:
        page = doc[0]
        # Фон до печати оставляет текст и его рамку, но теряется одна или обе цифры.
        page.draw_rect((447, 152, 447 + width, 162), fill=(0, 0, 0), color=None, overlay=False)
        assert not extract(doc, 1)


def test_pale_text_on_white_background():
    with fitz.open(stream=_pdf(changes={(2, 4): ""}), filetype="pdf") as doc:
        doc[0].insert_text((448, 160), "11", fontname="Fixture", fontsize=8, color=(.9, .9, .9))
        assert not extract(doc, 1)


@pytest.mark.parametrize("height", [5, 6.5, 7, 7.5])
def test_dark_underlay_only_over_ink_and_not_the_full_font_box(height):
    with fitz.open(stream=_pdf(), filetype="pdf") as doc:
        page = doc[0]
        page.draw_rect((447, 160-height, 458, 160), fill=(0, 0, 0), color=None, overlay=False)
        assert not extract(doc, 1)


@pytest.mark.parametrize("label, amount_y", [
    ("Всего по строительству:", 269), ("Итого:", 280), ("Итого по строительству:", 280),
    ("Сумма:", 269), ("Всего:", 280),
])
def test_loose_sum_label_with_amounts_on_same_or_next_line(label, amount_y):
    assert not _outside([(34, 269, label), (528, amount_y, "9,999"), (628, amount_y, "1,000")])


def test_decimal_separator_must_not_be_covered():
    with fitz.open(stream=_pdf(), filetype="pdf") as doc:
        page = doc[0]
        comma, = [box for span in page.get_texttrace() for code, _, _, box in span["chars"]
                  if code == ord(",") and 524 < box[0] < 539 and 147 < box[1] < 181]
        page.draw_rect((comma[0], 159.6, comma[2], 163), color=None, fill=(1, 1, 1))
        assert not extract(doc, 1)
