"""v0.56 (Т9, исправления по приёмке Т9-А, область корректировки томов): docx_writer + pdf_patch.

Синтетика: маленькие тома через python-docx в tmp_path и словари ответов — без моделей и сети.
Номера п.1…п.5 — пункты задания Т9fix (метка X)."""
from __future__ import annotations

import json
import time

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
LONG_EN = "General text of the volume section describing design decisions and measures, long enough for body. "


def _paras(path):
    from docx import Document
    return [p.text for p in Document(str(path)).paragraphs]


def _comments(path) -> list[str]:
    from docx import Document
    return [c.text for c in Document(str(path)).comments]


def _project(tmp_path, monkeypatch, name, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths(name)
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


def _doc(pars):
    from docx import Document
    d = Document()
    for t in pars:
        d.add_paragraph(t)
    return d


def _ans(n, was, shall, **kw):
    a = {"number": n, "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [],
         "remark": "Уточнить категорию земель и площадь участка размещения трассы", "edit_location": "Том 6.1",
         "unsupported_entities_shall": []}
    a.update(kw)
    return a


# ───────────── п.1 (Б-Т8-6, критично): доп. вхождение «было» — только ТА ЖЕ фраза ─────────────
P1 = "Категория земель участка размещения трассы площадью 12,5 га — земли населённых пунктов и земли сельскохозяйственного назначения."
P4 = "Категория земель участка размещения трассы площадью 14,8 га — земли населённых пунктов и земли сельскохозяйственного назначения."
SH = ("Категория земель участка размещения трассы площадью 12,5 га — земли населённых пунктов, земли "
      "сельскохозяйственного назначения и земли промышленности.")
REL = "Рельеф района работ равнинный, с отметками от 110 до 160 м, гидрографическая сеть развита слабо, водотоков нет."


def _doc_similar():
    return _doc(["1. Общие сведения", P1, REL, REL, REL, "2.1.4. Земельные ресурсы", P4, REL, REL, REL])


def test_p1_similar_paragraph_with_other_numbers_is_not_replaced(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    d = _doc_similar()
    plan, ix = DW.plan_corrections(d, [_ans("1", P1, SH)])
    e = plan[0]
    assert e["mode"] == "replace" and not e.get("extra"), "похожий абзац с другими числами — не второе место"
    assert [x["section"] for x in e["similar_places"]] == ["п. 2.1.4"] and e["section"] == "п. 1"
    DW._apply_plan(d, plan, ix)
    after = [p.text for p in d.paragraphs]
    assert any("14,8 га" in t for t in after), "площадь 14,8 га не затёрта «стало» первого места"
    assert sum("земли промышленности" in t for t in after) == 1


def test_p1_same_phrase_still_replaced_everywhere_and_same_text_rules():
    from pmoos.output import docx_writer as DW
    d = _doc(["1. Общие сведения", P1, REL, REL, REL, "2.1.4. Земельные ресурсы", P1, REL, REL, REL])
    plan, ix = DW.plan_corrections(d, [_ans("1", P1, SH)])
    e = plan[0]
    assert e["mode"] == "replace" and len(e["extra"]) == 1 and not e.get("similar_places")
    assert sorted([e["section"], e["extra"][0]["section"]]) == ["п. 1", "п. 2.1.4"]
    # текст цитаты в окне — без того, что на строке стоит до/после неё
    d2 = _doc(["Вводная фраза абзаца. " + P1 + " Следующая фраза абзаца."])
    ix2 = DW._Index(d2)
    assert DW._same_text(DW._occ_core(ix2, 0, 1, P1), P1)
    assert not DW._same_text(P4, P1)


def test_p1_similar_place_warned_in_report_and_pdf(tmp_path, monkeypatch):
    import fitz
    from pmoos.output import docx_writer as DW
    a1 = "Land category of the route section is settlement land with an area of 12.5 ha and agricultural land nearby."
    a2 = "Land category of the route section is settlement land with an area of 14.8 ha and agricultural land nearby."
    sh = "Land category of the route section is settlement land with an area of 12.5 ha, agricultural and industrial land."
    d = _doc(["1. General information", a1, LONG_EN, LONG_EN, LONG_EN, "2.1.4. Land resources", a2, LONG_EN, LONG_EN])
    (tmp_path / "_orig").mkdir()
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pdf = fitz.open()
    pdf.new_page().insert_text((40, 80), a1, fontsize=7)
    pdf.new_page().insert_text((40, 80), a2, fontsize=7)
    pdf.save(str(tmp_path / "_orig" / "Том 6.1.pdf"))
    pdf.close()
    _project(tmp_path, monkeypatch, "P1", [_ans("1", a1, sh, remark="Specify land category area of the route section")])
    outs, failed = DW.write_corrected_volumes("P1", [str(src)])
    assert not failed
    paras = _paras(outs[0])
    assert a2 in paras, "похожий абзац не тронут"
    row = DW.last_report("P1")["volumes"][0]["rows"][0]
    assert row["status"].startswith("⚠ заменено — похожий текст есть ещё") and "п. 2.1.4" in row["note"]
    d2 = fitz.open(str(DW.project_paths("P1")["out"] / "Том 6.1_ПРАВКИ.pdf"))
    notes = [a.info.get("content", "") for pg in d2 for a in pg.annots() if a.type[1] == "Text"]
    d2.close()
    assert notes and "⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ" in notes[0] and "похожий текст" in notes[0]


def test_p1_extra_place_gets_all_protections(monkeypatch):
    """Доп. место — через те же защиты, что и первое, по тексту САМОГО места: во втором месте та же фраза (сходство
    0,98, те же числа), но с «ООПТ» — замена стёрла бы охраняемую категорию (_loses_terms) → вся правка вручную."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    w = ("Трасса объекта проектирования проходит по землям населённых пунктов и землям транспорта вдоль существующей "
         "автомобильной дороги регионального значения.")
    sh = ("Трасса объекта проектирования проходит по землям населённых пунктов, промышленности и транспорта вдоль "
          "существующей автомобильной дороги регионального значения.")
    kw = dict(remark="Уточнить земли населённых пунктов и транспорта вдоль трассы автомобильной дороги")
    plan, _ = DW.plan_corrections(_doc(["1. Общие сведения", w, REL, REL, "2.1.4. Земельные ресурсы",
                                        w[:-1] + " и ООПТ.", REL, REL]), [_ans("1", w, sh, **kw)])
    assert plan[0]["mode"] == "manual" and "встречается в томе 2 раз" in plan[0]["hint"] and "ООПТ" in plan[0]["hint"]
    # контроль: без «ООПТ» во втором месте — замена в обоих
    plan, _ = DW.plan_corrections(_doc(["1. Общие сведения", w, REL, REL, "2.1.4. Земельные ресурсы", w, REL, REL]),
                                  [_ans("1", w, sh, **kw)])
    assert plan[0]["mode"] == "replace" and len(plan[0]["extra"]) == 1


# ───────────── п.2: _drop_if_empty не удаляет формулу, символ, объекты ─────────────
def test_p2_drop_if_empty_keeps_math_symbol_objects_and_bookmarks():
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    from pmoos.output import docx_writer as DW
    d = Document()
    cases = {
        "oMath": '<m:oMath %s><m:r><m:t>C=M/V</m:t></m:r></m:oMath>' % nsdecls("m"),
        "oMathPara": '<m:oMathPara %s><m:oMath><m:r><m:t>x</m:t></m:r></m:oMath></m:oMathPara>' % nsdecls("m"),
        "sym": '<w:r %s><w:sym w:font="Symbol" w:char="F0B7"/></w:r>' % nsdecls("w"),
        "object": '<w:r %s><w:object/></w:r>' % nsdecls("w"),
        "pict": '<w:r %s><w:pict/></w:r>' % nsdecls("w"),
        "drawing": '<w:r %s><w:drawing/></w:r>' % nsdecls("w"),
        "fldSimple": '<w:fldSimple %s w:instr="PAGE"/>' % nsdecls("w"),
        "fldChar": '<w:r %s><w:fldChar w:fldCharType="begin"/></w:r>' % nsdecls("w"),
        "bookmark": '<w:bookmarkStart %s w:id="5" w:name="Ссылка_1"/>' % nsdecls("w"),
    }
    for name, xml in cases.items():
        p = d.add_paragraph("")
        p._p.append(parse_xml(xml))
        assert DW._drop_if_empty(p) is False, name
    # раздел документа (w:sectPr в свойствах абзаца)
    p = d.add_paragraph("")
    p._p.get_or_add_pPr().append(p._p.makeelement(qn("w:sectPr"), {}))
    assert DW._drop_if_empty(p) is False
    # служебная закладка Word «_GoBack» (начало и конец в самом абзаце) абзац не держит
    p = d.add_paragraph("")
    p._p.append(parse_xml('<w:bookmarkStart %s w:id="9" w:name="_GoBack"/>' % nsdecls("w")))
    p._p.append(parse_xml('<w:bookmarkEnd %s w:id="9"/>' % nsdecls("w")))
    assert DW._drop_if_empty(p) is True
    # начало «_GoBack» без конца в абзаце — держит (конец остался бы без начала)
    p = d.add_paragraph("")
    p._p.append(parse_xml('<w:bookmarkStart %s w:id="10" w:name="_GoBack"/>' % nsdecls("w")))
    assert DW._drop_if_empty(p) is False
    assert DW._drop_if_empty(d.add_paragraph("")) is True


def test_p2_formula_inside_replace_window_survives():
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from pmoos.output import docx_writer as DW
    was = "Расчётная концентрация определяется по формуле приведённой ниже для каждого источника выбросов"
    d = Document()
    d.add_paragraph("3.1 Расчёт")
    d.add_paragraph("Расчётная концентрация определяется по формуле")
    pm = d.add_paragraph()
    pm._p.append(parse_xml('<m:oMath %s><m:r><m:t>C=M/V</m:t></m:r></m:oMath>' % nsdecls("m")))
    ps = d.add_paragraph()
    ps._p.append(parse_xml('<w:r %s><w:sym w:font="Symbol" w:char="F0B7"/></w:r>' % nsdecls("w")))
    d.add_paragraph("приведённой ниже для каждого источника выбросов")
    d.add_paragraph("Конец.")
    plan, ix = DW.plan_corrections(d, [_ans("1", was, "Расчётная концентрация определяется по формуле (1) для каждого "
                                                     "источника выбросов и каждого вещества", remark="Уточнить формулу "
                                                     "расчётной концентрации источника выбросов")])
    assert plan[0]["mode"] == "replace" and plan[0]["k"] >= 3, plan[0].get("hint")
    m_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"
    s_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}sym"
    DW._apply_plan(d, plan, ix)
    assert len(d.element.body.findall(".//" + m_ns)) == 1 and len(d.element.body.findall(".//" + s_ns)) == 1


# ───────────── п.3: та же тема в другой правке тома ─────────────
_W7 = ("Категория земель размещения трассы реконструкции – земли населенных пунктов, вид разрешенного использования – "
       "сооружения транспорта, связи, инженерной инфраструктуры.")
_S7 = ("Категория земель размещения трассы реконструкции – земли населенных пунктов и земли промышленности, энергетики, "
       "транспорта, связи; вид разрешенного использования – сооружения транспорта, связи, инженерной инфраструктуры.")
_W1 = ("Трасса объекта проектирования не затрагивает земель сельскохозяйственного назначения, лесного, водного фондов "
       "и особо охраняемых природных территорий.")
_S1 = ("Трасса объекта проектирования не затрагивает земель сельскохозяйственного назначения, лесного фонда и особо "
       "охраняемых природных территорий. Земельные участки, отводимые под реконструкцию, относятся к категории земель "
       "населенных пунктов. Вид разрешенного использования земель — сооружения транспорта, связи, инженерной "
       "инфраструктуры.")


def _doc_topic():
    return _doc(["1. Общие сведения", LONG, LONG, LONG, _W7, LONG, LONG, LONG,
                 "2.1.4. Характер землепользования района", LONG, LONG, _W1, LONG, LONG, LONG,
                 "3.1. Шумовое воздействие", LONG, "Уровень шума на границе жилой застройки составляет 45 дБА.", LONG, LONG])


def _topic_answers(with_1=True):
    ans = [_ans("7", _W7, _S7, remark="Уточнить категорию и вид разрешенного использования земель размещения трассы"),
           _ans("9", "Уровень шума на границе жилой застройки составляет 45 дБА.",
                "Уровень шума на границе жилой застройки днём составляет 44 дБА.",
                remark="Уточнить уровень шума на границе жилой застройки")]
    if with_1:
        ans.insert(0, _ans("1", _W1, _S1, remark="Уточнить отсутствие земель сельскохозяйственного назначения и лесного "
                                                "фонда в границах реконструкции трассы"))
    return ans


def test_p3_related_edit_same_topic_warns_both(tmp_path, monkeypatch):
    import fitz
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    plan, _ = DW.plan_corrections(_doc_topic(), _topic_answers())
    by = {e["number"]: e for e in plan}
    # v0.58, Т13, п.2 (доработка; было — Т9: №7 заменой с «⚠ та же тема»): №1 ушла вручную по своей причине, но человек
    # внесёт её в другой абзац тома — два разных утверждения о категории земель → №7 тоже вручную, у обеих «противоречит»
    assert by["7"]["mode"] == "manual" and by["1"]["mode"] == "manual", by["7"].get("hint")
    assert by["7"]["hint"].startswith("противоречит правке №1 того же тома (та же тема") and \
        by["7"]["conflict_with"] == ["1"]
    assert "противоречит правке №7 того же тома" in by["1"]["hint"] and "согласуйте" in by["1"]["hint"]
    assert not by["9"].get("related") and not by["9"].get("related_note"), "шум — другая тема"
    # запись: обе вручную с причиной «противоречит правке №N», в PDF «⚠ ПРОВЕРИТЬ», в перечне и ручном файле
    src = tmp_path / "Том 6.1.docx"
    _doc_topic().save(str(src))
    (tmp_path / "_orig").mkdir()
    pdf = fitz.open()
    pdf.new_page().insert_text((40, 80), "Volume text", fontsize=9)
    pdf.save(str(tmp_path / "_orig" / "Том 6.1.pdf"))
    pdf.close()
    _project(tmp_path, monkeypatch, "P3", _topic_answers())
    outs, failed = DW.write_corrected_volumes("P3", [str(src)])
    rows = {r["number"]: r for r in DW.last_report("P3")["volumes"][0]["rows"]}
    assert rows["7"]["status"] == "вручную" and "противоречит правке №1" in rows["7"]["note"], rows["7"]
    assert rows["9"]["status"].startswith("✓ заменено")
    assert "противоречит правке №7" in rows["1"]["note"]
    aux = DW.project_paths("P3")["out"] / "Том 6.1_РУЧНЫЕ_ПРАВКИ.docx"
    assert any("№1. " in t and "правке №7" in t for t in _paras(aux))
    d2 = fitz.open(str(DW.project_paths("P3")["out"] / "Том 6.1_ПРАВКИ.pdf"))
    notes = [a.info.get("content", "") for pg in d2 for a in pg.annots() if a.type[1] == "Text"]
    d2.close()
    n7 = [t for t in notes if t.startswith("ПРАВКА ПО ЗАМЕЧАНИЮ №7")]
    assert n7 and "⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ" in n7[0] and "противоречит правке №1" in n7[0]
    n1 = [t for t in notes if t.startswith("ПРАВКА ПО ЗАМЕЧАНИЮ №1")]
    assert n1 and "правке №7" in n1[0]
    # причина видна уже в предпросмотре (до записи)
    ch = {c["number"]: c for c in DW.preview_corrections("P3", [str(src)])["volumes"][0]["changes"]}
    assert "противоречит правке №1" in ch["7"]["hint"] and "противоречит правке №7" in ch["1"]["hint"]


def test_p3_without_related_edit_stays_clean(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    plan, _ = DW.plan_corrections(_doc_topic(), _topic_answers(with_1=False))
    assert all(not e.get("related") and not e.get("related_note") for e in plan)
    # правки на одном месте тома — тоже «та же тема» (окна пересекаются / вплотную)
    e = {"was": "a", "shall": "b"}
    assert DW._related_why(e, {"was": "c", "shall": "d"}, [(10, 2)], [(11, 1)]) == "тот же абзац тома"
    assert DW._related_why(e, {"was": "c", "shall": "d"}, [(10, 2)], [(12, 1)]) == "соседние строки тома"
    assert DW._related_why(e, {"was": "c", "shall": "d"}, [(10, 2)], [(20, 1)]) == ""


# ───────────── п.4: единые правила для соседей ─────────────
def test_p4_public_calc_and_claim_rules():
    from pmoos.output import docx_writer as DW
    assert DW.calc_task_real("Пересчитать выбросы от ДВС") is True
    for t in ("", None, "Нет расчётных задач; требуется уточнение", "Расчёт не требуется", "не требуется",
              "Без расчёта — уточнить формулировку"):
        assert DW.calc_task_real(t) is False, t
    assert DW._calc_real("Пересчитать") is True and DW._calc_real("Расчёт не требуется") is False
    # отрицание — не заявление о сделанном (ревизия кода Т9: «не учтены выбросы» → «учтены выбросы»)
    for t, calc in (("В расчетах также не учтены выбросы от окрасочных работ.", True),
                    ("В разделе ПМООС не учтены выбросы от окрасочных работ.", False),
                    ("Расчёт рассеивания не выполнен.", True), ("Изменения в раздел не вносились и не внесены.", False),
                    ("В проектную документацию не были внесены изменения.", False),
                    ("Перечень отходов не будет представлен в таблице 5.10.", True),
                    ("Таблица 7.5 не пересчитана.", False),
                    ("Объём отходов приведён в таблице 5.10 с учетом уточненных ведомостей.", False)):
        assert DW.claim_in_text(t, calc=calc) == "", t
    for t, calc in (("В разделе ПМООС учтены выбросы от окрасочных работ.", False), ("Расчёт выполнен.", True),
                    ("Изменения внесены в соответствии с замечанием.", False), ("Таблица 7.5 пересчитана.", False),
                    ("Значения уточнены по данным раздела ПОС.", False),
                    ("Перечень отходов будет представлен в таблице 5.10 после получения ведомостей.", True)):
        assert DW.claim_in_text(t, calc=calc), t
    # обещание («будет пересчитан») — фрагмент обещания, а не «заявление о сделанном» (№11)
    assert DW.claim_in_text("Расчет рассеивания будет пересчитан после получения данных.").startswith("будет пересчитан")
    assert DW._claim_text("Расчёт выполнен.", True) == DW.claim_in_text("Расчёт выполнен.", calc=True)
    assert DW.claim_in_text("| a | b |\n| 1 | 2 |") == ""


# ───────────── п.5: мелочи ─────────────
def test_p5_pdf_summary_always_has_check_warning(tmp_path):
    import fitz
    from pmoos.output import pdf_patch as PP
    src = tmp_path / "tom.pdf"
    d = fitz.open()
    d.new_page().insert_text((72, 80), "Title page", fontsize=11)
    d.save(str(src))
    d.close()
    rep = PP.annotate_pdf(src, [
        {"number": "71", "edit_was": "", "edit_shall": "Appendix A list of abbreviations", "edit_location": "Том 6.1",
         "place_unreliable": True, "place_why": "в «стало» штамп листа — это не текст тома", "warn": ""},
        {"number": "3", "edit_was": "", "edit_shall": "Some added text", "edit_location": "",
         "warn": "добавление в п. 5.1 — внести вручную"},
        {"number": "4", "edit_was": "", "edit_shall": "Other text", "edit_location": "", "warn": ""},
    ], tmp_path / "out.pdf")
    assert rep["loose"] == 3
    d2 = fitz.open(str(tmp_path / "out.pdf"))
    notes = [a.info.get("content", "") for a in d2[0].annots() if a.type[1] == "Text"]
    d2.close()
    assert len(notes) == 3 and all("⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ" in t for t in notes)
    assert all("⚠ ⚠" not in t and "ВНЕСЕНИЕМ: ⚠" not in t for t in notes)


def test_p5_two_places_labelled_in_pdf_and_list(tmp_path, monkeypatch):
    import fitz
    from docx import Document
    from pmoos.output import docx_writer as DW
    was = "Land category of the route is settlement land and transport use of the road section."
    shall = "Land category of the route is settlement land and industrial land; transport use of the road section."
    d = _doc(["1. General information", LONG_EN, LONG_EN, was, LONG_EN, LONG_EN,
              "2.1.4. Land use of the area", LONG_EN, was, LONG_EN, LONG_EN])
    (tmp_path / "_orig").mkdir()
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pdf = fitz.open()
    p = pdf.new_page()
    p.insert_text((40, 60), "1. General information", fontsize=8)
    p.insert_text((40, 80), "Intro words gamma delta", fontsize=8)
    p.insert_text((40, 100), was, fontsize=8)
    p = pdf.new_page()
    p.insert_text((40, 60), "2.1.4. Land use of the area", fontsize=8)
    p.insert_text((40, 80), "Context words alpha beta", fontsize=8)
    p.insert_text((40, 100), was, fontsize=8)
    pdf.save(str(tmp_path / "_orig" / "Том 6.1.pdf"))
    pdf.close()
    _project(tmp_path, monkeypatch, "P5", [_ans("7", was, shall, remark="Specify land category of the route section",
                                                edit_location="Том 6.1, п. 1, п. 2.1.4 (стр. 16)")])
    outs, failed = DW.write_corrected_volumes("P5", [str(src)])
    rep = DW.last_report("P5")
    row = rep["volumes"][0]["rows"][0]
    assert row["status"] == "✓ заменено", row["status"]
    assert sorted(x["label"] for x in row["places"]) == ["п. 1", "п. 2.1.4"]
    pr = rep["volumes"][0]["pdf"]["rows"][0]
    assert pr["pages"] == [1, 2] and pr["places"] == [{"label": "п. 1", "page": 1}, {"label": "п. 2.1.4", "page": 2}]
    d2 = fitz.open(str(DW.project_paths("P5")["out"] / "Том 6.1_ПРАВКИ.pdf"))
    n = {pg.number: a.info.get("content", "") for pg in d2 for a in pg.annots() if a.type[1] == "Text"}
    toc = [t[1] for t in d2.get_toc()]
    d2.close()
    assert "ЭТО МЕСТО: п. 1, стр. 1" in n[0] and "ЭТО МЕСТО: п. 2.1.4, стр. 2" in n[1]
    assert any("(1/2, п. 1)" in t for t in toc) and any("(2/2, п. 2.1.4)" in t for t in toc)
    # перечень: графа PDF — обе страницы, «Где» — места правки со страницами
    t = Document(str(DW.project_paths("P5")["out"] / "КОРР_финал-проверка.docx")).tables[0]
    cells = t.rows[1].cells
    assert "стр. 1, 2" in cells[6].text
    assert "места правки:" in cells[2].text and "п. 1 (стр. PDF 1)" in cells[2].text and "п. 2.1.4 (стр. PDF 2)" in cells[2].text
    # примечание Word у каждого места — «было: …» этого места
    cm = _comments(outs[0])
    assert len(cm) == 2 and all(c.splitlines()[0] == "изм. по замечанию №7" for c in cm)
    assert all(c.splitlines()[1].startswith("было: Land category of the route is settlement land") for c in cm)


def test_p5_manual_record_always_has_stalo_label(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc(["1. Общие сведения", LONG, LONG, LONG]).save(str(src))
    _project(tmp_path, monkeypatch, "P5S", [
        _ans("3", "", "Дополнительно предусмотрен контроль за состоянием почв.", edit_location="Том 6.1, п. 9.9"),
        _ans("4", "", "Высота источника ____ м.", calc_task="Рассчитать высоту источника выбросов")])
    outs, failed = DW.write_corrected_volumes("P5S", [str(src)])
    recs = [t for t in _paras(DW.project_paths("P5S")["out"] / "Том 6.1_РУЧНЫЕ_ПРАВКИ.docx") if t.startswith("№")]
    assert len(recs) == 2 and all("СТАЛО: " in t for t in recs), recs
    assert "СТАЛО: Дополнительно предусмотрен контроль" in recs[0]


def test_p5_candidate_reason_always_filled(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    plan, _ = DW.plan_corrections(_doc_topic(), [
        _ans("1", _W1, _S1, answer_overclaims=True, missing_data="ППиМТ"),
        _ans("2", "", "Расчёт выполнен.", calc_task="Пересчитать"),
        _ans("3", "Совсем другой текст, которого в томе нет и не было никогда в этом разделе.",
             "Новый текст правки для этого места тома без цифр."),
    ])
    by = {e["number"]: e for e in plan}
    assert all(e["mode"] == "manual" and not e.get("candidate") and e.get("candidate_blocked") for e in plan)
    assert "ПРАВКА НЕ ЗАВЕРШЕНА" in by["1"]["candidate_blocked"]
    assert by["3"]["candidate_blocked"].startswith("похожего места в томе нет")
    # интерфейс сам пишет «кнопка «Принять место» не предлагается — …»: в причине это не повторяется
    assert not any("не предлагается" in e["candidate_blocked"] for e in plan)


def test_p5_geology_department_and_volume_place_number():
    from pmoos.output import docx_writer as DW
    assert DW._novel_entities("Скважина вскрыла отложения верхнего отдела девонской системы.", "") == []
    assert DW._novel_entities("Пески нижнего отдела четвертичной системы и юрского яруса.", "") == []
    assert DW._novel_entities("Согласовано с отделом дорожного мониторинга.", "") == ["отделом дорожного мониторинга"]
    assert DW._novel_entities("Данные отдела информационных систем.", "") == ["отдела информационных систем"]
    vol = "Открытая площад-\nка с тв. Основани-\nем на площадке\nведения работ\nМВНО №\n10\n20,0\nСтационарная емкость"
    s = "Основанием на площадке ведения работ МВНО № 10 20,0 Стационарная открытая емкость."
    assert DW._novel_entities(s, "", None, volume_tokens=DW._tok_norm(vol), volume_text=vol) == []
    # номер полигона, которого в томе нет, — по-прежнему выдумка
    assert DW._novel_entities("Отходы вывозятся на полигон ТБО № 12.", "", None, volume_tokens=DW._tok_norm(vol),
                              volume_text=vol) == ["№ 12"]


def test_p5_stamp_line_regex_is_linear():
    from pmoos.output import docx_writer as DW
    for t in (".", ". . .", " . .", "стр. 81", "Лист", "Изм. Кол.уч. Лист № док. Подп. Дата"):
        assert DW._stamp_line(t), t
    assert not DW._stamp_line(". . . текст") and not DW._stamp_line("80")
    t0 = time.time()
    DW._STAMP_LINE_RX.match(". " * 20000 + "x")
    DW._STAMP_LINE_RX.match(" " * 20000 + "x")
    assert time.time() - t0 < 0.5


def test_p5_replacement_takes_window_format_not_hard_tnr12():
    from docx import Document
    from docx.shared import Pt
    from docx.oxml.ns import qn
    from pmoos.output import docx_writer as DW
    was = "Отходы от уборки полосы отвода передаются специализированной организации по договору."
    shall = "Отходы от уборки полосы отвода передаются специализированной организации по договору на вывоз."
    # окно без явного формата (как в томах Опочки) — у нового текста тоже нет шрифта и размера
    d = _doc(["5.1. Отходы", LONG, was, LONG, LONG])
    plan, ix = DW.plan_corrections(d, [_ans("1", was, shall, remark="Уточнить передачу отходов от уборки полосы отвода")])
    DW._apply_plan(d, plan, ix)
    p = next(p for p in d.paragraphs if "на вывоз" in p.text)
    rpr = p.runs[0]._r.rPr
    assert rpr is not None and rpr.find(qn("w:rFonts")) is None and rpr.find(qn("w:sz")) is None
    assert rpr.find(qn("w:highlight")) is not None
    # окно с явным форматом — новый текст в нём же (Arial 13), а не Times New Roman 12
    d = Document()
    for t in ("5.1. Отходы", LONG):
        d.add_paragraph(t)
    r = d.add_paragraph().add_run(was)
    r.font.name = "Arial"
    r.font.size = Pt(13)
    for _ in range(2):
        d.add_paragraph(LONG)
    plan, ix = DW.plan_corrections(d, [_ans("1", was, shall, remark="Уточнить передачу отходов от уборки полосы отвода")])
    DW._apply_plan(d, plan, ix)
    run = next(p for p in d.paragraphs if "на вывоз" in p.text).runs[0]
    assert run.font.name == "Arial" and run.font.size == Pt(13)


# ───────────── проверка доработки X (находки проверяющего) ─────────────
def test_fix_claim_negation_only_in_own_clause():
    """Отрицание гасит заявление только в своей части фразы: «Расчёт не выполнен, но таблица пересчитана» — заявление
    «таблица пересчитана» (раньше «не» перед «выполнен» гасило всю фразу до запятой и дальше)."""
    from pmoos.output import docx_writer as DW
    for calc in (True, False):
        assert DW.claim_in_text("Расчёт не выполнен, но таблица пересчитана", calc=calc) == "таблица пересчитана"
    assert DW.claim_in_text("Значения ПДК не уточнены, а таблица 7.5 пересчитана.") == "таблица 7.5 пересчитана"
    assert DW.claim_in_text("Расчёт не выполнен; данные обновлены.") == "данные обновлены"
    assert DW.claim_in_text("Таблица 7.5 не пересчитана, расчёт рассеивания не выполнен.", calc=True) == ""
    assert DW.claim_in_text("Таблица 7.5 будет пересчитана.") == ""
    # задуманное (Т8, проверка F1/R1): без ссылки на сам раздел/том/ПМООС это обычные фразы тома, не заявления
    for t in ("Выбросы учтены.", "Учтены выбросы от котельной.", "Данные внесены в таблицу 3."):
        assert DW.claim_in_text(t) == "", t
    assert DW.claim_in_text("В разделе ПМООС учтены выбросы от котельной.")


def test_fix_claim_sentence_of_the_volume_itself_is_not_a_claim(monkeypatch):
    """«Значения уточнены…» дословно из «было» — текст самого тома, а не заявление программы: правка не уходит вручную
    с причиной «заявление о сделанном»; новое заявление рядом по-прежнему ловится."""
    from pmoos.output import docx_writer as DW
    vol = "Значения фоновых концентраций уточнены по данным многолетних наблюдений на ближайшем посту."
    assert DW.claim_in_text(vol, source=vol) == "" and DW.claim_in_text(vol) != ""
    assert DW.claim_in_text(vol + " В разделе ПМООС внесены изменения.", source=vol).startswith("В разделе ПМООС")
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    was = vol + " Фоновые концентрации приведены по справке."
    shall = vol + " Фоновые концентрации приведены по справке Псковского ЦГМС."
    d = _doc(["2.1. Атмосферный воздух", LONG, was, LONG, LONG])
    plan, _ix = DW.plan_corrections(d, [_ans("1", was, shall, remark="Указать источник фоновых концентраций")])
    assert plan[0]["mode"] == "replace" and "заявлен" not in plan[0].get("hint", ""), plan[0].get("hint")


def test_fix_same_text_respects_negation_and_comparison(monkeypatch):
    """Тот же текст при сходстве ≥ 0,97 и тех же числах — но не при другом «не» или «более/менее»: такое место не
    заменяется «стало» первого места (в перечне — «похожий текст, сверьте»), а «стало» с одним новым «не» — не
    «менять нечего»."""
    from pmoos.output import docx_writer as DW
    a = ("Категория земель участка размещения трассы площадью 12,5 га — земли населённых пунктов, изъятие "
         "сельскохозяйственных угодий требуется.")
    neg = a.replace("угодий требуется", "угодий не требуется")
    assert not DW._same_text(a, neg) and DW._same_text(a, a + " ")
    assert not DW._same_text("Расстояние до жилой застройки не менее 50 м от границы площадки строительных работ.",
                             "Расстояние до жилой застройки не более 50 м от границы площадки строительных работ.")
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    d = _doc(["1. Общие сведения", P1, REL, REL, REL, "2.1.4. Земельные ресурсы",
              P1.replace("земли населённых", "не земли населённых"), REL, REL, REL])
    plan, ix = DW.plan_corrections(d, [_ans("1", P1, SH)])
    e = plan[0]
    assert e["mode"] == "replace" and not e.get("extra"), "абзац с лишним «не» — не та же фраза"
    assert [x["section"] for x in e["similar_places"]] == ["п. 2.1.4"]
    # «стало» = «было» + «не» — это правка, а не «менять нечего»
    d2 = _doc(["2.1. Почвы", LONG, a, LONG, LONG])
    plan2, _ = DW.plan_corrections(d2, [_ans("1", a, neg)])
    assert plan2[0]["mode"] != "skip", plan2[0].get("hint")
