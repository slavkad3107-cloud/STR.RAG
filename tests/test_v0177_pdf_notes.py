"""Видимость пометок и просмотр нескольких мест одной правки."""
import hashlib
import json

import fitz
import pytest

from app.gui import server
from pmoos.output.pdf_patch import annotate_pdf
from pmoos.paths import project_paths
from pmoos.projects import register_project

QUOTE = "Total transport volume in the current year"
EDIT = dict(number="12", edit_was=QUOTE, edit_shall="New transport plan", warn="Уточнить расчёт")
LOOSE = dict(EDIT, place_unreliable=True, place_why="Проверить место по оригиналу")
ANGLES = (0, 90, 180, 270)


def mark(source, target, items):
    data = source.read_bytes()
    result = annotate_pdf(source, items, target)
    assert source.read_bytes() == data
    with fitz.open(source) as old, fitz.open(target) as new:
        assert old.get_toc(simple=False) == new.get_toc(simple=False)[:len(old.get_toc())]
        assert len(new) == len(old)
        for page in new:
            prior = old[page.number]
            assert page.read_contents() == prior.read_contents()
            assert (page.cropbox, page.rotation) == (prior.cropbox, prior.rotation)
            original = {a.info["id"] for a in prior.annots()}
            areas = []
            for ann in page.annots():
                if ann.type[1] != "Text" or ann.info["id"] in original:
                    continue
                if ann.flags & fitz.PDF_ANNOT_IS_NO_VIEW:
                    assert not ann.flags & fitz.PDF_ANNOT_IS_PRINT
                    continue
                area = ann.rect * page.rotation_matrix
                assert area in page.rect
                assert not any(area.intersects(other) for other in areas)
                areas.append(area)
                pix = prior.get_pixmap(matrix=fitz.Matrix(2, 2), clip=area)
                assert min(pix.samples) == 255
    return result


@pytest.mark.parametrize("rotation", ANGLES)
@pytest.mark.parametrize("crop", [True, False])
def test_text_and_drawing_clear(tmp_path, rotation, crop):
    src, dst = tmp_path / "source.pdf", tmp_path / "work.pdf"
    with fitz.open() as pdf:
        p = pdf.new_page(width=440, height=350)
        if crop:
            p.set_cropbox(fitz.Rect(34, 20, 404, 340))
        p.insert_text((32, 90), "9) " + QUOTE)
        p.draw_rect((3, 73, 28, 97), fill=(0, 0, 0))
        p.add_text_annot((2, 2), "Existing note")
        p.set_rotation(rotation)
        pdf.set_toc([[1, "Original", 1]])
        pdf.save(src)
    result = mark(src, dst, [EDIT])
    assert result["no_icons"] == 0 and result["placed"] == 1
    with fitz.open(dst) as pdf:
        p = pdf[0]
        comments = [a.info["content"] for a in p.annots() if a.type[1] == "Text"]
        assert comments[0] == "Existing note"
        assert EDIT["warn"] in comments[1] and "стр. 1 PDF" in comments[1]


@pytest.mark.parametrize("rotation", ANGLES)
def test_many_notes_and_existing_link(tmp_path, rotation):
    src, dst = tmp_path / "source.pdf", tmp_path / "work.pdf"
    with fitz.open() as pdf:
        p = pdf.new_page(width=440, height=530)
        p.insert_link(dict(kind=fitz.LINK_GOTO, page=0,
                           **{"from": fitz.Rect(0, 0, 50, 180)}))
        p.set_rotation(rotation)
        pdf.save(src)
    items = [dict(LOOSE, number=str(n)) for n in range(50)]
    result = mark(src, dst, items)
    assert result["loose"] == len(items) and not result["no_icons"]
    with fitz.open(dst) as pdf:
        p = pdf[0]
        link = p.get_links()[0]["from"]
        notes = list(p.annots())
        assert len(notes) == len(items)
        for a in notes:
            assert not (a.rect * p.rotation_matrix).intersects(link)
            assert EDIT["warn"] in a.info["content"]


@pytest.mark.parametrize("rotation", ANGLES)
@pytest.mark.parametrize("item", [EDIT, LOOSE])
def test_keep_comments_without_free_space(tmp_path, rotation, item):
    src, dst = tmp_path / "source.pdf", tmp_path / "work.pdf"
    with fitz.open() as pdf:
        p = pdf.new_page(width=390, height=220)
        p.draw_rect(p.rect, fill=(0.8, 0.8, 0.8))
        p.insert_text((55, 90), QUOTE)
        p.set_rotation(rotation)
        pdf.save(src)
    result = mark(src, dst, [item])
    row = result["rows"][0]
    assert result["no_icons"] == 1
    assert row["no_icon_pages"] == row["no_icon_places"] == [1]
    assert "Без значка" in row["note"]
    with fitz.open(dst) as pdf:
        p = pdf[0]
        a, = p.annots()
        assert EDIT["warn"] in a.info["content"] and EDIT["edit_shall"] in a.info["content"]
        if item is EDIT:
            assert a.type[1] == "Highlight" and "БЫЛО: " + QUOTE in a.info["content"]
            assert "подсветке" in row["note"]
        else:
            assert a.flags & fitz.PDF_ANNOT_IS_NO_VIEW
            assert p.get_pixmap().samples == p.get_pixmap(annots=False).samples
            assert LOOSE["place_why"] in row["note"] and "перечень" in row["note"]


@pytest.mark.parametrize("same_page", [True, False])
def test_separate_locations_when_only_second_icon_is_missing(tmp_path, same_page):
    src, dst = tmp_path / "source.pdf", tmp_path / "work.pdf"
    with fitz.open() as pdf:
        p = pdf.new_page(width=440, height=350)
        p.insert_text((52, 48), QUOTE)
        if not same_page:
            p = pdf.new_page(width=440, height=350)
        p.draw_rect((0, 130, 440, 350), fill=(0.8, 0.8, 0.8))
        p.insert_text((52, 222), QUOTE)
        pdf.save(src)
    item = dict(EDIT, edit_location="Main text", occurrences=2, place_labels=["A", "B"])
    result = mark(src, dst, [item])
    row = result["rows"][0]
    last = 1 if same_page else 2
    assert row["pages"] == [1, last] and row["no_icon_pages"] == [last]
    assert row["no_icon_places"] == [2] and "2 из 2" in row["note"]
    with fitz.open(dst) as pdf:
        notes = [a.info["content"] for p in pdf for a in p.annots() if a.info.get("content")]
        assert len(notes) == 2
        for note, label, page in zip(notes, "AB", (1, last)):
            assert f"ГДЕ: {label}, стр. {page} PDF" in note
            assert "АДРЕС ИЗ ОТВЕТА: Main text" in note


@pytest.fixture
def preview():
    project = "Сверка страниц"
    register_project(project)
    out = project_paths(project)["out"]
    out.mkdir(exist_ok=True, parents=True)
    file = out/"Volume.pdf"
    with fitz.open() as pdf:
        for i in range(3):
            pg = pdf.new_page(width=250, height=230)
            pg.insert_text((32, 90), f"Chapter {i+1}")
        pdf.save(file)
    row = dict(number="5", page=1, pages=[1, 3])
    report = {"at": "test", "output_keys": {file.name: hashlib.sha256(file.read_bytes()).hexdigest()},
              "volumes": [{"pdf": {"output": str(file), "rows": [row]}}]}
    meta = out/"КОРР_финал-проверка.json"
    meta.write_text(json.dumps(report), "utf-8")
    return dict(project=project, v=0, r=0, number="5", at="test"), file, meta, report


def test_preview_only_selected_location(preview):
    q, file, _, _ = preview
    with fitz.open(file) as pdf:
        data = [pg.get_pixmap(matrix=fitz.Matrix(2.4, 2.4)).tobytes("png") for pg in pdf]
    assert len(set(data)) == 3
    for extra, i in [({}, 0), ({"place": "1"}, 2), ({"place": "0"}, 0)]:
        assert server.api_correction_page(q | extra, None) == ("image/png", data[i])
    file.write_bytes(file.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="изменился"):
        server.api_correction_page(q | {"place": "1"}, None)


@pytest.mark.parametrize("extra", [{"place": value} for value in ("", "-1", 2, "1.5", "1a", "1234567", None)]
                         + [{"number": "4"}, {"at": "old"}, {"v": -1}, {"r": 1}, {"release": "old"}])
def test_bad_location_or_stale_preview(preview, extra):
    q, _, _, _ = preview
    with pytest.raises(ValueError):
        server.api_correction_page(q | {"place": "1"} | extra, None)


@pytest.mark.parametrize("pages", [[1, -1], [1, False], [1, 4], [1, "3"], "13", [2, 3], [1]])
def test_broken_location_list(preview, pages):
    q, _, meta, report = preview
    report["volumes"][0]["pdf"]["rows"][0]["pages"] = pages
    meta.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError):
        server.api_correction_page(q | {"place": "1"}, None)


@pytest.mark.parametrize("rotation", ANGLES)
def test_selected_marks_only_even_on_same_page(tmp_path, preview, rotation):
    q, file, meta, report = preview
    src = tmp_path / "source.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=470, height=440)
        page.insert_text((55, 55), QUOTE)
        page.insert_text((55, 180), QUOTE)
        own = page.add_text_annot((100, 370), "Keep this original note")
        own.set_info(title="STR.RAG №5")
        own.update()
        page.set_rotation(rotation)
        pdf.save(src)
    edit = dict(EDIT, number="5", occurrences=2)
    result = mark(src, file, [edit, LOOSE])
    first, second = result["rows"]
    assert len(first["preview_marks"]) == 2 and len(second["preview_marks"]) == 1
    report["volumes"][0]["pdf"] = result
    raw = file.read_bytes()
    report["output_keys"][file.name] = hashlib.sha256(raw).hexdigest()
    meta.write_text(json.dumps(report), encoding="utf-8")
    renders = set()
    for r, place in [(0, 0), (0, 1), (1, 0)]:
        row = result["rows"][r]
        request = q | dict(r=r, number=row["number"], place=str(place))
        pic = server.api_correction_page(request, None)[1]
        with fitz.open(file) as pdf:
            page = pdf[0]
            markers = list(page.annots())
            assert markers[0].info["content"] == "Keep this original note"
            # Независимый эталон по порядку аннотаций. Исключить другие
            # с помощью удаления из временной страницы, не трогая файл.
            keep = {(0, 0): [1, 2], (0, 1): [3, 4], (1, 0): [5]}[r, place]
            for i, marker in reversed(list(enumerate(markers))):
                if i and i not in keep:
                    page.delete_annot(marker)
            assert pic == page.get_pixmap(matrix=fitz.Matrix(2.4, 2.4)).tobytes("png")
        renders.add(pic)
    assert len(renders) == 3 and file.read_bytes() == raw
    first["preview_marks"][0][0] = "unknown"
    meta.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="Пометки"):
        server.api_correction_page(q, None)
