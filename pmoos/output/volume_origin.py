"""Проверка роли тома до переноса исходников, размещения и выпуска."""
from __future__ import annotations

import re
from pathlib import Path
from zipfile import ZipFile


class WorkingCopyError(ValueError):
    """Рабочая копия не может занять место исходного редактируемого тома."""


def _archived_page(path, folder, lines):
    """В архиве одно имя не доказывает родство DOCX и PDF. Сверяем также сами строки."""
    from ..paths import check_directory
    from .docx_writer import _file_key, decode_garbled

    def stems(file):
        # Номера при архивировании PDF и Word присваиваются независимо.
        stem = file.stem.casefold()
        return {stem, re.sub(r" \((?:[2-9]|[1-9]\d+)\)$", "", stem)}

    archive = folder / "_orig" / "_заменённые"
    check_directory(archive.parent)
    check_directory(archive)
    if not archive.is_dir():
        return False
    pdfs = {}
    for pdf in archive.glob("*.pdf"):
        if not pdf.is_symlink() and pdf.is_file():
            for key in stems(pdf):
                pdfs.setdefault(key, set()).add(pdf)
    if not pdfs:
        return False
    size = path.stat().st_size
    digest = None
    for saved in archive.glob("*.docx"):
        if saved.is_symlink() or not saved.is_file() or saved.stat().st_size != size:
            continue
        matching = {p for key in stems(saved) for p in pdfs.get(key, ())}
        if not matching:
            continue
        if digest is None:
            digest = _file_key(path)
        if _file_key(saved) != digest:
            continue
        import fitz
        for pdf in matching:
            try:
                with fitz.open(str(pdf)) as source:
                    if len(source) != 1 or source.needs_pass:
                        continue
                    text = source[0].get_text("text")
            except (OSError, RuntimeError, ValueError):
                continue
            if (tuple(s.strip() for s in text.splitlines() if s.strip()) == lines
                    or tuple(s.strip() for s in decode_garbled(text).splitlines() if s.strip()) == lines):
                return True
    return False


def _known_copy(path, folder, outputs):
    """Старые версии могли не записывать в документ признак происхождения."""
    from .docx_writer import _file_key
    size = path.stat().st_size
    digest = None
    related = [f for f in folder.glob("*.docx") if (folder / "_orig" / f"{f.stem}.pdf").is_file()]
    if outputs is not None:
        related += list(outputs.glob("*_РАБОЧАЯ_КОПИЯ.docx"))
    for candidate in related:
        if not candidate.is_file() or candidate.is_symlink() or candidate.stat().st_size != size:
            continue
        if digest is None:
            digest = _file_key(path)
        if _file_key(candidate) == digest:
            return True
    return False


def check_volume(path: Path, *, incoming=None, folder=None, outputs=None):
    """При загрузке сверяем только новую пару, без подстановки старого одноимённого PDF."""
    from .returned_docx import reject_preview
    from .working_copy import copy_evidence, validate_pdf_pair
    path = Path(path)
    if incoming is not None:
        pdf = incoming if incoming.suffix.casefold() == ".pdf" else None
    else:
        candidate = path.parent / "_orig" / f"{path.stem}.pdf"
        pdf = candidate if candidate.is_file() else None
    with ZipFile(path) as book:
        reject_preview(book)
        if pdf is not None:
            try:
                validate_pdf_pair(book, pdf)
            except ValueError as exc:
                raise WorkingCopyError(f"«{path.name}». {exc} Загрузите исходный PDF заново.") from exc
            return
        reason, single_page = copy_evidence(book)
        if reason:
            raise WorkingCopyError(f"«{path.name}». {reason}")
    if not reason and path.stem.upper().endswith("_РАБОЧАЯ_КОПИЯ"):
        reason = "Имя файла обозначает рабочую копию программы."
    if not reason and folder is not None and (_known_copy(path, folder, outputs)
                                              or single_page and _archived_page(path, folder, single_page)):
        reason = "Файл совпадает с рабочей копией, полученной из PDF."
    if reason:
        raise WorkingCopyError(f"«{path.name}». {reason} Нужен исходный PDF или подлинный том Word "
                               "с титульным листом, содержанием и оформлением. "
                               "Рабочую копию нельзя использовать как исходный том.")
