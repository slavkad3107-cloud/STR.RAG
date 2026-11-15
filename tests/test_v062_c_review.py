# -*- coding: utf-8 -*-
"""v0.62, линза C — доработка по независимой проверке ветки v062-C (R_C).

п. 2  «было» длиннее окна поиска места (11 строк тома) и НЕ дословно (одно слово иначе, опечатка, лишнее предложение):
      окно набирало сходство ≥ 0,80 и заменялось — 1–2 старые строки оставались в томе рядом с новым текстом (в обычном
      пути со «✓ заменено»). Все 18 вариантов проверяющего (R_C\\p01_long_tail.py): обычный путь и «Проверено — внести»,
      том «абзац = строка» и том из PDF (абзац порван на 2 строки) — ни одной старой строки рядом с новым текстом.
п. 4  _MD_CAPTION_RX — без квадратичного перебора: строка из 40 000 пробелов.
п. 5  _Index — номер ячейки w:tc за один проход: то же разбиение абзацев на ячейки, что и прежний getpath()."""
from __future__ import annotations

import time

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "


def _para(k):
    return (f"Мероприятие номер {k}: организация сбора и своевременного вывоза образующихся отходов производства и "
            f"потребления с площадки участка работ номер {k} специализированной организацией.")


P13 = [_para(k) for k in range(1, 14)]


def _doc(split2: bool):
    from docx import Document
    d = Document()
    body = []
    for t in P13:
        if split2:                                 # том из PDF: строка — половина абзаца
            sp = t.rfind(" ", 0, len(t) // 2)
            body += [t[:sp], t[sp + 1:]]
        else:
            body.append(t)
    for t in ["1. Общие сведения", LONG, "5.4. Мероприятия по обращению с отходами"] + body + [LONG, LONG]:
        d.add_paragraph(t)
    return d


VARIANTS = {
    "дословно 13 абзацев": " ".join(P13),
    "одно слово иначе в абз. 13": " ".join(P13[:12] + [P13[12].replace("вывоза", "вывозки")]),
    "лишнее предложение в конце": " ".join(P13) + " Вывоз осуществляется по графику.",
    "опечатка в абз. 1": " ".join([P13[0].replace("организация", "организацыя")] + P13[1:]),
    "дословно 12 абзацев": " ".join(P13[:12]),
    "12 абзацев, одно слово иначе": " ".join(P13[:11] + [P13[11].replace("потребления", "потреблении")]),
}
CASES = [(n, f, False) for n in VARIANTS for f in (False, True)]
CASES += [(n, f, True) for n in ("дословно 13 абзацев", "одно слово иначе в абз. 13") for f in (False, True)]
CASES += [("6 абзацев = 12 строк тома, одно слово иначе", f, True) for f in (False, True)]
VARIANTS["6 абзацев = 12 строк тома, одно слово иначе"] = " ".join(P13[:5] + [P13[5].replace("вывоза", "вывозки")])


@pytest.mark.parametrize("name,force,split2", CASES, ids=[f"{n}|{'внести' if f else 'обычный'}|{'PDF' if s else 'абзац'}"
                                                         for n, f, s in CASES])
def test_r2_no_old_tail_next_to_new_text(name, force, split2, tmp_path):
    # на main и до доработки: 8 из 10 недословных вариантов — замена 11 строк, 1–2 старые строки рядом с новым текстом
    from docx import Document
    from pmoos.output import docx_writer as DW
    DW._PLAN_PROJECT["name"] = ""
    was = VARIANTS[name]
    a = {"number": "30", "status": "accepted", "edit_was": was, "edit_shall": was.replace("своевременного", "ежедневного"),
         "attachments": [], "remark": "Уточнить периодичность вывоза отходов", "edit_location": "Том 6.1, п. 5.4",
         "unsupported_entities_shall": [], "target_volumes": ["6.1"], "sources": [{"file": "x.pdf", "loc": "стр. 1"}]}
    if force:
        a.update(force_apply={"6.1": True}, answer_overclaims=True)
    d = _doc(split2)
    plan, ix = DW.plan_corrections(d, [a], "6.1")
    e = plan[0]
    DW._apply_plan(d, plan, ix, aux_doc=Document())
    out = tmp_path / "o.docx"
    d.save(str(out))
    txt = [p.text for p in Document(str(out)).paragraphs]
    old = sum(1 for t in txt if "своевременного" in t)
    new = sum(t.count("ежедневного") for t in txt)
    assert not (old and new), f"хвост старого текста рядом с новым: старых строк {old}, новых вхождений {new}; {e.get('hint')}"
    assert e["mode"] == "manual", (e["mode"], e.get("k"), e.get("score"))
    h = e["hint"]
    assert ("«было» длиннее найденного места: цитата продолжается в соседних строках тома" in h
            or "есть в томе дословно" in h or "фрагмент таблицы" in h
            or "дословная цитата «было» в томе не найдена" in h), h       # 26 строк тома из PDF: окна ≥ 0,80 нет
    if force:
        assert e.get("force_failed") and h.startswith("отмечено «внести», но"), h


def test_r2_short_quote_inside_long_paragraph_still_replaced():
    # охрана: «было» короче окна (обычная замена одного предложения) — без новой причины
    from pmoos.output import docx_writer as DW
    DW._PLAN_PROJECT["name"] = ""
    was = P13[4]
    a = {"number": "31", "status": "accepted", "edit_was": was, "edit_shall": was.replace("своевременного", "ежедневного"),
         "attachments": [], "remark": "Уточнить периодичность вывоза отходов", "edit_location": "Том 6.1, п. 5.4",
         "unsupported_entities_shall": [], "target_volumes": ["6.1"], "force_apply": {"6.1": True}, "answer_overclaims": True}
    e = DW.plan_corrections(_doc(False), [a], "6.1")[0][0]
    assert e["mode"] == "replace" and e.get("forced"), e.get("hint")
    ix = DW._Index(_doc(False))
    i = next(j for j, t in enumerate(ix.text) if t == P13[4])
    assert DW._was_runs_past_window(ix, i, 1, was) == ""


def test_r4_caption_regex_linear():
    from docx import Document
    from pmoos.pipeline import section_gen as G
    t0 = time.time()
    assert G._MD_CAPTION_RX.match(" " * 40000 + "x") is None
    assert G._MD_CAPTION_RX.match("#" * 20000 + " " * 20000) is None
    G._write_body(Document(), "Текст.\n" + " " * 40000 + "строка после сбоя ИИ\nКонец.", "5.4", 2)
    assert time.time() - t0 < 1.5, time.time() - t0
    assert G._MD_CAPTION_RX.match("## Таблица 3 – Характеристика") and G._MD_CAPTION_RX.match("  Таблица № 2.1")
    assert not G._MD_CAPTION_RX.match("Таблицах 3.33, 3.34") and not G._MD_CAPTION_RX.match("Таблица ниже")


def test_r5_index_cells_one_pass_same_partition():
    # то же разбиение абзацев на ячейки, что у прежнего getpath(): вложенная таблица, объединённые ячейки, текст вне таблиц
    from docx import Document
    from docx.oxml.ns import qn
    from pmoos.output import docx_writer as DW
    d = Document()
    d.add_paragraph("Текст до таблиц")
    t = d.add_table(rows=3, cols=3)
    for r in range(3):
        for c in range(3):
            t.cell(r, c).text = f"ячейка {r}-{c}"
    t.cell(0, 0).merge(t.cell(0, 1))
    t.cell(1, 2).merge(t.cell(2, 2))
    t.cell(2, 0).add_paragraph("второй абзац ячейки")
    inner = t.cell(1, 1).add_table(rows=2, cols=2)
    for r in range(2):
        for c in range(2):
            inner.cell(r, c).text = f"внутренняя {r}-{c}"
    t.cell(1, 1).add_paragraph("хвост внешней ячейки")
    d.add_paragraph("Текст между таблицами")
    t2 = d.add_table(rows=1, cols=2)
    t2.cell(0, 0).text, t2.cell(0, 1).text = "А", "Б"
    d.add_paragraph("Текст после")
    ix = DW._Index(d)
    tree = d.element.getroottree()
    old = []
    for p in ix.pars:
        tc = next(iter(p._p.iterancestors(qn("w:tc"))), None)
        old.append(tree.getpath(tc) if tc is not None else "")
    assert len(ix.cell) == len(old) == len(ix.pars)
    assert [c == "" for c in ix.cell] == [c == "" for c in old]
    n = len(old)
    assert all((ix.cell[a] == ix.cell[b]) == (old[a] == old[b]) for a in range(n) for b in range(n))
    assert len({c for c in ix.cell if c}) == len({c for c in old if c})
