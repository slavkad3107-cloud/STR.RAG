"""Происхождение рабочей копии PDF хранится в самом DOCX, независимо от имени файла."""
from __future__ import annotations

import hashlib
import re
import shutil
from copy import copy
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from lxml import etree

from .docx_compare import _W, _xml

_NAME = "STRRAG_PdfCopy"
_PREFIX = _NAME + "_"
_SHORT = 24  # вместе с префиксом до 40 знаков имени закладки Word
_MAIN = "word/document.xml"
_SETTINGS = "word/settings.xml"
_DAMAGED = "Нарушена метка рабочей копии PDF. Загрузите исходный PDF заново."
_MISMATCH = "Рабочая копия Word создана из другого PDF. Загрузите нужную редакцию PDF заново."


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise ValueError("Не удалось прочитать исходный PDF для проверки рабочей копии.") from exc
    return digest.hexdigest()


def _parts(book):
    names = book.namelist()
    if names.count(_MAIN) != 1 or names.count(_SETTINGS) > 1:
        raise ValueError(_DAMAGED)
    settings = _xml(book, _SETTINGS, 16 << 20) if _SETTINGS in names else None
    return _xml(book, _MAIN, 256 << 20), settings


def _markers(root, settings):
    variables = [node for node in settings.iter(_W+"docVar")
                 if node.get(_W+"name", "").casefold() == _NAME.casefold()] if settings is not None else []
    bookmarks = [node for node in root.iter(_W+"bookmarkStart")
                 if node.get(_W+"name", "").casefold() == _NAME.casefold()
                 or node.get(_W+"name", "").casefold().startswith(_PREFIX.casefold())]
    return variables, bookmarks


def _validate(root, variables, bookmarks, sha):
    if len(variables) > 1 or len(bookmarks) > 1:
        raise ValueError(_DAMAGED)
    if variables:
        value = variables[0].get(_W+"val", "").lower()
        if not re.fullmatch("[0-9a-f]{64}", value):
            raise ValueError(_DAMAGED)
        if value != sha:
            raise ValueError(_MISMATCH)
    if bookmarks:
        mark = bookmarks[0]
        value = mark.get(_W+"name")[len(_PREFIX):].lower()
        key = mark.get(_W+"id", "")
        if (len(value) != _SHORT or not re.fullmatch("[0-9a-f]+", value) or not key.isdecimal()
                or sum(n.get(_W+"id") == key for n in root.iter(_W+"bookmarkStart")) != 1
                or sum(n.get(_W+"id") == key for n in root.iter(_W+"bookmarkEnd")) != 1):
            raise ValueError(_DAMAGED)
        if value != sha[:_SHORT]:
            raise ValueError(_MISMATCH)


def validate_pdf_pair(book: ZipFile, pdf_path: Path) -> None:
    """Сверить каждую уцелевшую метку. У старых конверсий записанной суммы нет."""
    root, settings = _parts(book)
    variables, bookmarks = _markers(root, settings)
    if variables or bookmarks:
        _validate(root, variables, bookmarks, _sha(pdf_path))


def _mark(root, settings, pdf_path):
    sha = _sha(pdf_path)
    variables, bookmarks = _markers(root, settings)
    _validate(root, variables, bookmarks, sha)
    if not variables:
        group = settings.find(_W+"docVars")
        if group is None:
            # Порядок CT_Settings. docVars следует после compat перед rsids и mathPr.
            following = {"rsids", "mathPr", "attachedSchema", "themeFontLang", "clrSchemeMapping",
                         "doNotIncludeSubdocsInStats", "doNotAutoCompressPictures", "forceUpgrade",
                         "captions", "readModeInkLockDown", "smartTagType", "schemaLibrary",
                         "shapeDefaults", "doNotEmbedSmartTags", "decimalSymbol", "listSeparator"}
            pos = next((i for i, n in enumerate(settings)
                        if isinstance(n.tag, str) and etree.QName(n).localname in following), len(settings))
            group = etree.Element(_W+"docVars")
            settings.insert(pos, group)
        etree.SubElement(group, _W+"docVar", {_W+"name": _NAME, _W+"val": sha})
    if not bookmarks:
        paragraph = next(root.iter(_W+"p"), None)
        if paragraph is None:
            # Не добавляем пустую строку только ради закладки.
            return
        used = {n.get(_W+"id") for n in root.iter(_W+"bookmarkStart", _W+"bookmarkEnd")}
        key = next(str(i) for i in range(len(used)+1) if str(i) not in used)
        pos = 1 if paragraph.find(_W+"pPr") is not None else 0
        paragraph.insert(pos, etree.Element(_W+"bookmarkStart",
                                            {_W+"id": key, _W+"name": _PREFIX + sha[:_SHORT]}))
        paragraph.insert(pos + 1, etree.Element(_W+"bookmarkEnd", {_W+"id": key}))


def mark_pdf_copy(doc, pdf_path: Path) -> None:
    """Пометить открытый python-docx Document без сохранения и без изменения текста."""
    _mark(doc.element, doc.settings.element, pdf_path)


def mark_converted_file(path: Path, pdf_path: Path) -> None:
    """Пометить результат конвертера до публикации. Остальные части ZIP копируем как есть."""
    with NamedTemporaryFile(dir=path.parent, suffix=".docx", delete=False) as temp:
        target = Path(temp.name)
    try:
        with ZipFile(path) as book:
            root, settings = _parts(book)
            if settings is None:
                # Для минимального DOCX библиотека создаёт недостающую часть и её связи.
                from docx import Document
                doc = Document(path)
                mark_pdf_copy(doc, pdf_path)
                doc.save(target)
            else:
                _mark(root, settings, pdf_path)
                changed = {_MAIN: root, _SETTINGS: settings}
                with ZipFile(target, "w") as out:
                    out.comment = book.comment
                    for entry in book.infolist():
                        if entry.filename in changed:
                            out.writestr(copy(entry), etree.tostring(
                                changed[entry.filename], encoding="UTF-8", xml_declaration=True, standalone=True))
                        else:
                            with book.open(entry) as src, out.open(copy(entry), "w") as dest:
                                shutil.copyfileobj(src, dest)
        target.replace(path)
    finally:
        target.unlink(missing_ok=True)


def _old_page_labels(root) -> int:
    """Старая построчная конверсия: «стр. 1», «стр. 2» и т. д., жирные 9 пт."""
    body = root.find(_W+"body")
    if body is None or not len(body):
        return 0
    # Первая строка конверсии уже содержит номер листа. У титула Word
    # или единственной ссылки на страницу такого доказательства нет.
    count = 0
    for paragraph in body:
        if paragraph.tag == _W+"sectPr":
            continue
        if paragraph.tag != _W+"p":
            return 0
        if count and next(paragraph.iter(_W+"b"), None) is None:
            continue
        title = "".join(t.text or "" for t in paragraph.iter(_W+"t"))
        if not title.strip():
            continue
        if not re.fullmatch(r"стр\. [1-9]\d*", title):
            if not count:
                return 0
            continue
        runs = [r for r in paragraph.iter(_W+"r") if r.find(_W+"t") is not None]
        if not runs or not all(_bold_9pt(r) for r in runs):
            if not count:
                return 0
            continue
        if title != f"стр. {count + 1}":
            return 0
        count += 1
    structural = ("tbl", "drawing", "pict", "object", "txbxContent", "headerReference",
                  "footerReference", "fldSimple", "fldChar", "pgBorders")
    if not count or next(body.iter(*(_W+k for k in structural)), None) is not None:
        return 0
    if any(s.get(_W+"val") not in {"Normal", "BodyText"} for s in body.iter(_W+"pStyle")):
        return 0
    return count


def _bold_9pt(run):
    props = run.find(_W+"rPr")
    if props is None:
        return False
    bold, size = props.find(_W+"b"), props.find(_W+"sz")
    return (bold is not None and bold.get(_W+"val", "1").lower() in ("1", "true", "on")
            and size is not None and size.get(_W+"val") == "18")


def copy_evidence(book: ZipFile) -> tuple[str, tuple[str, ...]]:
    """Причина отказа либо строки одиночного листа, требующие независимой сверки с архивом."""
    root, settings = _parts(book)
    if any(_markers(root, settings)):
        return "Это рабочая копия Word из PDF. Загрузите исходный PDF или исходный Word проектировщика.", ()
    pages = _old_page_labels(root)
    if pages >= 2:
        return ("Документ похож на рабочую копию из PDF. В нём постраничный текст без оформления тома. "
                "Сверьте с подлинником и загрузите исходный PDF или Word проектировщика."), ()
    if pages == 1:
        lines = ("".join(t.text or "" for t in p.iter(_W+"t")).strip()
                 for p in root.find(_W+"body").iter(_W+"p"))
        return "", tuple(s for s in lines if s)[1:]  # Пропускаем заголовок «стр. 1».
    return "", ()


def copy_reason(book: ZipFile) -> str:
    """Причина, по которой Word нельзя автоматически считать исходным томом."""
    return copy_evidence(book)[0]
