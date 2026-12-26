# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки), A-01: страница цитаты «было» и выдержка источника.

Поиск приклеивает к найденному чанку соседние (часто с соседних страниц), а подписана склейка страницей найденного
чанка. На Опочке: №50 — в адресе «(стр. 94)», цитата на стр. 95; №64 — «(стр. 78)», цитата на стр. 77. Теперь у
склейки есть части со своими страницами (метаданные; текст и подпись для ИИ не меняются), страница цитаты берётся у той
части, где стоит её начало, выдержка для карточки — из найденного чанка, а сохранённые ответы исправляются при
перепроверке по кэшу страниц."""
import pytest

F63 = "Раздел ПД №6_ООС_том 6.3.pdf"
T94 = ("Расчет количества образования отходов от уборки территории выполнен по удельным нормативам образования "
       "отходов на один квадратный метр убираемой площади покрытия в год согласно сборнику удельных показателей.")
T95 = ("Мсм= 10191,18*0,005 = 50,96 т/год, Объем образующегося отхода составит: V = 50,96 /0,625 = 81,54 м3/год. "
       "Количество отходов «Смет с территории предприятия практически неопасный» при уборке дороги составит 50,96 т/год.")
T96 = ("Перечень отходов, образующихся на объекте в период эксплуатации, с указанием кодов по федеральному "
       "классификационному каталогу отходов и классов опасности представлен в таблице ниже по тексту раздела.")


def _index():
    cells = {}
    for ci, (pg, t) in enumerate(((94, T94), (95, T95), (96, T96)), start=270):
        pl = {"file": F63, "loc": f"стр. {pg}", "page_number": pg, "chunk_index": ci, "is_table": False, "section": "OOS"}
        cells[(F63, ci)] = {"id": f"c{ci}", "text": t, "is_table": False, "payload": pl, "pos": ci}
    return cells


def _hit(index, ci):
    c = index[(F63, ci)]
    return {"id": c["id"], "text": c["text"], "payload": dict(c["payload"]), "score": 1.0}


def test_a01_expand_hits_keeps_text_and_adds_parts():
    """Склейка и подпись находки — как раньше; добавлены части со страницами (метаданные)."""
    from pmoos.retrieval.hybrid import expand_hits
    idx = _index()
    h = expand_hits([_hit(idx, 270)], idx, neighbors=1)[0]
    assert h["text"] == T94 + "\n…\n" + T95                      # текст для ИИ не изменился
    assert h["payload"]["loc"] == "стр. 94"                      # подпись не изменилась
    assert [(p["id"], p["loc"], p["page"]) for p in h["parts"]] == [("c270", "стр. 94", 94), ("c271", "стр. 95", 95)]
    for p in h["parts"]:
        assert h["text"][p["start"]:p["end"]] == idx[(F63, int(p["id"][1:]))]["text"]


def test_a01_locate_takes_page_of_the_part_with_the_quote():
    """№50: найден чанк стр. 94, цитата — в приклеенном чанке стр. 95 → место «стр. 95» (раньше «стр. 94»)."""
    from pmoos.retrieval.hybrid import expand_hits
    from pmoos.pipeline.block1_answers import _locate_in_hits
    idx = _index()
    exp = expand_hits([_hit(idx, 270)], idx, neighbors=1)
    was = "Мсм= 10191,18*0,005 = 50,96 т/год, \nОбъем образующегося отхода составит: V = 50,96 /0,625 = 81,54 м3/год."
    got = _locate_in_hits(was, exp)
    assert got["loc"] == "стр. 95" and got["page_ok"] is True and got["file"] == F63
    # цитата в самом найденном чанке — его страница
    got2 = _locate_in_hits("Расчет количества образования отходов от уборки территории выполнен", exp)
    assert got2["loc"] == "стр. 94" and got2["page_ok"] is True
    # находка без склейки — как раньше, страница своя
    got3 = _locate_in_hits(was, [_hit(idx, 271)])
    assert got3["loc"] == "стр. 95" and got3["page_ok"] is True
    # склейка без частей (данные прежних версий) — место находки, «проверено» не ставится
    old = {k: v for k, v in exp[0].items() if k != "parts"}
    got4 = _locate_in_hits(was, [old])
    assert got4["loc"] == "стр. 94" and "page_ok" not in got4


def test_a01_quote_across_two_pages_gets_both():
    """Цитата начинается в чанке стр. 94 и кончается в чанке стр. 95 → «стр. 94–95»."""
    from pmoos.retrieval.hybrid import expand_hits
    from pmoos.pipeline.block1_answers import _locate_in_hits
    idx = _index()
    exp = expand_hits([_hit(idx, 271)], idx, neighbors=1)
    # 0.71. Старая проба обрывала «отходов» до «дов», а «м3/год» — до «м3/».
    # Проверяем переход между страницами целыми словами. Обрезанное начало
    # пропускало в том числе «допустимое» вместо «недопустимое».
    got = _locate_in_hits(T94[T94.index("отходов на один"):] + " " + T95.split(" Количество")[0], exp)
    assert got["loc"] == "стр. 94–95" and got["page_ok"] is True
    assert _locate_in_hits(T94[-100:] + " " + T95[:100], exp) is None


def test_a01_card_snippet_is_from_the_labelled_chunk():
    """Выдержка источника в карточке — из чанка, чья страница подписана; фрагмент для ИИ — прежний."""
    from pmoos.retrieval.hybrid import expand_hits
    from pmoos.pipeline.block1_answers import _format_context
    idx = _index()
    exp = expand_hits([_hit(idx, 271)], idx, neighbors=1)       # найден чанк стр. 95, слева приклеен чанк стр. 94
    ctx, srcs = _format_context(exp)
    assert srcs[0]["loc"] == "стр. 95"
    assert srcs[0]["snippet"].startswith("Мсм= 10191,18")       # раньше — начало чанка стр. 94
    assert T94 + "\n…\n" + T95 + "\n…\n" + T96 in ctx           # ИИ видит тот же текст под той же подписью
    assert "место: стр. 95)" in ctx


@pytest.fixture
def corpus(monkeypatch):
    from pmoos.pipeline import volumes as V
    pages = {(F63, 94): [T94], (F63, 95): [T95], (F63, 96): [T96]}
    rec = {"pages": pages, "key": "", "tokens": "", "text": ""}
    monkeypatch.setattr(V, "_project_corpus", lambda project: rec if project == "СИНТ" else {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.3": F63})
    return pages


def _a50(**kw):
    a = {"number": "50", "status": "accepted", "target_volumes": ["6.3"], "was_verified": True,
         "edit_location": "Том 6.3, п.1 (табл.1.1); п.5.7; приложение 3.2 (стр. 94)",
         "edit_was": "Мсм= 10191,18*0,005 = 50,96 т/год, \nОбъем образующегося отхода составит: V = 50,96 /0,625 = 81,54 м3/год.",
         "edit_shall": "Мсм = <значение> т/год.", "edit_was_src": {"file": F63, "loc": "стр. 94", "score": 1.0}}
    a.update(kw)
    return a


def test_a01_saved_answer_page_fixed_by_page_cache(corpus):
    """Сохранённый ответ: «стр. 94» при цитате на соседней стр. 95 → исправляется и в edit_was_src, и в «где править»."""
    from pmoos.pipeline import volumes as V
    a = _a50()
    assert V._was_start_pages("СИНТ", a["edit_was"], F63) == [95]
    assert V._fix_was_src_page("СИНТ", a) is True
    assert a["edit_was_src"]["loc"] == "стр. 95" and a["edit_was_src"]["page_fixed_from"] == "стр. 94"
    assert a["edit_location"].endswith("приложение 3.2 (стр. 95)")
    assert V._fix_was_src_page("СИНТ", a) is False               # повтор ничего не меняет
    # «где править» правил эксперт — его текст не трогаем, страница источника исправляется
    b = _a50(expert_fields=["edit_location"])
    assert V._fix_was_src_page("СИНТ", b) is True
    assert b["edit_location"].endswith("(стр. 94)") and b["edit_was_src"]["loc"] == "стр. 95"
    # страница верна / кэша нет / цитата на дальней странице — не трогаем
    c = _a50(edit_was_src={"file": F63, "loc": "стр. 95", "score": 1.0}, edit_location="Том 6.3, п. 5.7 (стр. 95)")
    assert V._fix_was_src_page("СИНТ", c) is False
    assert V._fix_was_src_page("НЕТ", _a50()) is False
    d = _a50(edit_was_src={"file": F63, "loc": "стр. 20", "score": 1.0})
    assert V._fix_was_src_page("СИНТ", d) is False and d["edit_was_src"]["loc"] == "стр. 20"


def test_a01_fill_place_uses_checked_page(corpus):
    """Страница места для подстановки: «стр. 94» из edit_was_src не подтверждается (начало «было» — на соседней 95) →
    место стр. 95; без проекта (сверить нечем) и с пометкой page_ok — как записано."""
    from pmoos.pipeline import volumes as V
    a = _a50()
    assert V._fill_place(a, None, [F63], "СИНТ") == (F63, 95, True)
    assert V._fill_place(a, None, [F63]) == (F63, 94, True)
    ok = _a50(edit_was_src={"file": F63, "loc": "стр. 94", "score": 1.0, "page_ok": True})
    assert V._fill_place(ok, None, [F63], "СИНТ") == (F63, 94, True)
