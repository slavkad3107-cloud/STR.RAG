# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — круг 4: вторая допроверка R3-01 … R3-05 (R_B\\ДОПРОВЕРКА_2_v063.md) и решение
координатора по R3-02. Главное условие: «вписан экспертом» — не слабее «от ИИ».

R3-01. Реквизит ИИ, который после правки эксперта стоит в поле в ДРУГОМ НАПИСАНИИ (лапки вместо ёлочек, «№77-О» слитно,
       «N» латиницей, прописные, дата словами или с годом из двух цифр, неразрывные пробелы и дефисы, перенос строки,
       латинские буквы-двойники), остаётся «от ИИ». Раньше запись сверялась с текстом ИИ дословной подстрокой.
R3-02. Реквизит «от ИИ», если он (в любом написании) есть в ЛЮБОМ тексте ИИ этого ответа: в тексте ответа, «исправлении»,
       «не хватает», «что приложить», задании расчётчику, «где», «было», верхнем «стало», правке по другому тому, «стало»
       ИИ до подстановок программы. «Вписан экспертом» — только то, чего ИИ в этом ответе не писал нигде. Замечание
       эксперта-заказчика, источники базы и другие ответы — не тексты ИИ этого ответа.
R3-03. Карточка и сдаточные на сбойном тексте с сотнями названий в кавычках: линейное время.
R3-04. В отказе по записи без подтверждения прежняя причина не оставляет хвоста.
R3-05. Строка ведомости о записи с меткой; слова у галочки «он назван выше» (строки с кнопкой стоят ниже).
Случаи test_r3*_rb_* — из правки проверяющего (R_B\\ПРЕДЛОЖЕНИЯ_v063_3.diff), остальные — соседние варианты."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest


def _best(run, arg, repeat=3):
    """Лучшее из repeat замеров времени run(arg), с."""
    out = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        run(arg)
        out.append(time.perf_counter() - t0)
    return min(out)


def _growth(run, small, big, ratio, floor=0.0, tries=3, repeat=3, what=""):
    """Третья допроверка (R4-07): тест на время устойчив к занятой машине, смысл тот же — время run(big) растёт не
    быстрее, чем в ratio раз от run(small) (либо меньше floor секунд). Каждое время — лучшее из repeat замеров; не
    уложилось — замер повторяется (до tries раз): случайный всплеск проходит со следующей попытки, настоящий перебор
    (×64 при длине ×8) не проходит ни разу."""
    seen = []
    for _ in range(tries):
        ta, tb = _best(run, small, repeat), _best(run, big, repeat)
        seen.append((round(ta, 4), round(tb, 4)))
        if tb < max(floor, ta * ratio):
            return ta, tb
    raise AssertionError(f"время растёт быстрее длины {what}: {seen}")


def _fast(run, limit, tries=3):
    """Лучшее из tries замеров времени run() меньше limit секунд."""
    best = _best(lambda _x: run(), None, tries)
    assert best < limit, best

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
REQ, ORG = "№ 77-О от 01.02.2025", "ООО «ЭкоТранс-Сервис»"
S = f"Отходы IV класса опасности передаются {ORG} по договору {REQ} на оказание услуг по обращению с отходами."
S_ED = S.replace("IV класса", "IV–V классов")                       # эксперт поправил другое слово
S0 = "Отходы IV класса опасности передаются специализированной организации по договору на оказание услуг по обращению с отходами производства."
AI_PH = "Отходы передаются ____ (уточнить) по договору на оказание услуг по обращению с отходами."
EXP = "Отходы передаются ООО «Чистый город» по договору № 15 от 10.03.2026 на оказание услуг по обращению с отходами."
EXP_ENTS = ["№ 15 от 10.03.2026", "ООО «Чистый город»"]
PRJ = "В63р4"


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


def _doc():
    from docx import Document
    d = Document()
    for t in ("1. Общие сведения", LONG, "5.3. Обращение с отходами", LONG, W, LONG):
        d.add_paragraph(t)
    return d


def _ans(shall=S, **kw):
    a = {"number": "1", "status": "accepted", "remark": "Указать организацию и договор на передачу отходов.",
         "edit_location": "Том 6.1, п. 5.3", "edit_was": W, "edit_shall": shall, "target_volumes": ["6.1"], "sources": [],
         "attachments": [], "was_verified": True, "answer": "В п. 5.3 тома 6.1 указаны организация и договор."}
    a.update(kw)
    return a


def _states(DW, a):
    return {c["ent"]: c["state"] for c in DW.requisite_checks(a)}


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


def _edited(text, ents, ai=S, **kw):
    """Ответ после правки эксперта в «стало»: текст ИИ поля сохранён, отметка «внести» стоит."""
    base = dict(status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": ai},
                unsupported_entities_shall=ents, force_apply={"6.1": True})
    base.update(kw)
    return _ans(text, **base)


# ───────────── R3-01: тот же реквизит ИИ в другом написании ─────────────
RETYPED = [
    # правка проверяющего: 10 написаний
    (S_ED.replace("«", '"').replace("»", '"'), [REQ, 'ООО "ЭкоТранс-Сервис"']),                    # лапки вместо ёлочек
    (S_ED.replace("№ 77-О", "№77-О"), ["№77-О от 01.02.2025", ORG]),                               # слитно
    (S_ED.replace("№ 77-О", "N 77-О"), ["N 77-О от 01.02.2025", ORG]),                             # латинская N
    (S_ED.replace("ЭкоТранс-Сервис", "ЭКОТРАНС-СЕРВИС"), [REQ, "ООО «ЭКОТРАНС-СЕРВИС»"]),          # прописные
    (S_ED.replace("ЭкоТранс-Сервис", "Экотранс-Сервис"), [REQ, "ООО «Экотранс-Сервис»"]),          # строчная буква
    (S_ED.replace("ЭкоТранс-Сервис", "ЭкоТранс Сервис"), [REQ, "ООО «ЭкоТранс Сервис»"]),          # без дефиса
    (S_ED.replace("ЭкоТранс-Сервис", "ЭкоТранс–Сервис").replace("77-О", "77–О"), ["№ 77–О от 01.02.2025", "ООО «ЭкоТранс–Сервис»"]),
    (S_ED.replace(REQ, "№ 77-О от 1 февраля 2025 г."), ["№ 77-О от 1 февраля 2025", ORG]),         # дата словами
    (S_ED.replace(REQ, "№ 77-О от 02.02.2025"), ["№ 77-О от 02.02.2025", ORG]),                    # номер ИИ с другой датой
    (S_ED.replace("«", '"').replace("»", '"').replace("№ 77-О", "№77-О"), ["№77-О от 01.02.2025", 'ООО "ЭкоТранс-Сервис"']),
    # соседние написания
    (S_ED.replace("№ 77-О", "No 77-О"), ["No 77-О от 01.02.2025", ORG]),                           # «No»
    (S_ED.replace("№ 77-О", "N77-О"), ["N77-О от 01.02.2025", ORG]),                               # «N77-О» слитно
    (S_ED.replace("01.02.2025", "01.02.25"), ["№ 77-О от 01.02.25", ORG]),                         # год из двух цифр
    (S_ED.replace("01.02.2025", "1.02.2025"), ["№ 77-О от 1.02.2025", ORG]),                       # день без нуля
    (S_ED.replace("01.02.2025", "01.02.2025 г."), [REQ, ORG]),                                     # «г.» после года
    (S_ED.replace("01.02.2025", "01.02.2025 года"), [REQ, ORG]),
    (S_ED.replace("№ 77-О от 01", "№ 77‑О от 01").replace("ООО «ЭкоТранс-Сервис»", "ООО «ЭкоТранс‑Сервис»"),
     ["№ 77‑О от 01.02.2025", "ООО «ЭкоТранс‑Сервис»"]),                  # неразрывные пробелы и дефисы
    (S_ED.replace("№ 77-О от", "№ 77-О\nот").replace("ООО «", "ООО\n«"), ["№ 77-О\nот 01.02.2025", "ООО\n«ЭкоТранс-Сервис»"]),   # перенос строки
    (S_ED.replace("77-О", "77-O"), ["№ 77-O от 01.02.2025", ORG]),                                 # латинская «O» в номере
    (S_ED.replace("ЭкоТранс", "ЭкоTранс"), [REQ, "ООО «ЭкоTранс-Сервис»"]),                        # латинская «T» в названии
    (S_ED.replace(REQ, "от 01.02.2025 № 77-О"), ["от 01.02.2025 № 77-О", ORG]),                    # дата перед номером
    (S_ED.replace(REQ, "№ 77-О"), ["№ 77-О", ORG]),                                                # только номер
    (S_ED.replace("ООО «ЭкоТранс-Сервис»", "обществу «ЭкоТранс-Сервис»"), [REQ, "«ЭкоТранс-Сервис»"]),   # другая форма
]


@pytest.mark.parametrize("text,ents", RETYPED)
def test_r301_retyped_ai_requisite_stays_ai(DW, text, ents):
    """Запись ИИ в другом написании — «от ИИ»: по отметке «внести» в том не идёт, совет — «реквизит верен»."""
    a = _edited(text, ents)
    assert set(_states(DW, a).values()) == {"ai"} and len(_states(DW, a)) == len(ents), _states(DW, a)
    e = DW.plan_corrections(_doc(), [a], "6.1")[0][0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced"), e
    assert "реквизит верен" in e["hint"] and "вписаны экспертом" not in e["hint"], e["hint"]
    # в «стало» строки (ручной файл) записи ИИ заменены заглушкой, какое бы написание ни было
    flat = re.sub(r"[\s ‑–-]+", "", e["shall"]).lower().replace("t", "т").replace("o", "о")
    assert "экотранс" not in flat and "77о" not in flat, e["shall"]


@pytest.mark.parametrize("ai,text,ents", [
    # в тексте ИИ номер стоял без знака «№», эксперт его поставил: приметный номер — тот же
    (S.replace("№ 77-О", "77-О"), S_ED, [REQ, ORG]),
    # короткий номер без «№», но с той же датой одной записью
    (S.replace(REQ, "15 от 10.03.2026"), S_ED.replace(REQ, "№ 15 от 10.03.2026"), ["№ 15 от 10.03.2026", ORG]),
    (S.replace(REQ, "от 10.03.2026 № 15"), S_ED.replace(REQ, "№ 15 от 10 марта 2026 г."), ["№ 15 от 10 марта 2026", ORG]),
    # название в тексте ИИ стояло без кавычек или в «“…”», эксперт поставил ёлочки
    (S.replace("ООО «ЭкоТранс-Сервис»", "ООО ЭкоТранс-Сервис"), S_ED, [REQ, ORG]),
    (S.replace("«ЭкоТранс-Сервис»", "“ЭкоТранс-Сервис”"), S_ED, [REQ, ORG]),
    # дата без номера и шифр документа
    (S.replace(REQ, "б/н от 1 февраля 2025 г."), S_ED.replace(REQ, "б/н от 01.02.2025"), ["01.02.2025", ORG]),
    (S.replace(REQ, "б/н от 01.02.2025"), S_ED.replace(REQ, "б/н от 01.02.25"), ["01.02.25", ORG]),
    (S.replace(REQ, "шифр 116-25С-ИЭИ"), S_ED.replace(REQ, "шифр 116‑25с‑ИЭИ"),
     ["116‑25с‑ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)", ORG]),
])
def test_r301_same_record_written_differently_in_ai_text(DW, ai, text, ents):
    a = _edited(text, ents, ai=ai)
    st = _states(DW, a)
    assert len(st) == len(ents) and set(st.values()) == {"ai"}, (st, ai)
    assert not any(DW._entity_in(x, ai) for x in ents if x != ORG) or "ООО ЭкоТранс" in ai or "“" in ai   # дословно записи в тексте ИИ нет


def test_r301_changed_record_is_expert(DW):
    """Контроль: запись, которую эксперт ИЗМЕНИЛ по существу (другой номер, другое название) или вписал сам, — его: число
    «15» в тексте ИИ номером «№ 15» не считается, слова названия вразбивку — не название."""
    ai = S + " Глубина 15 м, п. 15 таблицы, срок до 15.03.2026; чистый грунт вывозится в город."
    for text, ents in ((EXP, EXP_ENTS),
                       (S_ED.replace("77-О", "78-О"), ["№ 78-О от 01.02.2025"]),                  # новый номер при дате ИИ
                       (S_ED.replace("ЭкоТранс-Сервис", "ЭкоТранс-Логистик"), ["ООО «ЭкоТранс-Логистик»"]),
                       (S_ED.replace("ЭкоТранс-Сервис", "Эко-Транс-Сервис"), ["ООО «Эко-Транс-Сервис»"]),
                       (S_ED.replace(REQ, "№ 7 от 01.03.2025"), ["№ 7 от 01.03.2025"])):
        a = _edited(text, ents, ai=ai)
        st = _states(DW, a)
        assert all(st.get(x) == "expert" for x in ents), (text, st)
    a = _edited(EXP, EXP_ENTS, ai=AI_PH, answer="Глубина заложения 15 м; чистый грунт вывозится; п. 15 таблицы 5.", correction=S0,
                attachments=["Договор на вывоз отходов"])
    e = DW.plan_corrections(_doc(), [a], "6.1")[0][0]
    assert e["mode"] == "replace" and e.get("forced") and e["shall"] == EXP and DW.B_KEPT_REASON in e["forced_warn"], e


def test_r301_cores_and_in_ai_units(DW):
    assert DW._req_cores(ORG) == [("name", "экотранс сервис")] == DW._req_cores('ООО "ЭКОТРАНС–СЕРВИС"')
    assert DW._req_cores("ООО «ЭкоTранс-Сервис»") == [("name", "экотранс сервис")]                 # латинская T
    for x in (REQ, "№77‑О от 1 февраля 2025", "N 77-О от 01.02.25", "No. 77-O от 1.02.2025", "от 01.02.2025 № 77-О",
              "№ 77-О\nот 01.02.2025"):
        c = dict(DW._req_cores(x))
        assert c["num"] == "77 о" and "1 февраля 2025" in c["date"].split("|") and "rec" not in c, (x, c)
    assert dict(DW._req_cores("№ пр-05-6132 от 08.12.2025 (номер есть в источниках, но у другого органа: росавиация)"))["num"] == "пр 05 6132"
    assert dict(DW._req_cores("N пр-05-6132"))["num"] == "пр 05 6132" and DW._req_cores("N п/п") == [("rec", "n п п")]
    assert DW._req_cores("01.02.2025")[0][0] == "date" and DW._req_cores("116-25С-ИЭИ") == [("rec", "116 25с иэи")]
    assert DW._req_cores("") == [] and DW._req_cores("«»") != [("name", "")]
    # номер — только как номер документа («№ 15») либо с той же датой, а не любое число «15»
    assert DW._req_in_ai("№ 15 от 10.03.2026", ["Глубина 15 м, п. 15 таблицы, 15.03.2026."]) is False
    assert DW._req_in_ai("№ 15 от 10.03.2026", ["по договору №15 от 01.01.2020"]) is True
    assert DW._req_in_ai("№ 15 от 10.03.2026", ["по договору 15 от 10 марта 2026 г."]) is True
    assert DW._req_in_ai("№ 15 от 10.03.2026", ["15 листов. Письмо от 10.03.2026 получено."]) is False
    assert DW._req_in_ai("01.02.2025", ["письмо от 1 февраля 2025 г."]) is True and DW._req_in_ai("01.02.2025", ["от 02.02.2025"]) is False
    assert DW._req_in_ai("01.02.25", ["письмо от 01.02.2025"]) is True
    assert DW._req_in_ai("ООО «Чистый город»", ["Город чистый, отходы вывозит ООО «Город»."]) is False
    assert DW._req_in_ai(ORG, ["x", None, 5, ""]) is False and DW._req_in_ai(ORG, []) is False
    # длинный текст готовится один раз (память по объекту строки) и не путается с другим текстом
    big = ("Отходы передаются по договору. " * 200) + ORG
    assert DW._req_in_ai(ORG, [big]) and DW._req_in_ai('ООО "ЭКОТРАНС СЕРВИС"', [big]) and not DW._req_in_ai("ООО «Другая»", [big])
    assert not DW._req_in_ai(ORG, [big[:-len(ORG)] + "ООО «Иная»"])


# ───────────── R3-02: реквизит ИИ из другого текста ИИ этого ответа ─────────────
MOVED = [
    {"answer": f"Отходы передаются {ORG} по договору {REQ}; сведения внесены в п. 5.3."},          # из текста ответа ИИ
    {"correction": S},                                                                                # из «исправления» ИИ
    {"attachments": [f"Договор {REQ} с {ORG}"]},                                                     # из «что приложить»
    {"missing_data": f"Копия договора {REQ} с {ORG}"},                                               # из «не хватает»
    {"calc_task": f"Рассчитать объём отходов, передаваемых {ORG} по договору {REQ}."},              # задание расчётчику
    {"edit_was_unverified": f"Отходы передаются {ORG} по договору {REQ}."},                          # «было» ИИ без подтверждения
    {"edit_shall_ai": S},                                                                             # «стало» ИИ до подстановок
    {"volume_edits": {"6.2": {"edit_shall": S, "edit_was": W, "edit_location": "Том 6.2, п. 5.3"}}},  # правка по другому тому
    {"volume_edits": {"6.2": {"edit_shall": S0, "edit_shall_ai": S, "edit_was": W, "edit_location": "Том 6.2, п. 5.3"}}},
    {"answer": f'Отходы передаются ООО "ЭКОТРАНС СЕРВИС" (договор N77-О от 1 февраля 2025 г.).'},   # и в другом написании
]


@pytest.mark.parametrize("kw", MOVED)
def test_r302_requisite_moved_from_other_ai_text_stays_ai(DW, kw):
    """Текст ИИ поля «стало» реквизита не содержал (или был пуст) — эксперт перенёс его из соседнего текста ИИ ответа."""
    a = _edited(S, [REQ, ORG], ai="" if "correction" in kw else S0, **kw)
    assert _states(DW, a) == {REQ: "ai", ORG: "ai"}, (kw, _states(DW, a))
    e = DW.plan_corrections(_doc(), [a], "6.1")[0][0]
    assert e["mode"] == "manual" and e.get("force_failed") and "ЭкоТранс" not in e["shall"] and "реквизит верен" in e["hint"], e


@pytest.mark.parametrize("name,ai_val,cur_val", [
    ("answer", f"Отходы передаются {ORG} по договору {REQ}.", "Сведения приведены в п. 5.3."),
    ("correction", S, "Правка внесена."),
    ("missing_data", f"Копия договора {REQ} с {ORG}", ""),
    ("attachments", f"Договор {REQ} с {ORG}", ["Договор на вывоз отходов"]),
    ("edit_location", f"Том 6.1, п. 5.3 (договор {REQ} с {ORG})", "Том 6.1, п. 5.3"),
])
def test_r302_other_field_edited_by_expert(DW, name, ai_val, cur_val):
    """Соседнее поле правил и сам эксперт. Текст ИИ этого поля сохранён (ai_text, пишет edit_answer) — сверка с ним: реквизит
    ИИ остаётся «от ИИ», даже если эксперт стёр его из поля. Текста ИИ нет (поле правлено до этой версии) — отличить слова
    эксперта от слов ИИ нельзя: нынешний текст поля считается текстом ИИ."""
    ex = ["edit_shall", name]
    # эксперт стёр реквизит из соседнего поля, текст ИИ сохранён → «от ИИ»
    a = _edited(S, [REQ, ORG], ai=S0, expert_fields=ex, ai_text={name: ai_val}, **{name: cur_val})
    assert _states(DW, a) == {REQ: "ai", ORG: "ai"}, name
    # в поле сейчас стоит реквизит, текста ИИ поля нет (старая правка) → «от ИИ»
    cur2 = [ai_val] if name == "attachments" else ai_val
    b = _edited(S, [REQ, ORG], ai=S0, expert_fields=ex, **{name: cur2})
    assert _states(DW, b) == {REQ: "ai", ORG: "ai"}, name
    # эксперт сам вписал свой реквизит и в соседнее поле, и в «стало»; в сохранённых текстах ИИ его нет → «вписан экспертом»
    own = f"Договор {EXP_ENTS[0]} с {EXP_ENTS[1]}"
    c = _edited(EXP, EXP_ENTS, ai=AI_PH, expert_fields=ex, ai_text={name: "Сведения приведены."},
                **{name: [own] if name == "attachments" else own})
    assert _states(DW, c) == {EXP_ENTS[0]: "expert", EXP_ENTS[1]: "expert"}, name
    # то же без сохранённого текста ИИ соседнего поля → лишнее нажатие «реквизит верен», не обход
    d = _edited(EXP, EXP_ENTS, ai=AI_PH, expert_fields=ex, **{name: [own] if name == "attachments" else own})
    assert set(_states(DW, d).values()) == {"ai"}, name


def test_r302_not_ai_texts_of_this_answer(DW):
    """Замечание эксперта-заказчика, фрагменты источников базы и ДРУГОЙ ответ — не тексты ИИ этого ответа: реквизит оттуда,
    вписанный экспертом в «стало», не становится «от ИИ» (а сторож такой реквизит из замечания и источников и не называет)."""
    src = [{"file": "ИЭИ.pdf", "loc": "стр. 5", "snippet": f"Договор {REQ} заключён с {ORG} на вывоз отходов."}]
    a = _edited(S, [REQ, ORG], ai=S0, remark=f"Указать договор {REQ} с {ORG} на передачу отходов.", sources=src,
                retrieved_sources=src, cascade_text=f"{ORG} {REQ}", overclaim_reason=f"{ORG} {REQ}",
                unsupported_entities=[REQ, ORG], unsupported_requisites=[ORG], review_flags=[ORG, REQ])
    assert _states(DW, a) == {REQ: "expert", ORG: "expert"}
    texts = DW._req_ai_texts(a, "edit_shall")
    assert not any("ЭкоТранс" in t for t in texts) and S0 in texts, texts
    # сторож: реквизит из замечания и из источника не помечается вовсе
    from pmoos.pipeline import volumes as V
    base = src[0]["snippet"] + " Проектом предусмотрены мероприятия по охране окружающей среды." * 5
    assert DW._novel_entities(S, a["remark"]) == []
    assert DW._novel_entities(S, "Указать организацию.", extra_key=DW._alnum_key(base), extra_tokens=V.tok_norm(base), extra_text=base) == []
    # другой ответ с этим реквизитом в тексте ИИ — на состояние этого ответа не влияет
    other = _ans(S, number="2", answer=f"{ORG}, договор {REQ}")
    assert _states(DW, _edited(S, [REQ, ORG], ai=S0)) == {REQ: "expert", ORG: "expert"} and other["number"] == "2"


def test_r302_ai_texts_unit(DW):
    """_req_ai_texts: проверяемое поле — только сохранённым текстом ИИ; поле эксперта с текстом ИИ — только им; мусор в
    полях файл не роняет."""
    a = _ans("НЫНЕШНЕЕ", answer="ОТВЕТ", correction="ИСПР", missing_data="НЕХВАТ", calc_task="РАСЧ", attachments=["ПРИЛ1", "ПРИЛ2"],
             edit_was_unverified="БЫЛОИИ", edit_shall_ai="СТАЛОИИ",
             volume_edits={"6.2": {"edit_shall": "ТОМ62", "edit_shall_ai": "ТОМ62ИИ", "edit_was": "БЫЛО62", "edit_location": "ГДЕ62"}},
             expert_fields=["edit_shall", "answer", "volume_edits.6.2.edit_shall", "missing_data"],
             ai_shall={"edit_shall": "ИИСТАЛО", "volume_edits.6.2.edit_shall": "ИИТОМ62"}, ai_text={"answer": "ИИОТВЕТ"})
    t = DW._req_ai_texts(a, "edit_shall")
    for x in ("ИИСТАЛО", "ИИТОМ62", "ИИОТВЕТ", "ИСПР", "НЕХВАТ", "РАСЧ", "ПРИЛ1", "ПРИЛ2", "БЫЛОИИ", "СТАЛОИИ", "ТОМ62ИИ", "БЫЛО62", "ГДЕ62"):
        assert x in t, (x, t)
    assert "НЫНЕШНЕЕ" not in t and "ОТВЕТ" not in t and "ТОМ62" not in t          # поля эксперта с сохранённым текстом ИИ
    # правка по тому: верхнее «стало» — текст ИИ (эксперт его не правил); у ответа для тома оно лежит в _top_shall
    b = _ans("ВЕРХ", volume_edits={"6.1": {"edit_shall": "ТОМ61"}}, expert_fields=["volume_edits.6.1.edit_shall"],
             ai_shall={"volume_edits.6.1.edit_shall": "ИИТОМ61"})
    assert "ВЕРХ" in DW._req_ai_texts(b, "volume_edits.6.1.edit_shall") and "ТОМ61" not in DW._req_ai_texts(b, "volume_edits.6.1.edit_shall")
    b2 = dict(b, edit_shall="ТОМ61", _top_shall="ВЕРХ")
    assert "ВЕРХ" in DW._req_ai_texts(b2, "volume_edits.6.1.edit_shall") and "ТОМ61" not in DW._req_ai_texts(b2, "volume_edits.6.1.edit_shall")
    for junk in ({"ai_text": "x"}, {"ai_text": {"answer": None}}, {"expert_fields": "edit_shall"}, {"volume_edits": ["x"]},
                 {"attachments": "одна строка"}, {"attachments": [None, 5, ["x"]]}, {"answer": None}):
        assert isinstance(DW._req_ai_texts(_ans(S, **junk), "edit_shall"), list), junk
    assert DW._req_ai_texts(None) == [] and DW._req_ai_texts({}) == []


def test_r302_real_flow_edit_answer_and_volume_answers():
    """Настоящим порядком (правка проверяющего). (1) Верхнее «стало» ИИ с выдумкой эксперт вставил в правку по тому: запись
    берёт верхнее поле из _top_shall — отказ. (2) Эксперт поправил текст ответа ИИ (текст ИИ сохранён в ai_text) и перенёс
    из него реквизит в «стало» — «от ИИ», отказ; свой реквизит — вносится. (3) «Сохранить» без изменений ai_text не создаёт;
    вторая правка поля сохранённый текст ИИ не трогает; перепроверка его не стирает."""
    from docx import Document
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B

    def write(src):
        outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
        return "\n".join(p.text for p in Document(str(outs[0])).paragraphs), DW.last_report(PRJ)["volumes"][0]["rows"][0]
    pp, src = _project([_ans(S, volume_edits={"6.1": {"edit_shall": S0, "edit_was": W, "edit_location": "Том 6.1, п. 5.3"}})])
    B.reverify_answers_locked(PRJ)
    B.edit_answer(PRJ, "1", {"volume_edits": {"6.1": {"edit_shall": S}}})
    SV.set_force_apply(PRJ, "1", "6.1", True)
    a = _cur(pp)
    assert a["ai_shall"] == {"volume_edits.6.1.edit_shall": S0} and "edit_shall" not in a["expert_fields"]
    assert {c["ent"]: c["state"] for c in DW.requisite_checks(a)} == {REQ: "ai", ORG: "ai"}
    body, row = write(src)
    assert "ЭкоТранс" not in body and W in body and row["mode"] == "manual" and "реквизит верен" in row["note"], row
    # (2)
    ans0 = f"Отходы передаются {ORG} по договору {REQ}; сведения внесены в п. 5.3."
    pp, src = _project([_ans(S0, answer=ans0, attachments=[f"Договор {REQ}"])])
    B.reverify_answers_locked(PRJ)
    B.edit_answer(PRJ, "1", {"answer": ans0, "edit_shall": "  " + S0 + " \n", "attachments": [f"Договор {REQ}"]})    # (3) без изменений
    assert "ai_text" not in _cur(pp) and "ai_shall" not in _cur(pp)
    B.edit_answer(PRJ, "1", {"answer": ans0.replace("сведения внесены", "сведения приведены"), "attachments": ["Договор на вывоз"]})
    a = _cur(pp)
    assert a["ai_text"] == {"answer": ans0, "attachments": f"Договор {REQ}"} and "ai_shall" not in a
    B.edit_answer(PRJ, "1", {"answer": "Сведения приведены в п. 5.3.", "edit_shall": S})
    SV.set_force_apply(PRJ, "1", "6.1", True)
    B.reverify_answers_locked(PRJ)
    a = _cur(pp)
    assert a["ai_text"] == {"answer": ans0, "attachments": f"Договор {REQ}"} and a["ai_shall"] == {"edit_shall": S0}
    assert {c["ent"]: c["state"] for c in DW.requisite_checks(a)} == {REQ: "ai", ORG: "ai"}
    body, row = write(src)
    assert "ЭкоТранс" not in body and row["mode"] == "manual", row
    B.edit_answer(PRJ, "1", {"edit_shall": EXP})
    body, row = write(src)
    assert EXP in body and row["mode"] == "replace", row


def test_r302_real_flow_retyped_goes_nowhere_without_confirmation():
    """Настоящим порядком (проба проверяющего n11, худший случай): эксперт поправил «IV» → «IV–V», а обе записи ИИ после
    вставки стоят в другом написании (лапки и «№77-О») + отметка: на 02d53cd — «заменено», выдумка ИИ в теле тома; теперь —
    отказ. После «реквизит верен» у обеих записей — вносится с предупреждением."""
    from docx import Document
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    new = S_ED.replace("«", '"').replace("»", '"').replace("№ 77-О", "№77-О")
    pp, src = _project([_ans(S)])
    B.reverify_answers_locked(PRJ)
    B.edit_answer(PRJ, "1", {"edit_shall": new})
    SV.set_force_apply(PRJ, "1", "6.1", True)
    a = _cur(pp)
    st = {c["ent"]: c["state"] for c in DW.requisite_checks(a)}
    assert len(st) == 2 and set(st.values()) == {"ai"}, st
    outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
    body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    row = DW.last_report(PRJ)["volumes"][0]["rows"][0]
    assert "ЭкоТранс" not in body and "77-О" not in body and W in body and row["mode"] == "manual", row
    assert a.get("answer_overclaims") or "реквизит верен" in row["note"], row["note"]
    for x in st:
        SV.set_requisite_confirmed(PRJ, "1", x, True)
    outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
    body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    row = DW.last_report(PRJ)["volumes"][0]["rows"][0]
    assert new in body and row["mode"] == "replace" and DW.B_CONF_REASON in row["note"], row


# ───────────── R3-03: сбойный текст с сотнями названий и сущностей — линейное время ─────────────
UNIT = "Расчёт выполнен с использованием раздела {a}.{b} «Методического пособия по расчёту выбросов дорожной техники номер {i}». "
BASE = "Проектом предусмотрены мероприятия по охране окружающей среды."


def _titles_text(n):
    return "".join(UNIT.format(a=i % 9, b=i % 7, i=i) for i in range(n))


def _novel(DW, text):
    from pmoos.pipeline import volumes as V
    return DW._novel_entities(text, "Указать методику.", extra_key=DW._alnum_key(BASE), extra_tokens=V.tok_norm(BASE), extra_text=BASE)


def test_r303_rb_many_fabricated_titles_capped(DW):
    """Названия, которые отличаются только цифрами, сверяются одной проверкой — предел дорогих проверок их не ограничивал
    (1098 сущностей на 240 тыс. знаков). Теперь: не больше _B63_MAX_TITLES названий, дальше — «реквизиты в части текста
    не проверены»; обычный ответ с несколькими выдуманными названиями — без предела."""
    ents = _novel(DW, _titles_text(900))
    titles = [e for e in ents if e.startswith("название документа")]
    assert len(titles) == DW._B63_MAX_TITLES and DW.B_LONG_LABEL in ents, (len(titles), ents[-2:])
    e5 = _novel(DW, _titles_text(5))
    assert len([e for e in e5 if e.startswith("название документа")]) == 5 and DW.B_LONG_LABEL not in e5
    e59 = _novel(DW, _titles_text(59))
    assert len([e for e in e59 if e.startswith("название документа")]) == 59 and DW.B_LONG_LABEL not in e59


def test_r303_card_and_deliverables_time_linear(DW):
    """Карточка (заглушки у галочки, строки «реквизит верен», записи без подтверждения) и сдаточные на сбойном «стало» с
    сотнями названий в кавычках: время растёт не быстрее длины (на 02d53cd 240 тыс. знаков — 52 + 25 с на ответ; main —
    0,7 с). И с текстом ИИ, сохранённым при правке эксперта (сверка каждой записи со всеми текстами ИИ)."""
    from pmoos.output import answers_table as AT

    def card(n):                                                      # 500 и 2000 — ≈ 60 и 240 тыс. знаков
        text = _titles_text(n)
        ents = _novel(DW, text)
        return text, {"number": "1", "status": "accepted", "edit_shall": text, "edit_was": "", "target_volumes": ["6.1"],
                      "remark": "", "unsupported_entities_shall": ents, "unsupported_entities": ents}

    def show(ta):
        text, a = ta
        DW.force_shall_placeholders(a)
        DW.requisite_checks(a)
        DW.force_shall_blocked(a)
        AT.mark_text(text, a)
    _ta, tb = _growth(show, card(500), card(2000), ratio=12, floor=4.0, repeat=1)
    assert tb < 30.0, tb
    # организации (их сторож заменяет заглушками): 250 записей × тексты ИИ ответа — без «записи × длина»
    orgs = "".join(f"Отходы передаются ООО «ЭкоТранс-{i}» по договору на вывоз. " for i in range(250))
    ents = [f"ООО «ЭкоТранс-{i}»" for i in range(250)]
    pad = "Текст ответа ИИ о мероприятиях по охране окружающей среды. "

    def states(k):                                                    # 200 и 1600 — тексты ИИ ≈ 12 и 95 тыс. знаков каждый
        a = _edited(orgs, ents, ai=pad * k, answer=pad * k, correction=pad * k, calc_task=pad * k + "ООО «ЭкоТранс-7»")
        st = _states(DW, a)
        assert st["ООО «ЭкоТранс-7»"] == "ai" and st["ООО «ЭкоТранс-8»"] == "expert" and len(st) == 250
    _ta, tb = _growth(states, 200, 1600, ratio=12, floor=4.0, repeat=1)
    assert tb < 30.0, tb
    # _entity_in на длинном тексте: 400 сущностей × 300 тыс. знаков — доли секунды
    big = _titles_text(900) * 3

    def many():
        assert not any(DW._entity_in(f"ООО «Выдумка-{i}»", big) for i in range(400)) and DW._entity_in("номер 17»", big)
    _fast(many, 5.0)


M_LAB_O = "№ пр-05-6132 от 08.12.2025 (номер есть в источниках, но у другого органа: министерство природных ресурсов)"
M_LAB_T = "№ 273 (название акта не совпадает: в справочнике — «Методы расчётов рассеивания выбросов вредных загрязняющих веществ»)"
M_ENTS = [ORG, REQ, M_LAB_O, "№ 7794 от 04.12.2025 (дата не подтверждена)", M_LAB_T,
          "116-25С-ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)", "Приказ Минприроды России от 05.09.2017 № 273",
          "название документа «Методике расчёта выбросов от неорганизованных источников в промышленности стро»", "СП 999.1325800.2031",
          "ФЗ № 777-ФЗ", "Протокол № 0456/23-01 от 03.03.2023", "лицензия № 12345-2023"]
M_UNITS = [
    f"Отходы передаются {ORG} по договору {REQ} на вывоз.",
    "Согласно письму Росавиации № пр-05-6132 от 08.12.2025 ограничений нет; справка № 7794 от 04.12.2025 приложена.",
    "Нормативы — по Методическим рекомендациям (МРР-2017, Приказ Минприроды России от 05.09.2017 № 273), отчёт 116-25С-ИЭИ.",
    "Выбросы — по «Методике расчёта выбросов от неорганизованных источников в промышленности строительных материалов», СП 999.1325800.2031.",
    "Учтены ФЗ № 777-ФЗ и Протокол № 0456/23-01 от 03.03.2023, лицензия № 12345-2023.",
    "Приказ Минприроды России от 05.09.2017 № 273 [⚠ нет в источниках] действует.",
    "Проектом предусмотрены мероприятия по охране окружающей среды в период строительства и эксплуатации объекта.",
]


def test_r303_marks_in_long_text_same_as_per_sentence(DW):
    """Пометки в сдаточных ставятся в рабочем окне текста (а не копированием всего текста на каждую пометку). Свойство,
    которое окно обязано сохранить: пометки в длинном тексте — те же, что в каждой его фразе по отдельности (все виды
    пометок, заглушки, уже стоящая пометка, подтверждённые записи; редкие и частые места — по обе стороны границ окна)."""
    import random
    from pmoos.output import answers_table as AT
    assert AT._MARK_LEFT >= 600 and AT._MARK_LOOK >= 4 * AT._MARK_LEFT
    conf = DW.req_keys(DW.req_text(M_UNITS[0]), ORG) + DW.req_keys(DW.req_text(M_UNITS[1]), M_LAB_O)
    for seed in (1, 2):
        rnd = random.Random(seed)
        seq = []
        for _ in range(220):
            seq.append(rnd.choice(M_UNITS))
            if rnd.random() < 0.06:
                seq += [M_UNITS[-1]] * rnd.randint(20, 200)             # длинный промежуток без пометок
        text = " ".join(seq)
        assert len(text) > 3 * AT._MARK_LOOK
        for st, extra in (("accepted", {}), ("edited", {}), ("accepted", {"confirmed_requisites": conf})):
            a = dict({"number": "1", "status": st, "unsupported_entities": M_ENTS, "unsupported_entities_shall": M_ENTS}, **extra)
            whole = AT.mark_text(text, a)
            parts = " ".join(AT.mark_text(u, a) for u in seq)
            assert whole == parts, (seed, st, bool(extra), len(whole), len(parts))
            assert whole.count("[⚠") > 150
    # одна фраза и пустой текст — как раньше
    a = {"number": "1", "status": "accepted", "unsupported_entities": M_ENTS}
    assert AT.mark_text(M_UNITS[2], a).count("[⚠ нет в источниках; название акта не совпадает") == 1
    assert AT.mark_text("", a) == "" and AT.mark_text(M_UNITS[-1], a) == M_UNITS[-1]


def test_r303_occurrences_same_as_pairwise_check():
    """Места сущностей без перекрытий: поиск соседей делением пополам даёт то же, что прежняя сверка каждого места со всеми
    принятыми (длинная форма раньше вложенной: «Протокол № 12 от …» раньше «№ 12 от …» и «№ 12»)."""
    import random
    from pmoos.output import answers_table as AT

    def pairwise(t, ents):
        occ = []
        for v in sorted({v for e in ents for v in AT._variants(e)}, key=len, reverse=True):
            for s, e, p, kind in AT._ent_spans(t, v):
                if not any(s < oe and os_ < e for os_, oe, _p, _k in occ):
                    occ.append((s, e, p, kind))
        return sorted(occ)
    ents = M_ENTS + ["Протокол № 12 от 03.03.2023", "№ 12 от 03.03.2023", "№ 123", "ООО «ЭкоТех»", "ЭкоТех»", "ст. 87", "Том 1", "Том 1.2"]
    units = M_UNITS + ["Протокол № 12 от 03.03.2023 и протокол № 12; № 123 и № 1234.", "ООО «ЭкоТех» и АО «ЭкоТех», ст. 87, ст. 871.",
                       "Том 1, Том 1.2 и Том 12; № 12 от 03.03.2023 г."]
    for seed in range(4):
        rnd = random.Random(seed)
        t = " ".join(rnd.choice(units) for _ in range(300))
        got = AT._occurrences(t, ents)
        assert got == pairwise(t, ents) and len(got) > 300
        assert all(got[i][1] <= got[i + 1][0] for i in range(len(got) - 1))        # места не пересекаются
    assert AT._occurrences("", ents) == [] and AT._occurrences("текст без сущностей", ents) == []


def test_r303_mark_time_one_label_thousands_of_places():
    """Одна пометка с тысячами вхождений (название методики, повторённое в каждой фразе сбойного текста): время сдаточных
    росло как «вхождения × вхождения» (сверка мест) и «вхождения × длина» (копирование текста на каждую пометку)."""
    from pmoos.output import answers_table as AT
    unit = "Расчёт выполнен по «Методике расчёта выбросов автомобильных дорог строительных материалов вариант {i}» и разделу {i}. "
    a = {"number": "1", "status": "accepted",
         "unsupported_entities": ["название документа «Методике расчёта выбросов автомобильных дорог строительных материалов вариа»"]}
    def mark(n):
        text = "".join(unit.format(i=i) for i in range(n))
        assert AT.mark_text(text, a).count("[⚠ нет в источниках]") == n
    _growth(mark, 1000, 8000, ratio=24, floor=4.0, repeat=1)


def test_r303_new_regexes_linear(DW):
    """Выражения круга 4 (знак номера, даты, кавычки) — без возвратов на «плохих» входах."""
    cases = [(DW._REQ_DOCNUM_RX, lambda n: "N " * n + "№" * n + " " + "а-" * n),
             (DW._REQ_DOCNUM_RX, lambda n: ("N" + " " * 3 + "а" * 40 + " ") * (n // 8)),
             (DW._REQ_DOCNUM_RX, lambda n: "No. " * n + "N°" * n),
             (DW._REQ_DOCNUM_RX, lambda n: "№" * n + "!"),               # полоса знаков номера без номера
             (DW._REQ_DOCNUM_RX, lambda n: "№ " * n + "№\n\n\n" * n + "!"),
             (DW._REQ_QUOTED_RX, lambda n: "«" * n + "а " * n + "\"" * n),
             (DW._REQ_QUOTED_RX, lambda n: ("« " + "а" * 90 + " ") * (n // 16)),
             (DW._REQ_DATE_NUM_RX, lambda n: "1 . 2 . " * n + "01.02." * n),
             (DW._REQ_DATE_WORD_RX, lambda n: "1 февраля " * n + "12   " * n)]
    # третья допроверка (R4-07): замер — лучший из трёх с повтором (_growth): под нагрузкой единственный замер давал
    # 1,55 с вместо 0,04 и ронял тест; порог роста прежний (×40 при длине ×8, перебор даёт ×64)
    for rx, gen in cases:
        _growth(lambda s, rx=rx: list(rx.finditer(s)), gen(4000), gen(32000), ratio=40, floor=0.4, what=rx.pattern[:50])
    rec = "№ " + "77-О " * 20000 + "от 01.02.2025"
    ai = ["15 от " * 60000, "№ 1 " * 60000, "от 10.03.2026 " * 30000]
    _fast(lambda: (DW._req_cores(rec), DW._req_in_ai("№ 15 от 10.03.2026", ai)), 4.0)


# ───────────── R3-04, R3-05: тексты причин ─────────────
def test_r304_rb_blocked_refusal_reason_has_no_dangling_part(DW):
    """Отказ по записи без подтверждения: причина обычного пути о тех же записях не повторяется и не оставляет хвостов
    (раньше: «…; в «стало» есть реквизит, который не сходится с источниками: «стало» намного длиннее «было»…»)."""
    lab1 = "№ пр-05-6132 от 08.12.2025 (номер есть в источниках, но у другого органа: министерство природных ресурсов)"
    lab2 = "№ 13227/СЗМТУ от 23.12.2025 (номер есть в источниках, но у другого органа: управление с з мту росавиации)"
    shall = ("Сведения приведены согласно письму Росавиации № пр-05-6132 от 08.12.2025 и письму Комитета по ветеринарии "
             "№ 13227/СЗМТУ от 23.12.2025; отходы передаются специализированной организации по договору на оказание услуг.")
    a = _ans(shall, unsupported_entities_shall=[lab1, lab2], force_apply={"6.1": True})
    e = DW.plan_corrections(_doc(), [a], "6.1")[0][0]
    assert e["mode"] == "manual" and e.get("force_failed"), e
    assert e["hint"].startswith(f"отмечено «внести», но {DW.FORCE_UNCONF_KIND}: {lab1}; {lab2} — {DW.B_DEFUSED_ADVICE_FORCE}"), e["hint"]
    assert DW.B_UNCONF_REASON not in e["hint"] and e["hint"].count("пр-05-6132") == 1 and e["hint"].count("13227/СЗМТУ") == 1, e["hint"]
    assert DW.B_DEFUSED_ADVICE not in e["hint"]


def test_r304_drop_unconf_reason_unit(DW):
    """Причина убирается целиком, соседние причины остаются как были — в начале, в середине и в конце строки."""
    r = f"{DW.B_UNCONF_REASON}: № 1 (номер есть в источниках, но у другого органа: а); № 2 (название акта не совпадает: б) — {DW.B_DEFUSED_ADVICE}"
    other1, other2 = "«стало» намного длиннее «было» (+634 знаков) — проверить место", "в «стало» ссылки без источника: ст. 87 — проверить и внести вручную"
    assert DW._drop_unconf_reason(r) == ""
    assert DW._drop_unconf_reason(f"{other1}; {r}") == other1 and DW._drop_unconf_reason(f"{r}; {other1}") == other1
    assert DW._drop_unconf_reason(f"{other2}; {r}; {other1}") == f"{other2}; {other1}"
    assert DW._drop_unconf_reason(f"{r}; {other1}; {r}") == other1
    assert DW._drop_unconf_reason(other1) == other1 and DW._drop_unconf_reason("") == "" and DW._drop_unconf_reason(None) == ""
    # причина без совета (чужой текст с теми же словами) не трогается
    assert DW._drop_unconf_reason(f"{DW.B_UNCONF_REASON}: что-то; {other1}") == f"{DW.B_UNCONF_REASON}: что-то; {other1}"
    # в строке плана с другой причиной после записи без подтверждения — причина отказа и следующая причина целы
    lab = "№ пр-05-6132 от 08.12.2025 (номер есть в источниках, но у другого органа: министерство природных ресурсов)"
    shall = ("Сведения приведены согласно письму Росавиации № пр-05-6132 от 08.12.2025; требования СП 999.1325800.2031 учтены; "
             "отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами.")
    a = _ans(shall, unsupported_entities_shall=["СП 999.1325800.2031", lab], force_apply={"6.1": True})
    e = DW.plan_corrections(_doc(), [a], "6.1")[0][0]
    assert e.get("force_failed") and e["hint"].count(DW.B_UNCONF_REASON) == 0 and e["hint"].count("пр-05-6132") == 1, e["hint"]
    assert "СП 999.1325800.2031" in e["hint"] and "источниками: в «стало»" not in e["hint"] and "источниками: «стало»" not in e["hint"]


def test_r305_rb_gaps_line_for_confirmed_labelled_record(DW):
    """Ведомость: у подтверждённой записи с меткой («у другого органа») — «не сходится», а не «в документах его нет»."""
    from pmoos.output import gaps
    lab = "№ пр-05-6132 от 08.12.2025 (номер есть в источниках, но у другого органа: министерство природных ресурсов)"
    shall = "Сведения приведены согласно письму Росавиации № пр-05-6132 от 08.12.2025; отходы передаются ООО «ЭкоТранс-Сервис»."
    a = _ans(shall, unsupported_entities_shall=[lab, ORG])
    a["confirmed_requisites"] = DW.req_keys(DW.req_text(shall), lab) + DW.req_keys(DW.req_text(shall), ORG)
    need = gaps._requisite_needs(a)
    assert len(need) == 2, need
    assert any("«№ пр-05-6132 от 08.12.2025»: реквизит подтверждён экспертом, с загруженными документами он не сходится (номер есть в "
               "источниках, но у другого органа" in x for x in need), need
    assert any("«ООО «ЭкоТранс-Сервис»»: реквизит подтверждён экспертом, в загруженных документах его нет — приложить" in x for x in need), need
    assert not any("его нет (номер есть" in x for x in need)


def test_r305_card_words_at_checkbox_point_down(tmp_path):
    """У галочки «Проверено — внести»: реквизит «назван ниже — в строке с кнопкой «реквизит верен»» (строки с кнопкой в
    карточке стоят под галочкой; раньше — «он назван выше»)."""
    html = (Path(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    assert "он назван выше" not in html and html.count("(он назван ниже — в строке с кнопкой «реквизит верен»)") == 2
    assert html.index("${filledBox(a)}${forceBox(a)}") < html.index("${reqChecksHtml(a)}")          # порядок в карточке
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    esc = re.search(r"^const esc = .*?;\n", html, re.S | re.M).group(0)
    fn = re.search(r"^function placeholderWarn\(.*?^}\n", html, re.S | re.M).group(0)
    f = tmp_path / "t.js"
    f.write_text(esc + fn + 'console.log(JSON.stringify({p: placeholderWarn(["____ (уточнить)"], "текст"), '
                 'b: placeholderWarn([], "текст", ["№ 1 (номер есть в источниках, но у другого органа: а)"])}));', encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    o = json.loads(r.stdout)
    for k in ("p", "b"):
        assert "он назван ниже — в строке с кнопкой «реквизит верен»" in o[k] and "нажмите «реквизит верен» у записи" in o[k], o[k]
