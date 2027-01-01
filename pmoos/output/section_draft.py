"""Создание КАРКАСА раздела из БАЗЫ проекта (ТЗ 27.07, п. «ВЫГРУЗКА»).

«Создание по БАЗЕ проекта с довнесением/редактированием необходимых
дополнительных данных». Генерируется рабочий каркас docx:
- структура глав по составу раздела (ПМООС / ИЭИ / ОВОС);
- таблица показателей ИЗ БАЗЫ (реестр ДАННЫХ) с источником каждого значения;
- результаты УПРЗА, если импортированы;
- принятые правки из ОТВЕТОВ, разложенные по главам;
- места, где данных нет, помечены «◈ ВНЕСТИ:» — довнесение по ТЗ.

Это НЕ готовый том: текст глав пишет инженер. Каркас снимает рутину —
структуру, цифры с провенансом и перечень недостающего.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..paths import project_paths

# главы каркаса по целевым разделам
CHAPTERS: dict[str, list[str]] = {
    # структура ООС — по ЭТАЛОНУ пользователя (принятый «Раздел ПД №8
    # АК-01-25-ООС», 337 стр., OneDrive\Формы\Разработка\ООС)
    "OOS": [
        "Введение",
        "Характеристика природных условий района (местоположение, климат, "
        "геология, почвы, современное состояние ОС, растительный и животный "
        "мир, водные ресурсы, ООПТ и зоны с особыми условиями)",
        "Проектные решения",
        "Охрана земельных ресурсов (оценка воздействия и мероприятия)",
        "Охрана атмосферного воздуха (оценка на периоды строительства и "
        "эксплуатации, мероприятия, предложения по нормативам ПДВ)",
        "Разработка мероприятий по охране и рациональному использованию "
        "водных ресурсов",
        "Охрана растительного и животного мира",
        "Акустическое воздействие объекта на прилегающую территорию "
        "(строительство и эксплуатация)",
        "Разработка мероприятий по сбору, использованию, обезвреживанию, "
        "транспортировке и размещению отходов (строительство и эксплуатация)",
        "Перечень затрат на реализацию природоохранных мероприятий и "
        "компенсационных выплат",
        "Программа производственного экологического контроля (мониторинга)",
    ],
    # структура ИЭИ — по ЭТАЛОНУ пользователя (принятый «Отчет ИЭИ Архангельск»,
    # OneDrive\Формы\Разработка\ИЭИ), а не по общим представлениям
    "IEI": [
        "Введение (цели и задачи, сведения об объекте, состав и объёмы работ)",
        "Анализ фондовых данных и статистических материалов по оценке состояния окружающей среды",
        "Оценка современного экологического состояния участка изысканий, методика работ",
        "Результаты обследования территории участка изысканий",
        "Социально-экономические и медико-демографические условия района изысканий",
        "Предварительный прогноз неблагоприятного воздействия на окружающую среду",
        "Рекомендации и предложения по предотвращению и снижению воздействия",
        "Предложения по организации экологического мониторинга",
    ],
    # структура ОЦЕНКИ — по ЭТАЛОНУ пользователя («Оценка п. Пересыпь»,
    # ФГБУ «Главрыбвод»): это оценка воздействия на ВОДНЫЕ БИОРЕСУРСЫ
    "OCENKA": [
        "Краткая характеристика планируемой деятельности",
        "Материал и методика",
        "Гидробиологическая характеристика водного объекта",
        "Оценка воздействия и определение размера вреда водным биологическим ресурсам",
        "Мероприятия по предотвращению негативного воздействия на водные биоресурсы",
        "Список использованных источников",
    ],
}

# показатель реестра → индекс главы ООС в CHAPTERS["OOS"], 0-based:
# 2=Проектные решения, 3=Земельные, 4=Воздух, 5=Вода, 7=Акустика, 8=Отходы.
# При правке структуры эталона проверьте индексы — их стережёт тест
# test_section_draft (сверяет emission_year с позицией главы воздуха).
_IND_CHAPTER_OOS = {
    "length_route": 2, "duration": 2, "workers": 2,
    "area_build": 3, "area_plot": 3,
    "emission_year": 4, "emission_sec": 4, "sources_count": 4, "szz": 4,
    "water_use": 5, "water_drain": 5,
    "noise": 7,
    "waste_year": 8,
}


def _pdk_text(value):
    formatted = f"{value:.2f}"
    return formatted if float(formatted) == value else str(value)


def build_section_draft(project: str, target: str = "OOS",
                        *, out_path: str | Path | None = None) -> Path:
    from docx import Document
    from docx.shared import Pt, RGBColor
    from ..data import registry as R
    from ..ingest.sections import target_name
    from ..output.common import add_heading, add_title, set_default_font
    from ..output.uprza_import import load_uprza_results, result_status
    from ..output.uprza_delivery import previous
    from ..pipeline.block1_answers import load_answers

    from ..file_revision import file_revision
    from ..paths import check_directory, is_link_like

    out = Path(out_path) if out_path else (
        project_paths(project)["out"]
        / f"КАРКАС_{target}_{project}.docx".replace("/", "_"))

    def destination():
        check_directory(out.parent)
        try:
            info = out.lstat()
        except FileNotFoundError:
            return None
        if is_link_like(info) or not out.is_file():
            raise ValueError("Проверьте путь для сохранения каркаса.")
        return file_revision(out)

    def snapshot():
        reg = R.load_registry(project, strict=True)
        indicators = R.duration.for_documents(reg.get("indicators") or {})
        results = load_uprza_results(project) if target == "OOS" else None
        if results and results.get("rows"):
            state, message = result_status(project, results, previous(project))
            results = dict(results, status=state, notice=message)
        rows = (load_answers(project) or {}).get("answers", [])
        return indicators, results, rows

    original = destination()
    inds, uprza, answers = snapshot()
    accepted = [a for a in answers if a.get("status") in ("accepted", "edited")]
    chapters = CHAPTERS.get(target) or CHAPTERS["OOS"]

    doc = Document()
    set_default_font(doc)
    add_title(doc, f"{target_name(target)} — КАРКАС раздела (проект: {project})")
    p = doc.add_paragraph(
        "Черновик сформирован из базы проекта STR.RAG: показатели с указанием "
        "источника, результаты УПРЗА, принятые правки по замечаниям. Места, "
        "требующие довнесения данных, помечены «◈ ВНЕСТИ:».")
    p.runs[0].font.size = Pt(9)
    p.runs[0].font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    # ── сводная таблица показателей из базы ──
    add_heading(doc, "Основные показатели (из базы проекта)", level=1)
    tbl = doc.add_table(rows=1, cols=4)
    tbl.style = "Table Grid"
    for i, h in enumerate(("Показатель", "Значение", "Ед.", "Источник")):
        tbl.rows[0].cells[i].text = h
    missing: list[str] = []
    for m in R.INDICATORS:
        rec = inds.get(m["key"], {})
        val = str(rec.get("value", "") or "").strip()
        if not val:
            missing.append(m["label"])
            continue
        prov = rec.get("provenance") or {}
        row = tbl.add_row().cells
        row[0].text = m["label"]
        row[1].text = val
        row[2].text = rec.get("unit", m["unit"])
        row[3].text = f"{prov.get('file', '')} {prov.get('loc', '')}".strip() or "—"
    if missing:
        pm = doc.add_paragraph("◈ ВНЕСТИ: нет значений — " + "; ".join(missing))
        pm.runs[0].font.color.rgb = RGBColor(0xB0, 0x30, 0x00)

    # ── результаты УПРЗА ──
    if target == "OOS" and uprza and uprza.get("status") == "stale":
        doc.add_paragraph("◈ ВНЕСТИ: актуальные результаты УПРЗА. " + uprza["notice"])
    elif target == "OOS" and uprza and uprza.get("rows"):
        add_heading(doc, "Результаты расчёта рассеивания (импорт из УПРЗА)", level=1)
        doc.add_paragraph(uprza["notice"])
        t2 = doc.add_table(rows=1, cols=3)
        t2.style = "Table Grid"
        for i, h in enumerate(("Код ЗВ", "Вещество", "Макс. концентрация, доли ПДК")):
            t2.rows[0].cells[i].text = h
        for r in uprza["rows"]:                 # v0.63: все вещества (раньше таблица молча обрывалась на 30-м)
            row = t2.add_row().cells
            row[0].text = r["code"]
            row[1].text = r["name"] or "—"
            row[2].text = str(r["max_pdk"])
        if uprza.get("exceedances"):
            pe = doc.add_paragraph(
                "◈ ВНЕСТИ: обоснование по превышениям (>1 ПДК): " + ", ".join(
                    f"{r['code']} — {_pdk_text(r['max_pdk'])} ПДК"
                    for r in uprza["exceedances"]))   # v0.63: все превышения (раньше — первые 10 без пометки)
            pe.runs[0].font.color.rgb = RGBColor(0xB0, 0x30, 0x00)

    # ── привязка правок к главам: каждая правка попадает РОВНО в одну главу
    # с максимальным пересечением слов; общие слова («мероприятия», «охране»)
    # не считаются — иначе одна правка дублировалась во все главы (ревью)
    _stop = {"мероприятия", "мероприятий", "охране", "охраны", "оценке",
             "оценки", "использованию", "снижению", "предложения", "описание"}

    def _chapter_for(a: dict) -> int | None:
        loc = ((a.get("edit_location") or "") + " " + (a.get("remark") or "")).lower()
        best_ci, best_score = None, 0
        for ci, title in enumerate(chapters, start=1):
            words = [w for w in re.findall(r"[а-яё]{6,}", title.lower())
                     if w not in _stop]
            score = sum(1 for w in words if w[:6] in loc)
            if score > best_score:
                best_ci, best_score = ci, score
        return best_ci

    by_chapter: dict[int, list[dict]] = {}
    unassigned: list[dict] = []
    from ..pipeline.legacy_destination import conflict, effective
    from .answers_table import volume_parts
    from .text_signs import findings, replacement_reason
    from .quote_location import reason as quote_reason, reviewer
    from ..pipeline.calc_tasks import problem as task_problem
    check_page = reviewer(project)
    unresolved = []
    signs = []
    for a in accepted:
        if a.get("no_change") or not (a.get("edit_shall") or a.get("correction")
                                      or a.get("volume_edits") or a.get("destination_choice")):
            continue
        if reason := conflict(a) or quote_reason(a, review=check_page) or task_problem(a):
            unresolved.append((a.get("number"), reason))
            continue
        if problems := findings(a):
            signs.append((a.get("number"), problems[0]["reason"]))
            continue
        # У старых карточек нет destination_choice. В каркас идут те же
        # собственные тексты по томам, что в ведомость и исправленную книгу.
        if a.get("destination_choice") or a.get("volume_edits"):
            for part in volume_parts(a):
                scoped = dict(a, edit_location=part["location"], edit_shall=part["shall"],
                              target_volumes=part["volumes"], _draft_volumes=part["volumes"])
                ci = _chapter_for(scoped)
                (by_chapter.setdefault(ci, []) if ci else unassigned).append(scoped)
            continue
        if not a.get("edit_shall"):
            if "edit_shall" in (a.get("expert_fields") or []):
                continue
            if reason := replacement_reason(a, "", str(a.get("correction") or "")):
                signs.append((a.get("number"), reason))
                continue
        ci = _chapter_for(a)
        (by_chapter.setdefault(ci, []) if ci else unassigned).append(a)

    for ci, title in enumerate(chapters, start=1):
        add_heading(doc, f"{ci}. {title}", level=1)
        # показатели, «прописанные» в главу (для ПМООС)
        if target == "OOS":
            for key, ch in _IND_CHAPTER_OOS.items():
                if ch == ci - 1 and str((inds.get(key) or {}).get("value", "")).strip():
                    rec = inds[key]
                    doc.add_paragraph(
                        f"{R._BY_KEY[key]['label']}: {rec['value']} "
                        f"{rec.get('unit', '')} "
                        f"(источник: {(rec.get('provenance') or {}).get('file', '—')}).")
        for a in by_chapter.get(ci, []):
            tokens = a["_draft_volumes"] if "_draft_volumes" in a else effective(a)
            address = ("[том " + ", ".join(tokens) + "] ") if tokens else ""
            pa = doc.add_paragraph(
                f"[по замечанию №{a.get('number')}] "
                f"{address}{a.get('edit_shall') or a.get('correction')}")
            pa.runs[0].font.size = Pt(10)
        doc.add_paragraph("◈ ВНЕСТИ: текст главы (пишет инженер).")

    if unassigned:
        add_heading(doc, "Правки, не отнесённые к главам (разложить вручную)", level=1)
        for a in unassigned:
            tokens = a.get("_draft_volumes") or []
            address = ("[том " + ", ".join(tokens) + "] ") if tokens else ""
            pa = doc.add_paragraph(
                f"[№{a.get('number')}] {address}{a.get('edit_shall') or a.get('correction')}")
            pa.runs[0].font.size = Pt(10)

    if signs:
        add_heading(doc, "Сверить знаки до переноса правки", level=1)
        for number, reason in signs:
            doc.add_paragraph(f"[по замечанию №{number}] Требуется {reason}. Правка осталась в карточке.")
    if unresolved:
        add_heading(doc, "Уточнить адрес до переноса правки", level=1)
        for number, reason in unresolved:
            doc.add_paragraph(f"[по замечанию №{number}] Требуется {reason}. "
                              "Текст сохранён в карточке и в раздел не перенесён.")
    # Не открывать прежний файл на запись. В Word мог остаться ручной
    # текст, а пока собирались главы, специалист мог сменить выбор.
    from tempfile import NamedTemporaryFile
    from zipfile import ZipFile
    from ..core.filelock import file_lock
    out.parent.mkdir(parents=True, exist_ok=True)
    check_directory(out.parent)
    with NamedTemporaryFile(dir=out.parent, suffix=".tmp.docx", delete=False) as handle:
        temp = Path(handle.name)
    try:
        doc.save(str(temp))
        with ZipFile(temp) as package:
            names = package.namelist()
            if "word/document.xml" not in names or len(set(names)) != len(names) or package.testzip():
                raise ValueError("Не удалось проверить новый каркас. Повторите сохранение.")
            # Контрольная сумма ZIP не гарантирует, что Word прочитает разметку.
            from xml.etree import ElementTree
            try:
                for name in names:
                    if name.endswith((".xml", ".rels")):
                        with package.open(name) as part:
                            ElementTree.parse(part)
                reopened = Document(str(temp))
                if len(reopened.tables) != len(doc.tables) or len(reopened.paragraphs) != len(doc.paragraphs):
                    raise ValueError("Изменился состав каркаса.")
            except Exception as exc:
                raise ValueError("Новый каркас не читается. Прежний файл сохранён. Повторите выгрузку.") from exc
        lock = project_paths(project)["root"] / "section_draft.lock"
        with file_lock(lock, timeout=5, what="сохранение каркаса"):
            if snapshot() != (inds, uprza, answers):
                raise ValueError("За время подготовки каркаса изменились показатели, расчёты или ответы. "
                                 "Проверьте данные и повторите выгрузку.")
            if destination() != original:
                raise ValueError("Файл каркаса изменился. Проверьте уже сохранённую версию.")
            temp.replace(out)
    finally:
        temp.unlink(missing_ok=True)
    return out
