"""Связь решения о месте с конкретной редакцией исходного тома."""
from __future__ import annotations

import json
import re
from pathlib import Path

STALE = ("Прежнее место не подтверждено для этой редакции тома. "
         "Сверьте пункт, заголовок и цитату. Выберите место заново.")
UNBOUND = ("У прежнего места нет сведений об исходной редакции тома. "
           "Сверьте пункт, заголовок и цитату. Выберите место заново.")


def source_files(src: Path) -> list[Path]:
    """Word и относящиеся к нему исходники конверсии, без архивов замен."""
    from ..paths import check_directory, is_link_like
    originals = src.parent / "_orig"
    check_directory(originals)
    paths = [src]
    if originals.is_dir():
        paths.extend(sorted(p for p in originals.iterdir() if p.stem.casefold() == src.stem.casefold()))
    for p in paths:
        if p.is_symlink() or is_link_like(p.lstat()) or not p.is_file():
            raise ValueError(f"Вместо исходника «{p.name}» указан каталог или ссылка. Проверьте папку томов.")
    return paths


def edition(src: Path) -> dict:
    from .docx_writer import _file_key
    return {p.relative_to(src.parent).as_posix(): _file_key(p) for p in source_files(src)}


def select_source(directory: Path, token: str) -> Path:
    from .docx_writer import _src_volume_token
    sources = [p for p in directory.glob("*.docx") if token == (_src_volume_token(p) or p.name)]
    if not token or len(sources) != 1:
        raise ValueError("Для выбора места нужен один исходный файл тома. Проверьте список загруженных редакций.")
    return sources[0]


def binding(files: dict, token: str, place: dict) -> dict:
    """Снимок выбора. Метки времени и путь компьютера в него не входят."""
    from .manual_review import _digest
    return {"files": files, "volume": token,
            "choice": _digest([token, place.get("was"), place.get("insert_after")])}


def problem(files: dict, token: str, place: dict) -> str:
    if not isinstance(place, dict) or not place.get("edition"):
        return UNBOUND
    if not files or place["edition"] != binding(files, token, place):
        return STALE
    return ""


def past_choices(folder: Path) -> dict:
    """В 0.90 после правки ответа прежняя цитата могла остаться без placements."""
    if folder.name.casefold() != "corr_sources":
        return {}
    path = folder.parent / "decisions.jsonl"
    choices = {}
    try:
        stream = path.open("r", encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    with stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                # Последняя строка могла прерваться при сохранении.
                continue
            if not isinstance(event, dict) or event.get("status") != "placement":
                continue
            head, sep, quote = str(event.get("user_answer") or "").partition(": ")
            if not sep or not head.startswith("том ") or not quote or quote.startswith("вставка после п. "):
                continue
            key = str(event.get("number")), head[4:].strip()
            choices.setdefault(key, set()).add(" ".join(quote.split()))
    return choices


def leftover(choices: dict, answer: dict, token: str) -> str:
    if (answer.get("placements") or {}).get(token):
        return ""
    previous = choices.get((str(answer.get("number")), token))
    if not previous:
        return ""
    own = (answer.get("volume_edits") or {}).get(token)
    for fields in (own, answer):
        if isinstance(fields, dict):
            quote = fields.get("edit_was") or ""
            if " ".join(quote.split()) in previous:
                return quote
    return ""


def lost_address(row: dict) -> bool:
    """В старом отчёте с удалённым решением могут остаться два разных пункта."""
    def points(field):
        return set(re.findall(r"(?<!\w)(?:п(?:ункт)?\.?|раздел(?:е|а)?)\s*(\d+(?:\.\d+)*)(?!\d|\.\d)",
                              str(row.get(field) or ""), re.I))
    stated, actual = points("location_answer"), points("vol_section")
    if len(stated) != 1 or len(actual) != 1:
        return False
    a, b = next(iter(stated)), next(iter(actual))
    return a != b and not b.startswith(a + ".")


def report_problem(report: dict, answers: list[dict], folder: Path) -> str:
    """Не выдавать ранее записанный текст за проверенный на основании файла-результата."""
    from .docx_writer import _src_volume_token
    by_number = {str(a.get("number")): a for a in answers}
    choices = past_choices(folder)
    for book in report.get("volumes") or []:
        name = str(book.get("volume") or "")
        src = folder / name
        token = _src_volume_token(src) or name
        files = None
        for row in book.get("rows") or []:
            if row.get("mode") not in ("replace", "insert"):
                continue
            number = str(row.get("number"))
            a = by_number.get(number) or {}
            from .word_tables import previous_problem
            if previous_problem(report, row, a, token):
                return (f"№{number}. В прежнем отчёте не проверены подписи таблиц Word. "
                        "Сверьте адрес правки и заново сформируйте раздел из исходных томов.")
            if report.get("placement_check") != 2 and (report.get("source_keys") or report.get("release_id")):
                from .placement_address import addressed
                address = str(row.get("location_answer") or row.get("location") or a.get("edit_location") or "")
                if addressed(address, str(row.get("remark") or a.get("remark") or ""), token):
                    return (f"№{number}. В прежнем отчёте не проверены все места по адресу «{address[:160]}». "
                            "Проверьте размещение правок и заново сформируйте раздел из исходных томов.")
            check = report.get("quantity_check")
            if (row.get("mode") == "replace" and (type(check) is not int or check != 1)
                    and (report.get("source_keys") or report.get("release_id") or report.get("output_keys"))):
                splits = a.get("volume_edits")
                # В старом формате «Где» могло содержать только адрес («п. 5»),
                # а могло содержать начало заменённого предложения с величинами.
                fallback = str(row.get("where") or "").strip()
                if re.fullmatch(r"(?:(?:том|п(?:ункт)?|подпункт|раздел|табл(?:ица)?|лист|стр(?:аница)?)"
                                r"\.?\s*№?\s*\d+(?:\.\d+)*[.,;]?\s*)+", fallback, re.I):
                    fallback = ""
                old = (row.get("was"), row.get("found") or fallback, row.get("found_texts"), a.get("edit_was"),
                       splits.get(token) if isinstance(splits, dict) else splits, row.get("par_text"),
                       *(p.get("found") or p.get("text") for p in row.get("places") or [] if isinstance(p, dict)))
                if any(re.search(r"[\d±∓]", str(value or "")) for value in old):
                    return (f"№{number}. В прежнем отчёте не проверены числа, знаки и единицы в «Было». "
                            "Сверьте цитату с оригиналом и заново сформируйте раздел из исходных томов.")
            place = (a.get("placements") or {}).get(token)
            if place is not None:
                if not report.get("source_keys") or not name or Path(name).name != name or not src.is_file():
                    return f"№{number}. {UNBOUND}"
                if files is None:
                    files = edition(src)
                reason = problem(files, token, place)
                if reason:
                    return f"№{number}. {reason}"
            elif leftover(choices, a, token) or (not report.get("placement_check") and (
                lost_address(row) or "место принято экспертом" in str(row.get("note", "")).lower()
                or "по месту, принятому экспертом" in str(row.get("status", "")).lower()
            )):
                return f"№{number}. Сверьте адрес правки и фактический пункт в ранее записанном томе."
    return ""
