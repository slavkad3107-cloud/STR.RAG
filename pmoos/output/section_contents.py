"""Оглавление нового черновика. Word нужен только для измерения страниц."""
from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import tempfile

from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor


def _element(tag, **attrs):
    node = OxmlElement("w:" + tag)
    for key, value in attrs.items():
        node.set(qn("w:" + key), str(value))
    return node


def _text(value):
    node = _element("t")
    node.text = value
    return node


def _field(parent, code, initial):
    fld = _element("fldSimple", instr=code)
    run = _element("r")
    result = _text(initial)
    run.append(result)
    fld.append(run)
    parent.append(fld)
    return result


def _token(p, kind):
    p.add_run()._r.append(_element("fldChar", fldCharType=kind))


def _entry_style(doc, level):
    name = f"TOC {level}"
    style = doc.styles[name] if name in doc.styles else doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH, builtin=True)
    # Word применяет при F9 именно встроенный «toc N». Одноимённый пользовательский
    # стиль получает суффикс, и при обновлении оглавление меняет объём.
    style.element.find(qn("w:name")).set(qn("w:val"), name.lower())
    style.base_style = doc.styles["Normal"]
    style.font.name = "Arial"
    style.font.size = Pt(11 if level == 1 else 10)
    style.font.bold = level == 1
    style.font.color.rgb = RGBColor.from_string("18374C")
    f = style.paragraph_format
    f.left_indent = Mm((level - 1) * 5)
    f.space_after = Pt(2)
    f.space_before = Pt(4 if level == 1 else 0)
    f.keep_together = True
    f.keep_with_next = False
    f.line_spacing = 1.05
    sec = doc.sections[-1]
    width = sec.page_width - sec.left_margin - sec.right_margin
    f.right_indent = Mm(9)
    f.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    return style


def service_heading(doc, title):
    """Служебные сведения черновика не относятся к структуре проектного раздела."""
    p = doc.add_paragraph()
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before = Pt(12)
    run = p.add_run(title)
    run.font.size = Pt(13)
    run.bold = True
    return p


def placeholder(doc):
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    foot = sec.footer.paragraphs[0]
    foot.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _field(foot._p, "PAGE", "")
    return service_heading(doc, "Содержание")


def _contents(doc, position):
    """Многострочное поле TOC с кешем внутри отдельного блока, без дублирования тела."""
    heads = [(p, int(p.style.name[-1])) for p in doc.paragraphs
             if p.style.name in {"Heading 1", "Heading 2", "Heading 3", "Heading 4"} and p.text.strip()]
    if not heads:
        position.text = "Нет заголовков для содержания"
        return []
    heads[0][0].paragraph_format.page_break_before = True
    styles = {i: _entry_style(doc, i) for i in range(1, 5)}
    block = _element("sdt")
    props = _element("sdtPr")
    props.append(_element("tag", val="STRRAG_Contents"))
    block.append(props)
    body = _element("sdtContent")
    block.append(body)
    position._p.addnext(block)
    values = []
    for index, (heading, level) in enumerate(heads, 1):
        anchor = f"SRHeading{index}"
        tag = _element("bookmarkStart", id=index, name=anchor)
        heading._p.get_or_add_pPr().addnext(tag)
        heading._p.append(_element("bookmarkEnd", id=index))
        p = doc.add_paragraph(style=styles[level])
        body.append(p._p)
        if index == 1:
            _token(p, "begin")
            field = _element("instrText")
            field.set(qn("xml:space"), "preserve")
            field.text = ' TOC \\o "1-4" \\h \\z '
            p.add_run()._r.append(field)
            _token(p, "separate")
        link = _element("hyperlink", anchor=anchor, history=1)
        p._p.append(link)
        run = _element("r")
        run.append(_text(" ".join(heading.text.split())))
        run.append(_element("tab"))
        link.append(run)
        values.append(_field(link, f"PAGEREF {anchor} \\h", "→"))
        if index == len(heads):
            _token(p, "end")
    return values


# Программа передаёт только собственный новый DOCX без макросов и внешних полей.
# Отдельный сеанс читает номера физических страниц и ничего не сохраняет.
_WORD = r"""
$ErrorActionPreference = 'Stop'
$app = $null
$doc = $null
try {
    $app = New-Object -ComObject Word.Application
    if ($app.Visible -or $app.Documents.Count) { $app = $null; throw 'Busy' }
    $app.AutomationSecurity = 3
    $app.DisplayAlerts = 0
    $doc = $app.Documents.Open($env:STRRAG_LAYOUT_SOURCE, $false, $true, $false)
    if ($doc.TablesOfContents.Count -ne 1) { throw 'TOC' }
    $doc.Repaginate()
    $pages = @($doc.ComputeStatistics(2))
    for ($i=1; $i -le 4; $i++) {
        if (!$doc.Bookmarks.Exists("SRFrontStart$i")) { break }
        $begin = $doc.Bookmarks.Item("SRFrontStart$i").Range
        $end = $doc.Bookmarks.Item("SRFrontEnd$i").Range
        if ($begin.Information(3) -ne $i -or $end.Information(3) -ne $i) {
            Write-Output "overflow $i"
            return
        }
    }
    $front = $i - 1
    for ($j=1; $j -le 60; $j++) {
        if (!$doc.Bookmarks.Exists("SRVolumeStart$j")) { break }
        $begin = $doc.Bookmarks.Item("SRVolumeStart$j").Range
        $end = $doc.Bookmarks.Item("SRVolumeEnd$j").Range
        if ($begin.Information(3) -ne ($front+$j) -or $end.Information(3) -ne ($front+$j)) {
            Write-Output "volume $j"
            return
        }
    }
    for ($i=1; $i -le [int]$env:STRRAG_LAYOUT_COUNT; $i++) {
        $range = $doc.Bookmarks.Item("SRHeading$i").Range
        $range.Collapse(1)
        $pages += [int]$range.Information(3)
    }
    Write-Output ($pages -join ',')
} finally {
    $discard = 0
    try {
        if ($doc) { $doc.Close([ref]$discard) }
    } finally {
        if ($app) { $app.Quit([ref]$discard) }
    }
}
"""


def _measure(data, count):
    if os.name != "nt":
        raise OSError("Для расчёта страниц требуется Microsoft Word для Windows.")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with tempfile.TemporaryDirectory(prefix="STRRAG-layout-") as work:
        source = Path(work) / "draft.docx"
        source.write_bytes(data)
        proc = subprocess.run(
            [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _WORD],
            env=dict(os.environ, STRRAG_LAYOUT_SOURCE=str(source), STRRAG_LAYOUT_COUNT=str(count)),
            stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=100,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if proc.stdout.strip().startswith(b"volume "):
            number = int(proc.stdout.strip().split()[-1])
            raise RuntimeError(f"Данные на листе {number} содержания тома вышли за границы. "
                               "Проверьте длину строк и реквизиты листа.")
        if proc.stdout.strip().startswith(b"overflow "):
            number = int(proc.stdout.strip().split()[-1])
            raise RuntimeError(f"Реквизиты не поместились на титульном листе {number}. "
                               "Уберите лишние переносы строк и повторите формирование.")
        return tuple(int(x) for x in proc.stdout.strip().split(b","))


def _save(doc):
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def render(doc, position, paginate):
    """Фиксируем номера только при совпадении нового Word с повторным измерением."""
    values = _contents(doc, position)
    info = {"entries": len(values), "pages": None, "status": "links"}
    base = _save(doc)
    if not paginate or not values:
        return base, info
    try:
        binary = base
        previous = None
        for _ in range(3):
            current = _measure(binary, len(values))
            pages, *numbers = current
            if (len(numbers) != len(values) or numbers != sorted(numbers)
                    or numbers[0] < 2 or numbers[-1] > pages):
                raise ValueError("Не все позиции оглавления подтверждены.")
            if previous == current:
                info.update(pages=pages, status="word")
                return binary, info
            for field, page in zip(values, numbers):
                field.text = str(page)
            previous = current
            binary = _save(doc)
        info["status"] = "unstable"
    except (OSError, KeyError, ValueError, UnicodeError, subprocess.SubprocessError) as exc:
        # Полный путь, параметры процесса и чужой текст ошибок в журнал не передаём.
        print(f"[gen] Word не подтвердил номера страниц ({type(exc).__name__}). Оставлены переходы.", flush=True)
        info["status"] = "unavailable"
    return base, info
