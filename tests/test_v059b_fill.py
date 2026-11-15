# -*- coding: utf-8 -*-
"""v0.59b «fill» (приёмка Т14а, ответы прогона 7 / до перепроверки прогона 20): подстановка из «было» — только значение,
которое стоит в томе НА СТРАНИЦЕ МЕСТА ПРАВКИ в том же окружении; без страницы места — единственная страница, где «было»
стоит дословно; иначе заглушка остаётся. Пары заглушек одной единицы (№61: Свх/Свых ← 4500/200 мг/л) — по отличительным
словам вход/выход, взаимно однозначно. У каждой записи — ключи placeholder, value, source, page, how.
Доработка после двух независимых проверок (R1–R13): «было» ИИ, стоящее дословно на ОДНОЙ ДРУГОЙ странице (№11 на
Опочке: абзац стр. 35 целиком, место — стр. 29), — конфликт: значения, которых на странице места нет, не подставляются
(«<версия программы>» остаётся), остальные — со страницы места; замена по окружению («4.70» → «4.6») — только когда
«было» дословно нигде не стоит, с was_value в записи; «(стр. N)» из «где править» уступает дословной странице; правка по
тому без своего «было» берёт страницу верхнего edit_was_src; отмеченное «Проверено — внести» не заполняется; пара
вход/выход — по собственной подписи кандидата и «об одном»; записи v0.59.0 без страницы перезаполняются; source всегда
«том N». Синтетика по образцу реальных ответов Опочки — кэш страниц подменяется, ИИ и база не нужны."""
import copy
import json

import pytest

F61 = "Раздел ПД №6_ООС_том 6.1.pdf"
F63 = "Раздел ПД №6_ООС_том 6.3.pdf"
# стр. 29 тома 6.1 (период реконструкции) и стр. 35 (эксплуатация): один абзац, разные версии программы
PAR = ("Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте 2 м \n(«уровень дыхания») по "
       "утвержденному и рекомендованному к применению в установленном по-\nрядке программному комплексу УПРЗА «Эколог» "
       "(сертификат в системе Госстандарта РФ № \nРОСС RU.CG04.H00023.), реализующему приложения МРР-2017 œ версия {v} "
       "Copyright © 1990-\n2019 ФИРМА «ИНТЕГРАЛ».")
P29 = "Принятые в расчетах условия и допущения: " + PAR.format(v="4.6") + " Исходные данные для расчетов приняты."
P35 = "Период эксплуатации. " + PAR.format(v="4.70") + " Расчеты рассеивания выполнены при следующих условиях."
P101 = ("6.6. Оценка ущерба водным биоресурсам \n \nВ соответствии с постановлением Правительства РФ от 28.02.2019 № 206 "
        "«Об утверждении \nПоложения об отнесении водного объекта к водным объектам рыбохо-\nзяйственного значения», "
        "отнесение водного объекта производится по критериям.")
P70 = ("где: \nСвх œ концентрации загрязняющих веществ на входе очистной установки, мг/л, \nСвых œ концентрации "
       "загрязняющих веществ на выходе очистной установки, (в оборотной \nводе) мг/л, \nQ œ производительность установки, "
       "м3/сут, g œ влажность осадка, 26%. Смываемая с автомобиля вода имеет следующие \nпараметры: \n- взвешенные "
       "вещества в смываемой с автомобиля воде œ не более 4500 мг/л; \n- взвешенные вещества в очищенной воде œ не более "
       "200 мг/л. \n- нефтепродукты в смываемой с автомобиля воде œ не более 200 мг/л; \n- нефтепродукты в очищенной "
       "воде œ не более 20 мг/л.")
SHALL11 = ("Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте <значение по МРР-2017> м "
           "(«уровень дыхания») по утвержденному и рекомендованному к применению в установленном порядке программному "
           "комплексу УПРЗА «Эколог» (сертификат в системе Госстандарта РФ № <номер сертификата>), реализующему "
           "приложения МРР-2017 œ версия <версия программы> Copyright © <год> ФИРМА «ИНТЕГРАЛ».")
# «было» ИИ — СМЕСЬ двух мест (как описано в Т14а: 3-граммы 0,91): слово внутри абзаца иное (не у значений) — начало
# абзаца на обеих страницах, дословно целиком — ни на одной
WAS_MIX = PAR.format(v="4.70").replace("дыхания»)", "дыхания человека»)")
FILLED11 = SHALL11.replace("<значение по МРР-2017>", "2").replace("<номер сертификата>", "РОСС RU.CG04.H00023")


@pytest.fixture
def corpus(monkeypatch):
    """Кэш страниц проекта «СИНТ» и тома ООС — без bm25_corpus.pkl и базы."""
    from pmoos.pipeline import volumes as V
    pages = {(F61, 29): [P29], (F61, 35): [P35], (F61, 101): [P101], (F63, 70): [P70],
             (F61, 5): ["Содержание тома. Перечень разделов и приложений."]}
    monkeypatch.setattr(V, "_project_corpus", lambda project: {"pages": pages, "key": "", "tokens": "", "text": ""}
                        if project == "СИНТ" else {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.1": F61, "6.3": F63})
    monkeypatch.setattr(V, "source_texts", lambda project, a, **kw: [])
    return pages


def _a11(**kw):
    """№11 как на Опочке: «было» ИИ — абзац стр. 35 целиком («версия 4.70»), место правки (edit_was_src) — стр. 29."""
    a = {"number": "11", "status": "accepted", "target_volumes": ["6.1"], "was_verified": True,
         "edit_location": "Том 6.1, п. 3.3.1, Таблица 3.8 (стр. 29)",
         "edit_was": PAR.format(v="4.70"), "edit_shall": SHALL11, "calc_task": "Пересчитать рассеивание на период "
         "реконструкции с учетом уточненных высот источников.",
         "edit_was_src": {"file": F61, "loc": "стр. 29", "score": 1.0}}
    a.update(kw)
    return a


def _vals(recs):
    return [(r["placeholder"], r["value"], r["page"]) for r in recs]


# ─────────────── п. 1: из «было» — только значение, которое стоит на странице места правки ───────────────
def test_was_verbatim_on_other_page_is_conflict_only_shared_values_filled(corpus):
    """№11 Опочки (R13): «было» дословно на стр. 35, место — стр. 29 → три значения, стоящие и на стр. 29, подставляются
    со стр. 29; «4.70» на стр. 29 нет, и заменять его по окружению нельзя («было» дословное) — заглушка остаётся."""
    from pmoos.pipeline import volumes as V
    a = _a11()
    n, _ctx = V.fill_placeholders("СИНТ", a, {"6.1": P29 + " " + P35})
    assert n == 1
    assert _vals(a["filled_values"]) == [("<значение по МРР-2017>", "2", 29),
                                         ("<номер сертификата>", "РОСС RU.CG04.H00023", 29), ("<год>", "1990-2019", 29)]
    assert all(r["source"] == "том 6.1" and r["how"] == V.FILL_HOW_WAS and "was_value" not in r
               for r in a["filled_values"])
    assert "версия <версия программы> Copyright © 1990-2019" in a["edit_shall"] and "4.70" not in a["edit_shall"]
    assert a["edit_shall_ai"] == SHALL11
    # зеркало (R13): «было» = абзац стр. 29 («4.6»), edit_was_src — стр. 35 → то же: три значения со стр. 35, версии нет
    b = _a11(edit_was="Принятые в расчетах условия и допущения: " + PAR.format(v="4.6"),
             edit_was_src={"file": F61, "loc": "стр. 35", "score": 1.0}, edit_location="Том 6.1, п. 3.4 (стр. 35)")
    V.fill_placeholders("СИНТ", b, {})
    assert [(r["value"], r["page"]) for r in b["filled_values"]] == [("2", 35), ("РОСС RU.CG04.H00023", 35),
                                                                      ("1990-2019", 35)]
    assert "<версия программы>" in b["edit_shall"]
    # повтор ничего не меняет
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    assert V.fill_placeholders("СИНТ", a, {"6.1": P29 + " " + P35})[0] == 0
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap


def test_was_mix_value_taken_from_place_page_by_context_with_was_value(corpus):
    """«Было» — смесь мест (дословно нигде), место — стр. 29: «4.70» на стр. 29 нет → по словам «МРР-2017 œ версия …
    Copyright» на стр. 29 одно значение «4.6»; запись несёт was_value «4.70», filled_text это показывает."""
    from pmoos.pipeline import volumes as V
    a = _a11(edit_was=WAS_MIX)
    n, _ctx = V.fill_placeholders("СИНТ", a, {})
    assert n == 1
    assert _vals(a["filled_values"]) == [("<значение по МРР-2017>", "2", 29),
                                         ("<номер сертификата>", "РОСС RU.CG04.H00023", 29),
                                         ("<версия программы>", "4.6", 29), ("<год>", "1990-2019", 29)]
    ver = a["filled_values"][2]
    assert ver["was_value"] == "4.70" and ver["how"] == V.FILL_HOW_WAS and ver["source"] == "том 6.1"
    assert all("was_value" not in r for r in a["filled_values"] if r is not ver)
    assert "версия 4.6 Copyright © 1990-2019" in a["edit_shall"]
    assert V.filled_text([ver]) == "«<версия программы>» → «4.6» (из «было», том 6.1, стр. 29; в «было» ИИ — «4.70»)"
    # смесь, но страница места ненадёжная (только «(стр. 29)» из «где править») — замена по окружению не делается
    b = _a11(edit_was=WAS_MIX, edit_was_src={"file": "том 6.1", "loc": ""})
    V.fill_placeholders("СИНТ", b, {})
    assert [r["value"] for r in b["filled_values"]] == ["2", "РОСС RU.CG04.H00023", "1990-2019"]
    assert "<версия программы>" in b["edit_shall"]


def test_place_page_sources_and_verbatim_fallback(corpus):
    from pmoos.pipeline import volumes as V
    # edit_was_src без страницы, «(стр. 35)» из «где править», «было» дословно на стр. 35: «4.70» со стр. 35
    a = _a11(edit_was_src={"file": "том 6.1", "loc": ""}, edit_location="Том 6.1, п. 3.4 (стр. 35)")
    V.fill_placeholders("СИНТ", a, {})
    assert [(r["value"], r["page"]) for r in a["filled_values"]][2] == ("4.70", 35)
    # ни edit_was_src, ни «(стр. N)»: начало абзаца на двух страницах (29 и 35), целиком — на стр. 35 → 35, «4.70»
    b = _a11(edit_was_src={"file": "том 6.1", "loc": ""}, edit_location="Том 6.1, п. 3.4")
    V.fill_placeholders("СИНТ", b, {})
    assert [(r["value"], r["page"]) for r in b["filled_values"]][2] == ("4.70", 35)
    # R3: «(стр. 100)» из текста ИИ (номер листа) при «было» дословно на стр. 101 — дословная страница главнее
    c = {"number": "23", "status": "accepted", "target_volumes": ["6.1"], "was_verified": True,
         "edit_was_src": {"file": "том 6.1", "loc": ""}, "edit_location": "Том 6.1, п. 6.6 (стр. 100)",
         "edit_was": "Оценка ущерба водным биоресурсам\nВ соответствии с постановлением Правительства РФ от 28.02.2019 "
                     "№ 206 «Об утверждении\nПоложения об отнесении водного объекта к водным объектам рыбохо-\n"
                     "зяйственного значения», отнесение водного объекта производится по критериям.",
         "edit_shall": "В соответствии с постановлением Правительства РФ от <дата> № <номер> «Об утверждении Положения об "
                       "отнесении водного объекта к водным объектам рыбохозяйственного значения», отнесение водного "
                       "объекта производится по <перечень критериев>."}
    assert V._fill_place(c, None, [F61]) == (F61, 100, False)
    V.fill_placeholders("СИНТ", c, {})
    assert [(r["value"], r["source"], r["page"]) for r in c["filled_values"]] == \
        [("28.02.2019", "том 6.1", 101), ("206", "том 6.1", 101)]
    # _was_verbatim_pages: (по началу, целиком)
    keys = [k for k, _a, _b in V._wtoks(V._dehyphen(PAR.format(v="4.70")))]
    assert V._was_verbatim_pages("СИНТ", keys, [F61]) == ([(F61, 29), (F61, 35)], [(F61, 35)])
    assert V._was_verbatim_pages("СИНТ", keys[:3], [F61]) == ([], [])


def test_volume_edit_without_own_was_uses_top_place(corpus):
    """R9: правка по тому без своего «было» берёт верхнее «было» — и его страницу места (edit_was_src стр. 29)."""
    from pmoos.pipeline import volumes as V
    d = _a11(edit_shall="")
    d["volume_edits"] = {"6.1": {"edit_shall": SHALL11, "edit_location": "Том 6.1, п. 3.3.1"}}
    assert V._fill_place(d, d["volume_edits"]["6.1"], [F61]) == (F61, 29, True)
    n, _ctx = V.fill_placeholders("СИНТ", d, {})
    assert n == 1 and "filled_values" not in d
    assert [(r["value"], r["page"]) for r in d["filled_values_volume"]["6.1"]] == \
        [("2", 29), ("РОСС RU.CG04.H00023", 29), ("1990-2019", 29)]
    assert d["volume_edits"]["6.1"]["edit_shall_ai"] == SHALL11
    # своё «было» с своим edit_was_src — свой приоритет
    e = _a11(edit_shall="")
    e["volume_edits"] = {"6.1": {"edit_shall": SHALL11, "edit_was": PAR.format(v="4.70"),
                                 "edit_was_src": {"file": F61, "loc": "стр. 35"}}}
    assert V._fill_place(e, e["volume_edits"]["6.1"], [F61]) == (F61, 35, True)
    V.fill_placeholders("СИНТ", e, {})
    assert [(r["value"], r["page"]) for r in e["filled_values_volume"]["6.1"]][2] == ("4.70", 35)


def test_was_value_not_filled_when_absent_or_ambiguous(corpus):
    from pmoos.pipeline import volumes as V
    # место правки — стр. 5 (содержание): значений «было» там нет и заменить нечем → ни одной подстановки
    a = _a11(edit_was_src={"file": F61, "loc": "стр. 5"})
    assert V.fill_placeholders("СИНТ", a, {})[0] == 0 and "filled_values" not in a and a["edit_shall"] == SHALL11
    # страница места неизвестна, «было» по началу на двух страницах, дословно целиком — ни на одной (ИИ изменил конец)
    b = _a11(edit_was_src={"file": "том 6.1", "loc": ""}, edit_location="Том 6.1", edit_was=WAS_MIX)
    assert V.fill_placeholders("СИНТ", b, {})[0] == 0 and "filled_values" not in b
    # по словам-окружению на странице места два разных значения — не подставляется (остальные три — да)
    corpus[(F61, 29)] = [P29 + " Дополнение: МРР-2017 œ версия 4.8 Copyright © фирмы."]
    c = _a11(edit_was=WAS_MIX)
    V.fill_placeholders("СИНТ", c, {})
    assert "<версия программы>" in c["edit_shall"] and len(c["filled_values"]) == 3
    # прямые проверки окружения
    keys = ["мрр-2017", "œ", "версия", "4.6", "copyright", "1990", "2019"]
    assert V._was_on_page(keys, ["мрр-2017", "œ", "версия"], ["4.6"], "copyright")
    assert not V._was_on_page(keys, ["мрр-2017", "œ", "версия"], ["4.70"], "copyright")
    assert V._was_on_page(keys, [], ["4.6"], "copyright")        # значение в начале «было» — по слову после
    assert not V._was_on_page(keys, [], ["4.6"], "")
    text = "МРР-2017 œ версия 4.6 Copyright © 1990-2019"
    toks = V._wtoks(text)
    assert V._value_by_ctx(text, toks, ["мрр-2017", "œ", "версия"], ["4.70"], "copyright", "4.70") == "4.6"
    assert V._value_by_ctx(text, toks, ["мрр-2017", "œ", "версия"], ["4.70"], "copyright", "28.02.2019") == ""  # не реквизит
    assert V._value_by_ctx(text, toks, [], ["4.70"], "copyright", "4.70") == ""
    # R7: при 3 словах окружения кандидат негодный («X.Y» без цифры) — переход к 2 словам; два разных — «»
    t2 = "МРР-2017 œ версия X.Y Copyright © 1990-2019; и ещё œ версия 4.6 Copyright © 2020"
    assert V._value_by_ctx(t2, V._wtoks(t2), ["мрр-2017", "œ", "версия"], ["4.70"], "copyright", "4.70") == "4.6"
    t3 = "МРР-2017 œ версия 4.6 Copyright © 2019; МРР-2017 œ версия 4.8 Copyright © 2020"
    assert V._value_by_ctx(t3, V._wtoks(t3), ["мрр-2017", "œ", "версия"], ["4.70"], "copyright", "4.70") == ""


def test_without_page_cache_fills_as_before_with_empty_page(monkeypatch):
    from pmoos.pipeline import volumes as V
    monkeypatch.setattr(V, "_project_corpus", lambda project: {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.1": F61})
    monkeypatch.setattr(V, "source_texts", lambda project, a, **kw: [])
    a = _a11()
    V.fill_placeholders("СИНТ", a, {})
    assert [r["value"] for r in a["filled_values"]] == ["2", "РОСС RU.CG04.H00023", "4.70", "1990-2019"]
    assert all(r["page"] == "" for r in a["filled_values"])
    assert V.fill_placeholders(None, _a11(), {})[0] == 1                       # без проекта — как раньше


# ─────────────── «Проверено — внести» и «стало» эксперта — не заполняются ───────────────
def test_forced_and_expert_shalls_are_not_filled(corpus):
    """R5: отметка «Проверено — внести» до перепроверки — одобренный текст не меняется молча; R10: «стало» эксперта
    (expert_fields) не трогается, правка ИИ по тому — заполняется."""
    from pmoos.pipeline import volumes as V
    for fa in ({"6.1": True}, {"*": True}, True):
        e = _a11(force_apply=fa)
        assert V.fill_placeholders("СИНТ", e, {})[0] == 0
        assert e["edit_shall"] == SHALL11 and "filled_values" not in e and "edit_shall_ai" not in e
        assert V.filled_unreviewed(e) == []
    # отметка на другом томе — верхнее «стало» в 6.1 заполняется
    f = _a11(force_apply={"6.3": True})
    assert V.fill_placeholders("СИНТ", f, {})[0] == 1 and len(f["filled_values"]) == 3
    assert len(V.filled_unreviewed(f)) == 3
    # R10
    k = _a11(expert_fields=["edit_shall"])
    k["volume_edits"] = {"6.1": {"edit_shall": SHALL11, "edit_was": PAR.format(v="4.70"),
                                 "edit_was_src": {"file": F61, "loc": "стр. 29"}}}
    assert V.fill_placeholders("СИНТ", k, {})[0] == 1
    assert k["edit_shall"] == SHALL11 and "filled_values" not in k
    assert [r["page"] for r in k["filled_values_volume"]["6.1"]] == [29, 29, 29]
    # одно правило отметки
    forced = V._force_fn({"force_apply": {"6.1": True}, "target_volumes": ["6.1", "6.3"]})
    assert forced("6.1") and not forced("6.3") and not forced("")
    assert V._force_fn({"force_apply": {"6.1": True}, "target_volumes": ["6.1"]})("")


# ─────────────── записи v0.59.0 без страницы — откат к «стало» ИИ и подстановка заново ───────────────
def test_unpaged_v0590_records_are_refilled_when_pages_known(corpus):
    """R1 (живой проект): №11 заполнен v0.59.0 («4.70», стр. «» ×4), заглушек в «стало» нет — при кэше страниц «стало»
    откатывается к edit_shall_ai, записи снимаются и подстановка идёт по новому правилу; второй проход стабилен."""
    from pmoos.pipeline import volumes as V
    old = [V._fill_rec(p, v, "том 6.1", "", V.FILL_HOW_WAS) for p, v in
           (("<значение по МРР-2017>", "2"), ("<номер сертификата>", "РОСС RU.CG04.H00023"),
            ("<версия программы>", "4.70"), ("<год>", "1990-2019"))]
    filled_old = FILLED11.replace("<версия программы>", "4.70").replace("<год>", "1990-2019")
    m = _a11(edit_shall=filled_old, edit_shall_ai=SHALL11, filled_values=copy.deepcopy(old))
    n, _ctx = V.fill_placeholders("СИНТ", m, {})
    assert n == 2                                             # откат + подстановка
    assert _vals(m["filled_values"]) == [("<значение по МРР-2017>", "2", 29),
                                         ("<номер сертификата>", "РОСС RU.CG04.H00023", 29), ("<год>", "1990-2019", 29)]
    assert "версия <версия программы> Copyright" in m["edit_shall"] and m["edit_shall_ai"] == SHALL11
    snap = json.dumps(m, ensure_ascii=False, sort_keys=True)
    assert V.fill_placeholders("СИНТ", m, {})[0] == 0 and json.dumps(m, ensure_ascii=False, sort_keys=True) == snap
    # «стало» менял кто-то ещё (не ровно исходное с записями) — не откатывается, записи как были
    q = _a11(edit_shall=filled_old + " Дополнено.", edit_shall_ai=SHALL11, filled_values=copy.deepcopy(old))
    assert V.fill_placeholders("СИНТ", q, {})[0] == 0 and q["filled_values"] == old
    # отмечено «Проверено — внести» — не откатывается
    r = _a11(edit_shall=filled_old, edit_shall_ai=SHALL11, filled_values=copy.deepcopy(old), force_apply={"6.1": True})
    assert V.fill_placeholders("СИНТ", r, {})[0] == 0 and r["filled_values"] == old and r["edit_shall"] == filled_old
    # правка по тому
    s = _a11(edit_shall="")
    s["volume_edits"] = {"6.1": {"edit_shall": filled_old, "edit_shall_ai": SHALL11, "edit_was": PAR.format(v="4.70"),
                                 "edit_was_src": {"file": F61, "loc": "стр. 29"}}}
    s["filled_values_volume"] = {"6.1": copy.deepcopy(old)}
    assert V.fill_placeholders("СИНТ", s, {})[0] == 2
    assert [r_["page"] for r_ in s["filled_values_volume"]["6.1"]] == [29, 29, 29]
    assert "<версия программы>" in s["volume_edits"]["6.1"]["edit_shall"]
    # восстановление текста по записям
    assert V._fill_reconstruct(SHALL11, old) == filled_old
    assert V._fill_reconstruct(SHALL11, old[:1] + [V._fill_rec("<нет такой>", "1", "", "", "")]) == ""


def test_unpaged_records_stay_without_page_cache(monkeypatch):
    from pmoos.pipeline import volumes as V
    monkeypatch.setattr(V, "_project_corpus", lambda project: {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.1": F61})
    monkeypatch.setattr(V, "source_texts", lambda project, a, **kw: [])
    old = [V._fill_rec("<год>", "1990-2019", "том 6.1", "", V.FILL_HOW_WAS)]
    m = _a11(edit_shall=SHALL11.replace("<год>", "1990-2019"), edit_shall_ai=SHALL11, filled_values=copy.deepcopy(old))
    V.fill_placeholders("СИНТ", m, {})
    # v0.59c: записи — по положению заглушки в «стало» («<год>» последняя), старая запись как была (без checked)
    assert m["filled_values"][-1] == old[0] and m["filled_values"][-1]["page"] == ""


# ─────────────── п. 2: пары заглушек одной единицы — по отличительным словам, взаимно однозначно ───────────────
SHALL61 = ("M = (Свх - Свых) * Q * N * [100 / (100 - g)] * 10^-6, т/год, где: Свх = <концентрация загрязняющих веществ "
           "на входе очистной установки, мг/л>, Свых = <концентрация загрязняющих веществ на выходе очистной установки, "
           "мг/л>, Q = <производительность установки, м3/сут>, g = <влажность осадка, %>")
CALC61 = ("Пересчитать количество отходов от установки мойки колес. Данные: производительность установки мойки колес "
          "(0,6 м3/час), концентрация загрязняющих веществ на входе и выходе очистной установки (4500 мг/л и 200 мг/л "
          "соответственно), влажность осадка (26%).")


def _a61(shall=SHALL61, calc=CALC61):
    return {"number": "61", "status": "accepted", "target_volumes": ["6.3"], "was_verified": True,
            "edit_location": "Том 6.3, п. 5.1, Таблица 5.5 (стр. 70)", "edit_was_src": {"file": F63, "loc": "стр. 70"},
            "edit_was": "M = ((Свх œ Свых) + (Свх œ Свых)) * Q * N * [100 / (100- g)] *10-6, т/год, где:",
            "edit_shall": shall, "calc_task": calc}


def test_in_out_pair_filled_from_own_page_by_distinctive_words(corpus):
    from pmoos.pipeline import volumes as V
    a = _a61()
    V.fill_placeholders("СИНТ", a, {"6.3": P70})
    recs = {r["placeholder"].split(" очистной")[0]: (r["value"], r["source"], r["page"], r["how"])
            for r in a["filled_values"]}
    assert recs["<концентрация загрязняющих веществ на входе"] == ("4500 мг/л", "том 6.3", 70, V.FILL_HOW_SRC)
    assert recs["<концентрация загрязняющих веществ на выходе"] == ("200 мг/л", "том 6.3", 70, V.FILL_HOW_SRC)
    assert recs["<влажность осадка, %>"] == ("26 %", "том 6.3", 70, V.FILL_HOW_SRC)
    assert "Свх = 4500 мг/л, Свых = 200 мг/л" in a["edit_shall"]
    assert "<производительность установки, м3/сут>" in a["edit_shall"]      # 0,6 м3/час — другая единица, как и было
    # второй проход ничего не меняет
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    assert V.fill_placeholders("СИНТ", a, {"6.3": P70})[0] == 0
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap
    # R4: верхнее «стало» на два тома — source всё равно «том 6.3»
    b = _a61()
    b["target_volumes"] = ["6.3", "6.1"]
    V.fill_placeholders("СИНТ", b, {"6.3": P70})
    assert {r["source"] for r in b["filled_values"]} == {"том 6.3"}


def test_in_out_pair_not_filled_without_distinctive_match(corpus):
    from pmoos.pipeline import volumes as V
    # на странице тома оба значения подписаны «на входе» — Свых не отличить → обе заглушки остаются
    p70 = P70.replace("в очищенной воде œ не более 200 мг/л", "на входе œ не более 200 мг/л")
    corpus[(F63, 70)] = [p70]
    a = _a61()
    V.fill_placeholders("СИНТ", a, {"6.3": p70})          # числа задания расчётчику подтверждаются текстом тома
    assert "<концентрация загрязняющих веществ на входе" in a["edit_shall"] and "4500" not in a["edit_shall"]
    assert [r["placeholder"] for r in a["filled_values"]] == ["<влажность осадка, %>"]
    # R2 (синтетика проверяющих): взвешенные 4500 (вход) / 150 (выход), нефтепродукты 200 / 200; ИИ написал «4500 и
    # 200» — 200 на выходе подписано нефтепродуктами, а 4500 — взвешенными: пара «не об одном» → Свх/Свых остаются
    p70b = P70.replace("взвешенные вещества в очищенной воде œ не более 200 мг/л", "взвешенные вещества в очищенной воде "
                       "œ не более 150 мг/л").replace("нефтепродукты в очищенной воде œ не более 20 мг/л",
                                                      "нефтепродукты в очищенной воде œ не более 200 мг/л")
    corpus[(F63, 70)] = [p70b]
    b = _a61()
    V.fill_placeholders("СИНТ", b, {"6.3": p70b})
    assert [r["placeholder"] for r in b["filled_values"]] == ["<влажность осадка, %>"]
    assert "Свх = <концентрация" in b["edit_shall"] and "Свых = <концентрация" in b["edit_shall"]
    # заглушки без отличительных слов («<концентрация, мг/л>» дважды) — тоже нет
    corpus[(F63, 70)] = [P70]
    c = _a61(shall=SHALL61.replace("<концентрация загрязняющих веществ на входе очистной установки, мг/л>",
                                   "<концентрация, мг/л>").replace(
        "<концентрация загрязняющих веществ на выходе очистной установки, мг/л>", "<концентрация, мг/л>"))
    V.fill_placeholders("СИНТ", c, {"6.3": P70})
    assert c["edit_shall"].count("<концентрация, мг/л>") == 2
    # прямая проверка сопоставления: единственное взаимно однозначное соответствие по собственным подписям «об одном»
    grp = [{"inner": "концентрация на входе очистной установки, мг/л"},
           {"inner": "концентрация на выходе очистной установки, мг/л"}]
    ch = {"4500": {"labels": ["взвешенные вещества в смываемой с автомобиля воде œ не более"]},
          "200": {"labels": ["взвешенные вещества в очищенной воде œ не более",
                             "нефтепродукты в смываемой с автомобиля воде œ не более"]}}
    assert V._fill_match_group(grp, ch) == {0: "4500", 1: "200"}
    # 200 на выходе подписано только нефтепродуктами (а 4500 — взвешенными): не об одном → нет
    ch2 = {"4500": ch["4500"], "200": {"labels": ["нефтепродукты в смываемой с автомобиля воде œ не более",
                                                   "нефтепродукты в очищенной воде œ не более"]}}
    assert V._fill_match_group(grp, ch2) == {}
    # и при единственных подписях разных веществ — нет (общее только «воде — не более»)
    ch3 = {"4500": ch["4500"], "200": {"labels": ["нефтепродукты в очищенной воде œ не более"]}}
    assert V._fill_match_group(grp, ch3) == {}
    # одно место подписано и входом, и выходом — само место не однозначно → не подходит никому
    ch4 = {"4500": {"labels": ["в смываемой воде; в очищенной воде œ не более"]}, "200": ch["200"]}
    assert V._fill_match_group(grp, ch4) == {}
    # заглушки без отличительных меток
    assert V._fill_match_group([{"inner": "концентрация, мг/л"}, {"inner": "концентрация, мг/л"}], ch) == {}


# ─────────────── п. 3: ключи записей и решение по №62 ───────────────
def test_records_always_have_all_keys(corpus):
    from pmoos.pipeline import volumes as V
    assert V._fill_rec("<x>", "1", "том 6.1", "29", V.FILL_HOW_WAS) == \
        {"placeholder": "<x>", "value": "1", "source": "том 6.1", "page": 29, "how": V.FILL_HOW_WAS}
    assert V._fill_rec("<x>", "1", "том 6.1", None, V.FILL_HOW_SRC)["page"] == ""
    assert V._fill_rec("<x>", "4.6", "том 6.1", 29, V.FILL_HOW_WAS, was_value="4.70")["was_value"] == "4.70"
    assert "was_value" not in V._fill_rec("<x>", "4.6", "том 6.1", 29, V.FILL_HOW_WAS, was_value="4.6")
    # старая запись без страницы/источника дополняется пустыми ключами, полная не меняется
    a = _a11()
    a["edit_shall"] = SHALL11.replace("<год>", "1990-2019")
    a["filled_values"] = [{"placeholder": "<год>", "value": "1990-2019", "how": V.FILL_HOW_WAS}]
    V.fill_placeholders("СИНТ", a, {})
    # v0.59c: записи — по положению заглушки в «стало» («<год>» последняя)
    assert a["filled_values"][-1] == {"placeholder": "<год>", "value": "1990-2019", "how": V.FILL_HOW_WAS,
                                      "source": "", "page": ""}
    assert all({"placeholder", "value", "source", "page", "how"} <= set(r) for r in a["filled_values"])
    assert all(isinstance(r["page"], int) for r in a["filled_values"][:-1])


def test_62_container_volume_under_source_placeholder_stays(corpus):
    """№62: все три заглушки — «<значение по ведомостям объемов работ>» (и объём контейнера): ИИ велит взять значения из
    ведомостей, которых в «было» нет, а замечание требует пересчёта количества отходов — ни одно не возвращается
    (в №17 ИИ сам отделил «<объем>» контейнера от «<значение по пересчёту>» — там 27 м3 возвращается)."""
    from pmoos.pipeline import volumes as V
    was = "составит 80 т (48 м3). Отходы накапливаются в металлический контейнер объемом 27 м3 на открытой площадке"
    shall62 = ("составит <значение по ведомостям объемов работ> т (<значение по ведомостям объемов работ> м3). Отходы "
               "накапливаются в металлический контейнер объемом <значение по ведомостям объемов работ> м3 на открытой "
               "площадке")
    assert V._fill_pairs_was(was, shall62, calc=True) == {}
    shall17 = shall62.replace("объемом <значение по ведомостям объемов работ> м3", "объемом <объем>")
    assert {i: v for i, (v, _f) in V._fill_pairs_was(was, shall17, calc=True).items()} == {2: "27 м3"}
