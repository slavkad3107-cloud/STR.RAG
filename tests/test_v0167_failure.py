"""Отказ сервиса не является ответом, доказательством или заданием заказчику."""
import json
from uuid import uuid4

import pytest

from app.gui import server
from pmoos.answer_fields import answer_value, failure_reason, request_view
from pmoos.config import Config
from pmoos.output import answers_table, common, gaps, uprza_export
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as b
from pmoos.pipeline.remark_review import reuse
from pmoos.projects import create_project

P = "Проверка ответа"
R = "Уточнить исходные данные."
MARK = "Служебное сообщение о сбое"
EXTRA = "Строка, дописанная специалистом."
CAUSE = "429 " + MARK + ". Азота диоксид — 2,5 г/с"
OLD = ("⚠ АВТОМАТИЧЕСКИЙ ОТВЕТ НЕ СФОРМИРОВАН: ИИ не вернул ответ (" + CAUSE + ").\n"
       "Варианты ответа (выберите и отредактируйте):\n  1) сверить с ПОС;\n"
       "Повторить запрос к ИИ: вкладка СЕРВИС (такие ответы переспрашиваются).")
TEXT = "Источник расположен на производственной площадке."
FILE = "Сведения 4.1.pdf"


def start(**fields):
    create_project(P)
    row = dict(number="7", remark=R, answer=OLD, status="proposed", error=CAUSE, needs_ai=True)
    b._save(P, dict(project=P, answers=[dict(row, **fields)]))


def page():
    return server.api_answers(dict(project=P), {})


def card():
    return page()["answers"][0]


def save(data, **fields):
    m = data["recovery"]
    return server.api_answer_edit({}, dict(project=P, number="7", fields=fields,
                                  scope=m["scope"], sheet=m["sheet"], track_input=True,
                                  revision=data["answers"][0]["revision"]))


def stored():
    return b.load_answers(P)["answers"][0]


@pytest.mark.parametrize("reply", ["failure", "empty", "quoted", "normal"])
def test_from_model_to_saved_card(monkeypatch, reply):
    create_project(P)
    cfg = Config({"memory": {"enabled": False}, "ai": {"local_only": True}})
    hit = dict(id="id1", text=TEXT, score=0.93, payload=dict(section="OOS", file=FILE,
               loc="стр. 12", page_number=12, chunk_index=1))
    inputs = dict(hits_per=[[hit]], tv_by_idx={0: ["4.1"]}, vol_hits_by_idx={0: {"4.1": [hit]}},
                  oos_map={"4.1": FILE}, oos_files=[FILE], oos_by_num={"7": FILE}, passport="")
    monkeypatch.setattr(b, "collect_context_hits", lambda *args: inputs)

    def send(cfg, jobs, processor, **kw):
        if reply == "failure":
            return [dict(ok=False, error=CAUSE)]
        data = {"answer": TEXT if reply == "normal" else " "}
        if reply in ("quoted", "normal"):
            data.update(used_sources=[1], source_quotes=[dict(n=1, quote=TEXT)])
        return [dict(ok=True, result=processor(json.dumps(data, ensure_ascii=False)))]

    monkeypatch.setattr(b, "batch_chat", send)
    r = b.Remark("7", R, "Замечание", "")
    a, = b._answer_pack(P, cfg, "linear", [r], ["OOS"])
    b._save_merged(P, [r], {"7": a}, cfg, "linear", partial=False)
    view = card()
    assert len(view["found_sources"]) == 1
    assert bool(view["sources"]) == (reply in ("quoted", "normal"))
    assert MARK not in str(view)
    if reply == "normal":
        assert stored()["answer"] == TEXT and not view["generation_notice"]
        return
    assert not stored()["answer"] and not view["answer"] and view["needs_ai"]
    assert view["generation_notice"]["variants"] and "подготовить ответ" in view["pending_reason"]
    assert ("429" in view["generation_notice"]["reason"]) == (reply == "failure")
    gap = gaps.collect_gaps(P)
    assert gap["rows"] == [] and len(gap["tasks"]) == 1
    assert not any("ПОС" in x for x in view["source_issues"])
    with pytest.raises(ValueError):
        b._require_answer(stored())


@pytest.mark.parametrize("status", ["proposed", "edited", "accepted", "draft"])
@pytest.mark.parametrize("text", ["", OLD, OLD.splitlines()[0]])
def test_historical_flags_cannot_approve_empty(status, text):
    start(status=status, answer=text, needs_ai=False, error=None)
    path = project_paths(P)["answers"]
    raw = path.read_bytes()
    a = stored()
    assert not card()["answer"] and not common.final_answer_text(a)
    assert MARK not in str(card())
    assert "ответ не подготовлен" in answers_table.review_flags(a)
    assert "Ответ не подготовлен" in answers_table._answer_body(a)
    assert MARK not in answers_table._answer_body(a)
    assert "2,5" not in uprza_export._answer_corpus(dict(answers=[a]))
    with pytest.raises(ValueError):
        b._require_answer(a)
    if status in ("accepted", "edited"):
        with pytest.raises(ValueError):
            common.checked_answers(P, dict(answers=[a]))
    assert reuse(a, R) == (status in ("accepted", "edited"))
    assert raw == path.read_bytes()


@pytest.mark.parametrize("key", ["answer", "user_answer"])
@pytest.mark.parametrize("note", ["", EXTRA])
def test_save_other_field_then_answer(key, note):
    value = OLD + ("\n" + note if note else "")
    start(**{key: value})
    before = page()
    assert card()["recovery_note"] == note
    save(before, missing_data="Запросить план.")
    assert stored()["needs_ai"] and not stored()["user_answer"]
    assert card()["recovery_note"] == note and not card()["answer"]
    with pytest.raises(ValueError):
        save(before, answer=TEXT)
    with pytest.raises(ValueError):
        save(page(), answer=OLD)
    save(page(), answer=TEXT)
    now = stored()
    assert not now["needs_ai"] and not now.get("error")
    assert now["status"] == "draft" and now["missing_data"] == "Запросить план."
    assert card()["answer"] == TEXT and not card()["recovery_note"]
    expected = {value, OLD} if key == "user_answer" else {value}
    assert [r["error"] for r in now["generation_errors"]] == [CAUSE] * len(expected)
    assert {r["answer"] for r in now["generation_errors"]} == expected


def test_recovery_keeps_raw_copy_but_never_injects_instruction():
    start()
    d = page()
    meta = d["recovery"]
    item = dict(number="7", revision=card()["revision"], remark=R, sheet=meta["sheet"],
                fields={"answer": OLD + "\n" + EXTRA, "missing_data": "Данные."})
    entry = dict(project=P, key=uuid4().hex, scope=meta["scope"])

    def call(action, **kw):
        return server.api_answer_input({}, dict(entry, action=action, **kw))

    entry["etag"] = call("save", item=item)["etag"]
    result = call("view")
    assert not result["current"] and MARK not in str(result)
    assert result["item"]["fields"] == {"answer": EXTRA, "missing_data": "Данные."}
    with pytest.raises(ValueError):
        call("restore", number="7", revision=item["revision"])
    assert call("view") == result


def test_previous_generation_is_not_an_emissions_source():
    row = dict(answer=OLD, user_answer=TEXT, sources=[dict(snippet="Сохранённая цитата")])
    assert answer_value(row) == TEXT == request_view(row)["user_answer"]
    assert uprza_export._answer_corpus({"answers": [row]}) == TEXT + "\nСохранённая цитата"
    row["answer"] = "Ранее предлагалась другая величина."
    assert "Ранее" not in uprza_export._answer_corpus({"answers": [row]})


@pytest.mark.parametrize("error", ["429", "503", "403", "timeout", ""])
def test_safe_message(error):
    msg = failure_reason(error + " " + MARK)
    assert MARK not in msg and msg
    if error.isdigit():
        assert error in msg


def test_no_generation_for_manual_or_incomplete_correction():
    assert not b.generation_notice(dict(manual_start=True, answer=""))
    assert not b.generation_notice(dict(answer="ПРАВКА НЕ ЗАВЕРШЕНА. Черновик ответа: Проверяется."))
    assert not gaps.work_for_answer(dict(status="rejected", answer=OLD))["action"]


@pytest.mark.parametrize("text", ["\u200b", "\ufeff", "\u00ad", "…", "—", "(пусто)",
                                  "Ответ не сформирован.", "Нет данных.", "___", "<br>", "<p>&nbsp;</p>"])
def test_empty_markers_are_not_an_answer(text):
    row = dict(answer=text, status="accepted", sources=[dict(snippet=TEXT)])
    assert not answer_value(row)
    assert gaps.work_for_answer(row)["action"]
    with pytest.raises(ValueError):
        b._require_answer(row)


@pytest.mark.parametrize("text", ["0", "16,4", "Нет данных о длине участка. Запрошен план.", TEXT])
def test_actual_contents_remain(text):
    assert answer_value(dict(answer=text)) == text


@pytest.mark.parametrize("note", [OLD.lower(), OLD.replace("⚠ ", "⚠️  "), OLD.replace("⚠ ", ""),
                                  OLD.replace(" ", "\xa0", 2)])
def test_pasted_notes_are_not_answers(note):
    from pmoos.normatives.engine import answer_text
    from pmoos.pipeline.reask import _summary
    row = dict(answer=note + "\n" + EXTRA + "\n" + OLD)
    assert not answer_text(row).strip() and not _summary(row)["answer"]
    assert request_view(row)["recovery_note"] == EXTRA


def test_recover_both_versions():
    first = OLD + "\nПредыдущий текст."
    last = OLD + "\n" + EXTRA
    start(answer=first, user_answer=last)
    save(page(), missing_data="Запросить план.")
    assert {v["answer"] for v in stored()["generation_errors"]} == {first, last}
    assert card()["recovery_note"] == "Предыдущий текст.\n" + EXTRA
