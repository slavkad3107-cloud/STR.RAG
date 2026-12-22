# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — круг 7: сбой защитной проверки = «проверка не выполнена», а не «чисто».

Перепроверка оборачивала защитные проверки ответа в «except Exception: pass» («проверка вторична»): упала проверка на
необычном тексте — список пометок ответа оставался прежним (у ни разу не проверенного — пустым), и план мог дать замену с
непроверенным текстом. Теперь:
  1) сбой проверки при перепроверке → поле ответа checks_failed (названия несделанных проверок), строка в консоль с началом
     «[сбой проверки]», остальные ответы обрабатываются; следующая успешная перепроверка поле снимает;
  2) ответ с пометкой — в плане только вручную, во всех томах, и по отметке «Проверено — внести»; «Принять все» его не
     принимает; пометка — в пометках проверки (карточка, список), в сдаточных; в тело тома не попадает;
  3) сбой сторожа на пути плана, записи по отметке и предупреждения у галочки — отказ внести эту правку с причиной
     (никогда не замена), остальные правки пишутся; карточка говорит «не удалось проверить»;
  4) генерация раздела: сбой сторожа — пометка подраздела; получение ответа: сбой первичного детектора — пометка ответа.
В каждом тесте защитная проверка подменяется на падающую."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
W2 = "Вывоз отходов выполняется по графику, согласованному с заказчиком работ на период строительства объекта."
S1 = "Отходы IV класса опасности передаются лицензированной организации по договору на оказание услуг (особый случай)."
S2 = "Вывоз отходов выполняется еженедельно по графику, согласованному с заказчиком работ на период строительства."
ORG_S = "Вывоз отходов выполняет ООО «ЭкоТранс-Сервис» по графику, согласованному с заказчиком работ на период строительства."
PRJ = "В63р7"
BOOM = "особый случай"                       # по этим словам в тексте подменённая проверка падает (ответ №1)


def _doc():
    from docx import Document
    d = Document()
    for t in ("1. Общие сведения", LONG, "5.3. Обращение с отходами", LONG, W, LONG, "5.4. Вывоз отходов", LONG, W2, LONG):
        d.add_paragraph(t)
    return d


def _ans(number="1", shall=S1, was=W, **kw):
    a = {"number": number, "status": "accepted", "remark": "Указать порядок обращения с отходами.",
         "edit_location": "Том 6.1, п. 5.3" if was == W else "Том 6.1, п. 5.4", "edit_was": was, "edit_shall": shall,
         "target_volumes": ["6.1"], "sources": [], "attachments": [], "was_verified": True,
         "answer": "Порядок обращения с отходами уточнён."}
    a.update(kw)
    return a


def _project(answers):
    """Маленький проект в каталоге данных теста (PMOOS_DATA_DIR ставит conftest — здесь он не трогается)."""
    from pmoos.paths import project_paths
    pp = project_paths(PRJ)
    src = pp["root"] / "corr_sources" / "Раздел ПД №6_ООС_том 6.1.docx"
    src.parent.mkdir(parents=True, exist_ok=True)
    _doc().save(str(src))
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp, src


def _cur(pp, i=0):
    return json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][i]


def _write(src):
    from docx import Document
    from pmoos.output import docx_writer as DW
    outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
    rows = {str(r["number"]): r for r in DW.last_report(PRJ)["volumes"][0]["rows"]}
    return rows, "\n".join(p.text for p in Document(str(outs[0])).paragraphs)


def _boom(*_a, **_k):
    raise RuntimeError("подменённая проверка упала")


def _boom_on_text(orig):
    """Проверка падает, только если в её тексте стоят слова BOOM (ответ №1); иначе работает как раньше."""
    def f(text, *a, **k):
        if BOOM in str(text):
            raise RuntimeError("подменённая проверка упала")
        return orig(text, *a, **k)
    return f


def _boom_on_first(orig):
    """Проверка, получающая ответ целиком, падает на ответе №1."""
    def f(*a, **k):
        if any(isinstance(x, dict) and str(x.get("number")) == "1" for x in a):
            raise RuntimeError("подменённая проверка упала")
        return orig(*a, **k)
    return f


def _patches():
    """(название проверки, что подменить) — каждая защитная проверка перепроверки."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    from pmoos.pipeline import volumes as V
    from pmoos import table_refs
    return [
        (V.CHECK_ENTITIES, [(DW, "_novel_entities", _boom_on_text(DW._novel_entities))]),
        (V.CHECK_NUMBERS, [(V, "unsupported_numbers", _boom_on_text(V.unsupported_numbers))]),
        (V.CHECK_PK, [(V, "foreign_pk_flags", _boom_on_first(V.foreign_pk_flags))]),
        (V.CHECK_SAME, [(V, "_already_in_volume", _boom_on_text(V._already_in_volume))]),
        (V.CHECK_SAME, [(DW, "_same_text", lambda a, b, _o=DW._same_text: _boom() if BOOM in str(a) + str(b) else _o(a, b))]),
        (V.CHECK_WAS_PAGE, [(V, "_fix_was_src_page", lambda p, a, _o=V._fix_was_src_page: _boom() if str(a.get("number")) == "1" else _o(p, a))]),
        (V.CHECK_LOCATION, [(V, "location_check", _boom_on_first(V.location_check))]),
        (V.CHECK_LOCATION, [(V, "location_struct_check", lambda p, a, _o=V.location_struct_check: _boom() if str(a.get("number")) == "1" else _o(p, a))]),
        (V.CHECK_FVOL, [(V, "foreign_volume_split", _boom_on_first(V.foreign_volume_split))]),
        # при слиянии веток (часть A): ссылки ответа на страницы томов — та же обработка сбоя
        (V.CHECK_PAGE_REFS, [(V, "page_refs_unconfirmed", lambda p, a, _o=V.page_refs_unconfirmed: _boom() if str(a.get("number")) == "1" else _o(p, a))]),
        (V.CHECK_TABLE_REFS, [(table_refs, "refresh_table_checks", _boom_on_first(table_refs.refresh_table_checks))]),
        (V.CHECK_T13, [(V, "_reflag_t13", lambda p, a, *r, _o=V._reflag_t13: _boom() if str(a.get("number")) == "1" else _o(p, a, *r))]),
        (V.CHECK_READY, [(B, "recheck_overclaim", _boom_on_first(B.recheck_overclaim))]),
        (V.CHECK_CATEGORY, [(B, "recheck_category", _boom_on_first(B.recheck_category))]),
    ]


N_PATCHES = 14


@pytest.mark.parametrize("k", range(N_PATCHES))
def test_k7_failed_check_marks_answer_and_blocks_it(k, monkeypatch, capsys):
    """Каждая защитная проверка перепроверки подменена на падающую (на ответе №1): ответ помечен, запись о сбое — в
    консоли, ответ №2 проверен как обычно; план — вручную, по отметке «внести» — отказ с причиной, в теле тома текста
    нет; пометка в пометках проверки и в строке сдаточных; после успешной перепроверки пометка снята и правка вносится."""
    from app.gui import server as SV
    from pmoos.output import answers_table as AT
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    from pmoos.pipeline import volumes as V
    name, subst = _patches()[k]
    pp, src = _project([_ans("1", S1, W), _ans("2", ORG_S, W2)])
    with monkeypatch.context() as m:
        for mod, attr, fn in subst:
            m.setattr(mod, attr, fn)
        B.reverify_answers_locked(PRJ)
        out = capsys.readouterr().out
        a1, a2 = _cur(pp, 0), _cur(pp, 1)
        assert a1.get("checks_failed") == [name], (name, a1.get("checks_failed"))
        assert "checks_failed" not in a2, a2.get("checks_failed")
        # остальные ответы обработаны: у №2 сторож назвал выдуманную организацию
        assert "ООО «ЭкоТранс-Сервис»" in (a2.get("unsupported_entities_shall") or []), a2.get("unsupported_entities_shall")
        log = [ln for ln in out.splitlines() if ln.startswith(V.CHECK_FAIL_PREFIX)]
        assert any("№1" in ln and f"«{name}»" in ln and "RuntimeError: подменённая проверка упала" in ln for ln in log), out[-800:]
        assert not any("№2" in ln for ln in log), log
    hint = V.checks_failed_hint([name])
    assert hint == (f"проверка «{name}» не выполнена из-за сбоя программы — запустите перепроверку ещё раз; если повторится "
                    "— см. Журнал")
    # план: вручную; по отметке «Проверено — внести» — отказ с той же причиной
    row = DW.plan_corrections(_doc(), [a1], "6.1")[0][0]
    assert row["mode"] == "manual" and row["hint"] == hint and row["checks_failed"] == [name], row
    row = DW.plan_corrections(_doc(), [dict(a1, force_apply={"6.1": True})], "6.1")[0][0]
    assert row["mode"] == "manual" and row.get("force_failed") and \
        row["hint"] == f"отмечено «внести», но правка не проверена: {hint}", row["hint"]
    # запись тома настоящим порядком: с отметкой — отказ, текста правки в теле нет; правка №2 своим порядком
    SV.set_force_apply(PRJ, "1", "6.1", True, recheck=False)
    rows, body = _write(src)
    assert rows["1"]["mode"] == "manual" and S1 not in body and W in body and hint in rows["1"]["note"], rows["1"]
    assert "сбоя программы" not in body and "checks_failed" not in body
    # пометки проверки (карточка, бейдж списка, «Принять все») и строка сдаточных
    flags = AT.review_flags(_cur(pp, 0), any_status=True)
    assert f"проверка не выполнена (сбой программы): {name}" in flags, flags
    assert AT.check_fail_notes(_cur(pp, 0)) == ["⚠ ПРОВЕРКА НЕ ВЫПОЛНЕНА: " + hint + "; до этого правка в том вносится только вручную"]
    assert AT.check_fail_notes(_cur(pp, 1)) == [] and SV._checks_failed_note(_cur(pp, 0)) == hint
    # следующая успешная перепроверка снимает пометку — и правка по отметке вносится
    B.reverify_answers_locked(PRJ)
    a1 = _cur(pp, 0)
    assert "checks_failed" not in a1 and not any("проверка не выполнена" in f for f in AT.review_flags(a1, any_status=True))
    rows, body = _write(src)
    assert rows["1"]["mode"] == "replace" and S1 in body, rows["1"]


def test_k7_patch_list_is_complete():
    from pmoos.pipeline import volumes as V
    names = {n for n, _s in _patches()}
    assert len(_patches()) == N_PATCHES and names == set(V.REVERIFY_CHECKS), names ^ set(V.REVERIFY_CHECKS)


def test_k7_bulk_accept_keeps_unchecked_answer(monkeypatch):
    """«Принять все» не принимает ответ, проверка которого не выполнена; поштучно эксперт принять может."""
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    ans = "Замечание принято. Текст пункта тома 6.1 изложить в редакции, приведённой в правке."
    # У обеих записей есть опора, иначе пакет остановит уже проверка источников.
    pp, _src = _project([
        _ans(n, shall, was, status="proposed", answer=ans,
             sources=[{"file": "Раздел ПД №6_ООС_том 6.1.docx", "loc": loc, "snippet": was}])
        for n, shall, was, loc in [("1", S1, W, "п. 5.3"), ("2", S2, W2, "п. 5.4")]
    ])
    with monkeypatch.context() as m:
        m.setattr(DW, "_novel_entities", _boom_on_text(DW._novel_entities))
        B.reverify_answers_locked(PRJ)
    r = SV.api_decide({}, {"project": PRJ, "numbers": ["1", "2"], "status": "accepted", "bulk": True})
    assert r["kept"] == ["1"] and r["count"] == 1, r
    assert _cur(pp, 0)["status"] == "proposed" and _cur(pp, 1)["status"] == "accepted"


def test_k7_setup_failure_marks_every_answer(monkeypatch, capsys):
    """Сбой подготовки, без которой проверка не идёт (паспорт пусковых комплексов, список томов ООС), — название проверки
    получает каждый ответ; после исправления пометки уходят."""
    from pmoos.pipeline import volumes as V
    texts = {"6.1": "\n".join([LONG, W, LONG, W2, LONG])}
    answers = [_ans("1", S1, W), _ans("2", S2, W2)]
    with monkeypatch.context() as m:
        m.setattr(V, "passport", _boom)
        V._reflag(PRJ, answers, texts)
    assert all(a["checks_failed"] == [V.CHECK_PK] for a in answers), [a.get("checks_failed") for a in answers]
    out = capsys.readouterr().out
    assert f"{V.CHECK_FAIL_PREFIX} перепроверка, ответ №все: проверка «{V.CHECK_PK}» не выполнена — RuntimeError" in out, out[-400:]
    V._reflag(PRJ, answers, texts)
    assert all("checks_failed" not in a for a in answers)
    with monkeypatch.context() as m:
        m.setattr(V, "oos_volumes", _boom)
        V._reflag(PRJ, answers, texts)
    assert all(set(a["checks_failed"]) == {V.CHECK_NUMBERS, V.CHECK_ENTITIES} for a in answers), [a.get("checks_failed") for a in answers]
    V._reflag(PRJ, answers, texts)
    assert all("checks_failed" not in a for a in answers)


def test_k7_field_units_and_old_answers():
    """Поле checks_failed: старый ответ без поля — как раньше; названия проверок перепроверки ставятся и снимаются ею,
    чужие (сбой при получении ответа) остаются; причина — по-русски, для одной и нескольких проверок."""
    from pmoos.output import answers_table as AT
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import volumes as V
    old = _ans("1", S1, W)
    assert V.checks_failed(old) == [] and V.checks_failed(None) == [] and V.checks_failed({"checks_failed": "строка"}) == []
    assert V.checks_failed_hint([]) == "" and AT.check_fail_notes(old) == []
    assert DW.plan_corrections(_doc(), [old], "6.1")[0][0]["mode"] == "replace"          # обычный ответ — как раньше
    a = {"checks_failed": [V.CHECK_PRIMARY, V.CHECK_NUMBERS]}
    assert V._set_checks_failed(a, [V.CHECK_ENTITIES]) == 1 and a["checks_failed"] == [V.CHECK_PRIMARY, V.CHECK_ENTITIES]
    assert V._set_checks_failed(a, [V.CHECK_ENTITIES]) == 0
    assert V._set_checks_failed(a, []) == 1 and a["checks_failed"] == [V.CHECK_PRIMARY]   # чужая проверка остаётся
    b = {"checks_failed": [V.CHECK_NUMBERS]}
    assert V._set_checks_failed(b, []) == 1 and "checks_failed" not in b and V._set_checks_failed(b, []) == 0
    two = V.checks_failed_hint([V.CHECK_NUMBERS, V.CHECK_ENTITIES, V.CHECK_NUMBERS])
    assert two == ("проверки «числа «стало»», «реквизиты и ссылки» не выполнены из-за сбоя программы — запустите перепроверку "
                   "ещё раз; если повторится — см. Журнал")
    assert V.checks_failed_hint([V.CHECK_PRIMARY]).endswith("из-за сбоя программы — переспросите это замечание; если "
                                                           "повторится — см. Журнал")
    assert "запустите перепроверку ещё раз (а проверку при получении ответа повторит переспрос замечания)" in \
        V.checks_failed_hint([V.CHECK_PRIMARY, V.CHECK_NUMBERS])
    # ответ с чужой пометкой (сбой при получении ответа) — тоже только вручную
    row = DW.plan_corrections(_doc(), [dict(old, checks_failed=[V.CHECK_PRIMARY])], "6.1")[0][0]
    assert row["mode"] == "manual" and "переспросите это замечание" in row["hint"], row
    # ответ без текста правки пометку в план не тянет (писать нечего), но в пометках проверки она есть
    row = DW.plan_corrections(_doc(), [dict(old, edit_shall="", checks_failed=[V.CHECK_NUMBERS])], "6.1")[0][0]
    assert row["mode"] == "skip"
    assert any("проверка не выполнена" in f for f in AT.review_flags(dict(old, checks_failed=[V.CHECK_NUMBERS]), any_status=True))


# ───────────── путь плана и записи ─────────────
def test_k7_guard_crash_in_plan_refuses_only_that_row(monkeypatch, capsys):
    """Ответ без списка перепроверки: сторож ищет сущности сам, по индексу тома (_novel_index). Он упал на ответе №1 —
    эта правка вручную с причиной, правка №2 вносится; с отметкой «внести» — отказ, не замена."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import volumes as V
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    why = ("проверка «правка перед записью в том» не выполнена из-за сбоя программы — запустите запись томов ещё раз; "
           "если повторится — см. Журнал")
    with monkeypatch.context() as m:
        m.setattr(DW, "_novel_entities", _boom_on_text(DW._novel_entities))
        plan = DW.plan_corrections(_doc(), [_ans("1", S1, W), _ans("2", S2, W2)], "6.1")[0]
        assert [r["mode"] for r in plan] == ["manual", "replace"] and plan[0]["hint"] == why, [(r["mode"], r.get("hint")) for r in plan]
        assert plan[0]["checks_failed"] == [V.CHECK_WRITE] and plan[0]["suspect"]
        forced = DW.plan_corrections(_doc(), [_ans("1", S1, W, force_apply={"6.1": True}), _ans("2", S2, W2)], "6.1")[0]
        assert [r["mode"] for r in forced] == ["manual", "replace"] and forced[0].get("force_failed"), forced[0]
        assert forced[0]["hint"].startswith(f"отмечено «внести», но правка не проверена: {why}"), forced[0]["hint"]
    out = capsys.readouterr().out
    assert f"{V.CHECK_FAIL_PREFIX} план правок, ответ №1: проверка «{V.CHECK_WRITE}» не выполнена — RuntimeError" in out, out[-500:]
    assert DW.plan_corrections(_doc(), [_ans("1", S1, W)], "6.1")[0][0]["mode"] == "replace"       # без сбоя — как раньше


@pytest.mark.parametrize("what", ["_novel_index", "prepare_force_shall", "_force_struct"])
def test_k7_crash_while_forcing_is_a_refusal(what, monkeypatch, capsys):
    """Запись по отметке «Проверено — внести»: сбой сторожа, подготовки «стало» или структурной защиты на одной строке —
    отказ с причиной (раньше строка оставалась ручной с прежней причиной, сбой — только в консоли), остальные пишутся."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import volumes as V
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    # №1 уходит вручную обычным путём (организация без источника), эксперт отметил «внести»; №2 — обычная замена
    a1 = _ans("1", S1.replace("лицензированной организации", "ООО «ЭкоТранс-Сервис»"), W, force_apply={"6.1": True})
    if what != "_novel_index":
        a1["unsupported_entities_shall"] = ["ООО «ЭкоТранс-Сервис»"]
        a1["confirmed_requisites"] = ["ооо экотранс сервис"]
    orig = getattr(DW, what)
    calls = []

    def crash(*a, **k):
        mine = any(BOOM in str(x) for x in a) or any(isinstance(x, dict) and str(x.get("number")) == "1" for x in a)
        calls.append(mine)
        if not mine or (what == "_novel_index" and sum(calls) == 1):
            return orig(*a, **k)                      # правка №2; первый вызов для №1 — обычный путь плана (вручную)
        raise RuntimeError("подменённая проверка упала")
    monkeypatch.setattr(DW, what, crash)
    plan = DW.plan_corrections(_doc(), [a1, _ans("2", S2, W2)], "6.1")[0]
    r1, r2 = plan
    assert r1["mode"] == "manual" and r1.get("force_failed") and not r1.get("forced") and r2["mode"] == "replace", (r1["mode"], r1.get("hint"))
    assert r1["hint"].startswith("отмечено «внести», но правка не проверена: проверка «правка перед записью в том» не "
                                 "выполнена из-за сбоя программы — запустите запись томов ещё раз; если повторится — см. Журнал"), r1["hint"]
    out = capsys.readouterr().out
    assert f"{V.CHECK_FAIL_PREFIX} запись по отметке «внести», ответ №1: проверка «{V.CHECK_WRITE}» не выполнена" in out, out[-500:]


def test_k7_real_write_guard_crash_writes_other_edits(monkeypatch):
    """Настоящим порядком, ответы без перепроверки: сторож упал на правке №1 — том записан, правка №2 внесена, №1 —
    вручную с причиной; текста №1 и слов о сбое в теле тома нет."""
    from pmoos.output import docx_writer as DW
    pp, src = _project([_ans("1", S1, W), _ans("2", S2, W2)])
    monkeypatch.setattr(DW, "_novel_entities", _boom_on_text(DW._novel_entities))
    rows, body = _write(src)
    assert rows["1"]["mode"] == "manual" and rows["2"]["mode"] == "replace", rows
    assert "не выполнена из-за сбоя программы — запустите запись томов ещё раз" in rows["1"]["note"], rows["1"]["note"]
    assert S2 in body and S1 not in body and W in body and "сбоя программы" not in body


# ───────────── предупреждение у галочки ─────────────
def test_k7_card_warning_says_not_checked(monkeypatch, capsys, tmp_path):
    """Расчёт предупреждения у галочки упал (подготовка «стало» или сторож) — карточка не молчит: под ключом «!» причина
    «не удалось проверить»; сервер отдаёт её и когда упал расчёт целиком; строки карточки — функции index.html в node."""
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import volumes as V
    a = _ans("1", S1.replace("лицензированной организации", "ООО «ЭкоТранс-Сервис»"), W, unsupported_entities_shall=["ООО «ЭкоТранс-Сервис»"])
    ok = DW.force_shall_placeholders(a)
    assert ok == {"*": ["____ (уточнить)"], "6.1": ["____ (уточнить)"]}                 # без сбоя ключа «!» нет
    why = ("проверка «правка перед записью в том» не выполнена из-за сбоя программы — по отметке «Проверено — внести» "
           "правка не внесётся; запустите перепроверку ещё раз; если повторится — см. Журнал")
    with monkeypatch.context() as m:
        m.setattr(DW, "prepare_force_shall", _boom)
        ph = DW.force_shall_placeholders(a)
        assert ph["!"] == [why] and ph["6.1"] == ph["*"] == [], ph
        assert DW.force_shall_blocked(a) == {}           # записей с меткой у ответа нет — считать нечего, сбоя нет
        lab = "№ 5 от 01.02.2025 (номер есть в источниках, но у другого органа: министерство)"
        assert DW.force_shall_blocked(dict(a, unsupported_entities_shall=[lab]))["!"] == [why]
        assert SV._force_placeholders(a, "")["!"] == [why]
    with monkeypatch.context() as m:
        m.setattr(DW, "_novel_entities", _boom)
        b = {k: v for k, v in a.items() if k != "unsupported_entities_shall"}             # сущности ищет сам сторож
        assert DW.force_shall_placeholders(b)["!"] == [why]
    with monkeypatch.context() as m:                                                     # упал расчёт целиком
        m.setattr(DW, "force_shall_placeholders", _boom)
        m.setattr(DW, "force_shall_blocked", _boom)
        assert SV._force_placeholders(a, "") == {"!": [why]} == SV._force_blocked(a, "")
    out = capsys.readouterr().out
    assert f"{V.CHECK_FAIL_PREFIX} карточка ответа, ответ №1: проверка «{V.CHECK_WRITE}» не выполнена — RuntimeError" in out
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    html = (Path(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    assert "${checkFailNote(a)}" in html and "a.checks_failed_note ?" in html
    esc = re.search(r"^const esc = .*?;\n", html, re.S | re.M).group(0)
    fn = "".join(re.search(r"^function " + n + r"\(.*?^}\n", html, re.S | re.M).group(0)
                 for n in ("checkFailNote", "phRx", "shallPlaceholders", "placeholderWarn", "forceShall", "forceVolumes", "forceOn",
                           "forcePlaceholders", "forceBox"))
    note = V.checks_failed_hint([V.CHECK_ENTITIES])
    f = tmp_path / "t.js"
    f.write_text(esc + fn + "const D = " + json.dumps({"note": note, "why": why}, ensure_ascii=False) + """;
const base = {number: "1", status: "accepted", edit_shall: "Текст правки.", target_volumes: ["6.1"], volume_edits: {}, force_apply: {}};
const box = x => forceBox(Object.assign({}, base, x));
console.log(JSON.stringify({
  none: checkFailNote({}), plain: box({force_placeholders: {"*": [], "6.1": []}, force_blocked: {}}),
  card: checkFailNote({checks_failed_note: D.note}), box: box({checks_failed_note: D.note}),
  view: box({force_placeholders: {"!": [D.why], "*": [], "6.1": []}, force_blocked: {"!": [D.why]}}),
  view2: box({force_placeholders: {"*": [], "6.1": []}, force_blocked: {"!": [D.why]}}),
  esc: checkFailNote({checks_failed_note: "<b>x</b>"})}));
""", encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    o = json.loads(r.stdout)
    assert o["none"] == "" and "сбоя программы" not in o["plain"] and "не удалось проверить" not in o["plain"]
    assert "⚠ Проверка не выполнена: " + note + ". До этого правка в том вносится только вручную" in o["card"], o["card"]
    assert "по отметке правка не внесётся, только вручную (запустите перепроверку ещё раз)" in o["box"], o["box"]
    for k in ("view", "view2"):
        assert "⚠ не удалось проверить «стало» перед записью: " + why in o[k] and o[k].count("не удалось проверить") == 1, o[k]
    assert "<b>" not in o["esc"] and "&lt;b&gt;" in o["esc"]


# ───────────── генерация раздела и получение ответа ─────────────
def test_k7_section_generation_marks_subsection(monkeypatch, capsys):
    """Сторож генерации упал на одной строке подраздела — остальные строки проверены, подраздел помечен «реквизиты не
    проверены из-за сбоя программы» (раньше — только строка в консоли); сторож не загрузился — тоже пометка."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import section_gen as SG
    from pmoos.pipeline import volumes as V
    ctx = "Отходы передаются специализированной организации по договору. " * 3
    text = "\n".join(["Вывоз отходов выполняет «ЭкоТех» по графику.", "Отходы принимает ООО «Особый случай» (особый случай).",
                      "Отходы вывозятся на полигон «Красный Бор»."])
    clean = SG.mark_unsupported_requisites(text, ctx)
    assert clean.count("◈ ПРОВЕРИТЬ: реквизит") == 3 and SG._B10_FAILED not in clean
    with monkeypatch.context() as m:
        m.setattr(DW, "_novel_entities", _boom_on_text(DW._novel_entities))
        out = SG.mark_unsupported_requisites(text, ctx)
        lines = out.split("\n")
        assert lines[-1] == SG._B10_FAILED and out.count(SG._B10_FAILED) == 1, out
        assert "◈ ПРОВЕРИТЬ: реквизит" in lines[0] and "◈" not in lines[1] and "◈ ПРОВЕРИТЬ: реквизит" in lines[2], out
        assert SG.mark_unsupported_requisites(out, ctx).count(SG._B10_FAILED) == 1        # повторная разметка пометку не множит
    with monkeypatch.context() as m:
        m.setattr(SG, "_b10_pool", _boom)
        out = SG.mark_unsupported_requisites(text, ctx)
        assert out == text + "\n" + SG._B10_FAILED and SG.mark_unsupported_requisites(out, ctx) == out
    log = capsys.readouterr().out
    assert f"{V.CHECK_FAIL_PREFIX} генерация раздела, ответ №—: проверка «{V.CHECK_ENTITIES}» не выполнена — RuntimeError" in log, log[-400:]
    assert "реквизиты подраздела не проверены из-за сбоя программы — сформируйте подраздел ещё раз; если повторится — см. Журнал" in SG._B10_FAILED


def test_k7_answer_generation_marks_answer(monkeypatch, capsys):
    """Получение ответа (_answer_pack со стабами поиска и ИИ): первичный детектор реквизитов упал на одном ответе —
    ответ помечен, остальные ответы пачки получены (раньше сбой ронял всю пачку); перепроверка эту пометку не снимает
    (детектор идёт только при получении ответа), план такого ответа — вручную."""
    from pmoos.config import load_config
    from pmoos.ingest.remarks import Remark
    from pmoos.output import docx_writer as DW
    from pmoos.paths import project_paths
    from pmoos.pipeline import block1_answers as B
    from pmoos.pipeline import volumes as V
    from pmoos.projects import register_project
    register_project(PRJ)
    pp = project_paths(PRJ)
    pp["index_state"].write_text(json.dumps({"files": {"Раздел ПД №6_ООС_том 6.1.pdf": {"section": "OOS"}}}, ensure_ascii=False), encoding="utf-8")

    class _Retr:
        def __init__(self, cfg, **kw): pass
        def batch_search(self, project, queries, **kw):
            return [[{"id": "f#1", "text": W + " " + W2, "payload": {"file": "Раздел ПД №6_ООС_том 6.1.pdf", "loc": "стр. 17", "section": "OOS"}}]
                    for _ in queries]
        def close(self): pass

    def _batch_chat(cfg, jobs, **kw):
        res = []
        for i, _j in enumerate(jobs):
            first = i == 0
            res.append({"ok": True, "result": {
                "answer": "Порядок уточнён (особый случай)." if first else "Порядок вывоза уточнён.",
                "correction": "", "edit_location": "Том 6.1, п. 5.3" if first else "Том 6.1, п. 5.4",
                "edit_was": W if first else W2, "edit_shall": S1 if first else S2, "attachments": [], "used_sources": [1],
                "confidence": "high", "missing_data": "", "volume_edits": {}}})
        return res
    monkeypatch.setattr(B, "HybridRetriever", _Retr)
    monkeypatch.setattr(B, "batch_chat", _batch_chat)
    monkeypatch.setattr(B, "downstream", lambda project, codes: {"changed": [], "affected": []})
    monkeypatch.setattr(B, "explain_cascade", lambda *a, **k: "")
    cfg = load_config()
    cfg.set("ai.json_repair_retry", False)
    remarks = [Remark(number="1", text="Уточнить порядок обращения с отходами. Том 6.1, п. 5.3."),
               Remark(number="2", text="Уточнить порядок вывоза отходов. Том 6.1, п. 5.4.")]
    with monkeypatch.context() as m:
        m.setattr(V, "unsupported_requisites", _boom_on_text(V.unsupported_requisites))
        answers = B._answer_pack(PRJ, cfg, "линейный", remarks, [], None)
    assert len(answers) == 2 and answers[0]["checks_failed"] == [V.CHECK_PRIMARY] and "checks_failed" not in answers[1], \
        [a.get("checks_failed") for a in answers]
    log = capsys.readouterr().out
    assert f"{V.CHECK_FAIL_PREFIX} получение ответа, ответ №1: проверка «{V.CHECK_PRIMARY}» не выполнена — RuntimeError" in log, log[-400:]
    # перепроверка свои проверки считает заново, а эту — оставляет; план — вручную с советом переспросить
    assert V._set_checks_failed(answers[0], []) == 0 and answers[0]["checks_failed"] == [V.CHECK_PRIMARY]
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    row = DW.plan_corrections(_doc(), [dict(answers[0], status="accepted", edit_was=W, edit_shall=S1)], "6.1")[0][0]
    assert row["mode"] == "manual" and "переспросите это замечание" in row["hint"], row
    # без сбоя поле не появляется
    answers = B._answer_pack(PRJ, cfg, "линейный", remarks, [], None)
    assert all("checks_failed" not in a for a in answers)
