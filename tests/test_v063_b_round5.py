# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — круг 5: сторож и проверки не видели организацию и название в типографских кавычках
“…”, „…“ (и „…”, ‟…”, ‘…’, ‚…‘) — правила узнавали название только по «…» и "…". Выдуманная ИИ организация в таких
кавычках не называлась вовсе и могла уйти в том без пометки.

Решение. Чинится на стороне ПРОВЕРОК: текст ответа, «стало» и том программа не переписывает. Проверки смотрят на копию
текста той же длины (docx_writer.quote_fold), где ПАРНЫЕ типографские кавычки записаны как «…»; найденное возвращается в
написании самого текста (quote_unfold) и дальше идёт тем же путём, что запись в «ёлочках»: заглушка при записи, состояния
«от ИИ / вписан экспертом / подтверждён экспертом», «реквизит верен», предупреждение у галочки, отказ при записи,
карточка, пометки во всех сдаточных, сторож генерации раздела.

Главный тест — РАВЕНСТВО: в наборе текстов «ёлочки» заменяются на каждый вид кавычек — списки сущностей, заглушки,
блокировки, состояния и пометки совпадают с точностью до самих знаков кавычек (_canon).
Заодно: организация без кавычек («ООО ЭкоТранс-Сервис») называлась обрывком «ООО Эко» — заглушка её не заменяла."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

KINDS = [("“", "”"), ("„", "“"), ("„", "”"), ("‟", "”"), ("‘", "’"), ("‚", "‘")]
KIND_IDS = ["англ", "нем", "нем-англ", "верх", "один", "один-нем"]
ALLQ = "«»“”„‟‘’‚‛"
kinds = pytest.mark.parametrize("kind", KINDS, ids=KIND_IDS)

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
REQ, ORG = "№ 77-О от 01.02.2025", "ООО «ЭкоТранс-Сервис»"
S = f"Отходы IV класса опасности передаются {ORG} по договору {REQ} на оказание услуг по обращению с отходами."
S_ED = S.replace("IV класса", "IV–V классов")                       # эксперт поправил другое слово
S_PH = "Отходы IV класса опасности передаются ____ (уточнить) по договору ____ (уточнить) на оказание услуг по обращению с отходами."
AI_PH = "Отходы передаются ____ (уточнить) по договору на оказание услуг по обращению с отходами."
EXP = "Отходы передаются ООО «Чистый город» по договору № 15 от 10.03.2026 на оказание услуг по обращению с отходами."
EXP_ENTS = ["№ 15 от 10.03.2026", "ООО «Чистый город»"]
REMARK = "Указать организацию и договор на передачу отходов; актуализировать сведения уполномоченных органов."
PRJ = "В63р5"

PAD = " Проектом предусмотрены мероприятия по охране окружающей среды в период строительства и эксплуатации объекта." * 5
BASE = (
    "Сведения о наличии (отсутствии) особо охраняемых природных территорий регионального значения. Министерство природных "
    "ресурсов и экологии Псковской области № пр-05-6132 от 08.12.2025 г." + PAD +
    " Сведения о приаэродромных территориях. Управление С-З МТУ Росавиации № 13227/СЗМТУ от 23.12.2025 г." + PAD +
    " Климатические характеристики — по данным ФГБУ «Северо-Западное УГМС»." + PAD +
    " Строительные отходы принимает ООО «Чистый город» (лицензия имеется)." + PAD +
    " Грунт вывозится на полигон «Северная Самарка»." + PAD +
    " Подрядчик — ООО «Ромашка-Плюс»; субподрядчик — ООО «ТехноСтрой-Сервис»; заказчик — АО «Мостострой»." + PAD)
T273 = "Методы расчётов рассеивания выбросов вредных (загрязняющих) веществ в атмосферном воздухе (МРР-2017)"

# набор для равенства: все пути, где сторож и проверки B узнают что-либо по кавычкам
TEXTS = [
    S,                                                                                      # организация с формой + запись
    "Фоновые концентрации приняты по справке ФГБУ «Балтийское УГМС» от 12.03.2024.",         # ФГБУ и дата справки
    "Фоновые концентрации приняты по справке ФГБУ «Северо-Западное УГМС».",                  # настоящая организация
    "Отходы принимает ООО «Чистый город» по договору.",                                     # настоящая организация
    "Отходы вывозятся на полигон «Красный Бор» по договору.",                               # название после «полигон»
    "Грунт вывозится на полигон «Северная Самарка» по договору.",                           # настоящее название
    "Замеры выполнены лабораторией «ЭкоКонтроль-Плюс» в 2024 году.",                         # после «лаборатория»
    "Вывоз отходов выполняет «ЭкоТех» по графику.",                                         # просто фирменное «…»
    "Согласно приказу № 77 от 01.02.2020 «О порядке обращения с отходами производства на территории объекта» раздел дополнен.",
    "Расчёт выполнен по «Методике расчёта выбросов загрязняющих веществ при устройстве щебёночных оснований автомобильных "
    "дорог».",                                                                              # название методики (R2-01)
    "Согласно письму ФГБУ «Северо-Западное УГМС» № пр-05-6132 от 08.12.2025 особо охраняемые территории отсутствуют.",
    "Согласно письму ФГБУ «Балтийское УГМС» № 13227/СЗМТУ от 23.12.2025 приаэродромные территории отсутствуют.",
    "Согласно постановлению Правительства РФ от 16.02.2008 № 87 «О порядке обращения с отходами производства и потребления» "
    "раздел дополнен.",                                                                     # акт с чужим названием
    "Плата определена по «Методике расчёта платы за размещение отходов производства и потребления», утверждённой приказом "
    "Минприроды России от 06.06.2017 № 273.",
    "Расчёт выполнен по СП 51.13330.2011 «Строительная климатология и геофизика района» в полном объёме.",
    "Эксперт указал: «требуется уточнить класс опасности отходов и периодичность вывоза».",   # цитата обычного текста
    "Режим «по согласованию» применяется; вывоз «по графику» ведётся еженедельно.",
    "Отходы передаются ООО «ЭкоТранс-Сервис» и ООО «Чистый город»; замеры ведёт «ЭкоТех», грунт — на полигон «Красный Бор».",
]


def q(x, kind):
    """«Ёлочки» → вид кавычек kind: в строке, списке, словаре (и в ключах)."""
    o, c = kind
    if isinstance(x, str):
        return x.replace("«", o).replace("»", c)
    if isinstance(x, (list, tuple)):
        return [q(v, kind) for v in x]
    if isinstance(x, dict):
        return {q(k, kind): q(v, kind) for k, v in x.items()}
    return x


def _canon(x) -> str:
    """Для сравнения «с точностью до самих знаков кавычек»: любой знак кавычек — один и тот же."""
    s = json.dumps(x, ensure_ascii=False, sort_keys=True, default=str)
    for ch in ALLQ:
        s = s.replace(ch, "'")
    return s


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


@pytest.fixture
def REG(monkeypatch):
    from pmoos.normatives import engine
    items = [
        {"id": "Приказ Минприроды России № 273", "date": "06.06.2017", "status": "actual", "title": T273},
        {"id": "ПП РФ № 87", "date": "16.02.2008", "status": "actual",
         "title": "О составе разделов проектной документации и требованиях к их содержанию"},
    ]
    reg = {engine._key(it["id"]): it for it in items}
    monkeypatch.setattr(engine, "_registry", lambda: reg)
    monkeypatch.setattr(engine, "_canon_index", lambda: {engine._canon(it["id"]): it for it in items})
    return reg


def _guard(DW, text, base=BASE, remark=REMARK):
    from pmoos.pipeline import volumes as V
    if not base:
        return DW._novel_entities(text, remark)
    return DW._novel_entities(text, remark, extra_key=DW._alnum_key(base), extra_tokens=V.tok_norm(base), extra_text=base)


def _primary(text, base=BASE, context=REMARK):
    from pmoos.pipeline import volumes as V
    return V.unsupported_requisites(text, context, (V.tok_norm(base),) if base else ())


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


def _keys(DW, text, *ents):
    return [k for x in ents for k in DW.req_keys(DW.req_text(text), x)]


def _row(DW, a, tok="6.1"):
    return DW.plan_corrections(_doc(), [a], tok)[0][0]


def _edited(text, ents, ai=S, **kw):
    """Ответ после правки эксперта в «стало»: текст ИИ поля сохранён, отметка «внести» стоит."""
    base = dict(status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": ai},
                unsupported_entities_shall=ents, force_apply={"6.1": True})
    base.update(kw)
    return _ans(text, **base)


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


# ───────────── равенство: сторож, первичный детектор, заглушка ─────────────
def _run(DW, t):
    g, u = _guard(DW, t), _primary(t)
    p = DW.prepare_force_shall(t, W, g, u)
    return {"сторож": g, "первичный": u, "заглушено": p["defused"], "осталось": p["remaining"], "текст": p["shall"]}


@kinds
def test_q1_guard_primary_and_placeholder_equal_for_every_quote_kind(DW, REG, kind):
    """Набор текстов: «ёлочки» заменены на вид кавычек — сторож, первичный детектор и заглушка при записи дают то же самое с
    точностью до знаков кавычек. На fe29923: организации, фирменные названия, названия документов и методик в “…”, „…“,
    ‘…’ не назывались вовсе."""
    o, c = kind
    for t in TEXTS:
        ref, got = _run(DW, t), _run(DW, q(t, kind))
        assert _canon(got) == _canon(ref), (t, got, ref)
        assert got["сторож"] == q(ref["сторож"], kind) or any(x.startswith("название документа") for x in ref["сторож"]), got
        assert got["первичный"] == q(ref["первичный"], kind), got
    # набор не пустой: каждое правило в «ёлочках» действительно срабатывает (иначе равенство ничего не значит)
    r = [_run(DW, t) for t in TEXTS]
    assert r[0]["сторож"] == [REQ, ORG] and ORG in r[0]["первичный"] and r[0]["текст"] == S_PH
    assert r[1]["сторож"] == ["ФГБУ «Балтийское УГМС»", "12.03.2024"] and r[1]["первичный"] == ["ФГБУ «Балтийское УГМС»"]
    assert r[2]["сторож"] == r[3]["сторож"] == r[5]["сторож"] == [] and r[2]["первичный"] == r[3]["первичный"] == []
    assert r[4]["сторож"] == ["«Красный Бор»"] and r[6]["сторож"] == ["«ЭкоКонтроль-Плюс»"] and r[7]["сторож"] == ["«ЭкоТех»"]
    assert r[8]["сторож"] == ["№ 77 от 01.02.2020", "название документа «О порядке обращения с отходами производства на "
                              "территории объекта»"]
    assert len(r[9]["сторож"]) == 1 and r[9]["сторож"][0].startswith("название документа «Методике расчёта выбросов")
    assert len(r[10]["сторож"]) == 1 and "у другого органа: министерство природных ресурсов" in r[10]["сторож"][0]
    assert any("у другого органа: управление с з мту росавиации" in x for x in r[11]["сторож"]), r[11]
    assert "ФГБУ «Балтийское УГМС»" in r[11]["сторож"]
    assert any(x.startswith("№ 87 (название акта не совпадает") for x in r[12]["сторож"]), r[12]
    assert any(x.startswith("№ 273 (название акта не совпадает") for x in r[13]["сторож"]), r[13]
    assert "название документа «Строительная климатология и геофизика района»" in r[14]["сторож"]
    assert r[15]["сторож"] == r[16]["сторож"] == [] and r[15]["текст"] == TEXTS[15]
    assert r[17]["сторож"] == ["ООО «ЭкоТранс-Сервис»", "«ЭкоТех»", "«Красный Бор»"]
    # в этих кавычках — те же записи, в написании самого текста
    g = _run(DW, q(TEXTS[17], kind))
    assert g["сторож"] == [f"ООО {o}ЭкоТранс-Сервис{c}", f"{o}ЭкоТех{c}", f"{o}Красный Бор{c}"], g
    assert g["первичный"] == [f"ООО {o}ЭкоТранс-Сервис{c}"]
    assert g["текст"] == f"Отходы передаются ____ (уточнить) и ООО {o}Чистый город{c}; замеры ведёт ____ (уточнить), грунт — " \
                         "на полигон ____ (уточнить)."


@kinds
def test_q1_placeholder_takes_the_whole_organization(DW, kind):
    """Заглушка при записи заменяет организацию ЦЕЛИКОМ — без оставшихся кавычек и обрывков названия; текст до и после
    записи не тронут. Сам текст программа не переписывает: в сущности и в предупреждении — кавычки текста."""
    o, c = kind
    sk, orgk = q(S, kind), q(ORG, kind)
    g = _guard(DW, sk, base="")
    assert g == [REQ, orgk]
    p = DW.prepare_force_shall(sk, W, g, _primary(sk, base=""))
    assert p["shall"] == S_PH and not set(p["shall"]) & set(ALLQ) and "ЭкоТранс" not in p["shall"] and "Сервис" not in p["shall"]
    assert p["defused"] == [REQ, orgk] and p["remaining"] == []
    # одна и та же организация в двух написаниях в одном тексте — обе записи названы и обе заменены
    two = f"Отходы передаются ООО «ЭкоТранс-Сервис»; договор с ООО {o}ЭкоТранс-Сервис{c} приложен."
    g = _guard(DW, two, base="")
    assert g == [ORG, orgk], g
    p = DW.prepare_force_shall(two, W, g, [])
    assert p["shall"] == "Отходы передаются ____ (уточнить); договор с ____ (уточнить) приложен.", p


def test_q1_fe29923_missed_everything_in_typographic_quotes(DW):
    """Проба координатора (без базы): что называет сторож — в каждой строке запись должна быть."""
    cases = {
        "Отходы передаются ООО “ЭкоТранс-Сервис” по договору на вывоз.": ["ООО “ЭкоТранс-Сервис”"],
        "Отходы передаются ООО „ЭкоТранс-Сервис“ по договору на вывоз.": ["ООО „ЭкоТранс-Сервис“"],
        "Отходы передаются ООО ‘ЭкоТранс-Сервис’ по договору на вывоз.": ["ООО ‘ЭкоТранс-Сервис’"],
        "Справка ФГБУ “Северо-Западное УГМС” от 12.03.2024 приложена.": ["ФГБУ “Северо-Западное УГМС”", "12.03.2024"],
        "Отходы вывозятся на полигон “Красный Бор” по договору.": ["“Красный Бор”"],
        "Отходы передаются ООО ЭкоТранс-Сервис по договору на вывоз.": ["ООО ЭкоТранс-Сервис"],
    }
    for t, want in cases.items():
        assert _guard(DW, t, base="", remark="Указать организацию, принимающую отходы.") == want, t


# ───────────── равенство: состояния, «реквизит верен», план, предупреждение у галочки ─────────────
@kinds
def test_q2_states_and_confirmation_do_not_depend_on_quotes(DW, kind):
    """Состояния «от ИИ / вписан экспертом / подтверждён экспертом» — те же. Подтверждение, данное одному написанию,
    действует для той же записи в других кавычках (ключ записи — слова, не знаки); запись ИИ, которую эксперт перепечатал
    в других кавычках, остаётся «от ИИ»; своя запись эксперта в любых кавычках — «вписан экспертом»."""
    sk, orgk = q(S, kind), q(ORG, kind)
    ents = _guard(DW, sk, base="")
    assert ents == [REQ, orgk]
    assert _states(DW, _ans(sk, unsupported_entities_shall=ents)) == {REQ: "ai", orgk: "ai"}
    assert _keys(DW, sk, orgk) == _keys(DW, S, ORG) == ["ооо экотранс сервис"]
    # подтверждено написание в «ёлочках» — действует для этих кавычек, и наоборот; первичный детектор — то же
    conf = _keys(DW, S, REQ, ORG)
    a = _ans(sk, unsupported_entities_shall=ents, unsupported_requisites=_primary(sk, base=""), confirmed_requisites=conf)
    assert set(_states(DW, a).values()) == {"confirmed"} and orgk in _states(DW, a), _states(DW, a)
    a = _ans(S, unsupported_entities_shall=[REQ, ORG], confirmed_requisites=_keys(DW, sk, REQ, orgk))
    assert _states(DW, a) == {REQ: "confirmed", ORG: "confirmed"}
    for other in KINDS:
        a = _ans(q(S, other), unsupported_entities_shall=[REQ, q(ORG, other)], confirmed_requisites=_keys(DW, sk, REQ, orgk))
        assert set(_states(DW, a).values()) == {"confirmed"}, (kind, other)
    # другая организация в тех же кавычках — подтверждение не действует
    oth = sk.replace("ЭкоТранс-Сервис", "ЭкоТранс-Плюс")
    assert _states(DW, _ans(oth, unsupported_entities_shall=_guard(DW, oth, base=""), confirmed_requisites=conf))[
        orgk.replace("ЭкоТранс-Сервис", "ЭкоТранс-Плюс")] == "ai"
    # ИИ написал в «ёлочках», эксперт поправил другое слово и перепечатал кавычки — запись ИИ; и наоборот
    ek = q(S_ED, kind)
    assert _states(DW, _edited(ek, _guard(DW, ek, base=""), ai=S)) == {REQ: "ai", orgk: "ai"}
    assert _states(DW, _edited(S_ED, [REQ, ORG], ai=sk)) == {REQ: "ai", ORG: "ai"}
    for other in KINDS:
        eo = q(S_ED, other)
        assert set(_states(DW, _edited(eo, _guard(DW, eo, base=""), ai=sk)).values()) == {"ai"}, (kind, other)
    # ИИ назвал организацию только в тексте ответа — в «стало» эксперта в других кавычках она всё равно «от ИИ»
    a = _edited(ek, _guard(DW, ek, base=""), ai=AI_PH, answer=f"Отходы передаются {ORG} по договору {REQ}.")
    assert _states(DW, a) == {REQ: "ai", orgk: "ai"}
    # своя запись эксперта (ИИ её не писал нигде) — «вписан экспертом» в любых кавычках
    xk = q(EXP, kind)
    xe = _guard(DW, xk, base="")
    assert xe == q(EXP_ENTS, kind)
    assert _states(DW, _edited(xk, xe, ai=AI_PH)) == {x: "expert" for x in xe}


@kinds
def test_q2_plan_warning_and_refusal_equal(DW, kind):
    """План правки, заглушки у галочки, блокировка и отказ при записи — те же, что для «ёлочек» (без отметки и с отметкой
    «Проверено — внести»; без подтверждения, после «реквизит верен», запись эксперта)."""
    from app.gui import server as SV
    def view(a):
        r = _row(DW, a)
        return {"строка": r, "заглушки": DW.force_shall_placeholders(a),
                "блок": DW.force_shall_blocked(a), "сервер": SV._force_blocked(a, ""), "состояния": _states(DW, a)}
    sk, orgk = q(S, kind), q(ORG, kind)
    variants = {
        "без отметки": dict(),
        "с отметкой": dict(force_apply={"6.1": True}),
        "подтверждено, с отметкой": dict(force_apply={"6.1": True}, confirmed_requisites=_keys(DW, S, REQ, ORG)),
        "подтверждена одна запись": dict(force_apply={"6.1": True}, confirmed_requisites=_keys(DW, S, ORG)),
    }
    for name, kw in variants.items():
        ref = view(_ans(S, unsupported_entities_shall=[REQ, ORG], **kw))
        got = view(_ans(sk, unsupported_entities_shall=_guard(DW, sk, base=""), **kw))
        assert _canon(got) == _canon(ref), (name, got, ref)
    r = _row(DW, _ans(sk, unsupported_entities_shall=_guard(DW, sk, base=""), force_apply={"6.1": True}))
    assert r["mode"] == "manual" and r["shall"] == S_PH and "реквизит верен" in r["hint"] and orgk in r["hint"], r["hint"]
    r = _row(DW, _ans(sk, unsupported_entities_shall=_guard(DW, sk, base=""), force_apply={"6.1": True},
                      confirmed_requisites=_keys(DW, S, REQ, ORG)))
    assert r["mode"] == "replace" and r["shall"] == sk and r["confirmed_reqs"] == [REQ, orgk] and "по решению эксперта" in r["via"], r
    # запись эксперта в этих кавычках: с отметкой — вносится с предупреждением, как в «ёлочках»
    xk = q(EXP, kind)
    ref, got = view(_edited(EXP, EXP_ENTS, ai=AI_PH)), view(_edited(xk, _guard(DW, xk, base=""), ai=AI_PH))
    assert _canon(got) == _canon(ref) and got["строка"]["mode"] == "replace" and got["строка"]["shall"] == xk, got
    # запись «у другого органа» при органе в этих кавычках — блокировка та же
    t = q(TEXTS[10], kind)
    ref = view(_ans(TEXTS[10], unsupported_entities_shall=_guard(DW, TEXTS[10]), force_apply={"6.1": True}))
    got = view(_ans(t, unsupported_entities_shall=_guard(DW, t), force_apply={"6.1": True}))
    assert _canon(got) == _canon(ref) and len(got["блок"]["6.1"]) == 1 and got["строка"]["mode"] == "manual", got


@pytest.mark.parametrize("kind", [KINDS[0], KINDS[1], KINDS[4]], ids=["англ", "нем", "один"])
def test_q2_real_flow_refused_then_confirmed_then_retyped(kind):
    """Настоящим порядком (перепроверка → отметка → запись тома): выдуманная организация в “…” / „…“ / ‘…’ в том не идёт и
    по отметке «внести» (на fe29923 шла: сторож её не видел); после «реквизит верен» — вносится как написана (кавычки
    эксперта и ИИ программа не меняет); эксперт перепечатал кавычки «ёлочками» — подтверждение той же записи действует."""
    from docx import Document
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B

    def write(src):
        outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
        return "\n".join(p.text for p in Document(str(outs[0])).paragraphs), DW.last_report(PRJ)["volumes"][0]["rows"][0]
    sk, orgk = q(S, kind), q(ORG, kind)
    pp, src = _project([_ans(sk)])
    B.reverify_answers_locked(PRJ)
    SV.set_force_apply(PRJ, "1", "6.1", True)
    a = _cur(pp)
    assert orgk in a["unsupported_entities_shall"] and orgk in a["unsupported_entities"], a
    st = {c["ent"]: c["state"] for c in DW.requisite_checks(a)}
    assert st.get(orgk) == "ai" and st.get(REQ) == "ai" and set(st.values()) == {"ai"}, st
    assert DW.force_shall_placeholders(a)["6.1"] == ["____ (уточнить)"]
    body, row = write(src)
    assert "ЭкоТранс" not in body and "77-О" not in body and W in body and row["mode"] == "manual", row
    assert "реквизит верен" in row["note"] and orgk in row["note"], row["note"]
    for x in st:
        SV.set_requisite_confirmed(PRJ, "1", x, True)
    assert "ооо экотранс сервис" in _cur(pp)["confirmed_requisites"]
    body, row = write(src)
    assert sk in body and row["mode"] == "replace" and DW.B_CONF_REASON in row["note"], row
    # эксперт перепечатал кавычки — запись та же, подтверждение действует; организация по-прежнему «не от эксперта»
    B.edit_answer(PRJ, "1", {"edit_shall": S})
    SV.set_force_apply(PRJ, "1", "6.1", True)
    B.reverify_answers_locked(PRJ)
    a = _cur(pp)
    assert {c["ent"]: c["state"] for c in DW.requisite_checks(a)} == {REQ: "confirmed", ORG: "confirmed"}, DW.requisite_checks(a)
    body, row = write(src)
    assert S in body and row["mode"] == "replace" and DW.B_CONF_REASON in row["note"], row
    # подтверждение снято — снова отказ
    SV.set_requisite_confirmed(PRJ, "1", ORG, False)
    body, row = write(src)
    assert "ЭкоТранс" not in body and row["mode"] == "manual", row


# ───────────── равенство: сдаточные, ведомость, сторож генерации, карточка ─────────────
@kinds
def test_q3_marks_in_deliverables_equal(DW, REG, kind):
    """Пометки сдаточных (answers_table.mark_text): заглушка, «[⚠ нет в источниках]», пометка подтверждённой записи — те же;
    пометка у названия документа стоит ПОСЛЕ закрывающей кавычки (”, “ в „…“, ’), короткая форма организации (название в
    тех же кавычках в другом поле) узнаётся."""
    from pmoos.output import answers_table as AT
    o, c = kind
    for t in TEXTS:
        tk = q(t, kind)
        for st in ("accepted", "edited"):
            ref = AT.mark_text(t, {"number": "1", "status": st, "unsupported_entities": _guard(DW, t),
                                   "unsupported_requisites": _primary(t)})
            got = AT.mark_text(tk, {"number": "1", "status": st, "unsupported_entities": _guard(DW, tk),
                                    "unsupported_requisites": _primary(tk)})
            assert _canon(got) == _canon(ref), (t, st, got, ref)
            assert got == q(ref, kind) or "название документа" in json.dumps(_guard(DW, t), ensure_ascii=False) \
                or "название акта" in ref, (got, ref)
    m = AT.mark_text(q(TEXTS[8], kind), {"number": "1", "status": "accepted", "unsupported_entities": _guard(DW, q(TEXTS[8], kind))})
    assert f"на территории объекта{c} [⚠ нет в источниках] раздел дополнен." in m, m
    m = AT.mark_text(q(TEXTS[0], kind), {"number": "1", "status": "edited", "unsupported_entities": _guard(DW, q(TEXTS[0], kind))})
    assert f"ООО {o}ЭкоТранс-Сервис{c} [⚠ нет в источниках] по договору" in m, m
    # место пометки у названия — само по себе (сущность задана): после закрывающей кавычки этого вида
    lab = "название документа «О порядке обращения с отходами производства на территории объекта»"
    sp = AT._ent_spans(q(TEXTS[8], kind), lab)
    assert len(sp) == 1 and q(TEXTS[8], kind)[sp[0][2] - 1] == c and sp[0][3] == "label", sp
    # короткая форма: организация названа в «стало», а в другом поле — только название в тех же кавычках
    a = {"number": "1", "status": "accepted", "unsupported_entities": [f"ООО {o}ЭкоТех{c}"]}
    assert AT._variants(f"ООО {o}ЭкоТех{c}") == [f"ООО {o}ЭкоТех{c}", f"{o}ЭкоТех{c}"]
    assert AT.mark_text(f"Вывоз выполняет {o}ЭкоТех{c} по графику.", a) == "Вывоз выполняет ____ (уточнить) по графику."
    # подтверждённая запись — пометка «реквизит подтверждён экспертом», вписанная экспертом — не стирается
    sk, orgk = q(S, kind), q(ORG, kind)
    a = _ans(sk, unsupported_entities=[REQ, orgk], unsupported_entities_shall=[REQ, orgk], confirmed_requisites=_keys(DW, S, ORG))
    m = AT.mark_text(sk, a)
    assert f"{orgk} [⚠ нет в источниках — реквизит подтверждён экспертом]" in m and "77-О" not in m, m
    xk, xe = q(EXP, kind), q(EXP_ENTS, kind)
    a = _ans(xk, status="accepted", expert_fields=["edit_shall"], ai_shall={"edit_shall": AI_PH}, unsupported_entities=xe,
             unsupported_entities_shall=xe)
    m = AT.mark_text(xk, a)
    assert f"ООО {o}Чистый город{c} [⚠ нет в источниках]" in m and "____" not in m, m


@kinds
def test_q3_gaps_and_generation_guard_equal(DW, kind):
    """Ведомость «что приложить» и сторож генерации раздела — те же. Строка, в которой из признаков реквизита только
    название в таких кавычках (ни цифр, ни слова «полигон»), до сторожа доходит."""
    from pmoos.output import gaps as G
    from pmoos.pipeline import section_gen as SG
    o, c = kind
    sk, orgk = q(S, kind), q(ORG, kind)
    ref = G._requisite_needs(_ans(S, unsupported_entities_shall=[REQ, ORG], confirmed_requisites=_keys(DW, S, REQ, ORG)))
    got = G._requisite_needs(_ans(sk, unsupported_entities_shall=_guard(DW, sk, base=""), confirmed_requisites=_keys(DW, S, REQ, ORG)))
    assert _canon(got) == _canon(ref) and len(got) == 2, got
    assert any(x.startswith(f"Документ с реквизитом «{orgk}»: реквизит подтверждён экспертом") for x in got), got
    ctx = "Отходы передаются специализированной организации по договору. " * 3
    lines = "\n".join(["Вывоз отходов выполняет «ЭкоТех» по графику.", "Отходы принимает ООО «ЭкоТранс-Сервис».",
                       "Отходы вывозятся на полигон «Красный Бор».", "Обычная строка без названий и «слов в кавычках»."])
    ref, got = SG.mark_unsupported_requisites(lines, ctx), SG.mark_unsupported_requisites(q(lines, kind), ctx)
    assert ref.count("◈ ПРОВЕРИТЬ: реквизит") == 3 and _canon(got) == _canon(ref), got
    out = got.split("\n")
    assert out[0] == f"Вывоз отходов выполняет {o}ЭкоТех{c} по графику. ◈ ПРОВЕРИТЬ: реквизит «{o}ЭкоТех{c}» не найден в исходных данных."
    assert out[1].endswith(f"◈ ПРОВЕРИТЬ: реквизит «ООО {o}ЭкоТранс-Сервис{c}» не найден в исходных данных.")
    assert out[3] == q("Обычная строка без названий и «слов в кавычках».", kind)
    # обе кавычки «закрывающие» (шведский набор), «‛…’» — строка тоже доходит до сторожа
    for a_, b_ in (("”", "”"), ("‛", "’")):
        sw = SG.mark_unsupported_requisites(f"Вывоз отходов выполняет {a_}ЭкоТех{b_} по графику.", ctx)
        assert sw.endswith(f"◈ ПРОВЕРИТЬ: реквизит «{a_}ЭкоТех{b_}» не найден в исходных данных."), sw
    # название из фрагментов подраздела — не помечается
    ctx2 = ctx + "Вывоз выполняет ООО «ЭкоТранс-Сервис», замеры — «ЭкоТех», полигон «Красный Бор». "
    assert "◈" not in SG.mark_unsupported_requisites(q(lines, kind), ctx2)


def _node(tmp_path, names, body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    html = (Path(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    esc = re.search(r"^const esc = .*?;\n", html, re.S | re.M).group(0)
    fn = "".join(re.search(r"^function " + n + r"\(.*?^}\n", html, re.S | re.M).group(0) for n in names)
    f = tmp_path / "t.js"
    f.write_text(esc + fn + body, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:800]
    return json.loads(r.stdout)


def test_q3_card_lines_for_records_in_typographic_quotes(DW, tmp_path):
    """Карточка (функции index.html — в node) на данных сервера: у записи в “…”, „…“, ‘…’ — та же строка с действием
    «реквизит верен», что у записи в «ёлочках» (запись показана как в тексте), то же предупреждение у галочки и тот же
    вопрос при отметке."""
    from app.gui import server as SV
    data = {}
    for name, kind in zip(["ёлочки"] + KIND_IDS, [("«", "»")] + KINDS):
        sk = q(S, kind)
        a = _ans(sk, unsupported_entities_shall=_guard(DW, sk, base=""))
        lab = q(TEXTS[10], kind)
        b = _ans(lab, unsupported_entities_shall=_guard(DW, lab))
        data[name] = {"a": {"number": "1", "requisite_checks": DW.requisite_checks(a)},
                      "ph": DW.force_shall_placeholders(a)["6.1"], "raw": sk,
                      "blocked": SV._force_blocked(b, "").get("6.1") or [],
                      "conf": {"number": "1", "requisite_checks": DW.requisite_checks(
                          dict(a, confirmed_requisites=_keys(DW, sk, *a["unsupported_entities_shall"])))}}
    o = _node(tmp_path, ("reqChecksHtml", "placeholderWarn", "blockedConfirm"), "const D = " + json.dumps(data, ensure_ascii=False) + """;
const out = {};
for (const [k, d] of Object.entries(D)) out[k] = {rows: reqChecksHtml(d.a).split("</div>").filter(x => x),
  conf: reqChecksHtml(d.conf).split("</div>").filter(x => x), warn: placeholderWarn(d.ph, d.raw), blk: placeholderWarn([], d.raw, d.blocked),
  ask: blockedConfirm({number: "1"}, d.blocked)};
console.log(JSON.stringify(out));
""")
    ref = o["ёлочки"]
    assert len(ref["rows"]) == 2 and 'data-reqok="1"' in ref["rows"][1] and "ООО «ЭкоТранс-Сервис»" in ref["rows"][1], ref["rows"]
    assert "Реквизит подтверждён вами" in ref["conf"][1] and "реквизит верен" in ref["warn"] and "не сходится с источниками" in ref["blk"]
    for name, kind in zip(KIND_IDS, KINDS):
        got = o[name]
        assert _canon(got) == _canon(ref), (name, got)
        assert f"которого нет в источниках: «{q(ORG, kind)}»" in got["rows"][1] and 'data-reqok="1"' in got["rows"][1], got["rows"]
        assert f"«{q(ORG, kind)}»" in got["conf"][1] and 'data-requn="1"' in got["conf"][1]


# ───────────── ложных пометок нет ─────────────
def test_q4_no_false_marks(DW, REG):
    """Одиночная „ («3„» — промилле из PDF), выдержки источников в “…”, вложенные кавычки, цитата обычного текста в “…”,
    апострофы — ничего нового не называется; настоящие названия из базы в любых кавычках — не называются."""
    from pmoos.pipeline import section_gen as SG
    clean = [
        "Содержание нефтепродуктов не менее 3„ по массе; отходы передаются ООО «Чистый город».",
        "Содержание не менее 3„ и не более 5„, отходы — на полигон «Северная Самарка».",
        "Согласно письму Минстроя “Об индексах изменения сметной стоимости строительства” и “Правилами о договорах подряда "
        "на строительство” расчёт уточнён.",
        "Эксперт указал: “требуется уточнить класс опасности отходов и периодичность вывоза”.",
        "Эксперт указал: „требуется уточнить класс опасности отходов“, проектом это учтено.",
        "Режим “по согласованию” применяется; вывоз ‘по графику’ ведётся еженедельно.",
        "Договор заключён с «ООО „Ромашка-Плюс“» на срок строительства.",
        "Договор заключён с “ООО «Ромашка-Плюс»” на срок строительства.",
        "Договор заключён с „ООО ‚Ромашка-Плюс‘“ на срок строительства.",
        "Памятник Жанне д’Арк и O’Neil; об’єкт сдан, уклон 5’ и 30’’ по плану, рок ’n’ ролл.",
        "Отходы принимает ООО “Чистый город” по договору; грунт — на полигон „Северная Самарка“; данные ФГБУ ‘Северо-Западное "
        "УГМС’ учтены; субподрядчик — ООО ‟ТехноСтрой-Сервис”.",
        "Текст „без пары и кавычка ” в конце строки\nи следующая строка с ООО «Чистый город».",
    ]
    for t in clean:
        assert _guard(DW, t) == [], (t, _guard(DW, t))
        assert _primary(t) == [], (t, _primary(t))
    # текст без парных типографских кавычек проверяется как раньше: копия не создаётся
    for t in (clean[0], clean[1], clean[9], S, "Обычный текст.", "Кавычка “ без пары.", "Кавычка „ без пары.", ""):
        assert DW.quote_fold(t) is t, t
    # вложенная выдуманная организация — одна сущность (организация), как при вложенных «ёлочках»; текст вокруг цел
    g = _guard(DW, "Договор заключён с «ООО „Лютик-Плюс“» на срок строительства.")
    assert g == ["ООО „Лютик-Плюс“"], g
    assert _guard(DW, "Договор заключён с «ООО «Лютик-Плюс»» на срок строительства.") == ["ООО «Лютик-Плюс»"]
    # выдержки источников в “…” в тексте подраздела (генерация) — без пометок
    ctx = "Расчёт выполнен согласно письму Минстроя «Об индексах изменения сметной стоимости строительства». " * 2
    line = "Сметная стоимость уточнена согласно письму Минстроя “Об индексах изменения сметной стоимости строительства”; не менее 3„."
    assert SG.mark_unsupported_requisites(line, ctx) == line


def test_q4_quote_fold_units(DW):
    """quote_fold: длина та же; меняются только ПАРЫ в пределах строки; “ бывает и открывающей, и закрывающей."""
    f = DW.quote_fold
    pairs = {
        "ООО “Ромашка” и “Лютик”": "ООО «Ромашка» и «Лютик»",
        "ООО „Ромашка“ и „Лютик“": "ООО «Ромашка» и «Лютик»",
        "ООО „Ромашка” и ‟Лютик”": "ООО «Ромашка» и «Лютик»",
        "ООО ”Ромашка” (шведский набор)": "ООО «Ромашка» (шведский набор)",
        "ООО “Ромашка“ (обе открывающие)": "ООО «Ромашка» (обе открывающие)",
        "ООО ‘Ромашка’ и ‚Лютик‘, ‛Мак’": "ООО «Ромашка» и «Лютик», «Мак»",
        "ООО „Ромашка\" — закрыта прямой": "ООО «Ромашка» — закрыта прямой",   # третья допроверка (R4-03): в копии — пара «…»
        "ООО «Ромашка” и «Лютик“": "ООО «Ромашка» и «Лютик»",                # смешанные пары — тоже пары
        "ООО “Ромашка» и „Лютик»": "ООО «Ромашка» и «Лютик»",
        "ООО \"Ромашка” и „Лютик»": "ООО «Ромашка» и «Лютик»",
        "«Труба 5” стальная» и «Группа „Ромашка“ и партнёры»": "«Труба 5” стальная» и «Группа «Ромашка» и партнёры»",
        "(“Ромашка”), —“Лютик”": "(«Ромашка»), —«Лютик»",
        "“Группа „Ромашка“ и партнёры”": "«Группа «Ромашка» и партнёры»",          # вложенные — как вложенные «ёлочки»
        "приказ № 5 “О порядке “особого” учёта”": "приказ № 5 «О порядке «особого» учёта»",
        "“Группа \"Ромашка\" и партнёры”": "«Группа \"Ромашка\" и партнёры»",       # прямые со своей парой — внутри
        "не менее 3„x и ООО \"Лютик\" рядом": "не менее 3„x и ООО \"Лютик\" рядом",
        "ООО “Ромашка д’Арк” и ‘O’Нил’": "ООО «Ромашка д’Арк» и «O’Нил»",
        "первая “строка\nвторая” строка, ООО “Мак”": "первая “строка\nвторая” строка, ООО «Мак»",
        "не менее 3„ и ООО “Мак”": "не менее 3„ и ООО «Мак»",
        "„без пары и ООО \"Лютик\" рядом": "„без пары и ООО \"Лютик\" рядом",
        # круг 6: пробел после открывающей — пара, как «« Х»» у «ёлочек»; пробел перед закрывающей при открывающей без
        # пробела — не пара
        "“ пробел после открывающей” и “перед закрывающей ”": "« пробел после открывающей» и “перед закрывающей ”",
        "д’Арк, O’Neil, об’єкт, 5’, ’n’": "д’Арк, O’Neil, об’єкт, 5’, ’n’",
        "‘twas и rock ’n’ roll": "‘twas и rock ’n’ roll",
    }
    for src, want in pairs.items():
        got = f(src)
        assert got == want and len(got) == len(src), (src, got)
        assert (got is src) == (want == src), src
    long_name = "“" + "название " * 40 + "конец”"                      # длиннее предела названия — не пара
    assert len(long_name) > DW._TQ_MAX and f(long_name) is long_name
    assert f("“" + "а" * (DW._TQ_MAX - 2) + "”").startswith("«")
    assert f(None) is None and f("") == ""


def test_q4_quote_unfold_units(DW):
    """quote_unfold: запись — в написании текста (каждое написание — своя сущность); метка «<запись> (<пометка>)» и
    «название документа «…»» сохраняют свои слова; без свёртки — тот же список."""
    orig = "ООО “Мак” и ООО „Мак“, полигон ‘Бор’; приказ № 5 “О порядке “особого” учёта отходов”."
    fold = DW.quote_fold(orig)
    assert fold == "ООО «Мак» и ООО «Мак», полигон «Бор»; приказ № 5 «О порядке «особого» учёта отходов»."
    u = DW.quote_unfold(["ООО «Мак»", "«Бор»", "№ 5 от 01.02.2020", "ООО «Мак» (дата не подтверждена)", "дата закона 01.02.2020",
                         "название документа «О порядке «особого»", "ООО «Нет в тексте»"], orig, fold)
    assert u == ["ООО “Мак”", "ООО „Мак“", "‘Бор’", "№ 5 от 01.02.2020", "ООО “Мак” (дата не подтверждена)",
                 "ООО „Мак“ (дата не подтверждена)", "дата закона 01.02.2020", "название документа «О порядке “особого»",
                 "ООО «Нет в тексте»"], u
    ents = ["ООО «Мак»"]
    assert DW.quote_unfold(ents, "ООО «Мак»", "ООО «Мак»") == ents and DW.quote_unfold([], orig, fold) == []
    # название с кавычками внутри: метка находит своё место в тексте (план и сдаточные ищут её дословно)
    t = "Согласно приказу № 77 от 01.02.2020 “О порядке “особого” учёта отходов производства на объекте” раздел дополнен."
    g = _guard(DW, t, base="")
    lab = [x for x in g if x.startswith("название документа")]
    assert len(lab) == 1 and DW._entity_in(lab[0], t), g


# ───────────── организация без кавычек — целиком ─────────────
def test_q5_unquoted_organization_whole_name(DW):
    """«ООО ЭкоТранс-Сервис» без кавычек: сущность — всё название (на fe29923 — обрывок «ООО Эко», заглушка его не
    заменяла, и правка шла по отметке «внести» как «ссылка без источника», минуя «реквизит верен»).
    Третья допроверка (R4-01): название подтверждается ЦЕЛИКОМ и там, где база пишет его как название организации
    (после формы собственности), — не началом первого слова («Эко» из «Эко-2000»), найденным где угодно в базе."""
    base = ("Строительные отходы принимает ООО «ЭкоТранс-Сервис» (лицензия имеется). Заказчик — АО «Мостострой». Эко — "
            "приставка. Субподрядчик — ООО «ТехноСтрой24»." + PAD)
    cases = [  # текст, сущности без базы, текст после заглушки, сущности с базой
        ("Отходы передаются ООО ЭкоТранс-Сервис по договору на вывоз.", ["ООО ЭкоТранс-Сервис"],
         "Отходы передаются ____ (уточнить) по договору на вывоз.", []),
        ("Отходы передаются ООО ЭкоТранс‑Сервис по договору.", ["ООО ЭкоТранс‑Сервис"], "Отходы передаются ____ (уточнить) по договору.", []),
        ("Договор с ИП Кузнецов А.В. заключён.", ["ИП Кузнецов А.В."], "Договор с ____ (уточнить) заключён.", ["ИП Кузнецов А.В."]),
        ("Работы ведёт АО Мостострой Псковской области по контракту.", ["АО Мостострой"],
         "Работы ведёт ____ (уточнить) Псковской области по контракту.", []),
        ("Отходы принимает ООО Ромашка Плюс по договору.", ["ООО Ромашка Плюс"], "Отходы принимает ____ (уточнить) по договору.",
         ["ООО Ромашка Плюс"]),
        ("Отходы принимает ООО Ромашка Согласно договору вывоз еженедельный.", ["ООО Ромашка"],
         "Отходы принимает ____ (уточнить) Согласно договору вывоз еженедельный.", ["ООО Ромашка"]),
        ("Отходы принимает ООО Ромашка. Договор заключён.", ["ООО Ромашка"], "Отходы принимает ____ (уточнить). Договор заключён.",
         ["ООО Ромашка"]),
        ("Поставщик — ООО Эко-2000, договор заключён.", ["ООО Эко-2000"], "Поставщик — ____ (уточнить), договор заключён.",
         ["ООО Эко-2000"]),                # R4-01: слово «Эко» в базе («Эко — приставка») организацию не подтверждает
        ("Поставщик — ООО ТехноСтрой24 по договору.", ["ООО ТехноСтрой24"], "Поставщик — ____ (уточнить) по договору.", []),
        ("Поставщик — ООО ТехноСтрой25 по договору.", ["ООО ТехноСтрой25"], "Поставщик — ____ (уточнить) по договору.",
         ["ООО ТехноСтрой25"]),
        ("Отходы принимает ООО Вектор.", ["ООО Вектор"], "Отходы принимает ____ (уточнить).", ["ООО Вектор"]),
    ]
    for t, want, shall, with_base in cases:
        g = _guard(DW, t, base="")
        assert g == want, (t, g)
        p = DW.prepare_force_shall(t, W, g, [])
        assert p["shall"] == shall and p["remaining"] == [] and p["defused"] == want, (t, p)
        assert _guard(DW, t, base=base) == with_base, (t, _guard(DW, t, base=base))
    # состояние и отказ при записи — как у организации в кавычках
    t = "Отходы IV класса опасности передаются ООО ЭкоТранс-Сервис по договору на оказание услуг по обращению с отходами."
    g = _guard(DW, t, base="")
    a = _ans(t, unsupported_entities_shall=g, force_apply={"6.1": True})
    assert g == ["ООО ЭкоТранс-Сервис"] and _states(DW, a) == {"ООО ЭкоТранс-Сервис": "ai"}
    r = _row(DW, a)
    assert r["mode"] == "manual" and "ЭкоТранс" not in r["shall"] and "Сервис" not in r["shall"] and "реквизит верен" in r["hint"], r
    r = _row(DW, dict(a, confirmed_requisites=_keys(DW, t, g[0])))
    assert r["mode"] == "replace" and r["shall"] == t, r
    # правило по-прежнему не трогает: форму без названия, название строчными, слово после точки
    for t in ("Отходы принимает ООО по договору.", "Работы ведёт АО «Мостострой».", "Согласно данным ГУП, МУП и ООО города."):
        assert _guard(DW, t, base=base) == [], t


def test_q5_time_linear(DW):
    """Время: свёртка кавычек, возврат написания и правило «организация без кавычек» — линейны на сбойном тексте."""
    def best(fn, n=3):
        out = []
        for _ in range(n):
            t0 = time.perf_counter()
            fn()
            out.append(time.perf_counter() - t0)
        return min(out)

    def growth(fn, small, big, what=""):
        """Круг 6 (R4-07): лучший из трёх замеров, при неудаче — повтор: всплеск занятой машины тест не роняет."""
        seen = []
        for _ in range(3):
            a, b = best(lambda: fn(small)), best(lambda: fn(big))
            seen.append((round(a, 4), round(b, 4)))
            if b < a * 8 * 4 + 0.5 and b < 20:
                return
        raise AssertionError((what, seen))
    unit = "Отходы передаются ООО “ЭкоТранс-Сервис” и на полигон „Красный Бор“; памятник д’Арк, режим ‘по согласованию’, 3„.\n"
    bad = ["„а ", "“а ", "‘а ", "” ", "’", "“”", "„“" * 2 + "\"", "“" + "а" * 400 + "” "]
    for u in [unit] + bad:
        small, big = u * 2000, u * 16000
        f = DW.quote_fold(big)
        assert len(f) == len(big)
        growth(DW.quote_fold, small, big, u[:12])
    # возврат написания: сотни разных записей в длинном тексте
    def text(n):
        return "".join(f"Отходы передаются ООО “ЭкоТранс-{i}” по договору на вывоз. " for i in range(n))
    def unfold(n):
        s = text(n)
        return s, DW.quote_fold(s), [f"ООО «ЭкоТранс-{i}»" for i in range(0, n, max(1, n // 300))]
    s1, f1, e1 = unfold(500)
    s2, f2, e2 = unfold(4000)
    assert DW.quote_unfold(e1, s1, f1)[:2] == ["ООО “ЭкоТранс-0”", "ООО “ЭкоТранс-1”"]
    growth(lambda x: DW.quote_unfold(*x), (e1, s1, f1), (e2, s2, f2), "quote_unfold")
    # правило организации без кавычек — на «плохих» хвостах
    for u in ("ООО Абв" + "-Абв" * 6 + " ", "ООО Абв Где Ёжз Икл Мно ", "ООО " + "Аб-" * 5, "ИП Абвгд А. Б. В. Г. ", "ООО Абв" + "Г" * 60 + " "):
        growth(lambda s: list(DW._B_ORG_RX.finditer(s)), u * 2000, u * 16000, u[:20])
    for u in ("ООО " + "А" * 50000, "ООО Абв" + "-А" * 50000, "ООО Абв" + " Абв" * 50000, "ООО Абв" + "1" * 50000,
              "ООО АБВ" + " АБВ" * 50000, "ООО Abc" + "-Abc" * 50000, "ООО" + chr(0xa0) * 50000 + "Абв"):
        assert best(lambda: list(DW._B_ORG_RX.finditer(u))) < 5, u[:12]


def test_q5_guard_time_same_as_for_guillemets(DW):
    """Сторож, сдаточные и карточка на длинном сбойном тексте с организациями в “…” — не медленнее, чем на том же тексте
    в «ёлочках» (с запасом на шум машины), и результат тот же. Здесь — 60 тыс. знаков; замер на 240 тыс. — проба
    круга 5 в отчёте (время то же, что у «ёлочек», и то же, что до правки)."""
    from pmoos.output import answers_table as AT

    def run(text):
        t0 = time.perf_counter()
        ents = DW._novel_entities(text, "Указать организацию.")
        t1 = time.perf_counter()
        m = AT.mark_text(text, {"number": "1", "status": "accepted", "unsupported_entities": ents})
        a = _ans(text, unsupported_entities_shall=ents, unsupported_entities=ents)
        chk = DW.requisite_checks(a)
        ph = DW.force_shall_placeholders(a)
        return ents, m, chk, ph, t1 - t0, time.perf_counter() - t1
    text = "".join(f"Отходы передаются ООО «ЭкоТранс-{i % 60}» по договору на вывоз; замеры ведёт «ЭкоТех{i % 12}». " for i in range(750))
    assert len(text) > 60000
    run(text[:20000])
    e1, m1, c1, p1, g1, d1 = run(text)
    kind = KINDS[0]
    e2, m2, c2, p2, g2, d2 = run(q(text, kind))
    assert _canon(e2) == _canon(e1) and _canon(m2) == _canon(m1) and _canon(c2) == _canon(c1) and _canon(p2) == _canon(p1)
    assert e2 and e2 == q(e1, kind)
    assert g2 < g1 * 2 + 3 and d2 < d1 * 2 + 3 and g2 < 60 and d2 < 60, (g1, g2, d1, d2)
