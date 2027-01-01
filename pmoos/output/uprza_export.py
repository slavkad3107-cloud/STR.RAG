"""МОДУЛЬ 6: выгрузка данных для УПРЗА «Эколог» / ИНТЕГРАЛ.

Назначение: подготовить данные о выбросах из раздела ПМООС для последующего расчёта
рассеивания и формирования карт в УПРЗА «Эколог» (серия программ фирмы «Интеграл»).

Честная оговорка по охвату: УПРЗА «Эколог» — коммерческое Windows-ПО без открытого
публичного API и со своим версионно-зависимым форматом обмена. Поэтому модуль формирует
СПРАВОЧНУЮ выгрузку для Excel и ручного ввода:
  1. uprza_vybrosy_том-<том>_<период>.csv — строки таблиц выбросов тома по томам (пусковым
     комплексам) и периодам, с этапом строительства / годом эксплуатации, страницей и
     статусом сверки с итогом блока тома;
  2. uprza_vybrosy.csv     — сводка для ориентировки: по веществу одна строка тома с наибольшим г/с
     (+ v0.58: наибольший т/год вещества и где он; другие написания наименования в томах);
  3. uprza_istochniki.csv  — № ИЗА, найденные в томах (геометрию заполняет расчётчик);
  4. ЗАДАНИЕ_УПРЗА.txt      — описание файлов, столбцов, статусов, порядок работы и формат импорта результатов.

Формат CSV (v0.56, у пользователя Excel 2003 в русской Windows): Windows-1251, разделитель «;»,
десятичная запятая, «Том» текстом («том 6.1»), код ЗВ — ="0301" (Excel не срезает ведущий ноль).
Прежние файлы перед перезаписью уходят в подпапку «_архив_выгрузок» (рядом с выгрузкой не лежат).

Если базы нет — вещества берутся из answers.json (ответы ИИ), без значений.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..paths import project_paths
from ..entities import find_pollutants, pollutant_code
from .uprza_import import IMPORT_FORMAT

_GS_RE = re.compile(r"(\d+[.,]?\d*)\s*г/с", re.IGNORECASE)
_TY_RE = re.compile(r"(\d+[.,]?\d*)\s*т/год", re.IGNORECASE)


def _answers(project: str) -> dict[str, Any]:
    from ..pipeline.block1_answers import load_answers
    return load_answers(project)


def _answer_corpus(data: dict) -> str:
    """Склеить весь распознаваемый текст ответов/правок/источников проекта."""
    from .common import final_answer_text
    parts: list[str] = []
    for a in data.get("answers", []):
        parts.append(final_answer_text(a))
        parts.append(a.get("correction", "") or "")
        for s in a.get("sources", []) or []:
            parts.append(s.get("snippet", "") or "")
    return "\n".join(p for p in parts if p)


def _match_code(name: str) -> tuple[str, str]:
    return pollutant_code(name)


def collect_emissions(project: str) -> tuple[list[dict], dict]:
    """Извлечь распознанные ЗВ с кодами и значениями г/с, т/год (если есть) из ответов ИИ."""
    data = _answers(project)
    text = _answer_corpus(data)

    # карта вещество → ближайшие значения г/с и т/год в тексте (грубая привязка)
    gs_vals = [m.group(0) for m in _GS_RE.finditer(text)]
    ty_vals = [m.group(0) for m in _TY_RE.finditer(text)]

    rows: list[dict] = []
    for p in find_pollutants(text):  # уже уникальные {code, name} из справочника
        rows.append({
            "code": p["code"],
            "name": p["name"],
            "g_s": "",          # дозаполняется по расчёту
            "t_year": "",       # дозаполняется по расчёту
        })
    quantities = sorted({m.group(0) for m in _GS_RE.finditer(text)} |
                        {m.group(0) for m in _TY_RE.finditer(text)})
    return rows, {"g_s_found": gs_vals, "t_year_found": ty_vals, "quantities": quantities}


_ZV_CODE_RE = re.compile(r"^\d{1,4}$")  # код ЗВ — числовой, обычно 3–4 знака


def validate_pollutants(rows: list[dict]) -> dict:
    """Проверка ЗАПИСИ кодов ЗВ перед выгрузкой (оптимизация М6): непустой, числовой, без дублей.

    Значения г/с и т/год этой проверкой НЕ сверяются (их сверка — статус строк файлов по томам).
    Аннотирует каждую строку полем 'code_status' (и 'status' для совместимости) и возвращает сводку.
    """
    seen: dict[str, int] = {}
    problems: list[str] = []
    for r in rows:
        code = str(r.get("code") or "").strip()
        # find_pollutants отдаёт '—' для ЗВ без кода в реестре — это «нет кода», а не формат
        if not code or code == "—":
            r["code_status"] = "проверить: нет кода"
            problems.append(f"«{r.get('name', '?')}» — код ЗВ не определён")
        elif not _ZV_CODE_RE.match(code):
            r["code_status"] = "проверить: формат кода"
            problems.append(f"«{r.get('name', '?')}» — необычный код «{code}»")
        else:
            r["code_status"] = "ok"
        seen[code] = seen.get(code, 0) + 1
    dups = sorted(c for c, n in seen.items() if c and c != "—" and n > 1)
    for r in rows:
        if str(r.get("code") or "").strip() in dups and r.get("code_status") == "ok":
            r["code_status"] = "проверить: дубль кода"
    for c in dups:
        problems.append(f"код {c} встречается несколько раз")
    for r in rows:
        r.setdefault("status", r["code_status"])
    ok = sum(1 for r in rows if r.get("code_status") == "ok")
    return {"ok": ok, "to_check": len(rows) - ok, "problems": problems, "duplicates": dups}


# ─────────────────────────────── формат для Excel 2003 ───────────────────────────────
CSV_ENCODING = "cp1251"
_CP1251_FIX = str.maketrans({
    "²": "2", "³": "3", "¹": "1", "⁰": "0", "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5",
    "œ": "–", "Œ": "–", "≤": "<=", "≥": ">=", "×": "x", "÷": "/", "−": "-", "‑": "-", "‒": "-", "―": "—",
    "′": "'", "″": '"', "≈": "~", "∙": "·", "⋅": "·", "√": "корень ", "∑": "сумма ", "Σ": "сумма ",
    "Δ": "дельта ", "α": "a", "β": "b", "γ": "g", "λ": "l", "μ": "мк", "ε": "e", "φ": "ф", "ρ": "р",
    "σ": "s", "τ": "т", "η": "з", "°": "°", " ": " ", " ": " ", " ": " ", "﻿": "",
    "⚠": "!", "✓": "+", "✗": "x", "→": "->", "←": "<-", "◈": "*",
})


def _cp1251(s: Any) -> str:
    """Текст, который Excel 2003 (кодировка Windows-1251) покажет без «кракозябр»: ²→2, ³→3, œ→– …;
    прочие символы вне 1251 — «?»."""
    t = "" if s is None else str(s)
    t = t.translate(_CP1251_FIX)
    t = _csv_text_safe(t)                       # v0.62 (аудит, C-07)
    return t.encode(CSV_ENCODING, "replace").decode(CSV_ENCODING)


def _excel_text_code(code: Any) -> str:
    """Код ЗВ для Excel: ="0301" (иначе Excel превращает 0301 в число 301)."""
    c = str(code or "").strip()
    return f'="{c}"' if re.fullmatch(r"\d{1,6}", c) else c


def _excel_iza(z: Any) -> str:
    z = str(z or "").strip()
    return f'="{z}"' if re.fullmatch(r"0\d+", z) else z


def _num(s: Any) -> float | None:
    try:
        return float(str(s).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _fmt_float(v: Any) -> str:
    """Число без потери знаков, с десятичной запятой (1.5856e-08 → 1,5856E-08)."""
    if v in (None, ""):
        return ""
    s = format(float(v), ".15g")
    if "e" in s:
        mant, exp = s.split("e")
        s = f"{mant}E{int(exp):+03d}"
    return s.replace(".", ",")


def _val(r: dict, fld: str) -> str:
    """Значение ТЕКСТОМ, как в томе (если текст и число согласованы), иначе — из числа."""
    t = str(r.get(fld + "_text") or "")
    v = r.get(fld)
    if t and (v in (None, "") or _num(t) == float(v)):
        return t.replace(".", ",")
    return _fmt_float(v) if v not in (None, "") else ""


def _vol_text(tok: str) -> str:
    tok = str(tok or "").strip()
    return f"том {tok}" if tok and not tok.lower().startswith("том") else tok


# ─────────────────────────────── запись файлов ───────────────────────────────
ARCHIVE_DIR = "_архив_выгрузок"
# бэкапы прежних версий программы лежали рядом с рабочими файлами: «uprza_vybrosy.до-20260926-235718.csv»
_OLD_BACKUP_RX = re.compile(r"^(?:uprza_.+|ЗАДАНИЕ_УПРЗА)\.до-\d{8}-\d{6}(?:-\d+)?\.(?:csv|txt)$")


class _Writer:
    """Запись файлов выгрузки: прежний файл — в подпапку «_архив_выгрузок» (бэкап); файл занят (открыт
    в Excel) → «имя (2).csv», выгрузка не падает (было: [Errno 13] Permission denied, а uprza_vybrosy.csv
    уже ушёл в бэкап). В backups — пути бэкапов ОТНОСИТЕЛЬНО папки выгрузки («_архив_выгрузок/…»)."""

    def __init__(self, out_dir: Path):
        self.out_dir = out_dir
        self.archive = out_dir / ARCHIVE_DIR
        self.stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.backups: list[str] = []
        self.busy: list[str] = []
        self.renamed: dict[str, str] = {}
        self.written: list[Path] = []

    def archive_path(self, p: Path, stamp: bool = True) -> Path:
        self.archive.mkdir(parents=True, exist_ok=True)
        base = f"{p.stem}.до-{self.stamp}" if stamp else p.stem
        b = self.archive / f"{base}{p.suffix}"
        k = 2
        while b.exists():
            b = self.archive / f"{base}-{k}{p.suffix}"
            k += 1
        return b

    def move_to_archive(self, p: Path, stamp: bool = True) -> str | None:
        """Перенести файл в архив выгрузок; вернуть путь относительно папки выгрузки (None — файл занят)."""
        try:
            b = self.archive_path(p, stamp)
            p.replace(b)
        except OSError:
            return None
        return f"{ARCHIVE_DIR}/{b.name}"

    def _same_as_archived(self, p: Path) -> bool:
        """Прежний файл уже лежит в архиве той же копией (Т9: архив пополнялся одинаковыми файлами при каждом
        перевыпуске без изменений) — второй раз не архивируем, файл просто перезаписывается."""
        try:
            if not self.archive.is_dir():
                return False
            cands = sorted(self.archive.glob(f"{p.stem}.до-*{p.suffix}"), key=lambda x: x.stat().st_mtime)
            return bool(cands) and cands[-1].read_bytes() == p.read_bytes()
        except OSError:
            return False

    def _backup(self, p: Path) -> str:
        if not p.exists():
            return "x"
        if self._same_as_archived(p):
            return "w"
        rel = self.move_to_archive(p)
        if rel:
            self.backups.append(rel)
            return "x"
        # Windows может разрешать запись, одновременно запрещая переименование.
        # Если резервной копии нет, попытка открыть файл с "w" сотрёт ручной ввод.
        raise PermissionError("Не удалось сохранить предыдущее содержимое.")

    def open(self, path: Path, *, encoding: str, backup: bool):
        cand = path
        for k in range(1, 30):
            try:
                from ..paths import check_directory, is_link_like
                check_directory(cand.parent)
                check_directory(self.archive)
                if cand.is_symlink() or cand.exists() and (not cand.is_file() or is_link_like(cand.lstat())):
                    raise PermissionError("Файл выгрузки недоступен.")
                mode = self._backup(cand)
                f = cand.open(mode, encoding=encoding, errors="replace", newline="")
                if cand != path:
                    self.renamed[path.name] = cand.name
                self.written.append(cand)
                return cand, f
            except (PermissionError, FileExistsError):
                if k == 1:
                    self.busy.append(path.name)
                cand = path.with_name(f"{path.stem} ({k + 1}){path.suffix}")
        raise PermissionError(f"не удалось записать {path.name}: все варианты имени заняты")


def _write_sources_csv(path: Path, iza: list[dict] | None = None, writer: _Writer | None = None) -> Path:
    """Источники выбросов: НОМЕРА ИЗА из томов (только рядом со словами «ИЗА / источник / ист.» и из
    таблиц «Параметры источников выбросов»; диапазоны развёрнуты), где упомянуты; параметры — пустые:
    высоту, диаметр, координаты и ГВС заполняет расчётчик по приложению тома. «Примечание» — где брать
    параметры; у номера, известного только из диапазона («5501-5510»), — что в приложении его нет."""
    headers = [
        "N_источника", "Тип (по легенде тома)", "Наименование",
        "Высота_м", "Диаметр_м", "X1", "Y1", "X2", "Y2",
        "Скорость_ГВС_м_с", "Объём_ГВС_м3_с", "Температура_ГВС_C", "Где_в_томе", "Том", "Примечание",
    ]
    w = writer or _Writer(path.parent)
    real, f = w.open(path, encoding=CSV_ENCODING, backup=writer is None)
    from ..pipeline.volumes import volume_token
    with f:
        cw = csv.writer(f, delimiter=";")
        cw.writerow([_cp1251(h) for h in headers])
        if not iza:
            cw.writerow(["—", "", _cp1251("номера ИЗА в томах не найдены — заполните по приложению тома "
                                          "«Параметры источников выбросов»")] + [""] * (len(headers) - 3))
            return real
        for it in iza:
            where = []
            pp = it.get("pages_params") or []
            pt = it.get("pages_text") or []
            if pp:
                where.append("Параметры источников выбросов: стр. " + ", ".join(str(p) for p in pp))
            elif it.get("in_params"):          # v0.63: том DOCX — страниц нет
                where.append("Параметры источников выбросов (том в формате DOCX — без номеров страниц)")
            if pt:
                where.append("упоминания в тексте: стр. " + ", ".join(str(p) for p in pt[:12])
                             + (" …" if len(pt) > 12 else ""))
            if not where and it.get("page") is not None:
                where.append(f"стр. {it['page']}")
            tok = volume_token(it.get("file", "")) or it.get("file", "")
            cw.writerow([_excel_iza(it["iza"]), "", _cp1251(it.get("name") or ""),
                         "", "", "", "", "", "", "", "", "",
                         _cp1251("; ".join(where)), _cp1251(_vol_text(tok)), _cp1251(it.get("note") or "")])
    return real


_EXT_HEADERS = ["Том", "Период", "Этап_строительства", "Год_эксплуатации", "Вид_строки", "Таблица", "Стр", "Лист"]
# только СВОДНЫЙ uprza_vybrosy.csv (v0.58, приёмки Т9–Т11): «Выброс_т_год» сводного — из строки с наибольшим г/с, а не
# наибольший годовой выброс (у 0301 примера 1,846948 при 7,497264 т/год в 2045 г.) — наибольший т/год отдельным
# столбцом и где он; у одного кода в томах разные наименования (0301 — три написания) — варианты тома отдельно.
# Построчные файлы по томам и периодам этих столбцов не получают (231 строка «Перечня» сверена с томами)
_SUMMARY_HEADERS = ["Т/год, максимум за год", "Где максимум т/год", "Наименования в томе"]


def _name_key(s: Any) -> str:
    """Наименование для сравнения написаний: пробелы и переносы, регистр, ё/е — не отличие."""
    return re.sub(r"\s+", " ", str(s or "")).strip().lower().replace("ё", "е")


def _ref_names() -> dict[str, str]:
    """Код ЗВ → наименование по справочнику веществ программы (data/entities/pollutants.yaml и пользовательский
    поверх — последний выигрывает, как в entities)."""
    out: dict[str, str] = {}
    try:
        from ..entities import pollutants
        for p in pollutants():
            c, n = str(p.get("code") or "").strip(), str(p.get("name") or "").strip()
            if c and n:
                out[c] = n
    except Exception:  # noqa: BLE001 — справочник вторичен: без него наименования остаются как в томе
        pass
    return out


def _short(s: Any, n: int = 48) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 2].rstrip() + "…"


def summary_extras(summary: list[dict], all_rows: list[dict]) -> list[dict]:
    """Сводка по веществам (строка с наибольшим г/с) → копии строк с полями только для сводного файла:
    t_year_max (+ _text) и t_year_max_where — наибольший т/год вещества по ВСЕМ строкам томов (строки перечня — этапы
    строительства и годы эксплуатации — и итоги за период; лист расчёта одного источника — нет), где он;
    names_other — другие написания кода в томах; name — по справочнику программы, если написаний больше одного и код
    в справочнике есть (иначе как было — из строки с наибольшим г/с); name_table — наименование той строки."""
    from .uprza_emissions import KIND_SHEET, period_key
    from ..pipeline.volumes import volume_token
    by_code: dict[str, list[dict]] = {}
    for r in all_rows or []:
        by_code.setdefault(str(r.get("code") or ""), []).append(r)
    ref = _ref_names()
    out: list[dict] = []
    for s in summary:
        code = str(s.get("code") or "")
        grp = by_code.get(code, [])
        s2 = dict(s, name_table=s.get("name", ""))
        # наибольший т/год (значение — как в томе; одинаковое в нескольких строках — первая и сколько ещё)
        best, same = None, 0
        for r in grp:
            if r.get("kind") == KIND_SHEET or r.get("t_year") in (None, ""):
                continue
            v = float(r["t_year"])
            if best is None or v > float(best["t_year"]):
                best, same = r, 0
            elif v == float(best["t_year"]):
                same += 1
        if best is not None:
            s2["t_year_max"], s2["t_year_max_text"] = best.get("t_year"), best.get("t_year_text", "")
            when = f"{best['year']} г." if best.get("year") else _short(best.get("stage"))
            parts = [_vol_text(volume_token(best.get("file", "")) or best.get("file", "")),
                     period_key(best.get("period", "")), when, best.get("kind") or "",
                     f"стр. {best['page']}" if best.get("page") is not None else ""]
            s2["t_year_max_where"] = ", ".join(p for p in parts if p) + \
                (f" (то же значение ещё в {same} строк{'е' if same == 1 else 'ах'})" if same else "")
        # написания кода в томах
        variants: list[str] = []
        for r in [s] + grp:
            nm = re.sub(r"\s+", " ", str(r.get("name") or "")).strip()
            if nm and _name_key(nm) not in {_name_key(x) for x in variants}:
                variants.append(nm)
        if len(variants) > 1:
            chosen = ref.get(code) or s.get("name", "")
            s2["name"] = chosen
            s2["names_other"] = [v for v in variants if _name_key(v) != _name_key(chosen)]
            s2["name_ref"] = bool(ref.get(code))
        out.append(s2)
    return out


def _write_pollutants_csv(path: Path, rows: list[dict], extended: bool = False,
                          writer: _Writer | None = None, summary: bool = False) -> Path:
    headers = ["Код_ЗВ", "Наименование_ЗВ", "Выброс_г_с", "Выброс_т_год", "N_источника", "Статус"]
    if extended:
        headers += _EXT_HEADERS
    summary = summary and extended                 # столбцы сводного — только при данных из таблиц томов
    if summary:
        headers += _SUMMARY_HEADERS
    w = writer or _Writer(path.parent)
    real, f = w.open(path, encoding=CSV_ENCODING, backup=writer is None)
    with f:
        cw = csv.writer(f, delimiter=";")
        cw.writerow([_cp1251(h) for h in headers])
        if not rows:
            cw.writerow(["—", _cp1251("ЗВ не распознаны — заполните вручную по таблице выбросов ПМООС"), "", "", "", ""]
                        + ([""] * len(_EXT_HEADERS) if extended else []) + ([""] * len(_SUMMARY_HEADERS) if summary else []))
            return real
        for r in rows:
            base = [_excel_text_code(r.get("code")), _cp1251(r.get("name", "")), _val(r, "g_s"), _val(r, "t_year"),
                    _excel_iza(r.get("iza", "")), _cp1251(r.get("status", ""))]
            if extended:
                base += [_cp1251(_vol_text(r.get("volume", ""))), _cp1251(r.get("period_key", "")),
                         _cp1251(r.get("stage", "")), r.get("year", ""), _cp1251(r.get("kind", "")),
                         _cp1251(r.get("table", "")), r.get("page", "") if r.get("page") is not None else "",
                         r.get("sheet", "")]
            if summary:
                base += [_val(r, "t_year_max"), _cp1251(r.get("t_year_max_where", "")),
                         _cp1251(" | ".join(r.get("names_other") or []))]
            cw.writerow(base)
    return real


def _period_counts(grp: list[dict]) -> str:
    """«этапы: Земляные… — 13, …; Всего за период — 13; расчёт источника — 8» / «2025 г. — 10, …»."""
    from collections import OrderedDict
    c: "OrderedDict[str, int]" = OrderedDict()
    for r in grp:
        if r.get("year"):
            key = f"{r['year']} г."
        elif r.get("stage"):
            st = r["stage"]
            key = st if len(st) <= 48 else st[:46].rstrip() + "…"
        elif r.get("kind") == "расчёт источника":
            key = f"расчёт источника {r.get('iza') or ''}".strip()
        else:
            key = r.get("kind") or "прочее"
        c[key] = c.get(key, 0) + 1
    return "; ".join(f"{k} — {n}" for k, n in c.items())


def _sheet_offset(rows: list[dict]) -> int | None | str:
    """Разница «страница PDF − номер листа по штампу» по строкам выгрузки: число, если она одна и та же
    на всех страницах со штампом; «разная» — если различается; None — штампов нет."""
    diffs = {int(r["page"]) - int(r["sheet"]) for r in rows
             if r.get("page") is not None and str(r.get("sheet") or "").isdigit()}
    if not diffs:
        return None
    return diffs.pop() if len(diffs) == 1 else "разная"


def _page_col_text(offset: int | None | str) -> str:
    """Описание столбца «Стр» по данным штампов (не «на 1 меньше» для всех объектов подряд)."""
    if offset is None:
        return "Стр — страница PDF;"
    if offset == "разная":
        return "Стр — страница PDF (печатный номер листа по штампу — в столбце «Лист», разница не везде одна);"
    if offset == 0:
        return "Стр — страница PDF (совпадает с печатным номером листа);"
    word = "меньше" if offset > 0 else "больше"
    return f"Стр — страница PDF (печатный номер листа на {abs(offset)} {word} — см. столбец «Лист»);"


def _standalone_tables_text(tabs: list[dict]) -> list[str]:
    """Отдельные таблицы файлов DOCX/XLSX (у них нет текста страницы): что разобрано, что нет."""
    if not tabs:
        return []
    from ..pipeline.volumes import volume_token
    out = ["", "ОТДЕЛЬНЫЕ ТАБЛИЦЫ ФАЙЛОВ (DOCX/XLSX: таблица хранится отдельно от текста, подпись таблицы",
           "с ней не связана):"]
    if all(t.get("placed") for t in tabs):
        # v0.63 (C-09): том DOCX нового индекса — таблица стоит на своём месте, подпись и период берутся из текста над ней
        out = ["", "ТАБЛИЦЫ ТОМОВ В ФОРМАТЕ DOCX С КОДАМИ ВЕЩЕСТВ (таблица Word читается на своём месте в документе;",
               "страниц у тома DOCX нет — место названо номером абзаца и номером таблицы):"]
    parsed = [t for t in tabs if t.get("parsed")]
    other = [t for t in tabs if not t.get("parsed")]
    for t in parsed[:30]:
        vol = _vol_text(volume_token(t.get("file", "")) or t.get("file", ""))
        if t.get("placed"):
            cap = re.sub(r"\s+", " ", str(t.get("caption") or "")).strip()
            what = (f"«{cap[:110]}{'…' if len(cap) > 110 else ''}»" if cap
                    else "таблица без подписи «Таблица N» — период взят из текста над ней, иначе «период не указан»")
            out.append(f"  • {vol}, {t.get('loc') or 'таблица'}: " + ("продолжение перечня — " if t.get("continues") else "")
                       + f"{what} — разобрано строк {t.get('rows', 0)}.")
            continue
        out.append(f"  • {vol}, {t.get('loc') or 'таблица'}: разобрана как «Перечень загрязняющих веществ» — "
                   f"строк {t.get('rows', 0)}; период — по тексту самой таблицы, иначе «период не указан».")
    if other:
        names = "; ".join(f"{_vol_text(volume_token(t.get('file', '')) or t.get('file', ''))}, "
                          f"{t.get('loc') or 'таблица'} (строк с кодами {t.get('code_rows', 0)})" for t in other[:15])
        out.append(f"  • не разбирались — с кодами веществ, но без столбцов «класс опасности, г/с, т/год» "
                   f"(ПДК, фон, результаты расчёта и т. п.): {names}" + (" …" if len(other) > 15 else "") + ".")
        out.append("    Если среди них есть таблица выбросов — перенесите её значения по тому вручную.")
    return out


def _write_task_txt(path: Path, project: str, rows: list[dict], extra: dict,
                    validation: dict | None = None, writer: _Writer | None = None) -> Path:
    groups = extra.get("groups") or {}
    have_tables = bool(groups)
    lines = [
        "ЗАДАНИЕ НА ВНЕСЕНИЕ ДАННЫХ В УПРЗА «ЭКОЛОГ» / ИНТЕГРАЛ",
        "=" * 60,
        f"Проект: {project}",
        f"Сформировано: {datetime.now().strftime('%d.%m.%Y %H:%M')}",
        f"Источник данных: {extra.get('origin') or 'раздел ПМООС (ответы Модуля 4)'}.",
        *extra.get("report", {}).get("lines", []),
        "",
        "СВЕРКА ПЕРЕНОСА ИЗ РАСЧЁТНЫХ ЛИСТОВ В ПРИЛОЖЕНИЕ УПРЗА",
        *extra.get("transfer", []),
        "",
        "ПАРАМЕТРЫ ИСТОЧНИКОВ И ДВЕ СВОДКИ ПО ВЕЩЕСТВАМ",
        *extra.get("reconciliation", []),
        "",
        "АВТОДОРОГА · РАСЧЁТ 3.2 И ОТЧЁТЫ ЭКСПЛУАТАЦИИ 4.3",
        *extra.get("traffic", []),
        "",
        "ВЫГРУЗКА СПРАВОЧНАЯ: это перенос таблиц выбросов тома в Excel для сверки и ручного ввода",
        "в УПРЗА. Полнота переноса проверена по итоговым строкам «Всего веществ» самого тома (см. «Статус»),",
        "отдельные цифры при необходимости сверьте с томом выборочно; правильность расчётов в томе выгрузка",
        "не проверяет; параметры источников берутся из приложения тома.",
        "",
        "ФАЙЛЫ ВЫГРУЗКИ (CSV для Excel: кодировка Windows-1251, разделитель «;», десятичная запятая —",
        "открываются двойным щелчком, числа — числами):",
    ]
    if have_tables:
        lines += [
            "  • uprza_vybrosy_том-<том>_<период>.csv — строки таблиц выбросов ПО ТОМАМ (пусковым комплексам)",
            "    и ПЕРИОДАМ. Для расчёта рассеивания брать файл СВОЕГО тома и периода (список ниже);",
        ]
    lines += [
        "  • uprza_vybrosy.csv — сводка ТОЛЬКО ДЛЯ ОРИЕНТИРОВКИ: по каждому веществу одна строка тома",
        "    с наибольшим г/с (г/с и т/год — из этой же строки, с томом, периодом, этапом/годом и страницей).",
        "    «Выброс_т_год» в ней — из строки с наибольшим г/с, это НЕ наибольший годовой выброс вещества:",
        "    наибольший т/год — в столбце «Т/год, максимум за год» (где он — в «Где максимум т/год»; при выгрузке",
        "    из таблиц томов). Тома и периоды в нём смешаны — для расчёта не годится;",
        "  • uprza_istochniki.csv — № источников выбросов (ИЗА), найденные в томах, и где они указаны.",
        "    Высоту, диаметр, координаты и параметры ГВС заполняет расчётчик по приложению тома",
        "    «Параметры источников выбросов». «Примечание» — где брать параметры источника; номер,",
        "    который в томе есть только внутри диапазона («Источник №5501-5510 (ДЭС)»), помечен: в",
        "    приложении «Параметры источников выбросов» он может быть не указан отдельно — уточните по тому.",
        f"  Прежние версии файлов перед перезаписью сохраняются в подпапку «{ARCHIVE_DIR}».",
        "  Файл, открытый в Excel, не перезаписывается: новая выгрузка пишется рядом под именем «имя (2).csv»",
        "  (если так случилось, это сказано в конце задания). Открывайте файл с «(2)» или закройте Excel",
        "  и повторите выгрузку — иначе перед вами будет прежняя выгрузка.",
        "",
        "СТОЛБЦЫ:",
        "  Код_ЗВ — как в томе (записан как =\"0301\", чтобы Excel не убрал ведущий ноль);",
        "  Выброс_г_с, Выброс_т_год — как в томе, без округления (запись 1,5856000E-08 — тоже число);",
        "    пустой г/с — в томе прочерк (блок «Всего за период»: в томе даны только годовые т/год);",
        "  N_источника — заполнен только там, где номер указан у самой строки (лист расчёта одного",
        "    источника, например ДЭС «Источник: 5501-5510»). Там это ДИАПАЗОН ТЕКСТОМ («5501-5510»), а в УПРЗА",
        "    источник вносится по одному номеру: разверните диапазон вручную (5501, 5502, … 5510) и по тому",
        "    уточните, относятся ли значения листа к каждому источнику диапазона. В таблицах «Перечень загрязняющих веществ»",
        "    № ИЗА не указывается — он берётся из приложения тома «Параметры источников выбросов»",
        "    (номера и страницы — в uprza_istochniki.csv);",
        "  Том — текстом, «том 6.1» (иначе Excel превращает номер тома в дату);",
        "  Период — строительство / эксплуатация, по подписи СВОЕЙ таблицы (ближайшей выше строки);",
        "  Этап_строительства — заголовок блока таблицы тома (например «Монтажные работы + …»,",
        "    «Всего за период реконструкции»); Год_эксплуатации — год блока (2025, 2045);",
        "  Вид_строки — «строка перечня» (таблица «Перечень загрязняющих веществ», этап или год),",
        "    «итог за период» (блок «Всего за период…»), «расчёт источника» (лист расчёта одного",
        "    источника в приложении тома);",
        "  Таблица — подпись таблицы тома; " + _page_col_text(extra.get("sheet_offset")),
        "  Лист — номер листа по штампу страницы.",
        "  Только в сводном uprza_vybrosy.csv (v0.58):",
        "  Т/год, максимум за год — наибольший т/год вещества по всем томам и периодам: из строк перечня",
        "    (этапы строительства, годы эксплуатации) и итогов за период; лист расчёта одного источника не",
        "    учитывается. Значение — как в томе; это НЕ сумма по томам (пусковые комплексы не складываются);",
        "  Где максимум т/год — том, период, этап или год, вид строки и страница этого значения (если то же",
        "    значение есть в нескольких строках — первая из них и сколько ещё);",
        "  Наименования в томе — заполнен, если у одного кода в таблицах томов разные наименования: тогда в",
        "    «Наименование_ЗВ» — наименование по справочнику веществ программы (если код в нём есть, иначе —",
        "    из строки с наибольшим г/с), а остальные написания из томов — здесь, через « | ».",
        "",
        "⚠ НЕ СКЛАДЫВАЙТЕ столбцы Выброс_г_с и Выброс_т_год целиком: в одном файле тома и периода —",
        "  строки разных этапов (годов) и разных видов. «итог за период» — итоговые т/год тома за весь",
        "  период (берите их из этой строки: сумма этапов с ними может не совпадать), «расчёт источника» —",
        "  расчёт одного источника из приложения; г/с разных этапов и годов не складываются. Для сводной",
        "  таблицы или суммы сначала отфильтруйте «Вид_строки» и «Этап_строительства» / «Год_эксплуатации».",
        "",
        "СТАТУС (контроль переноса данных из тома):",
        "  «сверено с итогом блока тома…» — число веществ блока и суммы г/с и т/год совпали со строкой",
        "     «Всего веществ» ЭТОГО ЖЕ блока тома (тот же том, таблица, период, этап/год): строки блока",
        "     перенесены все и без сдвига значений; отдельные цифры при необходимости сверьте с томом;",
        "     «… с точностью до округления (разница …)» — сумма отличается от итога тома не больше, чем",
        "     допускает округление: каждая строка в томе округлена отдельно, итог — по точным значениям;",
        "  «проверить: …» — число веществ или сумма с итогом тома не сошлись: сверьте блок с томом;",
        "  «справочно: расчёт одного источника…» — лист расчёта в приложении, с «Перечнем» не сверяется;",
        "  «не сверялось: …» — у таблицы нет итоговой строки или подписи.",
    ]
    if have_tables:
        total = sum(len(g) for g in groups.values())
        ok = sum(1 for g in groups.values() for r in g if str(r.get("status", "")).startswith("сверено"))
        chk = sum(1 for g in groups.values() for r in g if str(r.get("status", "")).startswith("проверить"))
        ref = sum(1 for g in groups.values() for r in g if str(r.get("status", "")).startswith("справочно"))
        lines += ["", "КОНТРОЛЬ ПОЛНОТЫ ПЕРЕЧНЕЙ ВЕЩЕСТВ В CSV",
                  f"ИТОГ КОНТРОЛЯ: строк {total}; сверено с итогами тома — {ok}; проверить — {chk}; "
                      f"справочно (расчёт источника) — {ref}; не сверялось — {total - ok - chk - ref}."]
        lines += ["", "ВЫБРОСЫ ПО ТОМАМ (ПУСКОВЫМ КОМПЛЕКСАМ) И ПЕРИОДАМ:"]
        names = extra.get("files_by_label") or {}
        for label, grp in groups.items():
            fname = names.get(label) or ""
            lines.append(f"  • {label}: {len(grp)} строк ({len({r['code'] for r in grp})} веществ) → {fname}")
            lines.append(f"      {_period_counts(grp)}")
        if any(k.endswith("период не указан") for k in groups):
            lines.append("  Группа «период не указан» — таблица без подписи периода: период определить по тому.")
    lines += _standalone_tables_text(extra.get("tables") or [])
    lines += ["", f"ВЕЩЕСТВА В ТАБЛИЦАХ ТОМОВ ({len(rows)}):" if have_tables
              else f"ВЕЩЕСТВА ИЗ ОТВЕТОВ ИИ (БЕЗ ЗНАЧЕНИЙ) ({len(rows)}):"]
    if rows:
        for r in rows:
            line = f"  – [{r['code']}] {r['name']}"
            if r.get("summary_name") is not None:      # v0.58: у кода в томах разные наименования
                if _name_key(r["summary_name"]) != _name_key(r["name"]):
                    line += (f"; в сводном — «{r['summary_name']}»"
                             + (" (по справочнику программы)" if r.get("name_ref") else ""))
                if r.get("others"):
                    line += "; в томах также: " + " | ".join(f"«{x}»" for x in r["others"])
            lines.append(line)
    else:
        lines.append("  (не распознано автоматически — заполните вручную)")
    if validation:
        lines += ["", f"ЗАПИСЬ КОДОВ ЗВ (проверяется только запись кода — 4 цифры, без дублей; значения этой "
                      f"проверкой не сверяются): верно — {validation.get('ok', 0)} из {len(rows)}."]
        for prob in validation.get("problems", [])[:30]:
            lines.append(f"  ⚠ {prob}")
    only_ai = extra.get("only_in_answers") or []
    if only_ai:
        lines += ["", "Упомянуты в ответах ИИ, но в таблицах томов НЕ найдены (сверьте с томом вручную):"]
        lines += [f"  – [{r['code']}] {r['name']}" for r in only_ai[:40]]
    if not have_tables and (extra.get("g_s_found") or extra.get("t_year_found")):
        lines += [
            "",
            "ОБНАРУЖЕННЫЕ В ОТВЕТАХ ЧИСЛОВЫЕ ЗНАЧЕНИЯ ВЫБРОСОВ (для сверки оператором):",
            "  г/с: " + (", ".join(extra["g_s_found"][:30]) or "—"),
            "  т/год: " + (", ".join(extra["t_year_found"][:30]) or "—"),
        ]
    lines += [
        "",
        "ПОРЯДОК РАБОТЫ:",
        "  1. Создайте/откройте проект в УПРЗА «Эколог».",
        "  2. Внесите источники выбросов (№ — из uprza_istochniki.csv): тип, высоту, диаметр устья,",
        "     координаты, параметры газовоздушной смеси — по приложению тома «Параметры источников».",
        "  3. Для каждого источника задайте перечень ЗВ и выбросы (г/с, т/год) по таблицам тома;",
        "     файл своего тома и периода — для сверки (этап/год — в столбцах).",
        "  4. Выполните расчёт рассеивания, постройте карты рассеивания и СЗЗ.",
        "  5. Результаты расчёта (наибольшие концентрации веществ в долях ПДК) сохраните из УПРЗА в txt / csv /",
        "     xlsx и загрузите в программе: вкладка УПРЗА → «📥 Импортировать результаты…» (формат — ниже).",
        "",
        "ИМПОРТ РЕЗУЛЬТАТОВ РАСЧЁТА В ПРОГРАММУ (какой файл подойдёт):",
    ] + ["  " + x for x in IMPORT_FORMAT] + [
        "",
        "СПРАВОЧНИК ЗВ: коды и наименования переносятся из таблиц тома как есть (в сводном файле у кода с",
        "  разными наименованиями в томах — наименование справочника, см. «Наименования в томе»). Справочник",
        "  (data/entities/pollutants.yaml) нужен и для строк, где наименование начинается со",
        "  строчной буквы («0123 диЖелезо триоксид…»): такая строка берётся, если её код есть в",
        "  справочнике. Перечень веществ сверьте с таблицами ПМООС и действующим перечнем ЗВ",
        "  (распоряжение Правительства РФ № 2909-р).",
    ]
    for ordinary, actual in (extra.get("renamed") or {}).items():
        if ordinary in ("uprza_istochniki.csv", "uprza_vybrosy.csv"):
            lines = [text.replace(ordinary, actual) for text in lines]
    from .uprza_participation import assignment
    lines.extend(assignment(extra.get("report", {}).get("participation", [])))
    busy = extra.get("busy") or []
    if busy:
        ren = extra.get("renamed") or {}
        lines += ["", "⚠ ПРЕЖНИЕ ФАЙЛЫ ЗАНЯТЫ ИЛИ НЕДОСТУПНЫ ДЛЯ АРХИВИРОВАНИЯ:"]
        lines += [f"  – {b} → новая выгрузка записана в «{ren.get(b, '?')}»" for b in busy]
        lines.append("  Закройте Excel и повторите выгрузку, чтобы обновить основные файлы.")
    if extra.get("left"):
        lines += ["", "⚠ Не используйте оставшиеся файлы от прежней выгрузки:", *extra["left"]]
    w = writer or _Writer(path.parent)
    real, f = w.open(path, encoding="utf-8-sig", backup=True)
    with f:
        f.write("\n".join(lines) + "\n")
    return real


def build_uprza_export(project: str, out_dir: Path | str | None = None) -> dict[str, Any]:
    from ..core.filelock import file_lock
    from . import uprza_delivery
    root = project_paths(project)["root"]
    with file_lock(root / "uprza_export.lock", timeout=1, what="выгрузка УПРЗА"):
        expected = uprza_delivery._input(root)
        result = _build(project, out_dir, expected=expected)
        if out_dir is None:
            result["revision"] = uprza_delivery.save(project, result, expected=expected)
        return result


def _export_catalog():
    """Малого резервного списка недостаточно для разбора строк с кодами ЗВ."""
    import yaml
    from .. import entities
    from . import uprza_emissions
    from .uprza_index import ExportSourceError

    entries = []
    for bundled, root in ((True, entities._PKG_DATA), (False, entities._USER_DATA)):
        file = root / "pollutants.yaml"
        try:
            if not bundled and not file.exists():
                continue
            data = yaml.safe_load(file.read_text(encoding="utf-8"))
            if not bundled and data is None:
                continue
            items = data.get("pollutants") if isinstance(data, dict) else None
            if not isinstance(items, list) or (bundled and not items):
                raise ValueError
            for entry in items:
                if (not isinstance(entry, dict) or not isinstance(entry.get("name"), str)
                        or not entry["name"].strip() or not isinstance(entry.get("aliases", []), list)
                        or any(not isinstance(a, str) or not a.strip() for a in entry.get("aliases", []))
                        or (bundled and not re.fullmatch(r"[0-9]{4}", str(entry.get("code", ""))))):
                    raise ValueError
            entries.extend(items)
        except (OSError, ValueError, yaml.YAMLError, RecursionError) as exc:
            action = ("Распакуйте программу целиком из проверенного ZIP и перезапустите её."
                      if bundled else "Проверьте дополнения в папке entities своего профиля.")
            label = "встроенный" if bundled else "пользовательский"
            raise ExportSourceError(
                f"Не удалось прочитать {label} справочник веществ pollutants.yaml. "
                f"Выгрузка остановлена до записи файлов. {action}"
            ) from exc
    codes = {str(item["code"]).strip() for item in entries if item.get("code")}
    if entries != entities.pollutants() or codes != uprza_emissions._known_codes():
        raise ExportSourceError("Справочник веществ изменился. Перезапустите программу и повторите выгрузку. "
                                "Прежние файлы сохранены.")
    return entries


def _build(project: str, out_dir: Path | str | None, *, expected=None) -> dict[str, Any]:
    """Сформировать выгрузку для УПРЗА. Возвращает словарь путей (первый ключ — 'istochniki', его
    открывает GUI) + 'backups' (бэкапы этой выгрузки: «_архив_выгрузок/…»), 'busy', 'stale' (устаревшие
    файлы прежних выгрузок, перенесены в архив), 'archived' (старые бэкапы из корня папки — в архив).

    out_dir — папка выгрузки (по умолчанию out/ проекта). Файл занят (открыт в Excel) — выгрузка
    НЕ падает: пишется «имя (2).csv», в результате 'busy' — какие файлы были заняты."""
    catalog = _export_catalog()
    rows, extra = collect_emissions(project)
    ai_rows = list(rows)
    # v0.55: настоящие г/с и т/год — из таблиц выбросов томов ООС в базе
    from .uprza_emissions import collect_from_index
    from .uprza_index import ExportSourceError
    try:
        irows, info = collect_from_index(project)
    except ExportSourceError:
        raise
    except Exception as exc:
        raise ExportSourceError("Не удалось прочитать данные УПРЗА. Сверьте индекс и повторите выгрузку.") from exc
    extra["iza"] = info.get("iza") or []
    uncertain = {(r["file"], r["iza"]) for r in info.get("participation", []) if r["status"] != "read"}
    extra["iza"] = [
        dict(it, note="Возможный адрес по индексу. Сверьте строку и графу учёта в оригинале.")
        if it.get("in_params") and (it["file"], it["iza"]) in uncertain else it
        for it in extra["iza"]
    ]
    if irows:
        from ..pipeline.volumes import volume_token
        from .uprza_emissions import period_key
        known = {r["code"] for r in irows}
        rows = []
        for r in irows:
            rows.append(dict(r, volume=volume_token(r.get("file", "")) or r.get("file", ""),
                             period_key=period_key(r.get("period", "")), row_status=r.get("status", "")))
        # v0.58: наибольший т/год и написания наименования — только для сводного файла (summary_extras)
        rows = summary_extras(rows, info.get("rows") or [])
        extra["only_in_answers"] = [r for r in ai_rows if r.get("code") not in known and r.get("code") != "—"]
        extra["origin"] = (f"таблицы выбросов томов ООС в базе проекта: "
                           + "; ".join(f"{f} ({n} строк)" for f, n in (info.get("per_file") or {}).items()))
        # ПО ТОМАМ (ПК) И ПЕРИОДАМ — отдельные файлы (сводный CSV — только для ориентировки)
        from .uprza_emissions import split_rows, summary_check
        extra["groups"] = {f"{tok} · {per}": summary_check(grp)
                           for (tok, per), grp in split_rows(info.get("rows") or []).items()}
        if not extra["groups"]:
            raise ExportSourceError("Не определены таблицы по томам. Проверьте исходные документы.")
    else:
        extra["origin"] = ("для CSV не получены перечни веществ из основной части томов. "
                           + ("По тексту ответов собраны только названия без значений. " if rows else "")
                           + "Сверка приложений показана отдельно")
    from .uprza_transfer import notices
    from . import uprza_reconcile, uprza_traffic
    extra["transfer"] = notices(info.get("transfer"))
    extra["reconciliation"] = uprza_reconcile.notices(info.get("reconciliation"))
    extra["traffic"] = uprza_traffic.notices(info.get("traffic"))
    extra["tables"] = info.get("tables") or []                       # отдельные таблицы DOCX/XLSX
    extra["sheet_offset"] = _sheet_offset(info.get("rows") or [])   # «Стр» против номера листа
    validation = validate_pollutants(rows)  # запись кодов (М6): code_status
    for r in rows:
        cs = r.get("code_status", "")
        rs = r.get("row_status") or ""
        if irows:
            r["status"] = ("формат кода верен" if cs == "ok" else cs) + (f"; строка тома — {rs}" if rs else "")
        else:
            r["status"] = ("формат кода верен" if cs == "ok" else cs) + "; значения не найдены — внесите по тому"
    from .uprza_delivery import describe, _input
    extra["report"] = describe(info, extra.get("groups", {}), len(rows))
    if catalog != _export_catalog():
        raise ExportSourceError("Справочник веществ изменился. Повторите выгрузку. Прежние файлы сохранены.")
    if expected is not None and _input(project_paths(project)["root"]) != expected:
        raise ExportSourceError("Исходные данные задания изменились. Повторите выгрузку. Прежние файлы сохранены.")
    out = Path(out_dir) if out_dir else project_paths(project)["out"]
    if not irows and any(out.glob("uprza_vybrosy_том-*.csv")):
        raise ExportSourceError("Не нашлись таблицы выбросов. Прежняя выгрузка по томам сохранена. "
                                "Проверьте редакцию и наличие таблиц в разделе «Данные».")
    out.mkdir(parents=True, exist_ok=True)
    w = _Writer(out)
    # бэкапы прежних версий программы («uprza_vybrosy.до-20260926-235718.csv» рядом с рабочими файлами,
    # в старой кодировке) — в архив выгрузок, имена не меняются
    archived: list[str] = []
    for p in sorted(out.iterdir()):
        if p.is_file() and _OLD_BACKUP_RX.match(p.name):
            rel = w.move_to_archive(p, stamp=False)
            if rel:
                archived.append(rel)

    # БЭКАП ПЕРЕД ПЕРЕЗАПИСЬЮ (находка аудита): эти CSV инженер ДОЗАПОЛНЯЕТ ВРУЧНУЮ —
    # прежние файлы сохраняются в «_архив_выгрузок» с отметкой времени; занятый файл не трогается.
    src = _write_sources_csv(out / "uprza_istochniki.csv", extra.get("iza"), writer=_BackupWriter(w))
    pol = _write_pollutants_csv(out / "uprza_vybrosy.csv", rows, extended=bool(irows), writer=_BackupWriter(w),
                                summary=True)
    result: dict[str, Any] = {"istochniki": src, "vybrosy": pol}
    files_by_label: dict[str, str] = {}
    per_paths: dict[str, Path] = {}
    # ФАЙЛЫ ПО ТОМАМ И ПЕРИОДАМ: uprza_vybrosy_том-6.1_строительство.csv и т. п.
    for group, (label, grp) in zip(extra["report"]["groups"], (extra.get("groups") or {}).items()):
        safe = re.sub(r"[^\w.\-]+", "_", label.replace(" · ", "_")).strip("_")
        group["key"] = f"vybrosy_{safe}"
        pth = out / f"uprza_vybrosy_том-{safe}.csv"
        _tok, _per = (label.split(" · ") + [""])[:2]
        real = _write_pollutants_csv(pth, [dict(r, volume=_tok, period_key=_per) for r in grp],
                                     extended=True, writer=w)
        files_by_label[label] = real.name
        per_paths[f"vybrosy_{safe}"] = real
    extra["files_by_label"] = files_by_label
    # устаревшие файлы прежних выгрузок (например «…_период_не_указан.csv») — в архив, не удаляя
    stale: list[str] = []
    left: list[str] = []
    written = {p.name for p in w.written}
    for p in sorted(out.glob("uprza_vybrosy_том-*.csv")) + sorted(out.glob("* (*).csv")):
        if p.name in written or p.name in w.busy or ".до-" in p.name or not p.exists():
            continue
        if not re.match(r"(uprza_vybrosy_том-.+|uprza_istochniki \(\d+\)|uprza_vybrosy \(\d+\))\.csv$", p.name):
            continue
        rel = w.move_to_archive(p)
        if rel:
            stale.append(p.name)
            w.backups.append(rel)
        else:
            left.append(p.name)
    extra["left"] = left
    extra["busy"], extra["renamed"] = w.busy, w.renamed
    task = _write_task_txt(out / "ЗАДАНИЕ_УПРЗА.txt", project, _summary_for_task(rows), extra, validation, writer=w)
    result["zadanie"] = task
    result["report"] = extra["report"]
    result["transfer"] = extra["transfer"]
    result["reconciliation"] = extra["reconciliation"]
    result["reconciliation_issues"] = uprza_reconcile.conflicts(info.get("reconciliation"))
    result["traffic"] = extra["traffic"]
    result["traffic_rows"] = uprza_traffic.groups(info.get("traffic"))
    result["backups"] = w.backups
    result["busy"] = w.busy
    result["stale"] = stale
    result["left"] = left
    result["archived"] = archived
    result.update(per_paths)
    return result


class _BackupWriter:
    """Тот же _Writer, но с бэкапом прежнего файла (istochniki/vybrosy дозаполняются вручную)."""

    def __init__(self, w: _Writer):
        self.w = w

    def open(self, path: Path, *, encoding: str, backup: bool):
        return self.w.open(path, encoding=encoding, backup=True)


def _summary_for_task(rows: list[dict]) -> list[dict]:
    """Вещества для ЗАДАНИЯ: наименование — как в таблице тома (строка с наибольшим г/с); если у кода в томах
    разные написания — и наименование сводного файла (по справочнику) и другие написания (v0.58)."""
    out = []
    for r in rows:
        it = {"code": r.get("code", ""), "name": r.get("name_table") or r.get("name", "")}
        if r.get("names_other") is not None:
            it["summary_name"] = r.get("name", "")
            it["name_ref"] = bool(r.get("name_ref"))
            it["others"] = [x for x in (r.get("names_other") or []) if _name_key(x) != _name_key(it["name"])]
        out.append(it)
    return out


# ─────────────── v0.62 (аудит, C-07): текстовое поле CSV для Excel ───────────────
_CSV_FORMULA_START = ("=", "+", "-", "@")
_CSV_NUMBER_RX = re.compile(r"[+\-]?\d+(?:[.,]\d+)?(?:[eE][+\-]?\d+)?")
CSV_CELL_MAX = 32000


def _csv_text_safe(t: str) -> str:
    """Текстовое поле CSV: без управляющих символов (в тексте томов из PDF они бывают); текст, который Excel при открытии
    CSV принял бы за формулу («=…», «+…», «-…», «@…»: ошибка #ИМЯ? вместо текста), — с апострофом впереди; длиннее
    предела ячейки Excel — с пометкой. Числа («-5»), прочерк «-» и пустое — как есть."""
    from .common import clean_ctrl
    t = clean_ctrl(t)
    if t.startswith(_CSV_FORMULA_START) and t.strip() not in ("-", "+") and not _CSV_NUMBER_RX.fullmatch(t.strip()):
        t = "'" + t
    if len(t) > CSV_CELL_MAX:
        t = t[:CSV_CELL_MAX].rstrip() + " … [обрезано — полный текст в томе]"
    return t
