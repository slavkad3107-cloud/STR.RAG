"""Предварительный ответ. Только учебные таблицы и вымышленное замечание."""

from pathlib import Path
import runpy

import pytest

from pmoos.output import answer_pending, noise_individual, noise_reply, noise_request, noise_review, noise_sum
from pmoos.pipeline import block1_answers

fitz = pytest.importorskip("fitz")
_make = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_tables.py")))
_records = runpy.run_path(str(Path(__file__).with_name("test_v094_individual.py")))["_records"]
REMARK = (
    "Уточнить шум при совместной работе техники и нумерацию таблиц. "
    "Том 4.2, п.1 (лист 17; табл.7.12, табл.7.13)."
)
ADDRESS = noise_request._address(REMARK, "Раздел/ООС_Том 4.2.pdf")


@pytest.fixture
def sample(monkeypatch):
    hits = []
    with fitz.open() as doc:
        for i, total in enumerate(("45", "43"), 1):
            num = f"7.1{i + 1}"
            title = f"Таблица {num}. Уровни шума при совместной работе техники"
            extra = "39,8" if i == 1 else ""
            rows = (
                _make["HEAD"],
                ("", "Одновременная работа насоса и вентилятора", extra),
                ("1", "Работа насоса, La, дБА", "40,0"),
                ("2", "Работа вентилятора, La, дБА", "40,0"),
                ("3", "La сумм, дБА", total),
                _make["NORM"],
                _make["DELTA"],
            )
            _make["_draw"](doc.new_page(), rows, caption=title)
            hits.append(dict(number=num, title=title, page=i, repeated=False))
        raw = doc.tobytes()
    reports = [noise_review._review(raw, i) for i in (1, 2)]
    for report in reports:
        t = report["tables"][0]
        sources = [dict(src, page=1, value="40,0") for src in _records()]
        t["individual"] = noise_individual._comparison(t, sources)
    calls = []

    def read(data, page):
        assert data is raw
        calls.append(page)
        return reports[page - 1]

    monkeypatch.setattr(noise_review, "analyze", read)
    hints = dict(tables=hits)

    def draft(page=1):
        return noise_reply.propose(ADDRESS, "IV", REMARK, page, reports[page - 1], hints, raw)

    return reports, hints, calls, draft


def test_read_neighbor_both_ways_never_close(sample):
    reports, hints, calls, draft = sample
    request = noise_request._draft(ADDRESS, "IV", REMARK, 1, reports[0], hints)
    assert "7.12" in request and "7.13" not in request
    reply = draft()
    assert reply == draft(2) and calls == [2, 1]
    for part in (
        "Том 4.2",
        "IV ПК",
        "п. 1",
        "лист 17",
        "7.12, 7.13",
        "PDF 1–2",
        "45 дБА",
        "43,01 дБА",
        "не включено значение 39,8 дБА",
        "нумерацию",
    ):
        assert part in reply
    assert "Названия техники" not in reply
    assert "выброс" not in reply and "исправлен" not in reply
    # Даже с пустым полем «Не хватает данных» и после ручного переноса в ответ.
    answer = dict(number="7", answer=reply, user_answer=reply, expert_fields=["answer"], status="draft")
    assert answer_pending.requested_text(answer)
    with pytest.raises(ValueError, match="недостающие данные"):
        block1_answers._require_answer(answer)


def test_mismatched_names_even_when_sum_agrees(sample):
    reports, _, _, draft = sample
    t = reports[1]["tables"][0]
    t["rows"][0]["name"] = t["heading"] = "Одновременная работа насоса и пресса"
    reply = draft()
    assert "В таблице 7.12" in reply and "В таблице 7.13" not in reply
    assert "различаются (табл. 7.13)" in reply and "состав группы установить нельзя" in reply


@pytest.mark.parametrize(
    "reason",
    [
        "missing",
        "ambiguous",
        "duplicate",
        "changed",
        "foreign",
        "failed",
        "different",
        "damaged",
        "swapped",
        "unassigned",
        "no_point",
        "stale",
        "tampered",
        "incomplete",
        "unknown",
        "total_off_page",
        "row_off_page",
        "no_disagreement",
    ],
)
def test_no_partial_or_inconsistent_reply(sample, reason, monkeypatch):
    reports, hints, _, draft = sample
    one = reports[0]["tables"][0]
    second = reports[1]["tables"][0]
    if reason == "missing":
        reports[1]["tables"].clear()
    elif reason == "ambiguous":
        hints["tables"][1]["repeated"] = True
    elif reason == "duplicate":
        reports[1]["tables"].append(second)
    elif reason == "changed":
        reports[1]["pages"] += 1
    elif reason == "foreign":
        hints["tables"][0]["title"] += " и выбросов"
    elif reason == "failed":

        def fail(*_):
            raise ValueError("Ошибка чтения соседнего листа")

        monkeypatch.setattr(noise_review, "analyze", fail)
    elif reason == "different":
        second["rows"][1]["value"] = "51,7"
    elif reason == "unassigned":
        second["rows"][0]["value"] = "33,2"
        t = reports[1]["tables"][0] = noise_sum.assess(second)
        t["individual"] = noise_individual._comparison(
            t, [dict(src, page=1, value="40,0") for src in _records()]
        )
        assert t["status"] == "match" and noise_individual.consistent(t)
    elif reason == "swapped":
        second["rows"][1]["value"], second["rows"][2]["value"], second["total"] = "22,00", "32,10", "32,5"
        t = reports[1]["tables"][0] = noise_sum.assess(second)
        t["individual"] = noise_individual._comparison(t, [dict(src, page=1) for src in _records()])
        assert t["status"] == "match" and noise_individual.consistent(t)
    elif reason == "no_point":
        second.pop("individual")
    elif reason == "stale":
        second["individual"]["rows"][0]["printed"] = "30,0"
    elif reason == "damaged":
        second["issues"] = ["Сетка повреждена"]
    elif reason == "tampered":
        one["calculated"] = "98,77"
    elif reason == "incomplete":
        hints["table_status"] = "Нет части подписей"
    elif reason == "unknown":
        second["status"] = "uncertain"
    elif reason == "total_off_page":
        second["total_page"] = 1
    elif reason == "row_off_page":
        second["rows"][0]["page"] = 1
    elif reason == "no_disagreement":
        reports[0]["tables"] = [noise_sum.assess(dict(one, total="43"))]
    assert not draft()


@pytest.mark.parametrize("kind", ["title", "caption", "page"])
def test_verify_number_in_heading_if_present(sample, kind):
    reports, hints, _, draft = sample
    if kind == "title":
        hints["tables"][0]["title"] = "Таблица 7.19. Уровни шума при совместной работе техники"
    elif kind == "page":
        hints["tables"][0]["page"] = True
    else:
        reports[1]["tables"][0]["caption"] = "Таблица 7.12. Уровни шума при совместной работе техники"
    assert not draft()


def test_number_and_title_in_separate_fields(sample):
    _, hints, _, draft = sample
    for hit in hints["tables"]:
        hit["title"] = "Уровни шума при совместной работе техники"
    assert "7.12, 7.13" in draft()
