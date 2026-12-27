"""Карточка ООС. Реквизиты для печати вводит и сверяет специалист."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from uuid import uuid4

from ..paths import existing_project_only, is_link_like, project_paths
from ..projects import _projects_lock

BASE = {"name": 450, "customer": 280, "kind": 100, "section": 200,
        "part": 150, "code": 90, "volume": 72}
SHEET = {"designer": 250, "city": 80, "year": 32, "source": 350}
LABELS = dict(name="Наименование объекта", customer="Заказчик", kind="Вид документации",
              section="Раздел", part="Часть", code="Обозначение", volume="Том", designer="Организация на титуле",
              city="Город", year="Год", source="Основание", roles="Должности")
STALE = "Сменился объект, состав документов или карточка оформления. Сверьте данные заново."
DAMAGED = "Карточка титула не прочитана. Проверьте файл section_cover.json в папке объекта."


def empty_pair():
    return dict(designer="", city="", year="", source="", roles=[])


def empty():
    return {**dict.fromkeys(BASE, ""), "pairs": [empty_pair()]}


def _line(value, label, limit):
    if (not isinstance(value, str) or len(value) > limit
            or re.search(r"[\x00-\x09\x0b-\x1f\ud800-\udfff\ufffe\uffff]", value)):
        raise ValueError(f"Поле «{label}» должно содержать текст до {limit} знаков без управляющих символов.")
    return "\n".join(" ".join(s.split()) for s in value.splitlines() if s.strip())


def normalized(data):
    if not isinstance(data, dict) or set(data) != {*BASE, "pairs"}:
        raise ValueError(DAMAGED)
    result = {k: _line(data[k], LABELS[k], limit) for k, limit in BASE.items()}
    pairs = data["pairs"]
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= 2:
        raise ValueError("Можно выбрать один или два комплекта титульных листов.")
    result["pairs"] = []
    for item in pairs:
        if not isinstance(item, dict) or set(item) != {*SHEET, "roles"}:
            raise ValueError(DAMAGED)
        row = {k: _line(item[k], LABELS[k], limit) for k, limit in SHEET.items()}
        roles = item["roles"]
        if not isinstance(roles, list) or len(roles) > 6:
            raise ValueError("В каждом комплекте можно указать до шести должностей.")
        row["roles"] = [_line(v, LABELS["roles"], 90) for v in roles]
        if any(not v or "\n" in v for v in row["roles"]):
            raise ValueError("Пишите каждую должность на своей строке.")
        result["pairs"].append(row)
    return result


def _snapshot(project, *, volume=False):
    from ..pipeline.input_recovery import scope
    from . import section_volume
    root = project_paths(project)["root"]
    path = root / ("section_volume.json" if volume else "section_cover.json")
    location = scope(project)
    stamp = hashlib.sha256(location.encode())
    if volume:
        stamp.update(b":volume")
    for name in ("inventory.json", "index_state.json", "content_sigs.json", "versions.json"):
        f = root / name
        try:
            info = f.lstat()
        except FileNotFoundError:
            continue
        if is_link_like(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(STALE)
        stamp.update(f"{name}:{info.st_size}:{info.st_mtime_ns}:{info.st_ino}".encode())
    # При первом открытии старой базы автоматически создаётся кэш найденных ПК.
    # Учитываем ручные решения, а не время записи кэшей. Сам корпус контролирует
    # _source_signature после первого открытия поиска и повторно при сборке.
    scheme = root / "pk_scheme.json"
    try:
        info = scheme.lstat()
    except FileNotFoundError:
        opts = {}
    else:
        if is_link_like(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(STALE)
        try:
            opts = json.loads(scheme.read_text(encoding="utf-8"))
            if not isinstance(opts, dict):
                raise ValueError
        except (ValueError, RecursionError) as e:
            raise ValueError("Проверьте файл pk_scheme.json с настройками пусковых комплексов.") from e
    stamp.update(json.dumps([opts.get("mode") or "auto", opts.get("manual") or {}], sort_keys=True).encode())
    origin = stamp.hexdigest()
    warning = ""
    form = section_volume.empty() if volume else empty()
    damaged = section_volume.DAMAGED if volume else DAMAGED
    try:
        info = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if (is_link_like(info) or not stat.S_ISREG(info.st_mode) or info.st_size > (262144 if volume else 65536)
                or info.st_nlink != 1):
            raise ValueError(damaged)
        raw = path.read_bytes()
        stamp.update(raw)
        try:
            saved = json.loads(raw.decode("utf-8"))
            if not isinstance(saved, dict) or saved.get("version") != 1:
                raise ValueError(damaged)
            form = (section_volume.normalized if volume else normalized)(saved["form"])
            if saved["project"] != project:
                warning = "Карточка перенесена из другого объекта. Сверьте каждое поле и сохраните заново."
            elif saved["origin"] != origin:
                warning = "После сохранения поменялись база или документы. Сверьте реквизиты и сохраните заново."
        except (KeyError, ValueError, TypeError, RecursionError) as e:
            raise ValueError(damaged) from e
    return path, origin, {"project": project, "revision": stamp.hexdigest(), "form": form, "warning": warning}


def load(project, *, volume=False):
    with existing_project_only():
        return _snapshot(project, volume=volume)[2]


def _match(record, revision):
    if not revision or record["revision"] != revision:
        raise ValueError(STALE)


def save(project, revision, form, *, volume=False):
    from . import section_volume
    form = (section_volume.normalized if volume else normalized)(form)
    with _projects_lock(), existing_project_only():
        path, origin, old = _snapshot(project, volume=volume)
        _match(old, revision)
        data = {"version": 1, "project": project, "origin": origin, "id": uuid4().hex, "form": form}
        temp = path.with_name(f".cover-{uuid4().hex}.tmp")
        try:
            with temp.open("x", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            _match(_snapshot(project, volume=volume)[2], revision)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return _snapshot(project, volume=volume)[2]


def confirmed(project, target, revision, *, volume=False):
    if target != "OOS":
        raise ValueError("Эта карточка предназначена для ООС.")
    result = load(project, volume=volume)
    _match(result, revision)
    if result["warning"]:
        raise ValueError(STALE)
    form = result["form"]
    if volume:
        from .section_volume import validate_rows
        validate_rows(form)
        return form
    if not form["name"] or not form["section"]:
        raise ValueError("Укажите подтверждённое название объекта и раздел для оформления ООС.")
    return form



def _height(value, size, bold, width):
    """Измеряем строки тем же шрифтом, если он установлен. Окончательная проверка в Word."""
    import textwrap
    from PIL import ImageFont
    try:
        font = ImageFont.truetype("timesbd.ttf" if bold else "times.ttf", size*4)
    except OSError:
        return sum(len(textwrap.wrap(s, width=int(width/(size*.63)))) for s in value.splitlines())
    count = 0
    for line in value.splitlines():
        count += 1
        used = 0
        for word in line.split():
            length = font.getlength(word)/4
            if used and used + length > width:
                count += 1
                used = 0
            while length > width:
                count += 1
                length -= width
            used += length + size/4
    return count


def _page(doc, form, pair, page, title):
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
    from docx.oxml import OxmlElement
    from docx.shared import Pt, RGBColor
    from .section_contents import _element
    rows = []
    detailed = bool(form["part"] or form["customer"])
    second = not detailed and page > 2
    large = 16 if detailed else 14

    def row(value, size, top, bold=False, side=False, role=False, note=False):
        if value:
            lines = _height(value, size, bold, 350 if role else 487)
            rows.append((value, size, top, lines, bold, side, role, note))

    # Положение блоков ориентировано на два варианта формы. Дополнительные строки
    # сдвигают следующие блоки, при нехватке места сначала сжимаем интервалы.
    row(pair["designer"], 14, 44, True)
    row("РАБОЧИЙ ЧЕРНОВИК   /   БЕЗ ПОДПИСЕЙ", 9, 94, note=True)
    if form["customer"]:
        row("Заказчик: " + form["customer"], 14, 216 if title else 208, side=True)
    if detailed:
        offset = 22 if title else 0
        row(form["name"], 18, 268 + offset, True)
        row(form["kind"], 18, 378 + offset, True)
        row(form["section"], large, 416 + offset, True)
        row(form["part"], large, 453 + offset)
        row(form["code"], large, 509 + offset, True)
        row(form["volume"], large, 546 + offset, True)
    else:
        offset = 12 if title else 0
        row(form["name"], 14, 158 + offset, True)
        row(form["kind"], 18, 267 + offset, True)
        row(form["section"], large, 347 + offset, True)
        row(form["code"], large, (505 if second else 405) + offset, True)
        row(form["volume"], large, (539 if second else 475) + offset, True)
    if title:
        jobs = pair["roles"]
        for i, job in enumerate(jobs):
            row(job, 16 if detailed else 14 if second else 12,
                (700 if second else 680) + (i-len(jobs)+1)*42, bold=detailed, side=True, role=True)
    row("\n".join(filter(None, (pair["city"], pair["year"]))) or "Год __________", 12,
        (781 if detailed else 777 if title else 733) - (14 if pair["city"] and pair["year"] else 0))
    estimate = sum((size * 1.25) * lines for _, size, _, lines, *_ in rows)
    # Не уменьшать шрифт незаметно. Заблаговременно отказать при явном переполнении.
    if estimate > 700:
        raise ValueError(f"Много текста на листе {page}. Сократите шапку или уберите лишние переносы строк.")
    gaps = []
    y = 44
    for i, (_, size, top, lines, *_) in enumerate(rows):
        gap = max(4 if i else 0, top-y)
        y += gap + lines*size*1.25
        gaps.append(gap)
    ratio = min(1, (754-estimate)/max(1, sum(gaps)))
    sheet = OxmlElement("w:sdt")
    prop = _element("sdtPr")
    prop.append(_element("tag", val=f"STRRAG_Front_{page}"))
    sheet.append(prop)
    content = _element("sdtContent")
    sheet.append(content)
    for i, (text, size, _, _, bold, side, role, note) in enumerate(rows):
        p = doc.add_paragraph()
        content.append(p._p)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT if side else WD_ALIGN_PARAGRAPH.CENTER
        layout = p.paragraph_format
        layout.space_before = Pt(round(gaps[i] * ratio))
        layout.space_after = Pt(0)
        layout.keep_together = True
        layout.keep_with_next = False
        layout.line_spacing = Pt(size*1.25)
        layout.line_spacing_rule = WD_LINE_SPACING.AT_LEAST
        layout.page_break_before = i == 0 and page > 1
        if i in (0, len(rows)-1):
            head = i == 0
            key = page * 2 + int(head) + 100000
            mark = "SRFrontStart" if head else "SRFrontEnd"
            p._p.append(_element("bookmarkStart", id=key, name=f"{mark}{page}"))
        run = p.add_run(text)
        run.font.name = "Times New Roman"
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = RGBColor.from_string("875326" if note else "141414")
        if text == form["name"] and not side:
            run.font.italic = not detailed
            run.font.color.rgb = RGBColor.from_string("3333FF" if detailed else "000099")
        if i in (0, len(rows)-1):
            p._p.append(_element("bookmarkEnd", id=key))
        if role:
            from docx.enum.text import WD_TAB_ALIGNMENT
            layout.right_indent = Pt(0)
            if second:
                layout.left_indent = Pt(45)
            layout.tab_stops.add_tab_stop(Pt(484), WD_TAB_ALIGNMENT.RIGHT)
            run = p.add_run("\t________________")
            run.font.name = "Times New Roman"
            run.font.size = Pt(10)
    return sheet


def insert(doc, form, *, standalone=False):
    """Обложка и титул — отдельные редактируемые блоки. Содержание и тело не дублируются."""
    from copy import deepcopy
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt
    form = normalized(form)
    front = []
    missing = [LABELS[k] for k in ("kind", "code", "volume") if not form[k]]
    for i, pair in enumerate(form["pairs"], 1):
        for key in ("designer", "year", "roles", "source"):
            if not pair[key]:
                missing.append(f"Комплект {i}. {LABELS[key]}")
        for title in (False, True):
            front.append(_page(doc, form, pair, len(front)+1, title))
    # Собственная секция без номера страницы на обложке. Тело остаётся в исходной
    # секции, поэтому не меняются шрифт, ширина колонок и порядок абзацев.
    section = doc.sections[0]._sectPr
    if not standalone:
        section = deepcopy(section)
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin, section.right_margin = Mm(20), Mm(15)
    section.top_margin, section.bottom_margin = Pt(44), Pt(23)
    for child in list(section):
        if child.tag in {qn("w:headerReference"), qn("w:footerReference")}:
            section.remove(child)
    if not standalone:
        content = front[-1].find(qn("w:sdtContent"))
        content[-1].get_or_add_pPr().append(section)
    for i, sheet in enumerate(front):
        doc.element.body.insert(i, sheet)
    return dict(pages=len(front), missing=missing)



def preview(project, target, revision, *, volume=False):
    """Явная выгрузка только первых листов. К модели и к базе поиска не обращаемся."""
    from io import BytesIO
    from docx import Document
    from .common import set_default_font
    from ..paths import check_directory
    doc = Document()
    set_default_font(doc)
    from . import section_volume
    form = confirmed(project, target, revision, volume=volume)
    report = (section_volume.insert if volume else insert)(doc, form, standalone=True)
    buffer = BytesIO()
    doc.save(buffer)
    binary = buffer.getvalue()
    with _projects_lock(), existing_project_only():
        confirmed(project, target, revision, volume=volume)
        folder = project_paths(project)["out"]
        check_directory(folder)
        folder.mkdir(exist_ok=True)
        prefix = "Содержание_тома" if volume else "Образец_ООС"
        path = folder / f"{prefix}_{revision[:12]}_{uuid4().hex[:8]}.docx"
        with path.open("xb") as f:
            try:
                f.write(binary)
                f.flush()
                os.fsync(f.fileno())
            except OSError:
                f.close()
                path.unlink(missing_ok=True)
                raise
    return dict(report, path=str(path), expected_cover=hashlib.sha256(binary).hexdigest())


def check_preview(project, target, revision, path, digest, *, volume=False):
    from ..paths import check_directory
    with existing_project_only():
        confirmed(project, target, revision, volume=volume)
        folder = project_paths(project)["out"]
        check_directory(folder)
        prefix = "Содержание_тома" if volume else "Образец_ООС"
        if (path.parent == folder and re.fullmatch(rf"{prefix}_{revision[:12]}_[0-9a-f]{{8}}\.docx", path.name)):
            info = path.lstat()
            if (not is_link_like(info) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    and info.st_size < 2000000 and hashlib.sha256(path.read_bytes()).hexdigest() == digest):
                return
    raise ValueError("Файл образца изменился. Создайте новый образец.")
