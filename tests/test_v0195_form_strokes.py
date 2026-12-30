"""Штрихи PDF над видимым текстом ведомости. Только учебные страницы в памяти."""

import fitz
import pytest

from pmoos.ingest.form_strokes import stroke_masks


@pytest.fixture
def page():
    with fitz.open() as doc:
        yield doc.new_page(width=320, height=180)


def _letter(page):
    page.insert_text((100, 79), "X", fontsize=12)
    text = page.get_texttrace()[-1]
    rect = fitz.Rect(text["chars"][0][3])
    return (rect.tl + rect.br) / 2


@pytest.mark.parametrize("dy, hit", [(0, True), (11, True), (13, False)])
def test_white_line_thickness(page, dy, hit):
    center = _letter(page)
    y = center.y + dy
    page.draw_line((90, y), (250, y), color=(1, 1, 1), width=24)
    masks = stroke_masks(page, page.rect)
    assert bool(masks) == hit
    if hit:
        seq, rect = masks[0]
        assert center in rect and page.get_bboxlog()[seq][0] == "stroke-path"
        assert seq > page.get_texttrace()[0]["seqno"]


@pytest.mark.parametrize("offset, hit", [(0, True), (16, False)])
def test_diagonal_distance_not_full_bounds(page, offset, hit):
    p = _letter(page)
    page.draw_line((p.x + 55, p.y + 55 + offset), (p.x - 55, p.y - 55 + offset), width=8)
    assert bool(stroke_masks(page, page.rect)) == hit


@pytest.mark.parametrize("quad", [False, True])
def test_border_does_not_cover_inside(page, quad):
    p = _letter(page)
    rect = fitz.Rect(43, 40, 260, 145)
    if quad:
        page.draw_quad(fitz.Quad((43, 40), (260, 34), (36, 149), (252, 145)), width=7)
    else:
        page.draw_rect(rect, width=7)
    assert not stroke_masks(page, page.rect)
    page.draw_rect(fitz.Rect(p.x, 40, 260, 145), width=7)
    assert stroke_masks(page, page.rect)


def test_under_text_and_grid(page):
    page.draw_line((35, 75), (290, 75), width=30)
    p = _letter(page)
    for y in (40, 65, 87, 107, 161):
        page.draw_line((40, y), (296, y), width=1.5)
    for x in (40, 89, 180, 246, 296):
        page.draw_line((x, 40), (x, 161), width=1.5)
    page.draw_line((50, p.y), (270, p.y), width=20, stroke_opacity=0)
    assert not stroke_masks(page, page.rect)


@pytest.mark.parametrize("cap, hit", [(0, False), (1, True), (2, True)])
def test_end_of_line(page, cap, hit):
    p = _letter(page)
    page.draw_line((p.x + 2, p.y), (230, p.y), width=10, lineCap=cap)
    assert bool(stroke_masks(page, page.rect)) == hit


@pytest.mark.parametrize("distance, hit", [(14, False), (23, True)])
def test_dashes_and_gaps(page, distance, hit):
    p = _letter(page)
    page.draw_line((p.x - distance, p.y), (255, p.y), width=8, dashes="[10 10] 0")
    assert bool(stroke_masks(page, page.rect)) == hit


def test_outside_table(page):
    p = _letter(page)
    page.draw_line((50, p.y), (280, p.y), width=30)
    assert not stroke_masks(page, fitz.Rect(130, 23, 300, 127))


def test_full_check_covered_remark(page):
    from types import SimpleNamespace
    from pmoos.ingest.form_visibility import check_pdf

    # Порядок как в ведомости. Рамка и сетка проведены после букв.
    p = _letter(page)
    box = fitz.Rect(30, 30, 290, 160)
    grid = SimpleNamespace(bbox=box)
    page.draw_rect(box, width=4)
    page.draw_line((80, 30), (80, 160), width=2)
    check_pdf(page, grid, False)
    page.draw_line((90, p.y), (280, p.y), color=(1, 1, 1), width=24)
    with pytest.raises(ValueError, match="Текст закрыт"):
        check_pdf(page, grid, False)
