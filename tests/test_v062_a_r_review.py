# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки): доработка по независимой проверке R_A (R_A\\ПРОВЕРКА.md) — R-A-06…R-A-08, R-A-10…R-A-12.
(A-10: R-A-01…R-A-05, R-A-09 — в test_v062_a_a10_volumes_pk.py.)"""
import time
from pathlib import Path

import pytest

F61, F62, F63 = ("Раздел ПД №6_ООС_том 6.1.pdf", "Раздел ПД №6_ООС_том 6.2.pdf", "Раздел ПД №6_ООС_том 6.3.pdf")


@pytest.fixture(autouse=True)
def _reset_current_project():
    yield
    from pmoos.pipeline import volumes as V
    getattr(V, "use_project", lambda project: None)(None)


def _pk_map(monkeypatch, vols: dict):
    """ПК томов «по титулам» для проекта теста (как их дал бы pk_scheme по кэшу страниц)."""
    from pmoos.pipeline import volumes as V
    sc = {"mode": "auto", "volumes": dict(vols), "detected": {}, "manual": {}, "note": "" if vols else V.PK_NONE_NOTE,
          "problem": ""}
    monkeypatch.setattr(V, "pk_scheme", lambda project=None: sc)


# ───────────── R-A-06: длинный ввод — линейное время ─────────────
N = 40000


def _evil():
    return {"tom_spaces": "том" + " " * N + "x", "tab_spaces": "таблица " + " \t" * (N // 2) + "x",
            "app_spaces": "Приложение " + " \t" * (N // 2) + "А", "srcref_after": "табл. 1.1" + " " * N + "x",
            "was": "(«было»: том " + " " * N, "pk": "I" + " " * N + "x", "pk2": "пусковой комплекс" + " " * N + "№",
            "pk3": "ПК" + " " * N + "1", "tom_chain": "Том 6.1" + ", 6.1" * (N // 5)}


def test_r_a06_long_inputs_are_linear():
    """Строка «том» + 40 тыс. пробелов и подобные: раньше 11–45 с (перебор «[ \\t]*№?[ \\t]*»), теперь — доли секунды."""
    from pmoos.pipeline import volnum, volumes as V, section_gen as SG
    from pmoos.output import answers_table as AT, docx_writer as DW
    funcs = {
        "volnum.volume_numbers": volnum.volume_numbers,
        "volnum.file_volume_token": volnum.file_volume_token,
        "volnum._CHAIN_RX": lambda s: list(volnum._CHAIN_RX.finditer(s)),
        "V.foreign_volume_refs": lambda s: V.foreign_volume_refs(
            {"answer": s, "edit_shall": s, "target_volumes": ["6.1"], "remark": s[:3000]}, {"6.1", "6.2", "6.3"}),
        "V.address_index": lambda s: V.address_index({1: s, 2: s}),
        "SG.source_refs_in_line": lambda s: SG.source_refs_in_line(s, set(), set(), set()),
        "SG._SRCREF_*": lambda s: [list(rx.finditer(s)) for rx in (SG._SRCREF_TAB_RX, SG._SRCREF_APP_RX,
                                                                     SG._SRCREF_FIG_RX, SG._SRCREF_AFTER_RX)],
        "V.title_pks": V.title_pks,
        "V._PK_*_RX": lambda s: [list(rx.finditer(s)) for rx in (V._PK_BEFORE_RX, V._PK_AFTER_RX, V._PK_ABBR_RX,
                                                                  V._PK_MANY_RX)],
        "V._ADDR_*": lambda s: [list(rx.finditer(s)) for rx in (V._ADDR_TAB_ANY_RX, V._ADDR_APP_ANY_RX, V._TABLE_RX,
                                                                 V._ITEM_TAIL_RX, V._SUBITEM_RX, V._APP_LET_RX)],
        "AT._mark_fvol": lambda s: AT._mark_fvol(s, {"foreign_volume_refs": ["6.1"], "foreign_volume_soft": ["6.2"]}),
        "DW.loc_for_volume": lambda s: DW.loc_for_volume(s, "6.2"),
        "DW._volume_tokens": DW._volume_tokens,
        "V.target_volumes": lambda s: V.target_volumes(s, {"6.1": "a", "6.2": "b"}),
        # шаблоны адреса из main, которые зовёт сверка A-04 по «где править» ИИ
        "V.address_refs": V.address_refs,
        "V.volume_segments": V.volume_segments,
        "V.remark_address": V.remark_address,
    }
    slow = []
    for name, fn in funcs.items():
        for key, s in _evil().items():
            t0 = time.perf_counter()
            fn(s)
            dt = time.perf_counter() - t0
            if dt > 1.0:
                slow.append(f"{name} / {key}: {dt:.1f} с")
    assert slow == []


# ───────────── R-A-07: «другой том ООС» — только том другого ПК ─────────────
def _ref_answer(**kw):
    a = {"number": "2", "status": "accepted", "target_volumes": ["8.1"],
         "remark": "Том 8.1, п. 3.1. Привести расчёт рассеивания.",
         "answer": "Расчёт приведён. Результаты расчёта рассеивания приведены в Приложении 5 (том 8.2).",
         "edit_shall": "Результаты расчёта рассеивания приведены в Приложении 5 (том 8.2).",
         "edit_location": "Том 8.1, п. 3.1"}
    a.update(kw)
    return a


def test_r_a07_book_of_same_object_without_pk_is_soft(monkeypatch):
    """Книги 8.1/8.2 объекта без ПК: ссылка 8.1 → «Приложение 5 (том 8.2)» — мягкая пометка, правка не уходит в ручные."""
    from pmoos.pipeline import volumes as V
    from pmoos.output import answers_table as AT, docx_writer as DW
    _pk_map(monkeypatch, {})
    a = _ref_answer()
    assert V.foreign_volume_split(a, {"8.1", "8.2"}, "КНИГИ") == ([], ["8.2"])
    assert V.foreign_volume_refs(a, {"8.1", "8.2"}, "КНИГИ") == []
    texts = {"8.1": "Текст тома 8.1 достаточно длинный. " * 5, "8.2": "Текст тома 8.2 достаточно длинный. " * 5}
    V._reflag("КНИГИ", [a], texts)
    assert "foreign_volume_refs" not in a and a["foreign_volume_soft"] == ["8.2"]
    assert DW._fvol_reason(a, a["edit_shall"], "8.1") == ""                         # не в ручные
    assert f"(том 8.2 {AT.MARK_FVOL_SOFT})" in AT.mark_text(a["answer"], a)          # пометка — мягкая
    assert AT.MARK_FVOL not in AT.mark_text(a["answer"], a)
    assert AT.review_flags(a) == []          # подсказка, а не пометка проверки (перепроверка R_A)


def test_r_a07_other_pk_is_hard_same_pk_is_not_marked(monkeypatch):
    from pmoos.pipeline import volumes as V
    from pmoos.output import docx_writer as DW
    _pk_map(monkeypatch, {"8.1": "1", "8.2": "2", "6.1.1": "1", "6.1.2": "1"})
    a = _ref_answer()
    assert V.foreign_volume_split(a, {"8.1", "8.2"}, "П") == (["8.2"], [])             # другой ПК — как раньше
    a["foreign_volume_refs"] = ["8.2"]
    assert "другой том ООС" in DW._fvol_reason(a, a["edit_shall"], "8.1")               # правка вручную
    b = _ref_answer(target_volumes=["6.1.1"], remark="Том 6.1.1, п. 3.1.",
                    answer="Расчёт — в Приложении 5 (том 6.1.2).", edit_shall="См. Приложение 5 (том 6.1.2).")
    assert V.foreign_volume_split(b, {"6.1.1", "6.1.2"}, "П") == ([], [])               # книга того же ПК


# ───────────── R-A-08: страница «было» одного тома не идёт в места правки других томов ─────────────
def test_r_a08_fill_place_page_only_for_its_own_volume():
    from pmoos.pipeline import volumes as V
    a73 = {"target_volumes": ["6.1", "6.2", "6.3"], "edit_location": "Том 6.1, 6.2, 6.3, п. 4.4 («было»: том 6.1, стр. 70)",
           "edit_was_src": {"file": F61, "loc": "стр. 70"}, "edit_was": "Текст «было» тома 6.1."}
    assert V._fill_place(a73, None, [F61]) == (F61, 70, True)
    assert V._fill_place(a73, None, [F62]) is None and V._fill_place(a73, None, [F63]) is None   # раньше стр. 70
    a1 = {"target_volumes": ["6.1", "6.2", "6.3"],
          "edit_location": "Том 6.1, п. 2.1.4; Том 6.2, п. 2.1.4; Том 6.3, п. 2.1.4 («было»: том 6.3, стр. 20)",
          "edit_was_src": {"file": F63, "loc": "стр. 20"}, "edit_was": "Текст «было» тома 6.3."}
    assert V._fill_place(a1, None, [F61]) is None and V._fill_place(a1, None, [F63]) == (F63, 20, True)
    a2 = {"target_volumes": ["6.2"], "edit_location": "Том 6.2, п. 3.5 (стр. 41)"}
    assert V._fill_place(a2, None, [F62]) == (F62, 41, False)                           # один том — как раньше


# ───────────── R-A-10: сбой проверки адреса не снимает защиту молча ─────────────
def test_r_a10_failed_address_check_sends_edit_to_manual(monkeypatch, capsys):
    from pmoos.pipeline import volumes as V
    from pmoos.output import docx_writer as DW

    def boom(*a, **k):
        raise RuntimeError("сбой указателя")
    monkeypatch.setattr(V, "location_struct_text", boom)
    monkeypatch.setattr(V, "foreign_volume_in_shall", boom)
    a = {"number": "7", "target_volumes": ["6.1"]}
    sw, fw = DW._struct_reason(a, "6.1"), DW._fvol_reason(a, "Текст.", "6.1")
    assert sw.startswith(DW.ADDR_CHECK_FAILED) and fw.startswith(DW.ADDR_CHECK_FAILED)
    assert "сбой указателя" in capsys.readouterr().out                                  # причина — в журнале
    for key, why in (("struct_why", sw), ("fvol_why", fw)):
        e = {"mode": "replace", key: why, "hint": "", "idx": 3, "k": 1}
        DW._struct_to_hint(e, demote=True)
        assert e["mode"] == "manual" and e["hint"].startswith(DW.ADDR_CHECK_FAILED)


def test_r_a10_reflag_logs_failed_checks(monkeypatch, capsys):
    from pmoos.pipeline import volumes as V

    def boom(*a, **k):
        raise RuntimeError("сбой сверки")
    monkeypatch.setattr(V, "location_struct_check", boom)
    monkeypatch.setattr(V, "foreign_volume_split", boom)
    monkeypatch.setattr(V, "_fix_was_src_page", boom)
    a = {"number": "9", "status": "accepted", "target_volumes": ["6.1"], "remark": "Том 6.1, п. 2.", "edit_shall": "Текст."}
    V._reflag("НЕТ-ПРОЕКТА", [a], {"6.1": "Текст тома достаточно длинный. " * 5})
    out = capsys.readouterr().out
    assert "№9: адрес правки не сверен с томом: сбой сверки" in out
    assert "№9: ссылки на другие тома не проверены: сбой сверки" in out
    assert "№9: страница «было» не сверена: сбой сверки" in out


# ───────────── R-A-11: подсказка ИИ — только новый образец адреса ─────────────
def test_r_a11_prompt_only_address_example_changed():
    from pmoos.pipeline import block1_answers as B
    assert "(вид записи: Том <номер>, п. <номер>, Таблица <номер>). Если адрес не следует из " in B._USER_TMPL
    assert "номера только из фрагментов" not in B._USER_TMPL


# ───────────── R-A-12: одна причина «адрес не сходится с томом» в карточке ─────────────
def test_r_a12_card_shows_one_struct_reason():
    from pmoos.pipeline import volumes as V
    import app.gui.server as S
    pref = "адрес правки не сходится с томом: "
    a = {"number": "71", "location_struct": {t: f"{pref}в томе {t} нет таблицы 2.3; {V.LOC_EXAMPLE_NOTE}"
                                             for t in ("6.1", "6.2", "6.3")}}
    want = f"{pref}в томах 6.1, 6.2, 6.3 нет таблицы 2.3; {V.LOC_EXAMPLE_NOTE}"
    assert V.location_struct_text(a) == want and S._location_struct_text(a) == want
    assert V.location_struct_text(a, "6.2") == a["location_struct"]["6.2"]              # по тому — как было
    html = (Path(S.__file__).parent / "index.html").read_text(encoding="utf-8")
    assert "a.location_struct_text ||" in html and "a.foreign_volume_soft" in html and "r.pk_note" in html
