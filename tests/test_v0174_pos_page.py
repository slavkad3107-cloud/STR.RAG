"""Ведомость в ПОС. Марка установки и количество оборудования из разных ячеек."""
import json

import pytest

from pmoos.output import wash_pos_page as mod

fitz = pytest.importorskip("fitz")
CODE = "101-П-4/ПОС1"
MODEL = "Роса-К-2"
TOPIC = "27. Потребность в основных строительных машинах и механизмах."
NOTE = ("Приведенная в таблице строительная техника может быть заменена на другую, с",
        "аналогичными характеристиками.")


def _pdf(problem="", steps=2, model=MODEL, number="7"):
    from pmoos.output.pdf_reference import _font_path

    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для создания PDF нужен шрифт Windows")
    with fitz.open() as pdf:
        def line(s, x, y, hidden=False):
            p.insert_text((x, y), str(s), fontname="T1", fontfile=font, fontsize=11,
                          render_mode=3 if hidden else 0)

        def grid(y):
            for x in (61, 294, 444, 555):
                if problem == "missing" and y > 101 and x == 444:
                    continue
                black = (1, 1, 1) if problem == "white" and y > 101 and x == 444 else (0, 0, 0)
                p.draw_rect(fitz.Rect(x, y, x+.6, y+22), color=None, fill=black)

        for i in range(2):
            p = pdf.new_page(width=590, height=800)
            line("Часть 4. IV пусковой комплекс", 45, 70)
            line(CODE, 45, 100)
            line("Том 9.2.2" if i and problem == "volume" else "Том 9.2.1", 45, 130)
        for i in range(steps+1):
            p = pdf.new_page(width=590, height=800)
            for k, s in enumerate(("Инв.", "Подп.", "Взам.")):
                line(s, 10, 220+25*k)
            line(("111-П-4/ПОС1" if problem == "seal" and i == 1 else CODE)+"-ПЗ", 310, 772)
            for k, s in enumerate(("Изм.", "Дата", "Подпись")):
                line(s, 22+85*k, 772)
            line("Лист", 525, 742)
            line(1 if i == 1 and problem == "page" else i+8, 530, 770)
            line(42 if i == 1 and problem == "corner" else i+12, 550, 25)
            if not i:
                line("27. Введение" if problem == "topic" else TOPIC, 65, 86)
            elif i == 1 and problem == "other":
                line("28. Потребность в воде", 65, 86)
            if i == 1 and problem == "gap":
                continue
            grid(101)
            line("Наименование", 80, 117)
            line("Количество" if problem == "swapped" else "Марка", 320, 117)
            line("Марка" if problem == "swapped" else "Количество", 466, 117)
            if i == 1 and problem == "empty_table":
                continue
            grid(128 if i == 1 and problem == "disconnected" else 123.5)
            if i != steps:
                line("Строительная машина", 80, 139)
                line("АБВ", 320, 139)
                line("5", 470, 139)
                if i == 1 and problem == "new_topic":
                    line("28. Потребность в воде", 65, 201)
                if i == 1 and problem == "duplicate_header":
                    line(TOPIC, 65, 201)
                continue
            line("Пункт мойки колёс", 80, 139)
            line(model, 320, 139)
            line(number, 470, 181 if problem == "shifted" else 139, problem == "hidden")
            if problem == "extra":
                line("0", 495, 139)
            elif problem == "duplicate":
                line("Пункт мойки колес", 80, 330)
            elif problem == "overlap":
                line("0", 470, 139)
            elif problem == "erased":
                p.draw_rect(fitz.Rect(461, 125, 489, 144), fill=(1, 1, 1))
            elif problem == "stamp":
                p.draw_rect(fitz.Rect(520, 759, 548, 777), fill=(1, 1, 1))
            elif problem == "image":
                p.insert_image(fitz.Rect(482, 127, 489, 138), stream=b"P6\n1 1\n255\n\x00\x00\x00")
            elif problem == "annotation":
                p.add_text_annot((475, 130), "9")
            if problem != "no_note":
                line(NOTE[0], 65, 182)
                line(NOTE[1], 65, 199, problem == "hide_note")
        return pdf.tobytes()


def _checked(raw, result=None):
    if result is None:
        result = mod._review(raw)
    with mod.source_page._PDF_LOCK:
        return mod.validate(json.loads(json.dumps(result)), raw)


@pytest.mark.parametrize("steps", [0, 1, 2])
def test_three_separate_cells_and_original_pages(steps):
    data = _checked(_pdf(steps=steps))
    assert data["pages"] == steps+3
    assert data["title"] == dict(code=CODE, token="9.2.1", count=2, pk="4")
    hit, = data["hits"]
    assert hit["point"] == "27" and hit["header"] == TOPIC
    assert hit["lines"] == ["Пункт мойки колёс", MODEL, "7"]
    assert hit["model"] == MODEL and hit["quantity"] == 7
    assert hit["page"] == steps+3 and hit["sheet"] == steps+8 and hit["corner"] == steps+12
    assert hit["heading_page"] == 3 and hit["heading_sheet"] == 8 and hit["heading_box"]
    assert hit["note"] == " ".join(NOTE) and hit["note_box"] and hit["note_page"] == hit["page"]
    assert hit["image"] and bool(hit.get("heading_image")) == bool(steps) and "note_image" not in hit
    a, b, c = hit["boxes"]
    assert a[2] < b[0] < b[2] < c[0]


def test_no_note_in_document():
    hit, = _checked(_pdf("no_note", model="Роса-17", number="12"))["hits"]
    assert hit["quantity"] == 12 and hit["model"] == "Роса-17"
    assert not hit["note"] and hit["note_page"] == 0 and not hit["note_box"]


@pytest.mark.parametrize("problem", [
    "volume", "seal", "page", "corner", "topic", "other", "swapped", "missing", "white",
    "gap", "empty_table", "disconnected", "new_topic", "duplicate_header",
    "shifted", "hidden", "extra", "duplicate", "overlap", "erased", "image", "annotation", "stamp", "hide_note",
])
def test_unreliable_pdf(problem):
    with pytest.raises(ValueError):
        _checked(_pdf(problem))


@pytest.mark.parametrize("number", ["", "-", "0", "7.5", "01", "7 0", "7 шт."])
def test_no_quantity_from_model(number):
    with pytest.raises(ValueError):
        _checked(_pdf(number=number))


@pytest.mark.parametrize("field", ["digest", "title", "pk", "count", "quantity", "position",
                                   "heading", "stamp", "model", "note", "skip", "drop_note", "drop_title"])
def test_independent_check(field):
    raw = _pdf()
    result = mod._review(raw)
    frames = result["frames"]
    row = frames[-1]["row"]["cells"]
    if field == "digest":
        raw = _pdf(number="9")
    elif field == "title":
        result["title"]["token"] = "9.2.2"
    elif field == "pk":
        result["title"]["pk"] = "5"
    elif field == "count":
        result["title"]["count"] = 0
    elif field == "drop_title":
        result["title"]["count"] = 1
    elif field == "quantity":
        row[-1][0] = "2"
    elif field == "position":
        row[-1][1][0] = 270
    elif field == "heading":
        frames[0]["heading"][0] = TOPIC.replace("27", "37")
    elif field == "stamp":
        frames[-1]["stamp"][2][0] = "15"
    elif field == "model":
        row[1][0] = "Роса-К-5"
    elif field == "note":
        frames[-1]["note"][0][0] += " НЕ"
    elif field == "drop_note":
        frames[-1]["note"] = []
    elif field == "skip":
        frames.pop(1)
    with pytest.raises(ValueError):
        _checked(raw, result)
