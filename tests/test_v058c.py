# -*- coding: utf-8 -*-
"""v0.58, Т13в (финальная проверка Т13: «безопасный черновик» с оговорками) — пять доработок.

п.1 у ручной строки — ВСЕ причины (№5: одно «стало» на тома разных ПК, чужой ПК, заголовок и дубль; 6.1 №16 —
косметика), «Куда» — по своему тому, причина без повторов; п.2 «противоречит правке №N» / «та же тема в правке №N» из
корректировки — и в «Ответах» (статус перечня, если он относится к текущим ответам); п.3 противоречие свойства с одним
значением (категория земель, ВРИ) у любых правок тома, дубль ПРЕДЛОЖЕНИЯ в том же пункте; п.4 числа внутри шифров, имён
файлов и формул не помечаются; п.5 подсказки «данные есть в источниках ответа» — только из названного источника и по
подписи самого числа, причина «в «стало» только ссылка» — только у ссылки."""
import json
import os
import time
from pathlib import Path

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "


def _doc(pars):
    from docx import Document
    d = Document()
    for t in pars:
        d.add_paragraph(t)
    return d


def _ans(n, was, shall, **kw):
    a = {"number": n, "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [],
         "remark": "х", "edit_location": "Том 6.1", "unsupported_entities_shall": []}
    a.update(kw)
    return a


def _project(tmp_path, monkeypatch, name, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths(name)
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


def _no_project(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


# ───────────── п.1: все причины ручной строки ─────────────
PK_LIST = ("Проектная документация разработана с выделением пусковых комплексов: I пусковой комплекс – ПК 0+00 – "
           "ПК 73+00; II пусковой комплекс - ПК73+00 – ПК 136+50; III пусковой комплекс – ПК 136+50 – ПК170+47,06.")
REC2 = ("Сразу после окончания реконструкции автомобильной дороги (II пусковой комплекс - ПК73+00 – ПК 136+50) проектом "
        "предусмотрен комплекс рекультивационных мероприятий по восстановлению нарушенных земель.")
REC1 = REC2.replace("II пусковой комплекс - ПК73+00 – ПК 136+50", "I пусковой комплекс – ПК 0+00 – ПК 73+00")
CRIT = ("Отнесение водного объекта к водным объектам рыбохозяйственного значения осуществляется при наличии одного из "
        "критериев: место обитания, размножения, зимовки, нагула водных биологических ресурсов.")
NXT = ("В целях предотвращения деградации и гибели объектов животного и растительного мира предлагается комплекс "
       "основных мероприятий:")
H67 = "6.7. Мероприятия по охране объектов растительного и животного мира"


def _doc_5(rec):
    return _doc(["1. Общие сведения", LONG, PK_LIST, LONG, LONG, "6.6. Оценка ущерба водным биоресурсам", LONG, CRIT,
                 LONG, LONG, H67, rec, NXT, "- ведение работ строго в границах отводимой территории;", LONG, LONG])


def test_p1_manual_row_lists_all_reasons(monkeypatch, opochka_title_pks):
    # №5 (6.2): ответ «ПРАВКА НЕ ЗАВЕРШЕНА» — раньше только эта причина; теперь и одно «стало» на тома разных ПК, чужой
    # ПК (I ПК в томе II ПК), заголовок пункта 6.7 внутри «стало» и повтор текста тома (критерии из п. 6.6)
    DW = _no_project(monkeypatch)
    shall = f"{CRIT}\n\n{H67}\n\n{REC1}\n{NXT}"
    a = _ans("5", REC1, shall, answer_overclaims=True, _shared_top=["6.1", "6.2", "6.3"])
    plan, _ = DW.plan_corrections(_doc_5(REC2), [a], "6.2")
    h = plan[0]["hint"]
    assert plan[0]["mode"] == "manual" and h.startswith("ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»"), h
    for part in ("одно «стало» на тома разных пусковых комплексов (6.1, 6.2, 6.3)", "данные ПК 1", "том — ПК 2",
                 "заголовок пункта «6.7. Мероприятия", "повторяется текст, который в томе уже есть (п. 6.6"):
        assert part in h, (part, h)
    assert plan[0]["vol_section"] == "п. 6.7" and plan[0]["more_reasons"]
    # свой ПК — без «чужого ПК»; правка по тому (своя для каждого тома, с заглушкой «<…>») — не «одно стало»
    plan, _ = DW.plan_corrections(_doc_5(REC1), [dict(a)], "6.1")
    assert "данные ПК" not in plan[0]["hint"] and "одно «стало»" in plan[0]["hint"]


def test_p1_overclaim_row_names_cosmetic_edit(monkeypatch):
    # 6.1 №16: «ведомостей» → «проектных» при «Обосновать…» — у ответа «ПРАВКА НЕ ЗАВЕРШЕНА» косметика не называлась
    DW = _no_project(monkeypatch)
    w16 = ("Количество отходов черных металлов рассчитано на основании ведомостей объемов работ, удельным нормам "
           "потерь, а также согласно справочным данным.")
    s16 = w16.replace("ведомостей", "проектных").replace("удельным нормам", "удельных норм")
    d = _doc(["5.1. Виды и количество отходов", LONG, w16, LONG, LONG])
    plan, _ = DW.plan_corrections(d, [_ans("16", w16, s16, answer_overclaims=True,
                                           remark="Обосновать расчетные значения количества отходов черных металлов")])
    h = plan[0]["hint"]
    assert h.startswith("ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»") and \
        "правка не отвечает на замечание по существу" in h and "«ведомостей» → «проектных»" in h, h


def test_p1_shared_top_not_for_own_volume_edits(tmp_path, opochka_title_pks):
    # №70: у каждого тома своя правка «для ПК N: <значение…>» (заглушка совпадала с _META_RX) — не «одно стало»
    from pmoos.output import docx_writer as DW
    s1, s2 = tmp_path / "Том 6.1.docx", tmp_path / "Том 6.2.docx"
    for s in (s1, s2):
        _doc([LONG]).save(str(s))
    top = "Расходы битума для ПК 1: <значение по ТКР том 3.1.1>; для ПК 2: <значение по ТКР том 3.1.2>."
    ve = {"6.1": {"edit_shall": "Расходы битума для ПК 1: <значение по ТКР том 3.1.1>."},
          "6.2": {"edit_shall": "Расходы битума для ПК 2: <значение по ТКР том 3.1.2>."}}
    a = _ans("70", "", top, target_volumes=["6.1", "6.2"], volume_edits=ve)
    got = DW._volume_answers([a], [s1, s2], 1, s2)[0]
    assert "_shared_top" not in got and got["edit_shall"] == ve["6.2"]["edit_shall"]
    # общее «стало» без правок по томам — по-прежнему «одно стало»
    assert DW._volume_answers([_ans("74", "", "Протяжённость трассы 6.35 км.", target_volumes=["6.1", "6.2"])],
                              [s1, s2], 1, s2)[0]["_shared_top"] == ["6.1", "6.2"]


def test_p1_where_for_volume_and_dedup():
    from pmoos.output import docx_writer as DW
    e = {"location": "Том 6.1, п. 6.6, п. 6.7", "vol": "6.2", "mode": "manual"}
    assert DW.where_for_volume(e) == ("в ответе указан том 6.1 — место в томе 6.2 определить вручную "
                                      "(в ответе: Том 6.1, п. 6.6, п. 6.7)")
    e2 = dict(e, vol_section="п. 6.7", vol_place="Сразу после окончания реконструкции")
    assert DW.where_for_volume(e2).startswith("Том 6.2, п. 6.7 — место найдено в этом томе по цитате «было» "
                                              "(в ответе указан том 6.1:")
    multi = {"location": "Том 6.1, п. 2.1.4; Том 6.2, п. 2.1.4; Том 6.3, п. 2.1.4 (стр. 20)", "vol": "6.3"}
    assert DW.where_for_volume(multi) == "Том 6.3, п. 2.1.4 (стр. 20)"
    assert DW.where_for_volume({"location": "п. 5.1", "vol": "6.2"}) == "п. 5.1"
    # 6.3 №1: статус + примечание — «та же тема в правке №4» один раз
    s = ("⚠ заменено — та же тема в правке №4 (вручную: «Трасса объекта…»): согласуйте формулировки; заменён "
         "найденный фрагмент («было» в п. 2.1.4); та же тема в правке №4 (вручную; тот же абзац тома) — согласуйте "
         "формулировки")
    out = DW.dedup_reasons(s)
    assert out.count("та же тема в правке №4") == 1 and "заменён найденный фрагмент" in out
    # «;» внутри скобок и кавычек — не граница причины; одинаковые части — один раз
    s2 = "одно «стало» (6.1, 6.2) с данными («I ПК»; «ПК 0+00»); чужой ПК («I ПК»; «ПК 0+00»); чужой ПК («I ПК»; «ПК 0+00»)"
    assert DW.dedup_reasons(s2) == "одно «стало» (6.1, 6.2) с данными («I ПК»; «ПК 0+00»); чужой ПК («I ПК»; «ПК 0+00»)"


def test_p1_manual_file_where_is_own_volume(tmp_path, monkeypatch, opochka_title_pks):
    from docx import Document
    from pmoos.output import docx_writer as DW
    s1, s2 = tmp_path / "Том 6.1.docx", tmp_path / "Том 6.2.docx"
    _doc_5(REC1).save(str(s1))
    _doc_5(REC2).save(str(s2))
    shall = f"{CRIT}\n\n{H67}\n\n{REC1}\n{NXT}"
    _project(tmp_path, monkeypatch, "W5", [_ans("5", REC1, shall, answer_overclaims=True, target_volumes=["6.1", "6.2"],
                                                edit_location="Том 6.1, п. 6.6, п. 6.7")])
    outs, failed = DW.write_corrected_volumes("W5", [str(s1), str(s2)])
    assert not failed
    out = DW.project_paths("W5")["out"]
    rec = {v: [p.text for p in Document(str(out / f"Том {v}_РУЧНЫЕ_ПРАВКИ.docx")).paragraphs
               if p.text.startswith("№5. Куда:")][0] for v in ("6.1", "6.2")}
    assert rec["6.1"].startswith("№5. Куда: Том 6.1, п. 6.6, п. 6.7"), rec["6.1"][:120]
    assert rec["6.2"].startswith("№5. Куда: Том 6.2, п. 6.7 — место найдено в этом томе по цитате «было» "
                                 "(в ответе указан том 6.1:"), rec["6.2"][:160]
    assert "данные ПК 1" in rec["6.2"] and "заголовок пункта" in rec["6.2"]
    st = DW.volume_statuses("W5")["5"]
    assert st["6.2"]["location"].startswith("Том 6.2, п. 6.7") and st["6.1"]["location"] == "Том 6.1, п. 6.6, п. 6.7"


# ───────────── п.3: противоречие свойства с одним значением; дубль предложения в пункте ─────────────
W1 = ("Трасса объекта проектирования не затрагивает земель сельскохозяйственного назначения, лесного, водного фондов "
      "и особо охраняемых природных территорий.")
CAT = ("Категория земель размещения трассы реконструкции – земли населенных пунктов, вид разрешенного использования – "
       "сооружения транспорта, связи, инженерной инфраструктуры, городские магистрали, жилые улицы и проезды, площади, "
       "остановочные пункты общественного транспорта.")
ADD1 = ("Земельные участки, отводимые для реконструкции автомобильной дороги, относятся к категории земель населенных "
        "пунктов, вид разрешенного использования — сооружения транспорта, связи, инженерной инфраструктуры, городские "
        "магистрали, жилые улицы и проезды, площади, остановочные пункты общественного транспорта.")
S52 = ("Категория земель размещения трассы реконструкции — земли промышленности, энергетики, транспорта, связи, "
       "радиовещания, телевидения, информатики (ст. 87 Земельного кодекса РФ). Вид разрешенного использования — под "
       "полосу отвода региональных автомобильных дорог общего пользования.")


def _doc_214():
    return _doc(["2.1.3. Характеристика опасных экзогенных процессов", LONG, LONG, LONG,
                 "2.1.4. Характер землепользования района проектирования", CAT, LONG, LONG, W1, LONG, LONG,
                 "2.2. Воздействие объекта на территорию", LONG, LONG, LONG])


def test_p3_attribute_values_and_conflict():
    from pmoos.output import docx_writer as DW
    v1, v52 = DW._attr_values(ADD1), DW._attr_values(S52)
    assert v1["категория земель"][0] == "населенных пунктов"
    assert v1["вид разрешённого использования"][0].startswith("сооружения транспорта")
    assert v52["категория земель"][0].startswith("земли промышленности")
    assert v52["вид разрешённого использования"][0].startswith("под полосу отвода")
    why = DW._attr_conflict({"shall": ADD1, "number": "1"}, {"shall": S52, "number": "52"})
    assert why.startswith("категория земель: здесь «населенных пунктов», в №52 — «земли промышленности")
    assert "вид разрешённого использования" in why
    # то же значение другими словами — не противоречие
    same = "Участок относится к категории земель населённых пунктов."
    assert DW._attr_conflict({"shall": ADD1}, {"shall": same, "number": "9"}) == ""


def test_p3_sentence_duplicate_in_same_item(monkeypatch):
    # 6.3 №1: к «было» дописано предложение, почти дословно повторяющее абзац того же п. 2.1.4 — вручную
    DW = _no_project(monkeypatch)
    plan, _ = DW.plan_corrections(_doc_214(), [_ans("1", W1, W1 + " " + ADD1)], "6.3")
    e = plan[0]
    assert e["mode"] == "manual" and e["hint"].startswith("такое предложение уже есть в п. 2.1.4 («Категория земель"), \
        e.get("hint")
    # новое по смыслу предложение — замена
    add = " Ближайший населённый пункт — деревня Мальково, расположена в двух километрах от границы работ трассы."
    plan, _ = DW.plan_corrections(_doc_214(), [_ans("1", W1, W1 + add)], "6.3")
    assert plan[0]["mode"] == "replace", plan[0].get("hint")


def test_p3_conflict_between_manual_and_any_edit(monkeypatch):
    # 6.3 №1 и №52: категория земель п. 2.1.4 — «населённых пунктов» против «промышленности…»; №52 вручную по своей
    # причине («ст. 87»), №1 — по дублю; противоречие у ОБЕИХ (раньше пары не было)
    DW = _no_project(monkeypatch)
    plan, _ = DW.plan_corrections(_doc_214(), [_ans("1", W1, W1 + " " + ADD1), _ans("52", CAT, S52)], "6.3")
    by = {e["number"]: e for e in plan}
    assert by["1"]["mode"] == by["52"]["mode"] == "manual"
    assert "противоречит правке №52 того же тома (категория земель: здесь «населенных пунктов»" in by["1"]["hint"]
    assert "противоречит правке №1 того же тома (категория земель: здесь «земли промышленности" in by["52"]["hint"]
    assert by["1"]["conflict_with"] == ["52"] and by["52"]["conflict_with"] == ["1"]
    assert not by["52"].get("candidate")
    # внесённая правка с другим значением свойства — тоже вручную (а без конфликта шла бы заменой)
    add = " Ближайший населённый пункт — деревня Мальково, участок относится к категории земель промышленности."
    plan, _ = DW.plan_corrections(_doc_214(), [_ans("1", W1, W1 + add),
                                               _ans("52", CAT, CAT + " Сведения подтверждены выпиской из ЕГРН.")], "6.3")
    by = {e["number"]: e for e in plan}
    assert by["1"]["mode"] == "manual" and "противоречит правке №52" in by["1"]["hint"], by["1"]


def test_p3_two_manual_edits_of_one_paragraph_note(monkeypatch):
    # 6.3 №1 и №4 обе вручную и дописывают один абзац — «та же тема, что в правке №N (вручную; тот же абзац тома)»
    DW = _no_project(monkeypatch)
    s4 = W1 + " Протяжённость трассы III пускового комплекса составляет 3,827 км."
    plan, _ = DW.plan_corrections(_doc_214(), [_ans("1", W1, W1 + " " + ADD1), _ans("4", W1, s4, answer_overclaims=True)],
                                  "6.3")
    by = {e["number"]: e for e in plan}
    assert "та же тема, что в правке №4 (вручную; тот же абзац тома)" in by["1"]["related_note"]
    assert "та же тема, что в правке №1 (вручную; тот же абзац тома)" in by["4"]["related_note"]


# ───────────── п.2: противоречия — и в «Ответах на замечания» ─────────────
def _land_project(tmp_path, monkeypatch, name):
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.3.docx"
    _doc_214().save(str(src))
    pp = _project(tmp_path, monkeypatch, name, [
        _ans("1", W1, W1 + " " + ADD1, edit_location="Том 6.3, п. 2.1.4", target_volumes=["6.3"]),
        _ans("52", CAT, S52, edit_location="Том 6.3, п. 2.1.4", target_volumes=["6.3"]),
        _ans("3", "", "", edit_location="Том 6.3", target_volumes=["6.3"])])
    outs, failed = DW.write_corrected_volumes(name, [str(src)])
    assert not failed
    return DW, pp


def test_p2_corr_notes_in_answers_tables(tmp_path, monkeypatch):
    from docx import Document
    from openpyxl import load_workbook
    from pmoos.output.answers_table import build_answers_table_docx, build_answers_table_xlsx
    DW, pp = _land_project(tmp_path, monkeypatch, "L2")
    st = DW.volume_statuses("L2")
    assert DW.corr_notes(st["1"]) == ["том 6.3: противоречит правке №52"]
    assert DW.corr_notes(st["52"]) == ["том 6.3: противоречит правке №1"]
    assert DW.corr_notes({"6.3": {"status": "⚠ заменено — та же тема в правке №4 (вручную: «…»): согласуйте",
                                  "note": "та же тема в правке №4 (вручную; тот же абзац тома)"}}) == \
        ["том 6.3: та же тема в правке №4"]
    ws = load_workbook(str(build_answers_table_xlsx("L2"))).active
    rows = {str(r[0]).split()[0]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    for n, other in (("1", "52"), ("52", "1")):
        assert f"⚠ том 6.3: противоречит правке №{other}" in rows[n][6], rows[n][6]
        assert "⚠ПРОВЕРИТЬ" in rows[n][0]
        assert f"⚠ КОРРЕКТИРОВКА ТОМОВ: том 6.3: противоречит правке №{other}" in rows[n][4]
    assert "противоречит" not in str(rows["3"][6])
    t = Document(str(build_answers_table_docx("L2"))).tables[0]
    st_doc = {r.cells[0].text.split()[0]: r.cells[6].text for r in t.rows[1:]}
    assert "противоречит правке №52" in st_doc["1"] and "противоречит правке №1" in st_doc["52"]
    # ответы изменились после корректировки (отпечаток не тот, хотя файл перечня новее) — статусы перечня не берутся
    data = json.loads(pp["answers"].read_text(encoding="utf-8"))
    data["answers"][1]["edit_shall"] = S52.replace("промышленности", "населённых пунктов")
    for a in data["answers"]:                 # ревью v0.59b (F21): изменённость — по отпечатку каждого ответа; меняем все
        a["remark"] = (a.get("remark") or "") + " (уточнено)"
    pp["answers"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    old = time.time() - 100
    os.utime(pp["answers"], (old, old))
    # v0.59b, Т14а, п.6: статусы не прячутся, а идут с пометкой «по записи томов от …» (все ответы менялись — у всех
    # строк по отпечатку); «Ответы» строки с пометкой не берут — как раньше при {}
    vs = DW.volume_statuses("L2")
    assert vs and all(d.get("stale") for per in vs.values() for d in per.values())
    from pmoos.output.answers_table import _corr_statuses
    assert _corr_statuses("L2") == {}
    ws = load_workbook(str(build_answers_table_xlsx("L2"))).active
    assert not any("противоречит правке" in str(r[6]) for r in ws.iter_rows(min_row=2, values_only=True))


def test_p2_report_has_answers_key_and_one_reason(tmp_path, monkeypatch):
    DW, _pp = _land_project(tmp_path, monkeypatch, "L3")
    rep = DW.last_report("L3")
    assert rep.get("answers_key") and rep["stats"]["replace"] == 0
    row = [r for v in rep["volumes"] for r in v["rows"] if r["number"] == "52"][0]
    assert row["note"].count("противоречит правке №1") == 1 and "ст. 87" in row["note"]
    assert row["location"] == "Том 6.3, п. 2.1.4" and row["location_answer"] == "Том 6.3, п. 2.1.4"


# ───────────── п.4: числа внутри шифров, имён файлов и формул ─────────────
def test_p4_no_marks_inside_codes_files_and_formulas():
    from pmoos.output.answers_table import MARK_NUM, mark_text
    a = {"status": "edited", "unsupported_numbers": [],
         "unsupported_numbers_side": {"calc_task": ["116", "25", "160", "1,31", "273", "0,000001", "8,72", "4 %"]}}
    t = ("повторяемость штилей: январь - 4% (116-25С-ИЭИ.pdf, стр. 38), коэффициент А = 160 (116-25С-ИЭИ.pdf, стр. 38); "
         "Qог=8,72*0,000001*bэ*Рэ/(1,31/(1+Тог/273))=0,213 м3/с")
    got = mark_text(t, a)
    assert "116-25С-ИЭИ.pdf" in got and got.count("116-25С-ИЭИ.pdf") == 2, got
    assert "Qог=8,72*0,000001*bэ*Рэ/(1,31/(1+Тог/273))" in got, got
    assert f"4% {MARK_NUM}" in got and f"160 {MARK_NUM}" in got
    # значение в скобках, размеры и диапазон — как раньше
    b = {"status": "edited", "unsupported_numbers": ["0,8", "435 м"]}
    got = mark_text("коэффициент (0,8) принят; размер 445×435 м; шифр 117-24/С-ИЭИ", b)
    assert f"(0,8 {MARK_NUM})" in got and f"445×435 м {MARK_NUM}" in got and "117-24/С-ИЭИ" in got


# ───────────── п.5: подсказки «данные есть в источниках ответа»; причина «только ссылка» ─────────────
P337 = ("Исходные данные для расчетов шумовых характеристик приняты по данным раздела ТКР.АД:\n"
        "- интенсивность движения - 2968 автомобилей в сутки;\n- скорость движения œ 60 км/час;\n"
        "- доля грузовых автомобилей и автобусов в транспортном потоке 25%;\n- доля легковых автомобилей в потоке 75%.")
P100 = ("Р= 122,11/194/(0,02*0,667)=48 чел.\nв т.ч.\nМаксимальное количество работающих\n48\nчел.\nРабочие 84,5%\n41\n"
        "чел.\nИТР 11%\n5\nчел.")


def test_p5_slot_source_and_value_label():
    from pmoos.pipeline.volumes import _slot_source_ok, placeholder_data
    assert _slot_source_ok("значение по разделу 3", "том 6.1, стр. 337") is False
    assert _slot_source_ok("значение по разделу 3", "ТКР.АД_том 3.1.1, стр. 24") is True
    assert _slot_source_ok("значение по ПОС", "ПОС1_том 5.1.3, стр. 100") is True
    assert _slot_source_ok("значение по ПОС", "том 6.1, стр. 12") is False
    assert _slot_source_ok("значение по ТКР.АД том 3.1.2, стр. 22", "ТКР.АД_том 3.1.2, стр. 22") is True
    assert _slot_source_ok("значение", "том 6.1") is None and _slot_source_ok("значение по ведомостям", "x") is None
    # №10: заглушка «<значение по разделу 3>» — данные со стр. 337 самого тома ООС не подсказка
    a10 = {"edit_was": "", "edit_shall": "на 2025 г.: доля грузовых автомобилей и автобусов в транспортном потоке "
                                         "<значение по разделу 3>%; интенсивность движения - <значение по разделу 3> "
                                         "автомобилей в сутки."}
    assert placeholder_data(a10, [("том 6.1, стр. 337", P337)]) == []
    # тот же текст в разделе 3 — подсказка (у доли — по подписи самого числа)
    got = placeholder_data(a10, [("ТКР.АД_том 3.1.1, стр. 24", P337)])
    assert "25 % (ТКР.АД_том 3.1.1, стр. 24)" in got and "2968 автомобилей в сутки (ТКР.АД_том 3.1.1, стр. 24)" in got, got
    assert not any(x.startswith("60 ") for x in got)
    # №51: «максимальному количеству работающих (<значение по ПОС> чел.)» — 48 (своя подпись), не 41 и 5 (рабочие, ИТР)
    a51 = {"edit_was": "", "edit_shall": "согласно справочным данным и максимальному количеству работающих на "
                                         "строительной площадке (<значение по ПОС> чел.)."}
    assert placeholder_data(a51, [("ПОС1_том 5.1.3, стр. 100", P100)]) == ["48 чел (ПОС1_том 5.1.3, стр. 100)"]


def test_p5_only_reference_reason():
    from pmoos.pipeline.block1_answers import _ref_only, not_ready_reason
    ref = ("Фоновые концентрации загрязняющих веществ по данным Псковского ЦГМС (справка № 7795 от 04.12.2025) "
           "представлены в таблице 3.2.")
    table = ("Таблица 7.3\nНаименование мероприятия\nСроки проведения\nПериод эксплуатации\nМониторинг состояния почв\n"
             "1 раз в 5 лет\nАккредитованная организация\nПочвы\nМониторинг уровня акустической нагрузки\n1 раз в квартал")
    assert _ref_only(ref) and not _ref_only(table)
    base = {"remark": "Уточнить фоновые концентрации", "status": "accepted", "edit_was": "Фон принят по справке 2019 г.",
            "was_verified": True,
            "answer": "Уточнены фоновые концентрации загрязняющих веществ по справке ЦГМС от 04.12.2025."}
    assert "в «стало» только ссылка" in not_ready_reason(dict(base, edit_shall=ref))
    # №24: в «стало» строки таблицы 7.3, а ответ заявляет уточнённые объёмы и станции — причина называет заявление
    b24 = dict(base, remark="Предусмотреть экологический мониторинг на период эксплуатации",
               answer="Дополнена программа мониторинга. Конкретные объемы, станции наблюдения и перечень наблюдаемых "
                      "параметров уточнены в соответствии с требованиями СП 502.1325800.2021.",
               edit_was="Таблица 7.3", edit_shall=table)
    r = not_ready_reason(b24)
    assert "только ссылка" not in r and r.startswith("внести в «стало» то, что ответ называет уточнённым («Конкретные "
                                                     "объемы, станции наблюдения"), r


# ───────────── повторная приёмка Т13в ─────────────
def test_p3_dup_needs_085_on_one_side(monkeypatch):
    # порог «~0,85»: фраза тома с тем же перечнем, но со своим хвостом — сходство 0,77 / 0,73 (ниже 0,85 с обеих
    # сторон): не повтор, замена (раньше хватало 0,70 в одну сторону — была бы «вручную»); 6.3 №1 — 0,73 / 0,86: повтор
    DW = _no_project(monkeypatch)
    tail = CAT[:-1] + ", а также полосы отвода и придорожные полосы автомобильных дорог."
    doc = _doc(["2.1.3. Характеристика опасных экзогенных процессов", LONG, LONG, LONG,
                "2.1.4. Характер землепользования района проектирования", tail, LONG, LONG, W1, LONG, LONG,
                "2.2. Воздействие объекта на территорию", LONG, LONG, LONG])
    plan, _ = DW.plan_corrections(doc, [_ans("1", W1, W1 + " " + ADD1)], "6.3")
    assert plan[0]["mode"] == "replace", plan[0].get("hint")
    assert DW.DUP_SENT_HIGH >= 0.85
    # 6.1 №18: предложение «стало» дословно — первая фраза длинного абзаца того же пункта (весь абзац в предложении не
    # пересказан, а предложение в абзаце целиком) — повтор, вручную
    w18 = ("Зачистка емкостей биотуалетов и вывоз сточных вод производится специализированной лицензированной "
           "организацией по договору на обезвреживание.")
    s18 = ("В ходе строительных работ отходы образуются в результате: земляных работ, подготовительных работ, "
           "строительных работ, жизнедеятельности работников.")
    p51 = s18 + (" На площадке строительства для нужд работающих установлены биотуалеты, в результате обслуживания "
                 "которых образуется отход «Отходы очистки накопительных баков мобильных туалетных кабин».")
    doc = _doc(["4.9. Мероприятия по охране недр", LONG, LONG, LONG, "5.1. Виды и количество отходов в период "
                "реконструкции", p51, LONG, LONG, w18, LONG, LONG, "5.2. Обращение с отходами", LONG, LONG, LONG])
    plan, _ = DW.plan_corrections(doc, [_ans("18", w18, s18 + " " + w18)], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0]["hint"].startswith("такое предложение уже есть в п. 5.1"),         plan[0].get("hint")


def test_p5_hint_names_its_placeholder():
    # №51: заглушки объёмов (м³, т) и «максимальному количеству работающих (<значение по ПОС> чел.)»; подсказка
    # «48 чел» — к заглушке «по ПОС», в причине и в сдаточных это сказано (читалась как «48 чел вместо объёмов»)
    from pmoos.pipeline.block1_answers import ready_state
    from pmoos.pipeline.volumes import data_hint_slot, placeholder_data
    from pmoos.output.answers_table import t13_notes
    shall = ("Количество отходов грунта, подлежащего вывозу для дальнейшей утилизации, составит <значение по ведомостям "
             "объемов работ> м³ / период (<значение по ведомостям объемов работ> т/ период).\nКоличество отходов «мусор "
             "строительный» рассчитано по удельным нормам потерь и максимальному количеству работающих на строительной "
             "площадке (<значение по ПОС> чел.).")
    a = {"number": "51", "status": "accepted", "answer": "Уточнено количество отходов.", "correction": "",
         "was_verified": True, "edit_was": "Количество отходов грунта составит 24832,99 м3/ период (39733,814 т/ период).",
         "edit_shall": shall}
    got = placeholder_data(a, [("ПОС1_том 5.1.3, стр. 100", P100)])
    assert got == ["48 чел (ПОС1_том 5.1.3, стр. 100)"], got      # объёмам — ничего (в ПОС их нет)
    assert data_hint_slot(a, got[0]) == "<значение по ПОС>"
    assert data_hint_slot(a, "120 м3 (x)") == "<значение по ведомостям объемов работ>"
    assert data_hint_slot(a, "ИЗА 6509: 1 3 5 (x)") == ""
    a["shall_data_in_sources"] = got
    r = ready_state(a)["reason"]
    assert "данные есть в источниках ответа: 48 чел (ПОС1_том 5.1.3, стр. 100) — для «<значение по ПОС>»" in r, r
    assert any("48 чел (ПОС1_том 5.1.3, стр. 100) — для «<значение по ПОС>» — подставить" in x for x in t13_notes(a))
    # одна заглушка — подпись не нужна
    one = dict(a, edit_shall="на высоте <значение> м", shall_data_in_sources=["5 м (том 6.2, стр. 246)"])
    assert data_hint_slot(one, "5 м (том 6.2, стр. 246)") == "" and "— для «" not in ready_state(one)["reason"]
