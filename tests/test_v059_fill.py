# -*- coding: utf-8 -*-
"""v0.59 «fill» (приёмка Т13а, ответы прогона 7): подстановка значений вместо заглушек ИИ без ИИ — из «было» того же
места (ИИ стёр значение тома: «РОСС RU.CG04.H00023», «от 28.02.2019 № 206», «27 м3») и из источников ответа (единственный
кандидат той же единицы, свой ПК, страница известна: Qог 0,213467 м3/с, 48 чел ПОС). Записи filled_values /
filled_values_volume, исходное «стало» — edit_shall_ai, правка «не завершена: значения подставлены программой —
проверьте», пометка «[◈ подставлено из … — проверить]» в сдаточных. Синтетика по образцу реальных ответов Опочки —
без ИИ и без базы."""
import copy
import json

import pytest
pytestmark = pytest.mark.usefixtures("opochka_title_pks")   # v0.62 (A-10): ПК томов — по титулам Опочки


# ─────────────── п. 1: из «было» — что возвращается, а что нет ───────────────
def test_fill_pairs_was_restores_requisites_and_values():
    from pmoos.pipeline.volumes import _fill_pairs_was
    was = ("Расчет проводился на высоте 2 м («уровень дыхания») по УПРЗА «Эколог» (сертификат № РОСС RU.CG04.H00023.), "
           "реализующему приложения МРР-2017 œ версия 4.70 Copyright © 1990- 2019 ФИРМА «ИНТЕГРАЛ».")
    shall = ("Расчет проводился на высоте <значение по МРР-2017> м («уровень дыхания») по УПРЗА «Эколог» (сертификат № "
             "<номер сертификата>), реализующему приложения МРР-2017 œ версия <версия программы> Copyright © <год> ФИРМА "
             "«ИНТЕГРАЛ».")
    # №11: расчётный ответ, но высота — исходное данное (м), а не результат; МРР-2017 названа в самом «было»
    got = _fill_pairs_was(was, shall, calc=True)
    assert {i: v for i, (v, _f) in got.items()} == {0: "2", 1: "РОСС RU.CG04.H00023", 2: "4.70", 3: "1990-2019"}
    assert got[0][1] == "m"
    # №23: реквизит целиком — две заглушки подряд, по одной на слово «было»
    assert {i: v for i, (v, _f) in _fill_pairs_was(
        "постановлением Правительства РФ от 28.02.2019 № 206 «Об утверждении»",
        "постановлением Правительства РФ от <дата> № <номер> «Об утверждении»").items()} == {0: "28.02.2019", 1: "206"}
    # №28: шифр раздела с хвостом скобки и тире PDF — без них
    assert _fill_pairs_was("раздела 717/14/15-П-2/ПОС1) œ привозной водой",
                           "раздела <номер раздела ПОС>) — привозной водой")[0][0] == "717/14/15-П-2/ПОС1"


def test_fill_pairs_was_keeps_hands_off_new_values():
    from pmoos.pipeline.volumes import _fill_pairs_was
    # №17: «<значение по пересчёту>» — значение должно стать другим; «<объем>» — голая заглушка: 27 м3 возвращается
    got = _fill_pairs_was("составит 315,4 т (350,4 м3). в металлический контейнер объемом 27 м3 на открытой площадке",
                          "составит <значение по пересчёту> т (<значение по пересчёту> м3). в <тип контейнера> объемом "
                          "<объем> на <характеристики площадки>", calc=True)
    assert {i: v for i, (v, _f) in got.items()} == {3: "27 м3"}
    # №62: результат расчёта (т, м3) «по ведомостям» — не возвращается, даже объём контейнера (та же заглушка)
    assert _fill_pairs_was("составит 80 т (48 м3). контейнер объемом 27 м3 на",
                           "составит <значение по ведомостям объемов работ> т (<значение по ведомостям объемов работ> м3). "
                           "контейнер объемом <значение по ведомостям объемов работ> м3 на", calc=True) == {}
    # №53: заглушка называет НОВЫЙ источник (справка № 7794 — её нет в «было») — старые значения не возвращаются
    assert _fill_pairs_was("Коэффициент стратификации атмосферы 160 2 Коэффициент рельефа",
                           "Коэффициент стратификации атмосферы <значение по справке № 7794> 2 Коэффициент рельефа") == {}
    # тот же источник назван в «было» — возвращается
    assert _fill_pairs_was("Коэффициент стратификации атмосферы 160 по справке № 7794",
                           "Коэффициент стратификации атмосферы <значение по справке № 7794> по справке № 7794")[0][0] == "160"
    # №55: «<год>» возвращается, «<значение по данным дорожного управления>» (новые данные) — нет
    got = _fill_pairs_was("на 2045 г.: - интенсивность движения - 5361 автомобилей в сутки;",
                          "на <год>: - интенсивность движения - <значение по данным дорожного управления> автомобилей в сутки;")
    assert {i: v for i, (v, _f) in got.items()} == {0: "2045 г."}      # с точкой сокращения
    # строка таблицы под несколькими «<значение>» подряд — голые числа не раскладываются (среди них результаты)
    assert _fill_pairs_was("Светильник 12800 4380 6,35", "Светильник <значение> <значение> <значение>") == {}
    # заглушка со значением внутри, перечень под одной заглушкой, слова без цифр, ссылка на таблицу — не значения
    assert _fill_pairs_was("протяженность – 5920 м", "протяженность – <5920 м>") == {}
    assert _fill_pairs_was("критериев: 1) место обитания; 2) добыча.", "критериев: <перечень критериев>.") == {}
    assert _fill_pairs_was("в металлический контейнер объемом", "в <тип контейнера> объемом") == {}
    assert _fill_pairs_was("приведены в таблице 5.4 тома", "приведены в <ссылка на таблицу> тома") == {}
    # ИИ переписал участок своими словами вместе с заглушкой — не один к одному, не возвращается
    assert _fill_pairs_was("на высоте 2 м", "на высоте около <значение> м") == {}


# ─────────────── п. 2: из источников ответа — единственный кандидат, свой ПК, страница ───────────────
def _src_answer(shall, tv="6.3"):
    return {"number": "51", "status": "accepted", "target_volumes": [tv], "edit_was": "", "edit_shall": shall,
            "sources": [], "calc_task": ""}


def test_fill_from_sources_rules():
    from pmoos.pipeline import volumes as V
    pos = [("ПОС1_том 5.1.3, стр. 100", "Максимальное количество работающих 48 чел. Рабочие 41 чел., ИТР 5 чел.")]
    a = _src_answer("рассчитано по максимальному количеству работающих на площадке (<значение по ПОС> чел.).")
    new, recs = V._fill_from_sources(a, "", a["edit_shall"], project=None, pool=pos, was_all="", confirm="", calc=False,
                                     files=[])
    assert new == "рассчитано по максимальному количеству работающих на площадке (48 чел.)."
    assert recs == [{"placeholder": "<значение по ПОС>", "value": "48", "source": "ПОС1_том 5.1.3", "page": 100,
                     "how": V.FILL_HOW_SRC}]
    # чужой ПК (ПОС1 ПК 2 для тома 6.3) — не подставляется
    pos2 = [("ПОС1_том 5.1.2, стр. 100", pos[0][1])]
    assert V._fill_from_sources(a, "", a["edit_shall"], project=None, pool=pos2, was_all="", confirm="", calc=False,
                                files=[])[1] == []
    # два источника с разными значениями — не подставляется (подсказка остаётся)
    pos3 = pos + [("ПОС1_том 5.1.3, стр. 102", "Максимальное количество работающих на площадке 52 чел.")]
    assert V._fill_from_sources(a, "", a["edit_shall"], project=None, pool=pos3, was_all="", confirm="", calc=False,
                                files=[])[1] == []
    # страница источника неизвестна — не подставляется
    assert V._fill_from_sources(a, "", a["edit_shall"], project=None, pool=[("ПОС1_том 5.1.3", pos[0][1])], was_all="",
                                confirm="", calc=False, files=[])[1] == []
    # общий документ без тома (ИЭИ) — годится для любого ПК; но не для заглушки, которая называет другой источник (ПОС)
    pos4 = [("116-25С-ИЭИ, стр. 20", "Максимальное количество работающих на площадке составит 48 чел.")]
    assert V._fill_from_sources(a, "", a["edit_shall"], project=None, pool=pos4, was_all="", confirm="", calc=False,
                                files=[])[1] == []
    a2 = _src_answer("рассчитано по максимальному количеству работающих на площадке (<значение> чел.).")
    assert V._fill_from_sources(a2, "", a2["edit_shall"], project=None, pool=pos4, was_all="", confirm="", calc=False,
                                files=[])[1][0]["source"] == "116-25С-ИЭИ"
    # значение самого «было» — не «данные из источников» (это затирание)
    assert V._fill_from_sources(a, "", a["edit_shall"], project=None, pool=pos, was_all="работающих 48 чел", confirm="",
                                calc=False, files=[])[1] == []
    # №61: единица та же, а не основа («<…, м3/сут>» ≠ «0,6 м3/час»); «<…по расчёту>» и марка — не заполняются
    b = _src_answer("Q = <производительность установки, м3/сут>, g = <влажность осадка, %>")
    src = [("том 6.3, стр. 70", "производительность установки Q = 0,6 м3/час; влажность осадка, 26% (по протоколу)")]
    new, recs = V._fill_from_sources(b, "", b["edit_shall"], project=None, pool=src, was_all="", confirm="", calc=True,
                                     files=[])
    assert new == "Q = <производительность установки, м3/сут>, g = 26 %" and [r["value"] for r in recs] == ["26 %"]
    c = _src_answer("Светильник <марка светильника> — <количество по расчёту> шт.")
    assert V._fill_from_sources(c, "", c["edit_shall"], project=None, pool=[
        ("ТКР.НО_том 3.4.3, стр. 35", "Монтаж светильника FREGAT LED шт 13")], was_all="", confirm="", calc=False,
        files=[])[1] == []


def test_fill_from_calc_task_needs_page_of_own_volume(monkeypatch):
    """№12: Qог из задания расчётчику подставляется, когда число с той же единицей стоит на странице своего тома (и
    «куб.м/с» = «м3/с»); страницы нет — остаётся подсказка."""
    from pmoos.pipeline import volumes as V
    page = ("Объёмный расход отработавших газов (Qог): Температура отработавших газов Tог=723 [К] "
            "Qог=8.72*0.000001*bэ*Рэ/(1.31/(1+Тог/273))=0.213467 [м3/с]")
    monkeypatch.setattr(V, "_project_corpus", lambda p: {"pages": {("ООС_том 6.1.pdf", 184): [page]}, "key": "",
                                                           "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda p, t="OOS": {"6.1": "ООС_том 6.1.pdf"})
    a = {"number": "12", "status": "accepted", "target_volumes": ["6.1"], "edit_was": "", "sources": [],
         "edit_shall": "Объем ГВС для ДЭС (ИЗА № 5501, № 5502, № 5503) принят равным <уточнённое значение> куб.м/с.",
         "calc_task": "Пересчитать объем ГВС для ДЭС. Объёмный расход отработавших газов (Qог) рассчитан по формуле "
                      "Qог=8,72*0,000001*bэ*Рэ/(1,31/(1+Тог/273))=0,213467 м3/с, где Тог=723 К (приложение 3.1)."}
    n, ctx = V.fill_placeholders("P", a, {"6.1": page})
    assert n == 1
    assert a["edit_shall"] == "Объем ГВС для ДЭС (ИЗА № 5501, № 5502, № 5503) принят равным 0,213467 куб.м/с."
    assert a["edit_shall_ai"].endswith("<уточнённое значение> куб.м/с.")
    assert a["filled_values"] == [{"placeholder": "<уточнённое значение>", "value": "0,213467", "source": "том 6.1",
                                   "page": 184, "how": V.FILL_HOW_SRC}]
    assert ctx and "0.213467" in ctx[0]                 # страница — в контекст сверки чисел
    # числа нет на страницах своего тома — не подставляется
    b = copy.deepcopy(a)
    b["edit_shall"], b.pop("edit_shall_ai"), b.pop("filled_values")
    b["edit_shall"] = "Объем ГВС принят равным <уточнённое значение> куб.м/с."
    monkeypatch.setattr(V, "_project_corpus", lambda p: {"pages": {}, "key": "", "tokens": "", "text": ""})
    assert V.fill_placeholders("P", b, {"6.1": page})[0] == 0 and "<уточнённое значение>" in b["edit_shall"]


# ─────────────── п. 3–5: записи, edit_shall_ai, тома, эксперт, повтор ───────────────
WAS = "В соответствии с постановлением Правительства РФ от 28.02.2019 № 206 «Об утверждении Положения» критерии: 1) а; 2) б."
SHALL = "В соответствии с постановлением Правительства РФ от <дата> № <номер> «Об утверждении Положения» критерии: <перечень критериев>."


def test_fill_placeholders_records_and_idempotent():
    from pmoos.pipeline import volumes as V
    a = {"number": "23", "status": "accepted", "target_volumes": ["6.1"], "edit_was": WAS, "edit_shall": SHALL,
         "was_verified": True}
    n, _ctx = V.fill_placeholders(None, a, {})
    assert n == 1
    assert a["edit_shall"] == SHALL.replace("<дата>", "28.02.2019").replace("<номер>", "206")
    assert a["edit_shall_ai"] == SHALL
    # v0.59c (ревизия Т14в): без проекта кэша страниц нет — сверки со страницей места не было: source несёт пометку
    # «страница не сверена» (её печатают все потребители записи), ключ checked=false — для кода
    assert [(r["placeholder"], r["value"], r["how"], r["source"], r["checked"]) for r in a["filled_values"]] == \
        [("<дата>", "28.02.2019", V.FILL_HOW_WAS, "том 6.1, " + V.FILL_UNCHECKED, False),
         ("<номер>", "206", V.FILL_HOW_WAS, "том 6.1, " + V.FILL_UNCHECKED, False)]
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    assert V.fill_placeholders(None, a, {})[0] == 0                 # повтор ничего не меняет
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap
    # «стало» эксперта не трогается
    b = {"number": "23", "status": "edited", "expert_fields": ["edit_shall"], "edit_was": WAS, "edit_shall": SHALL}
    assert V.fill_placeholders(None, b, {})[0] == 0 and b["edit_shall"] == SHALL and "filled_values" not in b
    # правка по тому — своё «было», записи в filled_values_volume, исходник в volume_edits[том].edit_shall_ai
    c = {"number": "72", "status": "accepted", "target_volumes": ["6.1", "6.2"], "edit_was": "", "edit_shall": "",
         "volume_edits": {"6.1": {"edit_was": WAS, "edit_shall": SHALL, "edit_location": "Том 6.1"},
                          "6.2": {"edit_was": "", "edit_shall": SHALL, "edit_location": "Том 6.2"}}}
    assert V.fill_placeholders(None, c, {})[0] == 1
    assert "<дата>" not in c["volume_edits"]["6.1"]["edit_shall"] and c["volume_edits"]["6.1"]["edit_shall_ai"] == SHALL
    assert c["volume_edits"]["6.2"]["edit_shall"] == SHALL          # без «было» — нечего возвращать
    assert list(c["filled_values_volume"]) == ["6.1"] and "filled_values" not in c


# ─────────────── п. 4: «правка не завершена: значения подставлены программой — проверьте», флаги, пометки ───────────────
def _filled_answer():
    from pmoos.pipeline import volumes as V
    a = {"number": "23", "status": "accepted", "target_volumes": ["6.1"], "edit_was": WAS, "edit_shall": SHALL,
         "was_verified": True, "answer": "Внесены реквизиты.", "edit_location": "Том 6.1, п. 6.5"}
    V.fill_placeholders(None, a, {})
    a["edit_shall"] = a["edit_shall"].replace("<перечень критериев>", "1) а; 2) б")      # остальное заполнил эксперт? нет —
    return a                                                                             # просто без заглушек


def test_ready_state_and_flags_until_expert_checks():
    from pmoos.pipeline import block1_answers as B
    from pmoos.pipeline import volumes as V
    from pmoos.output import answers_table as T
    a = _filled_answer()
    rs = B.ready_state(a)
    assert rs["incomplete"] and rs["reason"].startswith("проверить значения, подставленные программой")
    # v0.59b, F13: один вид источника; v0.59c: без кэша страниц — «страница не сверена» доходит до причины
    assert "«<дата>» → «28.02.2019» (из «было»: том 6.1, страница не сверена)" in rs["reason"]
    assert "значения подставлены программой" in T.review_flags(a)
    notes = T.t13_notes(a)
    assert any(x.startswith("◈ ПОДСТАВЛЕНО ПРОГРАММОЙ ВМЕСТО ЗАГЛУШЕК ИИ") and "проверить" in x for x in notes)
    assert "◈" in T.LEGEND
    # заглушка осталась — причина «заполнить поля», подстановка — в дополнении
    b = copy.deepcopy(a)
    b["edit_shall"] = b["edit_shall"].replace("1) а; 2) б", "<перечень критериев>")
    r2 = B.not_ready_reason(b)
    assert r2.startswith("заполнить поля") and "значения подставлены программой вместо заглушек ИИ — проверить" in r2
    # эксперт поправил «стало» — проверил: правка завершена, флага нет, строка — «проверено экспертом»
    c = copy.deepcopy(a)
    c["expert_fields"] = ["edit_shall"]
    assert V.filled_unreviewed(c) == [] and not B.ready_state(c)["incomplete"]
    assert "значения подставлены программой" not in T.review_flags(c)
    assert any("(проверено экспертом)" in x for x in T.t13_notes(c))
    # «проверено — внести» (force_apply) — тоже проверено
    d = copy.deepcopy(a)
    d["force_apply"] = {"6.1": True}
    assert V.filled_unreviewed(d) == []
    assert V.filled_unreviewed(dict(a, force_apply={"6.2": True})) == a["filled_values"]


def test_mark_filled_in_printed_text_only():
    from pmoos.output import answers_table as T
    a = _filled_answer()
    printed = T.mark_text(a["edit_shall"], a)
    assert "[◈" not in a["edit_shall"]                                     # в само «стало» пометка не пишется
    assert "от 28.02.2019 [◈ подставлено из «было»: том 6.1, страница не сверена — проверить] № 206 [◈ подставлено из " \
           "«было»: том 6.1, страница не сверена — проверить] «Об утверждении" in printed      # v0.59c: без кэша страниц
    # короткое значение («2») помечается только на своём месте — по словам перед ним, а не каждое «2» текста
    from pmoos.pipeline import volumes as V
    b = {"number": "36", "status": "accepted", "target_volumes": ["6.2"], "was_verified": True,
         "edit_was": "Расчет 2 вариантов проводился на высоте 2 м по методике МРР-2017 над землёй.",
         "edit_shall": "Расчет 2 вариантов проводился на высоте <значение по МРР-2017> м по методике МРР-2017 над землёй."}
    V.fill_placeholders(None, b, {})
    out = T.mark_text(b["edit_shall"], b)
    assert out.count("[◈") == 1 and "на высоте 2 [◈ подставлено из «было»: том 6.2, страница не сверена — проверить] м" in out
    # блок печати сдаточных: пометка в «СТАЛО» и строка «◈ ПОДСТАВЛЕНО…»
    blk = T._edit_block(a)
    assert blk.count("[◈") == 2 and "◈ ПОДСТАВЛЕНО ПРОГРАММОЙ ВМЕСТО ЗАГЛУШЕК ИИ" in blk
    assert T.filled_positions("a <xx> b <yy> c", "a 1 b <yy> c") == [(2, 3, "<xx>")]
    assert T.filled_positions("a <xx> b", "другой текст") == []


# ─────────────── доработка после проверки: точка сокращения «2045 г.» и пометка только в своём «стало» ───────────────
def test_fill_keeps_abbreviation_dot_and_marks_only_own_text():
    from pmoos.pipeline import volumes as V
    from pmoos.output import answers_table as T
    # №55: «<год>» на месте «2045 г.» — точка сокращения входит в значение, «стало» остаётся «на 2045 г.: …»
    a = {"number": "55", "status": "accepted", "target_volumes": ["6.3"], "was_verified": True,
         "edit_was": "на 2045 г.: - интенсивность движения - 5361 автомобилей в сутки;",
         "edit_shall": "на <год>: - интенсивность движения - <значение по данным дорожного управления> автомобилей в сутки;"}
    V.fill_placeholders(None, a, {})
    assert a["edit_shall"].startswith("на 2045 г.: - интенсивность")
    assert [r["value"] for r in a["filled_values"]] == ["2045 г."]
    # точка уже стоит в «стало» за заглушкой — второй раз не берётся
    assert V._fill_pairs_was("срок службы 25 лет. Далее", "срок службы <срок>. Далее")[0][0] == "25 лет"
    # №12: задание расчётчику содержит то же число (это число самого ИИ) — пометка «[◈ подставлено…]» туда не ставится,
    # хотя запасной поиск «первое вхождение» в своём «стало» работает
    b = {"number": "12", "status": "accepted", "target_volumes": ["6.1"],
         "edit_shall_ai": "Объёмный расход ГВС ИЗА 6001 принят <уточнённое значение> куб.м/с по приложению 3.1.",
         "edit_shall": "Объёмный расход ГВС ИЗА 6001 принят 0,213467 куб.м/с по приложению 3.1.",
         "filled_values": [{"placeholder": "<уточнённое значение>", "value": "0,213467", "source": "том 6.1", "page": 184,
                            "how": V.FILL_HOW_SRC}],
         "calc_task": "Пересчитать выбросы ДЭС: Qог=8,72*0,000001*bэ*Рэ/(1,31/(1+Тог/273))=0,213467 м3/с, Тог=723 К."}
    assert T.mark_text(b["edit_shall"], b).count("[◈") == 1
    assert "[◈" not in T.mark_text(b["calc_task"], b)
    # другой порядок слов в печати (запасной поиск) — но текст тот же, «стало»: пометка ставится
    assert T.mark_text("Объёмный расход ГВС ИЗА 6001 принят равным 0,213467 куб.м/с.", b).count("[◈") == 1


# ─────────────── перепроверка (_reflag): подстановка до флагов, затирание снимается, повтор без изменений ───────────────
def test_reflag_fills_then_flags_and_second_pass_is_stable(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline import block1_answers as B
    vol = ("Глава 6. " + WAS + " Далее текст тома про водные объекты и критерии отнесения к рыбохозяйственным. " * 3)
    a = {"number": "23", "status": "accepted", "target_volumes": ["6.1"], "edit_was": WAS, "edit_shall": SHALL,
         "was_verified": True, "answer": "Внесены реквизиты постановления.", "edit_location": "Том 6.1, п. 6.5",
         "shall_placeholder_wipes": ["28.02.2019 № 206"], "remark": "Том 6.1, п. 6.5. Уточнить критерии."}
    answers = [a]
    r1 = V._reflag("СИНТ", answers, {"6.1": vol})
    assert r1["changed"] >= 1
    assert "28.02.2019 № 206" in a["edit_shall"] and a["edit_shall_ai"] == SHALL
    assert a["shall_placeholder_wipes"] == []                      # затирание снято — значение возвращено
    assert len(a["filled_values"]) == 2
    rs = B.ready_state(a)
    assert rs["incomplete"] and "подставлен" in rs["reason"]        # заглушка осталась + подстановка — в причине
    snap = json.dumps(answers, ensure_ascii=False, sort_keys=True)
    r2 = V._reflag("СИНТ", answers, {"6.1": vol})
    assert r2["changed"] == 0 and json.dumps(answers, ensure_ascii=False, sort_keys=True) == snap
