"""Пусковые комплексы для ручного поиска оснований. Схему проекта не записываем."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import re

from . import issue_sources as corpus
from ..pipeline import volumes as vol
from ..pipeline.source_scope import volumes as destination_volumes
from ..pipeline.volnum import standalone_numbers

# У одного и того же обозначения на обложке и в содержании сравниваем
# сегмент после «-П-». Сам по себе шифр не определяет пусковой комплекс.
_CODE = re.compile(r"(?m)^[ \t]*(\d+(?:/\d+){1,4}-П-)([0-9]{1,2})/([А-ЯЁA-Z0-9.]+?)(?:[ \t]*-С)?[ \t]*$")
_SETTINGS_ERROR = "Проверьте настройки пусковых комплексов. Выдача без приоритета."
_CHANGED = "Документы или настройки пусковых комплексов изменились. Повторите поиск."


@dataclass(frozen=True)
class Book:
    pk: str = ""
    basis: str = ""
    conflict: str = ""


def _roman(pk):
    return next((k for k, v in vol._PK_ROMAN.items() if v == pk), pk)


def _settings(root):
    path = root / vol.PK_SCHEME_FILE
    try:
        if not corpus._ordinary(path):
            return "auto", {}
        if path.stat().st_size > 4*1024**2:
            return "error", {}
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(obj, dict):
            return "error", {}
        mode = vol._PK_MODES[str(obj.get("mode") or "auto").strip().lower()]
        manual = {}
        raw = obj.get("manual", {})
        if not isinstance(raw, dict):
            return "error", {}
        for token, value in raw.items():
            token = token.strip()
            pk = vol._pk_norm(value)
            if pk == "?" or not token or token in manual:
                return "error", {}
            manual[token] = pk or ""
        return mode, manual
    except (OSError, KeyError, ValueError, RecursionError):
        return "error", {}


def _stamp(path):
    try:
        info = path.stat()
        return info.st_size, info.st_mtime_ns, info.st_ino, info.st_ctime_ns
    except FileNotFoundError:
        return None


def state(root):
    # detected пересоздаётся при просмотре настроек. Сравниваем только
    # управляющие поля и редакцию индекса, общую для всех ключей выдачи.
    return (_settings(root), tuple(_stamp(root / name) for name in
            ("index_state.json", "versions.json", corpus._CACHE, corpus._SIGS)))


def originals(root, names):
    return tuple((name, _stamp(corpus._upload(root, name))) for name in sorted(names))


def check(root, initial, files):
    if initial != state(root) or files != originals(root, (name for name, _ in files)):
        raise ValueError(_CHANGED)


def _first_pages(rows):
    by_page = defaultdict(list)
    for _, text, pl in rows:
        loc = re.fullmatch(r"стр\.\s*([123])", str(pl.get("loc") or "").strip(), re.I)
        if not loc:
            continue
        number = int(loc[1])
        if pl.get("page_number") is not None and str(pl["page_number"]) != loc[1]:
            continue
        if not isinstance(text, str) or type(pl.get("chunk_index")) is not int:
            continue
        by_page[number].append((pl["chunk_index"], text))
    return {i: "\n".join(t for _, t in sorted(parts)) for i, parts in sorted(by_page.items())}


def _read_book(name, rows, manual):
    token = vol.volume_token(name.rsplit("/", 1)[-1])
    pages = _first_pages(rows)
    pks, tokens, seen, codes = set(), set(), [], {}
    for page, text in pages.items():
        if not vol._is_title_page(text):
            continue
        # Номер может оказаться на новой строке, после названия раздела
        # либо с завершающей точкой. Обложка уже проверена отдельно.
        joined = re.sub(r"(?i)(\bтом[ \t]*№?)\s*\n\s*(?=\d)", r"\1 ", text)
        for line in joined.splitlines():
            if match := vol._PK_TITLE_TOM_RX.search(line.strip().removesuffix(".")):
                tokens.add(re.sub(r"[-‑–]", ".", re.search(r"\d.*", match[0])[0].strip()))
        # Извлечение из PDF иногда оставляет пробелы по сторонам «+».
        # «ПК 14 + 50» и отсылка в тексте не называют комплекс книги.
        heading = re.sub(r"\bПК[ \t]*\d+[ \t]*[+−–-][ \t]*\d+", " ", text)
        heading = "\n".join(line for line in heading.splitlines() if not re.search(
            r"(?i)\b(?:см\.|согласно\b|указан(?:о|а|ы)?\b|упоминается\b|в тексте\b)", line))
        found = vol.title_pks(heading, title_page=True)
        if found:
            seen.append(str(page))
            pks.update(found)
        for prefix, section, label in _CODE.findall(text):
            if codes.setdefault((prefix, label), section) != section:
                return Book(conflict="На титулах различаются шифры документа.")
    if len(tokens) > 1:
        return Book(conflict="На титулах указаны разные номера томов.")
    if token and tokens and token not in tokens:
        return Book(conflict=f"В имени том {token}, на титуле том {next(iter(tokens))}.")
    if len(pks) > 1 or "*" in pks:
        return Book(conflict="На титульных страницах указано несколько комплексов.")
    for page, text in pages.items():
        if page < 2 or not codes or not re.search(r"(?i)\bсодержание\b", text):
            continue
        for prefix, section, label in _CODE.findall(text):
            old = codes.get((prefix, label))
            if old and old != section:
                return Book(conflict=f"Разные шифры на титуле и в содержании PDF {page} "
                                     f"(П-{old}/{label} и П-{section}/{label}).")
    pk = next(iter(pks), "")
    if token in manual:
        assigned = manual[token]
        if assigned and pk and assigned != pk:
            return Book(conflict=f"Вручную задан {_roman(assigned)} ПК, на титуле {_roman(pk)} ПК.")
        return Book(assigned, "ручная настройка" if assigned else "вручную без ПК")
    if not pk:
        return Book()
    return Book(pk, "титул PDF " + ", ".join(seen))


def _documents(context, manual):
    _, files, groups, inactive, _ = context
    books = {}
    by_number = defaultdict(set)
    for name in files:
        base = name.rsplit("/", 1)[-1]
        if (name.casefold() in inactive or base.casefold() in inactive
                or name not in groups or files[name].get("status") != "done" or files[name].get("error")):
            continue
        book = _read_book(name, groups[name], manual)
        books[name] = book
        token = vol.volume_token(base)
        if token and book.pk:
            by_number[token].add(book.pk)
    for name in books:
        if len(by_number[vol.volume_token(name.rsplit("/", 1)[-1])]) > 1:
            books[name] = Book(conflict="У действующих файлов с одним номером тома разные комплексы.")
    return books


@dataclass
class Scope:
    books: dict[str, Book]
    pk: str = ""
    status: str = ""

    def rank(self, name):
        book = self.books.get(name, Book())
        if self.pk and book.pk:
            return 0 if self.pk == book.pk else 2
        return 2 if self.pk and book.conflict else 1

    def describe(self, name):
        book = self.books.get(name, Book())
        if book.conflict:
            return "conflict", book.conflict + " Сверьте титул и штамп нужного листа."
        if book.pk:
            text = f"{_roman(book.pk)} ПК · {book.basis}."
            if not self.pk:
                return "listed", text
            if book.pk == self.pk:
                return "same", text + " Комплекс совпадает."
            return "other", (text + f" В замечании {_roman(self.pk)} ПК. "
                             "Другой комплекс. Проверьте применимость данных.")
        if self.pk:
            return "neutral", ("Для тома вручную задано «без ПК»." if book.basis else
                               "Комплекс на титуле не определён. Сверьте применимость к замечанию.")
        return "", ""


def scope(project, answer, context, targets, settings):
    mode, manual = settings
    if mode == "none":
        return Scope({}, status="Сопоставление пусковых комплексов отключено в проекте.")
    if mode == "error":
        return Scope({}, status=_SETTINGS_ERROR)
    books = _documents(context, manual)
    if not any(b.pk or b.conflict for b in books.values()):
        return Scope({})
    selected = targets & books.keys()
    named = {vol.volume_token(f.rsplit("/", 1)[-1]) for f in selected}
    absent = destination_volumes(answer) - named
    if not answer.get("destination_choice"):
        families = {t.partition(".")[0] for t in named if "." in t}
        direct = {t for t in standalone_numbers(str(answer.get("remark") or ""))
                  if "." in t and t.partition(".")[0] in families}
        if direct and direct - named:
            return Scope(books, status="В замечании указан другой том того же раздела. Сверьте назначение.")
    label = "Пусковой комплекс замечания не определён. Сверьте назначение тома."
    if absent or not selected or (targets - selected) - {
            f for f in targets if f.casefold() in context[3] or f.rsplit("/", 1)[-1].casefold() in context[3]}:
        return Scope(books, status=label)
    values = set()
    for name in sorted(selected):
        book = books[name]
        if book.conflict:
            return Scope(books, status=f"Исправляемый том. {book.conflict} Сверьте назначение.")
        if not book.pk:
            return Scope(books, status=label)
        try:
            corpus._document(project, name, context)
        except corpus._Unconfirmed:
            return Scope(books, status="Редакция исправляемого тома не подтверждена. Сверьте индекс.")
        values.add(book.pk)
    if len(values) != 1:
        return Scope(books, status="Замечание относится к нескольким пусковым комплексам.")
    pk = next(iter(values))
    return Scope(books, pk, f"Исправляемый том · {_roman(pk)} пусковой комплекс.")
