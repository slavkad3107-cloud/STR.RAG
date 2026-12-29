"""Извлечение текста из файлов ПД (PDF/DOCX/DOC/XLSX/XLS/TXT).

Учтены замечания ревью:
  * PDF открываем ОДИН раз (а не на каждой странице);
  * OCR запускаем, если текста на странице меньше порога (по умолчанию 200
    символов) — «многие сканы дают мусорный текст»;
  * тяжёлые библиотеки импортируем лениво.

Возвращаемая единица — «страница» документа:
  {"loc": "стр. 12" | "лист 'Расчёт'" | "абз. 40", "text": "...", "is_table": bool}
loc нужен для провенанса «Источник: файл, страница».
Таблицы (v0.63): PDF — «стр. 12 (таблица)», DOCX — «абз. ~40 (таблица 3)» (абзац перед таблицей и её номер в документе;
вложенная в ячейку таблица — «таблица 3.1»);
первая строка текста таблицы — её подпись («Таблица N …»), если она найдена над таблицей. Необязательное поле
"header" — подпись и строки шапки таблицы: нарезка приклеивает их к продолжениям разрезанной таблицы.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import shutil
import threading
from pathlib import Path

Page = dict  # {"loc": str, "text": str, "is_table": bool}


class ScannedPages(list):
    """Оценка полноты сканов. Номер относится к странице файла, а не к листу в штампе."""

    def __init__(self, total_pages: int, kind: str = "PDF"):
        super().__init__()
        self.kind = kind
        self.total_pages = total_pages
        self.unread_pages: dict[int, str] = {}

    def problem(self) -> str:
        if not self.unread_pages:
            return ""
        nums = sorted(self.unread_pages)
        short = ", ".join(str(n) for n in nums[:12]) + ("…" if len(nums) > 12 else "")
        reasons = set(self.unread_pages.values())
        hints = []
        if "limit" in reasons:
            hints.append("увеличьте лимит страниц")
        if "disabled" in reasons:
            hints.append("включите OCR")
        if "render" in reasons:
            hints.append("проверьте открытие страниц файла")
        if "ocr" in reasons:
            hints.append("проверьте распознавание OCR и языковые модели")
        return (f"{self.kind} прочитан не полностью. Пропущено {len(nums)} из {self.total_pages} стр. "
                f"(стр. {short}). Пожалуйста, " + ", ".join(hints) + ".")

    def require_complete(self) -> None:
        if self.unread_pages:
            raise RuntimeError(self.problem())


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


def _local_tessdata(lang: str) -> Path | None:
    """Модели из локальной установки STR.RAG. Сеть и глобальные настройки Tesseract не нужны."""
    from ..paths import data_root
    folder = data_root() / "models" / "tessdata"
    names = lang.split("+")
    if all(re.fullmatch(r"[a-zA-Z0-9_]+", n) and (folder / f"{n}.traineddata").is_file() for n in names):
        return folder
    return None


def _external_ocr() -> bool:
    try:
        import pytesseract
        return bool(shutil.which(pytesseract.pytesseract.tesseract_cmd))
    except Exception:  # noqa: BLE001 — встроенный движок не зависит от pytesseract
        return False


def _ocr_png_local(pix_bytes: bytes, lang: str, folder: Path) -> str:
    """Встроенный Tesseract в PyMuPDF. Используем уже отрисованный PNG без второго рендера."""
    import fitz
    pix = fitz.Pixmap(pix_bytes)
    if pix.alpha:
        pix = fitz.Pixmap(pix, 0)
    if pix.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    data = pix.pdfocr_tobytes(compress=False, language=lang, tessdata=str(folder))
    with fitz.open("pdf", data) as doc:
        return doc[0].get_text("text") or ""


def _ocr_page(pix_bytes: bytes, lang: str) -> str:
    key = hashlib.sha256(lang.encode("utf-8") + b"\x00" + pix_bytes).hexdigest()
    cached = _ocr_cache_get(key)
    if cached:
        return cached
    folder = _local_tessdata(lang)
    try:
        if folder and not _external_ocr():
            txt = _ocr_png_local(pix_bytes, lang, folder)
        else:
            import io
            from PIL import Image
            import pytesseract
            with Image.open(io.BytesIO(pix_bytes)) as img:
                options = {"config": f'--tessdata-dir "{folder}"'} if folder else {}
                txt = pytesseract.image_to_string(img, lang=lang, **options) or ""
    except Exception as e:  # noqa: BLE001
        # v0.62, D-07: сбой распознавания — в журнал индексации (один раз за процесс), а не молча
        global _OCR_WARNED
        if not _OCR_WARNED:
            _OCR_WARNED = True
            print(f"[loaders] распознавание (OCR) не работает: {type(e).__name__}: {str(e)[:200]}", flush=True)
        return ""
    if txt.strip():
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

    Реальный случай (тома ООС проекта ПРИМЕР): PDF отдаёт «(cid:20)(cid:25)» и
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
    # ПРИМЕРА с 80 % мусора проходили как «нормальный текст» (06.09.2026)
    ext = len(_re.findall(r"[ƀ-˿]", t))
    cyr = len(_re.findall(r"[а-яА-ЯёЁ]", t))
    letters = len(_re.findall(r"[^\W\d_]", t, _re.UNICODE)) or 1
    if ext / letters > 0.08 and ext > cyr * 0.5:
        return True
    return False


def _ocr_key(text: str) -> str:
    return "".join(c for c in text.casefold() if c.isalnum())


def _bad_layer(text: str) -> bool:
    return is_garbled(text) or _ipa_ratio(text) > 0.05 or text.count("(cid:") >= 3


def _needs_scan_text(page, text: str) -> bool:
    """Скан без текста либо с коротким колонтитулом. Пустая страница и логотип не требуют OCR."""
    try:
        images = page.get_image_info()
        if not text.strip():
            return bool(images)
        area = page.rect.width * page.rect.height
        # Несколько полос растрового изображения на листе тоже встречаются.
        covered = sum(max(0, x1 - x0) * max(0, y1 - y0)
                      for x0, y0, x1, y1 in (i["bbox"] for i in images))
        return area > 0 and covered >= 0.5 * area
    except Exception:  # noqa: BLE001 — неопределённую пустую страницу проверяем как скан
        return not text.strip()


def extract_pdf(path: Path, *, ocr: bool = True, min_text_chars: int = 200,
                lang: str = "rus+eng", max_pages: int = 0) -> ScannedPages:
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
    pages = ScannedPages(total)
    embedded = bool(ocr and _local_tessdata(lang) and not _external_ocr())
    page_text: dict[int, str] = {}
    ocr_jobs: list[tuple[int, bytes]] = []
    empty_text_pages: set[int] = set()  # чистые сканы (нет текстового слоя вовсе)
    decoded_pages: set[int] = set()     # страницы с восстановленной кодировкой шрифта
    grid_tables = _PdfGridTables(path.name)   # v0.63: таблицы таких страниц по линиям сетки (PyMuPDF)

    def accept_ocr(num: int, found: str) -> None:
        found_key = _ocr_key(found)
        if not found_key or _bad_layer(found):
            return
        old = page_text[num].strip()
        if num in pages.unread_pages and old and not _bad_layer(old):
            # Скан с текстовым штампом. Совпадение одного штампа не подтверждает чтение листа.
            old_key = _ocr_key(old)
            if found_key in old_key:
                return
            if old_key not in found_key:
                found = old + "\n" + found
        if _bad_layer(old) or len(found.strip()) > len(old):
            page_text[num] = found
        pages.unread_pages.pop(num, None)

    try:
        for i, page in enumerate(doc, start=1):
            # защита от «зависания» на гигантских сканах: не рендерим больше лимита
            if max_pages > 0 and i > max_pages:
                pages.unread_pages.update((pg, "limit") for pg in range(i, total + 1))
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
            short = len(text.strip()) < min_text_chars
            required = _bad_layer(text) or ((short or not text.strip()) and _needs_scan_text(page, text))
            if required:
                pages.unread_pages[i] = "ocr" if ocr else "disabled"
            # Короткий лист без растров может содержать контуры букв вместо текста.
            # Делаем прежнюю попытку OCR, не считая ошибкой отсутствие текста на пустом листе.
            if ocr and (required or short):
                try:
                    pix = page.get_pixmap(dpi=200)
                    png = pix.tobytes("png")
                    if embedded:  # PyMuPDF не потокобезопасен. Не копим все PNG тома в памяти.
                        accept_ocr(i, _ocr_page(png, lang))
                    else:
                        ocr_jobs.append((i, png))
                except Exception as e:  # noqa: BLE001 — раньше молча глоталось
                    if required:
                        pages.unread_pages[i] = "render"
                    print(f"[loaders] рендер стр. {i} в {path.name}: {e}", flush=True)
    finally:
        doc.close()
    grid_tables.finish()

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
                accept_ocr(i, ocr_text)
                done += 1
                if done % 20 == 0:
                    print(f"[loaders] OCR {path.name}: {done}/{len(ocr_jobs)}…", flush=True)

    if pages.unread_pages:
        print(f"[loaders] {path.name}: {pages.problem()}", flush=True)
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
                if max_pages > 0 and i > max_pages:
                    break
                if i in empty_text_pages or i in decoded_pages:
                    # у страниц с битым шрифтом pdfplumber отдаёт ячейки как
                    # «(cid:20)(cid:25)…» — такие «таблицы» засоряли индекс
                    # (ПРИМЕР, 15.09: 150 битых чанков на том), а содержимое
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
        st = grid_tables.stat
        skipped = [f"{what}: {st[k]}" for k, what in (("no_header", "без шапки — не взято"),
                                                       ("no_title", "без подписи и текста над таблицей — не взято"),
                                                       ("limit", "страниц сверх предела линий или времени")) if st[k]]
        print(f"[loaders] {path.name}: страниц с восстановленной кодировкой шрифта {st['pages']}, таблиц по "
              f"линиям сетки {st['tables']}" + (f" ({'; '.join(skipped)})" if skipped else ""), flush=True)
    return pages


def extract_docx(path: Path) -> list[Page]:
    """Текст и таблицы DOCX в порядке документа (v0.63, C-09). Абзацы группируются по ~1500 знаков («абз. ~N» — номер
    последнего абзаца единицы), таблица стоит на своём месте между ними: «абз. ~N (таблица K)», N — абзац перед
    таблицей, K — номер таблицы в документе. Первая строка единицы-таблицы — её подпись («Таблица 3.4. Перечень …»),
    если она стоит в коротких абзацах прямо над таблицей (до шести). Объединённая ячейка даёт текст один раз (на остальных местах —
    пустые ячейки, графы не съезжают). До v0.63 все таблицы шли после всего текста с местом «таблица K» и без подписи —
    программа не могла связать таблицу тома DOCX с её названием и периодом; такой индекс читается, как раньше.

    Круг 2 (R63C-02): текст абзаца и ячейки собирается своим обходом (_docx_par_text) — с результатами полей (номер
    подписи, вставленной командой Word «Вставить название»), вставками режима исправлений, гиперссылками; удалённый в
    режиме исправлений текст не читается. Абзацы и таблицы внутри элементов управления содержимым читаются на своих
    местах. Большая таблица, вложенная в ячейку другой (таблица-«подложка»), — отдельная единица «таблица K.M»."""
    try:
        import docx  # python-docx
    except Exception as e:  # pragma: no cover
        raise RuntimeError("Не установлен python-docx") from e
    d = docx.Document(str(path))
    pages: list[Page] = []
    buf: list[str] = []
    recent: list[str] = []      # последние непустые абзацы перед таблицей (подпись)
    para_idx = 0
    ti = 0
    n_tab = n_cap = 0
    # текст абзацев — один раз; None — таблица. Подписи под таблицами (а не над) — свойство документа в целом
    blocks = [(el, _docx_par_text(el).strip() if el.tag == _W_P else None) for el in _docx_blocks(d.element.body)]
    texts = [t for _el, t in blocks]
    below = _docx_captions_below(texts)

    def emit(rows: list[list], n_head: int, cap: str, num: str) -> bool:
        nonlocal n_tab, n_cap
        lines = [_row_line(r) for r in rows]
        keep = [k for k, ln in enumerate(lines) if ln.strip()]
        if not keep:
            return False
        head = [lines[k] for k in keep if k < n_head]
        unit: Page = {"loc": f"абз. ~{max(para_idx, 1)} (таблица {num})",
                      "text": "\n".join(([cap] if cap else []) + [lines[k] for k in keep]), "is_table": True}
        glue = _glue_header(cap, head)
        if glue:
            unit["header"] = glue
        pages.append(unit)
        n_tab += 1
        n_cap += 1 if cap else 0
        return True

    for bi, (el, t) in enumerate(blocks):
        if t is not None:
            para_idx += 1
            if t:
                buf.append(t)
                recent = (recent + [t])[-6:]
            # группируем по ~1500 символов в одну «единицу»
            if sum(len(x) for x in buf) > 1500:
                pages.append({"loc": f"абз. ~{para_idx}", "text": "\n".join(buf), "is_table": False})
                buf = []
        else:
            ti += 1
            nested: list[dict] = []
            rows, n_head = _docx_table_rows(el, nested)
            if not any(_row_line(r).strip() for r in rows) and not nested:
                recent = []
                continue
            if buf:             # текст до таблицы — отдельной единицей: таблица встаёт на своё место
                pages.append({"loc": f"абз. ~{para_idx}", "text": "\n".join(buf), "is_table": False})
                buf = []
            cap = _docx_caption_under(texts, bi) if below else _caption_of(recent)
            own = emit(rows, n_head, cap, str(ti))
            for m, nt in enumerate(nested, start=1):
                # подпись вложенной таблицы — из абзацев её ячейки над ней; у таблицы-«подложки» без своего текста —
                # подпись, стоящая над подложкой
                emit(nt["rows"], nt["head"], _caption_of(nt["recent"]) or ("" if own else cap), f"{ti}.{m}")
            recent = []
    if buf:
        pages.append({"loc": f"абз. ~{para_idx}", "text": "\n".join(buf), "is_table": False})
    if n_tab:
        print(f"[loaders] {path.name}: таблиц Word {n_tab}, из них с подписью «Таблица N» "
              f"{'под таблицей (так оформлен документ)' if below else 'над таблицей'} — {n_cap}", flush=True)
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
            with Image.open(str(path)) as im:
                total = getattr(im, "n_frames", 1)
                pages_out = ScannedPages(total, ext.lstrip(".").upper())
                # PIL переиспользует один объект кадра. list(Iterator(...)) оставлял
                # на каждой странице текст последнего листа многостраничного TIFF.
                for fi, frame in enumerate(ImageSequence.Iterator(im), start=1):
                    if max_pages > 0 and fi > max_pages:
                        pages_out.unread_pages.update((pg, "limit") for pg in range(fi, total + 1))
                        break
                    buf = _io.BytesIO()
                    frame.convert("RGB").save(buf, format="PNG")
                    txt = _ocr_page(buf.getvalue(), lang)
                    if _ocr_key(txt) and not _bad_layer(txt):
                        loc = (f"стр. {fi}" if total > 1 else "изображение")
                        pages_out.append({"loc": loc, "text": txt, "is_table": False})
                    else:
                        pages_out.unread_pages[fi] = "ocr"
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
# подпись из одного номера. Проверка R_C (круг 2): знак после номера — вместе с пробелами перед ним в одной скобке; при
# записи «\s*[.:–—-]?\s*» абзац «Таблица 5.10» + 20 000 пробелов + знак разбирался 3,7 с (перебор пар пробелов)
_T_BARE_CAPTION_RX = re.compile(r"\s*Таблица\s*(?:№\s*)?\d+(?:\.\d+)*(?:\s*[.:–—-])?\s*", re.I)
# фраза О таблице, а не подпись: после номера сразу слово со строчной буквы («Таблица 3 показывает, что …»)
_T_REF_SENTENCE_RX = re.compile(r"\s*[Тт]аблица\s*(?:№\s*)?\d+(?:\.\d+)*\s+[а-яё]")
# Круг 4 (Р3-07): строчная буква после номера — ещё не фраза. Подпись бывает и такой: «Таблица 5.10 перечень отходов,
# образующихся в период строительства» (без тире и без точки после номера); в круге 3 она перестала быть подписью.
# Фразу выдаёт сказуемое: глагол или краткое причастие сразу после номера либо после одного-трёх слов до первого знака
# препинания («Таблица 3 показывает, что …», «Таблица 2 приведена справочно», «Таблица 7 в полном объёме приведена в
# приложении»), либо служебное слово, с которого подпись не начинается («Таблица 3 не содержит …», «Таблица 5 также …»).
# Список закрытый: формы глаголов выписаны целиком, существительные («содержание», «определение», «замена», «расчет»,
# «результат») в него не попадают. Сказуемое не из списка — абзац остаётся подписью, как до круга 3.
_T_PHRASE_FIRST = frozenset(("не", "также", "тоже", "уже", "еще", "лишь", "только", "и", "же", "была", "было", "были",
                             "будет", "будут", "должна", "должны", "может", "могут", "нужна", "необходима", "следует"))
_T_PHRASE_VERB_RX = re.compile(
    r"(?:показыва(?:ет|ют)|показан[аыо]?|показал[аио]?|содерж(?:ит|ат)(?:ся)?|привод(?:ит|ят)(?:ся)?|приведен[аыо]?"
    r"|представля(?:ет|ют)|представлен[аыо]?|составля(?:ет|ют)|составлен[аыо]?|отража(?:ет|ют)|отражен[аыо]?"
    r"|дает|дают|дан[аыо]|включа(?:ет|ют)|иллюстриру(?:ет|ют)|демонстриру(?:ет|ют)|характеризу(?:ет|ют)"
    r"|явля(?:ет|ют)ся|описыва(?:ет|ют)|свидетельству(?:ет|ют)|подтвержда(?:ет|ют)|относ(?:ит|ят)ся|служ(?:ит|ат)"
    r"|позволя(?:ет|ют)|обобща(?:ет|ют)|свод(?:ит|ят)|име(?:ет|ют)|указыва(?:ет|ют)|перечисля(?:ет|ют)"
    r"|учитыва(?:ет|ют)|определя(?:ет|ют)|устанавлива(?:ет|ют)|объединя(?:ет|ют)|использу(?:ет|ют)ся|применя(?:ет|ют)ся"
    r"|(?:получен|рассчитан|заполнен|сформирован|разработан|выполнен|скорректирован|исправлен|изменен|дополнен|уточнен"
    r"|сведен|заимствован|актуализирован|обновлен|заменен|исключен|добавлен|перенесен|приложен|размещен|помещен"
    r"|построен|основан|взят|принят|описан)[аыо]?)")
_T_PHRASE_CUT_RX = re.compile(r"[,;:.()«»\"–—]")


def _is_table_phrase(text: str) -> bool:
    """Абзац — фраза О таблице («Таблица 3 показывает, что …»), а не её подпись («Таблица 5.10 перечень отходов …»)."""
    m = _T_REF_SENTENCE_RX.match(text or "")
    if not m:
        return False
    head = _T_PHRASE_CUT_RX.split(text[m.end() - 1:m.end() + 199], 1)[0]      # слова до первого знака препинания
    words = [w.lower().replace("ё", "е") for w in head.split()[:4]]
    if not words:
        return False
    return words[0] in _T_PHRASE_FIRST or any(_T_PHRASE_VERB_RX.fullmatch(w) for w in words)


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
        if _T_CAPTION_RX.match(rec[k]) and not _is_table_phrase(rec[k]):              # фраза о таблице — не подпись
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


def _docx_captions_below(texts: list) -> bool:
    """Подписи таблиц в документе стоят ПОД таблицами? texts — блоки документа по порядку: текст абзаца, None —
    таблица. Голоса: подпись «Таблица N …» не сразу после таблицы, а таблица — в пределах шести блоков за ней — «над»;
    подпись сразу после таблицы, а следующей таблицы рядом нет — «под». Подпись между двумя таблицами голоса не даёт.
    «Под» — только при перевесе (обычный том — «над»; одна подпись без таблицы после неё, например к таблице-рисунку,
    порядок не меняет)."""
    seq = [t for t in texts if t is None or t]
    n = len(seq)
    nxt = [n + 10] * n                       # ближайшая таблица после блока
    last = n + 10
    for k in range(n - 1, -1, -1):
        nxt[k] = last
        if seq[k] is None:
            last = k
    above = under = 0
    for k, t in enumerate(seq):
        if t is None or len(t) > TABLE_CAPTION_MAX * 3 // 2 or not _T_CAPTION_RX.match(t):
            continue
        if _is_table_phrase(t):
            # проверка R_C (круг 2): «Таблица 3 показывает, что …» — фраза о таблице, а не подпись: два таких абзаца
            # после таблиц против одной подписи переводили весь документ в «подписи под таблицами». Круг 3: фраза не
            # голосует ни в одну сторону (перед таблицей она тоже не подпись)
            continue
        after_table = k > 0 and seq[k - 1] is None
        near = nxt[k] - k <= 6
        if near and not after_table:
            above += 1
        elif after_table and not near:
            under += 1
    return under > above


def _docx_caption_under(texts: list, k: int) -> str:
    """Подпись под таблицей (блок k): первый непустой абзац после неё, если это «Таблица N …»; у подписи из одного
    номера («Таблица 5.10.») название — следующий короткий абзац."""
    for j in range(k + 1, min(len(texts), k + 4)):
        if texts[j] is None:
            return ""
        if texts[j]:
            cap = texts[j]
            if _is_table_phrase(cap):                  # круг 3: фраза о таблице под таблицей — не её подпись
                return ""
            if _T_BARE_CAPTION_RX.fullmatch(cap):
                nx = next((t for t in texts[j + 1:j + 3] if t is None or t), None)
                if nx and len(nx) <= TABLE_CAPTION_MAX * 3 // 2 and not _T_CAPTION_RX.match(nx):
                    cap = cap.rstrip() + " " + nx
            return _caption_of([cap])
    return ""


# ───────────── v0.63 (C-09): таблица DOCX ─────────────
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_W_P, _W_TBL, _W_TR, _W_TC, _W_SDT = _W + "p", _W + "tbl", _W + "tr", _W + "tc", _W + "sdt"
_W_VAL = _W + "val"
# что не входит в видимый текст абзаца: свойства (в w:pPr/w:tabs лежат описания позиций табуляции — не знаки),
# удалённое в режиме исправлений, надписи и рамки (это другие абзацы), запасная копия mc:Fallback, коды полей
_DOCX_SKIP = frozenset({_W + "pPr", _W + "rPr", _W + "txbxContent", _W + "del", _W + "moveFrom", _W + "instrText",
                        _W + "delText", _W + "delInstrText", _W + "fldData",
                        "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"})


def _docx_par_text(p) -> str:
    """Видимый текст абзаца Word (элемент w:p) — как его видит читатель документа с принятыми исправлениями.
    Берётся: текст прогонов; РЕЗУЛЬТАТЫ ПОЛЕЙ — простых (w:fldSimple) и составных (w:fldChar: текст между «separate» и
    «end»; код поля w:instrText не берётся) — номер подписи «Таблица N», вставленной командой «Вставить название»,
    лежит в поле SEQ, и python-docx его не отдаёт: подпись читалась «Таблица  – Перечень…» и подписью не признавалась;
    вставки режима исправлений (w:ins, w:moveTo), гиперссылки, w:smartTag, строчные элементы управления; табуляция,
    перевод строки, неразрывный дефис. Не берётся: удалённое в режиме исправлений (w:del, w:moveFrom), мягкий перенос,
    текст надписей и рамок (w:txbxContent), запасная копия mc:Fallback. Обход без рекурсии, за один проход."""
    w_t, w_tab, w_br, w_cr, w_nbh, w_type = _W + "t", _W + "tab", _W + "br", _W + "cr", _W + "noBreakHyphen", _W + "type"
    out: list[str] = []
    stack = [iter(p)]
    while stack:
        for ch in stack[-1]:
            tag = ch.tag
            if not isinstance(tag, str) or tag in _DOCX_SKIP:
                continue
            if tag == w_t:
                out.append(ch.text or "")
            elif tag == w_tab:
                out.append("\t")
            elif tag == w_cr or (tag == w_br and ch.get(w_type) in (None, "textWrapping")):
                out.append("\n")
            elif tag == w_nbh:
                out.append("-")
            elif len(ch):
                stack.append(iter(ch))
                break
        else:
            stack.pop()
    return "".join(out)


def _docx_blocks(parent, inner: str = ""):
    """Абзацы и таблицы (или строки / ячейки таблицы — inner = «tr» / «tc») в порядке документа: элементы управления
    содержимым (w:sdt → w:sdtContent) и w:customXml раскрываются — раньше таблица или абзац внутри них не читались."""
    want = (_W + inner,) if inner else (_W_P, _W_TBL)
    stack = [iter(parent)]
    while stack:
        for el in stack[-1]:
            tag = el.tag
            if tag in want:
                yield el
            elif tag == _W_SDT:
                c = el.find(_W + "sdtContent")
                if c is not None:
                    stack.append(iter(c))
                    break
            elif tag == _W + "customXml":
                stack.append(iter(el))
                break
        else:
            stack.pop()


def _docx_cell_text(tc, nested: list | None = None) -> str:
    """Текст ячейки: её абзацы через пробел (перевод строки внутри ячейки рвал бы строку таблицы). Вложенная таблица:
    маленькая (одна строка или одна графа) — следом в ту же ячейку, строки через «; », ячейки через « / »; большая
    (от двух строк и двух граф; nested задан) — отдельной записью в nested: это таблица-«подложка», и её содержимое —
    настоящая таблица тома (в одной ячейке 57 строк «Перечня» пропадали для разбора)."""
    parts: list[str] = []
    recent: list[str] = []
    for ch in _docx_blocks(tc):
        if ch.tag == _W_P:
            # перевод строки внутри абзаца ячейки (w:br) — тоже граница строки: «7,3787000E-» ⏎ «09»
            lines = [x for x in (_T_SPACE_RX.sub(" ", s).strip() for s in _docx_par_text(ch).split("\n")) if x]
            parts += lines
            recent = (recent + lines)[-6:]
        else:
            pos = len(nested) if nested is not None else 0
            rows, n_head = _docx_table_rows(ch, nested)
            filled = [r for r in rows if any((c or "").strip() for c in r)]
            if nested is not None and len(filled) >= 2 and any(sum(1 for c in r if (c or "").strip()) >= 2 for r in filled):
                nested.insert(pos, {"rows": rows, "head": n_head, "recent": list(recent)})
                recent = []
                continue
            inner = "; ".join(" / ".join(c for c in (x or "" for x in r) if c.strip()) for r in rows)
            if inner.strip(" ;"):
                parts.append(inner.strip(" ;"))
    return _join_lines(parts)


def _docx_table_rows(tbl, nested: list | None = None) -> tuple[list[list], int]:
    """Таблица Word (элемент w:tbl) → (строки [ячейка | None, …], число строк шапки). Ячейка, объединённая по
    горизонтали (gridSpan), даёт текст один раз и None на остальных местах; продолжение объединения по вертикали
    (vMerge) — None. Строка, удалённая в режиме исправлений, не читается. Шапка — строки с признаком «повторять как
    заголовок» либо первая строка с её объединёнными по вертикали продолжениями, если в них только названия граф
    (_header_like); иначе 0 (шапку ищет chunking.table_header). nested — куда складывать большие вложенные таблицы."""
    rows: list[list] = []
    marked = 0                 # строк подряд с начала с признаком w:tblHeader
    span_end = 0               # до какой строки тянутся ячейки первой строки, объединённые по вертикали
    open_cols: set[int] = set()
    ri = -1
    for tr in _docx_blocks(tbl, "tr"):
        tr_pr = tr.find(_W + "trPr")
        if tr_pr is not None and tr_pr.find(_W + "del") is not None:
            continue           # строка удалена в режиме исправлений
        ri += 1
        row: list = []
        if tr_pr is not None:
            gb = tr_pr.find(_W + "gridBefore")
            if gb is not None and str(gb.get(_W_VAL) or "").isdigit():
                row += [None] * min(int(gb.get(_W_VAL)), 64)
            if tr_pr.find(_W + "tblHeader") is not None and marked == ri:
                marked = ri + 1
        cont_cols: set[int] = set()
        for tc in _docx_blocks(tr, "tc"):
            span, vm = 1, None
            tc_pr = tc.find(_W + "tcPr")
            if tc_pr is not None:
                gs = tc_pr.find(_W + "gridSpan")
                if gs is not None and str(gs.get(_W_VAL) or "").isdigit():
                    span = max(1, min(int(gs.get(_W_VAL)), 64))
                v = tc_pr.find(_W + "vMerge")
                if v is not None:
                    vm = str(v.get(_W_VAL) or "continue")
            col = len(row)
            if vm == "continue":
                row += [None] * span
                cont_cols.add(col)
            else:
                row += [_docx_cell_text(tc, nested)] + [None] * (span - 1)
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
# примера — вся основная часть (ИИ видел числа таблиц без названий граф). Сетку таблицы находит PyMuPDF (find_tables —
# по линиям), текст ячейки собирается из слов страницы по их центрам (собственный table.extract() теряет строки шапки и
# длинных ячеек) и проходит то же восстановление кодировки, что текст страницы. Рамка листа и штамп отбрасываются.
# Ненадёжный результат — таблица НЕ выдаётся, страница остаётся как раньше: слово внутри таблицы не попало ни в одну
# ячейку или лежит поперёк границы граф; текст ячейки перешёл в соседнюю строку таблицы; меньше двух граф или строк; строка штампа; шапки нет (и это не продолжение
# таблицы предыдущей страницы с той же сеткой граф). Текст страницы не меняется никогда.
PDF_TABLE_MAX_DRAWINGS = 20000     # страница-чертёж (десятки тысяч линий): сетку таблиц не ищем
PDF_TABLE_BUDGET_S = 900.0         # предел времени поиска таблиц на один файл; дальше страницы — без таблиц сетки
# круг 2 (R63C-05): время поиска растёт не от числа фигур, а от числа ячеек (сетка 200×40 — полминуты, 300×60 — не
# дождаться) и отрезков (штриховка из 15 000 линий — больше минуты). Страница оценивается ДО поиска; у томов примера
# наибольшее — 1 324 отрезка и 1 862 «ячейки». Между PDF_TABLE_WATCH пределов и пределом поиск идёт под часовым.
PDF_TABLE_MAX_SEGMENTS = 5000      # отрезков сетки (горизонтальных и вертикальных) на странице
PDF_TABLE_MAX_CELLS = 5000         # оценка числа ячеек: уровней горизонтальных линий × вертикальных
PDF_TABLE_WATCH = 0.4              # доля предела, с которой поиск идёт с пределом времени на страницу
PDF_TABLE_PAGE_S = 20.0            # предел времени поиска таблиц на одной странице, с
PDF_TITLE_MAX = 200                # предел длины текста над таблицей, который ставится её названием
_PDF_EDGE_WORD_RX = re.compile(r"^(?:\d{1,4}|\.+)$")            # номер листа и точки рамки — не текст над/под таблицей
_PDF_WORD3_RX = re.compile(r"[^\W\d_]{3}")                      # слово из трёх букв — «осмысленный текст»
_PDF_DIGITS_RX = re.compile(r"\d+")


def _pdf_norm_line(s: str) -> str:
    """Строка для сравнения между страницами: без регистра, числа — «#» («Лист 12» и «Лист 13» — одна строка)."""
    return _T_SPACE_RX.sub(" ", _PDF_DIGITS_RX.sub("#", (s or "").lower())).strip()


def _pdf_grid_cost(page) -> tuple[int, int, int]:
    """Цена поиска таблиц на странице ДО поиска: (контуров, отрезков сетки, оценка числа ячеек). Отрезок — линия или
    сторона прямоугольника по горизонтали / вертикали; оценка ячеек — число разных уровней горизонтальных линий на
    число разных вертикальных (пункт страницы). Один проход по фигурам страницы."""
    draws = page.get_cdrawings()
    nseg = 0
    ys: set[int] = set()
    xs: set[int] = set()
    for d in draws:
        for it in d.get("items") or ():
            k = it[0]
            if k == "l":
                (x0, y0), (x1, y1) = it[1], it[2]
                if abs(y0 - y1) <= 1.0:
                    if abs(x0 - x1) > 1.0:
                        nseg += 1
                        ys.add(round(y0))
                elif abs(x0 - x1) <= 1.0:
                    nseg += 1
                    xs.add(round(x0))
            elif k == "re":
                x0, y0, x1, y1 = it[1][0], it[1][1], it[1][2], it[1][3]
                if abs(y1 - y0) <= 2.0:
                    nseg += 1
                    ys.add(round(y0))
                elif abs(x1 - x0) <= 2.0:
                    nseg += 1
                    xs.add(round(x0))
                else:
                    nseg += 4
                    ys.update((round(y0), round(y1)))
                    xs.update((round(x0), round(x1)))
            elif k == "qu":
                nseg += 4
    return len(draws), nseg, len(ys) * len(xs)


class _PdfTableTimeout(BaseException):
    """Поиск таблиц на странице идёт дольше предела (BaseException — чтобы его не проглотил «except Exception»
    внутри библиотеки)."""


def _with_deadline(fn, seconds: float):
    """fn() с пределом времени: часовой (sys.setprofile — на вызовах и возвратах функций Python этого потока)
    прерывает счёт исключением _PdfTableTimeout. Поиск таблиц PyMuPDF написан на Python, поэтому прерывается; цена
    часового — примерно вдвое медленнее, поэтому он ставится только на тяжёлые страницы."""
    import sys as _sys
    import time as _time
    end = _time.perf_counter() + seconds

    def watch(frame, event, arg):
        if _time.perf_counter() > end:
            raise _PdfTableTimeout()

    old = _sys.getprofile()
    _sys.setprofile(watch)
    try:
        return fn()
    finally:
        _sys.setprofile(old)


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


def pdf_page_tables(page, decode=None, why: list | None = None, info: dict | None = None) -> list[dict]:
    """Таблицы страницы PDF (fitz.Page) по линиям сетки, сверху вниз: [{"rows": [[текст | None, …], …] (None — место
    объединённой ячейки), "ncol", "head" (строк шапки; 0 — шапки нет), "caption", "bbox", "xs" (границы граф),
    "first" / "last" (над / под таблицей на странице нет текста), "cells" (строка, графа, рамка ячейки)}]. Рамка листа, штамп и ненадёжные таблицы не
    возвращаются (см. комментарий выше); страница с поворотом, сбой библиотеки → []. why — список, куда дописываются
    причины отказа (для проверок): (причина, рамка таблицы).

    Круг 2 (R63C-01): "title" — текст прямо над таблицей без подписи «Таблица N» (до двух строк, до PDF_TITLE_MAX
    знаков; строки без слов и строка штампа названием не считаются); "title_top" — ключ названия, если оно — первые
    строки страницы (так выглядит колонтитул; решает _PdfGridTables.finish); "above" — рамка таблицы прямо над этой,
    если между ними нет текста. info — словарь, куда пишутся сведения о странице: "limit" (страница сверх предела
    линий / ячеек / времени — таблицы не искались, R63C-05), "top" (ключи первых строк),
    "after" (строки под последней таблицей страницы — там подпись таблицы, начатой или стоящей на следующей)."""
    decode = decode or (lambda s: s)

    def no(reason: str, bb=None) -> None:
        if why is not None:
            why.append((reason, bb))

    try:
        if int(getattr(page, "rotation", 0) or 0) != 0:
            no("страница с поворотом")
            return []
        # круг 2 (R63C-05): цена поиска — до поиска. Сверх предела — не ищем; близко к пределу — с пределом времени
        try:
            npath, nseg, ncell = _pdf_grid_cost(page)
        except Exception:  # noqa: BLE001
            npath = nseg = ncell = 0
        if npath > PDF_TABLE_MAX_DRAWINGS or nseg > PDF_TABLE_MAX_SEGMENTS or ncell > PDF_TABLE_MAX_CELLS:
            limit = f"линий сетки {nseg}, ячеек по оценке {ncell}, фигур {npath}"
            no("страница сверх предела: " + limit)
            if info is not None:
                info["limit"] = limit
            return []
        if nseg > PDF_TABLE_WATCH * PDF_TABLE_MAX_SEGMENTS or ncell > PDF_TABLE_WATCH * PDF_TABLE_MAX_CELLS:
            found = _with_deadline(page.find_tables, PDF_TABLE_PAGE_S)
        else:
            found = page.find_tables()
        tabs = list(getattr(found, "tables", None) or [])
        if not tabs and info is None:
            return []
        words = [w for w in (page.get_text("words") or []) if str(w[4]).strip()]
        pw, ph = float(page.rect.width), float(page.rect.height)
    except _PdfTableTimeout:
        limit = f"поиск шёл дольше {PDF_TABLE_PAGE_S:g} с"
        no("страница сверх предела: " + limit)
        if info is not None:
            info["limit"] = limit
        return []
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
    # текст вне таблиц; сетка почти во всю страницу (рамка листа, слившаяся с таблицами) текста не закрывает
    small = [c for c in cand if (c[0][2] - c[0][0]) * (c[0][3] - c[0][1]) < 0.8 * pw * ph]
    free = [w for w in body_words if not any(inside(w, c[0]) for c in small)]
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
        filled = [sum(1 for c in r if (c or "").strip()) for r in rows]
        if sum(1 for f in filled if f == 1) >= 4 and sum(1 for f in filled if f == 1) > sum(1 for f in filled if f >= 2):
            # круг 2 (R63C-06): блок формул с пояснением в рамке — строки текста, а не таблица
            no("строки сплошного текста: больше половины строк — из одной ячейки", bb)
            continue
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
        if any(_PDF_HEAD_SPILL_RX.match(c or "") for r in rows[h0 + 1:n_head] for c in r):
            # круг 2 (R63C-06): нижняя ячейка шапки начата скобкой с единицей из верхней («(м) Y») — шапка искажена
            no("текст ячейки шапки перешёл в строку ниже", bb)
            continue
        above = [w for w in body_words if center(w)[1] < bb[1] and not inside(w, bb)
                 and not _PDF_EDGE_WORD_RX.match(decode(str(w[4])))]
        below = [w for w in body_words if center(w)[1] > bb[3] and not inside(w, bb)
                 and not _PDF_EDGE_WORD_RX.match(decode(str(w[4])))]
        prev_bottom = max((c[0][3] for c in small if c[0][3] <= bb[1] + 1.0), default=body[1])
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
        if near and _T_CAPTION_RX.match(near[0]) and not _is_table_phrase(near[0]):
            cap = _join_lines(near[:6])
            if len(cap) > TABLE_CAPTION_MAX:
                cap = cap[:TABLE_CAPTION_MAX].rsplit(" ", 1)[0] + " …"
        # круг 2 (R63C-01): подписи «Таблица N» нет — название стоит строкой прямо над таблицей (отчёт УПРЗА:
        # «Вещество: 0301 Азота диоксид (…)»); без него таблица значений уходила в базу без названия вещества
        title = title_top = ""
        above_tab = None
        has_tab_above = any(c[0][3] <= bb[1] + 1.0 for c in small)
        if not cap:
            tight: list[str] = []              # строки вплотную над таблицей (межстрочный просвет — как внутри абзаца)
            edge = None
            for y0, y1, txt in reversed(cap_lines[-8:]):
                if (bb[1] - y1 > 2.2 * max(8.0, y1 - y0)) if edge is None else (edge - y1 > 0.6 * (y1 - y0)):
                    break
                tight.insert(0, txt)
                edge = y0
            tl = [t for t in tight if _PDF_WORD3_RX.search(t)]
            cand_title = _join_lines(tl[-2:])
            if cand_title and len(_STAMP_WORD_RX.findall(cand_title)) < 2:
                title = cand_title
                if len(title) > PDF_TITLE_MAX:         # длинный абзац над таблицей: его конец, ближний к таблице
                    title = "… " + title[-PDF_TITLE_MAX:].split(" ", 1)[-1]
                elif len(tl) > 2:
                    title = "… " + title
                if len(tl) > 2 and title[-1:] in ".;":
                    # над таблицей — конец перечня (условные обозначения): название — отдельная строка над ним
                    title = _pdf_heading_above(cap_lines[-24:], bb[1]) or title
                if not has_tab_above and len(tight) == len(cap_lines) <= 2:
                    title_top = _pdf_norm_line(_join_lines(tight))    # первые строки страницы — не колонтитул ли
            elif not cap_lines and has_tab_above:
                above_tab = max((c[0] for c in small if c[0][3] <= bb[1] + 1.0), key=lambda b: b[3])
        xs: list[float] = []                   # границы граф (значения ближе 1,5 пункта — одна граница)
        for x in sorted({r[0] for _ri, _ci, r in cells} | {r[2] for _ri, _ci, r in cells}):
            if not xs or x - xs[-1] > 1.5:
                xs.append(round(x, 1))
        out.append({"rows": rows, "ncol": ncol, "head": n_head, "caption": cap, "bbox": bb, "xs": xs,
                    "first": not above, "last": not below, "cells": cells, "title": title, "title_top": title_top,
                    "above": above_tab})
    if info is not None:
        fl = [t for _y0, _y1, t in _pdf_text_lines(free, decode) if not _PDF_EDGE_WORD_RX.match(t.strip())]
        info["top"] = [_pdf_norm_line(_join_lines(fl[:k])) for k in (1, 2) if len(fl) >= k]
        # строки под последней выданной таблицей (вместе с текстом отброшенных сеток — так выглядит начало таблицы,
        # от которого на странице осталась одна шапка): (текст, вплотную ли к строке выше); штамп листа снят
        last_bottom = max((t["bbox"][3] for t in out), default=body[1])
        after: list[tuple[str, bool]] = []
        edge = None
        for y0, y1, t in _pdf_text_lines([w for w in body_words if center(w)[1] > last_bottom], decode):
            if _PDF_EDGE_WORD_RX.match(t.strip()):
                continue
            after.append((t, edge is not None and y0 - edge <= 0.6 * (y1 - y0)))
            edge = y1
        while after and len(after[-1][0]) <= 60 and _STAMP_WORD_RX.search(after[-1][0]):
            after.pop()
        info["after"] = after[-80:]
    return out


def _same_grid(a: list, b: list, tol: float = 2.0) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


_PDF_TITLE_MARK = "Над таблицей: "
_PDF_HEAD_SPILL_RX = re.compile(r"\([^()|]{1,10}\)\s+\S")


def _pdf_heading_above(lines: list, top: float) -> str:
    """Ближайшая к таблице отдельно стоящая строка-заголовок в блоке текста над ней: lines — строки (верх, низ, текст)
    сверху вниз, top — верх таблицы. Заголовок — короткая строка со словами, без точки / запятой в конце, отделённая
    просветом от строки ниже (и от строки выше, если та есть); блок кончается на большом разрыве."""
    from .chunking import _STAMP_WORD_RX
    edge = top
    for k in range(len(lines) - 1, -1, -1):
        y0, y1, txt = lines[k]
        h = max(8.0, y1 - y0)
        if edge - y1 > 2.2 * h:
            return ""
        alone = edge - y1 > 0.6 * (y1 - y0) and (k == 0 or y0 - lines[k - 1][1] > 0.6 * (y1 - y0))
        t = txt.strip()
        if alone and k < len(lines) - 1 and len(t) <= 100 and t[-1:] not in ".;," and _PDF_WORD3_RX.search(t) \
                and len(_STAMP_WORD_RX.findall(t)) < 2:
            return t
        edge = y0
    return ""
_PDF_WORD4_RX = re.compile(r"[^\W\d_]{4,}")


def _pdf_prev_caption(after: list, head: list[str]) -> tuple[str, bool]:
    """Подпись первой таблицы страницы, оставшаяся на предыдущей: after — строки предыдущей страницы под её последней
    таблицей [(текст, вплотную ли к строке выше)], head — строки шапки таблицы. → (подпись, начата ли таблица на
    предыдущей странице).
    Подпись «Таблица N …» — последняя на странице; её строки идут вплотную одна к другой — до строки, начатой
    первым словом ячейки шапки (у подписи из одного номера название — следующая строка, с какого бы слова она ни
    начиналась). За подписью ничего нет — таблица целиком на следующей странице. За подписью текст, в котором
    есть слова шапки (не меньше 60 % и не меньше двух), — таблица начата там (её сетка не найдена или слита с
    рамкой листа), здесь её продолжение с повтором шапки. Иначе подпись — не этой таблицы."""
    after = [(a, False) if isinstance(a, str) else a for a in after]
    k = next((j for j in range(len(after) - 1, -1, -1) if _T_CAPTION_RX.match(after[j][0])), -1)
    if k < 0:
        return "", False
    cells = [c.strip() for ln in head for c in ln.split(" | ") if c.strip()]
    firsts = {c.split()[0].lower() for c in cells}
    cap = [after[k][0]]
    for ln, tight in after[k + 1:k + 9]:
        w = [x for x in ln.split() if any(ch.isalnum() for ch in x) or x == "№"]
        bare_title = len(cap) == 1 and bool(_T_BARE_CAPTION_RX.fullmatch(cap[0]))
        if not w or not tight or len(ln) > 300 or (w[0].lower() in firsts and not bare_title):
            break
        cap.append(ln)
    rest = [a[0] for a in after[k + len(cap):]]
    cap = cap[:6]
    if not rest:
        return _caption_of(cap), False
    words = {w for c in cells for w in _PDF_WORD4_RX.findall(c.lower())}
    if len(words) >= 2:
        text = " ".join(rest[:40]).lower()
        if sum(1 for w in words if w in text) >= max(2.0, 0.6 * len(words)):
            return _caption_of(cap), True
    return "", False


class _PdfGridTables:
    """Таблицы сетки по страницам одного PDF: единицы «стр. N (таблица)» (units), связь частей таблицы через страницу
    (часть без шапки на следующей странице с той же сеткой граф получает шапку и подпись начала), предел времени."""

    def __init__(self, name: str):
        self.name = name
        self.units: dict[int, list[Page]] = {}
        self.spent = 0.0
        self.off = False
        self.carry: dict | None = None
        self.stat = {"pages": 0, "tables": 0, "no_header": 0, "no_title": 0, "limit": 0}
        self.tops: dict[str, list[int]] = {}    # ключ первых строк страницы → страницы (колонтитул)
        self.after: tuple[int, list] | None = None          # строки под последней таблицей предыдущей страницы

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
            info: dict = {}
            tabs = pdf_page_tables(page, decode_garbled_text, None, info)
            if info.get("limit"):
                # круг 2 (R63C-05): страница-чертёж, огромная сетка или слишком долгий поиск — страница остаётся текстом
                self._limit(i, info["limit"])
        except Exception as e:  # noqa: BLE001
            print(f"[loaders] таблицы стр. {i} в {self.name}: {type(e).__name__}: {str(e)[:160]}", flush=True)
            tabs, info = [], {}
        self.stat["pages"] += 1
        for key in info.get("top") or ():
            if key:
                self.tops.setdefault(key, []).append(i)
        prev = self.carry if (self.carry and self.carry["page"] == i - 1) else None
        prev_after = self.after[1] if (self.after and self.after[0] == i - 1) else []
        self.carry = None
        self.after = (i, list(info.get("after") or []))
        got: list[Page] = []
        last_ok: dict | None = None
        caps: dict[tuple, tuple] = {}           # рамка выданной таблицы → (её название, корень, ключ колонтитула)
        for k, t in enumerate(tabs):
            lines = [_row_line(r) for r in t["rows"]]
            head = [ln for ln in lines[:t["head"]] if ln.strip()]
            cap, start = t["caption"], i
            # продолжение таблицы предыдущей страницы: та же сетка граф или (круг 2) та же шапка при том же числе граф
            cont = bool(prev and k == 0 and t["first"] and t["ncol"] == prev["ncol"]
                        and ((prev["sure"] and _same_grid(t["xs"], prev["xs"])) or (head and head == prev["head"])))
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
            root, top = (i, k), ""
            if cont:
                start, root, top = prev["start"], prev["root"], prev["top"]
                if not cap:
                    pc = prev["caption"]
                    pc = pc[len(_PDF_TITLE_MARK):] if pc.startswith(_PDF_TITLE_MARK) else pc
                    cap = f"Продолжение таблицы (начало на стр. {start})" + (f": {pc}" if pc else "")
            if not body_lines:
                last_ok = None
                continue
            if not cap:
                # круг 2 (R63C-01): подписи «Таблица N» нет — название из текста прямо над таблицей; у таблицы сразу
                # под другой — название верхней; у первой таблицы страницы — подпись в конце предыдущей страницы
                if t.get("title"):
                    cap, top = _PDF_TITLE_MARK + t["title"], t.get("title_top") or ""
                elif t.get("above") in caps:
                    cap, root, top = caps[t["above"]]
                elif k == 0 and t["first"]:
                    cap, began = _pdf_prev_caption(prev_after, head)
                    if cap and began:
                        start = i - 1
                        cap = f"Продолжение таблицы (начало на стр. {start}): {cap}"
            if not cap:
                self.stat["no_title"] += 1
                last_ok = None
                continue                       # ни подписи, ни текста над таблицей — страница остаётся текстом
            unit: Page = {"loc": f"стр. {i} (таблица)", "text": "\n".join([cap] + head + body_lines),
                          "is_table": True, "origin": "grid",      # таблица повторяет текст своей страницы
                          "_root": root, "_top": top}
            glue = _glue_header(cap, head)
            if glue:
                unit["header"] = glue
            got.append(unit)
            caps[t["bbox"]] = (cap, root, top)
            self.stat["tables"] += 1
            last_ok = {"page": i, "ncol": t["ncol"], "xs": t["xs"], "head": head, "start": start, "root": root, "top": top,
                       "caption": (prev["caption"] if cont and not t["caption"] else cap), "last": t["last"]}
            if k < len(tabs) - 1:
                last_ok = None
        if got:
            self.units[i] = got
        # таблица может продолжиться на следующей странице: под ней нет текста; или (круг 2) под ней не больше трёх
        # строк без подписи — оборванная страницей строка таблицы (нижней линии у сетки нет): тогда продолжением
        # считается только таблица с той же шапкой
        under = [a[0] for a in (info.get("after") or [])]
        if last_ok and (last_ok["last"] or (len(under) <= 3 and not any(_T_CAPTION_RX.match(u) for u in under))):
            self.carry = dict(last_ok, sure=bool(last_ok["last"]))
        self.spent += _time.perf_counter() - t0
        if self.spent > PDF_TABLE_BUDGET_S:
            self.off = True
            print(f"[loaders] {self.name}: поиск таблиц по линиям остановлен на стр. {i} — занял больше "
                  f"{int(PDF_TABLE_BUDGET_S // 60)} мин; дальше страницы индексируются как раньше, только текстом", flush=True)

    def _limit(self, i: int, what: str) -> None:
        self.stat["limit"] += 1
        if self.stat["limit"] <= 5:
            print(f"[loaders] {self.name}: стр. {i} — таблицы по линиям не искались ({what}); страница индексируется "
                  "текстом" + ("; дальше такие страницы — без строки в журнале" if self.stat["limit"] == 5 else ""),
                  flush=True)

    def finish(self) -> None:
        """После всех страниц: название, которое оказалось колонтитулом (те же первые строки на трёх страницах
        подряд или на трети страниц), — не название: такие таблицы и их продолжения убираются. Служебные поля
        единиц снимаются."""
        def running(key: str) -> bool:
            pp = sorted(set(self.tops.get(key) or []))
            if len(pp) >= 3 and len(pp) >= 0.3 * self.stat["pages"]:
                return True
            return any(pp[j + 2] - pp[j] == 2 for j in range(len(pp) - 2))

        bad = {u["_root"] for us in self.units.values() for u in us if u.get("_top") and running(u["_top"])}
        for i in list(self.units):
            keep = [u for u in self.units[i] if u.get("_root") not in bad]
            gone = len(self.units[i]) - len(keep)
            self.stat["tables"] -= gone
            self.stat["no_title"] += gone
            for u in keep:
                u.pop("_root", None)
                u.pop("_top", None)
            if keep:
                self.units[i] = keep
            else:
                del self.units[i]
