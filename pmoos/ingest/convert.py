"""Конверсия исходных томов в .docx для внесения правок (v0.46).

Пользователь: «добавить pdf и другие форматы» — тома ООС приходят в PDF,
старом .doc, .rtf/.odt. Правки вносятся только в .docx (python-docx), поэтому
исходник приводится к .docx одним из способов (по убыванию качества):

1) .docx — как есть;
2) LibreOffice (soffice --headless --convert-to docx) — .doc/.rtf/.odt/.pdf;
   PDF импортируется фильтром writer_pdf_import (текст постранично, таблицы
   и оформление частично); ни одной новой python-зависимости;
3) Word ≥ 2007 (COM через PowerShell) — если LibreOffice нет: открывает .doc/
   .rtf/.odt и PDF (Word 2013+), сохраняет .docx с оформлением. Word 2003
   (как на ПК пользователя) PDF не откроет и .docx сохраняет ненадёжно —
   для него этот путь не используется;
4) PDF без обоих — pymupdf: текст постранично в простой .docx (оформление
   теряется — об этом честно сообщаем).

Битую кодировку PDF-шрифтов («Ɂɚɤɚɡɱɢɤ») дальше разруливает decode_garbled.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

WORD_FORMATS = {".doc", ".docx", ".rtf", ".odt", ".pdf", ".docm", ".dot", ".dotx"}
_WD_FORMAT_DOCX = 16          # wdFormatXMLDocument (Word 2007+)
_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def soffice_path() -> str | None:
    """LibreOffice, если установлен (PATH или стандартные папки)."""
    p = shutil.which("soffice") or shutil.which("soffice.exe")
    if p:
        return p
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        c = Path(base) / "LibreOffice" / "program" / "soffice.exe"
        if c.exists():
            return str(c)
    return None


def word_version() -> float:
    """Версия Word через COM (0 = нет). 11 = Word 2003, 12 = 2007, 15 = 2013…"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "try{$w=New-Object -ComObject Word.Application;$v=$w.Version;$w.Quit();$v}catch{'0'}"],
            capture_output=True, text=True, timeout=40, creationflags=_NOWIN)
        return float((r.stdout or "0").strip().split()[0] or 0)
    except Exception:  # noqa: BLE001
        return 0.0


_LO_PROFILES: list[Path] = []      # свои профили LibreOffice этого процесса (удаляются при выходе)


def _lo_profile(fresh: bool = False) -> Path:
    """Свой профиль LibreOffice для переводов программы (v0.62). С общим профилем пользователя перевод молча не
    создавал .docx, если LibreOffice уже открыт у пользователя или идёт второй перевод (два из четырёх одновременных
    переводов падали с «LibreOffice не создал .docx»). Профиль — во временной папке, один на процесс; fresh — новый
    (для повтора после сбоя)."""
    import atexit
    import os
    import tempfile
    if _LO_PROFILES and not fresh:
        return _LO_PROFILES[0]
    d = Path(tempfile.gettempdir()) / f"strrag_lo_{os.getpid()}_{len(_LO_PROFILES)}"
    if not _LO_PROFILES:
        atexit.register(lambda: [shutil.rmtree(p, ignore_errors=True) for p in _LO_PROFILES])
    _LO_PROFILES.append(d)
    return d


def _convert_via_soffice(src: Path, dst_dir: Path, timeout: int = 900) -> Path:
    exe = soffice_path()
    if not exe:
        raise RuntimeError("LibreOffice не найден")
    out = dst_dir / (src.stem + ".docx")
    last = ""
    for attempt in range(2):          # второй заход — с новым профилем (первый мог не успеть создать свой)
        args = [exe, "-env:UserInstallation=" + _lo_profile(fresh=attempt > 0).as_uri(), "--headless", "--norestore"]
        if src.suffix.lower() == ".pdf":
            args.append("--infilter=writer_pdf_import")
        args += ["--convert-to", "docx:MS Word 2007 XML", "--outdir", str(dst_dir), str(src)]
        # v0.62 (D-06): по таймауту снимается ВСЁ дерево процессов этого перевода (soffice.exe → soffice.bin), иначе
        # зависший soffice.bin держал профиль LibreOffice, и следующие переводы тоже вставали
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=_NOWIN)
        try:
            so, se = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, creationflags=_NOWIN)
            try:
                proc.communicate(timeout=10)
            except Exception:  # noqa: BLE001
                pass
            raise TimeoutError(f"LibreOffice не ответил за {timeout} с")
        if out.exists():
            return out
        last = (se or so or "LibreOffice не создал .docx")[:300]
        print(f"[convert] LibreOffice не создал .docx для «{src.name}» (попытка {attempt + 1} из 2): {last[:160]}", flush=True)
    raise RuntimeError(last or "LibreOffice не создал .docx")


def _convert_via_word(src: Path, dst: Path, timeout: int = 900) -> None:
    """Word 2007+ COM: открыть → сохранить как .docx (без диалогов)."""
    s, d = str(src).replace("'", "''"), str(dst).replace("'", "''")
    ps = (
        "$ErrorActionPreference='Stop'; $w=New-Object -ComObject Word.Application; "
        "$w.Visible=$false; $w.DisplayAlerts=0; try { "
        f"$doc=$w.Documents.Open('{s}', $false, $true, $false); "
        f"$doc.SaveAs2('{d}', {_WD_FORMAT_DOCX}); $doc.Close($false); 'OK' }} "
        "finally { $w.Quit() }"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       capture_output=True, text=True, timeout=timeout, creationflags=_NOWIN)
    if "OK" not in (r.stdout or "") or not dst.exists():
        raise RuntimeError((r.stderr or r.stdout or "Word не вернул результат")[:300])


def repair_garbled_docx(path: Path, *, threshold: float = 0.02) -> float:
    """Восстановить кириллицу битой PDF-кодировки («ɋɚɧɤɬ-ɉɟɬɟɪɛɭɪɝ») во
    ВСЕХ w:t документа на месте. Возвращает долю испорченных символов ДО
    починки (0 — чинить было нечего). Реальный случай 06.09.2026: тома ООС
    ПРИМЕРА после конверсии из PDF были на 80 % из таких символов —
    «нечитаемый результат» у откорректированного раздела."""
    from docx import Document
    from docx.oxml.ns import qn
    from ..output.docx_writer import decode_garbled, garble_ratio
    d = Document(str(path))
    nodes = list(d.element.body.iter(qn("w:t")))
    sample = "".join((t.text or "") for t in nodes[:4000])
    ratio = garble_ratio(sample)
    if ratio < threshold:
        return ratio
    for t in nodes:
        if t.text:
            t.text = decode_garbled(t.text)
    d.save(str(path))
    return ratio


def _convert_pdf_fallback(src: Path, dst: Path, *, decode: bool = False) -> str:
    """PDF → простой .docx через pymupdf: текст постранично, заголовок «стр. N».
    Возвращает извлечённый текст (для проверки «скан / битый шрифт»).
    decode=True — восстанавливать кириллицу битого шрифта построчно."""
    import fitz  # PyMuPDF
    from docx import Document
    from docx.shared import Pt
    from ..output.docx_writer import decode_garbled
    doc = Document()
    pdf = fitz.open(str(src))
    chunks: list[str] = []
    try:
        for i, page in enumerate(pdf, start=1):
            h = doc.add_paragraph()
            rh = h.add_run(f"стр. {i}")
            rh.bold = True
            rh.font.size = Pt(9)
            txt = page.get_text("text") or ""
            if decode:
                txt = decode_garbled(txt)
            chunks.append(txt)
            for line in txt.splitlines():
                if line.strip():
                    doc.add_paragraph(line.rstrip())
    finally:
        pdf.close()
    doc.save(str(dst))
    return "\n".join(chunks)


def _convert_ocr_text(src: Path, dst: Path) -> int:
    """Скан-PDF без текстового слоя: штатный загрузчик (OCR tesseract, как при
    индексации) → простой .docx постранично. Возвращает число символов."""
    from docx import Document
    from docx.shared import Pt
    from .loaders import ScannedPages, extract_file
    pages = extract_file(src, ocr=True)
    if isinstance(pages, ScannedPages):
        pages.require_complete()
    doc = Document()
    total = 0
    for pg in pages:
        if pg.get("is_table"):
            continue
        h = doc.add_paragraph()
        rh = h.add_run(str(pg.get("loc", "")))
        rh.bold = True
        rh.font.size = Pt(9)
        for line in (pg.get("text") or "").splitlines():
            if line.strip():
                doc.add_paragraph(line.rstrip())
                total += len(line)
    doc.save(str(dst))
    return total


def _docx_text_len(path: Path) -> int:
    """Объём текста docx по ВСЕМ узлам w:t — включая текстовые рамки
    (w:txbxContent) и таблицы: LibreOffice кладёт текст PDF именно в рамки,
    и подсчёт по body.paragraphs давал 0 для нормальной конверсии."""
    from docx import Document
    from docx.oxml.ns import qn
    d = Document(str(path))
    return sum(len(t.text or "") for t in d.element.body.iter(qn("w:t")))


# порядок способов по умолчанию: PDF — быстрый текст (секунды) + OCR для
# сканов; LibreOffice для PDF даёт текст в рамках и стоит минуты на большом
# томе (замер: 123 с на 200-КБ файле). .doc/.rtf/.odt — LibreOffice сохраняет
# оформление, затем Word 2007+.
_DEFAULT_PREFER = {".pdf": ("pdf-text", "ocr-text", "soffice")}
_OTHER_PREFER = ("soffice", "word")


def to_docx(src: str | Path, dst_dir: str | Path, *,
            prefer: tuple[str, ...] | None = None, timeout: int = 900) -> dict:
    """Привести исходный том к .docx в dst_dir.

    Возвращает {"path": Path, "method": "copy|soffice|word|pdf-text|ocr-text",
    "note": str}. prefer — порядок способов (в тестах можно принудить)."""
    src, dst_dir = Path(src), Path(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    ext = src.suffix.lower()
    if ext not in WORD_FORMATS:
        raise ValueError(f"формат «{ext}» не поддерживается: нужны docx/doc/pdf/rtf/odt")
    dst = dst_dir / (src.stem + ".docx")
    if ext == ".docx":
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)
        return {"path": dst, "method": "copy", "note": ""}
    if prefer is None:
        prefer = _DEFAULT_PREFER.get(ext, _OTHER_PREFER)
    # РАБОТАЕМ ВО ВРЕМЕННОЙ ПАПКЕ: результат переносится в dst только при
    # успехе. Раньше заготовка неудавшейся попытки (pdf-text без текста)
    # оставалась под именем тома и уезжала в список/в запись как «том-призрак»
    # (ревью); при провале всех способов dst не существует.
    import tempfile
    tmp_dir = Path(tempfile.mkdtemp(prefix="strrag_conv_", dir=str(dst_dir)))
    tmp = tmp_dir / dst.name
    errors: list[str] = []

    def _done(method: str, note: str, produced: Path | None = None) -> dict:
        p = produced or tmp
        if ext == ".pdf":
            from ..output.working_copy import mark_converted_file
            mark_converted_file(p, src)
        if dst.exists():
            dst.unlink()
        shutil.move(str(p), str(dst))
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return {"path": dst, "method": method, "note": note}

    try:
        for method in prefer:
            try:
                if tmp.exists():
                    tmp.unlink()
                if method == "soffice":
                    if not soffice_path():
                        raise RuntimeError("LibreOffice не установлен")
                    out = _convert_via_soffice(src, tmp_dir, timeout=timeout)
                    if ext == ".pdf" and _docx_text_len(out) < 200:
                        # LibreOffice «успешно» делает пустой docx из скана
                        raise RuntimeError("LibreOffice не извлёк текст из PDF (скан?)")
                    fixed = repair_garbled_docx(out) if ext == ".pdf" else 0.0
                    return _done("soffice", "сконвертировано LibreOffice"
                                 + (" (PDF → текст постранично)" if ext == ".pdf" else "")
                                 + (f"; кодировка шрифта восстановлена ({fixed:.0%} символов)"
                                    if fixed else ""),
                                 out)
                if method == "word":
                    ver = word_version()
                    if ver < 14:   # SaveAs2 появился в Word 2010
                        raise RuntimeError(f"Word {ver:g} не подходит (нужен 2010+)")
                    if ext == ".pdf" and ver < 15:
                        raise RuntimeError(f"Word {ver:g} не открывает PDF (нужен 2013+)")
                    _convert_via_word(src, tmp, timeout=timeout)
                    return _done("word", "сконвертировано через Word (с оформлением)")
                if method == "pdf-text" and ext == ".pdf":
                    text = _convert_pdf_fallback(src, tmp)
                    from .loaders import is_garbled
                    from ..output.docx_writer import decode_garbled
                    if _docx_text_len(tmp) < 200:
                        raise RuntimeError("в PDF нет текстового слоя (скан)")
                    note = ("PDF переведён в текст без оформления — правки "
                            "встанут по тексту; для точного результата лучше Word-том")
                    if is_garbled(text) or text.count("(cid:") >= 3:
                        # испорченный текстовый слой: сначала ВОССТАНОВЛЕНИЕ
                        # кодировки (сдвиг шрифта детерминирован), OCR — если не помогло
                        if text.count("(cid:") < 3 and not is_garbled(decode_garbled(text)):
                            tmp.unlink()
                            _convert_pdf_fallback(src, tmp, decode=True)
                            note += "; кодировка шрифта PDF восстановлена"
                        else:
                            raise RuntimeError("текстовый слой PDF испорчен (шрифт без кодировки)")
                    return _done("pdf-text", note)
                if method == "ocr-text" and ext == ".pdf":
                    n = _convert_ocr_text(src, tmp)
                    if n < 200:
                        raise RuntimeError("OCR не дал текста")
                    return _done("ocr-text",
                                 "скан-PDF распознан OCR и переведён в текст без "
                                 "оформления — проверьте результат")
            except Exception as e:  # noqa: BLE001
                errors.append(f"{method}: {str(e)[:120]}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    raise RuntimeError(f"не удалось привести «{src.name}» к .docx — " + "; ".join(errors))
