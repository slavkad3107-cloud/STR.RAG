"""Задание ИИ принадлежит одному объекту и одной редакции настроек."""
import json
import runpy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from app.gui import server
from pmoos.config import ConfigSaveError, ConfigUnreadable, config_path, load_config
from pmoos.paths import project_dir
from pmoos.pipeline import answer_task as tasks

A, B = "Объект А", "Объект Б"


@pytest.fixture
def pair():
    for name in (A, B):
        project_dir(name)
    return get(A), get(B)


def get(name):
    return server.api_ai_task({"project": name}, {})


def write(state, value):
    return server.api_ai_task({}, dict(project=state["project"], revision=state["revision"], value=value))


def test_text_and_legacy_are_distinct_and_not_sent_to_other_object(pair):
    old = load_config()
    old.set("ai.modules.module4.instruction", "Прежняя общая строка")
    old.set("ai.allow_paid", False)
    old.set("ai.local_only", True)
    old.save()
    a, b = get(A), get(B)
    assert a["legacy"] == "Прежняя общая строка" and a["value"] == b["value"] == ""
    assert a["revision"] != b["revision"]
    result = write(a, "  Номер таблицы\r\nНомер страницы  ")
    cfg = load_config()
    assert result["ok"] and result["value"] == "Номер таблицы\nНомер страницы"
    assert result["legacy"] == a["legacy"]
    assert cfg.get("ai.allow_paid") is False and cfg.get("ai.local_only") is True
    assert tasks.answer_suffix(cfg, A).count(result["value"]) == 1
    assert not tasks.answer_suffix(cfg, B) and get(B) == b
    with pytest.raises(ValueError):
        write({**result, "project": B}, "В чужую карточку")
    assert write(result, "")["value"] == "" and not tasks.answer_suffix(load_config(), A)


def test_second_window_and_outdated_launch_are_rejected(pair):
    a, _ = pair
    newer = write(a, "Новый текст")
    before = config_path().read_bytes()
    with pytest.raises(ValueError, match="изменилось"):
        write(a, "Чужая редакция")
    with pytest.raises(ValueError, match="сверьте"):
        server._checked_task(A, {"task_revision": a["revision"]})
    tasks.check_launch(load_config(), A, newer["revision"])
    with pytest.raises(ValueError):
        tasks.check_launch(load_config(), B, newer["revision"])
    assert before == config_path().read_bytes()


def test_late_noop_does_not_confirm_a_stale_value(pair):
    initial = pair[0]
    stale = load_config()
    write(initial, "Опубликованная правка")
    with pytest.raises(ConfigSaveError):
        tasks.handle(stale, {}, {**initial, "value": ""})
    assert get(A)["value"] == "Опубликованная правка"


@pytest.mark.parametrize("existing", [False, True])
def test_old_settings_cannot_reverse_local_mode(existing):
    if existing:
        load_config().save()
    late = load_config()
    local = load_config()
    local.set("ai.local_only", True)
    local.set("ai.allow_paid", False)
    local.save()
    before = config_path().read_bytes()
    late.set("ai.local_only", False)
    late.set("ai.allow_paid", True)
    with pytest.raises(ConfigSaveError):
        late.save()
    assert config_path().read_bytes() == before
    local.set("target_section", "IEI")
    local.save()
    assert load_config().get("target_section") == "IEI"


def test_concurrent_writers_do_not_both_confirm(pair):
    a, _ = pair
    barrier = Barrier(2)

    def commit(text):
        cfg = load_config()
        barrier.wait(timeout=10)
        try:
            return tasks.handle(cfg, {}, {**a, "value": text})["value"]
        except ConfigSaveError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(commit, ["Первая версия", "Вторая версия"]))
    assert result.count(None) == 1
    assert get(A)["value"] in result


@pytest.mark.parametrize("value", [None, 42, False, [], {"x": "y"}, "а\0б", "т" * 4001])
def test_reject_invalid_instructions_without_writing(pair, value):
    current = write(pair[0], "Текст")
    before = config_path().read_bytes()
    with pytest.raises(ValueError):
        write(current, value)
    assert config_path().read_bytes() == before


@pytest.mark.parametrize("bad", ["ai: []", "ai: {modules: 1}", "ai: {modules: {module4: []}}",
                                 "ai: {modules: {module4: {instruction: [один, два]}}}"])
def test_damage_is_not_an_empty_task(pair, bad):
    config_path().write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError):
        get(A)
    with pytest.raises(ValueError):
        write(pair[0], "Не затирать")
    assert config_path().read_text(encoding="utf-8") == bad


def test_parser_never_displays_configuration_line(pair, capsys):
    marker = "НЕЛЬЗЯ_ПОКАЗЫВАТЬ"
    config_path().write_text(f"value: [{marker}", encoding="utf-8")
    with pytest.raises(ConfigUnreadable) as info:
        get(A)
    cfg = load_config()
    assert marker not in str(info.value) + cfg.unread + capsys.readouterr().out
    with pytest.raises(ConfigUnreadable):
        tasks.answer_suffix(cfg, A)


def test_previous_generation_requires_new_approval(pair):
    from pmoos.paths import data_root
    from pmoos.pipeline.input_recovery import new_generation
    saved = write(pair[0], "Указание")
    new_generation(data_root())
    assert get(A)["value"] == ""
    with pytest.raises(ValueError):
        write(saved, "От другого экземпляра")


def test_review_and_expansion_never_receive_global_answer_text(monkeypatch, pair):
    from pmoos.core import ai_providers as ai
    cfg = load_config()
    cfg.set("ai.modules.module4.instruction", "Общий текст профиля")
    seen = []

    def fake(config, messages, **options):
        seen.extend(messages)
        return "ok"

    monkeypatch.setattr(ai, "_chat_once", fake)
    for role in ("expand", "review", "answer"):
        ai.chat(cfg, [{"role": "user", "content": "Вопрос"}], provider="ollama", role=role, module="module4")
    assert len(seen) == 3 and all(m["content"] == "Вопрос" for m in seen)


def test_previous_pause_without_known_instruction_is_preserved(tmp_path, monkeypatch):
    from pmoos.pipeline import section_gen as gen
    path = tmp_path / "section_gen_partial.json"
    monkeypatch.setattr(gen, "_partial_path", lambda name: path)
    monkeypatch.setattr(gen, "_reserve_path", lambda name: tmp_path / "reserve.json")
    args = ("OOS", "данные", [{"n": "1", "title": "Сведения"}])
    opts = dict(indicators_t="", object_type="линейный", source_sig="том")
    with monkeypatch.context() as old:
        old.setattr(gen, "_GEN_REV", "0.88.0-sources")
        old_sig = gen._partial_sig(*args, project=A, **opts)
    saved = json.dumps(dict(sig=old_sig, units={"1": {"text": "Ранее подготовленный раздел"}})).encode()
    path.write_bytes(saved)
    sig = gen._partial_sig(*args, project=A, **opts)
    assert old_sig != sig and not gen._resume_units(A, sig, *args, **opts)
    assert path.read_bytes() == saved
    assert next(tmp_path.glob("section_gen_partial.before-fees-*.json")).read_bytes() == saved


_run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
_START = r"""
P="А";
const displayToast=toast;
_el("toast")._t?.unref?.();
toast=(...args)=>{displayToast(...args);_el("toast")._t?.unref?.();};
const tick=()=>new Promise(r=>setTimeout(r,5));
const original={project:P,revision:"r1",value:"Первая строка",legacy:"Общее задание"};
_replies.answers={project:P,answers:[]};_replies.ai_task=original;
await renderAnswers();
const input=_el("aiTask"), editor=_el("taskEditor");
editor.open=true;
const edit=text=>{input.value=text;editTask(input);};
"""


def test_while_reading_and_after_switch_preserve_unsaved_input(tmp_path):
    out = _run(tmp_path, _START + r"""
      let release;_replies.ai_task=()=>new Promise(r=>release=r);
      const old=renderAnswers();await tick();
      edit(original.value+"\nВторая строка");release(original);await old;
      out.fields=[input.value,editor.open,taskDirty(),answerCanLeave(true),taskCanLeave(true)];
      out.posts=_fetchLog.filter(x=>x.startsWith("/api/ai_task ")).length;
    """)
    assert out == {"fields": ["Первая строка\nВторая строка", True, True, False, False], "posts": 0}


def test_typing_during_save_and_late_read(tmp_path):
    out = _run(tmp_path, _START + r"""
      let release;_replies.ai_task=()=>new Promise(r=>release=r);
      edit("Вторая");const pending=saveTask();await tick();
      edit("Третья");await saveTask();
      release({...original,ok:true,revision:"r2",value:"Вторая"});await pending;
      out.fields=[window._answerTask.base,input.value,taskDirty(),taskStamp()];
      out.posts=_fetchLog.filter(x=>x.startsWith("/api/ai_task ")).length;
    """)
    assert out == {"fields": ["Вторая", "Третья", True, {"task_revision": "r2"}], "posts": 1}


def test_unconfirmed_save_requires_readback_and_comparison(tmp_path):
    out = _run(tmp_path, _START + r"""
      edit("Моя правка");_fail.ai_task="net";await saveTask();
      out.failure=[input.value,taskCanLeave(true),_el("taskSave").disabled];
      delete _fail.ai_task;
      _replies.ai_task={...original,revision:"r2",value:"Другая редакция"};
      await refreshTask();
      out.comparison=[input.value,_el("taskOther").textContent,_el("taskSave").disabled];
      resolveTask(true);
      out.mine=[input.value,taskStamp(),taskDirty()];
      resolveTask(false);
      out.back=[input.value,taskDirty()];
    """)
    assert out == {"failure": ["Моя правка", False, True],
                   "comparison": ["Моя правка", "Другая редакция", True],
                   "mine": ["Моя правка", {"task_revision": "r2"}, True],
                   "back": ["Другая редакция", False]}
