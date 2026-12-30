"""Не склеивать имена источников по слову, номеру документа или чужому расчёту."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from pmoos.output import source_page, uprza_delivery, uprza_names
from pmoos.output import uprza_participation as part

fitz = pytest.importorskip("fitz")
A = "Источник №7301 (Покраска)"
B = "Источник №7302 (Сборка)"
STAMP = "ПРОЕКТ-1/ООС"
FILE = "ООС том 5.1.pdf"


def sample(
    tmp_path, *, labels=(A, B), prefix="", hide=False, cover=False, rotate=False, stamp=STAMP, extra=()
):
    pdf = tmp_path / FILE
    with fitz.open() as doc:
        for i, rows in enumerate([[prefix, *labels], ["Предприятие: 18, Площадка"], ["Параметры"], extra]):
            page = doc.new_page()
            page.insert_font(fontname="Sample", fontbuffer=fitz.Font("helv").buffer)
            for j, text in enumerate([*rows, stamp if not i else STAMP, "Лист"]):
                if not text:
                    continue
                page.insert_text(
                    (32, 40 + j * 20),
                    text,
                    fontname="Sample",
                    render_mode=3 if not i and j == 1 and hide else 0,
                )
            if i == 0 and cover:
                page.draw_rect((25, 45, 300, 65), fill=(1, 1, 1), color=None)
            if i == 0 and rotate:
                page.set_rotation(90)
        doc.save(pdf)
    common = dict(
        file=FILE,
        volume="5.1",
        status="read",
        sha="ab",
        hd=2,
        pdf=3,
        period="строительство",
        method="Метод",
        legend_pdf=3,
        site="4",
        shop="6",
        site_pdf=3,
        variant="2",
        kind="9",
        var="1",
        type="1",
        type_name="Тип",
        h="4",
        meaning="Учтено",
        flag="+",
    )
    items = [dict(common, iza="7301", name="Сборка"), dict(common, iza="7302", name="Покраска")]
    mentions = [dict(iza=item["iza"], file=FILE, pages_text=[1, 4]) for item in items]
    return pdf, mentions, items


def unchanged(pdf, mentions, rows):
    before = deepcopy(rows)
    uprza_names.inspect_pdf(pdf, mentions, rows)
    assert rows == before


@pytest.mark.parametrize(
    "opts",
    [
        dict(),
        dict(labels=(B, A)),
        dict(labels=(A,), extra=[B]),
        dict(prefix="Том 5.1. ВИД: 9, строительство. ВР: 2. Предприятие: 18."),
        dict(prefix="№ пл.: 4, № цеха: 6. Вариант источника 1."),
        dict(labels=("ИЗА № 7301 ( ПОКРАСКА )", "Неорганизованный источник выбросов №7302 — сборка.")),
    ],
)
def test_exact_pair(tmp_path, opts):
    pdf, mentions, rows = sample(tmp_path, **opts)
    uprza_names.inspect_pdf(pdf, mentions, rows)
    assert [r["counterpart"] for r in rows] == ["7302", "7301"]
    for row, other in zip(rows, reversed(rows)):
        (d,) = row["descriptions"]
        assert row["iza"] in d["quote"]
        assert d["name"].lower() == other["name"].lower()
        assert 0 < d["top"] < d["bottom"] < 1
        assert 0 < d["number_x"] < 1
        assert d["pdf"] == (4 if row["iza"] == "7302" and "extra" in opts else 1)
    assert "Сверьте с ИЗА 7302" in "\n".join(part.assignment(rows))


@pytest.mark.parametrize(
    "overrides",
    [
        dict(stamp="ПРОЕКТ-2/ООС"),
        dict(stamp=""),
        dict(hide=True),
        dict(cover=True),
        dict(rotate=True),
        dict(labels=(A,)),
        dict(labels=(B,)),
        dict(labels=(A, B, "Источник №7303 (Покраска)")),
        dict(extra=["Источник №7302 (Перевозка)"]),
        *[
            dict(labels=(text, B))
            for text in (
                "Источник №7301-7302 (Покраска)",
                "Источник №7301, 7302 (Покраска)",
                "Источник №7301/24 (Покраска)",
                "Письмо №7301 (Покраска)",
                "ИЗА №7301 (Покраска и ремонт)",
                "ИЗА №7301 (Покраска) и мойка",
                "Не применять. " + A,
                "Источник №7301 (Сборка)",
            )
        ],
        *[
            dict(prefix=text)
            for text in (
                "Из тома 6.2",
                "Сведения из другого проекта",
                "Архив",
                "Не использовать",
                "Эксплуатация",
                "ВИД: 3, строительство",
                "ВР: 7",
                "Площадка №1",
                "№ пл.: 8",
                "Цех 3",
                "Вариант источника 3",
                "Вар. 4",
                "Предприятие: 19",
            )
        ],
    ],
)
def test_uncertain_caption(tmp_path, overrides):
    unchanged(*sample(tmp_path, **overrides))


@pytest.mark.parametrize("field", [*uprza_names._GROUP, "status", "sha", "iza", "name"])
def test_match_scope(tmp_path, field):
    pdf, mentions, rows = sample(tmp_path)
    rows[1][field] = {"pdf": 4, "hd": 3, "sha": "", "iza": "7301", "name": "Сборка"}.get(field, "другое")
    unchanged(pdf, mentions, rows)


@pytest.mark.parametrize("mode", ["range", "wrong_file", "another_year", "missing", "wrong_page"])
def test_incomplete_or_repeated_entry(tmp_path, mode):
    pdf, mentions, rows = sample(tmp_path)
    if mode == "range":
        mentions[0]["only_range"] = True
    if mode == "wrong_file":
        mentions[0]["file"] = "Другая книга.pdf"
    if mode == "another_year":
        rows.append(dict(rows[0], period="эксплуатация 2032"))
    if mode == "missing":
        rows[0]["status"] = "unknown"
    if mode == "wrong_page":
        mentions[0]["pages_text"] = [4]
    unchanged(pdf, mentions, rows)


@pytest.mark.parametrize(
    "when,found",
    [("2031", True), ("2031 года", True), ("2030", False), ("2031–2035 гг.", False), ("2030 г.", False)],
)
def test_year(tmp_path, when, found):
    pdf, mentions, rows = sample(tmp_path, prefix="Эксплуатация " + when)
    for r in rows:
        r["period"] = "эксплуатация 2031"
    uprza_names.inspect_pdf(pdf, mentions, rows)
    assert [bool(r.get("counterpart")) for r in rows] == [found, found]


@pytest.fixture
def saved(tmp_path, monkeypatch):
    pdf, mentions, rows = sample(tmp_path, extra=[A])
    uprza_names.inspect_pdf(pdf, mentions, rows)
    value = dict(revision="same", report=dict(participation=rows))
    monkeypatch.setattr(uprza_delivery, "previous", lambda project: value)
    view = Mock(return_value=dict(page=4))
    monkeypatch.setattr(source_page, "read_page", view)
    body = dict(
        project="Проект", revision="same", index=0, part="description", position=1, file="другое.pdf", page=15
    )
    return rows, body, view


def test_ambiguous_enterprise():
    assert not uprza_names._compatible({"period": "строительство"}, "Описание", ["18", "25"])


def test_address_from_receipt(saved):
    rows, body, view = saved
    assert part.read_page(body) == dict(page=4)
    view.assert_called_once_with("Проект", FILE, "ab", 4)


@pytest.mark.parametrize("position", [None, -1, True, False, 0.5, "0", 2, 3, [], {}])
def test_invalid_detail(saved, position):
    rows, body, view = saved
    with pytest.raises(ValueError):
        part.read_page(dict(body, position=position))
    view.assert_not_called()


def test_old_export(saved):
    rows, body, view = saved
    rows[0].pop("descriptions")
    with pytest.raises(ValueError):
        part.read_page(body)
    view.assert_not_called()


def test_changed_during_read(saved, monkeypatch):
    rows, body, view = saved
    view.side_effect = lambda *args: monkeypatch.setattr(uprza_delivery, "previous", lambda p: None) or {}
    with pytest.raises(ValueError, match="изменилась"):
        part.read_page(body)
