"""Страницы первичного расчёта, две формы отчёта, контроль полноты справочника."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from pmoos import entities
from pmoos.output import source_page, uprza_delivery, uprza_emissions, uprza_export
from pmoos.output import uprza_participation as participation
from pmoos.output import uprza_road_pages as road
from pmoos.output.uprza_index import ExportSourceError


@pytest.fixture
def group():
    item = dict(
        code="0123",
        report_code="0145",
        rate="0,123",
        mass="1,234",
        report_rate="0,123",
        report_mass="1,234",
        summer_page=9,
        annual_page=11,
    )
    value = dict(
        file="Том 5.pdf",
        volume="5",
        sha="a" * 64,
        source="7002",
        site="1",
        shop="2",
        page=4,
        title_page=7,
        parameter_page=8,
        annual_title=10,
        rows=[item],
        period="2030",
        year="2010",
        pk="III",
        road="дорога",
        city="Город: Город",
        view="3",
    )
    value["links"] = {ref: dict(pdf=n) for ref, n in road.addresses(value)}
    return value


@pytest.fixture
def api(monkeypatch, group):
    data = dict(traffic_rows=[group], report=dict(), revision="abc")
    monkeypatch.setattr(uprza_delivery, "previous", lambda p: data if p == "Demo" else None)
    view = Mock(return_value={"image": "ok"})
    monkeypatch.setattr(source_page, "read_page", view)
    req = dict(
        index=0, ref="sheet", revision="abc", project="Demo", part="traffic", page=39, file="Другой.pdf"
    )
    return req, view


@pytest.mark.parametrize(
    "ref,n",
    [
        ("cover", 1),
        ("cover2", 2),
        ("sheet", 4),
        ("title", 7),
        ("parameter", 8),
        ("annual", 10),
        ("sheet:0", 4),
        ("parameter:0", 8),
        ("summer:0", 9),
        ("annual:0", 11),
    ],
)
def test_pdf_from_receipt(api, ref, n):
    req, view = api
    assert participation.read_page(dict(req, ref=ref)) == dict(image="ok")
    view.assert_called_once_with("Demo", "Том 5.pdf", "a" * 64, n)


@pytest.mark.parametrize(
    "update",
    [
        dict(project="New"),
        dict(revision="old"),
        dict(index=True),
        dict(index=1),
        dict(index=-1),
        dict(index="0"),
        *[
            dict(ref=k)
            for k in [
                None,
                False,
                4,
                0.0,
                {},
                [],
                "page",
                "annual:00",
                "annual:1",
                "summer:-1",
                "../../sheet",
                "cover:0",
            ]
        ],
    ],
)
def test_bad_request(api, update):
    req, view = api
    with pytest.raises(ValueError):
        participation.read_page(dict(req, **update))
    view.assert_not_called()


@pytest.mark.parametrize(
    "mode", ["no_sha", "no_links", "page", "mixed", "fraction", "negative", "boolean", "added"]
)
def test_old_or_invalid_receipt(group, api, mode):
    req, view = api
    if mode == "no_sha":
        group.pop("sha")
    elif mode == "no_links":
        group.pop("links")
    elif mode == "added":
        req["ref"] = "other"
        group["links"]["other"] = dict(pdf=3)
    elif mode == "mixed":
        group["page"] = 9
    else:
        group["links"]["sheet"]["pdf"] = {"page": 12, "fraction": 4.0, "negative": -4, "boolean": True}[mode]
    with pytest.raises(ValueError):
        participation.read_page(req)
    view.assert_not_called()


@pytest.mark.parametrize("mode", ["changed", "missing"])
def test_no_stale_image(api, monkeypatch, mode):
    req, view = api

    def load(*args):
        if mode == "missing":
            return {"missing": True}
        monkeypatch.setattr(uprza_delivery, "previous", lambda p: None)
        return dict(image="old")

    view.side_effect = load
    with pytest.raises(ValueError):
        participation.read_page(req)


def line(x, y, s):
    return road.Line(x, y, x + 20, y + 10, s)


def summary():
    return [
        line(82, 22, "Вещество: 0145"),
        line(11, 104, "1"),
        line(34, 104, "2"),
        line(56, 104, "7002"),
        line(83, 104, "3"),
        line(120, 104, "0,123"),
        line(156, 104, "1,234"),
        line(54, 118, "Итого:"),
        line(120, 118, "0,123"),
        line(156, 118, "1,2345"),
    ]


@pytest.mark.parametrize("ref", ["annual:0", "summer:0"])
def test_target_is_source_not_total(group, ref):
    a, b, head, values = road._marker(summary(), group, ref)
    assert a.y == b.y == 104 and head.y == 22 and values == (120, 176 if ref == "annual:0" else 140)


@pytest.mark.parametrize(
    "change", ["site", "shop", "code", "year", "rate", "mass", "repeat", "other", "empty", "next"]
)
def test_no_marker_on_ambiguity(group, change):
    lines = summary()
    if change in ("site", "shop"):
        group[change] = "0"
    if change == "code":
        group["rows"][0]["report_code"] = "0123"
    if change == "year":
        lines[6] = line(156, 104, "1,2345")
    if change == "rate":
        lines[5] = line(120, 104, "-0,123")
    if change == "mass":
        lines.pop(6)
    if change == "repeat":
        lines.append(lines[3])
    if change == "other":
        lines.append(line(82, 55, "Вещество: 0900"))
    if change == "empty":
        lines = []
    if change == "next":
        lines.append(lines[0])
    assert not road._marker(lines, group, "annual:0")


@pytest.mark.parametrize("ref", ["sheet:0", "parameter:0"])
def test_code_selects_correct_line(group, ref):
    key = "0123" if ref == "sheet:0" else "0145"
    cells = [line(9, 5, "Код в-ва"), line(12, 40, key), line(70, 40, "0,123"), line(110, 40, "1,234")]
    assert road._marker(cells, group, ref)[3] == (70, 130)
    for wrong in ("0132", "7002"):
        cells[1] = line(12, 40, wrong)
        assert not road._marker(cells, group, ref)


def test_scientific_notation_split(group):
    group["rows"][0]["report_rate"] = "1,11E-08"
    cells = [
        line(9, 5, "Код в-ва"),
        line(12, 40, "0145"),
        line(70, 36, "1,11E-"),
        line(110, 40, "1,234"),
        road.Line(77, 44, 82, 52, "08"),
    ]
    first, last, _, _ = road._marker(cells, group, "parameter:0")
    assert first.y == 36 and last.bottom == 52
    cells[-1] = cells[-1]._replace(text="07")
    assert not road._marker(cells, group, "parameter:0")


@pytest.mark.parametrize("value", ["2010", "2030"])
def test_sheet_uses_its_own_printed_year(group, value):
    cells = [
        line(20, 30, "Источник выбросов 7002"),
        line(20, 50, "Город: Город " + value),
        line(20, 70, "III дорога"),
    ]
    assert bool(road._marker(cells, group, "sheet")) == (value == "2010")


@pytest.mark.parametrize("mode", ["normal", "rotated", "hidden", "covered"])
def test_real_pdf_text_layer(group, mode):
    fitz = pytest.importorskip("fitz")
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_font(fontname="Sample", fontbuffer=fitz.Font("helv").buffer)
        page.insert_text(
            (32, 66), "ВИД: 3, Эксплуатация 2030", fontname="Sample", render_mode=3 if mode == "hidden" else 0
        )
        if mode == "covered":
            page.draw_rect((25, 45, 300, 75), color=None, fill=(1, 1, 1))
        if mode == "rotated":
            page.set_rotation(90)
        group["title_page"] = 1
        _, links = next(road._book(doc, [group]))
        assert ("top" in links["title"]) == (mode == "normal")
        assert links["cover"] == dict(pdf=1)
        assert "sheet" not in links


@pytest.fixture
def directories(tmp_path, monkeypatch):
    pkg, user = tmp_path / "pkg", tmp_path / "user"
    pkg.mkdir()
    user.mkdir()
    monkeypatch.setattr(entities, "_PKG_DATA", pkg)
    monkeypatch.setattr(entities, "_USER_DATA", user)
    monkeypatch.setattr(uprza_emissions, "_KNOWN", None)
    entities.pollutants.cache_clear()
    entities._pollutant_index.cache_clear()
    yield pkg / "pollutants.yaml", user / "pollutants.yaml"
    entities.pollutants.cache_clear()
    entities._pollutant_index.cache_clear()


SAMPLE = 'pollutants:\n  - {code: "0123", name: Вещество, aliases: [вещество]}\n'


@pytest.mark.parametrize(
    "broken",
    [
        None,
        "",
        "[]",
        "pollutants: [",
        "pollutants: []",
        "pollutants: [null]",
        SAMPLE.replace('"0123"', '"123"'),
        SAMPLE.replace("[вещество]", "13"),
    ],
)
def test_bad_package_retains_old_files(directories, tmp_path, broken, monkeypatch):
    pkg, user = directories
    user.write_text(SAMPLE, encoding="utf8")
    if broken is not None:
        pkg.write_text(broken, encoding="utf8")
    old = tmp_path / "uprza_vybrosy.csv"
    old.write_bytes(b"old")
    before = deepcopy(list(tmp_path.iterdir()))
    monkeypatch.setattr(uprza_export, "collect_emissions", Mock(side_effect=AssertionError))
    with pytest.raises(ExportSourceError, match="встроенный"):
        uprza_export._build("Тест", tmp_path)
    assert old.read_bytes() == b"old" and list(tmp_path.iterdir()) == before


def test_user_additions(directories):
    pkg, user = directories
    pkg.write_text(SAMPLE, encoding="utf8")
    user.write_text(SAMPLE.replace("0123", "0167"), encoding="utf8")
    assert [r["code"] for r in uprza_export._export_catalog()] == ["0123", "0167"]
    user.write_text("pollutants: [", encoding="utf8")
    with pytest.raises(ExportSourceError, match="пользовательский"):
        uprza_export._export_catalog()


@pytest.mark.parametrize("key", ["file", "sha", "links", "rows", "volume", "year"])
def test_damaged_saved_comparison(group, key):
    record = dict(traffic=[group], traffic_digest=uprza_delivery._traffic_digest([group]))
    uprza_delivery._check_traffic(record)
    group.pop(key)
    with pytest.raises(ValueError):
        uprza_delivery._check_traffic(record)


def test_previous_version_has_no_direct_links(group):
    record = dict(traffic=[group])
    with pytest.raises(ValueError):
        uprza_delivery._check_traffic(record)
    group.pop("links")
    group.pop("sha")
    uprza_delivery._check_traffic(record)


@pytest.mark.parametrize(
    "change", [dict(rows=None), dict(file="Том 6.2.pdf"), dict(links=[]), dict(file=None)]
)
def test_mixed_reference(group, change):
    with pytest.raises(ValueError):
        road.resolve(dict(group, **change), "annual:0")


def test_stale_dictionary(directories):
    pkg, user = directories
    pkg.write_text(SAMPLE, encoding="utf8")
    assert uprza_export._export_catalog()
    pkg.write_text(SAMPLE.replace("0123", "0901"), encoding="utf8")
    with pytest.raises(ExportSourceError, match="Перезапустите"):
        uprza_export._export_catalog()
