"""Автоматические номера Word отсутствуют в тексте абзаца и не должны дублироваться."""
from __future__ import annotations

import re
from functools import cached_property

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_LEAD = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3})*\s*\.(?!\d)|[IVXLCDM]+\s*[.)](?=\s|$)"
    r"|\(?\s*(?:\d{1,3}(?:\.\d{1,3})*|[а-яёa-z])\s*\)|[•●▪◦]|[-–—](?=\s))", re.I)
_INVISIBLE = str.maketrans("", "", "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff")
MESSAGE = ("У абзаца уже есть номер или маркер Word. Уберите добавленный в начале "
           "текста номер либо разделите правку на отдельные пункты.")


def new_marker(before, after):
    a, b = (_LEAD.match(s.translate(_INVISIBLE)) for s in (before, after))
    return bool(b and (not a or a[1] != b[1]))


def check_sites(src, sites):
    """Та же проверка до сохранения задания и при согласовании старых заданий."""
    from zipfile import ZipFile
    from .docx_compare import _xml, text_blocks
    flagged = [s for s in sites if new_marker(s["before"], s["after"])]
    if not flagged:
        return
    places = None
    with ZipFile(src) as book:
        body = _xml(book, "word/document.xml", 256 << 20).find(_W + "body")
        paragraphs = list(body.iter(_W + "p"))
        labels = Labels(book)
        for site in flagged:
            index = site.get("index")
            if index is None:
                if places is None:
                    places = {name: i for i, (name, _) in enumerate(text_blocks(src))}
                index = places.get(site["place"])
            if type(index) is not int or not 0 <= index < len(paragraphs):
                raise ValueError("Повторите сверку номера абзаца в исходном томе.")
            labels.check(paragraphs[index], site["before"], site["after"])


def _number(element):
    if element is None:
        return None
    tag = element.find(f"{_W}pPr/{_W}numPr/{_W}numId")
    if tag is not None:
        return tag.get(_W + "val") != "0"
    return None


def numbered(par):
    """Проверка при планировании через python-docx, включая цепочку оснований стиля."""
    own = _number(par._p)
    if own is not None:
        return own
    style, seen = par.style, set()
    while style is not None:
        if style.style_id in seen:
            return True
        seen.add(style.style_id)
        if (flag := _number(style.element)) is not None:
            return flag
        style = style.base_style
    return False


class Labels:
    """При возврате работаем с исходными XML, не пересобирая том."""
    def __init__(self, book):
        self.book = book

    @cached_property
    def styles(self):
        from .docx_compare import _xml
        by_id, default = {}, None
        if "word/styles.xml" in self.book.namelist():
            root = _xml(self.book, "word/styles.xml", 16 << 20)
            for style in root.findall(_W + "style"):
                if style.get(_W + "type") == "paragraph":
                    key = style.get(_W + "styleId")
                    by_id[key] = style
                    if style.get(_W + "default") in ("1", "true", "on"):
                        default = key
        return by_id, default

    def numbered(self, para):
        own = _number(para)
        if own is not None:
            return own
        styles, default = self.styles
        ref = para.find(f"{_W}pPr/{_W}pStyle")
        key = ref.get(_W + "val") if ref is not None else default
        if key not in styles:
            key = default
        seen = set()
        while key is not None and key in styles:
            if key in seen:
                return True
            seen.add(key)
            if (flag := _number(styles[key])) is not None:
                return flag
            ref = styles[key].find(_W + "basedOn")
            key = ref.get(_W + "val") if ref is not None else None
        return False

    def check(self, para, before, after):
        if new_marker(before, after) and self.numbered(para):
            raise ValueError(MESSAGE)
