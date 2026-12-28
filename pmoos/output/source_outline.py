"""Штатные закладки проверенных байтов PDF. Только локальные номера страниц."""
from __future__ import annotations

from contextlib import closing
import re

_MAX_NODES = 4096
_MAX_TITLE_BYTES = 4096
_MAX_ROWS = 1500
_MAX_CHARS = 180000
_PARTIAL = "Показана часть закладок. Для перехода можно указать страницу PDF."
_UNAVAILABLE = "Закладки прочитать не удалось. Укажите страницу PDF."
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


def _title(node, api):
    size = api.FPDFBookmark_GetTitle(node, None, 0)
    if size > _MAX_TITLE_BYTES:
        raise ValueError("Слишком длинное название закладки.")
    return " ".join(_CONTROLS.sub(" ", node.get_title()).split())


def _local(node, api, pages):
    action = api.FPDFBookmark_GetAction(node)
    # GetDest может вернуть правдоподобный адрес и для GoToR с таким же
    # именованным назначением в текущем файле. Сначала проверяем действие.
    if action and api.FPDFAction_GetType(action) != api.PDFACTION_GOTO:
        return None
    dest = node.get_dest()
    number = dest.get_index() if dest else None
    if type(number) is int and 0 <= number < pages:
        return number + 1
    return None


def _raw_nodes(raw):
    """Тот же порядок, что у PDFium, с сохранением уровня пустых групп."""
    seen = set()

    def entries(ref, level):
        kind, value = ref
        while kind == "xref":
            xref = int(value.split()[0])
            if xref in seen:
                return
            seen.add(xref)
            yield level, xref
            if level < 14:
                yield from entries(raw.xref_get_key(xref, "First"), level+1)
            kind, value = raw.xref_get_key(xref, "Next")

    yield from entries(raw.xref_get_key(raw.pdf_catalog(), "Outlines/First"), 0)


def _matches(raw, xref, page):
    """Сверяем тип и объект назначения до округления номера библиотекой."""
    from pymupdf import mupdf as pdf

    doc = pdf.pdf_document_from_fz_document(raw)
    item = pdf.pdf_load_object(doc, xref)
    action = pdf.pdf_dict_gets(item, "A")
    dest = pdf.pdf_dict_gets(item, "Dest")
    if not pdf.pdf_is_null(action):
        if not pdf.pdf_is_null(dest) or raw.xref_get_key(xref, "A/S") != ("name", "/GoTo"):
            return False
        dest = pdf.pdf_dict_gets(action, "D")
    if pdf.pdf_is_string(dest):
        dest = pdf.pdf_lookup_name(doc, pdf.pdf_new_name("Dests"), dest)
    elif pdf.pdf_is_name(dest):
        dest = pdf.pdf_lookup_dest(doc, dest)
    if pdf.pdf_is_dict(dest):
        dest = pdf.pdf_dict_gets(dest, "D")
    if not pdf.pdf_is_array(dest) or not pdf.pdf_is_name(pdf.pdf_array_get(dest, 1)):
        return False
    target = pdf.pdf_array_get(dest, 0)
    if pdf.pdf_is_indirect(target):
        return pdf.pdf_to_num(target) == raw.page_xref(page-1)
    return bool(pdf.pdf_is_int(target) and pdf.pdf_to_int(target) == page-1)


def _collect(doc, api, raw):
    refs = _raw_nodes(raw)
    bookmarks, parents = [], {}
    pages, chars, partial = len(doc), 0, False
    for pos, node in enumerate(doc.get_toc(), 1):
        if pos > _MAX_NODES:
            partial = True
            break
        level, xref = next(refs, (-1, None))
        if node.level != level:
            partial = True
            break
        parents = {i: label for i, label in parents.items() if i < level}
        try:
            title = _title(node, api)
            page = _local(node, api, pages)
            if page is not None and not _matches(raw, xref, page):
                partial = True
                page = None
        except (ValueError, TypeError, RuntimeError, OSError):
            partial = True
            continue
        if not title:
            continue
        # Ветка без страницы может быть единственным описанием группы чертежей.
        # Номер родительской страницы не наследуется дочерними узлами.
        parent = " / ".join(list(parents.values())[-3:])[-260:]
        parents[level] = title
        if page is None:
            continue
        chars += len(title) + len(parent)
        if len(bookmarks) >= _MAX_ROWS or chars > _MAX_CHARS:
            partial = True
            break
        bookmarks.append(dict(title=title, page=page, parent=parent))
    return dict(bookmarks=bookmarks, bookmark_status=_PARTIAL if partial else "")


def outline(data, pages):
    """Вызывать внутри блокировки PDFium на той же копии, что и при показе листа."""
    try:
        import pypdfium2 as pdfium
        import pymupdf
        with closing(pdfium.PdfDocument(data)) as doc, pymupdf.open(stream=data, filetype="pdf") as raw:
            if len(doc) == pages == len(raw):
                return _collect(doc, pdfium.raw, raw)
    except Exception:
        # Неисправное дерево закладок не блокирует чтение уже открытого PDF.
        pass
    return dict(bookmarks=[], bookmark_status=_UNAVAILABLE)
