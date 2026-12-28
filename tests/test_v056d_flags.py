# -*- coding: utf-8 -*-
"""Т9 (приёмка Т9-А, ответы прогона 6 после перепроверки): один детектор заявлений с планом корректировки, одно правило
расчётности, расчётные числа из контекста — не догадка ИИ, правки по томам в форме эксперта, причины приставки,
перепроверка категории и шаблонного задания. Синтетика: словари ответов и тексты томов строками (без ИИ и без базы)."""
import copy
import json

import pytest
pytestmark = pytest.mark.usefixtures("opochka_title_pks")   # v0.62 (A-10): ПК томов — по титулам Опочки


# ─────────────── 1. один детектор заявлений (block1 = docx_writer.claim_in_text) ───────────────
def test_t9_1_block1_uses_docx_writer_detector(monkeypatch):
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    seen = []

    def fake(text, *, calc=False):
        seen.append(calc)
        return "ЗАЯВЛЕНИЕ" if "маркер" in text else ""
    monkeypatch.setattr(DW, "claim_in_text", fake, raising=False)
    assert B._shall_service("Текст тома с маркер внутри.", calc=True) == "заявление о сделанном («ЗАЯВЛЕНИЕ»)"
    assert seen == [True]
    assert B._shall_service("Обычный текст тома без чисел.") == ""
    # docx_writer ещё старый (нет claim_in_text) — запас: прежнее _claim_text той же сигнатуры
    monkeypatch.delattr(DW, "claim_in_text")
    monkeypatch.setattr(DW, "_claim_text", lambda text, calc=False: "СТАРОЕ" if "маркер" in text else "")
    assert B.claim_in_text("маркер", calc=False) == "СТАРОЕ"


@pytest.mark.parametrize("text", [
    "В расчетах также не учтены выбросы от окрасочных (антикоррозионных покрытий) работ.",     # отрицание (Т9-А)
    "В разделе ПМООС не учтены выбросы от проезда автотранспорта по свободной полосе.",
    "Для оценки существующего уровня загрязнения почв было произведено почвенно-экологическое обследование.",
    "Количество отходов «мусор строительный» рассчитано на основании ведомостей объемов работ.",
    "Оценка шумового воздействия выполнена в соответствии с СП 51.13330.2011.",
])
def test_t9_1_volume_text_and_negation_are_not_claims(text):
    from pmoos.pipeline.block1_answers import _shall_service
    assert _shall_service(text) == "", text


def test_t9_1_claims_and_calc_context():
    from pmoos.pipeline.block1_answers import _shall_service, overclaim_reason
    assert _shall_service("В разделе ПМООС учтены выбросы от проезда автотранспорта.").startswith("заявление о сделанном")
    # «расчёт выполнен» без результата — заявление только в расчётном замечании (как в плане корректировки)
    t = "Расчёт рассеивания выполнен по программе УПРЗА «Эколог» (версия 4.70)."
    assert _shall_service(t, calc=False) == "" and _shall_service(t, calc=True).startswith("заявление о сделанном")
    # расчётность — и по самому ответу «Требуется пересчёт»
    a = {"answer": "Требуется пересчёт.", "edit_shall": t, "edit_was": "", "was_verified": False}
    assert "заявление о сделанном" in overclaim_reason(a)
    assert overclaim_reason(dict(a, answer="Ответ дан.")) == ""
    # «значения рассчитаны по методике», а сами значения в «стало» есть (№28) — это не «заявление без значения»
    shall = "Работающих 75 человек: рабочие — 63 чел., ИТР — 8 чел. Значения рассчитаны по методике."
    assert _shall_service(shall, calc=True) == ""
    assert _shall_service("Высота источников № 6509 принята в соответствии с разделом 2.2.2 пособия.",
                          calc=True).startswith("заявление без самого значения")
    assert _shall_service("Высота источников № 6509 принята в соответствии с разделом 2.2.2 пособия.") == ""


def test_t9_1_detector_matches_plan_on_sentences():
    """block1 и план корректировки судят «заявление о сделанном» одинаково (одна функция)."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline.block1_answers import _shall_service
    for text in ("В разделе ПМООС уточнено максимальное количество работающих.",
                 "В таблицу 5.3 включены все источники выбросов.",
                 "В проектную документацию внесены актуальные письма и справки.",
                 "В п. 5.7 внесены сведения о порядке обращения с отходами.",
                 "Таблица 5.3 дополнена по замечанию экспертизы."):
        for calc in (False, True):
            plan = bool(DW.claim_in_text(text, calc=calc))
            got = _shall_service(text, calc=calc)
            assert plan == got.startswith(("заявление о сделанном", "обещание без текста правки")), (text, calc, got)


# ─────────────── 2. одно правило расчётности + ready_state ───────────────
def test_t9_2_calc_task_real_one_rule(monkeypatch):
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline.block1_answers import calc_task_real, not_ready_reason
    assert calc_task_real("Пересчитать выбросы") and not calc_task_real("Нет расчётных задач; требуется уточнение")
    assert not calc_task_real("") and not calc_task_real("Расчёт не требуется")
    monkeypatch.setattr(DW, "calc_task_real", lambda ct: ct == "ДА", raising=False)
    assert V.calc_real("ДА") and not V.calc_real("Пересчитать")          # решает docx_writer
    monkeypatch.undo()
    a = {"answer": "Уточнены марка и количество светильников.", "edit_was": "", "was_verified": True,
         "edit_shall": "Светильники «Волна LED-100» — 56 шт.", "calc_task": "Нет расчётных задач; требуется уточнение"}
    assert "расчёт" not in not_ready_reason(a)                           # 6.3 №66: не расчётное
    assert "расчёт" in not_ready_reason(dict(a, calc_task="Пересчитать отходы ламп"))


def test_t9_2_ready_state():
    from pmoos.pipeline.block1_answers import ready_state
    base = {"answer": "Требуется пересчёт.", "edit_was": "", "was_verified": True, "correction": "",
            "edit_shall": "Высота источника 6001 — 5 м."}
    st = ready_state(dict(base, calc_task="Пересчитать рассеивание"))
    assert st["incomplete"] and not st["prefix"] and "Заданию расчётчику" in st["reason"]
    # «Нет расчётных задач» — не задание: правка готова
    assert ready_state(dict(base, calc_task="Нет расчётных задач")) == {"incomplete": False, "reason": "", "prefix": False}
    # «стало» эксперта — его решение
    assert not ready_state(dict(base, calc_task="Пересчитать", status="edited", expert_fields=["edit_shall"]))["incomplete"]
    # приставка стоит — причина из перепроверки
    st = ready_state(dict(base, answer_overclaims=True, overclaim_reason="заполнить поля в «стало» («____»)"))
    assert st == {"incomplete": True, "reason": "заполнить поля в «стало» («____»)", "prefix": True}
    # поля только в описании правки
    st = ready_state(dict(base, correction="Указать марку ____"))
    assert st["incomplete"] and "описании правки" in st["reason"]
    # числа без источника при «Требуется…» (shall_unverified) — причина «подтвердить числа»
    st = ready_state(dict(base, shall_unverified=True, unsupported_numbers=["5 м"]))
    assert st["incomplete"] and "подтвердить числа" in st["reason"] and "5 м" in st["reason"]
    # пояснение без правки — завершено
    assert not ready_state({"answer": "Правка не требуется.", "edit_shall": ""})["incomplete"]


# ─────────────── 3. расчётные числа: из контекста — не догадка ИИ ───────────────
VOL = ("Раздел 3. Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте 2 м («уровень "
       "дыхания») по программному комплексу УПРЗА «Эколог». Расчеты рассеивания выполнены при следующих условиях: "
       "расчетная площадка 445х435 м, шаг 25х25 м. Прочий текст тома.")


def _calc_ans(**kw):
    a = {"number": "34", "target_volumes": ["6.2"], "category": "Перерасчёт", "status": "accepted",
         "remark": "Уточнить объем газовоздушной смеси для ДЭС (ИЗА № 5501).", "answer": "Требуется пересчёт.",
         "correction": "", "calc_task": "Пересчитать параметры источников ДЭС",
         "edit_was": "Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте 2 м",
         "was_verified": True, "sources": [], "retrieved_sources": [], "requires_docs": False,
         "edit_shall": ("Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте 2 м "
                        "(«уровень дыхания»). Расчетная площадка 445х435 м, шаг 25х25 м. Объём ГВС ДЭС — 0,42 м3/с.")}
    a["calc_numbers"] = ["0.42", "2", "25", "435"]
    a["unsupported_numbers"] = [f"{x} (расчётное значение без расчёта)" for x in a["calc_numbers"]]
    a["shall_unverified"] = True
    a.update(kw)
    return a


def test_t9_3_calc_known_sources():
    from pmoos.pipeline import volumes as V
    shall = _calc_ans()["edit_shall"]
    was = _calc_ans()["edit_was"]
    assert V.calc_known("2", shall, known=was)                            # «на высоте 2 м» из «было»
    assert not V.calc_known("0.42", shall, known=was)                    # нового объёма ГВС в контексте нет
    assert V.calc_known("435", shall, toks=["6.2"], texts={"6.2": VOL})  # том-адресат рядом с тем же смыслом
    assert not V.calc_known("435", shall, toks=["6.2"], texts={"6.2": "Длина забора 435 м вдоль дороги."})
    # каждое вхождение: «2 м» из тома не оправдывает новое «2 м» с другим смыслом
    two = shall + (" Прочие сведения о проекте приведены в пояснительной записке без изменений. Ширина проезда к "
                   "складу 2 м.")
    assert not V.calc_known("2", two, known=was)
    # «N доли ПДК» — только дословно в контексте ответа
    assert V.calc_known("0,5 доли ПДК", "Концентрация 0,5 доли ПДК.", known="на границе 0,5 доли ПДК")
    assert V.calc_guesses(shall, known=was, toks=["6.2"], texts={"6.2": VOL}) == ["0.42"]


def test_t9_3_reflag_clears_context_numbers_keeps_guesses():
    from pmoos.pipeline import volumes as V
    a = _calc_ans()
    V._reflag("Т9y3", [a], {"6.2": VOL})
    assert a["calc_numbers"] == ["0.42"] and a["shall_unverified"] is True
    assert [x for x in a["unsupported_numbers"] if "расчётное" in x] == ["0.42 (расчётное значение без расчёта)"]
    # число ИИ убрано — снимается всё; повторная перепроверка ничего не меняет
    b = _calc_ans(edit_shall=_calc_ans()["edit_shall"].replace("0,42 м3/с", "____ м3/с"))
    V._reflag("Т9y3", [b], {"6.2": VOL})
    assert b["calc_numbers"] == [] and b["shall_unverified"] is False
    snap = copy.deepcopy(b)
    assert V._reflag("Т9y3", [b], {"6.2": VOL})["changed"] == 0 and b == snap


def test_t9_3_project_base_confirms_with_own_pk(monkeypatch):
    from pmoos.pipeline import volumes as V
    pos2 = "Максимальное количество работающих 75 чел. Продолжительность строительства 9,5 мес."
    pos1 = "Максимальное количество работающих 82 чел. Продолжительность строительства 10 мес."
    rec = {"text": pos1 + " " + pos2, "starts": [0, len(pos1) + 1], "pks": ["1", "2"]}
    monkeypatch.setattr(V, "_project_corpus", lambda project: rec)
    shall = "Максимальное количество работающих 75 человек, продолжительность строительства 9,5 мес."
    assert V.calc_known("9.5", shall, project="П", pk="2")
    assert not V.calc_known("9.5", shall, project="П", pk="1")           # ПОС чужого ПК не подтверждает


# ─────────────── 4. правки по томам в форме эксперта ───────────────
def _proj(tmp_path, monkeypatch, name, answer):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    pp = project_paths(name)
    (pp["root"] / "corr_sources").mkdir(parents=True, exist_ok=True)
    for tok, txt in (("6.1", "Раздел 3. Протяжённость трассы ПК 1 — 7,3 км. Прочий текст тома."),
                     ("6.2", "Раздел 3. Протяжённость трассы ПК 2 — 5,92 км. Прочий текст тома.")):
        d = Document()
        d.add_paragraph(txt)
        d.save(str(pp["root"] / "corr_sources" / f"Раздел ПД №6_ООС_том {tok}.docx"))
    pp["answers"].write_text(json.dumps({"answers": [answer]}, ensure_ascii=False), encoding="utf-8")
    return pp


def _ve_ans():
    return {"number": "70", "target_volumes": ["6.1", "6.2"], "category": "Перерасчёт", "status": "accepted",
            "remark": "Уточнить расходы асфальтобетона для каждого пускового комплекса.",
            "answer": "Расход асфальтобетона уточнён.", "correction": "", "calc_task": "Пересчитать валовые выбросы",
            "edit_was": "", "edit_location": "Том 6.1, п. 3", "edit_shall": "Расход асфальтобетона ПК 1 — 410 т.",
            "volume_edits": {"6.1": {"edit_shall": "Расход асфальтобетона ПК 1 — 410 т.", "edit_was": "",
                                     "edit_location": "Том 6.1, п. 3"},
                             "6.2": {"edit_shall": "Расход асфальтобетона ПК 2 — 380 т.", "edit_was": "",
                                     "edit_location": "Том 6.2, п. 3"}},
            "calc_numbers": ["380", "410"], "unsupported_numbers": ["380 (расчётное значение без расчёта)",
                                                                    "410 (расчётное значение без расчёта)"],
            "shall_unverified": True, "missing_data": "", "attachments": [], "sources": [], "retrieved_sources": []}


def _volume_warnings(row):
    # В учебном расчёте оба списка пусты. Правки полей доступны, согласование
    # отложено. Проверяем новые сообщения отдельно от прежних пометок томов.
    assert row["status"] == "draft"
    assert row["warnings"][-2].startswith("№70. Источник не выбран.")
    assert row["warnings"][-1] == "Сохранён черновик. Проверьте пометки и примите ответ отдельно."
    return row["warnings"][:-2]


def test_t9_4_edit_volume_edits_expert(tmp_path, monkeypatch):
    from pmoos.pipeline.block1_answers import edit_answer, ready_state
    pp = _proj(tmp_path, monkeypatch, "Т9ve", _ve_ans())
    r = edit_answer("Т9ve", "70", {"answer": "Расход асфальтобетона уточнён.", "edit_shall": "Расход асфальтобетона ПК 1 — 410 т.",
                                   "volume_edits": {"6.2": {"edit_shall": "Расход асфальтобетона ПК 2 — 395 т (смета, стр. 12)."}}})
    ve = r["volume_edits"]
    assert ve["6.2"]["edit_shall"].startswith("Расход асфальтобетона ПК 2 — 395 т")
    assert ve["6.2"]["edit_location"] == "Том 6.2, п. 3" and ve["6.1"]["edit_shall"].endswith("410 т.")   # частично
    assert "volume_edits.6.2.edit_shall" in r["expert_fields"] and "edit_shall" not in r["expert_fields"]
    assert _volume_warnings(r) == []
    # число эксперта — не догадка ИИ; число ИИ в правке 6.1 — по-прежнему расчётное
    assert r["calc_numbers"] == ["410"] and r["shall_unverified"] is True
    saved = json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]
    assert "warnings" not in saved and saved["volume_edits"]["6.2"]["edit_shall"].endswith("(смета, стр. 12).")
    # эксперт поправил и 6.1 — «лицо» ответа (верхнее «стало» = старая правка 6.1) идёт вслед; все «стало» — его
    r2 = edit_answer("Т9ve", "70", {"volume_edits": {"6.1": {"edit_shall": "Расход асфальтобетона ПК 1 — 402 т (смета)."}}})
    assert r2["edit_shall"] == "Расход асфальтобетона ПК 1 — 402 т (смета)."
    assert {"edit_shall", "volume_edits.6.1.edit_shall", "volume_edits.6.2.edit_shall"} <= set(r2["expert_fields"])
    assert r2["calc_numbers"] == [] and r2["shall_unverified"] is False
    assert not r2["answer_overclaims"] and not ready_state(r2)["incomplete"]   # расчёт сделал эксперт


def test_t9_4_top_only_edit_warns(tmp_path, monkeypatch):
    from pmoos.pipeline.block1_answers import edit_answer
    _proj(tmp_path, monkeypatch, "Т9vw", _ve_ans())
    r = edit_answer("Т9vw", "70", {"edit_shall": "Расход асфальтобетона ПК 1 — 405 т.", "answer": "Расход асфальтобетона уточнён."})
    assert _volume_warnings(r) == ["у ответа правки по томам 6.1, 6.2 — верхнее «стало» в тома не идёт, правьте правки по томам"]
    assert r["volume_edits"]["6.1"]["edit_shall"].endswith("410 т.")      # правка по тому не тронута
    assert "410" in r["calc_numbers"]                                     # и её флаги остались
    # том не из адресатов ответа — правка не принимается, с предупреждением
    r2 = edit_answer("Т9vw", "70", {"volume_edits": {"6.3": {"edit_shall": "Текст."}}})
    assert "6.3" not in r2["volume_edits"] and any("6.3" in w for w in r2["warnings"])


def test_t9_4_shall_parts_and_expert_shall():
    from pmoos.pipeline import volumes as V
    a = _ve_ans()
    assert [t for t, _s, _f in V.shall_parts(a)] == ["6.1", "6.2"]           # верхнее в тома не идёт
    b = dict(a, volume_edits={"6.1": a["volume_edits"]["6.1"]})
    assert [f for _t, _s, f in V.shall_parts(b)] == ["edit_shall", "volume_edits.6.1.edit_shall"]
    assert not V.expert_shall(dict(b, expert_fields=["volume_edits.6.1.edit_shall"]))   # в 6.2 идёт «стало» ИИ
    assert V.expert_shall(dict(b, expert_fields=["volume_edits.6.1.edit_shall", "edit_shall"]))
    assert V.expert_shall(dict(a, expert_fields=["volume_edits.6.1.edit_shall", "volume_edits.6.2.edit_shall"]))


def _ve_ans_own_top():
    """Как №70/31/54 ОПОЧКИ: верхнее «стало» ИИ — сводный текст по всем ПК, не совпадает ни с одной правкой по тому,
    с заглушкой и своим расчётным числом («3,827 км» — только в верхнем поле и в правке 6.2)."""
    a = _ve_ans()
    a["edit_shall"] = ("Протяжённость ПК 1 — 410 т асфальтобетона, ПК 2 — 3,827 км трассы; уровень шума "
                       "<значение, дБА>.")
    a["volume_edits"]["6.2"]["edit_shall"] = "Расход асфальтобетона ПК 2 — 380 т, протяжённость — 3,827 км."
    a["calc_numbers"] = ["3.827", "380", "410"]
    a["unsupported_numbers"] = [f"{x} (расчётное значение без расчёта)" for x in a["calc_numbers"]]
    return a


def test_t9fix_4_stale_top_after_all_volume_edits(tmp_path, monkeypatch):
    """Т9fix (проверка Y1): эксперт написал ВСЕ правки по томам, верхнее «стало» ИИ в тома не идёт — флаги по нему
    (расчётное «3.827», заглушка «<значение, дБА>», «выполнить расчёт», приставка) не держат правку; edit_answer
    предупреждает о верхнем поле. Пока хоть одна правка по тому — ИИ, верхнее поле проверяется, как раньше."""
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline.block1_answers import edit_answer, ready_state
    a = _ve_ans_own_top()
    assert V.checked_shalls(a)[0] == ("", a["edit_shall"], "edit_shall")        # ИИ везде — верхнее в счёт
    assert not V.stale_top(a)
    _proj(tmp_path, monkeypatch, "Т9st", a)
    # эксперт поправил только 6.1 — в 6.2 идёт правка ИИ: верхнее поле ещё проверяется, его «3.827» держит правку
    r1 = edit_answer("Т9st", "70", {"volume_edits": {"6.1": {"edit_shall": "Расход асфальтобетона ПК 1 — 402 т (смета)."}}})
    assert "3.827" in r1["calc_numbers"] and r1["shall_unverified"] is True and ready_state(r1)["incomplete"]
    assert _volume_warnings(r1) == [] and r1["edit_shall"].startswith("Протяжённость ПК 1")   # верх не «вслед»: не равен 6.1
    # эксперт поправил и 6.2 — всё, что уходит в тома, его; оставшееся верхнее «стало» ИИ флаги не держит
    r2 = edit_answer("Т9st", "70", {"volume_edits": {"6.2": {"edit_shall": "Расход асфальтобетона ПК 2 — 395 т (смета)."}}})
    assert V.stale_top(r2) and [t for t, _s, _f in V.checked_shalls(r2)] == ["6.1", "6.2"]
    assert r2["calc_numbers"] == [] and r2["shall_unverified"] is False
    st = ready_state(r2)
    assert not st["incomplete"] and not st["prefix"] and not r2.get("answer_overclaims"), st
    assert r2["edit_shall"].startswith("Протяжённость ПК 1")                    # верхнее поле не переписано молча
    assert _volume_warnings(r2) == ["верхнее «стало» осталось текстом ИИ и в тома не идёт (в тома уходят ваши правки по "
                              "томам) — сверьте его с правками по томам или очистите"]
    # заглушка в правке по тому ЭКСПЕРТА — по-прежнему причина (это то, что уходит в том)
    r3 = edit_answer("Т9st", "70", {"volume_edits": {"6.2": {"edit_shall": "Уровень шума ПК 2 — <значение, дБА>."}}})
    st3 = ready_state(r3)
    assert st3["incomplete"] and "<значение, дБА>" in st3["reason"], st3


# ─────────────── 5. мелочи причин и пометок ───────────────
def test_t9_5_reason_names_whole_picket_and_label():
    from pmoos.pipeline.block1_answers import not_ready_reason
    shall = "Протяженность участка 5,92 км (участок км 35+200 – км 41+120), ширина обочины – 1,5 м."
    a = {"answer": "Уточнено.", "edit_was": "Было.", "was_verified": True, "edit_shall": shall, "shall_unverified": True,
         "unsupported_numbers": ["120 (пикетаж км 41+120)"]}
    r = not_ready_reason(a)
    assert "пикетаж км 35+200 – км 41+120" in r and "120 (" not in r
    r = not_ready_reason(dict(a, edit_shall="Ширина — 1,5 м, конец участка км 41+120."))
    assert "пикетаж км 41+120" in r and ": 120" not in r
    r = not_ready_reason(dict(a, edit_shall="Служащих — 2, МОП — 3 чел.", unsupported_numbers=["2 (служащих — 2)"]))
    assert r.endswith("служащих — 2") and "2 (" not in r


def test_t9_5_number_label_spans():
    from pmoos.pipeline.volumes import number_label_spans
    t = "Служащих — 2, МОП: 2. Работы ведутся в 2 смены, 2 раза в сутки, см. табл. 2, п. 2."
    sp = number_label_spans(t, "2 (служащих — 2)")
    assert len(sp) == 1 and t[:sp[0][1]].endswith("Служащих — 2")
    sp = number_label_spans(t, "2 (МОП — 2)")
    assert len(sp) == 1 and t[:sp[0][1]].endswith("МОП: 2")
    p = "участок км 35+200 – км 41+120, далее"
    sp = number_label_spans(p, "120 (пикетаж км 41+120)")
    assert [p[s:e] for s, e in sp] == ["км 41+120"]
    assert number_label_spans(t, "2 чел") is None                         # метка без подписи — как раньше


@pytest.mark.parametrize("text", [
    "Перечень отходов будет представлен в таблице 5.10 с учетом уточненных ВОР.",                        # №75
    "Расчет рассеивания загрязняющих веществ будет представлен после получения данных.",                 # №11
])
def test_t9_5_promise_is_named_promise(text):
    from pmoos.pipeline.block1_answers import _shall_service
    assert _shall_service(text).startswith("обещание без текста правки"), _shall_service(text)


def test_t9_5_ellipsis_was_requisites_from_volume():
    from pmoos.pipeline import volumes as V
    vol = ("Раздел 5.3. Обоснование предельного количества накопления отходов произведено в соответствии с [Предельное "
           "количество накопления токсичных промышленных отходов (утв. Мингео СССР 01.02.85 г., Главной инспекцией РФ по "
           "регулированию использования и охране вод ССР 21.02.85 г. № 13-3005/178, Минздравом СССР 01.02.85 г. № 3209-85)]. "
           "Прочий текст.")
    was = ("Обоснование предельного количества накопления отходов … утв. Мингео СССР 01.02.85 г., Главной инспекцией РФ "
           "по регулированию использования и охране вод ССР 21.02.85 г.")
    shall = ("Обоснование предельного количества накопления отходов произведено по [Предельное количество накопления "
             "токсичных промышленных отходов (утв. Мингео СССР 01.02.85 г., Главной инспекцией РФ по регулированию "
             "использования и охране вод ССР 21.02.85 г. № 13-3005/178, Минздравом СССР 01.02.85 г. № 3209-85)].")
    assert V.was_windows(was, ["6.2"], {"6.2": vol}) and V.was_windows("Без многоточия.", ["6.2"], {"6.2": vol}) == []
    a = {"number": "43", "target_volumes": ["6.2"], "remark": "Обосновать предельное количество накопления отходов",
         "edit_was": was, "was_verified": True, "edit_shall": shall, "answer": "Уточнено обоснование.", "correction": "",
         "status": "accepted", "sources": [], "retrieved_sources": []}
    V._reflag("Т9y5", [a], {"6.2": vol})
    assert a["unsupported_entities_shall"] == [] and not a.get("answer_overclaims")
    # без многоточия реквизиты не из «было» — по-прежнему без источника (том ООС — не источник)
    b = dict(copy.deepcopy(a), edit_was=was.replace(" … ", " предельного "), unsupported_entities_shall=None)
    V._reflag("Т9y5", [b], {"6.2": vol})
    assert "№ 13-3005/178" in b["unsupported_entities_shall"]


def test_t9_5_answer_claims_added_documents_from_attachments():
    """№43: ответ «добавлены документы …: договор с полигоном, лицензия полигона», а документы — в перечне «что
    приложить» (их у программы нет) → приставка с этой причиной, а не с ложной «подтвердить реквизиты»."""
    from pmoos.pipeline.block1_answers import overclaim_reason
    a = {"answer": "В раздел ПМООС (том 6.2) добавлены документы, подтверждающие возможность размещения отходов на "
                   "полигоне: договор с полигоном, лицензия полигона.", "edit_was": "Текст тома.", "was_verified": True,
         "edit_shall": "Текст тома с уточнением порядка накопления отходов.", "attachments": ["Договор с полигоном",
                                                                                           "Лицензия полигона"]}
    r = overclaim_reason(a)
    assert r.startswith("приложить документы") and "Договор с полигоном" in r
    assert overclaim_reason(dict(a, attachments=[])) == ""
    # обещание приложить — не заявление о добавленных документах
    assert not overclaim_reason(dict(a, answer="Договор с полигоном будет приложен после получения.")).startswith(
        "приложить документы")
    # «стало» само утверждает добавленные копии писем — утверждение о документах
    from pmoos.pipeline.block1_answers import _shall_service
    assert _shall_service("В приложение 6 добавлены обновлённые копии писем.").startswith("утверждение о документах")
    assert _shall_service("Копии писем не приложены.") == ""


# ─────────────── 6. перепроверка категории и шаблонного задания ───────────────
_JUSTIFY = ("Обосновать принятую для источников выбросов в атмосферу и уровня шумового воздействия на период "
            "эксплуатации интенсивность движения автотранспортного потока. Том 6.1. п.3.3.2.")


def test_t9_6_recheck_category():
    from pmoos.pipeline.block1_answers import CALC_TASK_TEMPLATE, recheck_category
    a = {"remark": _JUSTIFY, "category": "Перерасчёт", "calc_task": CALC_TASK_TEMPLATE + _JUSTIFY[:300],
         "calc_numbers": ["2.5"], "unsupported_numbers": ["2,5 %", "2.5 (расчётное значение без расчёта)"]}
    assert recheck_category(a) == "dropped"
    assert a["category"] == "Правка по источникам" and a["calc_task"] == "" and a["calc_numbers"] == []
    assert a["unsupported_numbers"] == ["2,5 %"]
    # задание, написанное ИИ по существу, не трогаем (категория — по классификатору)
    b = {"remark": _JUSTIFY, "category": "Перерасчёт", "calc_task": "Пересчитать выбросы и шум по интенсивности."}
    assert recheck_category(b) == "cat" and b["calc_task"].startswith("Пересчитать")
    # стало расчётным, задания нет — шаблон
    c = {"remark": "Выполнить перерасчёт рассеивания с учётом выбросов ДЭС.", "category": "Доп. документы", "calc_task": ""}
    assert recheck_category(c) == "set" and c["calc_task"].startswith(CALC_TASK_TEMPLATE)
    assert recheck_category(c) == ""                                       # повторно — без изменений
    # категория из файла замечаний (не из списка программы) — не трогаем
    d = {"remark": _JUSTIFY, "category": "шум", "calc_task": ""}
    assert recheck_category(d) == "" and d["category"] == "шум"


def test_t9_6_reflag_drops_template_task_and_sets_new():
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline.block1_answers import CALC_TASK_TEMPLATE
    texts = {"6.1": "Раздел 3. Интенсивность движения — 5361 автомобилей в сутки. Прочий текст тома."}
    a = {"number": "10", "target_volumes": ["6.1"], "remark": _JUSTIFY, "category": "Перерасчёт", "status": "accepted",
         "calc_task": CALC_TASK_TEMPLATE + _JUSTIFY[:300], "answer": "Интенсивность обоснована данными ТКР.",
         "correction": "", "edit_was": "", "edit_shall": "Рост интенсивности принят 2,5 %/год.",
         "calc_numbers": ["2.5"], "unsupported_numbers": ["2.5 (расчётное значение без расчёта)"],
         "shall_unverified": True, "sources": [], "retrieved_sources": []}
    V._reflag("Т9y6", [a], texts)
    assert a["category"] == "Правка по источникам" and a["calc_task"] == "" and a["calc_numbers"] == []
    assert not any("расчётное" in x for x in a["unsupported_numbers"]) and a["shall_unverified"] is False
    # замечание стало расчётным, а задания не было: шаблон ставится, числа ИИ проверяются как при генерации
    b = dict(copy.deepcopy(a), number="3", remark="Выполнить перерасчёт рассеивания.", category="Доп. документы",
             edit_shall="Максимальная концентрация составит 0,4 мг/м3.", unsupported_numbers=[], calc_numbers=[])
    V._reflag("Т9y6", [b], texts)
    assert b["category"] == "Перерасчёт" and b["calc_task"].startswith(CALC_TASK_TEMPLATE)
    assert b["calc_numbers"] == ["0.4"] and b["shall_unverified"] is True


def test_t9_3_generation_calc_numbers_from_context(tmp_path, monkeypatch):
    """Сквозной _answer_pack со стабами поиска и ИИ: в расчётном ответе «на высоте 2 м» из фрагмента тома-адресата —
    не догадка, новый «0,42 м3/с» — догадка; «Нет расчётных задач» от ИИ — чисел «до расчёта» нет."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.projects import register_project
    register_project("Т9ген")
    pp = project_paths("Т9ген")
    pp["index_state"].write_text(json.dumps({"files": {
        "Раздел ПД №6_ООС_том 6.2.pdf": {"section": "OOS"}, "Раздел ПД №5_ПОС1_том 5.1.2.pdf": {"section": "POS"}}},
        ensure_ascii=False), encoding="utf-8")
    from pmoos.pipeline import block1_answers as B
    from pmoos.ingest.remarks import Remark
    vol = ("Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте 2 м («уровень дыхания») "
           "по программному комплексу УПРЗА «Эколог».")

    class _Retr:
        def __init__(self, cfg, **kw): pass
        def batch_search(self, project, queries, **kw):
            if kw.get("files"):
                f = kw["files"][0]
                return [[{"id": f + "#1", "text": vol, "payload": {"file": f, "loc": "стр. 30", "section": "OOS"}}]
                        for _ in queries]
            return [[{"id": "pos#1", "text": "Дизельная электростанция мощностью 30 кВт.",
                      "payload": {"file": "Раздел ПД №5_ПОС1_том 5.1.2.pdf", "loc": "стр. 9", "section": "POS"}}]
                    for _ in queries]
        def close(self): pass
    monkeypatch.setattr(B, "HybridRetriever", _Retr)
    calc_tasks = iter(["Пересчитать рассеивание с новым объёмом ГВС ДЭС", "Нет расчётных задач; уточнить данные"])

    def _batch_chat(cfg, jobs, **kw):
        return [{"ok": True, "result": {
            "answer": "Требуется пересчёт рассеивания.", "correction": "", "edit_location": "Том 6.2, п. 3",
            "edit_was": "Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте 2 м",
            "edit_shall": ("Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте 2 м "
                           "(«уровень дыхания»). Объём ГВС ДЭС — 0,42 м3/с."),
            "calc_task": next(calc_tasks), "attachments": [], "used_sources": [1], "confidence": "high",
            "missing_data": "", "volume_edits": {}}} for _ in jobs]
    monkeypatch.setattr(B, "batch_chat", _batch_chat)
    monkeypatch.setattr(B, "downstream", lambda project, codes: {"changed": [], "affected": []})
    monkeypatch.setattr(B, "explain_cascade", lambda *a, **k: "")
    from pmoos.config import load_config
    cfg = load_config()
    cfg.set("ai.json_repair_retry", False)
    remarks = [Remark(number="34", text="Выполнить перерасчёт рассеивания с учётом объёма ГВС ДЭС. Том 6.2."),
               Remark(number="35", text="Выполнить перерасчёт рассеивания с учётом объёма ГВС ДЭС. Том 6.2.")]
    a, b = B._answer_pack("Т9ген", cfg, "линейный", remarks, [], None)
    assert a["category"] == "Перерасчёт" and a["calc_numbers"] == ["0.42"] and a["shall_unverified"] is True
    assert "0.42 (расчётное значение без расчёта)" in a["unsupported_numbers"]
    assert b["calc_numbers"] == [] and not any("расчётное" in x for x in b["unsupported_numbers"])


def test_t9_5_docs_claim_not_about_references():
    """«Внесены ссылки на проектную документацию» (№73) и «включены в проектную документацию» — не о приложенных
    документах: причина «приложить документы» не ставится даже при перечне «что приложить»."""
    from pmoos.pipeline.block1_answers import _DOCS_ADDED_RX, _yo
    for t in ("Внесены ссылки на проектную документацию и нормативы.",
              "Мероприятия включены в проектную документацию.",
              "Сведения внесены в документацию раздела."):
        assert not _DOCS_ADDED_RX.search(_yo(t)), t
    for t in ("В раздел ПМООС добавлены документы, подтверждающие размещение отходов.",
              "Приложены копии лицензий перерабатывающих предприятий.",
              "Договор с полигоном приложен."):
        assert _DOCS_ADDED_RX.search(_yo(t)), t
