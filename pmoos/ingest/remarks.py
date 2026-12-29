"""Загрузка замечаний экспертизы из файла.

Источник — таблица в DOCX/XLSX (как «замечания оос_1-75.docx») либо произвольный
текст (тогда разбираем через ИИ). Раньше нетабличный разбор падал с «Не удалось
извлечь сбалансированный JSON» — теперь используется устойчивый chat_json.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from pathlib import Path

from ..config import Config


@dataclass
class Remark:
    number: str
    text: str
    category: str = ""        # тематика (шум/выбросы/отходы/СЗЗ/вода/…)
    source_hint: str = ""     # подсказка раздела-источника, если есть

    def to_dict(self) -> dict:
        return asdict(self)


def unique_numbers(remarks: list[Remark]) -> list[Remark]:
    """Резервируем настоящие номера до добавления суффиксов при дублях."""
    reserved = {str(r.number).strip() for r in remarks}
    if "" in reserved:
        raise ValueError("Есть замечание без номера. Проверьте нумерацию.")
    count: dict[str, int] = {}
    for r in remarks:
        key = str(r.number).strip()
        n = count.get(key, 0) + 1
        if n > 1:
            while f"{key}.{n}" in reserved:
                n += 1
            r.number = f"{key}.{n}"
            reserved.add(r.number)
        else:
            r.number = key
        count[key] = n
    return remarks


def _remarks_from_rows(rows: list[list[str]]) -> list[Remark]:
    from .remark_tables import Table, parse_tables
    return unique_numbers([Remark(*r) for r in parse_tables([Table("Таблица", rows)])])


def table_remarks(path: Path) -> list[Remark]:
    """Общий локальный разбор для приёма и сверки перед выдачей."""
    from .remark_tables import parse_tables, read_tables
    if path.suffix.lower() not in {".docx", ".xlsx", ".xlsm"} or _is_ole(path):
        return []
    tables = read_tables(path)
    rows = parse_tables(tables)
    if not rows and (path.suffix.lower() != ".docx" or any(
            len(t.rows) > 1 and any(len(row) > 1 for row in t.rows) for t in tables)):
        raise ValueError("Не удалось определить графу замечаний. Укажите в копии файла "
                         "заголовки «№» и «Замечание».")
    return unique_numbers([Remark(*r) for r in rows])


def _ai_extract(text: str, cfg: Config) -> list[Remark]:
    from ..core.ai_providers import chat_json
    sys = ("Ты извлекаешь замечания экспертизы из текста. Верни ТОЛЬКО JSON-массив "
           "объектов вида {\"number\": \"<номер>\", \"text\": \"<полный текст замечания>\"}. "
           "Сохрани нумерацию из текста. Никаких пояснений.")
    data = chat_json(cfg, [{"role": "system", "content": sys},
                           {"role": "user", "content": text[:60000]}],
                     role="extract", expect="array")
    out: list[Remark] = []
    if isinstance(data, list):
        for i, item in enumerate(data, start=1):
            if isinstance(item, dict) and item.get("text"):
                out.append(Remark(number=str(item.get("number") or i),
                                  text=str(item["text"]).strip()))
    return out


_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _is_ole(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(8) == _OLE_MAGIC
    except OSError:
        return False


def _convert_doc_with_word(path: Path, out: Path) -> Path:
    """Старый .doc. Отдельная временная копия только на время чтения."""
    try:
        import win32com.client  # pywin32 уже стоит на Windows (зависимость qdrant)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            f"«{path.name}» — файл старого формата .doc. Для автоматической конвертации "
            f"нужен установленный Microsoft Word. Либо откройте файл в Word и "
            f"пересохраните как .docx, затем загрузите заново.") from e
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.AutomationSecurity = 3
        doc = word.Documents.Open(str(path), ReadOnly=True, AddToRecentFiles=False)
        doc.SaveAs2(str(out), FileFormat=16)  # 16 = wdFormatXMLDocument (.docx)
        doc.Close(False)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(
            f"Не удалось сконвертировать «{path.name}» через Microsoft Word: {e}. "
            f"Откройте файл в Word и пересохраните как .docx.") from e
    finally:
        try:
            if word is not None:
                word.Quit()
        except Exception:  # noqa: BLE001
            pass
    print(f"[remarks] {path.name}: .doc сконвертирован через Word → {out.name}", flush=True)
    return out


class NeedsExtraction(ValueError):
    """Локальный разбор не нашёл списка. Запрашивать модель можно только отдельно."""


def load_remarks(path: Path, cfg: Config, *, allow_ai: bool = True) -> list[Remark]:
    """Главная функция: пытается таблицей, при неудаче — через ИИ."""
    ext = path.suffix.lower()
    # старый бинарный .doc (или .doc, переименованный в .docx) → конвертация через Word
    if ext == ".doc" or (ext == ".docx" and _is_ole(path)):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temp:
            converted = _convert_doc_with_word(path, Path(temp) / "remarks.docx")
            return _read_remarks(converted, cfg, allow_ai)
    return _read_remarks(path, cfg, allow_ai)


def _read_remarks(path: Path, cfg: Config, allow_ai: bool) -> list[Remark]:
    remarks = table_remarks(path)
    if remarks:
        return remarks

    # fallback: вытащить весь текст и разобрать через ИИ
    from .loaders import ScannedPages, extract_file
    pages = extract_file(path, ocr=bool(cfg.get("ocr.enabled", True)),
                         min_text_chars=int(cfg.get("ocr.min_text_chars", 200)),
                         lang=cfg.get("ocr.lang", "rus+eng"))
    if isinstance(pages, ScannedPages):
        pages.require_complete()
    full = "\n".join(p["text"] for p in pages)
    # пробуем простую нумерацию "1." / "1)" перед ИИ
    simple = _split_numbered(full)
    if len(simple) >= 3:
        return simple
    if not allow_ai:
        raise NeedsExtraction("Список не распознан локально. Для разбора нужен отдельный запрос к ИИ.")
    return _ai_extract(full, cfg)


# Начало пункта: «12.», «12)» в начале строки, либо номер ОДИН на строке
# (так PDF часто отдаёт колонку «№» из таблиц).
_NUM_START = re.compile(r"(?m)^\s*(\d{1,3})\s*(?:[.)]\s+|\s*$)")


def _split_numbered(text: str) -> list[Remark]:
    """Детерминированный разбор нумерованного списка с МНОГОСТРОЧНЫМИ пунктами.

    Раньше бралась только первая строка каждого пункта — поэтому замечания из
    PDF уходили в ИИ-фолбэк и падали на невалидном JSON. Теперь текст режется
    по началам номеров, а тело пункта — всё до следующего номера.
    """
    text = text or ""
    starts = [(m.start(), m.end(), m.group(1),
               ("." in m.group(0)) or (")" in m.group(0)))
              for m in _NUM_START.finditer(text)]
    if not starts:
        return []
    # защита от ложных срабатываний (числа в тексте): номера должны в целом
    # возрастать; «провалы» назад отбрасываем (кроме перезапуска с 1).
    # ОДИНОЧНОЕ число на строке (колонка «№» из таблиц) принимаем ТОЛЬКО при
    # СТРОГОЙ последовательности prev+1: номера страниц PDF — тоже одиночные
    # числа, и мягкий фильтр резал многостраничные замечания пополам (аудит).
    filt: list[tuple[int, int, str]] = []
    prev = 0
    for s, e, num, dotted in starts:
        n = int(num)
        ok = (n >= prev or n == 1) if dotted else (n == prev + 1)
        if ok:
            filt.append((s, e, num))
            prev = n
    out: list[Remark] = []
    for i, (s, e, num) in enumerate(filt):
        end = filt[i + 1][0] if i + 1 < len(filt) else len(text)
        body = re.sub(r"\s*\n\s*", " ", text[e:end]).strip()
        body = _cut_trailing_table(body)
        if len(body) >= 10:
            out.append(Remark(number=num, text=body))
    return out


# ХВОСТ ПОСЛЕДНЕГО ЗАМЕЧАНИЯ (15.09.2026, ПРИМЕР): за списком в PDF шла сводная
# таблица тех же замечаний («№ | Вывод о несоответствии | Ссылка на материалы |
# Основание»), и вся она приклеивалась к последнему пункту (№75 — 25 000 знаков,
# ответ ИИ уезжал в тему №1). Режем по заголовку таблицы / по «| N |»-строкам.
_TABLE_HEAD_RX = re.compile(
    r"(?i)(?:№\s*(?:п/п|\d{1,3})?\s*\|?\s*)?Вывод\s+о\s+несоответстви|№\s*п/п\s*\|"
)
_TABLE_ROW_RX = re.compile(r"\|\s*\d{1,3}\s*\|\s*[А-ЯЁ]")


def _cut_trailing_table(body: str) -> str:
    cut = None
    m = _TABLE_HEAD_RX.search(body)
    if m and m.start() > 20:
        cut = body[:m.start()]
    else:
        rows = list(_TABLE_ROW_RX.finditer(body))
        if len(rows) >= 3:
            cut = body[:rows[0].start()]
    if cut is None:
        return body
    return re.sub(r"[\s|]*№\s*\d{0,3}\s*$", "", cut).rstrip(" |.;") + "."
