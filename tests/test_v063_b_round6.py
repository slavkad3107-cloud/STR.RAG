# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — круг 6, исполнитель: что сделано СВЕРХ правки проверяющего по находкам третьей
допроверки R4-01 … R4-07 (его случаи — tests/test_v063_b_round6_rb.py) и три пункта, оставленные «на потом».

R4-01. Организация без кавычек: пробел любого вида и МЕЖДУ словами названия; перенос строки после формы; реквизитное
       слово («ИНН», «ОГРН») — не часть названия. «На потом» 1: название прописными и латиницей.
«На потом» 2. Название подтверждается только ЦЕЛИКОМ: «ООО Чистый» и «ООО «Чистый»» при «ООО «Чистый город»» в базе —
       не подтверждены (конец названия виден в исходном тексте источника); «ООО Чистый город по договору» — то же
       название, что в базе, хотя правило без кавычек берёт только «Чистый».
R4-02, R4-03. Пара «ёлочки» с прямой кавычкой без типографского знака («полигон «Красный Бор"»); «на потом» 3: пары
       »…« и ‹…›, пробелы внутри кавычек, кавычка вплотную к форме собственности.
R4-04. Разметка в названии — и в правке по тому.
R4-07. Сбой свёртки кавычек не прячется (тихих except в _qfold нет)."""
from __future__ import annotations

import json
import time

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
REQ, ORG = "№ 77-О от 01.02.2025", "ООО «ЭкоТранс-Сервис»"
S = f"Отходы IV класса опасности передаются {ORG} по договору {REQ} на оказание услуг по обращению с отходами."
S0 = "Отходы IV класса опасности передаются специализированной организации по договору на оказание услуг по обращению с отходами производства."
T = "Отходы IV класса опасности передаются {} по договору на оказание услуг по обращению с отходами производства."
PH = "____ (уточнить)"
REMARK = "Указать организацию, принимающую отходы."
PRJ = "В63р6и"
NB, NNB = chr(0xa0), chr(0x202f)          # неразрывный и узкий неразрывный пробел
PAD = " Проектом предусмотрены мероприятия по охране окружающей среды в период строительства и эксплуатации объекта." * 5
# база: расхожие слова стоят обычными словами; названия организаций — после формы собственности
BASE = ("Эко — приставка; техно и спец — тоже; авто — сокращение. Гранит и кварц — породы. Чистый грунт вывозит строитель. "
        "Мост через реку Великую; вектор развития; северный участок трассы; первая очередь строительства." + PAD +
        " Строительные отходы принимает ООО «Чистый город» (лицензия имеется). Заказчик — АО «Мостострой»." + PAD +
        " Подрядчик — общество с ограниченной ответственностью «ДорСервис»; субподрядчик — ООО Вектор; вывоз — ИП Кузнецов А.В." + PAD +
        " Топливо поставляет АО «Газпром нефть»; перевозчик — ОАО «РЖД»; проектировщик — ООО НПО Энергия Севера, ИНН 6027000000." + PAD +
        " Грунт вывозится на полигон «Северная Самарка»; замеры ведёт лаборатория \"ЭкоКонтроль\"; оператор — ЗАО EcoLine Baltic." + PAD)


def _best(run, arg, repeat=3):
    out = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        run(arg)
        out.append(time.perf_counter() - t0)
    return min(out)


def _growth(run, small, big, ratio, floor=0.0, tries=3, repeat=3, what=""):
    """Время run(big) растёт не быстрее, чем в ratio раз от run(small) (либо меньше floor секунд); каждое время — лучшее
    из repeat замеров, при неудаче замер повторяется (до tries раз) — R4-07."""
    seen = []
    for _ in range(tries):
        ta, tb = _best(run, small, repeat), _best(run, big, repeat)
        seen.append((round(ta, 4), round(tb, 4)))
        if tb < max(floor, ta * ratio):
            return ta, tb
    raise AssertionError(f"время растёт быстрее длины {what}: {seen}")


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


def _guard(DW, text, base=BASE, remark=REMARK):
    from pmoos.pipeline import volumes as V
    if not base:
        return DW._novel_entities(text, remark)
    return DW._novel_entities(text, remark, extra_key=DW._alnum_key(base), extra_tokens=V.tok_norm(base), extra_text=base)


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


def _row(DW, a, tok="6.1"):
    return DW.plan_corrections(_doc(), [a], tok)[0][0]


def _project(answers):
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


# ───────────── R4-01 и «на потом» 1, 2: организация без кавычек ─────────────
FAKE = [
    # пробел любого вида между формой и названием и между словами названия; перенос строки после формы
    "ООО" + NB + "ЭкоТранс-Сервис", "ООО" + NNB + "ЭкоТранс-Сервис", "ООО Чистый" + NB + "Регион", "ООО  Строитель" + NNB + "Плюс",
    "ООО\nЭкоТранс-Сервис", "АО \n ТехноСтройИнвест",
    # прописными и латиницей («на потом» 1)
    "ООО ВЕКТОР-ПЛЮС", "ООО ЭКОТРАНС-СЕРВИС", "ООО ЭКОТРАНС СЕРВИС", "ООО EcoTrans Service", "ООО EcoTrans", "АО РЖД-Логистика",
    "ООО НПО Энергия", "ЗАО EcoLine", "ИП ИВАНОВ И.И.", "ООО ЧИСТЫЙ",
    "ООО ВЕКТОР ПЛЮС",                      # у названия прописными слово прописными в хвосте — часть названия
    # начало чужого названия («на потом» 2)
    "ООО Чистый", "ООО Газпром", "АО Газпром Транс", "ООО НПО",
    # формы собственности — те же, что у организации в кавычках
    "НАО ЭкоТранс-Сервис", "ФГАУ Экоцентр", "ФГБНУ Экоинститут", "ФБУЗ Экогигиена",
]


@pytest.mark.parametrize("org", FAKE)
def test_k6_unquoted_fake_org_is_named_whole(DW, org):
    """Выдуманная организация без кавычек названа целиком и идёт путём «реквизит верен» — в написаниях, которых правка
    проверяющего не брала (на 3e95fe9 не названа ни одна из них)."""
    t = T.format(org)
    g = _guard(DW, t)
    assert g == [org], (org, g)
    p = DW.prepare_force_shall(t, W, g, [])
    assert p["shall"] == T.format(PH) and p["remaining"] == [], p
    a = _ans(t, unsupported_entities_shall=g, force_apply={"6.1": True})
    r = _row(DW, a)
    assert _states(DW, a) == {org: "ai"} and r["mode"] == "manual" and r.get("force_failed") and "реквизит верен" in r["hint"], r
    r = _row(DW, dict(a, confirmed_requisites=DW.req_keys(DW.req_text(t), org)))
    assert r["mode"] == "replace", r


def test_k6_unquoted_real_org_is_not_named(DW):
    """Ложных пометок нет: организации базы без кавычек — прописными, латиницей, с неразрывным пробелом, с реквизитным
    словом после названия; название, второе слово которого со строчной («Чистый город», «Газпром нефть»), — то же
    название, что в базе в кавычках, хотя правило берёт только первое слово."""
    real = ["ООО Чистый город", "ООО ЧИСТЫЙ ГОРОД", "ООО" + NB + "Чистый город", "ООО Чистый" + NB + "город", "АО Мостострой",
            "АО МОСТОСТРОЙ", "ООО Вектор", "ООО ВЕКТОР", "ИП Кузнецов А.В.", "ИП КУЗНЕЦОВ А.В.", "АО Газпром нефть", "ОАО РЖД", "АО РЖД",
            "ООО НПО Энергия Севера", "ЗАО EcoLine Baltic", "АО Мостострой ИНН 6027012345", "ООО ДорСервис ОГРН 1026000000000",
            "ООО Вектор КПП 602701001", "АО Мостострой Псковской области", "ООО\nЧистый город", "АО Мостострой РФ"]
    for org in real:
        g = [x for x in _guard(DW, T.format(org)) if not x[:1].isdigit()]
        assert g == [], (org, g)
    # реквизитное слово после формы — не название; после названия — не его часть (заглушка его не съедает)
    assert [x for x in _guard(DW, T.format("ООО ИНН 6027012345")) if not x[:1].isdigit()] == []
    g = _guard(DW, T.format("ООО Ромашка ИНН 6027012345"))
    assert "ООО Ромашка" in g and not any("ИНН" in x for x in g), g
    assert DW.prepare_force_shall(T.format("ООО Ромашка ИНН"), W, ["ООО Ромашка"], [])["shall"] == T.format(PH + " ИНН")
    # замечание эксперта-заказчика называет организацию — она не выдумка, как бы ни была записана
    assert _guard(DW, T.format("ООО ВЕКТОР-ПЛЮС"), remark="Указать договор с Вектор-Плюс.") == []
    assert _guard(DW, T.format("ООО Чистый"), remark="Куда вывозит отходы Чистый?") == []
    # «городок» — не «город»: за названием текст продолжается иначе, чем название базы
    assert _guard(DW, T.format("ООО Чистый городок")) == ["ООО Чистый"]
    # две прописные после формы — не название (регион или вид: «ГБУ ПО «…»», «ООО ТК «…»»): сущности «ГБУ ПО» нет
    for t in ("Дороги содержит ГБУ ПО «Псковавтодор» по контракту.", "Перевозку ведёт ООО ТК «Вектор» по договору.",
              "Согласно данным ООО и ИП, а также АО РФ и МУП города."):
        assert not any(x.startswith(("ГБУ ПО", "ООО ТК", "АО РФ", "ООО и")) for x in _guard(DW, t)), (t, _guard(DW, t))
    # следствие правки проверяющего, принятое координатором: одно расхожее слово после формы без кавычек названо, как в
    # «ёлочках» (его называет первичный детектор); то же слово из базы после формы собственности — нет
    assert _guard(DW, "Работы выполняет подрядная организация (ООО Подрядчик) по договору.") == ["ООО Подрядчик"]
    assert _guard(DW, "Работы выполняет подрядная организация (ООО Вектор) по договору.") == []


def test_k6_quoted_org_only_whole_name(DW):
    """«На потом» 2 — то же правило для названия в кавычках (сторож): начало чужого названия — не подтверждение."""
    for org in ("ООО «Чистый»", "ООО “Чистый”", 'ООО "Чистый"', "ООО «Газпром»", "АО «Газпром»", "АО «РЖД»", "ООО «НПО Энергия»"):
        assert _guard(DW, T.format(org)) == [org], org
    for org in ("ООО «Чистый город»", "АО «Газпром нефть»", "ООО «Вектор»", "ОАО «РЖД»", "ООО «НПО Энергия Севера»", "АО «Мостострой»",
                "ООО „Чистый город“", "ООО «ДорСервис»"):
        assert _guard(DW, T.format(org)) == [], org
    # название названо в замечании или «было» самого ответа — подтверждено дословно
    assert _guard(DW, T.format("ООО «Чистый»"), remark="Указать договор с ООО «Чистый».") == []
    # исходного текста базы нет (только слова) — конец названия проверить нечем: как раньше
    from pmoos.pipeline import volumes as V
    assert DW._novel_entities(T.format("ООО «Чистый»"), REMARK, extra_key=DW._alnum_key(BASE), extra_tokens=V.tok_norm(BASE)) == []


def test_k6_whole_name_units():
    """volumes._org_name_whole_in_raw / _org_name_state: конец названия виден в исходном тексте источника."""
    from pmoos.pipeline import volumes as V
    whole, state = V._org_name_whole_in_raw, V._org_name_state
    raw = "Отходы принимает ООО «Чистый город» (лицензия). Заказчик — АО «Мостострой»."
    assert whole("чистый город", "Чистый город", raw) is True and whole("мостострой", "Мостострой", raw) is True
    assert whole("чистый", "Чистый", raw) is False                              # только начало более длинного названия
    assert whole("чистый", "Чистый", raw, " город по договору") is True         # текст продолжается тем же названием
    assert whole("чистый", "Чистый", raw, " городок по договору") is False and whole("чистый", "Чистый", raw, " регион") is False
    assert whole("город", "Город", raw) is None and whole("лицензия", "Лицензия", raw) is None    # не после формы собственности
    assert whole("", "", raw) is None and whole("чистый", "Чистый", "") is None
    # кавычки любого вида, прописные, «ё», перенос строки внутри названия, полная форма
    assert whole("чистый город", "Чистый город", "ООО “Чистый город” и ООО „Лютик“") is True
    assert whole("чистый", "Чистый", "ООО “Чистый город”") is False and whole("чистый", "Чистый", 'ООО "Чистый город"') is False
    assert whole("чистый город", "Чистый город", "ООО «ЧИСТЫЙ ГОРОД»") is True and whole("чистый", "чистый", "ООО «ЧИСТЫЙ ГОРОД»") is False
    assert whole("зеленый мир", "Зелёный мир", "ООО «Зелёный мир»") is True
    assert whole("зеленый мир", "Зеленый мир", "ООО «Зелёный мир»") is None      # написание в тексте другое — проверить нечем
    assert whole("чистый", "Чистый", "ООО «Чистый\nгород»") is False
    assert whole("дорсервис", "ДорСервис", "общество с ограниченной ответственностью «ДорСервис»") is True
    assert whole("дор", "Дор", "общество с ограниченной ответственностью «Дор Сервис»") is False
    # название без кавычек в источнике: конец — там, где дальше не слово с заглавной (то же правило, что у сторожа)
    assert whole("вектор", "Вектор", "субподрядчик — ООО Вектор; вывоз") is True
    assert whole("вектор", "Вектор", "ООО Вектор Плюс получило лицензию") is False
    assert whole("вектор плюс", "Вектор Плюс", "ООО Вектор Плюс получило лицензию") is True
    assert whole("вектор", "Вектор", "ООО Вектор-Плюс получило лицензию") is False
    assert whole("мостострой", "Мостострой", "АО Мостострой ИНН 6027012345") is True      # реквизитное слово — не название
    assert whole("мостострой", "Мостострой", "АО Мостострой Псковской области") is True
    assert whole("кузнецов", "Кузнецов", "вывоз — ИП Кузнецов А.В. по договору") is True
    # хотя бы одно место «целиком» — подтверждено
    assert whole("чистый", "Чистый", "ООО «Чистый город». Позже — ООО «Чистый» (другое общество).") is True
    # состояние по пулам: «whole» / «prefix» / «none»; нет исходного текста пула — как раньше («после формы» — подтверждено)
    tok = V.tok_norm(raw)
    assert state("чистый город", (tok,), (raw,), "Чистый город") == "whole" and state("чистый", (tok,), (raw,), "Чистый") == "prefix"
    assert state("чистый", (tok,), (), "Чистый") == "whole" == state("чистый", (tok,), ("",), "Чистый")
    assert state("лицензия", (tok,), (raw,), "Лицензия") == "none" and state("", (tok,), (raw,)) == "none"
    assert state("чистый", ("", tok), ("", raw), "Чистый") == "prefix"
    assert state("чистый", (tok, V.tok_norm("ООО «Чистый» есть")), (raw, "ООО «Чистый» есть"), "Чистый") == "whole"   # целиком — в другом пуле
    assert V._org_name_in_pools("чистый", (tok,), (raw,), "Чистый") is False and V._org_name_in_pools("чистый", (tok,)) is True
    assert V._org_name_in_pools("чистый город", (tok,), (raw,), "Чистый город") is True
    # исходный текст пула: неизвестный пул — «»; том-адресат первичного детектора — из его памяти
    assert V._pool_raw("") == "" and V._pool_raw(tok) == ""
    V._REQ_VOL_TOKS[("__тест__", "6.1")] = (raw, tok)
    try:
        assert V._pool_raw(tok) == raw
    finally:
        V._REQ_VOL_TOKS.pop(("__тест__", "6.1"), None)


def test_k6_whole_name_memo_and_time(monkeypatch):
    """Итог проверки «целиком» — из памяти (одна организация проверяется в каждом ответе проекта); на большом исходном
    тексте с тысячами мест первого слова — быстро и не дольше предела мест."""
    from pmoos.pipeline import volumes as V
    raw = ("Чистый грунт вывозится. " * 2000) + "Отходы принимает ООО «Чистый город». " + ("Мероприятия по охране среды. " * 200000)
    calls = []
    orig = V._org_name_whole_scan
    monkeypatch.setattr(V, "_org_name_whole_scan", lambda *a: (calls.append(1), orig(*a))[1])
    t0 = time.perf_counter()
    assert V._org_name_whole_in_raw("чистый", "Чистый", raw) is False
    assert V._org_name_whole_in_raw("чистый город", "Чистый город", raw) is True
    first = time.perf_counter() - t0
    for _ in range(200):
        assert V._org_name_whole_in_raw("чистый", "Чистый", raw) is False
    assert len(calls) == 2 and first < 5.0, (len(calls), first)
    # мест первого слова больше предела, а после формы собственности название так и не встретилось — «проверить нечем»
    many = "Чистый грунт. " * (V._ORG_RAW_SCAN + 10) + "ООО «Чистый город»"
    assert V._org_name_whole_in_raw("чистый", "Чистый", many) is None
    # выражения проверки (их смотрят только с места сразу за названием, на 80 знаках) — без перебора и на длинном хвосте
    for rx, gen in ((V._ORG_CONT_RX, lambda n: " " * n + "А"), (V._ORG_CONT_RX, lambda n: " Абв" * n), (V._ORG_QREST_RX, lambda n: " " * n + "-" + " " * n),
                    (V._ORG_QTAIL_RX, lambda n: "а" * n), (V._ORG_QTAIL_RX, lambda n: "а " * n)):
        _growth(rx.match, gen(2000), gen(16000), ratio=40, floor=0.3, what=rx.pattern[:30])


def test_k6_primary_detector_whole_name(monkeypatch):
    """Первичный детектор: название в кавычках подтверждается базой только целиком (исходный текст базы — из памяти
    проекта, тома-адресата — из памяти пулов)."""
    from pmoos.pipeline import volumes as V
    tok = V.tok_norm(BASE)
    monkeypatch.setitem(V._REQ_VOL_TOKS, ("__тест__", "6.1"), (BASE, tok))
    named = lambda org: V.unsupported_requisites(T.format(org), "", (tok,))        # noqa: E731
    assert named("ООО «Чистый»") == ["ООО «Чистый»"] and named("АО «Газпром»") == ["АО «Газпром»"]
    assert named("ООО «Чистый город»") == [] and named("АО «Газпром нефть»") == [] and named("ООО “Чистый город”") == []
    assert named("ООО “Чистый”") == ["ООО “Чистый”"]
    # без исходного текста пула — как раньше (после формы собственности — подтверждено)
    monkeypatch.delitem(V._REQ_VOL_TOKS, ("__тест__", "6.1"))
    assert named("ООО «Чистый»") == []


def test_k6_whole_name_real_flow_longer_name_in_the_volume():
    """Настоящим порядком (перепроверка → запись): более длинное название стоит в САМОМ исправляемом томе («ООО «Чистый
    город»»). «ООО «Чистый»» и «ООО Чистый» в «стало» — начало чужого названия: названы, без «реквизит верен» в том не
    идут; «ООО «Чистый город»» и «ООО Чистый город» — та же организация: не названы, правка вносится."""
    from docx import Document
    from pmoos.output import docx_writer as DW
    from pmoos.paths import project_paths
    from pmoos.pipeline import block1_answers as B

    def run(org):
        pp = project_paths(PRJ)
        src = pp["root"] / "corr_sources" / "Раздел ПД №6_ООС_том 6.1.docx"
        src.parent.mkdir(parents=True, exist_ok=True)
        d = Document()
        for t in ("1. Общие сведения", LONG, "Строительные отходы принимает ООО «Чистый город» (лицензия имеется).",
                  "5.3. Обращение с отходами", LONG, W, LONG):
            d.add_paragraph(t)
        d.save(str(src))
        pp["answers"].parent.mkdir(parents=True, exist_ok=True)
        pp["answers"].write_text(json.dumps({"answers": [_ans(T.format(org))]}, ensure_ascii=False), encoding="utf-8")
        B.reverify_answers_locked(PRJ)
        outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
        body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
        return _cur(pp)["unsupported_entities_shall"], DW.last_report(PRJ)["volumes"][0]["rows"][0], body
    for org in ("ООО «Чистый»", "ООО Чистый", "ООО “Чистый”"):
        ents, row, body = run(org)
        assert ents == [org] and row["mode"] == "manual" and T.format(org) not in body, (org, ents, row)
    for org in ("ООО «Чистый город»", "ООО Чистый город"):
        ents, row, body = run(org)
        assert ents == [] and row["mode"] == "replace" and T.format(org) in body, (org, ents, row)


# ───────────── R4-02, R4-03 и «на потом» 3: пары кавычек ─────────────
def test_k6_fold_units(DW):
    f = DW.quote_fold
    pairs = {
        # «ёлочка» с прямой кавычкой — пара и без типографского знака в тексте
        "полигон «Красный Бор\" и \"Лютик»": "полигон «Красный Бор» и «Лютик»",
        "ООО «Ромашка\" принимает отходы": "ООО «Ромашка» принимает отходы",
        "ООО \"Ромашка» принимает отходы": "ООО «Ромашка» принимает отходы",
        # у «ёлочки» своя закрывающая — если между знаком и ней нет ещё одной открытой кавычки
        "ООО «Ромашка” и “Лютик»": "ООО «Ромашка» и «Лютик»",
        "«Труба 5” стальная “особая” марка»": "«Труба 5” стальная «особая» марка»",
        "«Труба 5\" стальная» и «Клён\"": "«Труба 5\" стальная» и «Клён»",
        # пара наоборот »…« — только когда открытой «ёлочки» нет и «»» стоит в начале слова
        "ООО »Ромашка« и »Лютик«, «А» и «Б»": "ООО «Ромашка» и «Лютик», «А» и «Б»",
        "текст» и »слово« далее": "текст» и «слово» далее",
        # одинарные «ёлочки»
        "ООО ‹Ромашка› и ‹Лютик›": "ООО «Ромашка» и «Лютик»",
        # пробелы внутри кавычек — как «« Ромашка »»
        "ООО “ Ромашка ” и „ Лютик “, « Мак ”": "ООО « Ромашка » и « Лютик », « Мак »",
        "ООО “ Ромашка” и „ Лютик“": "ООО « Ромашка» и « Лютик»",
        # кавычка вплотную к форме собственности
        "ООО“Ромашка” ООО‘Лютик’ ООО”Мак” ООО\"Клён” АО„Лес“ ГУП‹Вода›": "ООО«Ромашка» ООО«Лютик» ООО«Мак» ООО«Клён» АО«Лес» ГУП«Вода»",
    }
    for src, want in pairs.items():
        got = f(src)
        assert got == want and len(got) == len(src), (src, got)
    # не пары: текст — тот же объект
    same = ["ООО «Ромашка» и \"Лютик\"", "«А»и«Б», «В» и «Г»", "экран 27\" и ООО «Мак»", "размер 5\" × 7\" и «Клён»", "«Труба 5\" стальная»",
            "ООО\"Дуб\" и АО \"Клён\"", "д’Арк ‹ 5 › 3 и 2 ‹ 4", "„Ромашка “ и текст", "слово » слово « слово", "a » b и c « d",
            "см. “ и далее текст", "Обычный текст без кавычек."]
    for s in same:
        assert f(s) is s, (s, f(s))
    # одиночная “ с пробелом перед названием в “…” — название названо, одиночная не мешает (проба проверяющего n20)
    assert f("см. “ и ООО “Ромашка” по договору") == "см. “ и ООО «Ромашка» по договору"
    assert f("„Ромашка “ и „Лютик“") == "„Ромашка “ и «Лютик»"
    # время линейно на «плохих» входах новых правил
    for u in ("»а ", "»а« ", "‹а ", "‹а› ", "“ а ", "“ а ” ", "«а\" ", "\"а» ", "ООО\"а ", "«а\" \"б» ", "» а « "):
        assert len(f(u * 16000)) == len(u) * 16000
        _ta, tb = _growth(f, u * 2000, u * 16000, ratio=32, floor=0.5, what=u[:8])
        assert tb < 20, (u, tb)


RARE = [("«", '"'), ('"', "»"), ("»", "«"), ("‹", "›"), ("“ ", " ”"), ("„ ", " “"), ("« ", " ”"), ("“ ", "”")]


@pytest.mark.parametrize("o,c", RARE, ids=["ёлочка-прямая", "прямая-ёлочка", "наоборот", "одинарные ёлочки", "с пробелами", "нем. с пробелами",
                                           "ёлочка с пробелом", "пробел после открывающей"])
def test_k6_rare_pairs_are_pairs(DW, o, c):
    """Организация и фирменное название в редкой паре — те же, что в «ёлочках»: названы в написании текста, заглушка
    заменяет целиком, по отметке «внести» — отказ, ключ подтверждения тот же; настоящая организация базы — не названа."""
    org = f"ООО {o}ЭкоТранс-Сервис{c}"
    t = T.format(org)
    g = _guard(DW, t)
    assert g == [org], (org, g)
    assert DW.prepare_force_shall(t, W, g, [])["shall"] == T.format(PH)
    a = _ans(t, unsupported_entities_shall=g, force_apply={"6.1": True})
    r = _row(DW, a)
    assert _states(DW, a) == {org: "ai"} and r["mode"] == "manual" and r.get("force_failed"), r
    assert DW.req_keys(DW.req_text(t), org) == ["ооо экотранс сервис"] == DW.req_keys(DW.req_text(S), ORG)
    r = _row(DW, dict(a, confirmed_requisites=DW.req_keys(DW.req_text(S), ORG)))       # подтверждено написание в «ёлочках»
    assert r["mode"] == "replace" and r["shall"] == t, r
    t2 = T.format(f"на полигон {o}Красный Бор-2{c}")
    assert _guard(DW, t2) == [f"{o}Красный Бор-2{c}"], _guard(DW, t2)
    assert DW.prepare_force_shall(t2, W, _guard(DW, t2), [])["shall"] == T.format("на полигон " + PH)
    assert _guard(DW, T.format(f"ООО {o}Чистый город{c}")) == [] and _guard(DW, T.format(f"на полигон {o}Северная Самарка{c}")) == []
    # пометка сдаточных стоит после закрывающего знака этой пары; первичный детектор называет организацию так же
    from pmoos.output import answers_table as AT
    from pmoos.pipeline import volumes as V
    m = AT.mark_text(t, {"number": "1", "status": "edited", "unsupported_entities": g})
    assert f"{org} [⚠ нет в источниках] по договору" in m, m
    assert V.unsupported_requisites(t, "") == [org]


@pytest.mark.parametrize("org", ["ООО“ЭкоТранс-Сервис”", "ООО‘ЭкоТранс-Сервис’", "ООО”ЭкоТранс-Сервис”", "ООО\"ЭкоТранс-Сервис”", "АО„ЭкоТранс-Сервис“",
                                 "ООО‹ЭкоТранс-Сервис›", "ООО»ЭкоТранс-Сервис«"])
def test_k6_quote_glued_to_legal_form(DW, org):
    """Кавычка вплотную к форме собственности (в «ёлочках» «ООО«Х»» называлась всегда)."""
    t = T.format(org)
    assert _guard(DW, t) == [org], _guard(DW, t)
    assert DW.prepare_force_shall(t, W, [org], [])["shall"] == T.format(PH)
    same_name = org.replace("ЭкоТранс-Сервис", "Чистый город")
    assert _guard(DW, T.format(same_name)) == ([same_name] if org.startswith("АО") else [])


def test_k6_rare_pairs_no_false_marks(DW):
    """Обычный текст с «»» и ‹ › рядом с названиями, сравнения «a » b», подряд идущие названия — ничего нового."""
    from pmoos.pipeline import section_gen as SG
    clean = [
        "Отходы принимает ООО «Чистый город»,«Мостострой» — заказчик; грунт — на полигон «Северная Самарка».",
        "Значение a » b и c « d; стрелки ‹ и › в формуле; 5 ‹ 7 › 3.",
        "Отходы принимает ООО «Чистый город» и АО »Мостострой«; оператор — ‹Вектор›, замеры — “ ЭкоКонтроль ”.",
        "Режим »по согласованию« применяется; вывоз ‹по графику› ведётся; срок “ до конца года ”.",
        "Эксперт указал: «требуется уточнить класс опасности\" — и далее \"периодичность вывоза».",
        "Труба 5\" стальная «особая», экран 27\" — по ведомости «Сводные показатели».",
    ]
    for t in clean:
        assert _guard(DW, t) == [], (t, _guard(DW, t))
    ctx = "Вывоз выполняет ООО «ЭкоТранс-Сервис», замеры — «ЭкоТех», полигон «Красный Бор». " * 2
    line = "Вывоз выполняет ООО »ЭкоТранс-Сервис«, замеры — ‹ЭкоТех›, полигон “ Красный Бор ”."
    assert SG.mark_unsupported_requisites(line, ctx) == line
    out = SG.mark_unsupported_requisites("Вывоз отходов выполняет ‹ЭкоТех› по графику.", "Отходы передаются организации. " * 3)
    assert out.endswith("◈ ПРОВЕРИТЬ: реквизит «‹ЭкоТех›» не найден в исходных данных."), out


# ───────────── R4-04: разметка в названии — и в правке по тому ─────────────
def test_k6_markup_in_volume_edit_real_flow():
    """Настоящим порядком: «стало» правки ПО ТОМУ с разметкой внутри названия — та же организация, что без разметки:
    без «реквизит верен» в том не идёт (верхнее «стало» — тест проверяющего test_r404_markup_inside_name_real_flow)."""
    from docx import Document
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    clean = "ООО «ЭкоТранс-Сервис»"
    ve = {"6.1": {"edit_shall": T.format("ООО «**ЭкоТранс-Сервис**»"), "edit_was": W, "edit_location": "Том 6.1, п. 5.3"}}
    pp, src = _project([_ans(S0, volume_edits=ve)])
    B.reverify_answers_locked(PRJ)
    a = _cur(pp)
    assert clean in a["unsupported_entities_shall"] and "ООО «**ЭкоТранс-Сервис**»" in a["unsupported_entities_shall"], a["unsupported_entities_shall"]

    def write():
        outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
        return DW.last_report(PRJ)["volumes"][0]["rows"][0], "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    row, body = write()
    assert "ЭкоТранс" not in body and row["mode"] == "manual", row
    SV.set_force_apply(PRJ, "1", "6.1", True)
    row, body = write()
    assert "ЭкоТранс" not in body and row["mode"] == "manual" and "реквизит верен" in row["note"], row
    SV.set_requisite_confirmed(PRJ, "1", clean, True)
    row, body = write()
    assert T.format(clean) in body and "**" not in body and row["mode"] == "replace", row


# ───────────── R4-05: состояние записи ─────────────
def test_k6_state_of_unquoted_org_with_any_space(DW):
    """Организация без кавычек с неразрывным пробелом, прописными, с переносом строки — то же название ИИ."""
    ed = S.replace("IV класса", "IV–V классов")
    for org in ("АО" + NB + "ЭкоТранс-Сервис", "АО ЭКОТРАНС-СЕРВИС", "ПАО\nЭкоТранс-Сервис", "АО ЭкоТранс" + NB + "Сервис"):
        a = _ans(ed.replace(ORG, org), status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": S},
                 unsupported_entities_shall=[REQ, org], force_apply={"6.1": True})
        assert _states(DW, a) == {REQ: "ai", org: "ai"}, (org, _states(DW, a))
    # сторож называет её сам — и состояние то же
    t = ed.replace(ORG, "АО ЭКОТРАНС-СЕРВИС")
    g = _guard(DW, t, base="")
    assert "АО ЭКОТРАНС-СЕРВИС" in g
    a = _ans(t, status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": S}, unsupported_entities_shall=g)
    assert _states(DW, a)["АО ЭКОТРАНС-СЕРВИС"] == "ai"


# ───────────── R4-07: сбой свёртки кавычек не прячется ─────────────
def test_k6_fold_failure_is_not_swallowed(DW, monkeypatch):
    """В volumes._qfold и answers_table._qfold нет «except»: сбой свёртки не возвращает проверку молча к виду «только
    «…» и "…"» (раньше — возвращал: организация в “…” снова не называлась бы, и никто бы этого не увидел)."""
    from pmoos.output import answers_table as AT
    from pmoos.pipeline import volumes as V

    def boom(_s):
        raise RuntimeError("свёртка сломана")
    monkeypatch.setattr(DW, "quote_fold", boom)
    with pytest.raises(RuntimeError):
        V.unsupported_requisites("Отходы передаются ООО “ЭкоТранс-Сервис”.", "")
    with pytest.raises(RuntimeError):
        V._qfold("текст")
    AT._QFOLD_LAST[0] = None
    with pytest.raises(RuntimeError):
        AT._qfold("другой текст “в кавычках”")
    with pytest.raises(RuntimeError):
        AT._ent_spans("Приказ № 5 “О порядке учёта отходов на объекте” издан.", "название документа «О порядке учёта отходов на объекте»")
