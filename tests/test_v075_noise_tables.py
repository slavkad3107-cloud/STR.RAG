"""Учебный PDF с кириллицей. Проверка печатных ячеек без арифметики."""
import json

import pytest

from pmoos.output.noise_tables import extract

fitz = pytest.importorskip("fitz")

CAP = "Таблица 7.12. Уровни шума при одновременной работе установок"
HEAD = ("№ п/п", "Наименование расчётной величины", "Значение величины")
SUB = ("", "Одновременная работа двух установок", "12,3")
A = ("1", "Работа вентилятора, La, дБА", "22,5")
B = ("2", "Работа насоса, La, дБА", "34,0")
TOTAL = ("3", "La сумм, дБА", "51")
NORM = ("4", "L норм. экв., дБА", "54")
DELTA = ("5", "dLсниж, дБА", "-3")


def _draw(page, rows, y=94, caption=CAP, dx=0, hide=None, skip=None, displace=None, shift=10):
    # Кириллические глифы из самого PyMuPDF без привязки к шрифтам ОС.
    page.insert_font(fontname="TestFont", fontbuffer=fitz.Font("helv").buffer)
    xs = [x + dx for x in (45, 98, 373, 524)]
    if caption:
        page.insert_text((xs[0], y-8), caption, fontsize=9, fontname="TestFont")
    for i in range(len(rows)+1):
        page.draw_line((xs[0], y+i*22), (xs[3], y+i*22), width=.55)
    for i, row in enumerate(rows):
        for j, x in enumerate(xs):
            if skip != (i, j):
                page.draw_line((x, y+i*22), (x, y+(i+1)*22), width=.55)
        for j, field in enumerate(row):
            if field:
                delta = shift if displace == (i, j) else 0
                page.insert_text((xs[j]+3, y+i*22+14+delta), field, fontsize=9, fontname="TestFont",
                                 render_mode=3 if hide == (i, j) else 0)


def _pdf(rows=(HEAD, SUB, A, B, TOTAL, NORM, DELTA), **kwargs):
    with fitz.open() as doc:
        _draw(doc.new_page(), rows, **kwargs)
        return doc.tobytes()


def test_real_pdf_with_empty_cells_and_unassigned_level():
    n, (t,) = extract(_pdf(), 1)
    assert n == t["start"] == t["end"] == 1
    assert t["number"] == "7.12" and t["caption"] == CAP
    assert t["heading"] == SUB[1] and t["total"] == "51" and t["total_page"] == 1
    assert t["page_sizes"] == {"1": [595, 842]}
    assert not t["issues"] and "status" not in t
    assert [[r["ordinal"], r["name"], r["value"]] for r in t["rows"]] == [list(x) for x in (SUB, A, B)]
    assert t["rows"][0]["cell_boxes"][0] == pytest.approx([45, 116, 98, 138], abs=.1)
    assert t["rows"][0]["cell_boxes"][2] == pytest.approx([373, 116, 524, 138], abs=.1)
    assert t["total_boxes"][2] == pytest.approx([373, 182, 524, 204], abs=.1)
    assert json.loads(json.dumps(t)) == t
    _, (t,) = extract(_pdf([HEAD, (*SUB[:2], ""), A, B, TOTAL]), 1)
    assert not t["issues"] and [r["value"] for r in t["rows"]] == ["", "22,5", "34,0"]
    assert len(t["rows"][0]["cell_boxes"]) == 3


def _split(first, second, *, top=45, bottom=692, **kwargs):
    with fitz.open() as doc:
        _draw(doc.new_page(), first, y=bottom)
        _draw(doc.new_page(), second, y=top, caption=kwargs.pop("caption", ""), **kwargs)
        return doc.tobytes()


@pytest.mark.parametrize("cut", [3, 4, 5, 6])
def test_continuation_keeps_physical_addresses(cut):
    rows = (HEAD, SUB, A, B, TOTAL, NORM, DELTA)
    raw = _split(rows[:cut], (HEAD, *rows[cut:]))
    pages, (t,) = extract(raw, 1)
    assert pages == t["end"] == 2 and t["start"] == 1 and not t["issues"]
    assert t["total"] == "51" and t["total_page"] == (2 if cut < 5 else 1)
    assert [r["value"] for r in t["after_total"]] == ["54", "-3"]
    assert t["after_total"][-1]["page"] == 2
    assert t["rows"][-1]["page"] == (2 if cut == 3 else 1)
    assert set(t["page_sizes"]) == {"1", "2"}
    assert extract(raw, 2) == (2, [])


@pytest.mark.parametrize("change", ["caption", "different", "restart", "number", "columns", "middle", "top",
                                    "scan", "foreign", "offset"])
def test_next_table_cannot_supply_a_missing_sum(change):
    continuation = [HEAD, TOTAL, NORM, DELTA]
    opts = {}
    if change == "caption":
        opts["caption"] = CAP.replace("7.12", "7.13")
    elif change == "different":
        continuation[0] = ("N", *HEAD[1:])
    elif change == "restart":
        continuation[1] = ("1", *TOTAL[1:])
    elif change == "number":
        continuation[2] = ("9", *NORM[1:])
    elif change == "columns":
        opts["dx"] = 4
    elif change == "middle":
        opts["top"] = 360
    elif change == "top":
        opts["bottom"] = 115
    elif change == "foreign":
        continuation[1] = ("3", "Мощность установки, кВт", "74")
    elif change == "offset":
        opts["displace"] = (1, 2)
    else:
        opts["hide"] = (1, 2)
    raw = _split((HEAD, SUB, A, B), continuation, **opts)
    _, (t,) = extract(raw, 1)
    assert t["issues"] and not t["total"] and t["end"] == 1


@pytest.mark.parametrize("i,change", [
    (0, ("№", "Место измерения", "Значение величины")),
    (1, ("", SUB[1], "22 и 24")),
    (2, ("1", A[1], "")),
    (2, ("", A[1], "25")),
    (2, ("1", "", "25")),
    (2, ("1", "La, дБА", "25")),
    (2, ("1", A[1], "22,3 23,4")),
    (2, ("1", "Работа насоса, Lmax, дБА", "25")),
    (2, ("1", "Работа насоса, La, дБ", "25")),
    (2, ("1", "Работа в октавной полосе, La, дБА", "25")),
    (3, ("1", *B[1:])),
    (4, ("3", TOTAL[1], "")),
    (4, ("3", "La сумм, дБ", "37")),
    (4, ("5", *TOTAL[1:])),
    (5, ("4", *TOTAL[1:])),
    (5, ("4", *A[1:])),
])
def test_malformed_data_never_marked_as_unambiguous(i, change):
    rows = [HEAD, SUB, A, B, TOTAL, NORM, DELTA]
    rows[i] = change
    _, (t,) = extract(_pdf(rows), 1)
    assert t["issues"]


def test_repeated_number_ambiguous_and_new_caption_is_not_a_continuation():
    with fitz.open() as doc:
        page = doc.new_page()
        _draw(page, [HEAD, SUB, A, B, TOTAL], y=85)
        _draw(page, [HEAD, SUB, A, B, TOTAL], y=305)
        _, (a, b) = extract(doc.tobytes(), 1)
        assert a["issues"] and b["issues"]
        assert a["rows"][0]["cell_boxes"][0][1] < b["rows"][0]["cell_boxes"][0][1]


def test_skip_unrelated_table_and_do_not_use_caption_range_as_number():
    assert extract(_pdf(caption="Таблица 8.3. Параметры электроснабжения"), 1) == (1, [])
    for cap in (CAP.replace("7.12", "7.12-7.15"), CAP.replace("7.12", "7.12 – 7.15")):
        _, tables = extract(_pdf(caption=cap), 1)
        assert all(t["issues"] for t in tables)


def test_do_not_silently_count_merged_or_invisible_cells():
    for options in ({"skip": (1, 1)}, {"hide": (2, 2)}):
        _, tables = extract(_pdf(**options), 1)
        assert all(t["issues"] and not t["rows"] for t in tables)


@pytest.mark.parametrize("shift", [7, 10])
def test_number_touching_next_row_requires_manual_check(shift):
    # Выход рамки шрифта за предел в 1 пункт и уход самой базовой линии за границу.
    # В обоих случаях центр числа остаётся внутри исходной строки.
    _, (t,) = extract(_pdf(displace=(2, 2), shift=shift), 1)
    assert t["issues"] and not t["rows"]


@pytest.mark.parametrize("overlap", [True, False])
def test_image_inside_or_outside_grid(overlap):
    with fitz.open() as doc:
        page = doc.new_page()
        _draw(page, [HEAD, SUB, A, B, TOTAL])
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 5, 5), False)
        pix.clear_with(255)
        y = 140 if overlap else 510
        page.insert_image(fitz.Rect(375, y, 405, y+15), pixmap=pix)
        _, (t,) = extract(doc.tobytes(), 1)
    assert bool(t["issues"]) == overlap


def test_only_the_requested_page_and_only_necessary_continuation(monkeypatch):
    from pmoos.ingest import loaders
    called = []
    real = loaders.pdf_page_tables

    def checked(page, *args):
        called.append(page.number + 1)
        return real(page, *args)

    monkeypatch.setattr(loaders, "pdf_page_tables", checked)
    with fitz.open() as doc:
        doc.new_page()
        _draw(doc.new_page(), [HEAD, SUB, A, B, TOTAL])
        doc.new_page()
        assert extract(doc.tobytes(), 2)[1]
    assert called == [2]


@pytest.mark.parametrize("page", [-1, 0, 2, 1.0, True])
def test_bad_page_and_bad_pdf(page):
    with pytest.raises(ValueError):
        extract(_pdf(), page)
    with pytest.raises(ValueError):
        extract(b"invalid-pdf", 1)
