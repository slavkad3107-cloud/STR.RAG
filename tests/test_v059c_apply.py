# -*- coding: utf-8 -*-
"""v0.59c, метка apply — доработки по финальной приёмке Т14в (ревизия кода: «Проверено — внести» и безопасность тома).

п.1 (критично) ОДИН путь подготовки «стало» к записи по отметке — docx_writer.prepare_force_shall (_clean_shall → сторож
    новизны: неподтверждённые реквизиты → «____ (уточнить)» → снятие указаний → заглушки + служебный текст _META_RX); им
    пользуются карточка (force_shall_placeholders) и запись (_force_one). Строки раннего выхода плана (заявление о сделанном,
    утверждение о документах, служебный текст) больше не уносят в тело тома неподтверждённый реквизит (Опочка №15/№60 «том 1.2»).
п.2 «{значение по расчёту}», «(см. таблицу выше)», «было → стало» (_META_RX) в force-пути — служебный текст: вручную с причиной
    «отмечено «внести», но в «стало» служебный текст / поле для заполнения: «…» — впишите текст правки и отметьте снова».
п.3 Замок записи answers.json (block1_answers._ANSWERS_LOCK) у всех путей «прочитать → изменить → сохранить»; set_force_apply:
    отметка под замком, перепроверка вне замка, слияние только своего ответа с force_apply с диска; галочки карточки блокируются.
п.4 Подстановки в «стало», которое правил эксперт (expert_fields), — проверенные (filled_reviewed): обычный путь v0.58.
п.5 а) снятие тома из «*» → явные тома минус снятый; б) у «предложен» отметка недоступна/отказ; в) force_for(a, "") — только «*»;
    г) JS phRx «[… уточнить …]» — окно 60, как Python; д) PDF: единая шапка «— ОТМЕЧЕНО «ВНЕСТИ», НЕ ВНЕСЕНА: …».
Синтетика; реальные ответы прогона 21 — в песочнице _проверка_ОПОЧКА/v059c_apply (проверка.py, гонка.py)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "app" / "gui" / "index.html"
LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = ("Расчет платы за негативное воздействие на окружающую среду выполнен по ставкам, утвержденным постановлением "
     "Правительства Российской Федерации, с учетом коэффициентов индексации на расчетный год.")
S = W.replace("на расчетный год", "на 2025 год")
REQ = "№ 12-47/38745 от 11.12.2024"
ORG = "ООО «ЭкоТрансСервис»"
TAIL = f" Коэффициенты приняты согласно письму Минприроды России {REQ} и договору с {ORG}."
H71 = "7.1. Плата за негативное воздействие"
FILLED = [{"placeholder": "<год>", "value": "2025", "source": "том 6.1", "page": 5, "how": "из «было»"}]


def _doc(pars=None):
    from docx import Document
    d = Document()
    for t in pars or ["1. Общие сведения", LONG, H71, LONG, W, LONG, "8. Выводы", LONG]:
        d.add_paragraph(t)
    return d


def _ans(n, was, shall, **kw):
    a = {"number": n, "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [], "remark": "Уточнить расчет платы",
         "edit_location": "Том 6.1, п. 7.1", "unsupported_entities_shall": [], "target_volumes": ["6.1"], "sources": []}
    a.update(kw)
    return a


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


def _project(tmp_path, monkeypatch, answers, name="Т"):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths(name)
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    src = pp["root"] / "corr_sources"
    src.mkdir(parents=True, exist_ok=True)
    _doc().save(str(src / "Раздел ПД №6_ООС_том 6.1.docx"))
    return pp, [str(src / "Раздел ПД №6_ООС_том 6.1.docx")]


def _body(path) -> str:
    from docx import Document
    return "\n".join(p.text for p in Document(str(path)).paragraphs)


# ───────────── п.1: один путь подготовки «стало» — карточка и запись видят одно ─────────────
def test_p1_prepare_force_shall_steps(DW):
    p = DW.prepare_force_shall("Таблица 7.5 пересчитана. " + S + TAIL, W, [REQ, ORG], [])
    assert p["defused"] == [REQ, ORG] and p["placeholders"] == ["____ (уточнить)"] == p["real_placeholders"]
    assert REQ not in p["shall"] and ORG not in p["shall"] and "____ (уточнить)" in p["shall"] and not p["svc"]
    # реквизит, который есть и в «было», — не новый: не обезвреживается
    p2 = DW.prepare_force_shall(S + TAIL, W + TAIL, [REQ, ORG], [])
    assert p2["defused"] == [] and p2["placeholders"] == [] and REQ in p2["shall"]
    # unsupported_requisites — тот же сторож
    assert DW.prepare_force_shall(S + TAIL, W, [], [REQ])["defused"] == [REQ]
    # служебная пометка, одно указание исполнителю, указание + текст
    assert DW.prepare_force_shall("см. поле edit_shall", "", [], [])["svc"]
    assert DW.prepare_force_shall("attachments", "", [], [])["svc"]
    assert DW.prepare_force_shall("Пересчитать таблицу 7.5.", "", [], [])["instr_only"]
    p3 = DW.prepare_force_shall(S + " Пересчитать таблицу 7.5 и указать итог.", W, [], [])
    assert p3["instr"] and not p3["instr_only"] and "Пересчитать" not in p3["shall"] and p3["shall"].startswith(S[:40])
    # обычные заглушки — как у shall_placeholders; чистый текст — пусто; пусто — пусто
    assert DW.prepare_force_shall(S + " Протяженность – <5920 м>.", W, [], [])["placeholders"] == ["<5920 м>"]
    assert DW.prepare_force_shall(S, W, [], [])["placeholders"] == [] and DW.prepare_force_shall("", "", [REQ], [])["shall"] == ""


def test_p1_force_early_exit_claim_requisite_stays_manual(DW):
    """Т14в code №1 (синтетика A/S1): заявление о сделанном + неподтверждённый реквизит; раньше по отметке реквизит уходил
    в тело тома как есть, карточка при этом обещала отказ."""
    a = _ans("A1", W, "Таблица 7.5 пересчитана. " + S + TAIL, unsupported_entities_shall=[REQ, ORG], force_apply={"6.1": True})
    assert DW.force_shall_placeholders(a) == {"*": ["____ (уточнить)"], "6.1": ["____ (уточнить)"]}   # карточка
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced")
    # v0.63 (B, п. 5): скобка названа прямо — заглушку поставила программа (раньше «(вместо неподтверждённых реквизитов: …)»
    # читалось как ко всем заглушкам); проверка v0.63 (R63-05): совет говорит, что делать, — «впишите значение и отметьте
    # снова» вело по кругу (вписанный реквизит программа снова заменяла заглушкой)
    assert e["hint"].startswith("отмечено «внести», но в «стало» остались заглушки: «____ (уточнить)» (её программа поставила "
                                f"вместо неподтверждённых реквизитов: {REQ}; {ORG}) — {DW.B_DEFUSED_ADVICE_FORCE}"), e["hint"]
    assert "впишите значение" not in e["hint"]
    assert "заявление о сделанном" in e["hint"]                      # прежняя причина раннего выхода — следом
    # без отметки — как было (обычный путь не менялся)
    a0 = dict(a)
    a0.pop("force_apply")
    plan0, _ = DW.plan_corrections(_doc(), [a0], "6.1")
    assert plan0[0]["mode"] == "manual" and not plan0[0].get("force_failed") and "заявление о сделанном" in plan0[0]["hint"]
    # контроль (как 6.2 №37, v0.59b): тот же текст без заявления, ручная по «ПРАВКА НЕ ЗАВЕРШЕНА» — сторож новизны обычного
    # пути ставит заглушку, force отказывает той же причиной (обезвреженные реквизиты названы и здесь)
    a2 = _ans("A2", W, S + TAIL, unsupported_entities_shall=[REQ, ORG], answer_overclaims=True, force_apply={"6.1": True})
    plan2, _ = DW.plan_corrections(_doc(), [a2], "6.1")
    assert plan2[0]["mode"] == "manual" and plan2[0].get("force_failed") and "«____ (уточнить)»" in plan2[0]["hint"]
    assert REQ not in plan2[0]["shall"] and "____ (уточнить)" in plan2[0]["shall"]


def test_p1_force_other_early_exits_and_index_novelty(DW):
    """Утверждение о документах (_DOCS_CLAIM_RX), служебный текст (_META_RX) — те же ранние выходы; ответ без списка
    перепроверки — сущности ищет тот же сторож по индексу (_novel_index), что и обычный путь."""
    docs = _ans("S2", W, S + f" Договор на вывоз отходов с {ORG} заключен и прилагается ({REQ}).",
                unsupported_entities_shall=[REQ, ORG], force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc(), [docs], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0].get("force_failed") and "«____ (уточнить)»" in plan[0]["hint"]
    meta = _ans("S3", W, S + f" Основание — письмо {REQ} (см. таблицу выше).", unsupported_entities_shall=[REQ], force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc(), [meta], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0].get("force_failed") and "«____ (уточнить)»" in plan[0]["hint"]
    # без ключа unsupported_entities_shall — поиск по индексу тома
    idx = _ans("S4", W, "Таблица 7.5 пересчитана. " + S + TAIL, force_apply={"6.1": True})
    idx.pop("unsupported_entities_shall")
    plan, _ = DW.plan_corrections(_doc(), [idx], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0].get("force_failed") and REQ in plan[0]["hint"] and "«____ (уточнить)»" in plan[0]["hint"]


def test_p1_force_clean_claim_still_applied(DW):
    """Регрессия v0.59 п.2: заявление о сделанном без неподтверждённых реквизитов по отметке вносится (содержательное
    правило снято решением эксперта) — со статусом «по решению эксперта» и прежней причиной в forced_warn."""
    a = _ans("C1", W, "Таблица 7.5 пересчитана. " + S, force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "replace" and e["forced"] and not e.get("force_failed") and "заявление о сделанном" in e["forced_warn"]
    assert e["shall"] == "Таблица 7.5 пересчитана. " + S


def test_p1_write_body_without_requisite(tmp_path, monkeypatch):
    """Запись тома: строка раннего выхода с отметкой — в теле рабочей копии ни реквизита, ни «____», том не тронут;
    перечень — «вручную» с force_failed; карточка (api_answers.force_placeholders) говорит то же, что запись."""
    import app.gui.server as S_
    from pmoos.output import docx_writer as DW
    a = _ans("15", W, "Таблица 7.5 пересчитана. " + S + TAIL, unsupported_entities_shall=[REQ, ORG], force_apply={"6.1": True})
    pp, srcs = _project(tmp_path, monkeypatch, [a])
    pv = DW.preview_corrections("Т", srcs)["volumes"][0]["changes"][0]
    assert pv["mode"] == "manual" and pv["force_failed"] and "«____ (уточнить)»" in pv["hint"]
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed
    body = _body(outs[0])
    assert REQ not in body and ORG not in body and "____" not in body and "пересчитана" not in body and W in body
    row = DW.last_report("Т")["volumes"][0]["rows"][0]
    assert row["status"] == "вручную" and row["force_failed"] and "вместо неподтверждённых реквизитов" in row["note"]
    out = S_.api_answers({"project": "Т"}, None)["answers"][0]
    assert out["force_placeholders"]["6.1"] == ["____ (уточнить)"]


# ───────────── п.2: служебный текст / поле для заполнения (_META_RX) в force-пути ─────────────
@pytest.mark.parametrize("tail, frag", [
    (" Величина платы составляет {значение по расчёту} тыс. руб./год.", "{значение по расчёту}"),
    (" Итоговые значения платы приведены выше (см. таблицу выше).", "(см. таблицу выше)"),
])
def test_p2_meta_in_force_path_manual(DW, tail, frag):
    a = _ans("B", W, S + tail, force_apply={"6.1": True})
    assert DW.force_shall_placeholders(a)["6.1"] == [frag]           # карточка предупредит
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced")
    assert e["hint"].startswith(f"отмечено «внести», но {DW.FORCE_META_KIND}: «{frag}» — впишите текст правки и отметьте снова"), e["hint"]
    # обычный путь — как был
    a0 = dict(a)
    a0.pop("force_apply")
    plan0, _ = DW.plan_corrections(_doc(), [a0], "6.1")
    assert plan0[0]["mode"] == "manual" and not plan0[0].get("force_failed")


def test_p2_meta_arrow_and_angle_dedup(DW):
    a = _ans("B3", W, S + " Ссылки заменены: ОНД-86 → МРР-2017.", force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0].get("force_failed") and DW.FORCE_META_KIND in plan[0]["hint"]
    assert any("ОНД-86 → МРР-2017" in x for x in DW.force_shall_placeholders(a)["6.1"])
    # «<…>» — и у shall_placeholders, и у _META_RX: в списке один раз, причина — «остались заглушки»
    b = _ans("B4", W, S + " Протяженность – <5920 м>.", force_apply={"6.1": True})
    assert DW.force_shall_placeholders(b)["6.1"] == ["<5920 м>"]
    plan, _ = DW.plan_corrections(_doc(), [b], "6.1")
    assert "остались заглушки: «<5920 м>»" in plan[0]["hint"]


def test_p2_write_body_without_brace(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    a = _ans("B1", W, S + " Величина платы составляет {значение по расчёту} тыс. руб./год.", force_apply={"6.1": True})
    pp, srcs = _project(tmp_path, monkeypatch, [a])
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed
    body = _body(outs[0])
    assert "{" not in body and W in body
    row = DW.last_report("Т")["volumes"][0]["rows"][0]
    assert row["status"] == "вручную" and row["force_failed"] and DW.FORCE_META_KIND in row["note"]


# ───────────── п.3: гонка отметок ─────────────
def _srv_project(tmp_path, monkeypatch, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths("С")
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


def _run(jobs, offset=0.05):
    errs = []

    def wrap(fn):
        try:
            fn()
        except Exception as ex:  # noqa: BLE001
            errs.append(repr(ex))
    ths = [threading.Thread(target=wrap, args=(f,)) for f in jobs]
    for i, t in enumerate(ths):
        if i:
            time.sleep(offset)
        t.start()
    for t in ths:
        t.join()
    return errs


def _saved(pp):
    return {str(a["number"]): a for a in json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"]}


def test_p3_race_two_marks_not_lost(tmp_path, monkeypatch):
    """Т14в code №3: две галочки у разных ответов за время перепроверки (до 30 с) — раньше вторая терялась (2/2 прогонов),
    decisions.jsonl писал обе; при тёплом кэше оба потока писали один tmp и второй падал WinError 2."""
    import app.gui.server as S_
    pp = _srv_project(tmp_path, monkeypatch, [_ans("11", W, S, target_volumes=["6.1", "6.2"]), _ans("12", W, S)])
    monkeypatch.setattr(S_, "_recheck_answer_flags", lambda p, a: (time.sleep(0.4), a.__setitem__("flags_rechecked_at", "t"),
                                                                  a.pop("flags_stale", None)))
    errs = _run([lambda: S_.set_force_apply("С", "11", "6.1", True), lambda: S_.set_force_apply("С", "12", "6.1", True)])
    assert not errs
    sv = _saved(pp)
    assert sv["11"]["force_apply"] == {"6.1": True} and sv["12"]["force_apply"] == {"6.1": True}
    assert sv["11"].get("flags_rechecked_at") and sv["12"].get("flags_rechecked_at") and not sv["11"].get("flags_stale")
    assert sum(1 for _ in pp["decisions"].open(encoding="utf-8")) == 2
    # две галочки одного ответа (№11: 6.1 уже стоит, ставим 6.2 и снимаем 6.1 одновременно) — обе отметки на диске
    errs = _run([lambda: S_.set_force_apply("С", "11", "6.2", True), lambda: S_.set_force_apply("С", "11", "6.1", False)])
    assert not errs and _saved(pp)["11"]["force_apply"] == {"6.2": True}


def test_p3_race_mark_vs_expert_edit(tmp_path, monkeypatch):
    """Галочка и правка «стало» того же ответа в одно время: обе сохраняются; флаги, посчитанные перепроверкой по СТАРОМУ
    «стало», в файл не сливаются (правка эксперта перепроверила сама); у другого ответа — сливаются."""
    import app.gui.server as S_
    import pmoos.pipeline.block1_answers as B
    import pmoos.pipeline.volumes as V
    pp = _srv_project(tmp_path, monkeypatch, [_ans("13", W, S), _ans("14", W, S)])
    monkeypatch.setattr(V, "volume_texts", lambda p: {})

    def slow(p, a):
        time.sleep(0.5)
        a["review_flags"] = ["ПО СТАРОМУ СТАЛО"]
        a.pop("flags_stale", None)
    monkeypatch.setattr(S_, "_recheck_answer_flags", slow)
    NEW = S + " Уточнено экспертом."
    errs = _run([lambda: S_.set_force_apply("С", "13", "6.1", True), lambda: B.edit_answer("С", "13", {"edit_shall": NEW})])
    assert not errs
    a13 = _saved(pp)["13"]
    assert a13["force_apply"] == {"6.1": True} and a13["edit_shall"] == NEW and a13["status"] == "edited"
    assert a13.get("review_flags") != ["ПО СТАРОМУ СТАЛО"]           # флаги по старому «стало» не затёрли правку эксперта
    errs = _run([lambda: S_.set_force_apply("С", "14", "6.1", True), lambda: B.edit_answer("С", "13", {"edit_shall": NEW + " Ещё."})])
    assert not errs
    sv = _saved(pp)
    assert sv["14"]["force_apply"] == {"6.1": True} and sv["14"]["review_flags"] == ["ПО СТАРОМУ СТАЛО"]   # свой ответ слит
    assert sv["13"]["edit_shall"] == NEW + " Ещё."


def test_p3_lock_used_by_all_write_paths(tmp_path, monkeypatch):
    import app.gui.server as S_
    import pmoos.pipeline.block1_answers as B
    import pmoos.pipeline.volumes as V
    assert type(B._ANSWERS_LOCK).__name__ in ("RLock", "_RLock")
    pp = _srv_project(tmp_path, monkeypatch, [_ans("1", W, S), _ans("2", W, S)])
    monkeypatch.setattr(V, "volume_texts", lambda p: {})
    hits = []

    class L:
        def __enter__(self):
            hits.append(1)

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(B, "_ANSWERS_LOCK", L())
    B.edit_answer("С", "1", {"edit_shall": S + " Правка."})
    B.accept_placement("С", "1", "6.1", W)
    B.set_decisions("С", [{"number": "2", "status": "accepted"}])
    S_.set_force_apply("С", "2", "6.1", True, recheck=False)
    # Вызов старой формы без редакции не снимает решения. Даже отказ идёт под общим замком.
    import pytest
    with pytest.raises(ValueError, match="Обновите"):
        S_.api_reask({}, {"project": "С", "numbers": ["2"]})
    assert len(hits) >= 5
    # tmp-файл записи — уникален и для потока: два _save подряд из разных потоков не делят имя
    names = []
    monkeypatch.setattr(B, "_replace_atomic", lambda tmp, dst: (names.append(tmp.name), tmp.replace(dst)))
    _run([lambda: B._save("С", {"answers": []}), lambda: B._save("С", {"answers": []})], offset=0)
    assert len(set(names)) == 2


def _js() -> str:
    return re.search(r"<script>\s*(.*?)\s*</script>", HTML.read_text(encoding="utf-8"), re.S).group(1)


def test_p3_ui_checkboxes_blocked_during_request():
    js = _js()
    i = js.index('querySelectorAll("[data-force]").forEach(cb => cb.onchange')
    block = js[i:i + 2500]
    assert "b.disabled = true" in block and "finally" in block and 'await api("corr_force"' in block
    assert block.index("b.disabled = true") < block.index('await api("corr_force"')


# ───────────── п.4: «стало» эксперта с подстановками — обычный путь ─────────────
def test_p4_expert_shall_with_filled_goes_normal_path(DW):
    """Т14в code №4: expert_fields содержит edit_shall, filled_values остались → раньше вручную «значения подставлены
    программой — проверьте и отметьте», хотя volumes.filled_unreviewed считал их проверенными."""
    from pmoos.pipeline.volumes import filled_unreviewed
    c = _ans("C1", W, S, status="edited", filled_values=FILLED, expert_fields=["edit_shall"],
             edit_shall_ai=W.replace("на расчетный год", "на <год> год"))
    assert filled_unreviewed(c) == []
    plan, _ = DW.plan_corrections(_doc(), [c], "6.1")
    e = plan[0]
    assert e["mode"] == "replace" and not e.get("forced") and e["filled_reviewed"] and e["filled"]   # ◈-пометки остаются
    # без правки эксперта — как в v0.59: вручную до отметки
    c0 = dict(c, expert_fields=[])
    plan0, _ = DW.plan_corrections(_doc(), [c0], "6.1")
    assert plan0[0]["mode"] == "manual" and DW.FILLED_REASON in plan0[0]["hint"] and "отметьте «Проверено — внести»" in plan0[0]["hint"]
    # ручная по другой причине (заявление о сделанном) — без хвоста «значения подставлены программой»
    c2 = dict(c, edit_shall="Таблица 7.5 пересчитана. " + S)
    plan2, _ = DW.plan_corrections(_doc(), [c2], "6.1")
    assert plan2[0]["mode"] == "manual" and DW.FILLED_REASON not in plan2[0]["hint"]
    c3 = dict(c0, edit_shall="Таблица 7.5 пересчитана. " + S)
    plan3, _ = DW.plan_corrections(_doc(), [c3], "6.1")
    assert DW.FILLED_REASON in plan3[0]["hint"]
    # отметка у экспертного «стало» с подстановками — обычная замена, не «по решению эксперта» из-за подстановок
    plan4, _ = DW.plan_corrections(_doc(), [dict(c, force_apply={"6.1": True})], "6.1")
    assert plan4[0]["mode"] == "replace" and not plan4[0].get("forced")


def test_p4_expert_volume_edit_with_filled(tmp_path, monkeypatch):
    """Правка по тому (volume_edits.6.1.edit_shall в expert_fields) и filled_values_volume — через раскладку по томам
    (_volume_answers → _filled_field): обычная замена; перечень — «✓ заменено», без «по решению эксперта»."""
    from pmoos.output import docx_writer as DW
    a = _ans("28", "", "", status="edited", target_volumes=["6.1"],
             volume_edits={"6.1": {"edit_was": W, "edit_shall": S, "edit_location": "Том 6.1, п. 7.1"}},
             filled_values_volume={"6.1": FILLED}, expert_fields=["volume_edits.6.1.edit_shall"])
    pp, srcs = _project(tmp_path, monkeypatch, [a])
    pv = DW.preview_corrections("Т", srcs)["volumes"][0]["changes"][0]
    assert pv["mode"] == "replace" and not pv["forced"] and pv["filled"]
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed and S in _body(outs[0])
    row = DW.last_report("Т")["volumes"][0]["rows"][0]
    assert row["status"].startswith("✓") and not row["forced"] and "проверено экспертом" in row["note"]
    # тот же ответ без правки эксперта — вручную с причиной о подстановке
    pp2, srcs2 = _project(tmp_path / "b", monkeypatch, [dict(a, expert_fields=[], status="accepted")])
    pv2 = DW.preview_corrections("Т", srcs2)["volumes"][0]["changes"][0]
    assert pv2["mode"] == "manual" and DW.FILLED_REASON in pv2["hint"]


def test_p4_filled_reviewed_helper(DW):
    f = DW.filled_reviewed
    assert f({"expert_fields": ["edit_shall"]}, "6.1") and not f({"expert_fields": ["answer"]}, "6.1")
    assert f({"expert_fields": ["volume_edits.6.1.edit_shall"], "_filled_field": "volume_edits.6.1.edit_shall"}, "6.1")
    assert not f({"expert_fields": ["volume_edits.6.1.edit_shall"], "_filled_field": "edit_shall"}, "6.1")
    assert not f({"status": "edited"}, "6.1")                        # история правки неизвестна — «стало» не экспертное


# ───────────── п.5: мелочи ─────────────
def test_p5a_uncheck_volume_from_star(tmp_path, monkeypatch):
    import app.gui.server as S_
    pp = _srv_project(tmp_path, monkeypatch, [_ans("73", W, S, target_volumes=["6.1", "6.2"], volume_edits={"6.3": {"edit_shall": S}})])
    monkeypatch.setattr(S_, "_recheck_answer_flags", lambda p, a: None)
    S_.set_force_apply("С", "73", "*", True)
    assert _saved(pp)["73"]["force_apply"] == {"*": True}
    S_.set_force_apply("С", "73", "6.2", False)
    assert _saved(pp)["73"]["force_apply"] == {"6.1": True}  # «*» только в выбранных томах, 6.2 снят
    with pytest.raises(ValueError, match="6.3"):
        S_.set_force_apply("С", "73", "6.3", True)
    assert _saved(pp)["73"]["force_apply"] == {"6.1": True}
    from pmoos.output.docx_writer import force_for
    assert not force_for(_saved(pp)["73"], "6.2") and force_for(_saved(pp)["73"], "6.1")
    S_.set_force_apply("С", "73", "6.1", False)
    S_.set_force_apply("С", "73", "6.3", False)
    assert "force_apply" not in _saved(pp)["73"]
    # снятие «*» — всё снято
    S_.set_force_apply("С", "73", "*", True)
    S_.set_force_apply("С", "73", "*", False)
    assert "force_apply" not in _saved(pp)["73"]


def test_p5b_proposed_mark_refused(tmp_path, monkeypatch):
    import app.gui.server as S_
    pp = _srv_project(tmp_path, monkeypatch, [_ans("7", W, S, status="proposed"), _ans("8", W, S, status="rejected")])
    monkeypatch.setattr(S_, "_recheck_answer_flags", lambda p, a: None)
    import pmoos.pipeline.volumes as V
    monkeypatch.setattr(V, "volume_texts", lambda p: {})
    with pytest.raises(ValueError, match="сначала примите ответ"):
        S_.set_force_apply("С", "7", "6.1", True)
    with pytest.raises(ValueError, match="отклонён"):
        S_.set_force_apply("С", "8", "6.1", True)
    assert "force_apply" not in _saved(pp)["7"]
    with pytest.raises(ValueError):
        S_.api_answer_edit({}, {"project": "С", "number": "7", "fields": {"force_apply": {"6.1": True}}})
    # правка полей в том же запросе делает ответ исправленным — отметка допустима
    S_.api_answer_edit({}, {"project": "С", "number": "7", "fields": {"edit_shall": S + " Правка.", "force_apply": {"6.1": True}}})
    a7 = _saved(pp)["7"]
    assert a7["status"] == "edited" and a7["force_apply"] == {"6.1": True}
    # снятие у «предложен» — можно (старые отметки)
    S_.set_force_apply("С", "7", "6.1", False)
    assert "force_apply" not in _saved(pp)["7"]


def test_p5v_force_for_unnamed_volume_only_star(DW):
    assert not DW.force_for({"force_apply": {"6.1": True}}, "") and DW.force_for({"force_apply": {"*": True}}, "")
    assert DW.force_for({"force_apply": True}, "") and not DW.force_for({"force_apply": {}}, "")
    assert DW.force_for({"force_apply": {"6.1": True}}, "6.1") and not DW.force_for({"force_apply": {"6.1": True}}, "6.2")


def _node(tmp_path: Path, code: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    f = tmp_path / "t.js"
    f.write_text(code, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    return json.loads(r.stdout)


def _js_functions(*names: str) -> str:
    js = _js()
    esc = re.search(r"^const esc = .*?;\n", js, re.S | re.M).group(0)
    return esc + "".join(re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M).group(0) for n in names)


def test_p5g_js_placeholder_regex_matches_python(tmp_path, DW):
    probes = ["[уточнить площадь по ведомости земельных участков ППО]", "[Название документа]", "[реквизиты уточнить]",
              "____ (уточнить)", "<x1>", "(уточнить)", "обычный текст 5920 м", "[" + "у" * 45 + " уточнить]",
              "[номер " + "х" * 45 + "]"]
    o = _node(tmp_path, _js_functions("phRx", "shallPlaceholders") + "console.log(JSON.stringify(" +
              json.dumps(probes, ensure_ascii=False) + ".map(shallPlaceholders)));")
    assert o == [DW.shall_placeholders(p) for p in probes]
    assert o[0] == ["[уточнить площадь по ведомости земельных участков ППО]"]


def test_p5b_ui_proposed_checkbox_disabled(tmp_path):
    o = _node(tmp_path, _js_functions("phRx", "shallPlaceholders", "placeholderWarn", "forceShall", "forceVolumes", "forceOn",
                                      "forcePlaceholders", "forceBox") + r"""
const p = {status: "proposed", edit_shall: "текст правки", target_volumes: ["6.1"], force_apply: {}};
const a = Object.assign({}, p, {status: "accepted"});
console.log(JSON.stringify({p: forceBox(p), a: forceBox(a)}));
""")
    assert "disabled" in o["p"] and "сначала примите ответ" in o["p"]
    assert "disabled" not in o["a"] and "сначала примите ответ" not in o["a"]


def test_p5_ui_script_parses(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    f = tmp_path / "gui.js"
    f.write_text(_js(), encoding="utf-8")
    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]


def test_p5d_pdf_force_failed_single_header(tmp_path):
    """№27 (место найдено у пункта) и №55 (место «было» найдено) — одна шапка «— ОТМЕЧЕНО «ВНЕСТИ», НЕ ВНЕСЕНА: …»; строка
    сводки на стр. 1 — та же шапка."""
    fitz = pytest.importorskip("fitz")
    src = tmp_path / "t.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 80), "5.1. Vidy i kolichestvo otkhodov v period rekonstruktsii", fontsize=10)
    page.insert_text((50, 120), "Kolichestvo othodov chernykh metallov 206 t.", fontsize=10)
    doc.save(str(src))
    doc.close()
    from pmoos.output.pdf_patch import annotate_pdf
    why = "отмечено «внести», но в «стало» остались заглушки: «<5920 м>» — впишите значение и отметьте снова; заглушка вместо значения из тома"
    items = [{"number": "55", "edit_was": "Kolichestvo othodov chernykh metallov 206 t.", "edit_shall": "Kolichestvo <5920 m>",
              "edit_location": "п. 5.1", "warn": why, "force_failed": True},
             {"number": "27", "edit_was": "Etogo teksta v PDF net.", "edit_shall": "Protyazhennost <5920 m>",
              "edit_location": "п. 5.1", "warn": why, "force_failed": True},
             {"number": "60", "edit_was": "", "edit_shall": "Dobavlenie bez mesta", "edit_location": "п. 9.9",
              "warn": "отмечено «внести», но в «стало» остались заглушки: «____ (уточнить)» (вместо неподтверждённых реквизитов: том 1.2) — впишите", "force_failed": True},
             {"number": "6", "edit_was": "Kolichestvo othodov chernykh metallov 206 t.", "edit_shall": "Kolichestvo 300 t.",
              "edit_location": "п. 5.1", "warn": "⚠ внесено по решению эксперта — косметика", "forced": True, "applied": True}]
    rep = annotate_pdf(src, items, tmp_path / "o.pdf")
    d = fitz.open(str(tmp_path / "o.pdf"))
    texts = [a.info.get("content", "") for p in d for a in (p.annots() or [])]
    d.close()
    head = {n: next(x.split("\n")[0] for x in texts if f"№{n}" in x.split("\n")[0]) for n in ("55", "27", "60", "6")}
    for n in ("55", "27", "60"):
        assert f"ПРАВКА ПО ЗАМЕЧАНИЮ №{n} — ОТМЕЧЕНО «ВНЕСТИ», НЕ ВНЕСЕНА: в «стало» остались заглушки" in head[n], head[n]
        assert "НЕ ПОДТВЕРЖДЕНА ПРОГРАММОЙ" not in head[n]
    assert "МЕСТО ОПРЕДЕЛИТЬ ВРУЧНУЮ" in head["60"] and "ПО РЕШЕНИЮ ЭКСПЕРТА" not in head["60"]
    assert "ОТМЕЧЕНО «ВНЕСТИ»" not in head["6"] and "ВНЕСЕНА" in head["6"]
    assert rep["loose"] == 1


def test_p5d_pdf_items_carry_force_failed(DW):
    a = _ans("27", W, S + " Протяженность – <5920 м>.", force_apply={"6.1": True})
    plan, ix = DW.plan_corrections(_doc(), [a], "6.1")
    it = DW._pdf_items(plan, ix)[0]
    assert it["force_failed"] is True and it["warn"].startswith("отмечено «внести», но в «стало» остались заглушки")
    plan2, ix2 = DW.plan_corrections(_doc(), [_ans("6", W, S)], "6.1")
    assert DW._pdf_items(plan2, ix2)[0]["force_failed"] is False


# ───────────── ревизия R (две независимые проверки v0.59c apply) ─────────────
def test_r_force_merge_only_with_same_marks(tmp_path, monkeypatch):
    """R1 (5_same_answer_first_slower): две галочки одного ответа, ПЕРВАЯ перепроверка дольше второй — флаги, посчитанные
    при одной отметке, не затирают флаги, посчитанные при обеих; на диске обе отметки и флаги по обеим."""
    import app.gui.server as S_
    pp = _srv_project(tmp_path, monkeypatch, [_ans("5", W, S, target_volumes=["6.1", "6.2"])])
    sleep = {"6.1": 0.9, "6.2": 0.2}

    def fake(p, a):
        seen = json.loads(json.dumps(a.get("force_apply")))
        time.sleep(sleep[[k for k in seen][-1]] if seen else 0.1)
        a["_seen_fa"] = seen
        a.pop("flags_stale", None)
    monkeypatch.setattr(S_, "_recheck_answer_flags", fake)
    errs = _run([lambda: S_.set_force_apply("С", "5", "6.1", True), lambda: S_.set_force_apply("С", "5", "6.2", True)])
    assert not errs
    a5 = _saved(pp)["5"]
    assert a5["force_apply"] == {"6.1": True, "6.2": True}
    assert a5["_seen_fa"] == a5["force_apply"] and not a5.get("flags_stale")      # флаги — по обеим отметкам
    # обратный порядок (вторая дольше) — то же
    sleep.update({"6.1": 0.2, "6.2": 0.9})
    S_.set_force_apply("С", "5", "*", False)
    errs = _run([lambda: S_.set_force_apply("С", "5", "6.1", True), lambda: S_.set_force_apply("С", "5", "6.2", True)])
    a5 = _saved(pp)["5"]
    assert not errs and a5["_seen_fa"] == a5["force_apply"] == {"6.1": True, "6.2": True}


def test_r_card_without_recheck_list_matches_write(DW):
    """R2/R8 (card_vs_write_no_recheck_list): ответ без ключа unsupported_entities_shall — карточка ищет сущности тем же
    сторожем (_novel_index) по тексту тома, что и запись: реквизита нет в томе → «____ (уточнить)» и у карточки; реквизит
    есть в томе → заглушек нет ни у карточки, ни у записи."""
    a = _ans("K", W, "Таблица 7.5 пересчитана. " + S + f" Коэффициенты приняты согласно письму Минприроды России {REQ}.",
             force_apply={"6.1": True})
    a.pop("unsupported_entities_shall")
    assert DW.force_shall_placeholders(a) == {"*": ["____ (уточнить)"], "6.1": ["____ (уточнить)"]}
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    assert plan[0].get("force_failed") and "«____ (уточнить)»" in plan[0]["hint"] and REQ in plan[0]["hint"]
    pars = ["1. Общие сведения", LONG, H71, LONG, W, LONG, f"Письмо Минприроды России {REQ}.", "8. Выводы", LONG]
    assert DW.force_shall_placeholders(a, {"6.1": "\n".join(pars)}, "") == {"*": [], "6.1": []}
    plan2, _ = DW.plan_corrections(_doc(pars), [a], "6.1")
    assert plan2[0]["mode"] == "replace" and plan2[0].get("forced") and not plan2[0].get("force_failed")
    # с ключом (перепроверенный ответ) текст тома не нужен — список перепроверки главнее
    b = dict(a, unsupported_entities_shall=[])
    assert DW.force_shall_placeholders(b, {"6.1": ""}) == {"*": [], "6.1": []}


def test_r_card_texts_only_from_warm_cache(tmp_path, monkeypatch):
    import app.gui.server as S_
    import pmoos.pipeline.volumes as V
    a = _ans("K", W, S + f" Основание — письмо {REQ}.", force_apply={"6.1": True})
    a.pop("unsupported_entities_shall")
    pp, srcs = _project(tmp_path, monkeypatch, [a])
    monkeypatch.setattr(V, "_VOL_TEXTS", {})
    assert S_._card_texts("Т") is None                                 # холодный кэш — список ответов не ждёт загрузки томов
    out = S_.api_answers({"project": "Т"}, None)["answers"][0]
    assert out["force_placeholders"]["6.1"] == ["____ (уточнить)"]      # без текста тома — по замечанию/источникам (строже)
    V.volume_texts("Т")                                                 # «Проверить размещение» прогрел кэш
    assert set(S_._card_texts("Т") or {}) == {"6.1"}
    assert S_.api_answers({"project": "Т"}, None)["answers"][0]["force_placeholders"]["6.1"] == ["____ (уточнить)"]


def test_r_reverify_locked_keeps_marks_and_edits(tmp_path, monkeypatch):
    """R4 (гонка_reverify): «Проверить размещение»/«Сформировать» перепроверяли все ответы 40–80 с и писали весь файл — отметка
    «Проверено — внести» (и правка эксперта) за это время затиралась. reverify_answers_locked: перепроверка на копии, слияние
    под замком только ответов, у которых поля эксперта и отметки не менялись."""
    import app.gui.server as S_
    import pmoos.pipeline.block1_answers as B
    import pmoos.pipeline.volumes as V
    pp = _srv_project(tmp_path, monkeypatch, [_ans("11", W, S), _ans("12", W, S), _ans("13", W, S)])
    monkeypatch.setattr(S_, "_recheck_answer_flags", lambda p, a: None)
    monkeypatch.setattr(V, "volume_texts", lambda p: {})
    calls = []

    def slow_reverify(project, answers=None):
        calls.append(answers is not None)
        assert answers is not None                                   # файл сама не пишет
        time.sleep(0.8)
        for a in answers:
            a["was_verified"] = True
            a["review_flags"] = ["ПЕРЕПРОВЕРКА"]
        return {"checked": len(answers), "verified": len(answers)}
    monkeypatch.setattr(V, "reverify_answers", slow_reverify)
    res = {}
    NEW = S + " Правка эксперта."
    errs = _run([lambda: res.update(rv=B.reverify_answers_locked("С")),
                 lambda: S_.set_force_apply("С", "11", "6.1", True),
                 lambda: B.edit_answer("С", "12", {"edit_shall": NEW})], offset=0.2)
    assert not errs and calls == [True]
    sv = _saved(pp)
    assert sv["11"]["force_apply"] == {"6.1": True}                   # отметка не потеряна
    assert sv["12"]["edit_shall"] == NEW and sv["12"]["status"] == "edited"
    assert sv["13"]["was_verified"] and sv["13"]["review_flags"] == ["ПЕРЕПРОВЕРКА"]       # нетронутый ответ — слит
    assert sv["11"].get("review_flags") != ["ПЕРЕПРОВЕРКА"] and sv["12"].get("review_flags") != ["ПЕРЕПРОВЕРКА"]
    assert res["rv"]["merged"] == 1 and res["rv"]["skipped"] == 2 and res["rv"]["verified"] == 3
    # без гонки — все слиты, запись одна
    rv = B.reverify_answers_locked("С")
    assert rv["merged"] == 3 and rv["skipped"] == 0 and all(x["was_verified"] for x in _saved(pp).values())
    src = (ROOT / "app" / "gui" / "server.py").read_text(encoding="utf-8")
    preview = src.split("def api_corr_preview(", 1)[1].split("def api_corr_write(", 1)[0]
    write = src.split("def _corr_write_do(", 1)[1].split("def api_corr_report(", 1)[0]
    assert 'project = body["project"]' in preview and "reverify_answers(project, checked)" in preview
    assert "deepcopy(original)" in preview and "reverify_answers_locked(" not in preview
    assert "reverify_answers_locked(p)" in write
    assert not re.search(r'^\s*(?:rv = )?reverify_answers\((?:p|project|body\["project"\])\)', src, re.M)
    b1 = (ROOT / "pmoos" / "pipeline" / "block1_answers.py").read_text(encoding="utf-8")
    assert "rv = reverify_answers_locked(project)" in b1


def test_r_remaining_norm_in_forced_warn_and_report(tmp_path, monkeypatch):
    """R5. Предупреждение о нормативе обязательно и при раннем выходе.
    С 0.203 для записи нужна сверка именно этой ссылки специалистом."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    NORM = "СП 51.13330.2011"
    a = _ans("N", W, "Таблица 7.5 пересчитана. " + S + f" Расчёт выполнен по {NORM}.", unsupported_entities_shall=[NORM],
             force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e["force_failed"] and not e.get("forced")
    assert "заявление о сделанном" in e["hint"] and NORM in e["hint"] and "реквизит верен" in e["hint"]
    # контроль — без заявления тот же текст идёт обычным путём: та же причина, один раз
    a2 = _ans("N2", W, S + f" Расчёт выполнен по {NORM}.", unsupported_entities_shall=[NORM], force_apply={"6.1": True})
    plan2, _ = DW.plan_corrections(_doc(), [a2], "6.1")
    assert plan2[0]["force_failed"] and plan2[0]["hint"].count(NORM) == 1
    for row in (a, a2):
        row["confirmed_requisites"] = DW.req_keys(row["edit_shall"], NORM)
        checked, _ = DW.plan_corrections(_doc(), [row], "6.1")
        e = checked[0]
        assert e["mode"] == "replace" and e["forced"] and not e.get("force_failed")
        assert e["forced_warn"].count(NORM) == 1 and "подтверждённые экспертом" in e["forced_warn"]
        if row is a:
            assert "заявление о сделанном" in e["forced_warn"]
    pp, srcs = _project(tmp_path, monkeypatch, [a])
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    row = DW.last_report("Т")["volumes"][0]["rows"][0]
    assert not failed and row["forced"] and NORM in row["status"] + row["note"]
    assert "подтверждённые экспертом" in row["note"]
    # prepare_force_shall отдаёт remaining отдельно от обезвреженных
    p = DW.prepare_force_shall(S + f" Расчёт выполнен по {NORM}." + TAIL, W, [NORM, REQ, ORG], [])
    assert p["remaining"] == p["blocked"] == [NORM] and p["defused"] == [REQ, ORG]


def test_r_meta_anchor_section_number_with_dot(tmp_path, monkeypatch):
    """R6 (b_meta_anchor, унаследовано от 055cce6): «В раздел 7.1 добавить …» — служебный текст, как «В раздел 7 добавить …»:
    обычный путь — вручную, в тело тома не идёт; по отметке — отказ «служебный текст»; карточка показывает фрагмент."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    rx = DW._META_RX
    assert rx.search("В раздел 7.1 добавить сведения.") and rx.search("В раздел 7.1.3 добавить сведения о ставках.")
    assert rx.search("В раздел 7 добавить сведения.") and rx.search(S + "\nВ раздел 7.1 добавить сведения.")
    assert not rx.search("В раздел 7 внесены сведения. Другое предложение добавить")
    for num in ("7", "7.1"):
        shall = S + f"\nВ раздел {num} добавить сведения о ставках платы за размещение отходов."
        a = _ans("B" + num, W, shall)
        plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
        assert plan[0]["mode"] == "manual" and f"В раздел {num} добавить" in plan[0]["hint"], plan[0]["hint"]
        pp, srcs = _project(tmp_path / num, monkeypatch, [a], name="Т" + num)
        outs, failed = DW.write_corrected_volumes("Т" + num, srcs)
        assert "добавить сведения" not in _body(outs[0]) and W in _body(outs[0])
        assert DW.last_report("Т" + num)["volumes"][0]["rows"][0]["status"] == "вручную"
        af = dict(a, force_apply={"6.1": True})
        assert any("добавить" in x for x in DW.force_shall_placeholders(af)["6.1"])
        planf, _ = DW.plan_corrections(_doc(), [af], "6.1")
        assert planf[0].get("force_failed") and DW.FORCE_META_KIND in planf[0]["hint"]


def test_r_unnamed_volume_rule_same_as_volumes(DW):
    """R7 (unnamed_volume_rule): том без номера — одно правило у плана (force_for) и у подстановок (volumes._force_fn):
    «*» или отметки у всех томов-адресатов верхнего «стало»; одиночная отметка при нескольких адресатах — нет."""
    from pmoos.pipeline.volumes import _force_fn, filled_unreviewed
    cases = [{"force_apply": {"6.1": True}, "target_volumes": ["6.1"]},
             {"force_apply": {"6.1": True}, "target_volumes": ["6.1", "6.2"]},
             {"force_apply": {"6.1": True, "6.2": True}, "target_volumes": ["6.1", "6.2"]},
             {"force_apply": {"6.1": True}},
             {"force_apply": {"*": True}}, {"force_apply": {}}, {"force_apply": True}]
    for a in cases:
        a = dict(a, edit_shall=S.replace("2025", "<год>"))
        assert DW.force_for(a, "") == _force_fn(a)(""), a
    a = dict(cases[0], edit_shall=S, filled_values=FILLED)
    assert DW.force_for(a, "") and filled_unreviewed(a) == []        # карточка и план согласны: проверено отметкой
    assert not DW.force_for(dict(cases[1], edit_shall=S), "")
