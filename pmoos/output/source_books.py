"""Чтение действующего PDF из карточки без выбора основания и без изменения ответа."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict

from ..pipeline.source_scope import targets, target_copies
from . import issue_sources as corpus, source_complex, source_page

_CHANGED = "Список томов изменился. Откройте список заново и проверьте редакцию PDF."
_NO_HINTS = "Подсказки по тексту недоступны. Укажите физическую страницу PDF."
_HEADER = re.compile(r"(?im)^[ \t]*приложение[ \t]+(?:\d+(?:\.\d+)*|[а-яёa-z])(?=[.\s]|$)")
_WORD = re.compile(r"[^\W\d_]{3,}")


def _snapshot(body, answer):
    project = body["project"]
    root, index = source_page._index_state(project)
    initial = source_complex.state(root)
    files = index["files"]
    disabled = corpus._editions(root, (), files, exact=True, project=project)
    assigned = targets(answer, files)
    copies = target_copies(answer, files, known=assigned)
    key = [project, str(body["number"]), body["revision"], str(root), initial,
           index.get("index_generation")]
    base = hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False).encode())
    books = []
    for path, info in files.items():
        name = corpus._relative(path)
        folded = name.casefold()
        if (not folded.endswith(".pdf") or folded in disabled or folded.rsplit("/", 1)[-1] in disabled
                or info.get("status") != "done" or info.get("error")):
            continue
        sha = corpus._sha(info.get("raw_sha"))
        if not sha:
            continue
        ticket = base.copy()
        ticket.update(json.dumps([name, info], sort_keys=True, ensure_ascii=False).encode())
        books.append(dict(file=name, sha256=sha, book=ticket.hexdigest(),
                          target=path in assigned, copy=path in copies))
    books.sort(key=lambda b: (not b["target"], not b["copy"], b["file"].casefold()))
    if source_complex.state(root) != initial:
        raise ValueError(_CHANGED)
    return books, root, index, initial


def catalog(body, answer):
    books, root, index, initial = _snapshot(body, answer)
    if not books:
        raise ValueError("Нет действующих PDF с контрольной суммой. Проверьте загрузку и индекс объекта.")
    keys = [b["book"] for b in books]
    status = ""
    try:
        context = corpus._index(body["project"], index, set())
        assigned = targets(answer, context[1])
        originals = source_complex.originals(root, assigned)
        scope = source_complex.scope(body["project"], answer, context, assigned, initial[0])
        source_complex.check(root, initial, originals)
        status = scope.status
        for b in books:
            b["relation"], b["description"] = scope.describe(b["file"])
    except (ValueError, KeyError, TypeError, OSError):
        # Метки ПК зависят от текста. Для просмотра байтов достаточно регистрации PDF.
        status = "Сверьте пусковой комплекс по титулу и штампу самостоятельно."
    if keys != [b["book"] for b in _snapshot(body, answer)[0]]:
        raise ValueError(_CHANGED)
    return dict(books=books, status=status)


def _navigation(rows, count):
    """Индикатор нехватки слов. Даже лист без единого фрагмента можно открыть."""
    if count > 20000:
        return dict(hints=[], status="Для большого тома укажите номер страницы PDF.")
    pages = defaultdict(list)
    for _, text, pl in rows:
        number = pl.get("page_number")
        if type(number) is not int or not 1 <= number <= count:
            return dict(hints=[], status=_NO_HINTS)
        pages[number].append((pl["chunk_index"], text, bool(pl.get("is_table"))))
    hints = []
    previous = ""
    for n in range(1, count + 1):
        parts = sorted(pages.get(n, []))
        plain = "\n".join(t for _, t, table in parts if not table)
        full = "\n".join(t for _, t, _ in parts)
        words = _WORD.findall(full)
        if len(words) < 8 and len(re.findall(r"\d", full)) < 45:
            title = "Нет текста в индексе" if not parts else "Мало текста"
            if previous:
                title = f"После PDF {n-1} · {previous}"
            elif plain.strip() and _WORD.search(plain):
                title += " · " + " ".join(plain.replace("|", " ").split())[:85]
            hints.append(dict(page=n, title=title, after=n-1 if previous else None))
        previous = ""
        # Подписываем только по короткой странице с единственным заголовком.
        # Ни номер штампа, ни строка оглавления не служат адресом изображения.
        header = list(_HEADER.finditer(plain)) if 0 < len(plain) <= 850 else []
        if (len(header) == 1 and not re.search(r"(?i)\.{3,}|…{2,}|\b(?:оглавление|содержание)\b", plain)
                and not re.search(r"[^\s][ \t]+\d+\s*$", plain) and len(_WORD.findall(plain[:header[0].start()])) < 9):
            caption = re.sub(r"\n[ \t]*\d+\s*$", "", plain[header[0].start():])
            previous = " ".join(caption.split())[:175]
    return dict(hints=hints, status="")


def _select(body, answer):
    books, root, index, initial = _snapshot(body, answer)
    selected = [b for b in books if b["book"] == body["book"]]
    if len(selected) != 1:
        raise ValueError(_CHANGED)
    return selected[0], root, index, initial


def read(body, answer, raw):
    check = "check" in body
    ledger = body.get("check") == "mass_ledger"
    charge = body.get("check") == "mass_fee"
    mass = ledger or charge or body.get("check") == "mass"
    fields = {"check", "shown_sha"} if check else {"nav"}
    if mass:
        fields.add("table")
    if set(body) - {"project", "number", "revision", "book", "page"} - fields:
        raise ValueError("Откройте страницу из списка томов без дополнительных действий.")
    page = str(body.get("page", ""))
    if not re.fullmatch(r"[1-9][0-9]{0,6}", page):
        raise ValueError("Укажите целый номер страницы PDF, начиная с 1.")
    project = body["project"]
    book, root, index, initial = _select(body, answer)
    name = book["file"]
    if check and (body["check"] not in ("mass", "mass_ledger", "mass_fee", "noise", "duration") or body.get("shown_sha") != book["sha256"]):
        raise ValueError("Откройте страницу той же редакции перед сверкой.")

    def navigation(count, data):
        from .source_outline import outline
        try:
            context = corpus._index(project, index, set())
            corpus._document(project, name, context)
            info = _navigation(context[2][name], count)
            if book["target"] and not info["status"]:
                from .book_tables import hints
                info.update(hints(answer.get("remark"), name, context[2][name], count, data))
        except (ValueError, OSError, TypeError, KeyError):
            info = dict(hints=[], status=_NO_HINTS)
        info.update(outline(data, count))
        return info

    if mass:
        from .book_tables import hints, requested
        number = body.get("table")
        problem = "Выберите в списке замечания однозначную таблицу бетонного лома и проверьте её заголовок."
        if (not book["target"] or not isinstance(number, str)
                or number not in requested(answer.get("remark"), name)):
            raise ValueError(problem)
        context = corpus._index(project, index, set())
        corpus._document(project, name, context)

        def verify(result, data):
            nav = hints(answer.get("remark"), name, context[2][name], result["pages"], data)
            hits = [h for h in nav.get("tables", []) if h["number"] == number]
            tables = [t for t in result["tables"] if t["number"] == number and t["start"] == int(page)]
            if (len(hits) != 1 or hits[0]["page"] != int(page) or not hits[0].get("mass")
                    or len(tables) != 1):
                raise ValueError(problem)
            if ledger or charge:
                from ..pipeline.volnum import file_volume_token
                volume = file_volume_token(name.rsplit("/", 1)[-1])
                if charge:
                    from . import mass_fee
                    checked = mass_fee.analyze(data, tables[0], result["pages"], volume)
                    return dict(checked, volume=volume, number=str(body["number"]))
                from .mass_ledger_review import analyze
                evidence = analyze(data, tables[0], result["pages"], volume)
                return dict(pages=result["pages"], ledger=evidence, book_volume=volume)
            return dict(pages=result["pages"], tables=tables)

        result = source_page.read_page(project, name, book["sha256"], int(page),
                                       raw=raw or None, mass=True, mass_guard=verify)
    elif body.get("check") == "duration":
        result = source_page.read_page(project, name, book["sha256"], int(page),
                                       raw=raw or None, duration=True)
    elif check:
        from .noise_request import guard
        result = source_page.read_page(project, name, book["sha256"], int(page), raw=raw or None, noise=True,
                                       noise_guard=guard(body, answer, name, book["sha256"]))
    else:
        result = source_page.read_page(project, name, book["sha256"], int(page), raw=raw or None, signs=True,
                                       navigation=navigation if body.get("nav") != "0" else None)
    if source_complex.state(root) != initial or _select(body, answer)[0] != book:
        raise ValueError(_CHANGED)
    return result
