import pytest

from pmoos.output.answers_table import review_flags, _number_mark, _status_ru


SOURCE = {"file": "Том 6.1.pdf", "loc": "стр. 4", "snippet": "Высота трубы 25 м."}


@pytest.mark.parametrize("record", [
    {"low_support": True}, {"sources_unverified": True}, {"unsupported_refs": True},
    {"sources": []}, {"sources": [], "retrieved_sources": [SOURCE]},
    {"retrieved_sources": [SOURCE]}, {"sources": [{}]}, {"sources": [{"snippet": "25 м"}]},
    {"sources": [{"file": "Том 6.1.pdf", "snippet": "   "}]},
])
def test_unattributed_claim_needs_review_even_after_acceptance(record):
    a = dict(record, number="1", status="accepted", answer="Высота трубы 25 м.")
    assert review_flags(a, any_status=True)
    assert "ПРОВЕРИТЬ" in _number_mark(a)
    assert review_flags(a)[0] in _status_ru(a)
    a["status"] = "rejected"
    assert not review_flags(a)
    assert review_flags(a, any_status=True)


def test_sources_and_legacy_manual_answer():
    a = {"answer": "Высота трубы 25 м.", "status": "accepted"}
    assert not review_flags(a)
    assert not review_flags(dict(a, sources=[SOURCE]))


def test_bulk_decision_for_unattributed_claims():
    from app.gui import server
    from pmoos.pipeline.block1_answers import _save, load_answers

    project = "Сверка"
    records = [{"sources": []}, {"sources": [], "retrieved_sources": [SOURCE]},
               {"sources": [SOURCE], "unsupported_refs": True}, {"sources": [SOURCE]}]
    rows = [dict(r, number=str(i), status="proposed", answer="Высота трубы 25 м.")
            for i, r in enumerate(records, 1)]
    _save(project, {"answers": rows})
    r = server.api_decide({}, {"project": project, "numbers": ["1", "2", "3", "4"],
                               "status": "accepted", "bulk": True})
    assert r["kept"] == ["1", "2", "3"] and r["count"] == 1
    assert [a["status"] for a in load_answers(project)["answers"]] == ["proposed"] * 3 + ["accepted"]
