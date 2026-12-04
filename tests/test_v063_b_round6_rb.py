# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — третья допроверка R_B (круги 4 и 5), находки R4-01 … R4-06
(R_B\\ДОПРОВЕРКА_3_v063.md).

R4-01. Организация БЕЗ кавычек подтверждалась началом первого слова («Эко» из «ЭкоТранс-Сервис») или одним первым
       словом («Чистый» из «Чистый Регион»), найденным где угодно в базе: на базе Опочки выдуманная «ООО ЭкоТранс-Сервис»
       не называлась вовсе. Теперь — названием целиком, стоящим в базе после формы собственности.
R4-02. Фирменное название в паре ПРЯМЫХ кавычек без короткой формы («полигон "Красный Бор"») сторож не называл.
R4-03. Смешанная пара кавычек («…”, “…», "…”, „…") не складывалась — организация в ней не называлась.
R4-04. Разметка внутри названия («ООО «**ЭкоТранс-Сервис**»», «ООО **ЭкоТранс-Сервис**»): сторож смотрел текст со
       значками, запись — без них; названной сущности в «стало» записи уже не было.
R4-05. Состояние записи: «АО ЭкоТранс-Сервис» без кавычек — то же название ИИ; «было» ИИ без подтверждения в правке по
       тому — текст ИИ.
R4-06. shall_placeholders: время линейно (тысячи заглушек в сбойном «стало»)."""
from __future__ import annotations

import json
import re
import time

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
    """R4-07 (исполнитель, круг 6): замеры тестов проверяющего — тем же устойчивым способом, что в тестах кругов 3–5:
    время run(big) растёт не быстрее, чем в ratio раз от run(small) (либо меньше floor секунд); каждое время — лучшее из
    repeat замеров, при неудаче замер повторяется (до tries раз). Пороги — прежние."""
    seen = []
    for _ in range(tries):
        ta, tb = _best(run, small, repeat), _best(run, big, repeat)
        seen.append((round(ta, 4), round(tb, 4)))
        if tb < max(floor, ta * ratio):
            return ta, tb
    raise AssertionError(f"время растёт быстрее длины {what}: {seen}")


LONG ="Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
REQ, ORG = "№ 77-О от 01.02.2025", "ООО «ЭкоТранс-Сервис»"
S = f"Отходы IV класса опасности передаются {ORG} по договору {REQ} на оказание услуг по обращению с отходами."
S_ED = S.replace("IV класса", "IV–V классов")
S0 = "Отходы IV класса опасности передаются специализированной организации по договору на оказание услуг по обращению с отходами производства."
T = "Отходы IV класса опасности передаются {} по договору на оказание услуг по обращению с отходами производства."
REMARK = "Указать организацию, принимающую отходы."
PRJ = "В63р6"
PAD = " Проектом предусмотрены мероприятия по охране окружающей среды в период строительства и эксплуатации объекта." * 5
# база: расхожие слова (эко, техно, гранит, чистый, строитель, мост, вектор, спец, авто) стоят в ней обычными словами;
# названия организаций — после формы собственности
BASE = ("Эко — приставка; техно и спец — тоже; авто — сокращение. Гранит и кварц — породы. Чистый грунт вывозит строитель. "
        "Мост через реку Великую; вектор развития; северный участок трассы; первая очередь строительства." + PAD +
        " Строительные отходы принимает ООО «Чистый город» (лицензия имеется). Заказчик — АО «Мостострой»." + PAD +
        " Подрядчик — общество с ограниченной ответственностью «ДорСервис»; субподрядчик — ООО Вектор; вывоз — ИП Кузнецов А.В." + PAD +
        " Грунт вывозится на полигон «Северная Самарка»; замеры ведёт лаборатория \"ЭкоКонтроль\"." + PAD)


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


def _flow(shall):
    """Настоящим порядком: перепроверка → отметка «внести» → запись. → (ответ, строка отчёта, тело тома, функция записи)."""
    from docx import Document
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    pp, src = _project([_ans(shall)])
    B.reverify_answers_locked(PRJ)
    SV.set_force_apply(PRJ, "1", "6.1", True)

    def write():
        outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
        body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
        return DW.last_report(PRJ)["volumes"][0]["rows"][0], body
    row, body = write()
    return pp, row, body, write


# ───────────── R4-01: организация без кавычек ─────────────
FAKE_UNQ = ["ООО ЭкоТранс-Сервис", "ООО ЭкоТрансСервис", "АО ТехноСтройИнвест", "ООО СпецАвтоТранс", "ООО АвтоТехЦентр",
            "ООО Гранит-2000", "ООО Чистый Регион", "ООО Строитель Плюс", "ООО Северный Полигон", "ООО Мост", "ООО Гранит",
            "ООО Вектор-Плюс", "ООО Вектор Плюс", "ИП Кузнецов Б.В.", "ООО Эко", "АО Мостострой Псков",
            "ООО Первая Экологическая Компания",
            "ООО\u00a0ЭкоТранс-Сервис", "АО\u202fТехноСтройИнвест"]       # неразрывный пробел между формой и названием


@pytest.mark.parametrize("org", FAKE_UNQ)
def test_r401_unquoted_org_not_confirmed_by_word_of_base(DW, org):
    """Выдуманная организация без кавычек названа целиком, хотя начало её первого слова («Эко», «Техно», «Спец», «Авто»,
    «Гранит», «Чистый», «Строитель», «Мост») стоит в базе обычным словом, а первое слово целиком («Чистый», «Вектор»,
    «Кузнецов», «Мостострой», «Первая») — началом ЧУЖОГО названия или обычным словом. На 3e95fe9 семнадцать из этих
    девятнадцати не назывались ни сторожем, ни первичным детектором; те же названия в «ёлочках» — назывались."""
    g = _guard(DW, T.format(org))
    assert g == [org], (org, g)
    p = DW.prepare_force_shall(T.format(org), W, g, [])
    assert p["shall"] == T.format("____ (уточнить)") and p["remaining"] == [], p
    a = _ans(T.format(org), unsupported_entities_shall=g, force_apply={"6.1": True})
    r = _row(DW, a)
    assert _states(DW, a) == {org: "ai"} and r["mode"] == "manual" and r.get("force_failed") and "реквизит верен" in r["hint"], r


def test_r401_unquoted_org_from_base_is_not_named(DW):
    """Ложных пометок нет: организация базы без кавычек — целиком; со словом прописными после названия (правило
    захватило «ИНН», «ОГРН»); название базы, записанное там в кавычках, после полной формы и без кавычек; название из
    замечания или «было» самого ответа — дословно."""
    real = ["ООО Чистый город", "АО Мостострой", "АО Мостострой ИНН", "ООО ДорСервис", "ООО ДорСервис ОГРН", "ООО Вектор",
            "ООО Чистый город ИНН", "ИП Кузнецов А.В.", "ИП Кузнецов А. В.", "АО Мостострой Псковской области",
            "ООО\u00a0Чистый город", "АО\u202fМостострой"]
    for org in real:
        assert _guard(DW, T.format(org)) == [], (org, _guard(DW, T.format(org)))
    # замечание эксперта-заказчика называет организацию одним словом и без формы — она не выдумка ИИ
    assert _guard(DW, T.format("ООО Гранит"), remark="Указать, куда вывозит отходы Гранит.") == []
    assert _guard(DW, T.format("ООО Гранит-2000"), base="", remark="Договор с Гранит-2000 приложить.") == []
    # правило не трогает: форму без названия, название в кавычках (его судит правило организаций в кавычках)
    for t in ("Отходы принимает ООО по договору.", "Согласно данным ГУП, МУП и ООО города."):
        assert _guard(DW, t) == [], t


def test_r401_unq_org_known_unit(DW):
    from pmoos.pipeline import volumes as V
    pools = (V.tok_norm(REMARK), V.tok_norm(BASE))
    f = DW._unq_org_known
    assert f("чистый город", "чистый город", pools) and f("мостострой", "мостострой", pools) and f("дорсервис", "дорсервис", pools)
    assert f("мостострой инн", "мостострой", pools) and f("вектор огрн", "вектор", pools)         # без хвоста прописными
    assert f("кузнецов а в", "кузнецов а в", pools)
    for tok, core in (("эко", "эко"), ("экотранс сервис", "экотранс сервис"), ("гранит", "гранит"), ("мост", "мост"),
                      ("чистый регион", "чистый регион"), ("строитель плюс", "строитель плюс"), ("мостострой псков", "мостострой псков"),
                      ("северный полигон", "северный полигон"), ("кузнецов б в", "кузнецов б в"), ("гранит инн", "гранит"),
                      ("город", "город")):                        # «город» — последнее слово чужого названия
        assert not f(tok, core, pools), tok
    assert DW._B_ORG_TAIL_RX.sub("", "Мостострой ИНН") == "Мостострой" == DW._B_ORG_TAIL_RX.sub("", "Мостострой ОГРН ИНН")
    for name in ("Мостострой Псков", "ЭкоТранс-Сервис", "ВЕКТОР", "Кузнецов А.В.", "Ромашка Плюс"):
        assert DW._B_ORG_TAIL_RX.sub("", name) == name, name
    assert f("", "", pools) and not f("гранит", "гранит", ()) and not f("гранит", "гранит", ("", ""))
    assert f("гранит", "гранит", (V.tok_norm("куда вывозит Гранит"), ""))                         # замечание — дословно


def test_r401_real_flow_unquoted_org_goes_nowhere_without_confirmation():
    """Настоящим порядком на проекте, в томе которого слово «эко» стоит обычным словом: выдуманная «ООО ЭкоТранс-Сервис»
    по отметке «внести» в том не идёт; после «реквизит верен» — вносится как написана."""
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    shall = T.format("ООО ЭкоТранс-Сервис") + " Эко-контейнеры установлены; эко подход соблюдён."
    pp, row, body, write = _flow(shall)
    a = _cur(pp)
    assert "ООО ЭкоТранс-Сервис" in a["unsupported_entities_shall"], a["unsupported_entities_shall"]
    assert "ЭкоТранс" not in body and row["mode"] == "manual" and "реквизит верен" in row["note"], row
    for c in DW.requisite_checks(a):
        SV.set_requisite_confirmed(PRJ, "1", c["ent"], True)
    row, body = write()
    assert "ООО ЭкоТранс-Сервис" in body and row["mode"] == "replace" and DW.B_CONF_REASON in row["note"], row


# ───────────── R4-02: название в паре прямых кавычек без короткой формы ─────────────
FAKE_STR = [('на полигон "Красный Бор"', '"Красный Бор"'), ('на полигон ТБО "Северный-2"', '"Северный-2"'),
            ('в лабораторию "ЭкоТест-Аналитика"', '"ЭкоТест-Аналитика"'), ('в карьер "Гранит-Плюс"', '"Гранит-Плюс"'),
            ('на завод "АсфальтСтрой"', '"АсфальтСтрой"'), ('в компанию "ЧистоГрад"', '"ЧистоГрад"'),
            ('Обществу с ограниченной ответственностью "ЭкоТранс-Сервис"', '"ЭкоТранс-Сервис"'),
            ('подрядчику "ДорСтройМонтаж"', '"ДорСтройМонтаж"'), ('оператору "ЭкоЛайн"', '"ЭкоЛайн"'), ('фирме "ЭкоТех"', '"ЭкоТех"')]


@pytest.mark.parametrize("where,ent", FAKE_STR)
def test_r402_firm_name_in_straight_quotes_is_named(DW, where, ent):
    """То же, что в «ёлочках» и в “…”: сущность названа, заглушка заменяет её целиком, по отметке «внести» — отказ."""
    t = T.format(where)
    g = _guard(DW, t)
    assert g == [ent], (t, g)
    gq = _guard(DW, t.replace('"', "«", 1).replace('"', "»", 1))
    assert gq == ["«" + ent[1:-1] + "»"], gq                              # в «ёлочках» — та же запись
    p = DW.prepare_force_shall(t, W, g, [])
    assert p["shall"] == T.format(where.replace(ent, "____ (уточнить)")) and p["remaining"] == [] and '"' not in p["shall"], p
    a = _ans(t, unsupported_entities_shall=g, force_apply={"6.1": True})
    r = _row(DW, a)
    assert _states(DW, a) == {ent: "ai"} and r["mode"] == "manual" and r.get("force_failed") and ent[1:-1] not in r["shall"], r
    r = _row(DW, dict(a, confirmed_requisites=DW.req_keys(DW.req_text(t), ent)))
    assert r["mode"] == "replace" and r["shall"] == t, r


def test_r402_no_false_marks_for_straight_quotes(DW):
    """Не название организации: цитата обычного текста, режим, дюймы, пустые и непарные кавычки, название раздела,
    настоящие названия из базы; организация с короткой формой — одна сущность, как раньше."""
    clean = [
        'Эксперт указал: "требуется уточнить класс опасности отходов и периодичность вывоза".',
        'Режим "по согласованию" применяется; вывоз "по графику" ведётся еженедельно.',
        'Труба 5" стальная и труба 3/4" оцинкованная; экран 27" установлен.',
        'Раздел "Охрана окружающей среды" дополнен; таблица "Сводные показатели" уточнена.',
        'Грунт вывозится на полигон "Северная Самарка"; замеры ведёт лаборатория "ЭкоКонтроль".',
        'Отходы принимает ООО "Чистый город"; заказчик — АО "Мостострой".',
        'Кавычка " без пары и "" пустые; значение "" не задано.',
        'Слово"приклеенное"к тексту и 12"34"56 — не названия.',
    ]
    for t in clean:
        assert _guard(DW, t) == [], (t, _guard(DW, t))
    assert _guard(DW, T.format('ООО "ЭкоТранс-Сервис"')) == ['ООО "ЭкоТранс-Сервис"']
    assert _guard(DW, 'Отходы передаются ООО "ЭкоТранс-Сервис" и на полигон "Красный Бор-2".') == ['ООО "ЭкоТранс-Сервис"', '"Красный Бор-2"']
    # выражение линейно на «плохом» входе
    rx = DW._QNAME_STR_RX
    for gen in (lambda n: '"' * n, lambda n: '"а ' * n, lambda n: ' "аб' * n, lambda n: '"' + "а" * n, lambda n: ('"' + "а" * 70 + '" ') * (n // 70)):
        _growth(lambda s: list(rx.finditer(s)), gen(4000), gen(32000), ratio=40, floor=0.4)


# ───────────── R4-03: смешанные пары кавычек ─────────────
MIXED = [("«", "”"), ("«", "“"), ("“", "»"), ("„", "»"), ('"', "”"), ("„", '"'), ("“", '"')]


@pytest.mark.parametrize("o,c", MIXED)
def test_r403_mixed_quote_pairs_are_pairs(DW, o, c):
    """Организация и фирменное название в смешанной паре — те же, что в «ёлочках»: названы (в написании текста), заглушка
    заменяет целиком, по отметке «внести» — отказ. На 3e95fe9 в парах «…”, “…», "…” не называлось ничего."""
    org = f"ООО {o}ЭкоТранс-Сервис{c}"
    t = T.format(org)
    g = _guard(DW, t)
    assert g == [org], (org, g)
    assert DW.prepare_force_shall(t, W, g, [])["shall"] == T.format("____ (уточнить)")
    a = _ans(t, unsupported_entities_shall=g, force_apply={"6.1": True})
    r = _row(DW, a)
    assert _states(DW, a) == {org: "ai"} and r["mode"] == "manual" and r.get("force_failed"), r
    assert DW.req_keys(DW.req_text(t), org) == ["ооо экотранс сервис"]                 # ключ подтверждения — тот же
    # без формы: название после «полигон»
    t2 = T.format(f"на полигон {o}Красный Бор-2{c}")
    assert _guard(DW, t2) == [f"{o}Красный Бор-2{c}"], _guard(DW, t2)
    # настоящая организация базы в такой паре — не названа
    assert _guard(DW, T.format(f"ООО {o}Чистый город{c}")) == []
    # запись ИИ, которую эксперт перепечатал в смешанных кавычках, — «от ИИ»
    ed = S_ED.replace(ORG, org)
    b = _ans(ed, status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": S},
             unsupported_entities_shall=_guard(DW, ed, base=""), force_apply={"6.1": True})
    assert _states(DW, b) == {REQ: "ai", org: "ai"}, _states(DW, b)


def test_r403_fold_units(DW):
    f = DW.quote_fold
    pairs = {
        "ООО «Ромашка” и ООО «Лютик“": "ООО «Ромашка» и ООО «Лютик»",
        "ООО “Ромашка» и ООО „Лютик»": "ООО «Ромашка» и ООО «Лютик»",
        "ООО \"Ромашка” и ООО „Лютик\"": "ООО «Ромашка» и ООО «Лютик»",
        # у «ёлочки» есть своя закрывающая: типографский знак внутри — не её пара (дюйм, вложенная кавычка)
        "«Труба 5” стальная» и ООО “Мак”": "«Труба 5” стальная» и ООО «Мак»",
        "«Группа „Ромашка“ и партнёры», «Группа “Лютик” и партнёры»": "«Группа «Ромашка» и партнёры», «Группа «Лютик» и партнёры»",
        "«Труба 5\" стальная» и ООО “Мак”": "«Труба 5\" стальная» и ООО «Мак»",
        "ООО «Ромашка”\nи ООО “Лютик”": "ООО «Ромашка»\nи ООО «Лютик»",
        "ООО «Ромашка\nи Лютик”, ООО “Мак”": "ООО «Ромашка\nи Лютик”, ООО «Мак»",            # пара — в пределах строки
        "ООО «Ромашка» и «Лютик» — как было, “Мак”": "ООО «Ромашка» и «Лютик» — как было, «Мак»",
    }
    for src, want in pairs.items():
        got = f(src)
        assert got == want and len(got) == len(src), (src, got)
    # пара длиннее предела названия — не пара; текст без типографских кавычек — тот же объект
    long_ = "ООО «" + "название " * 40 + "конец”"
    assert f(long_) == long_
    for s in ("ООО «Ромашка» и \"Лютик\"", ""):
        assert f(s) is s
    # исполнитель, круг 6: пара «ёлочки» с прямой кавычкой без типографского знака в тексте — тоже пара (в правке
    # проверяющего такой текст в свёртку не шёл: «полигон «Красный Бор"» без формы собственности не назывался)
    assert f("ООО «Ромашка\" и \"Лютик»") == "ООО «Ромашка» и «Лютик»"
    # время линейно: тысячи открывающих без пары, смешанные пары, длинная строка без переводов
    for u in ("«а ", "«а” ", "“а» ", "\"а” ", "«" * 3 + "а”", "« " + "а" * 400 + "” ", "«а” «б» "):
        assert len(f(u * 16000)) == len(u) * 16000
        _ta, tb = _growth(f, u * 2000, u * 16000, ratio=32, floor=0.5, what=u[:8])
        assert tb < 20, (u[:8], tb)


def test_r403_real_flow_mixed_pair_goes_nowhere_without_confirmation():
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    org = "ООО «ЭкоТранс-Сервис”"
    pp, row, body, write = _flow(S.replace(ORG, org))
    a = _cur(pp)
    assert org in a["unsupported_entities_shall"] and _states(DW, a) == {REQ: "ai", org: "ai"}, a["unsupported_entities_shall"]
    assert "ЭкоТранс" not in body and row["mode"] == "manual", row
    SV.set_requisite_confirmed(PRJ, "1", REQ, True)                         # подтверждён только договор — организация не идёт
    row, body = write()
    assert "ЭкоТранс" not in body and row["mode"] == "manual", row
    SV.set_requisite_confirmed(PRJ, "1", org, True)
    row, body = write()
    assert S.replace(ORG, org) in body and row["mode"] == "replace", row


# ───────────── R4-04: разметка внутри названия ─────────────
@pytest.mark.parametrize("org,clean", [
    ("ООО «**ЭкоТранс-Сервис**»", "ООО «ЭкоТранс-Сервис»"), ("ООО «`ЭкоТранс-Сервис`»", "ООО «ЭкоТранс-Сервис»"),
    ("ООО «Эко**Транс**-Сервис»", "ООО «ЭкоТранс-Сервис»"), ("ООО «__ЭкоТранс-Сервис__»", "ООО «ЭкоТранс-Сервис»"),
    ("ООО **ЭкоТранс-Сервис**", "ООО ЭкоТранс-Сервис"), ("**ООО «ЭкоТранс-Сервис»**", "ООО «ЭкоТранс-Сервис»"),
])
def test_r404_markup_inside_name_real_flow(org, clean):
    """Настоящим порядком, БЕЗ отметки эксперта и с ней: организация со значками разметки внутри названия в том не идёт
    (на 3e95fe9 и в main — «заменено» без всякой отметки: сторож называл запись со значками, запись их снимала, и
    названной сущности в её «стало» не было); после «реквизит верен» — вносится без значков."""
    from docx import Document
    from app.gui import server as SV
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    shall = T.format(org)
    pp, src = _project([_ans(shall)])
    B.reverify_answers_locked(PRJ)
    a = _cur(pp)
    assert clean in a["unsupported_entities_shall"], a["unsupported_entities_shall"]

    def write():
        outs, _f = DW.write_corrected_volumes(PRJ, [str(src)])
        return DW.last_report(PRJ)["volumes"][0]["rows"][0], "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    row, body = write()
    assert "ЭкоТранс" not in body and row["mode"] == "manual", row          # без отметки
    SV.set_force_apply(PRJ, "1", "6.1", True)
    assert _states(DW, _cur(pp)) == {clean: "ai"}
    row, body = write()
    assert "ЭкоТранс" not in body and row["mode"] == "manual" and "реквизит верен" in row["note"], row
    SV.set_requisite_confirmed(PRJ, "1", clean, True)
    row, body = write()
    assert T.format(clean) in body and "**" not in body and "`" not in body and row["mode"] == "replace", row


def test_r404_plain_text_is_checked_once(monkeypatch):
    """Текст без разметки сторож смотрит один раз, как раньше (список сущностей и время перепроверки не меняются)."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import block1_answers as B
    calls = []
    orig = DW._novel_entities
    monkeypatch.setattr(DW, "_novel_entities", lambda t, *a, **k: (calls.append(t), orig(t, *a, **k))[1])
    pp, _src = _project([_ans(S)])
    B.reverify_answers_locked(PRJ)
    assert calls.count(S) == 1 and _cur(pp)["unsupported_entities_shall"] == [REQ, ORG], calls
    calls.clear()
    pp, _src = _project([_ans(S.replace(ORG, "ООО «**ЭкоТранс-Сервис**»"))])
    B.reverify_answers_locked(PRJ)
    assert _cur(pp)["unsupported_entities_shall"] == [REQ, "ООО «**ЭкоТранс-Сервис**»", ORG], _cur(pp)["unsupported_entities_shall"]


# ───────────── R4-05: состояние записи ─────────────
def test_r405_unquoted_org_is_the_same_ai_name(DW):
    """ИИ написал «ООО «ЭкоТранс-Сервис»»; эксперт поправил другое слово, а организация стоит без кавычек и с другой
    формой — запись ИИ («АО «ЭкоТранс-Сервис»» в кавычках и раньше была «от ИИ», без кавычек — «вписана экспертом»)."""
    for org in ("АО ЭкоТранс-Сервис", "ООО ЭкоТранс-Сервис", "ПАО ЭкоТранс‑Сервис", "АО «ЭкоТранс-Сервис»", "АО ЭКОТРАНС-СЕРВИС"):
        ed = S_ED.replace(ORG, org)
        a = _ans(ed, status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": S},
                 unsupported_entities_shall=[REQ, org], force_apply={"6.1": True})
        assert _states(DW, a) == {REQ: "ai", org: "ai"}, (org, _states(DW, a))
        r = _row(DW, a)
        assert r["mode"] == "manual" and r.get("force_failed"), r
    assert DW._req_cores("АО ЭкоТранс-Сервис") == [("name", "экотранс сервис")] == DW._req_cores(ORG)
    assert DW._req_cores("ИП Кузнецов А.В.") == [("name", "кузнецов а в")]
    assert DW._req_cores("ООО") == [("rec", "ооо")] and DW._req_cores("116-25С-ИЭИ") == [("rec", "116 25с иэи")]
    # своя организация эксперта без кавычек, которой в текстах ИИ нет, — «вписана экспертом»
    own = S_ED.replace(ORG, "ООО Новотранс")
    a = _ans(own, status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": S}, unsupported_entities_shall=["ООО Новотранс"])
    assert _states(DW, a) == {"ООО Новотранс": "expert"}


def test_r405_unverified_was_of_volume_edit_is_ai_text(DW):
    """«Было» ИИ без подтверждения в правке по тому (volume_edits.<том>.edit_was_unverified) — текст ИИ этого ответа."""
    ve = {"6.2": {"edit_shall": S0, "edit_was": "", "edit_was_unverified": f"Отходы передаются {ORG} по договору {REQ}."}}
    a = _ans(S, status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": S0}, volume_edits=ve,
             unsupported_entities_shall=[REQ, ORG])
    assert _states(DW, a) == {REQ: "ai", ORG: "ai"}
    assert any("ЭкоТранс" in t for t in DW._req_ai_texts(a, "edit_shall"))


# ───────────── R4-06: заглушки «стало» — линейное время ─────────────
def _old_placeholders(shall: str) -> list:
    """Прежняя запись shall_placeholders (3e95fe9) — для сверки результата."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline.block1_answers import _PLACEHOLDER_RX as rx
    t = shall or ""
    spans = []
    for m in rx.finditer(t):
        s, e = m.span()
        tail = re.match(r"\s*\(\s*уточнить\s*\)", t[e:])
        if tail:
            e += tail.end()
        spans.append((s, e))
    for m in DW._PH_EXTRA_RX.finditer(t):
        if not any(s <= m.start() < e for s, e in spans):
            spans.append(m.span())
    out = []
    for s, e in sorted(spans):
        tok = re.sub(r"\s+", " ", t[s:e]).strip()
        if tok and tok not in out:
            out.append(tok)
    return out


def test_r406_shall_placeholders_same_result_and_linear(DW):
    import random
    units = ["Отходы передаются ____ (уточнить) по договору. ", "Длина <5920 м> и ширина ___ м. ", "См. [Название документа] и [уточнить номер]. ",
             "Срок (уточнить), объём ____\n(уточнить). ", "Значение ХХ и _____ ( уточнить ) далее. ", "Обычная фраза без заглушек. ",
             "____(уточнить)(уточнить) и <a> <бв> ", "[⚠ нет в источниках] (уточнить) "]
    for seed in range(6):
        rnd = random.Random(seed)
        t = "".join(rnd.choice(units) for _ in range(rnd.randint(1, 120)))
        assert DW.shall_placeholders(t) == _old_placeholders(t), t[:200]
    for t in ("", "текст", "____", "(уточнить)", "____ (уточнить)", "<5920 м>"):
        assert DW.shall_placeholders(t) == _old_placeholders(t)
    # тысячи заглушек: на 3e95fe9 (и в main) 240 тыс. знаков — 43 с
    unit = "Отходы передаются ____ (уточнить) по договору (уточнить). "

    def many(t):
        assert DW.shall_placeholders(t) == ["____ (уточнить)", "(уточнить)"]
    _ta, tb = _growth(many, unit * 1500, unit * 12000, ratio=24, floor=1.0)
    assert tb < 5.0, tb
    # карточка на сбойном «стало»: 60 выдуманных организаций по кругу, все заменяются заглушками
    ents = [f"ООО «ЭкоТранс-{i}»" for i in range(60)]

    def card(n):
        text = "".join(f"Отходы передаются ООО «ЭкоТранс-{i % 60}» по договору на вывоз. " for i in range(n))
        a = {"number": "1", "status": "accepted", "edit_shall": text, "edit_was": "", "target_volumes": ["6.1"], "remark": "",
             "unsupported_entities_shall": ents, "unsupported_entities": ents}
        assert DW.force_shall_placeholders(a)["6.1"] == ["____ (уточнить)"]
    _ta, tb = _growth(card, 500, 4000, ratio=24, floor=3.0, repeat=1)       # ≈ 30 и 240 тыс. знаков
    assert tb < 25.0, tb


def test_r406_marks_with_confirmed_record_repeated_thousands_of_times(DW):
    """Сдаточные: подтверждённая (или вписанная экспертом) запись, повторённая в сбойном тексте тысячи раз. Каждое место
    сверялось со всеми местами подтверждённых записей: на 3e95fe9 240 тыс. знаков — 38 с на одну разметку (60 тыс. — 2,5 с);
    без подтверждений — доли секунды. Результат тот же, что у прежней сверки (_span_in)."""
    import random
    from pmoos.output import answers_table as AT
    rnd = random.Random(7)
    for _ in range(300):                                           # карта мест даёт то же, что перебор мест
        n = rnd.randint(1, 60)
        spans = [(s, s + rnd.randint(1, 9)) for s in (rnd.randint(0, n) for _ in range(rnd.randint(0, 6)))]
        mask = AT._span_mask(spans, n + 10)
        for _k in range(20):
            s = rnd.randint(0, n + 8)
            o = (s, s + rnd.randint(1, 7))
            assert AT._in_mask(o, mask) == AT._span_in(o, spans), (o, spans)
    assert AT._span_mask([], 5) is None and AT._in_mask((0, 3), None) is False
    unit = f"Отходы передаются {ORG} по договору {REQ}. "

    def case(n):                                                   # 700 и 5600 — ≈ 30 и 240 тыс. знаков
        text = unit * n
        a = {"number": "1", "status": "accepted", "unsupported_entities": [REQ, ORG], "unsupported_entities_shall": [REQ, ORG]}
        a["confirmed_requisites"] = DW.req_keys(DW.req_text(text), REQ) + DW.req_keys(DW.req_text(text), ORG)
        return n, text, a

    def mark(c):
        n, text, a = c
        m = AT.mark_text(text, a)
        assert m.count("[⚠ нет в источниках — реквизит подтверждён экспертом]") == 2 * n and "____" not in m, m[:300]
    small = case(700)
    _ta, tb = _growth(mark, small, case(5600), ratio=24, floor=3.0, repeat=1)
    assert tb < 12.0, tb
    # подтверждена одна запись из двух: вторая заменена заглушкой, как раньше
    n, text, a = small
    mb = AT.mark_text(text, dict(a, confirmed_requisites=DW.req_keys(DW.req_text(text), ORG)))
    assert mb.count(f"{ORG} [⚠ нет в источниках — реквизит подтверждён экспертом]") == n and mb.count("____ (уточнить)") == n
