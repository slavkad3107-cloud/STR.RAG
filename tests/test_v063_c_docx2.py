# -*- coding: utf-8 -*-
"""v0.63, линза C, круг 2 (R63C-02) — том, сделанный в Word.

Подпись таблицы, вставленная командой Word «Вставить название», хранит номер в поле (SEQ): python-docx текст полей не
отдаёт, подпись читалась «Таблица  – Перечень…» и подписью не признавалась — таблицы отходов и платы тома не строились
(0 строк из 12 и из 8), и ни одного сообщения. Значение, вставленное в ячейку в режиме исправлений, не читалось.
Теперь текст абзаца и ячейки собирается своим обходом; таблица внутри элемента управления содержимым и большая
вложенная таблица читаются; если таблицы программы по тому DOCX не собрались, а такие таблицы в томе есть — это видно."""
from __future__ import annotations

import pytest

VOL = "Раздел ПД №6_ООС_том 6.1.docx"
LONG = "Текст раздела с описанием проектных решений и природоохранных мероприятий на участке работ. "
W_HEAD = [["№ п.п.", "Наименование образующихся отходов", "Код по ФККО", "Класс опасности (I-V)", "Количество, м3", "Количество, т"]]
W_BODY = [["1", "Мусор от офисных и бытовых помещений организаций несортированный", "7 33 100 01 72 4", "4", "1,500", "1,700"],
          ["2", "Отходы (мусор) от строительных и ремонтных работ", "8 90 000 01 72 4", "4", "2,000", "3,000"],
          ["Итого:", "", "", "", "3,500", "4,700"]]
F_ROWS = [["N п. п.", "Наименование отходов", "Класс опасности", "Количество образующихся отходов, т/период",
           "Ставка платы, руб./т", "Коэффициент", "Плата, руб./период"],
          ["1", "Отходы (мусор) от строительных и ремонтных работ", "4", "3,000", "663,2", "1,19", "2367,62"],
          ["ИТОГО за период реконструкции:", "", "", "", "", "", "2367,62"]]
E_ROWS = [["Код", "Наименование вещества", "Класс опасности", "г/с", "т/год"],
          ["0301", "Азота диоксид (Двуокись азота; пероксид азота)", "3", "0,1000000", "1,000000"],
          ["0337", "Углерода оксид (Углерод окись; углерод моноокись; угарный газ)", "4", "0,0500000", "0,500000"],
          ["Всего веществ : 2", "", "", "0,1500000", "1,500000"]]


def _el(tag, **attrs):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    e = OxmlElement(tag)
    for k, v in attrs.items():
        e.set(qn("w:" + k), v)
    return e


def _run(text, tag="w:t"):
    r = _el("w:r")
    t = _el(tag)
    t.text = text
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    r.append(t)
    return r


def _fld_simple(result):
    f = _el("w:fldSimple", instr=" SEQ Таблица \\* ARABIC ")
    f.append(_run(result))
    return f


def _fld_complex(result):
    out = []
    for kind in ("begin", None, "separate", "res", "end"):
        if kind in ("begin", "separate", "end"):
            r = _el("w:r")
            r.append(_el("w:fldChar", fldCharType=kind))
        elif kind == "res":
            r = _run(result)
        else:
            r = _run(" SEQ Таблица \\* ARABIC ", "w:instrText")
        out.append(r)
    return out


def _par(doc, *parts):
    """Абзац из частей: строка — прогон; элемент — как есть; список — несколько элементов."""
    p = doc.add_paragraph()._p
    for x in parts:
        for e in (x if isinstance(x, list) else [x]):
            p.append(_run(e) if isinstance(e, str) else e)
    return p


def _table(doc, rows):
    t = doc.add_table(rows=len(rows), cols=max(len(r) for r in rows))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v:
                t.cell(r, c).text = v
    return t


def _load(doc, tmp_path, name=VOL):
    from pmoos.ingest import chunking, loaders
    p = tmp_path / name
    doc.save(str(p))
    pages = loaders.extract_docx(p)
    ch = chunking.build_chunks(project="X", file_rel=name, section_code="OOS", doc_sha="0", pages=pages)
    return pages, [dict(c["payload"], text=c["text"]) for c in ch]


# ───────────── текст абзаца ─────────────
def test_r2_paragraph_text_fields_tracked_changes_and_marks():
    from docx import Document
    from pmoos.ingest.loaders import _docx_par_text
    d = Document()
    assert _docx_par_text(_par(d, "Таблица ", _fld_simple("3.4"), " – Перечень")) == "Таблица 3.4 – Перечень"
    assert _docx_par_text(_par(d, "Таблица ", _fld_complex("5.10"), " – Отходы")) == "Таблица 5.10 – Отходы"     # код поля — нет
    ins, dele = _el("w:ins", id="1", author="A"), _el("w:del", id="2", author="A")
    ins.append(_run("0,9999999"))
    dele.append(_run("0,1000000", "w:delText"))
    assert _docx_par_text(_par(d, dele, ins)) == "0,9999999"                                 # вставка — да, удалённое — нет
    mv_from, mv_to = _el("w:moveFrom", id="3", author="A"), _el("w:moveTo", id="4", author="A")
    mv_from.append(_run("старое место"))
    mv_to.append(_run("новое место"))
    assert _docx_par_text(_par(d, mv_from, mv_to)) == "новое место"
    link, tag = _el("w:hyperlink"), _el("w:smartTag")
    link.append(_run("ссылка"))
    tag.append(_run("метка"))
    assert _docx_par_text(_par(d, "Текст, ", link, ", ", tag, ".")) == "Текст, ссылка, метка."
    r = _el("w:r")
    for e in (_el("w:t"), _el("w:noBreakHyphen"), _el("w:softHyphen"), _el("w:tab"), _el("w:br"), _el("w:br", type="page")):
        r.append(e)
    r[0].text = "Северо"
    assert _docx_par_text(_par(d, r, "Запад")) == "Северо-\t\nЗапад"      # неразрывный дефис, табуляция, перевод строки
    # описания позиций табуляции в свойствах абзаца (w:pPr/w:tabs/w:tab) — не знаки табуляции
    p = _par(d, "Текст")
    ppr, tabs = _el("w:pPr"), _el("w:tabs")
    tabs.append(_el("w:tab", val="left", pos="720"))
    tabs.append(_el("w:tab", val="left", pos="1440"))
    ppr.append(tabs)
    p.insert(0, ppr)
    assert _docx_par_text(p) == "Текст"
    # текст надписи (рамки) внутри абзаца — другие абзацы, в текст этого не входит
    box = _el("w:txbxContent")
    inner = _el("w:p")
    inner.append(_run("надпись"))
    box.append(inner)
    holder = _el("w:r")
    holder.append(box)
    assert _docx_par_text(_par(d, "До ", holder, "после")) == "До после"
    # обычный абзац — тот же текст, что давал python-docx
    q = d.add_paragraph("Обычный абзац ")
    q.add_run("из двух прогонов.")
    assert _docx_par_text(q._p) == q.text == "Обычный абзац из двух прогонов."


# ───────────── подпись с полем: таблицы программы строятся ─────────────
@pytest.mark.parametrize("field", ["simple", "complex", "text"])
def test_r2_caption_with_seq_field_builds_program_tables(tmp_path, field):
    # на коде до круга 2 (и на main): «simple» — отходы 0 таблиц, плата 0, выбросы без номера таблицы; без сообщений
    from docx import Document
    from pmoos.pipeline import volume_tables as VT
    num = (lambda n: _fld_simple(n)) if field == "simple" else (lambda n: _fld_complex(n)) if field == "complex" else (lambda n: n)
    d = Document()
    d.add_paragraph("3.3. Воздействие объекта на атмосферный воздух в период реконструкции")
    _par(d, "Таблица ", num("3.4"), " – Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции")
    _table(d, E_ROWS)
    d.add_paragraph(LONG)
    _par(d, "Таблица ", num("5.10"), " – Перечень отходов, образующихся при реконструкции автомобильной дороги")
    _table(d, W_HEAD + W_BODY)
    d.add_paragraph(LONG)
    _par(d, "Таблица ", num("7.5"), " – Расчет платы за негативное воздействие на окружающую среду от размещения отходов "
                                    "на период реконструкции")
    _table(d, F_ROWS)
    pages, chunks = _load(d, tmp_path)
    caps = [p["text"].splitlines()[0] for p in pages if p["is_table"]]
    assert caps[0].startswith("Таблица 3.4 – Перечень загрязняющих") and caps[1].startswith("Таблица 5.10 – Перечень отходов")
    V = VT.collect("X", {"1": VOL}, chunks=chunks)
    (e,) = V.emis[("1", VT.PER_C)]
    (w,) = V.waste[("1", VT.PER_C)]
    (f,) = [t for ts in V.fee.values() for t in ts]
    assert e["table_no"] == "3.4" and len(e["blocks"][0]["rows"]) == 2 and e["ok"]
    assert w["table_no"] == "5.10" and sum(1 for it in w["items"] if it["type"] == "row") == 2 and w["ok"], w["status"]
    assert w["caption"] == "Перечень отходов, образующихся при реконструкции автомобильной дороги"     # без «– » в начале
    assert f["table_no"] == "7.5" and sum(1 for it in f["items"] if it["type"] == "row") == 1 and f["ok"], f["status"]
    assert f["caption"].startswith("Расчет платы за негативное воздействие")
    assert V.notes == {}


def test_r2_tracked_changes_in_cells_and_deleted_row(tmp_path):
    # режим исправлений: вставленное значение читается, удалённое — нет; удалённая строка таблицы не читается
    from docx import Document
    d = Document()
    d.add_paragraph("Таблица 3.4 – Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции")
    t = _table(d, E_ROWS + [["0410", "Метан", "", "9,0000000", "9,000000"]])
    p = t.cell(1, 3).paragraphs[0]._p
    for r in list(p):
        if r.tag.endswith("}r"):
            p.remove(r)
    dele, ins = _el("w:del", id="1", author="A"), _el("w:ins", id="2", author="A")
    dele.append(_run("0,1000000", "w:delText"))
    ins.append(_run("0,0700000"))
    p.append(dele)
    p.append(ins)
    tr = t.rows[4]._tr
    pr = _el("w:trPr")
    pr.append(_el("w:del", id="3", author="A"))
    tr.insert(0, pr)
    pages, _ = _load(d, tmp_path)
    (unit,) = [u for u in pages if u["is_table"]]
    assert "0301 | Азота диоксид (Двуокись азота; пероксид азота) | 3 | 0,0700000 | 1,000000" in unit["text"]
    assert "0,1000000" not in unit["text"] and "0410" not in unit["text"]


def test_r2_table_and_paragraph_inside_content_control(tmp_path):
    # на main и до круга 2: таблица и абзац внутри элемента управления содержимым не читались вовсе
    from docx import Document
    d = Document()
    d.add_paragraph(LONG)
    cap = d.add_paragraph("Таблица 5.10 – Перечень отходов, образующихся при реконструкции автомобильной дороги")
    t = _table(d, W_HEAD + W_BODY)
    for el in (cap._p, t._tbl):
        sdt, cont = _el("w:sdt"), _el("w:sdtContent")
        el.addprevious(sdt)
        cont.append(el)
        sdt.append(cont)
    # строка таблицы — тоже в элементе управления
    tr = t._tbl.findall("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tr")[2]
    sdt, cont = _el("w:sdt"), _el("w:sdtContent")
    tr.addprevious(sdt)
    cont.append(tr)
    sdt.append(cont)
    d.add_paragraph(LONG)
    pages, chunks = _load(d, tmp_path)
    (unit,) = [u for u in pages if u["is_table"]]
    assert unit["text"].splitlines()[0].startswith("Таблица 5.10 – Перечень отходов")
    assert "2 | Отходы (мусор) от строительных и ремонтных работ | 8 90 000 01 72 4 | 4 | 2,000 | 3,000" in unit["text"]
    from pmoos.pipeline import volume_tables as VT
    (w,) = VT.collect("X", {"1": VOL}, chunks=chunks).waste[("1", VT.PER_C)]
    assert sum(1 for it in w["items"] if it["type"] == "row") == 2 and w["ok"]


def test_r2_big_nested_table_is_its_own_unit(tmp_path):
    # таблица-«подложка» 1×1 с настоящей таблицей внутри: на main строки вложенной таблицы пропадали молча
    from docx import Document
    from pmoos.output import uprza_emissions as ue
    d = Document()
    d.add_paragraph("3.3. Воздействие объекта на атмосферный воздух в период реконструкции")
    d.add_paragraph("Таблица 3.4 – Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции")
    outer = d.add_table(rows=1, cols=1)
    inner = outer.cell(0, 0).add_table(rows=len(E_ROWS), cols=5)
    for r, row in enumerate(E_ROWS):
        for c, v in enumerate(row):
            inner.cell(r, c).text = v
    d.add_paragraph(LONG)
    # вторая подложка: в ячейке — своя подпись и таблица; рядом — маленькая вложенная таблица (остаётся в ячейке)
    outer2 = d.add_table(rows=1, cols=2)
    c0 = outer2.cell(0, 0)
    c0.text = "Таблица 5.10 – Перечень отходов, образующихся при реконструкции автомобильной дороги"
    inner2 = c0.add_table(rows=len(W_HEAD + W_BODY), cols=6)
    for r, row in enumerate(W_HEAD + W_BODY):
        for c, v in enumerate(row):
            inner2.cell(r, c).text = v
    small = outer2.cell(0, 1).add_table(rows=1, cols=2)
    small.cell(0, 0).text, small.cell(0, 1).text = "примечание", "нет"
    pages, chunks = _load(d, tmp_path)
    tabs = [u for u in pages if u["is_table"]]
    locs = [u["loc"].split("(")[1].rstrip(")") for u in tabs]
    assert locs == ["таблица 1.1", "таблица 2", "таблица 2.1"], locs
    assert tabs[0]["text"].splitlines()[0].startswith("Таблица 3.4 – Перечень загрязняющих")        # подпись над подложкой
    assert tabs[0]["text"].splitlines()[2].startswith("0301 | Азота диоксид")
    assert "примечание / нет" in tabs[1]["text"] and "7 33 100 01 72 4" not in tabs[1]["text"]
    assert tabs[2]["text"].splitlines()[0].startswith("Таблица 5.10 – Перечень отходов")             # подпись из ячейки
    _s, info = ue.collect_from_chunks(chunks, [VOL])
    rows = [r for r in info["rows"] if r["kind"] == ue.KIND_LIST]
    assert [r["code"] for r in rows] == ["0301", "0337"] and all(r["table_no"] == "3.4" for r in rows)
    assert ue._DOCX_TABLE_LOC_RX.fullmatch("абз. ~2 (таблица 1.1)") and not ue.merged_repeats("абз. ~2 (таблица 1.1)")
    from pmoos.pipeline import volume_tables as VT
    (w,) = VT.collect("X", {"1": VOL}, chunks=chunks).waste[("1", VT.PER_C)]
    assert sum(1 for it in w["items"] if it["type"] == "row") == 2


# ───────────── подписи под таблицами ─────────────
def test_r2_where_captions_stand_is_decided_by_the_whole_document():
    from pmoos.ingest.loaders import _docx_caption_under, _docx_captions_below
    cap, txt, T = "Таблица 3.4 – Перечень веществ", LONG, None
    assert not _docx_captions_below([])
    assert not _docx_captions_below([txt, cap, T, txt, "Таблица 3.5 – Отходы", T, txt])          # обычный том: над
    assert not _docx_captions_below([cap, T, "Таблица 3.5", T, "Таблица 3.6", T])                # таблицы подряд: над
    assert _docx_captions_below([txt, T, cap, txt, T, "Таблица 3.5 – Отходы", txt])              # под
    assert _docx_captions_below([T, cap])                                                          # одна таблица, под
    # обычный том с подписью к таблице-рисунку сразу после таблицы Word: одна такая подпись порядок не меняет
    assert not _docx_captions_below([cap, T, txt, "Таблица 3.5", T, "Таблица 3.6 – рисунком"] + [txt] * 8)
    # абзац текста, начатый словами «Таблица 3.4 показывает…» (длинный), — не подпись и голоса не даёт
    assert not _docx_captions_below([T, "Таблица 3.4 показывает " + LONG * 8, txt])
    assert _docx_caption_under([T, "", cap, txt], 0) == cap and _docx_caption_under([T, txt, cap], 0) == ""
    assert _docx_caption_under([T, T, cap], 0) == "" and _docx_caption_under([T], 0) == ""
    # подпись из одного номера — название следующим абзацем; длинный текст и следующая подпись названием не становятся
    assert _docx_caption_under([T, "Таблица 5.10.", "Перечень отходов", txt], 0) == "Таблица 5.10. Перечень отходов"
    assert _docx_caption_under([T, "Таблица 5.10", LONG * 8], 0) == "Таблица 5.10"
    assert _docx_caption_under([T, "Таблица 5.10 –", "Таблица 5.11 – Плата", T], 0) == "Таблица 5.10 –"
    assert _docx_caption_under([T, "Таблица 5.10.", T], 0) == "Таблица 5.10."
    assert not _docx_captions_below([txt, cap] * 20000 + [T])                                     # длинный вход — быстро


def test_r2_document_with_captions_under_tables(tmp_path, capsys):
    # том, где подписи стоят ПОД таблицами. До круга 2: подпись таблицы выбросов (она — над таблицей отходов)
    # становилась подписью таблицы отходов — «Таблица 3.4 Перечень загрязняющих веществ…» с чужим номером
    from docx import Document
    from pmoos.pipeline import volume_tables as VT
    d = Document()
    d.add_paragraph("3.3. Воздействие объекта на атмосферный воздух в период реконструкции")
    _table(d, E_ROWS)
    d.add_paragraph("Таблица 3.4 – Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции")
    d.add_paragraph(LONG * 4)
    _table(d, W_HEAD + W_BODY)
    d.add_paragraph("Таблица 5.10 – Перечень отходов, образующихся при реконструкции автомобильной дороги")
    d.add_paragraph(LONG * 4)
    _table(d, F_ROWS)
    d.add_paragraph("Таблица 7.5 – Расчет платы за негативное воздействие от размещения отходов на период реконструкции")
    d.add_paragraph(LONG * 4)
    pages, chunks = _load(d, tmp_path)
    assert "таблиц Word 3, из них с подписью «Таблица N» под таблицей (так оформлен документ) — 3" in capsys.readouterr().out
    assert [u["text"].splitlines()[0][:12] for u in pages if u["is_table"]] == ["Таблица 3.4 ", "Таблица 5.10", "Таблица 7.5 "]
    V = VT.collect("X", {"1": VOL}, chunks=chunks)
    (e,) = V.emis[("1", VT.PER_C)]
    (w,) = V.waste[("1", VT.PER_C)]
    (f,) = [t for ts in V.fee.values() for t in ts]
    assert (e["table_no"], w["table_no"], f["table_no"]) == ("3.4", "5.10", "7.5")
    assert w["caption"].startswith("Перечень отходов") and len(e["blocks"][0]["rows"]) == 2
    assert sum(1 for it in w["items"] if it["type"] == "row") == 2 and sum(1 for it in f["items"] if it["type"] == "row") == 1
    assert V.notes == {}


def test_r2_tables_not_assembled_is_visible_to_user(tmp_path, capsys):
    # таблицы программы не собрались, а таблицы такого вида в томе есть (подпись далеко от таблицы; подпись под
    # таблицей в томе, где остальные подписи — над): раньше — молча, теперь пояснение в итоге разбора (notes), в
    # пометке «◈ ПРОВЕРИТЬ» генерации и в журнале; чужой номер таблицы (подпись из текста выше) не приписывается
    from docx import Document
    from pmoos.pipeline import section_gen as G, volume_tables as VT
    d = Document()
    d.add_paragraph("3.3. Воздействие объекта на атмосферный воздух в период реконструкции")
    _table(d, E_ROWS)                                                   # таблица выбросов без подписи
    d.add_paragraph(LONG)
    d.add_paragraph("Таблица 4.1 – Характеристика водопотребления на период реконструкции")
    _table(d, [["Показатель", "Значение"], ["Расход воды, м3/сут", "1,2"]])
    d.add_paragraph(LONG)
    d.add_paragraph("Таблица 4.2 – Характеристика водоотведения на период реконструкции")
    _table(d, [["Показатель", "Значение"], ["Расход стоков, м3/сут", "1,1"]])
    d.add_paragraph(LONG)
    d.add_paragraph("Таблица 5.9 – Сводка отходов по классам опасности на период реконструкции")
    for k in range(8):                                                  # подпись далеко от таблицы — не её подпись
        d.add_paragraph(f"Пояснение {k + 1} к расчёту количества отходов.")
    _table(d, W_HEAD + W_BODY)
    d.add_paragraph(LONG * 4)
    _table(d, F_ROWS)                                                   # подпись под таблицей — в томе с подписями «над»
    d.add_paragraph("Таблица 7.5 – Расчет платы за негативное воздействие от размещения отходов на период реконструкции")
    d.add_paragraph(LONG * 4)
    pages, chunks = _load(d, tmp_path)
    assert "таблиц Word 5, из них с подписью «Таблица N» над таблицей — 2" in capsys.readouterr().out
    V = VT.collect("X", {"1": VOL}, chunks=chunks)
    assert not V.waste and not V.fee                     # на коде круга 1 таблица отходов получала номер 5.9 из текста
    assert set(V.notes) == {("waste", "1"), ("fee", "1"), ("emis", "1")}
    assert "«Код по ФККО» (абз. ~15 (таблица 4))" in V.notes[("waste", "1")] and "подпись «Таблица N …»" in V.notes[("waste", "1")]
    assert "со ставками платы (абз. ~16 (таблица 5))" in V.notes[("fee", "1")]
    marks = G._vt_missing({"kind": "waste", "ai_pages": []}, V, "1", [VT.PER_C], True)
    assert len(marks) == 1 and marks[0].startswith("◈ ПРОВЕРИТЬ: таблицу отходов")
    assert "в томе DOCX есть таблицы с графой «Код по ФККО»" in marks[0] and "загрузите том заново" in marks[0]
    # том PDF и том DOCX прежнего индекса пояснений не получают
    assert VT.docx_notes({VOL: [(None, "Наименование | Код по ФККО | Количество, т\nМусор | 7 33 100 01 72 4 | 1,5", True, "таблица 2")]},
                         {"1": VOL}, {}, {}, {}) == {}
    assert VT.VolumeTables({"1": VOL}).notes == {}


