"""Период, номер варианта и графа учёта берутся из разных частей одного документа."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from pmoos.output import uprza_delivery, source_page
from pmoos.output import uprza_participation as part
from pmoos.output.uprza_export import build_uprza_export
from pmoos.output import uprza_emissions
from pmoos.projects import register_project

TITLE = """УПРЗА
ВИД: 2, Эксплуатация 2032
ВР: 3, Основной вариант
Расчёт: «Расчёт рассеивания по МРР-2017» (лето)"""
LEGEND = """Параметры источников выбросов
Учет:
"%" - источник учитывается с исключением из фона;
"+" - источник учитывается без исключения из фона;
"-" - источник не учитывается и его вклад исключается из фона.
При отсутствии отметок источник не учитывается.
Типы источников:
3 - Неорганизованный;"""
TEMPLATE = "Испытание ИЗА"
NAME = "ООС Том 8.1.pdf"


def corpus(path, *, sign="+", hide="", cover="", legend=LEGEND, title=TITLE, frame=True, repeat=False):
    import fitz

    with fitz.open() as doc:

        def new():
            page = doc.new_page(width=540, height=400)
            page.insert_font(fontname="Sample", fontbuffer=fitz.Font("helv").buffer)
            return page

        def write(x, y, s, key="normal"):
            page.insert_text((x, y), s, fontname="Sample", fontsize=9, render_mode=3 if key == hide else 0)
            if key == cover:
                page.draw_rect((x - 1, y - 9, x + 15, y + 1), fill=(1, 1, 1), color=(1, 1, 1))

        for year in range(2 if repeat else 1):
            page = new()
            write(15, 35, title.replace("2032", "2042" if year else "2032"), "title")
            page = new()
            write(15, 22, legend, "legend")
            cols = [20, 105, 145, 287, 323, 355, 465]
            if frame:
                for x in cols:
                    page.draw_line((x, 150), (x, 215), width=0.5)
                for y in (150, 172, 193, 215):
                    page.draw_line((20, y), (465, y), width=0.5)
            for x, label in zip(
                cols, ("Учет при расч.", "№ ист.", "Наименование источника", "Вар.", "Тип", "Высота ист. (м)")
            ):
                write(x + 3, 164, label, "header")
            write(105, 185, "№ пл.: 7, № цеха: 4", "site")
            for x, s, key in zip(
                cols,
                ("%" if year else sign, "7104", "Учебный источник", "4", "3", "6,25"),
                ("sign", "number", "name", "var", "type", "height"),
            ):
                if s:
                    write(x + 11 if key == "sign" else x + 4, 207, s, key)
        doc.save(path)


def inspect(tmp_path, **options):
    path = tmp_path / NAME
    corpus(path, **options)
    return part.inspect_pdf(path, [dict(iza="7104", pages_params=[2, 4])])


@pytest.mark.parametrize("sign", ["+", "%", "-", ""])
def test_visible_column(tmp_path, sign):
    (row,) = inspect(tmp_path, sign=sign)
    assert row["flag"] == sign and row["meaning"] == part._MEANING[sign]
    assert row["hd"] == 1 and row["pdf"] == row["legend_pdf"] == row["site_pdf"] == 2
    assert row["site"] == "7" and row["shop"] == "4" and row["kind"] == "2"
    assert row["variant"] == "3" and row["var"] == "4" and row["h"] == "6,25"
    assert row["type_name"] == "Неорганизованный" and 0 < row["top"] < row["bottom"] < 1


@pytest.mark.parametrize("mode", ["hide", "cover"])
@pytest.mark.parametrize(
    "field", ["title", "legend", "header", "site", "sign", "number", "name", "var", "type", "height"]
)
def test_obscured_is_not_proof(tmp_path, mode, field):
    assert not any(row["flag"] is not None for row in inspect(tmp_path, **{mode: field}))


@pytest.mark.parametrize("sign", ["?", "*", "x", "0"])
def test_other_is_not_blank(tmp_path, sign):
    (row,) = inspect(tmp_path, sign=sign)
    assert row["flag"] is None


@pytest.mark.parametrize(
    "changes",
    [
        dict(frame=False),
        dict(legend="Параметры источников выбросов"),
        dict(title=""),
        dict(title=TITLE.replace("УПРЗА", "Другая таблица")),
        dict(title=TITLE.replace("рассеивания", "массы")),
        dict(title=TITLE + "\nВР: 4, Новый вариант"),
        dict(legend=LEGEND.replace("с исключением", "без исключения")),
        dict(legend=LEGEND.replace("при отсутствии", "без").replace("При отсутствии", "Без")),
        dict(legend=LEGEND.replace("не учитывается.", "учитывается.")),
        dict(legend=LEGEND.replace("Параметры источников выбросов", "Расчёт")),
    ],
)
def test_ambiguous_evidence(tmp_path, changes):
    assert not inspect(tmp_path, **changes)


def test_same_number_two_years(tmp_path):
    a, b = inspect(tmp_path, repeat=True)
    assert a["iza"] == b["iza"] == "7104" and (a["hd"], b["hd"]) == (1, 3)
    assert (a["pdf"], b["pdf"]) == (2, 4)
    assert a["period"].endswith("2032") and b["period"].endswith("2042")
    assert a["flag"] == "+" and b["flag"] == "%"


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    from pmoos.output import issue_sources as docs

    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    register_project(TEMPLATE)
    doc = tmp_path / NAME
    corpus(doc, repeat=True)
    file_sha = docs._hash(doc)
    monkeypatch.setattr(docs, "_upload", lambda root, name: doc)
    items = [
        dict(file=NAME, iza="7104", name="Участок", pages_text=[1], pages_params=[2, 4], in_params=True),
        dict(file=NAME, iza="7105", name="Участок", pages_text=[1], pages_params=[], only_range=True),
    ]
    proof = part.participation(tmp_path, {NAME: file_sha}, items)
    monkeypatch.setattr(
        uprza_emissions, "collect_from_index", lambda project: ([], dict(iza=items, participation=proof))
    )
    return build_uprza_export(TEMPLATE), file_sha


def test_materials_are_separate(prepared):
    data, file_sha = prepared
    saved = uprza_delivery.previous(TEMPLATE)
    assert saved["revision"] == data["revision"]
    a, b, c = saved["report"]["participation"]
    assert a["flag"] == "+" and b["flag"] == "%" and a["sha"] == b["sha"] == file_sha
    assert a["status"] == b["status"] == "read" and c["status"] == "missing" and c["pdf"] is None
    assert c["mention"] == 1 and "диапазоне" in c["meaning"]
    txt = data["zadanie"].read_text("utf-8-sig")
    assert "эксплуатация 2032" in txt and "эксплуатация 2042" in txt
    assert "[+]" in txt and "[%]" in txt and "7105" in txt
    assert "ВР 3" in txt and "вариант источника 4" in txt
    columns = data["istochniki"].read_text("cp1251").splitlines()[0].split(";")
    assert len(columns) == 15 and columns[1] == "Тип (по легенде тома)"


def request(data, index=0, field="pdf", **changes):
    return dict(dict(project=TEMPLATE, revision=data["revision"], index=index, part=field), **changes)


@pytest.mark.parametrize(
    "index,field,page",
    [
        (0, "pdf", 2),
        (1, "pdf", 4),
        (0, "hd", 1),
        (1, "hd", 3),
        (2, "mention", 1),
        (1, "site_pdf", 4),
        (0, "legend_pdf", 2),
    ],
)
def test_send_only_registered_address(prepared, index, field, page, monkeypatch):
    from app.gui.server import api_uprza_page

    data, digest = prepared
    show = Mock(return_value={"page": page})
    monkeypatch.setattr(source_page, "read_page", show)
    body = request(data, index, field, file="иной.pdf", page=888, sha="устаревшая")
    assert api_uprza_page({}, body)["page"] == page
    show.assert_called_once_with(TEMPLATE, NAME, digest, page)


@pytest.mark.parametrize(
    "index,field",
    [
        (-1, "pdf"),
        (True, "pdf"),
        (1.0, "pdf"),
        (77, "pdf"),
        (0, "name"),
        (0, "variant"),
        (0, "top"),
        (2, "legend_pdf"),
        (2, "pdf"),
    ],
)
def test_bad_row_cannot_open(prepared, index, field, monkeypatch):
    data, _ = prepared
    show = Mock(side_effect=AssertionError)
    monkeypatch.setattr(source_page, "read_page", show)
    with pytest.raises(ValueError):
        part.read_page(request(data, index, field))
    show.assert_not_called()


@pytest.mark.parametrize("fault", ["changed", "prior", "during", "missing", "other", "blank", "bad"])
def test_stale_material(prepared, fault, monkeypatch):
    data, _ = prepared
    body = request(data)
    if fault == "changed":
        data["istochniki"].write_bytes(b"edited")
    if fault == "prior":
        body["revision"] = "previous"
    if fault == "other":
        body["project"] = "Отдельный проект"
    if fault == "blank":
        body["project"] = " "
    if fault == "bad":
        body = None

    def show(*args):
        if fault == "during":
            data["zadanie"].write_bytes(b"edited")
            return dict(image="old")
        if fault == "missing":
            return {"missing": True}
        raise AssertionError

    monkeypatch.setattr(source_page, "read_page", show)
    with pytest.raises(ValueError):
        part.read_page(body)


BASE = dict(
    iza="7201",
    file=NAME,
    hd=4,
    kind="1",
    variant="2",
    var="3",
    site="1",
    shop="0",
    flag="+",
    meaning="Учтён",
    status="read",
)


@pytest.mark.parametrize("field", ["iza", "file", "hd", "kind", "variant", "var", "site", "shop"])
def test_distinct_records_not_collapsed(field):
    rows = [dict(BASE), dict(BASE, flag="-", **{field: "another"})]
    part._mark_repeated(rows)
    assert [r["status"] for r in rows] == ["read", "read"]


@pytest.mark.parametrize("sign", ["+", "%", "-", "", None])
def test_repeat_calls_for_manual_review(sign):
    rows = [dict(BASE), dict(BASE, flag=sign)]
    part._mark_repeated(rows)
    assert all(r["status"] == "repeat" for r in rows)
    assert [r["flag"] for r in rows] == ["+", sign]
    assert ("расходятся" in rows[0]["meaning"]) == (sign != "+")


@pytest.mark.parametrize("name", ["ООС.docx", "ООС.pdf"])
def test_no_original_no_confirmation(tmp_path, monkeypatch, name):
    monkeypatch.setattr(part, "inspect_pdf", Mock(side_effect=AssertionError))
    (record,) = part.participation(tmp_path, {}, [dict(iza="7104", file=name, pages_params=[1])])
    assert record["status"] == "missing" and record["sha"] is None
