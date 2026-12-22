import sys

from pmoos.pipeline import block1_answers as b


def test_early_stop_is_seen_during_worker_start(monkeypatch):
    p = "Пуск"
    monkeypatch.setattr(sys, "argv", ["block1", "--project", p, "--prepared"])
    monkeypatch.setattr(b, "_start_ans_heartbeat", lambda _: None)
    seen = []
    monkeypatch.setattr(b, "run_block1", lambda project, **kwargs:
                        seen.append((b._ANS_BG, b.answers_stop_requested(project))))
    b.request_answers_stop(p)
    b._main()
    assert seen == [(True, True)]
    assert not b._ANS_BG


def test_direct_stop_during_remarks_is_kept(monkeypatch, tmp_path):
    p = "Разбор"
    rp = tmp_path / "вопросы.txt"
    rp.write_text("1. Уточнить результаты.", encoding="utf-8")
    b.request_answers_stop(p)
    def parse(*args):
        assert not b.answers_stop_requested(p)
        b.request_answers_stop(p)
        return [object()]
    monkeypatch.setattr(b, "load_remarks", parse)
    assert b.run_block1(p, remarks_path=rp)["answers"] == []
    assert b.read_answers_state(p)["status"] == "paused"
