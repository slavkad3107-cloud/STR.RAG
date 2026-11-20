"""Извлечение текста из файлов ПД (PDF/DOCX/DOC/XLSX/XLS/TXT).

Учтены замечания ревью:
  * PDF открываем ОДИН раз (а не на каждой странице);
  * OCR запускаем, если текста на странице меньше порога (по умолчанию 200
    символов) — «многие сканы дают мусорный текст»;
  * тяжёлые библиотеки импортируем лениво.

Возвращаемая единица — «страница» документа:
  {"loc": "стр. 12" | "лист 'Расчёт'" | "абз. 40", "text": "...", "is_table": bool}
loc нужен для провенанса «Источник: файл, страница».
Таблицы (v0.63): PDF — «стр. 12 (таблица)», DOCX — «абз. ~40 (таблица 3)» (абзац перед таблицей и её номер в документе);
первая строка текста таблицы — её подпись («Таблица N …»), если она найдена над таблицей. Необязательное поле
"header" — подпись и строки шапки таблицы: нарезка приклеивает их к продолжениям разрезанной таблицы.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from pathlib import Path

Page = dict  # {"loc": str, "text": str, "is_table": bool}

# --- дисковый кэш OCR (оптимизация М1) --------------------------------------
# OCR (pytesseract) — самая дорогая операция ingest для сканов. Кэшируем по
# sha256(язык + байты изображения страницы): повторная индексация (после
# очистки индекса, или одинаковые сканы в разных проектах) не гоняет OCR заново.
# Файл общий между процессами (фоновый индексатор — отдельный процесс); WAL
# делает одно переиспользуемое соединение безопасным.
_OCR_LOCK = threading.Lock()
_OCR_CON: sqlite3.Connection | None = None
_OCR_MAX_ROWS = 200_000  # ограничение размера кэша OCR (FIFO-вытеснение старых записей)


def _ocr_db() -> sqlite3.Connection:
    global _OCR_CON
    if _OCR_CON is None:
        from ..paths import data_root
        con = sqlite3.connect(str(data_root() / "ocr_cache.sqlite"), check_same_thread=False)
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("PRAGMA busy_timeout=5000")
        except Exception:  # noqa: BLE001
            pass
        con.execute("CREATE TABLE IF NOT EXISTS ocr (k TEXT PRIMARY KEY, v TEXT)")
        _OCR_CON = con
    return _OCR_CON


def _ocr_cache_get(key: str) -> str | None:
    try:
        with _OCR_LOCK:
            row = _ocr_db().execute("SELECT v FROM ocr WHERE k=?", (key,)).fetchone()
        return row[0] if row else None
    except Exception:  # noqa: BLE001
        return None


_OCR_PUTS = 0  # счётчик вставок: FIFO-проверку размера делаем раз в 200 put'ов


def _ocr_cache_put(key: str, val: str) -> None:
    global _OCR_PUTS
    try:
        with _OCR_LOCK:
            con = _ocr_db()
            con.execute("INSERT OR REPLACE INTO ocr (k, v) VALUES (?, ?)", (key, val))
            # FIFO-ограничение размера: COUNT(*) на КАЖДЫЙ put дорог на большом
            # кэше — проверяем периодически (переполнение между проверками ≤200 строк)
            _OCR_PUTS += 1
            if _OCR_PUTS % 200 == 0:
                (n,) = con.execute("SELECT COUNT(*) FROM ocr").fetchone()
                if n > _OCR_MAX_ROWS:
                    con.execute(
                        "DELETE FROM ocr WHERE rowid IN "
                        "(SELECT rowid FROM ocr ORDER BY rowid LIMIT ?)",
                        (n - _OCR_MAX_ROWS,))
            con.commit()
    except Exception:  # noqa: BLE001
        pass


_OCR_WARNED = False  # v0.62, D-07


def _ocr_page(pix_bytes: bytes, lang: str) -> str:
    key = hashlib.sha256(lang.encode("utf-8") + b"\x00" + pix_bytes).hexdigest()
    cached = _ocr_cache_get(key)
    if cached is not None:
        return cached
    try:
        import io
        from PIL import Image
        import pytesseract
        img = Image.open(io.BytesIO(pix_bytes))
        txt = pytesseract.image_to_string(img, lang=lang) or ""
    except Exception as e:  # noqa: BLE001
        # v0.62, D-07: сбой распознавания — в журнал индексации (один раз за процесс), а не молча
        global _OCR_WARNED
        if not _OCR_WARNED:
            _OCR_WARNED = True
            print(f"[loaders] распознавание (OCR) не работает: {type(e).__name__}: {str(e)[:200]}", flush=True)
        return ""
    _ocr_cache_put(key, txt)
    return txt


def _ipa_ratio(text: str) -> float:
    """Доля символов латиницы-расширенной/IPA (U+0180–U+02FF) среди непробельных."""
    import re as _re
    t = text or ""
    tot = len(_re.findall(r"\S", t))
    return (len(_re.findall(r"[ƀ-˿]", t)) / tot) if tot else 0.0


def decode_garbled_text(text: str) -> str:
    """Восстановить кириллицу из «ɡɚɤɚɡɱɢɤ» (шрифт PDF без кодировки) —
    та же таблица, что в output.docx_writer.decode_garbled."""
    from ..output.docx_writer import decode_garbled
    return decode_garbled(text)


def is_garbled(text: str, *, min_len: int = 80) -> bool:
    """Текстовый слой PDF ИСПОРЧЕН (нужен OCR, хотя текст формально есть).

    Реальный случай (тома ООС проекта ОПОЧКА): PDF отдаёт «(cid:20)(cid:25)» и
    «717/14/15-ɉ-1/ɈɈɋ Ʌɢɫɬ» вместо «Лист» — шрифт без нормальной кодировки.
    Такой «текст» проходил порог min_text_chars, OCR не включался, и в индекс
    попадал мусор: ни поиск, ни извлечение показателей по этим томам не
    работали. Признаки: CID-глифы или заметная доля латиницы-расширенной
    (ɉ ɈɈɋ Ʌɢɫɬ) при малой доле обычной кириллицы.
    """
    import re as _re
    t = (text or "").strip()
    if len(t) < min_len:
        return False
    if t.count("(cid:") >= 3:
        return True
    # latin extended-B + IPA + модификаторы (U+0180–U+02FF): битый шрифт
    # сдвигает кириллицу на 0x1D6 — строчные буквы «ɚɧɤɬ» попадают в IPA
    # (U+0250–U+02AF), который прежний диапазон [ƀ-ɏ] НЕ покрывал: тома
    # ОПОЧКИ с 80 % мусора проходили как «нормальный текст» (06.09.2026)
    ext = len(_re.findall(r"[ƀ-˿]", t))
    cyr = len(_re.findall(r"[а-яА-ЯёЁ]", t))
    letters = len(_re.findall(r"[^\W\d_]", t, _re.UNICODE)) or 1
    if ext / letters > 0.08 and ext > cyr * 0.5:
        return True
    return False


def extract_pdf(path: Path, *, ocr: bool = True, min_text_chars: int = 200,
                lang: str = "rus+eng", max_pages: int = 0) -> list[Page]:
    pages: list[Page] = []
    try:
        import fitz  # PyMuPDF
    except Exception as e:  # pragma: no cover
        raise RuntimeError("Не установлен PyMuPDF (pip install pymupdf)") from e

    # ДВУХФАЗНАЯ обработка: фаза 1 — последовательный проход fitz (рендер pixmap
    # только здесь: PyMuPDF НЕ потокобезопасен), собираем текст и PNG страниц,
    # которым нужен OCR; фаза 2 — OCR ПАРАЛЛЕЛЬНО (tesseract — внешний процесс,
    # GIL не мешает; последовательный OCR простаивал 60-70% ядер: 300-страничный
    # скан занимал 12-27 минут). Результаты детерминированы (те же PNG-байты →
    # тот же вывод), порядок страниц сохраняется, OCR-кэш потокобезопасен (_OCR_LOCK).
    doc = fitz.open(str(path))
    total = doc.page_count
    page_text: dict[int, str] = {}
    ocr_jobs: list[tuple[int, bytes]] = []
    empty_text_pages: set[int] = set()  # чистые сканы (нет текстового слоя вовсе)
    decoded_pages: set[int] = set()     # страницы с восстановленной кодировкой шрифта
    grid_tables = _PdfGridTables(path.name)   # v0.63: таблицы таких страниц по линиям сетки (PyMuPDF)
    try:
        for i, page in enumerate(doc, start=1):
            # защита от «зависания» на гигантских сканах: не рендерим больше лимита
            if max_pages and i > max_pages:
                print(f"[loaders] {path.name}: лимит {max_pages} стр. — остальные "
                      f"{total - max_pages} стр. пропущены (ocr.max_pages)", flush=True)
                break
            text = page.get_text("text") or ""
            if not text.strip():
                empty_text_pages.add(i)
            if text.strip() and (is_garbled(text) or _ipa_ratio(text) > 0.05):
                # битая кодировка шрифта — сначала пробуем ВОССТАНОВИТЬ текст
                # (сдвиг 0x1D6 детерминирован, точнее и в сотни раз быстрее OCR).
                # Длина не важна: короткая рамка листа приложения («717/14/15-П-1/
                # ООС Лист 111») тоже должна стать читаемой (15.09.2026)
                dec = decode_garbled_text(text)
                if _ipa_ratio(dec) < _ipa_ratio(text) and not is_garbled(dec):
                    text = dec
                    decoded_pages.add(i)
            page_text[i] = text
            if i in decoded_pages:
                grid_tables.add(page, i)
            if ocr and (len(text.strip()) < min_text_chars or is_garbled(text)):
                try:
                    pix = page.get_pixmap(dpi=200)
                    ocr_jobs.append((i, pix.tobytes("png")))
                except Exception as e:  # noqa: BLE001 — раньше молча глоталось
                    print(f"[loaders] рендер стр. {i} в {path.name}: {e}", flush=True)
    finally:
        doc.close()

    if ocr_jobs:
        import os as _os
        from concurrent.futures import ThreadPoolExecutor
        workers = min(4, max(1, (_os.cpu_count() or 2) - 1), len(ocr_jobs))
        print(f"[loaders] OCR {path.name}: {len(ocr_jobs)} стр., "
              f"потоков {workers}…", flush=True)
        done = 0

        def _job(item):
            i, png = item
            try:
                return i, _ocr_page(png, lang)
            except Exception as e:  # noqa: BLE001
                print(f"[loaders] OCR стр. {i} в {path.name}: {e}", flush=True)
                return i, ""

        with ThreadPoolExecutor(max_workers=workers) as ex:
            for i, ocr_text in ex.map(_job, ocr_jobs):
                if len(ocr_text.strip()) > len(page_text.get(i, "").strip()):
                    page_text[i] = ocr_text
                done += 1
                if done % 20 == 0:
                    print(f"[loaders] OCR {path.name}: {done}/{len(ocr_jobs)}…", flush=True)

    for i in sorted(page_text):
        if page_text[i].strip():
            pages.append({"loc": f"стр. {i}", "text": page_text[i], "is_table": False})

    # таблицы — открываем pdfplumber ОДИН раз (лимит страниц тот же, что и у OCR:
    # иначе защита от гигантских PDF была бы неполной — extract_tables прошёл бы всё).
    # Страницы БЕЗ текстового слоя (чистые сканы) пропускаем: extract_tables берёт
    # текст ячеек из chars — на скане они дали бы только пустые ячейки, а парсинг
    # каждой такой страницы стоит 0.5-3 с.
    try:
        import pdfplumber
        with pdfplumber.open(str(path)) as pdf:
            for i, page in enumerate(pdf.pages, start=1):
                if max_pages and i > max_pages:
                    break
                if i in empty_text_pages or i in decoded_pages:
                    # у страниц с битым шрифтом pdfplumber отдаёт ячейки как
                    # «(cid:20)(cid:25)…» — такие «таблицы» засоряли индекс
                    # (ОПОЧКА, 15.09: 150 битых чанков на том), а содержимое
                    # таблиц уже есть в восстановленном тексте страницы
                    # v0.63: таблицы страницы с восстановленной кодировкой — по линиям сетки (_PdfGridTables)
                    pages.extend(grid_tables.units.pop(i, []))
                    continue
                try:
                    for tbl in (page.extract_tables() or []):
                        rows = [" | ".join((c or "").strip() for c in row) for row in tbl]
                        ttext = "\n".join(r for r in rows if r.strip())
                        if ttext.count("(cid:") >= 3 or is_garbled(ttext):
                            continue
                        if ttext.strip():
                            pages.append({"loc": f"стр. {i} (таблица)",
                                          "text": ttext, "is_table": True})
                except Exception:
                    continue
                finally:
                    try:  # освободить page-кэш pdfplumber (рост RAM на больших PDF)
                        page.flush_cache()
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:
        pass
    for i in sorted(grid_tables.units):     # pdfplumber недоступен / сорвался — таблицы сетки всё равно в индекс
        pages.extend(grid_tables.units[i])
    if grid_tables.stat["pages"]:
        print(f"[loaders] {path.name}: страниц с восстановленной кодировкой шрифта {grid_tables.stat['pages']}, таблиц по "
              f"линиям сетки {grid_tables.stat['tables']}" + (f" (без шапки — не взято: {grid_tables.stat['no_header']})"
                                                             if grid_tables.stat["no_header"] else ""), flush=True)
    return pages


def extract_docx(path: Path) -> list[Page]:
    """Текст и таблицы DOCX в порядке документа (v0.63, C-09). Абзацы группируются по ~1500 знаков («абз. ~N» — номер
    последнего абзаца единицы), таблица стоит на своём месте между ними: «абз. ~N (таблица K)», N — абзац перед
    таблицей, K — номер таблицы в документе. Первая строка единицы-таблицы — её подпись («Таблица 3.4. Перечень …»),
    если она стоит в коротких абзацах прямо над таблицей (до шести). Объединённая ячейка даёт текст один раз (на остальных местах —
    пустые ячейки, графы не съезжают). До v0.63 все таблицы шли после всего текста с местом «таблица K» и без подписи —
    программа не могла связать таблицу тома DOCX с её названием и периодом; такой индекс читается, как раньше."""
    try:
        import docx  # python-docx
    except Exception as e:  # pragma: no cover
        raise RuntimeError("Не установлен python-docx") from e
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    d = docx.Document(str(path))
    pages: list[Page] = []
    buf: list[str] = []
    recent: list[str] = []      # последние непустые абзацы перед таблицей (подпись)
    para_idx = 0
    ti = 0
    w_p, w_tbl = qn("w:p"), qn("w:tbl")
    for el in d.element.body.iterchildren():
        if el.tag == w_p:
            para_idx += 1
            t = (Paragraph(el, d).text or "").strip()
            if t:
                buf.append(t)
                recent = (recent + [t])[-6:]
            # группируем по ~1500 символов в одну «единицу»
            if sum(len(x) for x in buf) > 1500:
                pages.append({"loc": f"абз. ~{para_idx}", "text": "\n".join(buf), "is_table": False})
                buf = []
        elif el.tag == w_tbl:
            ti += 1
            rows, n_head = _docx_table_rows(el)
            lines = [_row_line(r) for r in rows]
            keep = [k for k, ln in enumerate(lines) if ln.strip()]
            if not keep:
                recent = []
                continue
            if buf:             # текст до таблицы — отдельной единицей: таблица встаёт на своё место
                pages.append({"loc": f"абз. ~{para_idx}", "text": "\n".join(buf), "is_table": False})
                buf = []
            cap = _caption_of(recent)
            head = [lines[k] for k in keep if k < n_head]
            unit: Page = {"loc": f"абз. ~{max(para_idx, 1)} (таблица {ti})",
                          "text": "\n".join(([cap] if cap else []) + [lines[k] for k in keep]), "is_table": True}
            glue = _glue_header(cap, head)
            if glue:
                unit["header"] = glue
            pages.append(unit)
            recent = []
    if buf:
        pages.append({"loc": f"абз. ~{para_idx}", "text": "\n".join(buf), "is_table": False})
    return pages


def extract_xlsx(path: Path) -> list[Page]:
    try:
        import openpyxl
    except Exception as e:  # pragma: no cover
        raise RuntimeError("Не установлен openpyxl") from e
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    pages: list[Page] = []
    for ws in wb.worksheets:
        rows = []
        for row in ws.iter_rows(values_only=True):
            # None → "" (НЕ выбрасываем): пустая ячейка должна сохранить позицию
            # колонки, иначе значения съезжают под чужие заголовки и рвётся
            # связка «код → вещество → значение» (аудит; в remarks.py так и было)
            cells = ["" if c is None else str(c) for c in row]
            while cells and cells[-1] == "":
                cells.pop()
            if cells:
                rows.append(" | ".join(cells))
        if rows:
            # бьём большие листы на куски
            chunk: list[str] = []
            for r in rows:
                chunk.append(r)
                if sum(len(x) for x in chunk) > 1800:
                    pages.append({"loc": f"лист '{ws.title}'", "text": "\n".join(chunk), "is_table": True})
                    chunk = []
            if chunk:
                pages.append({"loc": f"лист '{ws.title}'", "text": "\n".join(chunk), "is_table": True})
    wb.close()
    return pages


def extract_file(path: Path, *, ocr: bool = True, min_text_chars: int = 200,
                 lang: str = "rus+eng", max_pages: int = 0) -> list[Page]:
    """Диспетчер по расширению. .doc/.xls (старые бинарные) — мягко предупреждаем."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return extract_pdf(path, ocr=ocr, min_text_chars=min_text_chars, lang=lang,
                           max_pages=max_pages)
    if ext == ".docx":
        return extract_docx(path)
    if ext in (".xlsx", ".xlsm"):
        return extract_xlsx(path)
    if ext in (".txt", ".md", ".csv"):
        try:
            raw = path.read_bytes()
            try:
                txt = raw.decode("utf-8")
            except UnicodeDecodeError:
                # ANSI/cp1251 — дефолт русской Windows (Блокнот, CSV из Excel).
                # Раньше файл читался как utf-8 с errors="ignore", и ВСЯ кириллица
                # молча выбрасывалась — документ индексировался пустышкой (аудит).
                txt = raw.decode("cp1251", errors="replace")
            return [{"loc": "файл", "text": txt, "is_table": ext == ".csv"}]
        except Exception:
            return []
    if ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"):
        # фото/скан листа (ТЗ 27.07: «данные из исходников в формате jpg») — OCR.
        # TIFF бывает МНОГОСТРАНИЧНЫМ (сканер так сохраняет том целиком) —
        # распознаём каждый кадр, а не только первый (ревью)
        if not ocr:
            return []
        try:
            import io as _io
            from PIL import Image, ImageSequence
            pages_out: list[Page] = []
            with Image.open(str(path)) as im:
                frames = list(ImageSequence.Iterator(im))
                for fi, frame in enumerate(frames, start=1):
                    buf = _io.BytesIO()
                    frame.convert("RGB").save(buf, format="PNG")
                    txt = _ocr_page(buf.getvalue(), lang)
                    if txt.strip():
                        loc = (f"стр. {fi}" if len(frames) > 1 else "изображение")
                        pages_out.append({"loc": loc, "text": txt, "is_table": False})
            return pages_out
        except Exception as e:  # noqa: BLE001
            print(f"[loaders] OCR изображения {path.name}: {e}", flush=True)
            return []
    if ext == ".xml":
        # XML (ТЗ 27.07): вытаскиваем текст и атрибуты, теги отбрасываем —
        # для поиска важно содержимое, а не разметка
        try:
            import xml.etree.ElementTree as ET
            root = ET.fromstring(path.read_bytes())
            parts: list[str] = []
            for el in root.iter():
                for v in el.attrib.values():
                    if v and str(v).strip():
                        parts.append(str(v).strip())
                if el.text and el.text.strip():
                    parts.append(el.text.strip())
                if el.tail and el.tail.strip():   # текст ПОСЛЕ вложенного тега (ревью)
                    parts.append(el.tail.strip())
            txt = "\n".join(parts)
            return ([{"loc": "xml", "text": txt, "is_table": False}]
                    if txt.strip() else [])
        except Exception as e:  # noqa: BLE001
            print(f"[loaders] XML {path.name}: {e}", flush=True)
            return []
    if ext in (".doc", ".xls"):
        # старые форматы требуют конвертации (LibreOffice/textract) — вне MVP
        raise RuntimeError(
            f"Формат {ext} не поддерживается напрямую. Сконвертируйте в "
            f"{'docx' if ext == '.doc' else 'xlsx'} (например, через MS Office/LibreOffice)."
        )
    raise RuntimeError(f"Неизвестный тип файла: {ext}")


SUPPORTED_EXT = {".pdf", ".docx", ".xlsx", ".xlsm", ".txt", ".md", ".csv",
                 ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".xml"}


# ───────────── v0.63 (C-09, C-06 ч. 2): таблицы DOCX и PDF — общие части ─────────────
TABLE_CAPTION_MAX = 400            # предел длины подписи, которая ставится первой строкой таблицы
TABLE_GLUE_CAPTION_MAX = 200       # … и в шапке, приклеиваемой к продолжениям разрезанной таблицы
TABLE_GLUE_MAX = 600               # предел длины всей приклейки (подпись + строки шапки)
_T_CAPTION_RX = re.compile(r"^\s*(?:Таблица\s*(?:№\s*)?\d|(?:Продолжение|Окончание)\s+таблицы\s*(?:№\s*)?\d)", re.I)
_T_NUMLIKE_RX = re.compile(r"[\d\s.,;:%+\-–—/()]*")
_T_LETTER_RX = re.compile(r"[^\W\d_]")
_T_HYPH_END_RX = re.compile(r"[А-Яа-яЁёA-Za-z]-$")
_T_LOWER_START_RX = re.compile(r"[а-яёa-z]")
_T_EXP_END_RX = re.compile(r"\d[.,]\d+[eE][-+]?$")          # «7,3787000E-» — число с порядком оборвано переносом
_T_DIGIT_START_RX = re.compile(r"\d")
_T_SPACE_RX = re.compile(r"\s+")


def _join_lines(parts: list[str]) -> str:
    """Строки одной ячейки / подписи в одну: перенос «стро-» + «ительных» склеивается (как ue._dehyphen_join), число
    с порядком «7,3787000E-» + «09» — тоже (как ue._join_broken_exponents)."""
    out: list[str] = []
    for p in parts:
        p = (p or "").strip()
        if not p:
            continue
        tail = out[-1][-40:] if out else ""
        if tail and _T_EXP_END_RX.search(tail) and _T_DIGIT_START_RX.match(p):
            out[-1] += p
        elif tail and _T_HYPH_END_RX.search(tail) and _T_LOWER_START_RX.match(p):
            out[-1] = out[-1][:-1] + p
        else:
            out.append(p)
    return _T_SPACE_RX.sub(" ", " ".join(out)).strip()


def _row_line(cells: list) -> str:
    """Строка таблицы «ячейка | ячейка | …»: место объединённой ячейки (None) — пустая ячейка; пустой хвост убран."""
    cs = [_T_SPACE_RX.sub(" ", c or "").strip() for c in cells]
    while cs and not cs[-1]:
        cs.pop()
    return " | ".join(cs)


def _caption_of(recent: list[str]) -> str:
    """Подпись таблицы из непустых строк прямо над ней (до шести): от ближайшей строки «Таблица N …» («Продолжение
    таблицы N») до таблицы. Между подписью и таблицей — только короткие строки названия; нет строки «Таблица N» —
    подписи нет."""
    rec = [r for r in (recent or []) if (r or "").strip()][-6:]
    for k in range(len(rec) - 1, -1, -1):
        if _T_CAPTION_RX.match(rec[k]):
            tail = rec[k:]
            if len(tail[0]) > TABLE_CAPTION_MAX * 3 // 2 or any(len(x) > 300 for x in tail[1:]):
                return ""          # абзац текста, начатый словами «Таблица N …», или текст между подписью и таблицей
            cap = _join_lines(tail)
            return cap if len(cap) <= TABLE_CAPTION_MAX else cap[:TABLE_CAPTION_MAX].rsplit(" ", 1)[0] + " …"
    return ""


def _header_like(rows: list[list]) -> bool:
    """Строки шапки: не меньше двух непустых ячеек со словами и ни одной ячейки-числа («0,0780000», «12», «–»)."""
    cells = [(c or "").strip() for r in rows for c in r if (c or "").strip()]
    if sum(1 for c in cells if _T_LETTER_RX.search(c)) < 2:
        return False
    return not any(_T_NUMLIKE_RX.fullmatch(c) for c in cells)


def _glue_header(cap: str, head_lines: list[str]) -> str:
    """Что приклеить к продолжению разрезанной таблицы (chunking.build_chunks): подпись (коротко) + строки шапки."""
    head = [h for h in head_lines if h.strip()]
    if not head:
        return ""
    c = (cap or "").strip()
    if len(c) > TABLE_GLUE_CAPTION_MAX:
        c = c[:TABLE_GLUE_CAPTION_MAX].rsplit(" ", 1)[0] + " …"
    glue = "\n".join(([c] if c else []) + head)
    return glue if len(glue) <= TABLE_GLUE_MAX else ""


# ───────────── v0.63 (C-09): таблица DOCX ─────────────
def _docx_cell_text(tc) -> str:
    """Текст ячейки: её абзацы через пробел (перевод строки внутри ячейки рвал бы строку таблицы); вложенная таблица —
    следом, её строки через «; », ячейки через « / » (раньше вложенные таблицы не читались вовсе)."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    parts: list[str] = []
    for ch in tc.iterchildren():
        if ch.tag == qn("w:p"):
            # перевод строки внутри абзаца ячейки (w:br) — тоже граница строки: «7,3787000E-» ⏎ «09»
            parts += [x for x in (_T_SPACE_RX.sub(" ", s).strip() for s in (Paragraph(ch, None).text or "").split("\n")) if x]
        elif ch.tag == qn("w:tbl"):
            rows, _n = _docx_table_rows(ch)
            inner = "; ".join(" / ".join(c for c in (x or "" for x in r) if c.strip()) for r in rows)
            if inner.strip(" ;"):
                parts.append(inner.strip(" ;"))
    return _join_lines(parts)


def _docx_table_rows(tbl) -> tuple[list[list], int]:
    """Таблица Word (элемент w:tbl) → (строки [ячейка | None, …], число строк шапки). Ячейка, объединённая по
    горизонтали (gridSpan), даёт текст один раз и None на остальных местах; продолжение объединения по вертикали
    (vMerge) — None. Шапка — строки с признаком «повторять как заголовок» либо первая строка с её объединёнными по
    вертикали продолжениями, если в них только названия граф (_header_like); иначе 0 (шапку ищет chunking.table_header)."""
    from docx.oxml.ns import qn
    w_tr, w_tc, w_val = qn("w:tr"), qn("w:tc"), qn("w:val")
    rows: list[list] = []
    marked = 0                 # строк подряд с начала с признаком w:tblHeader
    span_end = 0               # до какой строки тянутся ячейки первой строки, объединённые по вертикали
    open_cols: set[int] = set()
    for ri, tr in enumerate(tbl.iterchildren(w_tr)):
        row: list = []
        tr_pr = tr.find(qn("w:trPr"))
        if tr_pr is not None:
            gb = tr_pr.find(qn("w:gridBefore"))
            if gb is not None and str(gb.get(w_val) or "").isdigit():
                row += [None] * int(gb.get(w_val))
            if tr_pr.find(qn("w:tblHeader")) is not None and marked == ri:
                marked = ri + 1
        cont_cols: set[int] = set()
        for tc in tr.iterchildren(w_tc):
            span, vm = 1, None
            tc_pr = tc.find(qn("w:tcPr"))
            if tc_pr is not None:
                gs = tc_pr.find(qn("w:gridSpan"))
                if gs is not None and str(gs.get(w_val) or "").isdigit():
                    span = max(1, int(gs.get(w_val)))
                v = tc_pr.find(qn("w:vMerge"))
                if v is not None:
                    vm = str(v.get(w_val) or "continue")
            col = len(row)
            if vm == "continue":
                row += [None] * span
                cont_cols.add(col)
            else:
                row += [_docx_cell_text(tc)] + [None] * (span - 1)
                if vm == "restart" and ri == 0:
                    open_cols.add(col)
        if ri > 0 and open_cols:
            open_cols &= cont_cols
            if open_cols:
                span_end = ri
        rows.append(row)
    n_head = marked or (span_end + 1 if rows else 0)
    if n_head == 1 and len(rows) > 2 and any(c is None for c in rows[0]) and _header_like(rows[:2]):
        n_head = 2             # под объединённой по горизонтали ячейкой шапки — строка подзаголовков
    n_head = min(n_head, 4, max(0, len(rows) - 1))
    if n_head and not _header_like(rows[:n_head]):
        n_head = 0
    return rows, n_head


# ───────────── v0.63 (C-06, вторая часть): таблицы страниц PDF с восстановленной кодировкой шрифта ─────────────
# На таких страницах pdfplumber отдаёт ячейки как «(cid:20)(cid:25)…», и таблицы в индекс не попадали: у томов ООС
# Опочки — вся основная часть (ИИ видел числа таблиц без названий граф). Сетку таблицы находит PyMuPDF (find_tables —
# по линиям), текст ячейки собирается из слов страницы по их центрам (собственный table.extract() теряет строки шапки и
# длинных ячеек) и проходит то же восстановление кодировки, что текст страницы. Рамка листа и штамп отбрасываются.
# Ненадёжный результат — таблица НЕ выдаётся, страница остаётся как раньше: слово внутри таблицы не попало ни в одну
# ячейку или лежит поперёк границы граф; текст ячейки перешёл в соседнюю строку таблицы; меньше двух граф или строк; строка штампа; шапки нет (и это не продолжение
# таблицы предыдущей страницы с той же сеткой граф). Текст страницы не меняется никогда.
PDF_TABLE_MAX_DRAWINGS = 20000     # страница-чертёж (десятки тысяч линий): сетку таблиц не ищем
PDF_TABLE_BUDGET_S = 900.0         # предел времени поиска таблиц на один файл; дальше страницы — без таблиц сетки
_PDF_EDGE_WORD_RX = re.compile(r"^(?:\d{1,4}|\.+)$")            # номер листа и точки рамки — не текст над/под таблицей


def _pdf_word_lines(ws: list) -> list[list]:
    """Слова → строки (сверху вниз). Слово начинает новую строку, если его середина ниже середины строки больше чем на
    0,45 высоты (большей из двух: надстрочный знак «м³» остаётся в своей строке)."""
    lines: list[list] = []
    cy = h = 0.0
    for w in sorted(ws, key=lambda w: ((w[1] + w[3]) / 2.0, w[0])):
        y = (w[1] + w[3]) / 2.0
        if not lines or y - cy > max(2.5, 0.45 * max(h, w[3] - w[1])):
            lines.append([w])
            cy, h = y, w[3] - w[1]
        else:
            lines[-1].append(w)
            h = max(h, w[3] - w[1])
    return lines


def _pdf_text_spilled(rows: list[list]) -> bool:
    """В ячейке закрывается скобка, которой в этой ячейке не открывали, а в ячейке над ней (та же графа) скобка осталась
    открытой: «Углерода оксид (Углерод окись; углерод моноокись; угарный» / «) Метан» — текст верхней ячейки не
    поместился в свою строку и напечатан в следующей. Хвост строки, разорванной страницей («метиленоксид)» в первой
    строке таблицы), сюда не относится: над ним в таблице открытой скобки нет."""
    def closes_foreign(s: str) -> bool:
        depth = 0
        for ch in s:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth < 0:
                    return True
        return False

    for r in range(1, len(rows)):
        for c, cur in enumerate(rows[r]):
            up = rows[r - 1][c] if c < len(rows[r - 1]) else None
            if cur and up and up.count("(") > up.count(")") and closes_foreign(cur):
                return True
    return False


def _pdf_cell_text(ws: list, decode) -> str:
    """Слова одной ячейки → текст: строки сверху вниз, слова слева направо, переносы склеены."""
    if not ws:
        return ""
    return _join_lines([decode(" ".join(str(x[4]) for x in sorted(ln, key=lambda x: x[0]))) for ln in _pdf_word_lines(ws)])


def _pdf_text_lines(ws: list, decode) -> list[tuple[float, float, str]]:
    """Слова → строки (верх, низ, текст) сверху вниз."""
    return [(min(x[1] for x in ln), max(x[3] for x in ln), decode(" ".join(str(x[4]) for x in sorted(ln, key=lambda x: x[0]))))
            for ln in _pdf_word_lines(ws)]


def pdf_page_tables(page, decode=None, why: list | None = None) -> list[dict]:
    """Таблицы страницы PDF (fitz.Page) по линиям сетки, сверху вниз: [{"rows": [[текст | None, …], …] (None — место
    объединённой ячейки), "ncol", "head" (строк шапки; 0 — шапки нет), "caption", "bbox", "xs" (границы граф),
    "first" / "last" (над / под таблицей на странице нет текста), "cells" (строка, графа, рамка ячейки)}]. Рамка листа, штамп и ненадёжные таблицы не
    возвращаются (см. комментарий выше); страница с поворотом, сбой библиотеки → []. why — список, куда дописываются
    причины отказа (для проверок): (причина, рамка таблицы)."""
    decode = decode or (lambda s: s)

    def no(reason: str, bb=None) -> None:
        if why is not None:
            why.append((reason, bb))

    try:
        if int(getattr(page, "rotation", 0) or 0) != 0:
            no("страница с поворотом")
            return []
        found = page.find_tables()
        tabs = list(getattr(found, "tables", None) or [])
        if not tabs:
            return []
        words = [w for w in (page.get_text("words") or []) if str(w[4]).strip()]
        pw, ph = float(page.rect.width), float(page.rect.height)
    except Exception as e:  # noqa: BLE001 — библиотека не справилась со страницей: остаётся текст страницы, как раньше
        no(f"сбой библиотеки: {type(e).__name__}")
        return []
    from .chunking import _STAMP_WORD_RX
    body = (0.0, 0.0, pw, ph)
    cand: list[tuple] = []
    for t in tabs:
        try:
            bb = tuple(float(v) for v in t.bbox)
            nrow, ncol = int(t.row_count), int(t.col_count)
            cells = [(ri, ci, tuple(float(v) for v in c)) for ri, row in enumerate(t.rows)
                     for ci, c in enumerate(row.cells) if c is not None]
        except Exception:  # noqa: BLE001
            continue
        if not cells:
            continue
        big = max(cells, key=lambda c: (c[2][2] - c[2][0]) * (c[2][3] - c[2][1]))[2]
        if (big[2] - big[0]) * (big[3] - big[1]) >= 0.5 * pw * ph:
            body = big                         # рамка листа: её большая ячейка — поле страницы, остальное — штамп
            no("рамка листа", bb)
            continue
        cand.append((bb, nrow, ncol, cells))

    def center(w):
        return (w[0] + w[2]) / 2.0, (w[1] + w[3]) / 2.0

    def inside(w, r, eps=1.0):
        cx, cy = center(w)
        return r[0] - eps <= cx <= r[2] + eps and r[1] - eps <= cy <= r[3] + eps

    body_words = [w for w in words if inside(w, body, 0.0)]
    free = [w for w in body_words if not any(inside(w, c[0]) for c in cand)]
    out: list[dict] = []
    for bb, nrow, ncol, cells in sorted(cand, key=lambda c: c[0][1]):
        if nrow < 2 or ncol < 2 or any(ci >= ncol or ri >= nrow for ri, ci, _r in cells):
            no("меньше двух строк или граф", bb)
            continue
        cx0, cy0 = (bb[0] + bb[2]) / 2.0, (bb[1] + bb[3]) / 2.0
        if not (body[0] <= cx0 <= body[2] and body[1] <= cy0 <= body[3]):
            no("вне поля страницы (штамп)", bb)
            continue                           # таблица вне поля страницы — часть штампа
        grid: dict[tuple[int, int], list] = {}
        bad = False
        for w in words:
            if not inside(w, bb):
                continue
            cx, cy = center(w)
            hit = next(((ri, ci, r) for ri, ci, r in cells if r[0] <= cx <= r[2] and r[1] <= cy <= r[3]), None)
            if hit is None or w[0] < hit[2][0] - 2.5 or w[2] > hit[2][2] + 2.5:
                bad = True                     # слово вне ячеек или поперёк границы граф — сетка определена неверно
                break
            grid.setdefault((hit[0], hit[1]), []).append(w)
        if bad:
            no("слово вне ячеек или поперёк границы граф", bb)
            continue
        rows: list[list] = [[None] * ncol for _ in range(nrow)]
        for ri, ci, _r in cells:
            rows[ri][ci] = _pdf_cell_text(grid.get((ri, ci)) or [], decode)
        if _pdf_text_spilled(rows):
            # текст не поместился в свою строку таблицы и напечатан в следующей («…моноокись; угарный» / «) Метан») —
            # в самом PDF ячейки перепутаны: таблица недостоверна
            no("текст ячейки перешёл в соседнюю строку таблицы", bb)
            continue
        lines = [_row_line(r) for r in rows]
        if sum(1 for ln in lines if ln.count("|") >= 1) < 2:
            no("меньше двух строк с двумя ячейками", bb)
            continue
        if any(len(_STAMP_WORD_RX.findall(ln)) >= 2 for ln in lines):
            no("строка штампа", bb)
            continue                           # строка штампа («Изм | Кол.уч | Лист | № док. | Подп. | Дата»)
        # шапка: строки, которые перекрывает самая высокая ячейка первой строки (объединение по вертикали);
        # строка-название во всю ширину над шапкой входит в шапку
        tops: dict[int, float] = {}
        bottoms: dict[int, float] = {}
        for ri, _ci, r in cells:
            tops[ri] = min(tops.get(ri, r[1]), r[1])
            bottoms[ri] = max(bottoms.get(ri, r[3]), r[3])
        h0 = 0
        while h0 < min(2, nrow - 2) and sum(1 for c in rows[h0] if (c or "").strip()) == 1 \
                and sum(1 for c in rows[h0] if c is not None) == 1:
            h0 += 1
        hb = bottoms.get(h0, bb[1])
        n_head = h0
        while n_head < nrow and tops.get(n_head, hb) < hb - 1.5:
            n_head += 1
        if n_head == h0 + 1 and n_head < nrow - 1 and any(c is None for c in rows[h0]) \
                and _header_like(rows[h0:n_head + 1]):
            n_head += 1                        # под объединённой по горизонтали ячейкой шапки — строка подзаголовков
        n_head = min(n_head, h0 + 3, nrow - 1)
        if n_head <= h0 or not _header_like(rows[h0:n_head]):
            n_head = 0
        above = [w for w in body_words if center(w)[1] < bb[1] and not inside(w, bb)
                 and not _PDF_EDGE_WORD_RX.match(decode(str(w[4])))]
        below = [w for w in body_words if center(w)[1] > bb[3] and not inside(w, bb)
                 and not _PDF_EDGE_WORD_RX.match(decode(str(w[4])))]
        prev_bottom = max((c[0][3] for c in cand if c[0][3] <= bb[1] + 1.0), default=body[1])
        cap_lines = _pdf_text_lines([w for w in free if prev_bottom < center(w)[1] < bb[1]], decode)
        near: list[str] = []
        edge = bb[1]
        for y0, y1, txt in reversed(cap_lines[-8:]):
            if edge - y1 > 2.2 * max(8.0, y1 - y0):
                break                          # разрыв: выше — уже другой абзац
            near.insert(0, txt)
            edge = y0
            if _T_CAPTION_RX.match(txt):
                break
        cap = ""
        if near and _T_CAPTION_RX.match(near[0]) and len(near) <= 6:
            cap = _join_lines(near)
            if len(cap) > TABLE_CAPTION_MAX:
                cap = cap[:TABLE_CAPTION_MAX].rsplit(" ", 1)[0] + " …"
        xs: list[float] = []                   # границы граф (значения ближе 1,5 пункта — одна граница)
        for x in sorted({r[0] for _ri, _ci, r in cells} | {r[2] for _ri, _ci, r in cells}):
            if not xs or x - xs[-1] > 1.5:
                xs.append(round(x, 1))
        out.append({"rows": rows, "ncol": ncol, "head": n_head, "caption": cap, "bbox": bb, "xs": xs,
                    "first": not above, "last": not below, "cells": cells})
    return out


def _same_grid(a: list, b: list, tol: float = 2.0) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


class _PdfGridTables:
    """Таблицы сетки по страницам одного PDF: единицы «стр. N (таблица)» (units), связь частей таблицы через страницу
    (часть без шапки на следующей странице с той же сеткой граф получает шапку и подпись начала), предел времени."""

    def __init__(self, name: str):
        self.name = name
        self.units: dict[int, list[Page]] = {}
        self.spent = 0.0
        self.off = False
        self.carry: dict | None = None
        self.stat = {"pages": 0, "tables": 0, "no_header": 0}

    def add(self, page, i: int) -> None:
        if self.off:
            return
        import time as _time
        t0 = _time.perf_counter()
        try:
            try:
                import fitz
                getattr(fitz, "no_recommend_layout", lambda: None)()   # без совета библиотеки в журнале индексации
            except Exception:  # noqa: BLE001
                pass
            heavy = False
            try:
                heavy = len(page.get_cdrawings()) > PDF_TABLE_MAX_DRAWINGS
            except Exception:  # noqa: BLE001
                heavy = False
            tabs = [] if heavy else pdf_page_tables(page, decode_garbled_text)
        except Exception as e:  # noqa: BLE001
            print(f"[loaders] таблицы стр. {i} в {self.name}: {type(e).__name__}: {str(e)[:160]}", flush=True)
            tabs = []
        self.stat["pages"] += 1
        prev = self.carry if (self.carry and self.carry["page"] == i - 1) else None
        self.carry = None
        got: list[Page] = []
        last_ok: dict | None = None
        for k, t in enumerate(tabs):
            lines = [_row_line(r) for r in t["rows"]]
            head = [ln for ln in lines[:t["head"]] if ln.strip()]
            cap, start = t["caption"], i
            cont = bool(prev and k == 0 and t["first"] and t["ncol"] == prev["ncol"] and _same_grid(t["xs"], prev["xs"]))
            body_lines = [ln for ln in lines[t["head"]:] if ln.strip()]
            if cont and head != prev["head"]:
                # продолжение без повтора шапки: «шапкой» показалась первая строка данных из одних слов
                head, body_lines = [], [ln for ln in lines if ln.strip()]
            if not head:
                if not cont:
                    self.stat["no_header"] += 1
                    last_ok = None
                    continue                   # шапки нет и это не продолжение — таблицу не выдаём
                head = list(prev["head"])
            if cont:
                start = prev["start"]
                if not cap:
                    cap = f"Продолжение таблицы (начало на стр. {start})" + (f": {prev['caption']}" if prev["caption"] else "")
            if not body_lines:
                last_ok = None
                continue
            unit: Page = {"loc": f"стр. {i} (таблица)", "text": "\n".join(([cap] if cap else []) + head + body_lines),
                          "is_table": True, "origin": "grid"}     # таблица повторяет текст своей страницы
            glue = _glue_header(cap, head)
            if glue:
                unit["header"] = glue
            got.append(unit)
            self.stat["tables"] += 1
            last_ok = {"page": i, "ncol": t["ncol"], "xs": t["xs"], "head": head, "start": start,
                       "caption": (prev["caption"] if cont and not t["caption"] else t["caption"]), "last": t["last"]}
            if k < len(tabs) - 1:
                last_ok = None
        if got:
            self.units[i] = got
        if last_ok and last_ok["last"]:
            self.carry = last_ok
        self.spent += _time.perf_counter() - t0
        if self.spent > PDF_TABLE_BUDGET_S:
            self.off = True
            print(f"[loaders] {self.name}: поиск таблиц по линиям остановлен на стр. {i} — занял больше "
                  f"{int(PDF_TABLE_BUDGET_S // 60)} мин; дальше страницы индексируются как раньше, только текстом", flush=True)
