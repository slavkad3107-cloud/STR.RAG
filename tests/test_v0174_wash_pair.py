"""Учебный состав ПД, привязка оригиналов и повторная проверка перед переносом."""
from copy import deepcopy
from pathlib import Path

import pytest

from app.gui import server
from pmoos.output import source_page, wash_link_review as link, wash_pos_review as pos
from pmoos.output.pdf_reference import _font_path

TITLE = dict(code="122-П-2/ООС", pk="2", count=2, token="6.2")
ROW = ["5.1.2", "122-П-2/ПОС1", "Проект организации строительства.", "Часть 2. II пусковой комплекс"]
OOS = ["6.2", "122-П-2/ООС", "Мероприятия по охране окружающей", "среды. Часть 2. II пусковой комплекс"]
FILES = ["ООС_том 6.2.pdf", "ПОС_том 5.1.2.pdf"]
BODY = dict(project="Учебный", number="7", action="wash_pos", revision="123", shown_sha="a"*64)


@pytest.mark.parametrize("i,value", [(0, "5.1.20"), (0, "5.2.2"), (0, "5.1.2.2"), (0, "5.1.2.1"),
                                     (1, "123-П-2/ПОС1"), (1, "122-П-2/ПОС10"), (1, "122-П-2/ПОС2"),
                                     (1, "122-П-20/ПОС1"), (1, "122-П-2/ПОС.СВСУ1"),
                                     (2, ROW[2]+" Мост"), (3, "Часть 3. II пусковой комплекс"),
                                     (3, "Часть 2. III пусковой комплекс"), (3, ROW[3]+" А")])
def test_wrong_sibling(i, value):
    values = ROW.copy()
    values[i] = value
    with pytest.raises(ValueError):
        link._identity(TITLE, values, True)


def test_primary_book():
    link._identity(TITLE, ["5.1.2.1", *ROW[1:3], "Часть 2. Книга 1. II пусковой комплекс"], True)
    link._identity(TITLE, OOS, False)


def sample(problem=None):
    fitz = pytest.importorskip("fitz")
    from tests.test_v0133_wash import FIRST, SECOND
    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для учебной книги нужен шрифт Windows")
    with fitz.open() as pdf:
        def line(x, y, label):
            p.insert_text((x, y), label, fontname="T1", fontfile=font, fontsize=9)

        for _ in range(2):
            p = pdf.new_page(width=700, height=800)
            line(80, 60, TITLE["code"])
            line(80, 95, "Том 6.2")
            line(80, 140, ROW[3])
        for i in range(1+int(problem == "duplicate")):
            if i:
                for _ in range(30):
                    pdf.new_page()
            p = pdf.new_page(width=700, height=800)
            if problem != "nostamp":
                line(350, 765, "125-П-СП" if problem == "foreign" else "122-П-СП")
            if problem in ("changed", "covered"):
                p.draw_rect((348, 752, 410, 768), color=None, fill=(1, 1, 1))
                if problem == "changed":
                    line(350, 765, "125-П-СП")
            for y in (50, 80, 110):
                for x in (60, 130, 280, 540, 645):
                    if x == 280 and y == 80 and problem == "missing":
                        continue
                    fill = (1, 1, 1) if x == 130 and y == 80 and problem == "white" else (0, 0, 0)
                    p.draw_rect((x, y, x+1, y+28), fill=fill, color=None)
            for s, x, y in zip(link._HEADER, [76, 80, 150, 300, 555], [61, 73, 67, 67, 67]):
                line(x, y, s)
            for row, y in ((ROW, 97), (OOS, 127)):
                line(75, y, row[0])
                line(150, y+int(problem == "next" and row is ROW)*30, row[1])
                line(300, y-6, row[2])
                line(300, y+6, row[3])
            if problem == "fragment":
                line(550, 97, "Исключено")
            if problem == "drawing":
                p.draw_oval((115, 89, 120, 98))
            if problem == "raster":
                mark = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 5, 9))
                mark.clear_with(0)
                p.insert_image((245, 89, 250, 98), pixmap=mark)
            if problem == "mask":
                p.draw_rect((76, 89, 84, 98), color=None, fill=(1, 1, 1))
            if problem == "second":
                line(75, 186, ROW[0])
        for sheet, lines in enumerate((FIRST, SECOND), 20):
            p = pdf.new_page(width=700, height=800)
            for x, label in [(320, TITLE["code"]), (560, "Лист"), (615, str(sheet))]:
                line(x, 756, label)
            line(615, 24, str(sheet))
            for i, s in enumerate(lines):
                line(80, 92+i*18, s)
        return pdf.tobytes()


@pytest.fixture(scope="module")
def original():
    raw = sample()
    return raw, link._review(raw)


def test_two_books_in_composition(original):
    raw, _ = original
    data = link.analyze(raw)
    assert data["mapped"]["token"] == "5.1.2" and data["oos"]["token"] == "6.2"
    assert data["inputs"]["units"] == 1 and data["inputs"]["pdf"] == 5
    assert data["mapped"]["image"].startswith("data:image/png")


@pytest.mark.parametrize("problem", ["duplicate", "missing", "next", "mask", "white", "fragment", "second",
                                     "nostamp", "foreign", "covered", "changed", "drawing", "raster"])
def test_bad_row(problem):
    with pytest.raises(ValueError):
        link._review(sample(problem))


@pytest.mark.parametrize("part,mode", [("pos", "sheet"), ("pos", "shift"), ("oos", "shift"),
                                       ("oos", "nan"), ("pos", "text"), ("oos", "text"), ("pos", "stamp")])
def test_recheck_worker(original, part, mode):
    raw, result = original
    result = deepcopy(result)
    hit = result["mapped"][part]
    if mode == "sheet":
        hit["page"] = 4
    elif mode == "stamp":
        hit["stamp"] = ("122-П-СП", [340, 733, 400, 745])
    elif mode == "text":
        hit["records"][6] = ("122-П-2/ПОС", hit["records"][6][1])
    else:
        hit["records"][6][1][0] = float("nan") if mode == "nan" else 196
    with pytest.raises(ValueError):
        link.validate(result, raw)


@pytest.mark.parametrize("patch", [dict(pos_sha="b"*64), dict(pos_file=FILES[1]),
                                   dict(pos_file=FILES[1], pos_sha=""), dict(shown_sha=None),
                                   dict(number=7), dict(revision=" "), dict(quantity="5"), dict(file=FILES[1])])
def test_api_extra_fields(patch, monkeypatch):
    monkeypatch.setattr(server, "_citation_card", lambda *_: pytest.fail("Рано читать карточку"))
    with pytest.raises(ValueError):
        server.api_source_review({}, dict(BODY, **patch))


@pytest.mark.parametrize("change", ["file", "sha", "empty", "mismatch", "replaced", "wrong_pk", "wrong_volume",
                                    "wrong_code", "gone", "edition", "other", "alias", "duplicate", "valid", "fee"])
def test_existing_pair(monkeypatch, change):
    from tests.test_v0133_wash import TASK, FEE
    root = Path("example")
    answer = dict(number="7", remark=(FEE if change == "fee" else TASK).replace("8.2", "6.2"),
                  target_volumes=["6.2"], oos_volume=FILES[0])
    sha, digest = "a"*64, "b"*64
    files = {FILES[0]: dict(section="OOS", raw_sha=sha), FILES[1]: dict(section="POS", raw_sha=digest)}
    if change == "other":
        files[FILES[1]]["section"] = "OOS"
    if change == "alias":
        files["копия.pdf"] = dict(raw_sha=digest)
    if change == "duplicate":
        files["другая/том 5.1.2.pdf"] = dict(raw_sha="c"*64)
    monkeypatch.setattr(source_page, "_index_state", lambda p: (root, dict(files=files)))
    monkeypatch.setattr(source_page, "_index_entry", lambda *a, **k: (root, None, sha))
    monkeypatch.setattr(pos.staff, "_source", lambda *a: (FILES[1], (root, None, digest)))
    monkeypatch.setattr(pos.staff, "_files", lambda *a, verify=False: [int(verify and change == "replaced")])
    monkeypatch.setattr(pos.issue_sources, "_editions", lambda r, e, selected, **kw:
                        {FILES[1].casefold()} if change == "edition" else set())
    t = dict(pk="2", token=ROW[0], code=ROW[1])
    if change.startswith("wrong_"):
        t[change[6:].replace("volume", "token")] += "1"
    def read(project, name, expected, page, **mode):
        if name == FILES[0]:
            assert mode == dict(wash_link=True) and expected == sha
            return dict(sha256=sha, page=1, title=TITLE, mapped=dict(token=ROW[0], code=ROW[1]), oos={},
                        inputs=dict(pdf=5, sheet=21, hours="2", days=100, flow="1,2", humidity="10", appendix=7))
        assert name == FILES[1] and mode == dict(wash_pos=True) and expected == digest
        return dict(missing=change == "gone", title=t, page=1, sha256=digest, hits=[
            dict(page=8, sheet=6, lines=["Пункт мойки колес", "АБ", "4"], model="АБ", quantity=4, point="7")])
    monkeypatch.setattr(source_page, "read_page", read)
    copy = deepcopy(answer)
    def get():
        return pos.inspect("Учебный", answer, "c"*64 if change == "mismatch" else sha,
                           pos_sha={"sha": "c"*64, "empty": None}.get(change, digest),
                           pos_file="иной" if change == "file" else FILES[1])
    if change in ("valid", "fee"):
        r = get()
        if change == "valid":
            msg = r["data_request"]
            assert "5.1.2" in msg and "указано 4" in msg and "2 ч/сут" in msg and "\n" not in msg
        else:
            assert "data_request" not in r
    else:
        with pytest.raises(ValueError):
            get()
    assert answer == copy


def test_cache_isolation(monkeypatch):
    monkeypatch.setattr(source_page, "_WASH_LAST", {})
    calls = []
    def analyze(raw, page):
        calls.append(raw)
        return {"hits": [dict(value=raw)]}
    def read(value):
        return source_page._wash_analysis("pos", analyze, value, 1, value)
    read("a")["hits"][0]["value"] = "broken"
    assert read("a")["hits"][0]["value"] == "a"
    assert read("b")["hits"][0]["value"] == "b"
    assert calls == ["a", "b"]


@pytest.mark.parametrize("mode", [dict(wash_link=True, wash_pos=True), dict(wash_link=True, wash=True),
                                  dict(wash_pos=True, fee=True)])
def test_mutually_exclusive(mode):
    with pytest.raises(ValueError, match="один вид"):
        source_page.read_page("Учебный", "ООС.pdf", "a"*64, 1, **mode)
