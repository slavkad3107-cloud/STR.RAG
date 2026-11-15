# -*- coding: utf-8 -*-
"""v0.58 «ans»: данные из базы доходят до контекста ответа; место правки сверяется с адресом замечания; числа перед
точкой/запятой видит детектор (Т9/Т11, ТОП-10 п. 1, 3, 5). Всё без ИИ и без настоящей базы."""
import json

import pytest
pytestmark = pytest.mark.usefixtures("opochka_title_pks")   # v0.62 (A-10): ПК томов — по титулам Опочки


# ───────────── п. 3: числа перед точкой/запятой ─────────────
def test_num_before_dot_or_comma_detected_without_false_flags():
    from pmoos.pipeline import volumes as V
    got = V.unsupported_numbers("Количество стволов 374, из них 58 берёзы. Высота 0,5.", "Количество стволов 58")
    assert got == ["374", "0,5"]                         # раньше: [] — «374,» и «0,5.» детектор не видел
    # не значения: пункт списка в начале строки, шифр СанПиН (раньше «1.2.3685» маскировался как дата, хвост «-21,»
    # становился числом), номера пунктов/таблиц перечнем, многоточечный номер
    assert V.unsupported_numbers("15. Общие положения\nСанПиН 1.2.3685-21, п. 3.1, 3.2. Таблица 5.11, 5.12. "
                                 "См. 1.5.3.", "") == []
    # продолжение числа по-прежнему не делится: «0,25,0,5» — не «0,25» и не «0,5»
    assert V.unsupported_numbers("ряд 0,25,0,5 далее", "") == []
    assert [m.group(0) for m in V._NUM_TOK_RX.finditer("итого 0,84. Всего 3 827,05, а 1.5.3 — пункт")] == \
        ["0,84", "3 827,05"]


def test_list_numbers_inside_line_are_not_values():
    """Находка проверки v0.58: номер пункта списка не в начале строки давал метку («…следующее: 10) …. 11) …»)."""
    from pmoos.pipeline import volumes as V
    # список, склеенный в абзац: после двоеточия, конца фразы, «;», после «2025).» и соседние номера — не значения
    assert V.unsupported_numbers("Требуется: 10) Санитарное заключение. 11) Пересчёт производительности.", "") == []
    assert V.unsupported_numbers("Выполнено следующее: 12. Заменены данные. 13. Уточнены фоны.", "") == []
    assert V.unsupported_numbers("очистной системе стока. 12. Пересчёт выполнен.", "") == []
    assert V.unsupported_numbers("справки от 04.12.2025). 22) Уточнены фоновые концентрации", "") == []
    assert V.unsupported_numbers("Разделы: 14. Термины и определения; и 15. Общие положения", "") == []
    # значение в конце фразы той же формы проверяется по-прежнему (ради него правился _NUM_TOK_RX): одиночное «и 15.»,
    # «Количество: 374.», после сокращения «в т.ч.», два значения подряд без признаков списка
    assert V.unsupported_numbers("Из них 5 и 15. Остальные деревья сохраняются.", "") == ["15"]
    assert V.unsupported_numbers("Количество: 374. Из них берёза.", "") == ["374"]
    assert V.unsupported_numbers("в т.ч. 15. Остальные — ель.", "") == ["15"]
    assert V.unsupported_numbers("высота 14. Далее 15. Итого", "") == ["14", "15"]
    # пример проверки: «и 15. Общие положения» без соседнего номера по форме = «из них 5 и 15. Остальные» — значение;
    # метка только потому, что 15 нет в источниках (есть во фрагменте — метки нет)
    t = "Принять 374, из них 5. Согласно СанПиН 1.2.3685-21 и 15. Общие положения"
    assert V.unsupported_numbers(t, "374") == ["15"]
    assert V.unsupported_numbers(t, "374; 15. Общие положения") == []


# ───────────── п. 2: место правки против адреса замечания ─────────────
_R12 = ("Уточнить объем газовоздушной смеси для ДЭС (ИЗА № 5501, № 5502, № 5503) согласно данным расчета источников "
        "выбросов в атмосферу (приложение 3.1). Том 6.1, приложение 4.2. Том 6.1, приложение 3.1.")
_RANGES = {"6.1": {"3.1": (123, 186), "4.2": (195, 246), "4.3": (247, 328)}}


def _a(remark, loc, tv=("6.1",), ve=None):
    return {"remark": remark, "edit_location": loc, "target_volumes": list(tv), "volume_edits": ve or {}}


def test_location_check_against_remark_address():
    from pmoos.pipeline.volumes import location_check, remark_address
    # адрес — только после «Том 6.х», без пунктов норматива и пособия
    addr = remark_address("Том 6.1, приложение 4.3. «Методическое пособие…», раздел 2.2.2, п.6. "
                          "Постановление Правительства РФ № 87, п.40, а); Раздел 5, Том 5.2.1, п.24.")
    assert addr["6.1"]["apps"] == {"4.3"} and not addr["6.1"]["items"] and addr["5.2.1"]["items"] == {"24"}
    # №12/13: пункт и таблица основного текста при адресе «приложение 4.2 / 3.1» — несовпадение с причиной
    why = location_check(_a(_R12, "Том 6.1, п. 3.3.1, Таблица 3.6"), _RANGES)
    assert "п. 3.3.1" in why and "приложение 4.2" in why and "приложение 3.1" in why
    # №11/33: только страница вне приложения из адреса
    assert "вне приложения 4.2 (стр. 195–246)" in location_check(
        _a("Высоту ИЗА принять по пособию. Том 6.1, приложение 4.2.", "Том 6.1, стр. 28 (стр. 29)"), _RANGES)
    # №34: «приложение 4.2», но «было» со стр. 29
    assert "вне приложения 4.2" in location_check(_a(_R12, "Том 6.1, Приложение 4.2 (Расчёт рассеивания) (стр. 29)"),
                                                   _RANGES)
    # №6: другой раздел тома
    assert "п. 4.1.1" in location_check(_a("Уточнить число строителей. Том 6.1, п.1; п.5.1. Раздел 5, Том 5.1.1.1, "
                                           "п.15.", "Том 6.1, п. 4.1.1 (стр. 67)"), _RANGES)
    # №4: пункт из адреса ДРУГОГО тома
    assert "Том 5.1.3" in location_check(_a("Уточнить водные объекты. Раздел 5, Том 5.1.3, п.24.", "Том 6.3, п. 24",
                                            tv=("6.3",)), {})
    # не флаги: тот же раздел тома (опечатка эксперта «п.6.5.1» при «п.3.3.2»), префикс пункта, страница внутри
    # приложения, приложение названо, адреса нет, «где править» без номеров, без диапазонов — страницы не сверяются
    ok = [
        _a("Обосновать интенсивность. Том 6.1. п.3.3.2; п.6.5.1; приложение 3.2; приложение 5.2.",
           "Том 6.1, пункт 3.5.1, абзац 2 (стр. 39)"),
        _a("Учесть все отходы. Том 6.1. п.5. Постановление Правительства РФ № 87, п.40, б).", "Том 6.1, п. 5.1"),
        _a(_R12, "Том 6.1, таблица «Параметры источников выбросов», стр. 196"),
        _a("Высоту ИЗА 6001 принять по пособию. Том 6.1, приложение 4.3.",
           "Том 6.1, пункт 3.1, абзац 1; Таблица параметров источников выбросов (стр. 283‑284)"),
        _a(_R12, "Том 6.1, п. 3.3.1, Таблица 3.5, Приложение 4.2"),
        _a("Представить документы. Том 6.1. Постановление Правительства РФ № 87, п.40, б).", "Том 6.1, раздел 5.7"),
        _a("Высоту ИЗА принять по пособию. Том 6.1, приложение 4.2.", "Том 6.1, Таблица параметров источников"),
        _a(_R12, "Том 6.1, Приложения 4.1–4.3 (стр. 25)"),
    ]
    for a in ok:
        assert location_check(a, _RANGES) == "", a["edit_location"]
    assert location_check(_a("Высоту ИЗА принять. Том 6.1, приложение 4.2.", "Том 6.1, стр. 28"), {}) == ""
    # правки по томам сверяются со своим томом
    ve = {"6.2": {"edit_location": "Том 6.2, п. 4.1.1"}}
    assert "в томе 6.2" in location_check(_a("Уточнить. Том 6.1, п.1. Том 6.2, п.1.", "", tv=("6.1", "6.2"), ve=ve), {})


def test_reflag_sets_and_clears_location_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.pipeline import volumes as V
    pp = project_paths("Мст")
    pp["index_state"].write_text(json.dumps({"files": {"Раздел ПД №6_ООС_том 6.1.pdf": {"section": "OOS"}}},
                                            ensure_ascii=False), encoding="utf-8")
    a = dict(_a(_R12, "Том 6.1, п. 3.3.1, Таблица 3.6"), edit_shall="", confidence="high", answer="Пояснение.")
    V._reflag("Мст", [a], {"6.1": "Текст тома 6.1."})
    assert a["location_item_mismatch"] is True and "приложение 4.2" in a["location_mismatch_reason"]
    assert a["location_mismatch"] is False and a["confidence"] == "medium"
    a["edit_location"] = "Том 6.1, приложение 4.2, ИЗА 5501"            # эксперт поправил место — причина ушла
    V._reflag("Мст", [a], {"6.1": "Текст тома 6.1."})
    assert a["location_item_mismatch"] is False and a["location_mismatch_reason"] == ""
    a["edit_location"] = "Том 5.1.3, п. 24"                            # чужой том — своя понятная причина
    V._reflag("Мст", [a], {"6.1": "Текст тома 6.1."})
    assert a["location_mismatch"] is True and "том 5.1.3" in a["location_mismatch_reason"]


# ───────────── приложения тома, листы основания, якоря ─────────────
def test_appendix_ranges_skip_table_of_contents():
    from pmoos.pipeline.volumes import appendix_ranges
    ch = [{"page": 11, "text": "ПРИЛОЖЕНИЕ 3.1. РАСЧЕТ ВЫБРОСОВ ............ 122\nПРИЛОЖЕНИЕ 4.2. РАСЧЕТ ...... 194"},
          {"page": 30, "text": "3.3. Источники выбросов"},
          {"page": 123, "text": "Лист\nПриложение 3. Расчет выбросов\nПриложение 3.1. Расчет выбросов на период "
                                "реконструкции"},
          {"page": 150, "text": "Qог = 0,213467 м3/с"},
          {"page": 187, "text": "Приложение 3.2. Расчет на период эксплуатации."},
          {"page": 195, "text": "Приложение 4.2. Расчет рассеивания"},
          {"page": 200, "text": "5501 ДЭС 5 0,17 0,25"}]
    r = appendix_ranges(ch)
    assert r["3"] == (123, 194) and r["3.1"] == (123, 186) and r["3.2"] == (187, 194) and r["4.2"] == (195, 200)


def test_remark_appendices_sheets_and_anchors():
    from pmoos.pipeline.volumes import remark_appendices, remark_sheets, sheet_pages, sheet_rx
    from pmoos.pipeline.block1_answers import _remark_anchors
    assert remark_appendices(_R12, ["6.1"]) == [("6.1", "4.2"), ("6.1", "3.1")]
    assert remark_appendices("Том 6.2, п.3.1; приложения 4.1–4.3.", ["6.2"]) == \
        [("6.2", "4.1"), ("6.2", "4.2"), ("6.2", "4.3")]
    assert remark_appendices(_R12, ["6.2"]) == []                     # приложение чужого тома — не наше
    r66 = ("Уточнить марку светильников. Том 6.3. п.5.7; п.5.8. Постановление Правительства РФ № 87, п.40, б); "
           "Раздел 3, Том 3.4.3, листы ТКР.НО.ВР1-ВР4; лист ТКР.НО.СО.")
    assert remark_sheets(r66, {"6.3": "x"}) == [("3.4.3", "ТКР.НО.ВР1"), ("3.4.3", "ТКР.НО.ВР2"),
                                                ("3.4.3", "ТКР.НО.ВР3"), ("3.4.3", "ТКР.НО.ВР4"), ("3.4.3", "ТКР.НО.СО")]
    assert remark_sheets("Раздел 3, Том 3.1.3, лист ТКР.АД - ВР1; лист ТКР.АД – ВР21 проектной документации.",
                         {}) == [("3.1.3", "ТКР.АД.ВР1"), ("3.1.3", "ТКР.АД.ВР21")]
    rx = sheet_rx("ТКР.АД.ВР1")
    assert rx.search("717/14/15-П-3/ТКР.АД-ВР1 Стадия") and rx.search("ТКР.Ад - ВР1") and not rx.search("ТКР.АД-ВР19")
    ch = [{"page": 3, "text": "717/14/15-П-3/ТКР.НО.ВР1 (3 листа)\n717/14/15-П-3/ТКР.НО.ВР2\n717/14/15-П-3/ТКР.НО.ВР3"},
          {"page": 4, "text": "ПРИЛОЖЕНИЕ Э\nстр. 176\n717/14/15-П-1/ТКР.НО.ВР1\nВедомость\nстр. 177\nстр. 178"},
          {"page": 33, "text": "717/14/15-П-3/ТКР.НО.ВР1\nМонтаж светильника FREGAT LED 100 шт 14"},
          {"page": 35, "text": "717/14/15-П-3/ТКР.НО.ВР2"}]
    assert sheet_pages(ch, "ТКР.НО.ВР1") == {33}                      # ведомость документов и содержание — мимо
    assert "ИЗА 5501 5502 5503" in _remark_anchors(_R12) and "ДЭС" in _remark_anchors(_R12) and \
        "период" not in _remark_anchors(_R12)
    assert "период реконструкции" in _remark_anchors("на период реконструкции объекта, ИЗА № 6509")


def test_appendix_tag_is_not_unfixed_volume_source():
    from pmoos.pipeline.volumes import _is_oos_source
    assert _is_oos_source({"tag": "ТОМ-АДРЕСАТ 6.1", "file": "т"}, set())
    assert _is_oos_source({"tag": "ПО ТЕМЕ: x (приложение тома ООС — только для «было»)", "section": "OOS"}, set())
    assert not _is_oos_source({"tag": "ПРИЛОЖЕНИЕ 3.1 тома 6.1 (названо в замечании, стр. 123–186)",
                               "section": "OOS", "file": "оос.pdf"}, {"оос.pdf"})


# ───────────── бюджеты контекста и окно фрагмента ─────────────
def _h(i, tag="", text="t", file="f.pdf", **kw):
    pl = {"file": file, "loc": f"стр. {i}"}
    if tag:
        pl["_tag"] = tag
    return dict({"id": f"id{i}", "text": text, "payload": pl}, **kw)


def test_select_context_volume_budget_is_separate():
    from pmoos.pipeline.block1_answers import _select_context
    # три тома × 2 фрагмента (было: 8 из 8 мест — том-адресат, №1, 5, 70–75)
    hits = [_h(i, f"ТОМ-АДРЕСАТ 6.{i % 3 + 1}") for i in range(6)] + \
        [_h(10, "ПО ТЕМЕ: вырубка деревьев (ПК 1)"), _h(11, "ПО ТЕМЕ: вырубка деревьев (ПК 2)")] + \
        [_h(20 + i) for i in range(10)]
    sel = _select_context(hits, 8)
    tags = [(h["payload"].get("_tag") or "") for h in sel]
    assert sum(t.startswith("ТОМ-АДРЕСАТ") for t in tags) == 6
    assert sum(t.startswith("ПО ТЕМЕ") for t in tags) == 2 and sum(not t for t in tags) == 6     # 8 мест источникам
    # много прицельных — все (до 8) и не меньше трёх общих; порядок: догруженное, том, приложения, прицельные, общие
    hits = [_h(0, "ТОМ-АДРЕСАТ 6.3"), _h(1, "ДОЗАГРУЖЕНО для №5")] + [_h(30 + i, f"ОСНОВАНИЕ том 3.4.3, лист ВР{i}")
                                                                     for i in range(6)] + \
        [_h(40, "ПРИЛОЖЕНИЕ 3.1 тома 6.3")] + [_h(50 + i) for i in range(5)]
    sel = _select_context(hits, 8)
    tags = [(h["payload"].get("_tag") or "") for h in sel]
    assert tags[0].startswith("ДОЗАГРУЖЕНО") and tags[1].startswith("ТОМ-АДРЕСАТ") and tags[2].startswith("ПРИЛОЖЕНИЕ")
    assert sum(not t for t in tags) == 3 and len(sel) == 1 + 1 + 1 + 6 + 3
    # чанк внутри склейки «страницами» (wide) отбрасывается, приложение важнее тома-адресата; внутри обычной склейки
    # соседей/таблицы — нет (её окно показывает часть: так терялись таблицы ИЭИ, на которые ИИ опирался в прогоне 6)
    hits = [_h(1, "ТОМ-АДРЕСАТ 6.1"), _h(2, "ПРИЛОЖЕНИЕ 4.2 тома 6.1", expanded_from=["id1", "id2"], wide=True), _h(3)]
    assert [h["id"] for h in _select_context(hits, 8)] == ["id2", "id3"]
    hits = [_h(1), _h(2, expanded_from=["id1", "id2", "id3"]), _h(3), _h(2)]
    assert [h["id"] for h in _select_context(hits, 8)] == ["id1", "id2", "id3"]


def test_fit_budget_trims_only_general():
    from pmoos.pipeline.block1_answers import _fit_budget
    sel = [_h(i, "ТОМ-АДРЕСАТ 6.1", text="в" * 3000) for i in range(9)] + \
        [_h(20, "ОСНОВАНИЕ том 3.1.1", text="о" * 3000)] + [_h(30 + i, text="г" * 3000) for i in range(8)]
    out = _fit_budget(sel, 40000)
    assert sum(1 for h in out if not h["payload"].get("_tag")) == 3          # общих не меньше трёх
    assert sum(1 for h in out if h["payload"].get("_tag")) == 10             # том-адресат и основание — все
    assert [h["id"] for h in out if not h["payload"].get("_tag")] == ["id30", "id31", "id32"]
    assert len(_fit_budget(sel, 100000)) == len(sel) and len(_fit_budget(sel, 0)) == len(sel)


def test_add_targeted_replaces_general_duplicate():
    """Чанк из общего поиска уступает место тому же чанку с меткой (лист основания, №62: ВР21 стр. 116)."""
    from pmoos.pipeline.block1_answers import _add_targeted
    hits = [_h(0, "ТОМ-АДРЕСАТ 6.3"), _h(1), _h(2)]
    out = _add_targeted(hits, [_h(2, "ОСНОВАНИЕ том 3.1.3, лист ТКР.АД.ВР21"), _h(0, "ПО ТЕМЕ: x")])
    assert [(h["id"], h["payload"].get("_tag", "")[:9]) for h in out] == \
        [("id0", "ТОМ-АДРЕС"), ("id2", "ОСНОВАНИЕ"), ("id1", "")]


def test_format_context_table_window_and_hit_offset():
    from pmoos.pipeline.block1_answers import _format_context
    from pmoos.retrieval.hybrid import expand_hits
    rows = [f"| ДЭС | 55{i:02d} | 5 | 0,17 | 0,25 | 11,01 | 400,00 | 99,30 |" for i in range(200)]
    idx = {("v.pdf", i): {"id": f"c{i}", "text": "\n".join(rows[i * 20:(i + 1) * 20]), "is_table": True}
           for i in range(10)}
    idx[("v.pdf", 10)] = {"id": "c10", "text": "Итого стволов: 106", "is_table": True}
    hits = expand_hits([{"id": "c9", "text": idx[("v.pdf", 9)]["text"],
                         "payload": {"file": "v.pdf", "chunk_index": 9, "is_table": True}}], idx)
    h = hits[0]
    assert h["table_chunks"] == 11 and h["text"][h["hit_offset"]:].startswith("| ДЭС | 55180 |")
    ctx, _ = _format_context(hits, max_chars=3000)
    # окно — вокруг найденного чанка (в склейке он предпоследний) и до конца таблицы, а не первые 3000 знаков
    assert "Итого стволов: 106" in ctx and "| ДЭС | 55180 |" in ctx and "| ДЭС | 5500 |" not in ctx
    short = expand_hits([{"id": "c10", "text": "Итого стволов: 106",
                          "payload": {"file": "v.pdf", "chunk_index": 10, "is_table": True}}],
                        {k: v for k, v in idx.items() if k[1] >= 9})
    assert len(short[0]["text"]) > 1000
    ctx, _ = _format_context(short, max_chars=1000)                    # таблица целиком влезает в 2 × окно
    assert "| ДЭС | 55180 |" in ctx and "Итого стволов: 106" in ctx and "…" not in ctx.split("\n", 1)[1][:3]


def test_regroup_pages_and_toc_filter():
    """Приложение-расчёт и лист ведомости — страницами (находка + продолжение), без соседних листов; содержание тома
    (ведомость документов) прицельным источником не считается."""
    from pmoos.pipeline.block1_answers import _regroup_pages, _format_context
    from pmoos.pipeline.volumes import looks_like_toc
    ch = [{"chunk_index": 449, "page": 181, "id": "a", "is_table": False, "text": "Расчёт по программе «Дизель» ДЭС 5501"},
          {"chunk_index": 450, "page": 181, "id": "b", "is_table": False, "text": "Сажа 0.0016278 " * 60},
          {"chunk_index": 451, "page": 181, "id": "c", "is_table": False, "text": "Удельные выбросы " * 40},
          {"chunk_index": 452, "page": 182, "id": "d", "is_table": False, "text": "Tог=723 [К] Qог=0.213467 [м3/с]"},
          {"chunk_index": 900, "page": 182, "id": "t", "is_table": True, "text": "| таблица | 1 |"},
          {"chunk_index": 453, "page": 183, "id": "e", "is_table": False, "text": "Следующий расчёт"}]
    h = {"id": "a", "text": "Расчёт по программе «Дизель» ДЭС 5501",
         "payload": {"file": "т.pdf", "chunk_index": 449, "loc": "стр. 181", "page_number": "181"}}
    g = _regroup_pages(h, ch, {181, 182})
    assert g["expanded_from"] == ["a", "b", "c", "d"] and g["wide"] and "Qог=0.213467" in g["text"]
    ctx, _ = _format_context([g], max_chars=1500)                      # окно как у таблицы: до строки Qог
    assert "Qог=0.213467" in ctx
    assert _regroup_pages(dict(h, payload=dict(h["payload"], chunk_index=1)), ch, {181}) is not None
    assert looks_like_toc("717/14/15-П-3/ТКР.АД-ВР1\nВедомость\nстр.91\n717/14/15-П-3/ТКР.АД-ВР2\nстр.92\n"
                          "717/14/15-П-3/ТКР.АД-ВР6\nстр.97")
    assert looks_like_toc("ПРИЛОЖЕНИЕ 3.1. РАСЧЕТ ........ 122\nПРИЛОЖЕНИЕ 4.2. РАСЧЕТ ........ 194")
    assert not looks_like_toc("717/14/15-П-3/ТКР.АД-ВР1\nВалка деревьев Стволов 57\nИтого Стволов: 106")


# ───────────── поиск внутри набора чанков ─────────────
class _Emb:
    dim = 3

    def embed_queries(self, texts):
        import numpy as np
        return np.array([[1.0, 0.0, 0.0] for _ in texts], dtype="float32")

    def embed_documents(self, texts):
        import numpy as np
        return np.array([[1.0, 0.0, 0.0] if "газ" in t else [0.0, 1.0, 0.0] for t in texts], dtype="float32")


class _Rer:
    def rerank(self, query, pool, top=8):
        return pool[:top]


class _Store:
    def search(self, *a, **k):
        raise AssertionError("в наборе чанков Qdrant не нужен")

    def count(self, project):
        return 0

    def close(self):
        pass


def test_restricted_search_only_inside_chunk_set(monkeypatch):
    from pmoos.config import load_config
    from pmoos.retrieval import hybrid as H
    cfg = load_config()
    cfg.set("retrieval.expand_context", False)
    r = H.HybridRetriever(cfg, embedder=_Emb(), store=_Store(), reranker=_Rer())
    texts = ["Объёмный расход отработавших газов Qог 0,213467", "ДЭС 5501 высота 5", "шапка расчёта",
             "Параметры источников выбросов ДЭС 5501", "посторонний том"]
    pls = [{"file": "т6.1.pdf", "chunk_index": i, "page_number": str(180 + i), "is_table": False} for i in range(4)] + \
        [{"file": "т6.2.pdf", "chunk_index": 0, "page_number": "1", "is_table": False}]
    corp = H._Corpus(ids=[f"id{i}" for i in range(5)], texts=texts, payloads=pls)
    H.HybridRetriever._build_by_index(corp)
    r._build_bm25(corp)
    r._corpus_cache["П"] = corp
    monkeypatch.setattr(r, "_inactive", lambda project: set())
    keys = {("т6.1.pdf", 0), ("т6.1.pdf", 1), ("т6.1.pdf", 2)}
    got = r.search("П", "объём газовоздушной смеси ДЭС 5501", chunks=keys, top=3, candidates=8, use_expansion=False)
    assert {h["id"] for h in got} == {"id0", "id1", "id2"}               # «шапка» без общих слов — тоже в наборе
    assert got[0]["id"] in ("id0", "id1")
    # большой набор: векторы только из кэша (у заглушки кэша нет) — остаётся BM25, но только внутри набора
    cfg.set("retrieval.restricted_dense_max", 1)
    got = r.search("П", "ДЭС 5501", chunks=keys, top=3, candidates=8, use_expansion=False)
    assert {h["id"] for h in got} == {"id0", "id1", "id2"} and got[0]["id"] == "id1"
    fc = r.file_chunks("П", "т6.1.pdf")
    assert [c["page"] for c in fc] == [180, 181, 182, 183] and fc[0]["text"].startswith("Объёмный")


# ───────────── сквозной сбор контекста со стабом поиска ─────────────
def test_answer_pack_appendix_sheet_and_pk_topics(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.projects import register_project
    register_project("Сбор")
    pp = project_paths("Сбор")
    files = {"Раздел ПД №6_ООС_том 6.1.pdf": "OOS", "Раздел ПД №6_ООС_том 6.2.pdf": "OOS",
             "Раздел ПД №6_ООС_том 6.3.pdf": "OOS", "Раздел ПД №3_ТКР.АД_том 3.1.1.pdf": "TKR",
             "Раздел ПД №3_ТКР.АД_том 3.1.2.pdf": "TKR", "Раздел ПД №3_ТКР.АД_том 3.1.3.pdf": "TKR",
             "Раздел ПД №3_ТКР.НО_том 3.4.3.pdf": "TKR"}
    pp["index_state"].write_text(json.dumps({"files": {f: {"section": s} for f, s in files.items()}},
                                            ensure_ascii=False), encoding="utf-8")
    from pmoos.pipeline import block1_answers as B
    from pmoos.ingest.remarks import Remark
    calls = []
    vol_chunks = [{"chunk_index": 0, "page": 11, "is_table": False, "text": "ПРИЛОЖЕНИЕ 3.1 ......... 123"},
                  {"chunk_index": 1, "page": 30, "is_table": False, "text": "п. 3.3 текст"},
                  {"chunk_index": 2, "page": 123, "is_table": False, "text": "Приложение 3.1. Расчет выбросов"},
                  {"chunk_index": 3, "page": 184, "is_table": False, "text": "Qог=0.213467 [м3/с] Tог=723 [К]"},
                  {"chunk_index": 4, "page": 195, "is_table": False, "text": "Приложение 4.2. Расчет рассеивания"},
                  {"chunk_index": 5, "page": 198, "is_table": False, "text": "5501 ДЭС 5 0,17 0,25 11,01 400"}]
    no_chunks = [{"chunk_index": 0, "page": 3, "is_table": False, "text": "ТКР.НО.ВР1\nТКР.НО.ВР2\nТКР.НО.ВР3"},
                 {"chunk_index": 1, "page": 33, "is_table": False, "text": "717/14/15-П-3/ТКР.НО.ВР1 FREGAT LED 100 шт 14"},
                 {"chunk_index": 2, "page": 35, "is_table": False, "text": "717/14/15-П-3/ТКР.НО.ВР2 FREGAT LED 200 шт 2"}]

    class _Retr:
        def __init__(self, cfg, **kw):
            pass

        def file_chunks(self, project, file):
            return vol_chunks if "ООС" in file else no_chunks if "ТКР.НО" in file else []

        def batch_search(self, project, queries, **kw):
            calls.append(kw)
            out = []
            for q in queries:
                if kw.get("chunks"):
                    f, ci = sorted(kw["chunks"])[-1]
                    src = vol_chunks if "ООС" in f else no_chunks
                    out.append([{"id": f"{f}#{ci}", "text": src[ci]["text"],
                                 "payload": {"file": f, "loc": f"стр. {src[ci]['page']}", "section": "x"}}])
                elif kw.get("files"):
                    f = kw["files"][0]
                    out.append([{"id": f + "#v", "text": "Текст тома", "payload": {"file": f, "loc": "стр. 29",
                                                                                   "section": "OOS"}}])
                else:
                    out.append([{"id": f"g{i}", "text": f"общий {i}", "payload": {"file": "116-25С-ИЭИ.pdf",
                                                                               "loc": f"стр. {i}", "section": "IEI"}}
                                for i in range(8)])
            return out

        def close(self):
            pass
    monkeypatch.setattr(B, "HybridRetriever", _Retr)
    prompts = []

    def _bc(cfg, jobs, **kw):
        prompts.extend(j[1]["content"] for j in jobs)
        return [{"ok": False, "error": "стаб"} for _ in jobs]
    monkeypatch.setattr(B, "batch_chat", _bc)
    monkeypatch.setattr(B, "downstream", lambda project, codes: {"changed": [], "affected": []})
    monkeypatch.setattr(B, "explain_cascade", lambda *a, **k: "")
    from pmoos.config import load_config
    cfg = load_config()
    cfg.set("ai.json_repair_retry", False)
    cfg.set("memory.enabled", False)
    remarks = [Remark(number="12", text=_R12),
               Remark(number="66", text="Уточнить марку и количество светильников. Том 6.3. п.5.7. Раздел 3, "
                                        "Том 3.4.3, листы ТКР.НО.ВР1-ВР2."),
               Remark(number="72", text="Представить данные о восстановительной стоимости сносимых деревьев. "
                                        "Раздел 6, Том 6.1, Том 6.2, Том 6.3.")]
    ans = B._answer_pack("Сбор", cfg, "линейный", remarks, [], None)
    p12, p66, p72 = prompts
    # №12: приложения 4.2 и 3.1 тома 6.1 — поиском внутри их страниц, с меткой и в пуле «было»
    assert "{ПРИЛОЖЕНИЕ 3.1 тома 6.1" in p12 and "Qог=0.213467" in p12 and "{ПРИЛОЖЕНИЕ 4.2 тома 6.1" in p12
    app_calls = [kw for kw in calls if kw.get("chunks") and any("6.1" in f for f, _ in kw["chunks"])]
    assert any({ci for _f, ci in kw["chunks"]} == {3} or {2, 3} <= {ci for _f, ci in kw["chunks"]}
               for kw in app_calls)
    assert all(ci != 1 for kw in app_calls for _f, ci in kw["chunks"])     # основной текст тома — не приложение
    # №66: листы ТКР.НО.ВР1/ВР2 по штампу (не ведомость документов стр. 3)
    assert "{ОСНОВАНИЕ том 3.4.3, лист ТКР.НО.ВР1}" in p66 and "FREGAT LED 100 шт 14" in p66
    assert "{ОСНОВАНИЕ том 3.4.3, лист ТКР.НО.ВР2}" in p66
    # №72: три тома — у источников свои места; тема «вырубка» — по каждому ПК своими файлами
    assert p72.count("{ТОМ-АДРЕСАТ 6.") == 3 and "общий 0" in p72
    pk_calls = [kw for kw in calls if kw.get("sections") and "TKR" in kw["sections"] and kw.get("files")]
    pk_sets = {tuple(kw["files"]) for kw in pk_calls}
    assert ("Раздел ПД №3_ТКР.АД_том 3.1.1.pdf",) in pk_sets and ("Раздел ПД №3_ТКР.АД_том 3.1.2.pdf",) in pk_sets
    assert "(ПК 1)" in p72 and "(ПК 3)" in p72
    # причина места правки есть у каждого ответа (пусто — без ответа ИИ)
    assert all("location_mismatch_reason" in a and "location_item_mismatch" in a for a in ans)
