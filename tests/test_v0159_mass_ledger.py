"""Проверка состава перечня по коду, названию, штампам и каждой прочитанной строке."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import mass_ledger_review as service, wash_review

sample = runpy.run_path(str(Path(__file__).with_name("test_v0137_wash_ledger.py")))["sample"]
name = "Лом бетонных изделий, отходы бетона в кусковой форме"
code = "8 22 201 01 21 5"


def table():
    return dict(number="5.8", caption=f"Таблица 5.8. {name} ({code})",
                total=dict(mass="9,01", volume="3,0"))


def entry():
    return dict(code=code, name=name, grade="5", mass="9,010", m3="3")


@pytest.mark.parametrize("key", ["mass", "volume", "both", "none"])
def test_match_printed_totals(key):
    row = entry()
    if key in ("mass", "both"):
        row["mass"] = "9,02"
    if key in ("volume", "both"):
        row["m3"] = "4"
    status, delta = service._match(table(), [row])
    assert status == ("equal" if key == "none" else "different")
    assert delta == {"mass": ["mass"], "volume": ["volume"], "both": ["mass", "volume"], "none": []}[key]


@pytest.mark.parametrize("key", ["code", "name", "grade", "number", "duplicate", "empty"])
def test_code_name_and_number_must_agree(key):
    row, src = entry(), table()
    if key in ("code", "name", "grade"):
        row[key] = "другое"
    if key == "number":
        src["number"] = "5.9"
    with pytest.raises(ValueError):
        service._match(src, [row] * {"duplicate": 2, "empty": 0}.get(key, 1))


@pytest.fixture(scope="module")
def pages():
    raw = sample(split=True)
    data = wash_review._review(raw)
    t = dict(table(), start=data["pdf"], sheet=data["sheet"], mark=data["title"]["code"])
    return raw, t, data["page_count"], data["title"]["token"]


def test_no_false_absence_with_incomplete_hit(pages):
    raw, src, count, volume = pages
    result = service.analyze(raw, src, count, volume)
    assert result["table"] == "5.19" and result["status"] == "absent"
    assert result["count"] == 3 and len(result["hits"]) == 2
    assert all(h["image"].startswith("data:image/png;base64,") for h in result["hits"])


@pytest.mark.parametrize("bad", ["tail", "stamp", "same", "sheet", "digest", "row", "page", "volume", "number"])
def test_unsupported_ledger_declines(pages, monkeypatch, bad):
    raw, src, count, volume = pages
    src = deepcopy(src)
    child = service._extract(raw, src["start"])
    if bad == "tail":
        child["hits"].pop()
    if bad == "stamp":
        child["hits"][0]["lines"][0] = "Иной том"
    if bad == "same":
        child["hits"][1] = child["hits"][0]
    if bad == "sheet":
        src["sheet"] += 1
    if bad == "digest":
        child["digest"] = "a"*64
    if bad == "row":
        child["hits"][-1]["bands"].pop()
    if bad == "page":
        count += 1
    if bad == "volume":
        volume += ".1"
    if bad == "number":
        src["number"] = "5.19"
    monkeypatch.setattr(service.page_review, "run", lambda *args: service.validate(child, raw))
    with pytest.raises(ValueError):
        service.analyze(raw, src, count, volume)




prior = runpy.run_path(str(Path(__file__).with_name("test_v0157_book_mass.py")))
case = prior["case"]
prepared = prior["prepared"]


@pytest.mark.parametrize("reason", ["wrong_page", "wrong_table", "wrong_hash", "wrong_code",
                                    "wrong_hit", "ambiguous", "duplicate", "other_start",
                                    "no_table", "other_title", "no_target", "mixed", "other_bytes"])
def test_decline_before_reading_other_tables(prepared, reason, monkeypatch):
    prepared.query["check"] = "mass_ledger"
    monkeypatch.setattr(service, "analyze", lambda *args: pytest.fail("Запущена сверка без исходных данных"))
    prior["test_stale_or_ambiguous"](prepared, reason)


def test_same_document_only(prepared, monkeypatch):
    from app.gui import server
    doc = prepared
    doc.query["check"] = "mass_ledger"
    doc.rows.append(dict(number="5.4", start=1))
    before = deepcopy(doc.answer)

    def verify(raw, item, count, volume):
        assert raw == doc.raw and item == doc.rows[0] and count == 2
        return dict(status="absent")

    monkeypatch.setattr(service, "analyze", verify)
    result = server.api_source_page(doc.query, doc.raw)
    assert result["ledger"] == dict(status="absent")
    assert result["sha256"] == doc.sha and result["page"] == 1
    assert doc.answer == before



@pytest.mark.parametrize("title", [
    "Отходы бетона в кусковой форме",
    "Лом бетонных изде–лий, отходы бетона",
    "Иной отход (8 22 201 01 21 5)",
    "Иной отход (82220101215)",
])
def test_conflicting_title_does_not_prove_absence(title):
    row = dict(entry(), name=title, code="8 11 111 11 11 5")
    with pytest.raises(ValueError):
        service._match(table(), [row])


@pytest.mark.parametrize("tail", [
    "Продолжение таблицы 5.19",
    "Окончание таблицы № 5.019",
    "Таблица 5.19. Второй перечень",
    "Код по ФККО Количество (за весь период реконструкции)",
    "Код по ФККО Наименование образующихся строительных отходов",
])
def test_extra_page_after_total_declines(monkeypatch, pages, tail):
    raw, src, *_ = pages
    pages_of = service.wash_ledger._pages

    def extended(doc):
        yield from pages_of(doc)
        yield len(doc)+1, tail

    monkeypatch.setattr(service.wash_ledger, "_pages", extended)
    with pytest.raises(ValueError):
        service._extract(raw, src["start"])


def test_same_number_different_section_and_purpose(monkeypatch, pages):
    raw, src, *_ = pages
    pages_of = service.wash_ledger._pages

    def extended(doc):
        yield from pages_of(doc)
        yield len(doc)+1, "5.3. Характеристика временного накопления отходов"
        yield len(doc)+2, "Таблица 5.19.\nХарактеристика мест временного накопления строительных отходов в период работ"

    monkeypatch.setattr(service.wash_ledger, "_pages", extended)
    result = service._extract(raw, src["start"])
    assert service.validate(result, raw)["ledger"]["table"] == "5.19"
