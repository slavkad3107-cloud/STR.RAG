"""Импорт результатов расчёта ИЗ УПРЗА (ТЗ 27.07: «выгрузка/загрузка в/из УПРЗА»).

УПРЗА «Эколог» (ИНТЕГРАЛ) выгружает результаты рассеивания таблицами
(txt/csv/xlsx): вещество (код + название), максимальная концентрация в долях
ПДК, расчётная точка. Для записи результата нужна однозначная
колонка долей ПДК. Поиск без заголовков оставлен для предварительного разбора.

Результат хранится в базе проекта (uprza_results.json) и виден в УПРЗА и в
ответах: превышения (>1 ПДК) — готовый материал для замечаний по рассеиванию.
"""
from __future__ import annotations

import csv
import json
import math
import tempfile
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..paths import project_paths

# код ЗВ (0301, 2902…) — отдельное 4-значное слово; имя вещества — русские
# буквы БЕЗ цифр (иначе в txt с пробельными колонками имя «съедало» числа и
# строка терялась — найдено ревью); значения — числа после имени
_CODE_RX = re.compile(r"(?:^|[\s;\t|])(\d{4})(?=[\s;\t|])")
_NAME_RX = re.compile(r"[А-Яа-яЁё][А-Яа-яЁё\s\-(),./]{1,60}")
_NUM_RX = re.compile(r"\d+(?:[.,]\d+)?(?:[eEеЕ][-+]?\d+)?")

# ФОРМАТ ИМПОРТА — для ЗАДАНИЯ_УПРЗА и справки вкладки УПРЗА (v0.58, приёмки Т9–Т11: «формат импорта результатов
# УПРЗА без описания столбцов» — пользователь не знал, какой файл подойдёт). Описывает ровно то, что делает
# parse_uprza_file: менять вместе с ним.
IMPORT_FORMAT: list[str] = [
    "Файл результатов расчёта рассеивания из УПРЗА: .txt, .csv или .xlsx (все листы); текст — в кодировке UTF-8,",
    "Windows-1251 или DOS (866). Для импорта укажите заголовки «Код», «Вещество», «Макс. доля ПДК».",
    "Порядок столбцов произвольный. Разделитель текста — точка с запятой, табуляция или |.",
    "В долях ПДК допустимы ноль, целые числа и числа с дробной частью. Не указывайте проценты.",
    "Без заголовка возможна только предварительная оценка по следующим признакам:",
    "  1) код вещества — первое отдельное четырёхзначное число строки («0301», «2902»), после него — разделитель",
    "     («;», табуляция, «|» или пробел); если первое такое число от 1900 до 2100 — это год, строка пропускается;",
    "  2) наименование — русские буквы после кода (необязательно); цифры и латиница входят в него только внутри",
    "     скобки, закрытой в том же столбце («Бенз/а/пирен (3,4-Бензпирен)», «Азот (IV) оксид»);",
    "  3) максимальная концентрация в долях ПДК — ПЕРВОЕ число после наименования, записанное с дробной частью",
    "     («0,85», «1,00», «2.0»; от 0 до 100). Целые без дробной части (номер расчётной точки, высота) пропускаются,",
    "     поэтому столбец концентрации должен стоять раньше столбцов процентов вклада и других дробных чисел;",
    "  строки без кода или без такого числа (заголовки, итоги) пропускаются.",
    "Пример строки: 0301;Азота диоксид;0,85;12;96,5 — вещество 0301, 0,85 доли ПДК (12 — точка, 96,5 — вклад, %).",
    "Если вещество встречается в нескольких строках (по точкам), берётся наибольшая доля ПДК; больше 1 — превышение.",
]


def results_path(project: str) -> Path:
    return project_paths(project)["root"] / "uprza_results.json"


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Большинство байтов CP866 допустимо и в CP1251. Выбираем распознанный заголовок.
        choices = [raw.decode(enc, errors="replace") for enc in ("cp1251", "cp866")]
        return max(choices, key=lambda text: len(re.findall(r"код|пдк|веществ|доля|диоксид|оксид", text, re.I)))


def _source_rows(path: Path):
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(str(path), read_only=True, data_only=True)
        try:
            for ws in wb.worksheets:
                for n, row in enumerate(ws.iter_rows(), 1):
                    yield ws.title, n, [str(c.value).strip() if c.value is not None else "" for c in row], row
        finally:
            wb.close()
    else:
        for n, line in enumerate(_decode(path.read_bytes()).splitlines(), 1):
            sep = next((v for v in (";", "\t", "|") if v in line), ";")
            yield "", n, [c.strip() for c in next(csv.reader([line], delimiter=sep), [])], None


def _header(cells):
    names = [" ".join(c.casefold().split()) for c in cells]
    codes = [i for i, t in enumerate(names) if re.fullmatch(r"код(?:\s+(?:зв|в-ва|(?:загрязняющего )?вещества))?\.?", t)]
    if not codes:
        return None
    # Явные единицы. Величина ПДК в мкг/м³ и число превышений не являются долями.
    pdk_label = (r"(?:(?:макс(?:имальная|имум)?\.?|[сc][мm](?:ax|акс)?|концентрация)"
                 r"[,.\s]+)*(?:в )?дол(?:я|и|ях|ей|\.?)\s*пдк\.?")
    cols = [i for i, t in enumerate(names) if re.fullmatch(pdk_label, t)]
    if "пдк" in names:  # единица неясна, даже если рядом есть второй кандидат
        cols = []
    titles = [i for i, t in enumerate(names) if i not in codes + cols and re.search("наименован|вещество|название", t)]
    return codes[0], cols[0] if len(cols) == len(codes) == 1 else None, titles[0] if titles else None, len(cells)


def parse_uprza_file(path: Path, *, strict=False) -> list[dict]:
    """При импорте запрещено гадать о единицах. Старый разбор доступен лишь для предварительного просмотра."""
    from openpyxl.utils import get_column_letter
    rows = []
    prev, header = None, None
    for sheet, n, cells, excel in _source_rows(path):
        if prev != sheet:
            prev, header = sheet, None
        if not any(cells):
            continue
        found = _header(cells)
        if found:
            header = found
            continue
        ln = ";".join(cells)
        loc = f"Лист «{sheet}», строка {n}" if sheet else f"Строка {n}"
        if header is not None:
            code_col, pdk, title, size = header
            raw_code = cells[code_col] if code_col < len(cells) else ""
            if not re.fullmatch(r"\d{1,4}", raw_code):
                if strict and (re.search(r"\d", raw_code) or any(re.fullmatch(r"\d{4}", c) for c in cells)
                               or (pdk is not None and pdk < len(cells) and cells[pdk])):
                    raise RuntimeError(f"{loc}. Проверьте столбец «Код». Импорт не изменён.")
                continue
            if pdk is None:
                raise RuntimeError(f"{loc}. Укажите один столбец «Макс. доля ПДК» и один «Код». Импорт не изменён.")
            if excel is not None or len(cells) == size:
                raw = cells[pdk] if pdk < len(cells) else ""
                value = raw.replace(",", ".").replace("е", "e").replace("Е", "E")
                if (not re.fullmatch(r"\+?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value)
                        or not math.isfinite(float(value)) or (excel and "%" in (excel[pdk].number_format or ""))):
                    raise RuntimeError(f"{loc}. В графе долей ПДК нужно неотрицательное число без процентов. Импорт не изменён.")
                cell = get_column_letter(pdk + 1) + str(n)
                rows.append(dict(code=raw_code.zfill(4), name=cells[title] if title is not None and title < len(cells) else "",
                                 max_pdk=float(value), raw=ln[:200], source=f"{sheet} · {cell}" if sheet else f"{loc}, столбец {pdk + 1}"))
                continue
            if strict:
                raise RuntimeError(f"{loc}. Число столбцов не совпадает с заголовком. Импорт не изменён.")
        if strict and (any(re.fullmatch(r"\d{3,4}", c) for c in cells) or _CODE_RX.search(" " + ln)):
            raise RuntimeError(f"{loc}. Нужна строка заголовков «Код;Вещество;Макс. доля ПДК». Импорт не изменён.")
        m = _CODE_RX.search(" " + ln)          # пробел: код может стоять с 0-й позиции
        if not m:
            continue
        code = m.group(1)
        if 1900 <= int(code) <= 2100:          # год, а не код ЗВ (ревью)
            continue
        tail0 = ln[m.end() - 1:]
        nm = _NAME_RX.search(tail0)
        name = (nm.group(0).strip(" -–—:.") if nm else "")
        tail = tail0[nm.end():] if nm else tail0
        if nm and nm.group(0).count("(") > nm.group(0).count(")"):
            # скобка в наименовании с цифрами/латиницей — «Бенз/а/пирен (3,4-Бензпирен)», «Азот (IV) оксид»: имя
            # обрывалось на цифре, и «3,4» из скобки бралось долей ПДК — ложное «превышение» (v0.58). Скобка — часть
            # имени, если закрывается в том же столбце (без «;», табуляции, «|») не дальше 60 знаков
            close = re.match(r"[^;\t|()]{0,60}\)", tail)
            if close:
                cont = re.match(r"[ ]*[А-Яа-яЁё][А-Яа-яЁё\s\-,./]{0,40}", tail[close.end():])
                end = close.end() + (cont.end() if cont else 0)
                name = (nm.group(0) + tail[:end]).strip(" -–—:.")
                tail = tail[end:]
        nums: list[tuple[float, bool]] = []
        for s in _NUM_RX.findall(tail):
            try:
                # дробная часть — по ЗАПИСИ числа (v0.58): «2,0» и «1,00» доли ПДК — дробные, хотя по значению
                # целые; раньше такие отбрасывались, и бралось следующее число строки (процент вклада)
                nums.append((float(s.replace(",", ".").replace("е", "e").replace("Е", "E")),
                             bool(re.search(r"[.,]\d", s))))
            except ValueError:
                continue
        # доля ПДК — ПЕРВОЕ дробное число разумного диапазона. Целые (номера
        # точек, высоты) отбрасываются; «первое», а не max — потому что проценты
        # вклада (96,5%) идут в строке ПОСЛЕ концентрации и давали ложные
        # «превышения» (сценарий из ревью: «0,85;25;96,5» → 96,5 «ПДК»)
        pdk_cands = [n for n, frac in nums if 0 < n <= 100 and (frac or n != int(n))]
        if not pdk_cands:
            continue
        rows.append({"code": code, "name": name, "max_pdk": pdk_cands[0],
                     "raw": ln.strip()[:200]})
    # по каждому веществу оставляем максимум
    best: dict[str, dict] = {}
    for r in rows:
        cur = best.get(r["code"])
        if cur is None or r["max_pdk"] > cur["max_pdk"]:
            best[r["code"]] = r
    return sorted(best.values(), key=lambda r: -r["max_pdk"])


def import_uprza_results(project: str, path: Path) -> dict[str, Any]:
    rows = parse_uprza_file(path, strict=True)
    if not rows:
        # НЕ затираем прежний корректный импорт пустым результатом (ревью)
        raise RuntimeError(
            "не распознано ни одной строки «код ЗВ + доли ПДК» — похоже, формат "
            "выгрузки другой (нужно: четырёхзначный код вещества, затем наименование и "
            "доля ПДК с дробной частью, например «0301;Азота диоксид;0,85» — подробно в "
            "справке вкладки УПРЗА и в ЗАДАНИЕ_УПРЗА.txt). Прежний импорт (если был) "
            "сохранён. Пришлите файл разработчику — парсер расширяется быстро.")
    data = {
        "file": path.name,
        "imported_at": datetime.now().isoformat(timespec="seconds"),
        "rows": rows,
        "exceedances": [r for r in rows if r["max_pdk"] > 1.0],
    }
    out = results_path(project)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out.parent, suffix=".tmp", delete=False, mode="w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
    Path(f.name).replace(out)
    return data


def load_uprza_results(project: str) -> dict[str, Any] | None:
    p = results_path(project)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
