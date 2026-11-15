# -*- coding: utf-8 -*-
"""v0.59c «fill» (финальная приёмка Т14в, три мелочи по ответам Опочки, прогон 21):
1. №11: флаг «заглушка вместо значения из тома» называл «4.70» — значение из «было» ИИ (стр. 35 тома 6.1), тогда как на
   месте правки (стр. 29, edit_was_src) стоит «версия 4.6». Теперь answer_wipes(a, project) при надёжной странице места
   и «было», стоящем дословно на другой странице, называет затирание значением со страницы места («4.6 (на месте правки,
   стр. 29; в «было» ИИ — «4.70» со стр. 35)»), а если по окружению значения там нет — честно: «в «было» ИИ — «4.70» со
   стр. 35; на месте правки (стр. 29) в том же окружении не найдено». Остальные затирания — как были; без project — как раньше.
2. №61: порядок записей filled_values — по положению заглушки в «стало» (в проде «26 %» первой — история перепроверок,
   при чистом проходе «4500 мг/л» первой); перепроверка существующих записей приводит порядок к тому же виду и считается
   изменением (ответ сохраняется), повторный проход ничего не меняет.
3. Без кэша страниц тома подстановка «из «было»» идёт без сверки со страницей места (page «») — запись несёт
   "checked": false, а source — «том 6.1, страница не сверена» (пометку печатают все потребители записи); само поведение не
   меняется.
Синтетика по образцу реальных ответов Опочки — кэш страниц подменяется, ИИ и база не нужны."""
import copy
import json

import pytest

F61 = "Раздел ПД №6_ООС_том 6.1.pdf"
F63 = "Раздел ПД №6_ООС_том 6.3.pdf"
PAR = ("Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте {h} м \n(«уровень дыхания») по "
       "утвержденному и рекомендованному к применению в установленном по-\nрядке программному комплексу УПРЗА «Эколог» "
       "(сертификат в системе Госстандарта РФ № \nРОСС RU.CG04.H00023.), реализующему приложения МРР-2017 œ версия {v} "
       "Copyright © 1990-\n2019 ФИРМА «ИНТЕГРАЛ».")
P29 = "Принятые в расчетах условия и допущения: " + PAR.format(h="2", v="4.6") + " Исходные данные для расчетов приняты."
P35 = "Период эксплуатации. " + PAR.format(h="2", v="4.70") + " Расчеты рассеивания выполнены при следующих условиях."
P101 = ("6.6. Оценка ущерба водным биоресурсам \n \nВ соответствии с постановлением Правительства РФ от 28.02.2019 № 206 "
        "«Об утверждении \nПоложения об отнесении водного объекта к водным объектам рыбохо-\nзяйственного значения», "
        "отнесение водного объекта производится по критериям.")
P70 = ("где: \nСвх œ концентрации загрязняющих веществ на входе очистной установки, мг/л, \nСвых œ концентрации "
       "загрязняющих веществ на выходе очистной установки, (в оборотной \nводе) мг/л, \nQ œ производительность установки, "
       "м3/сут, g œ влажность осадка, 26%. Смываемая с автомобиля вода имеет следующие \nпараметры: \n- взвешенные "
       "вещества в смываемой с автомобиля воде œ не более 4500 мг/л; \n- взвешенные вещества в очищенной воде œ не более "
       "200 мг/л.")
WAS11 = PAR.format(h="2", v="4.70")                       # «было» ИИ — абзац стр. 35 целиком
SHALL11_AI = ("Расчет рассеивания загрязняющих веществ в атмосферном воздухе проводился на высоте <значение по МРР-2017> м "
              "(«уровень дыхания») по утвержденному и рекомендованному к применению в установленном порядке программному "
              "комплексу УПРЗА «Эколог» (сертификат в системе Госстандарта РФ № <номер сертификата>), реализующему "
              "приложения МРР-2017 œ версия <версия программы> Copyright © <год> ФИРМА «ИНТЕГРАЛ».")
# «стало» №11 после подстановки v0.59b (как в проде прогона 21): три значения со стр. 29, «<версия программы>» осталась
SHALL11_FILLED = (SHALL11_AI.replace("<значение по МРР-2017>", "2").replace("<номер сертификата>", "РОСС RU.CG04.H00023")
                  .replace("<год>", "1990-2019"))
AI61 = ("Расчет объемов образования отходов (осадков) при механической очистке сточных вод производится по формуле: "
        "M = (Свх - Свых) * Q * N * [100 / (100 - g)] * 10^-6, т/год, где: Свх = <концентрация загрязняющих веществ на "
        "входе очистной установки, мг/л>, Свых = <концентрация загрязняющих веществ на выходе очистной установки, мг/л>, "
        "Q = <производительность установки, м3/сут>, N = <количество рабочих суток в году, сут.>, g = <влажность осадка, %>")
SHALL61 = (AI61.replace("<концентрация загрязняющих веществ на входе очистной установки, мг/л>", "4500 мг/л")
           .replace("<концентрация загрязняющих веществ на выходе очистной установки, мг/л>", "200 мг/л")
           .replace("<влажность осадка, %>", "26 %"))
REC61 = {  # записи №61 в порядке ПРОДА (история: сначала v0.59.0 — 26 %, потом миграция v0.59b — 4500/200)
    "g": {"placeholder": "<влажность осадка, %>", "value": "26 %", "source": "том 6.3", "page": 70,
          "how": "из источника ответа"},
    "in": {"placeholder": "<концентрация загрязняющих веществ на входе очистной установки, мг/л>", "value": "4500 мг/л",
           "source": "том 6.3", "page": 70, "how": "из источника ответа"},
    "out": {"placeholder": "<концентрация загрязняющих веществ на выходе очистной установки, мг/л>", "value": "200 мг/л",
            "source": "том 6.3", "page": 70, "how": "из источника ответа"},
}


@pytest.fixture
def corpus(monkeypatch):
    """Кэш страниц проекта «СИНТ» и тома ООС — без bm25_corpus.pkl и базы."""
    from pmoos.pipeline import volumes as V
    pages = {(F61, 29): [P29], (F61, 35): [P35], (F61, 101): [P101], (F63, 70): [P70]}
    monkeypatch.setattr(V, "_project_corpus", lambda project: {"pages": pages, "key": "", "tokens": "", "text": ""}
                        if project == "СИНТ" else {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.1": F61, "6.3": F63})
    monkeypatch.setattr(V, "source_texts", lambda project, a, **kw: [])
    return pages


def _a11(**kw):
    """№11 как в проде прогона 21: «было» ИИ — абзац стр. 35 («4.70»), место правки (edit_was_src) — стр. 29, три
    значения подставлены со стр. 29, «<версия программы>» — заглушка."""
    a = {"number": "11", "status": "accepted", "target_volumes": ["6.1"], "was_verified": True, "was_score": 0.91,
         "edit_location": "Том 6.1, п. 3.3.1, Таблица 3.8 (стр. 29)", "edit_was": WAS11,
         "edit_shall": SHALL11_FILLED, "edit_shall_ai": SHALL11_AI,
         "calc_task": "Пересчитать рассеивание на период реконструкции с учетом уточненных высот источников.",
         "edit_was_src": {"file": F61, "loc": "стр. 29", "score": 1.0},
         "filled_values": [
             {"placeholder": "<значение по МРР-2017>", "value": "2", "source": "том 6.1", "page": 29, "how": "из «было»"},
             {"placeholder": "<номер сертификата>", "value": "РОСС RU.CG04.H00023", "source": "том 6.1", "page": 29,
              "how": "из «было»"},
             {"placeholder": "<год>", "value": "1990-2019", "source": "том 6.1", "page": 29, "how": "из «было»"}]}
    a.update(kw)
    return a


def _a61(recs, **kw):
    a = {"number": "61", "status": "accepted", "target_volumes": ["6.3"], "was_verified": True, "calc_task": "",
         "edit_location": "Том 6.3, п. 5.1, Таблица 5.5 (стр. 70)", "edit_was_src": {"file": F63, "loc": "стр. 70"},
         "edit_was": "Расчет объемов образования отходов (осадков) при механической и биологической очистке сточных вод "
                     "производится по формуле: M = ((Свх œ Свых) + (Свх œ Свых)) * Q * N * [100 / (100- g)] *10-6, т/год, "
                     "где:",
         "edit_shall": SHALL61, "edit_shall_ai": AI61, "filled_values": [copy.deepcopy(REC61[k]) for k in recs]}
    a.update(kw)
    return a


LABEL11 = "4.6 (на месте правки, стр. 29; в «было» ИИ — «4.70» со стр. 35)"


# ─────────────── п. 1: затирание — значением со страницы места правки ───────────────
def test_wipe_label_names_place_page_value(corpus):
    """№11 Опочки: «было» ИИ дословно на стр. 35 («4.70»), место — стр. 29 («4.6») → флаг называет «4.6» и честно
    говорит, откуда «4.70»; без project — как раньше («4.70»); остальные ключи ответа не трогаются."""
    from pmoos.pipeline import volumes as V
    a = _a11()
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    assert V.answer_wipes(a) == ["4.70"]
    assert V.answer_wipes(a, "СИНТ") == [LABEL11]
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap
    # через перепроверку флагов (как reverify_answers → _reflag → _reflag_t13): поле shall_placeholder_wipes честное
    V._reflag_t13("СИНТ", a, {"6.1": P29 + " " + P35}, ["6.1"])
    assert a["shall_placeholder_wipes"] == [LABEL11]
    # повтор ничего не меняет
    assert V._reflag_t13("СИНТ", a, {"6.1": P29 + " " + P35}, ["6.1"]) == 0


def test_wipe_label_unit_kept_and_values_on_place_page_untouched(corpus):
    """Неподставленное «стало» (все четыре заглушки): «2 м» и «РОСС…», «1990- 2019» стоят и на стр. 29 — подписи как
    были; на стр. 29 высота другая («5 м») → «5 м (на месте правки…; в «было» ИИ — «2 м» со стр. 35)» — единица
    затирания сохраняется."""
    from pmoos.pipeline import volumes as V
    a = _a11(edit_shall=SHALL11_AI, filled_values=None)
    a.pop("filled_values")
    assert V.answer_wipes(a) == ["2 м", "РОСС RU.CG04.H00023", "4.70", "1990- 2019"]
    assert V.answer_wipes(a, "СИНТ") == ["2 м", "РОСС RU.CG04.H00023", LABEL11, "1990- 2019"]
    corpus[(F61, 29)] = ["Принятые в расчетах условия и допущения: " + PAR.format(h="5", v="4.6")]
    assert V.answer_wipes(a, "СИНТ") == ["5 м (на месте правки, стр. 29; в «было» ИИ — «2 м» со стр. 35)",
                                         "РОСС RU.CG04.H00023", LABEL11, "1990- 2019"]


def test_wipe_label_honest_when_no_value_by_context(corpus):
    """Место правки надёжно (edit_was_src — стр. 101), но слов-окружения «версия …» там нет → «в «было» ИИ — «4.70» со
    стр. 35; на месте правки (стр. 101) в том же окружении не найдено» (ревизия Т14в: не «его нет» — проверяется лишь
    то же окружение слов, значение может стоять на странице в пересказанных ИИ словах)."""
    from pmoos.pipeline import volumes as V
    a = _a11(edit_was_src={"file": F61, "loc": "стр. 101", "score": 1.0})
    assert V.answer_wipes(a, "СИНТ") == ["в «было» ИИ — «4.70» со стр. 35; на месте правки (стр. 101) в том же окружении "
                                         "не найдено"]
    assert not any("его нет" in x for x in V.answer_wipes(a, "СИНТ"))


def test_wipe_label_unchanged_when_place_unreliable_or_no_corpus(corpus):
    """Страница места ненадёжна («(стр. 29)» только из текста ИИ), страницы места нет в кэше, проект без кэша,
    «было» не подтверждено — подпись прежняя «4.70» (ничего не выдумывается)."""
    from pmoos.pipeline import volumes as V
    a = _a11(edit_was_src={"file": "том 6.1", "loc": ""})
    assert V.answer_wipes(a, "СИНТ") == ["4.70"]
    b = _a11(edit_was_src={"file": F61, "loc": "стр. 7", "score": 1.0})
    assert V.answer_wipes(b, "СИНТ") == ["4.70"]
    assert V.answer_wipes(_a11(), "ДРУГОЙ") == ["4.70"]
    c = _a11(was_verified=False, edit_was_unverified=WAS11)
    assert V.answer_wipes(c, "СИНТ") == []                 # непроверенный пересказ — не «было» (как раньше)


def test_wipe_same():
    from pmoos.pipeline.volumes import _wipe_same
    assert _wipe_same("2 м", "2") and _wipe_same("1990- 2019", "1990-2019") and _wipe_same("4.70", "4.70")
    assert not _wipe_same("4.70", "4.7") and not _wipe_same("200 мг/л", "20") and not _wipe_same("", "2")
    assert not _wipe_same("2 м", "")


# ─────────────── п. 2: порядок записей — по положению заглушки в «стало» ───────────────
def test_filled_values_reordered_by_position_on_reverify(corpus):
    """№61 в проде: [26 %, 4500, 200] → перепроверка приводит к порядку заглушек в «стало» [4500, 200, 26 %], это
    считается изменением (ответ сохранится), содержание записей то же; повтор — 0 изменений."""
    from pmoos.pipeline import volumes as V
    a = _a61(["g", "in", "out"])
    n, _ctx = V.fill_placeholders("СИНТ", a, {"6.3": P70})
    assert n == 1
    assert [r["value"] for r in a["filled_values"]] == ["4500 мг/л", "200 мг/л", "26 %"]
    assert a["filled_values"] == [REC61["in"], REC61["out"], REC61["g"]]
    assert a["edit_shall"] == SHALL61 and a["edit_shall_ai"] == AI61
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    assert V.fill_placeholders("СИНТ", a, {"6.3": P70})[0] == 0
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap
    # уже в порядке места — ничего не меняется
    b = _a61(["in", "out", "g"])
    assert V.fill_placeholders("СИНТ", b, {"6.3": P70})[0] == 0
    assert [r["value"] for r in b["filled_values"]] == ["4500 мг/л", "200 мг/л", "26 %"]


def test_fill_order_rules():
    """_fill_order: одинаковые заглушки — по значению на месте; «стало» переписано экспертом — по первой заглушке с тем же
    текстом; запись без заглушки в исходном «стало» — в конец; одна запись / не словари — как есть."""
    from pmoos.pipeline.volumes import _fill_order, _fill_positions
    ai = "Расход: <значение> т/год, объём <значение> м3, год <год>."
    sh = "Расход: 12800 т/год, объём 4380 м3, год <год>."
    r1 = {"placeholder": "<значение>", "value": "4380", "source": "том 6.1", "page": 5, "how": "из «было»"}
    r2 = {"placeholder": "<значение>", "value": "12800", "source": "том 6.1", "page": 5, "how": "из «было»"}
    r3 = {"placeholder": "<срок>", "value": "2025", "source": "том 6.1", "page": 5, "how": "из «было»"}
    assert _fill_positions(ai, sh) == [("<значение>", "12800"), ("<значение>", "4380"), ("<год>", "<год>")]
    assert _fill_order(ai, sh, [r3, r1, r2]) == [r2, r1, r3]
    # эксперт переписал «стало» — по тексту заглушек в исходном: оба «<значение>» на одном месте, порядок прежний
    assert _fill_order(ai, "Совсем другой текст", [r3, r1, r2]) == [r1, r2, r3]
    assert _fill_order(ai, sh, [r1]) == [r1]
    assert _fill_order("", sh, [r1, r2]) == [r1, r2]
    assert _fill_order(ai, sh, [r1, "мусор", r2]) == [r1, "мусор", r2]
    # две заглушки подряд без текста между ними — положение не определить
    assert _fill_positions("<значение><год>", "12") is None
    assert _fill_positions("<значение> и <год>", "1 и 2") == [("<значение>", "1"), ("<год>", "2")]
    assert _fill_positions("<значение> и <год>", "1 или 2") is None


def test_filled_values_volume_reordered(corpus):
    """Записи по тому (filled_values_volume[«6.3»] при правке по тому) — тот же порядок по положению в «стало» тома."""
    from pmoos.pipeline import volumes as V
    a = _a61([])
    a.pop("filled_values")
    a["edit_shall"] = a["edit_shall_ai"] = ""
    a["volume_edits"] = {"6.3": {"edit_shall": SHALL61, "edit_shall_ai": AI61, "edit_was": a["edit_was"],
                                 "was_verified": True, "edit_was_src": {"file": F63, "loc": "стр. 70"}}}
    a["filled_values_volume"] = {"6.3": [copy.deepcopy(REC61[k]) for k in ("g", "out", "in")]}
    n, _ctx = V.fill_placeholders("СИНТ", a, {"6.3": P70})
    assert n == 1
    assert [r["value"] for r in a["filled_values_volume"]["6.3"]] == ["4500 мг/л", "200 мг/л", "26 %"]
    assert V.fill_placeholders("СИНТ", a, {"6.3": P70})[0] == 0


# ─────────────── п. 3: без кэша страниц — запись «страница не сверена» ───────────────
def test_unchecked_record_without_corpus(corpus):
    """Проект без кэша страниц: подстановка из «было» идёт как раньше (page «»), запись несёт checked=false и source
    «том 6.1, страница не сверена» — пометку печатают filled_text и потребители других файлов (answers_table.
    fill_source_text / filled_records_text, docx_writer.filled_for → filled_note), не зная ключа; с кэшем — ключа checked
    нет и source чистый."""
    from pmoos.pipeline import volumes as V
    a = _a11(edit_shall=SHALL11_AI, edit_was_src={"file": F61, "loc": "стр. 29"})
    a.pop("filled_values")
    a.pop("edit_shall_ai")
    n, _ctx = V.fill_placeholders("БЕЗ-КЭША", a, {})
    assert n == 1
    assert [(r["value"], r["page"], r.get("checked")) for r in a["filled_values"]] == \
        [("2", "", False), ("РОСС RU.CG04.H00023", "", False), ("4.70", "", False), ("1990-2019", "", False)]
    assert all(set(r) == {"placeholder", "value", "source", "page", "how", "checked"} for r in a["filled_values"])
    assert all(r["source"] == "том 6.1, " + V.FILL_UNCHECKED for r in a["filled_values"])
    assert V.filled_text(a["filled_values"][2:3]) == "«<версия программы>» → «4.70» (из «было», том 6.1, страница не сверена)"
    # потребители других файлов печатают пометку из source, не зная ключа checked
    from pmoos.output import answers_table as AT, docx_writer as DW
    assert AT.fill_source_text(a["filled_values"][2]) == "«было»: том 6.1, страница не сверена"
    assert AT.filled_records_text(a["filled_values"][2:3]) ==         "«<версия программы>» → «4.70» (из «было»: том 6.1, страница не сверена)"
    assert DW.filled_note(DW.filled_for(a, "6.1")[2:3]) == "«<версия программы>» → «4.70» (из «было»: том 6.1, страница не сверена)"
    # старая запись с checked=false, но без пометки в source (сделана до ревизии) — filled_text дописывает её сам
    old = {"placeholder": "<x>", "value": "1", "source": "том 6.1", "page": "", "how": V.FILL_HOW_WAS, "checked": False}
    assert V.filled_text([old]) == "«<x>» → «1» (из «было», том 6.1; страница не сверена)"
    # повтор без кэша ничего не меняет (порядок уже по месту, записи те же)
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    assert V.fill_placeholders("БЕЗ-КЭША", a, {})[0] == 0
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap
    # с кэшем — сверено, ключа checked нет (формат записи прежний)
    b = _a11(edit_shall=SHALL11_AI)
    b.pop("filled_values")
    b.pop("edit_shall_ai")
    V.fill_placeholders("СИНТ", b, {})
    assert b["filled_values"] and all("checked" not in r and r["source"] == "том 6.1" for r in b["filled_values"])
    assert V.filled_text(b["filled_values"][:1]) == "«<значение по МРР-2017>» → «2» (из «было», том 6.1, стр. 29)"
    # _fill_rec: checked=True/None ключа не пишет и source не трогает, False — пишет и помечает source (один раз)
    assert "checked" not in V._fill_rec("<x>", "1", "том 6.1", 3, V.FILL_HOW_WAS, checked=True)
    r = V._fill_rec("<x>", "1", "том 6.1", "", V.FILL_HOW_WAS, checked=False)
    assert r["checked"] is False and r["source"] == "том 6.1, страница не сверена"
    assert V._fill_rec("<x>", "1", r["source"], "", V.FILL_HOW_WAS, checked=False)["source"] == r["source"]
    assert V._fill_rec("<x>", "1", "", "", V.FILL_HOW_WAS, checked=False)["source"] == "страница не сверена"


def test_unchecked_record_refilled_when_corpus_appears(corpus):
    """Запись без страницы (checked=false) при появившемся кэше перезаполняется по правилу v0.59b (_refill_unpaged):
    №11 — «4.70» уходит, три значения со стр. 29, записи сверенные."""
    from pmoos.pipeline import volumes as V
    a = _a11(edit_shall=SHALL11_AI)
    a.pop("filled_values")
    a.pop("edit_shall_ai")
    V.fill_placeholders("БЕЗ-КЭША", a, {})
    assert "4.70" in a["edit_shall"]
    n, _ctx = V.fill_placeholders("СИНТ", a, {})
    assert n >= 1
    assert [(r["value"], r["page"]) for r in a["filled_values"]] == [("2", 29), ("РОСС RU.CG04.H00023", 29),
                                                                      ("1990-2019", 29)]
    assert all("checked" not in r for r in a["filled_values"])
    assert "<версия программы>" in a["edit_shall"] and a["edit_shall"] == SHALL11_FILLED


# ─────────────── ревизия Т14в (две независимые проверки) ───────────────
def test_refill_unpaged_idempotent_with_same_placeholder_in_history_order(corpus):
    """Ревизия: две записи v0.59.0 без страницы с ОДНОЙ заглушкой «<значение>», лежащие в историческом порядке наоборот
    (сначала 4380, потом 12800), при появившемся кэше страниц — раньше первый проход лишь переставлял их, а откат к
    исходному «стало» и перезаполнение делал второй. Теперь _refill_unpaged сортирует записи по месту до сверки: первый
    проход откатывает и перезаполняет, второй ничего не меняет — как и у контрольного порядка."""
    from pmoos.pipeline import volumes as V
    ai = "Расход: <значение> т/год, объём <значение> м3."
    corpus[(F61, 5)] = ["Расход: 12800 т/год, объём 4380 м3."]
    r1 = V._fill_rec("<значение>", "12800", "том 6.1", "", V.FILL_HOW_WAS)
    r2 = V._fill_rec("<значение>", "4380", "том 6.1", "", V.FILL_HOW_WAS)

    def ans(recs):
        return {"number": "99", "status": "accepted", "target_volumes": ["6.1"], "was_verified": True, "calc_task": "",
                "edit_location": "Том 6.1 (стр. 5)", "edit_was_src": {"file": F61, "loc": "стр. 5", "score": 1.0},
                "edit_was": "Расход: 12800 т/год, объём 4380 м3.", "edit_shall_ai": ai,
                "edit_shall": "Расход: 12800 т/год, объём 4380 м3.", "filled_values": copy.deepcopy(recs)}

    out = {}
    for name, recs in (("контроль", [r1, r2]), ("история", [r2, r1])):
        a = ans(recs)
        n1 = V.fill_placeholders("СИНТ", a, {})[0]
        snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
        n2 = V.fill_placeholders("СИНТ", a, {})[0]
        assert n1 >= 1 and n2 == 0, (name, n1, n2)
        assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap, name
        assert [(r["value"], r["page"]) for r in a["filled_values"]] == [("12800", 5), ("4380", 5)], name
        assert a["edit_shall"] == "Расход: 12800 т/год, объём 4380 м3."
        out[name] = json.dumps(a, ensure_ascii=False, sort_keys=True)
    assert out["контроль"] == out["история"]                  # результат не зависит от истории записей


def test_wipes_for_volume_helper(corpus):
    """wipes_for_volume(project, a, tok, was, shall) — затирания одного «стало» тем же правилом, что answer_wipes
    (для docx_writer.plan_corrections, который считает placeholder_wipes сам): №11 — «4.6 (на месте правки, стр. 29; …)»,
    без project — ровно placeholder_wipes; правка по тому — по edit_was_src тома."""
    from pmoos.pipeline import volumes as V
    a = _a11()
    assert V.wipes_for_volume(None, a, "", WAS11, a["edit_shall"]) == V.placeholder_wipes(WAS11, a["edit_shall"]) == ["4.70"]
    assert V.wipes_for_volume("СИНТ", a, "", WAS11, a["edit_shall"]) == [LABEL11]
    assert V.wipes_for_volume("СИНТ", a, "6.1", WAS11, a["edit_shall"]) == [LABEL11]      # том без volume_edits — верх
    b = _a11(edit_shall="", edit_shall_ai="", filled_values=None)
    b.pop("filled_values")
    b["volume_edits"] = {"6.1": {"edit_shall": SHALL11_FILLED, "edit_shall_ai": SHALL11_AI, "edit_was": WAS11,
                                 "was_verified": True, "edit_was_src": {"file": F61, "loc": "стр. 29", "score": 1.0}}}
    assert V.wipes_for_volume("СИНТ", b, "6.1", WAS11, SHALL11_FILLED) == [LABEL11]
    assert V.answer_wipes(b, "СИНТ") == [LABEL11]
    assert V.wipes_for_volume("СИНТ", a, "", WAS11, "совсем другой текст без заглушек") == []


def test_numbers_side_emptied_becomes_null_like_prod(corpus):
    """Для сведения (ревизия): опустевший unsupported_numbers_side — null, как у ответа, где меток не было никогда
    (№21: путь «без кэша → кэш появился» давал {}, прямой — null); непустой — как был; у ответа без меток ничего не
    пишется."""
    from pmoos.pipeline import volumes as V
    a = _a61(["in", "out", "g"], unsupported_numbers_side={"calc_task": ["0,2 м"]})
    V._reflag("СИНТ", [a], {"6.3": P70})
    assert a["unsupported_numbers_side"] is None
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    V._reflag("СИНТ", [a], {"6.3": P70})
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap
    b = _a61(["in", "out", "g"])
    V._reflag("СИНТ", [b], {"6.3": P70})
    assert b.get("unsupported_numbers_side") is None
    c = _a61(["in", "out", "g"], calc_task="Пересчитать при высоте 0,2 м над уровнем.",
             unsupported_numbers_side={"calc_task": ["0,2 м"]})
    V._reflag("СИНТ", [c], {"6.3": P70})
    assert c["unsupported_numbers_side"] and "calc_task" in c["unsupported_numbers_side"]
