"""Первое открытие корпуса и повторные чтения списка карточек."""
from copy import deepcopy
from pathlib import Path
import pickle
import runpy

import pytest

from pmoos.output import answers_table as table, docx_writer as writer
from pmoos.pipeline import source_context, volumes


def legacy_char(char):
    special = {"ʋ": "№", "ɺ": "ё", "ʌ": "/", "Ɫ": "Л"}
    code = ord(char)
    shift = code + 0x1D6
    if char in special:
        return special[char]
    return chr(shift) if 0x230 <= code <= 0x2AF and 0x410 <= shift <= 0x44F else char


def test_decode_exhaustive():
    for start in range(0, 0x110000, 4096):
        part = "".join(map(chr, range(start, start + 4096)))
        assert writer.decode_garbled(part) == "".join(map(legacy_char, part))
    assert writer.decode_garbled(None) == ""
    assert writer.decode_garbled("ɡɚɤɚɡɱɢɤ ʋ 3ʌ4 œ ɺ Ɫ") == "заказчик № 3/4 œ ё Л"


def setup_corpus(tmp_path, monkeypatch, rows):
    from pmoos import paths
    from pmoos.versioning import versions
    monkeypatch.setattr(paths, "project_paths", lambda p: {"root": tmp_path, "versions": tmp_path/"editions"})
    monkeypatch.setattr(versions, "inactive_files", lambda p: {"old"})
    monkeypatch.setattr(volumes, "oos_volumes", lambda p, section: {"6.2": "oos"})
    monkeypatch.setattr(volumes, "_PROJECT_KEYS", {})
    data = {"texts": [t for t, _ in rows], "payloads": [m for _, m in rows], "count": len(rows)}
    (tmp_path/"bm25_corpus.pkl").write_bytes(pickle.dumps(data))


@pytest.mark.parametrize("values", [
    [], [""], [None, "", None], ["...", "    ", "   _  "],
    [" X ", " Y ", None, "A"], ["\tПРОЕКТ", "Ёж", "Й и\u0306", "№ 1.5 / 2", "13\u202f019,99 т"],
    ["İßKΣ", "A Б", "\u00a0\u00a0", "ⱢИСТ", "ɡɚɤɚɡɱɢɤ", "ʋ 1 ʌ 2", "œ", "ɺ"],
    ["Страница. " * 480] * 8 + [""],
])
def test_whole_record(tmp_path, monkeypatch, values):
    rows = [(text, dict(file=str(i), page_number=i + 1)) for i, text in enumerate(values)]
    setup_corpus(tmp_path, monkeypatch, rows)
    rec = volumes._project_corpus("test")
    expected = writer.decode_garbled(" ".join(v or "" for v in values))
    assert rec["text"] == expected
    assert rec["key"] == writer._alnum_key(expected)
    assert rec["tokens"] == volumes.tok_norm(expected)
    assert rec["files"] == [str(i) for i in range(len(values))]
    assert rec["starts"] == [sum(len(t or "") + 1 for t in values[:i]) for i in range(len(values))]
    assert rec["pages"] == {(str(i), i+1): [writer.decode_garbled(t)] for i, t in enumerate(values)}
    assert volumes._project_corpus("test") is rec


def test_grid_pages_inactive_and_empty_metadata(tmp_path, monkeypatch):
    grid = "Продолжение таблицы (начало на стр. 3) Грунты\nСтрока ɺ"
    entries = [
        ("ПЗ ʋ", dict(file="pz", loc="лист 3")), ("ʌ", dict(file="pz", page_number=3)),
        ("ОСНОВНОЙ ɺ", dict(file="oos", page_number=5)),
        ("ВЫКЛ", dict(file="old", page_number=9)),
        (grid, dict(file="pz", page_number=4, table_src="grid")),
        (grid, dict(file="old", page_number=4, table_src="grid")),
        ("без имени", None), ("ещё", dict(file="pz", loc="пункт А"))]
    setup_corpus(tmp_path, monkeypatch, entries)
    real = writer.decode_garbled
    calls = []

    def spy(value):
        calls.append(value)
        return real(value)
    monkeypatch.setattr(writer, "decode_garbled", spy)
    rec = volumes._project_corpus("test")
    assert calls == ["ПЗ ʋ", "ʌ", "ОСНОВНОЙ ɺ", "без имени", "ещё"]
    assert rec["pages"] == {("pz", 3): ["ПЗ №", "/"], ("oos", 5): ["ОСНОВНОЙ ё"]}
    assert rec["text"] == "ПЗ № / без имени ещё"
    assert rec["starts"] == [0, 5, 7, 17]
    assert rec["files"] == ["pz", "pz", "", "pz"]
    assert rec["grid_tables"] == {"pz": {(3, "грунты"): {4: ["Строка ɺ"]}}}
    assert rec["inactive_files"] == {"old"}


@pytest.mark.parametrize("sources", [
    {}, {"sources": []}, {"sources": None}, {"retrieved_sources": []},
    {"sources": [{}]}, {"sources": [{"snippet": "В проекте"}]},
    {"sources": [{"file": "Том", "snippet": " "}]},
    {"sources": [{"file": "Том", "text": "В проекте"}]},
    {"low_support": True}, {"sources_unverified": True},
    {"sources": [{"file": "Том", "loc": "лист 7", "snippet": "Ответ"}], "status": "rejected"},
    {"location_item_mismatch": True, "status": "accepted"},
    {"flags_stale": True, "no_change": True, "context_gaps": ["нет"]},
])
def test_card_agrees_with_independent_checks(sources):
    a = dict(dict(number="5", answer="Ответ", status="proposed", remark="Уточнить."), **sources)
    before = deepcopy(a)
    view = table.card_review(a)
    assert view.issues == source_context.current_issues(a)
    assert view.warning == table.source_warning(a)
    assert view.flags == table.review_flags(a, any_status=True)
    assert (view.incomplete, view.reason) == table.ready_info(a)
    assert a == before
    if a["status"] == "rejected":
        assert not table.review_flags(a)


@pytest.mark.parametrize("start", [True, False])
def test_new_validation_for_each_read(monkeypatch, start):
    a = dict(number="5", status="proposed", answer="Отправлено.")
    first = ["Не подтверждено"] if start else []
    second = [] if start else ["Новый источник"]
    issues = iter([first, second, first, second])
    checks = iter([(False, ""), (True, "Сверить."), (False, "")])
    monkeypatch.setattr(source_context, "current_issues", lambda obj: next(issues))
    monkeypatch.setattr(table, "ready_info", lambda obj: next(checks))
    view = table.card_review(a)
    assert view.issues == first and view.warning is start and not view.incomplete
    changed = table.card_review(a)
    assert changed.issues == second and changed.warning is not start and changed.incomplete
    flag = "источники ответа не подтверждены"
    assert (flag in view.flags) is start
    assert (flag in changed.flags) is not start
    assert (flag in table.review_flags(a, any_status=True)) is start
    assert table.source_warning(a) is not start
    assert list(issues) == list(checks) == []


def test_waiting_and_kept_input(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result = run(tmp_path, """
      P = "ОБ";
      const pane = _el("tab3");
      pane.innerHTML="";
      pane.querySelector = s => s==="#answerLoading" && pane.innerHTML.includes("answerLoading");
      _replies.answers = {project:"Чужой", answers:[]};
      const pending=renderAnswers("1");
      out.wait=pane.innerHTML;
      await pending;
      out.changed=pane.innerHTML;
      _replies.answers={project:P, answers:[{number:"1",answer:"Текст",remark:"Р",status:"proposed",revision:"R1"}]};
      await renderAnswers("1");
      const prev=pane.innerHTML;
      const again=renderAnswers("1");
      out.same=pane.innerHTML===prev;
      _el("edAnswer").value="Продолжаю ввод";
      await again;
      out.kept=_el("edAnswer").value;
    """)
    assert "Открываю ответы" in result["wait"] and 'role="status"' in result["wait"]
    assert "другого объекта" in result["changed"] and "заново" in result["changed"]
    assert result["same"] and result["kept"] == "Продолжаю ввод"
