"""Выбор документов для отдельного комплекта без изменения выпуска и решений."""
from __future__ import annotations

import re
from itertools import zip_longest
from pathlib import Path
from zipfile import ZipFile

from ..paths import project_paths
from . import docx_compare as compare
from . import docx_writer as writer
from . import manual_review as review
from . import returned_docx as returned

_W = compare._W
_P, _R, _T, _PR = (_W + s for s in ("p", "r", "t", "rPr"))
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_DOCUMENT = "word/document.xml"
_STALE = "Перечень выпуска повреждён или устарел. Повторите запись и проверку томов."
_NO_DOC = "Исходный Word выпуска отсутствует, изменён или не подтверждён."
_JOURNAL = "Журнал возврата не согласуется с решениями или повторной сверкой Word."
_EXTERNAL = "В возвращённом Word есть изменения помимо принятых правок."
_OVERLAP = "Не удалось подтвердить сохранность автоматически внесённой правки №{}."
_TECH = {_W + name for name in ("proofErr", "lastRenderedPageBreak")}
_ATTRS = {_W + name for name in ("rsidR", "rsidRDefault", "rsidP", "rsidDel", "rsidRPr",
                                  "rsidSect", "rsidTr")} | {
    "{http://schemas.microsoft.com/office/word/2010/wordml}" + n for n in ("paraId", "textId")
}
_VOLATILE = {
    "word/settings.xml": {_W + n for n in ("rsids", "zoom", "proofState")},
    "docProps/core.xml": {
        "{http://purl.org/dc/terms/}modified",
        *("{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}" + n
          for n in ("lastModifiedBy", "revision", "lastPrinted")),
    },
    "docProps/app.xml": {
        "{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}" + n
        for n in ("TotalTime", "Pages", "Words", "Characters", "CharactersWithSpaces", "Lines",
                  "Paragraphs", "Application", "AppVersion")
    },
}


def _attrs(node):
    # В mc:Choice один и тот же префикс может указывать на разные пространства имён.
    # Тогда Word откроет другую ветвь содержимого даже при совпадающем тексте Requires.
    if not node.attrib:
        return ()
    attrs = {k: v for k, v in node.items() if k not in _ATTRS}
    for k in ("Requires", compare._MC + "Ignorable", compare._MC + "MustUnderstand"):
        if k in attrs:
            attrs[k] = tuple((name, node.nsmap.get(name)) for name in attrs[k].split())
    return tuple(sorted(attrs.items()))


def _piece(run):
    """Только обычный фрагмент текста. Поля, рисунки и ссылки остаются разметкой."""
    style = ()
    texts = []
    for child in run:
        if child.tag == _PR and not style and not texts:
            style = tuple(_tokens(child, {}))
        elif child.tag == _T and not len(child) and all(k == _SPACE for k in child.keys()):
            text = child.text or ""
            if text.strip() != text and child.get(_SPACE) != "preserve":
                return None
            texts.append(text)
        elif child.tag not in _TECH or len(child):
            return None
    if texts:
        return (_attrs(run), style), "".join(texts)


def _tokens(node, editable):
    """События XML по полным именам без зависимости от префиксов, отступов и порядка атрибутов."""
    text = node.text or ""
    yield ("start", node.tag, _attrs(node), text if not len(node) or text.strip() else "")
    pending = None
    for child in node:
        if child.tag in _TECH and not len(child):
            continue
        if node.tag == _P and child.tag == _R:
            part = _piece(child)
            if part is not None:
                style, value = part
                if pending is None or pending[0] != style:
                    if pending is not None:
                        yield ("run", editable.get(node), pending[0], "".join(pending[1]))
                    pending = [style, [value]]
                else:
                    pending[1].append(value)
                continue
        if pending is not None:
            yield ("run", editable.get(node), pending[0], "".join(pending[1]))
            pending = None
        yield from _tokens(child, editable)
    if pending is not None:
        yield ("run", editable.get(node), pending[0], "".join(pending[1]))
    yield ("end", node.tail if node.tail and node.tail.strip() else "")


def _part(book, name):
    root = compare._xml(book, name, 256 << 20)
    if name in _VOLATILE:
        for node in list(root):
            if node.tag in _VOLATILE[name]:
                root.remove(node)
    if name.endswith(".rels") or name == "[Content_Types].xml":
        root[:] = sorted(root, key=lambda elem: (str(elem.tag), _attrs(elem)))
    return root


def _equal_parts(a, b, left=None, right=None):
    """Менять разрешено лишь один участок одинакового оформления в каждом выбранном абзаце."""
    allowed = set(left.values()) if left else set()
    for x, y in zip_longest(_tokens(a, left or {}), _tokens(b, right or {})):
        if x == y:
            continue
        if not x or not y or x[0] != "run" or x[:-1] != y[:-1] or x[1] not in allowed:
            return False
        allowed.remove(x[1])
    return not allowed


def _check_auto(book, paragraphs, blocks, changed, rows):
    """В выпуске метки ставятся точно в проверенные абзацы, в том числе в ячейках."""
    marks = {}
    if "word/comments.xml" in book.namelist():
        comments = _part(book, "word/comments.xml")
        for comment in comments.findall(_W + "comment"):
            # Первая строка содержит номер, следующая начинается с «было:».
            # В старых комментариях w:t мог лежать прямо в w:comment.
            heading = next(comment.iter(_P), comment)
            text = "".join(node.text or "" for node in heading.iter(_T))
            m = re.match(r"\s*" + re.escape(writer._MARK_TEXT) + r"\s*№\s*(\S+)", text)
            if m:
                marks[comment.get(_W + "id")] = m.group(1)
    positions = {}
    visible = re.compile(r"\[" + re.escape(writer._MARK_TEXT) + r" №(\S+?)\]")
    for i, par in enumerate(paragraphs):
        for start in par.findall(_W + "commentRangeStart"):
            number = marks.get(start.get(_W + "id"))
            if number:
                positions.setdefault(number, set()).add(i)
        for number in visible.findall(blocks[i].text):
            positions.setdefault(number, set()).add(i)
    for row in rows:
        number = str(row["number"])
        found = positions.get(number)
        if not found:
            # В старых перечнях может не быть метки. Нужен однозначный полный текст.
            text = row.get("shall") or ""
            found = {i for i, block in enumerate(blocks) if text and block.text == text}
            if len(found) != 1:
                raise ValueError(_OVERLAP.format(number))
        if found & changed:
            raise ValueError(_OVERLAP.format(number))
        for i in found:
            # Вставка таблицы ставит метку перед ней. В рамке строки идут абзацами.
            nxt = paragraphs[i].getnext()
            if nxt is not None and nxt.tag == _W + "tbl":
                if any(nxt in paragraphs[j].iterancestors() for j in changed):
                    raise ValueError(_OVERLAP.format(number))
            if "|" in (row.get("shall") or "") and any(
                    el.tag == _W + "txbxContent" for el in paragraphs[i].iterancestors()):
                # В рамке строки таблицы записаны соседними абзацами.
                body = writer._md_table_rows(row["shall"])
                if not body:
                    raise ValueError(_OVERLAP.format(number))
                for j, cells in enumerate(body, i+1):
                    if (j >= len(paragraphs) or j in changed
                            or paragraphs[j-1].getnext() is not paragraphs[j]
                            or writer._docx_text(blocks[j].text) != writer._docx_text(" | ".join(cells))):
                        raise ValueError(_OVERLAP.format(number))


def _paragraphs(root, count):
    body = root.find(_W + "body")
    pars = list(body.iter(_P))
    if len(pars) == count + 1 and len(body):
        # При пересохранении Word добавляет обязательный пустой абзац после таблицы.
        end = body[-1].getprevious() if body[-1].tag == _W + "sectPr" else body[-1]
        if (end is pars[-1] and end.getprevious() is not None and end.getprevious().tag == _W + "tbl"
                and all(part.tag == _W + "pPr" for part in end)
                and all(part.tag in {_P, _W + "pPr", _W + "pStyle", _PR, _W + "lang"}
                        for part in end.iter())):
            body.remove(end)
            pars.pop()
    if len(pars) != count:
        raise ValueError(_EXTERNAL)
    return pars


def _check_parts(src, dst, accepted, autos):
    """Сверка всех частей пакета, в том числе не показанных при обычном извлечении текста."""
    blocks, _ = compare._read(src)
    positions = {block.place: i for i, block in enumerate(blocks)}
    changed = {positions[item["place"]] for item in accepted}
    if len(changed) != len(accepted):
        raise ValueError(_EXTERNAL)
    with ZipFile(src) as a, ZipFile(dst) as b:
        names = {path for path in a.namelist() if not path.endswith("/")}
        if names != {path for path in b.namelist() if not path.endswith("/")}:
            raise ValueError("В возвращённом Word изменился состав файлов, иллюстраций или вложений.")
        for name in sorted(names - {_DOCUMENT}):
            with a.open(name) as first, b.open(name) as second:
                while data := first.read(1 << 20):
                    if data != second.read(len(data)):
                        break
                else:
                    if not second.read(1):
                        continue
            if (name.startswith(("word/embeddings/", "word/media/")) or not name.endswith((".xml", ".rels"))
                    or not _equal_parts(_part(a, name), _part(b, name))):
                raise ValueError(f"В возвращённом Word изменена дополнительная часть «{name}».")
        before, after = _part(a, _DOCUMENT), _part(b, _DOCUMENT)
        p, q = _paragraphs(before, len(blocks)), _paragraphs(after, len(blocks))
        if autos:
            _check_auto(a, p, blocks, changed, autos)
        from .word_numbering import Labels
        labels = Labels(a)
        for item in accepted:
            labels.check(p[positions[item["place"]]], item["before"], item["after"])
        for i in changed:
            if any(child.tag not in (_R, _W + "pPr") and child.tag not in _TECH
                   for par in (p[i], q[i]) for child in returned._edit_children(par)):
                raise ValueError("В месте ручной правки есть сложные элементы Word. Нужна проверка.")
        if not _equal_parts(before, after, {p[i]: i for i in changed}, {q[i]: i for i in changed}):
            raise ValueError("В возвращённом Word изменены поля, оформление или другие элементы документа.")


def _require(ok, message=_JOURNAL):
    if not ok:
        raise ValueError(message)


def _decisions(state, rows, checked):
    """Воспроизводим задание и решения по событиям, независимо от итоговых флагов в JSON."""
    result = state["result"]
    targets, decisions = {}, {}
    current = None
    revisions = set()
    for event in state["events"]:
        action = event["action"]
        _require(re.fullmatch("[0-9a-f]{32}", event["revision"]) and event["revision"] not in revisions)
        revisions.add(event["revision"])
        if action == "compare":
            current = event
            decisions.clear()
            continue
        i = event["row"]
        _require(type(i) is int and 0 <= i < len(rows) and rows[i]["mode"] == "manual"
                 and str(rows[i]["number"]) == str(event["number"]))
        if action in ("target", "clear"):
            if action == "target":
                targets[str(i)] = event["target"]
            else:
                _require(targets.pop(str(i), None) is not None)
            current = None
            decisions.clear()
            continue
        _require(current and action in ("accept", "revoke") and event["file"] == current["file"])
        previous = decisions.get(i, {})
        _require(type(event["decision_revision"]) is int
                 and event["decision_revision"] == previous.get("decision_revision", 0) + 1
                 and (action == "accept") == (previous.get("action") != "accept"))
        review._validate_note("reviewed", event["comment"])
        decisions[i] = event
    _require(current and state["events"][-1]["revision"] == state["revision"]
             and current["file"] == result["id"] and current["name"] == result["name"]
             and current["sha256"] == result["sha256"] and targets == state["targets"]
             and current["changes"] == checked["changes"] == result["changes"]
             and current["matches"] == sum(x["match"] for x in checked["rows"])
             and checked["blocks"] == result["blocks"]
             and len(checked["rows"]) == len(rows) == len(result["rows"]))
    from . import word_targets
    accepted = []
    for i, (row, item, check) in enumerate(zip(rows, result["rows"], checked["rows"])):
        event = decisions.get(i, {})
        approved = event.get("action") == "accept"
        _require(row.get("target") == targets.get(str(i)) and row.get("comparison") == item
                 and all(item[k] == value for k, value in check.items())
                 and item["accepted"] is approved and bool(item["decided_at"]) == bool(event)
                 and type(item["decision_revision"]) is int
                 and item["decision_revision"] == event.get("decision_revision", 0)
                 and item["comment"] == event.get("comment", ""))
        if approved:
            _require(row["mode"] == "manual" and check["match"] is True)
            _require(row["review"]["state"] != "blocked",
                     f"Для правки №{row['number']} в разборе отмечено «Нужны данные».")
            _require(word_targets.consistent(row.get("target"), check))
            if check.get("fragments"):
                accepted.extend(check["fragments"])
                continue
            if row.get("target"):
                _require(all(row["target"][key] == check[key] for key in ("place", "before", "after")))
            accepted.append(check)
        elif check["match"]:
            raise ValueError(f"В возвращённом Word правка №{row['number']} не принята или решение отозвано.")
    _require(accepted and len(accepted) == checked["changes"], _EXTERNAL)
    return accepted


def _auto(row):
    return row.get("mode") in ("replace", "insert") and row.get("verified") is True


def _verified_return(project, rep, vi, vol, src):
    info, rows = vol["returned"], vol["rows"]
    _require(not info.get("warning") and not info.get("broken"), info.get("warning") or _JOURNAL)
    release = rep["review_release"]
    folder = returned._directory(project, release, vi)
    state = returned._read_state(folder, release, vol)
    _require(state["revision"] == info["revision"])
    result = state.get("result")
    if not result:
        if any(row.get("mode") == "manual" for row in rows):
            raise ValueError("Возвращённая копия с принятыми правками ещё не проверена.")
        return None
    _require(all(result[k] == info[k] for k in ("name", "at", "changes", "blocks", "sha256")))
    dst = returned._returned_file(folder, result)
    returned._check_archive(dst)
    returned._check_return_origin(project, rep, vol, dst)
    checked = returned.word_targets.compare(src, dst, returned._plan(vol))
    accepted = _decisions(state, rows, checked)
    _require(info["accepted"] == info["matches"] == sum(x["match"] for x in checked["rows"]))
    _check_parts(src, dst, accepted, [r for r in rows if _auto(r)])
    _require(returned._read_state(folder, release, vol) == state)
    return returned._returned_file(folder, result), result["sha256"]


def _row_result(row, source, warning):
    number = str(row.get("number", ""))
    if source != "missing" and _auto(row):
        return dict(number=number, kind="auto", reason="Внесение подтверждено в проверенном томе.",
                    place=row.get("location") or row.get("where") or "")
    item = row.get("comparison") or {}
    if source == "returned" and row.get("mode") == "manual" and item.get("accepted") is True:
        return dict(number=number, kind="manual", reason="Текст и место сверены, правка принята.",
                    place=item["place"])
    reason = warning or row.get("note") or "Внесение в Word не подтверждено."
    if source != "missing" and row.get("mode") == "skip":
        reason = row.get("note") or "При выпуске правку пропустили."
    elif source == "returned" and row.get("mode") == "manual":
        reason = item.get("reason") or reason
    elif row.get("mode") == "manual" and row.get("address_problem"):
        reason = row["address_problem"]
    return dict(number=number, kind="open", reason=reason, place="")


def _base(vol):
    """Декорации журнала могут измениться независимо от исходного документа."""
    dynamic = {"target", "comparison", "review", "previous_review"}
    return review._digest([{k: v for k, v in vol.items() if k not in ("rows", "returned")},
                           [{k: v for k, v in row.items() if k not in dynamic} for row in vol["rows"]]])


def _inspect(project, rep, current, vi):
    vol = rep["volumes"][vi]
    vol = vol if isinstance(vol, dict) else {}
    rows = vol.get("rows") if isinstance(vol.get("rows"), list) else []
    name = str(vol.get("volume") or "")
    selected = dict(volume=name, token=writer._src_volume_token(Path(name)) if name else "",
                    from_pdf=returned.pdf_metadata(rep, vol),
                    path="", sha256="", source="missing", warning=_STALE)
    try:
        _require(current and name and all(isinstance(row, dict) and str(row.get("number") or "").strip()
                                         for row in rows), _STALE)
        fresh = current["volumes"][vi]
        _require(_base(vol) == _base(fresh), _STALE)
        output = fresh.get("output_path")
        _require(not fresh.get("origin_warning"), fresh.get("origin_warning") or _NO_DOC)
        _require(not fresh.get("error") and output, _NO_DOC)
        src = Path(output)
        _require(sum(str(v.get("output_path") or "").casefold() == output.casefold()
                     for v in current["volumes"]) == 1, "Несколько томов ссылаются на один файл Word.")
        for suffix in ("_КОРР", "_РАБОЧАЯ_КОПИЯ"):
            if src.stem.upper().endswith(suffix):
                _require(src.stem[:-len(suffix)].casefold() == Path(name).stem.casefold(),
                         "Имя документа Word не соответствует тому в перечне.")
        expected = current["output_keys"].get(src.name)
        _require(expected and src.suffix.casefold() == ".docx" and src.is_file() and not src.is_symlink()
                 and src.resolve().parent == project_paths(project)["out"].resolve()
                 and writer._file_key(src) == expected, _NO_DOC)
        returned._check_archive(src)
        selected["from_pdf"] = returned._from_pdf(project, current, fresh)
        warning = ""
        verified = None
        try:
            _require(review._digest(vol) == review._digest(fresh), _JOURNAL)
            verified = _verified_return(project, current, vi, fresh, src)
        except ValueError as exc:
            warning = str(exc) or _JOURNAL
        except Exception:
            # Повреждения XML, ZIP или отдельной записи журнала не лишают проверенной основы.
            warning = "Возвращённый Word или журнал не удалось проверить."
        _require(not src.is_symlink() and writer._file_key(src) == expected, _NO_DOC)
        if verified:
            selected.update(path=str(verified[0]), sha256=verified[1], source="returned", warning="")
        else:
            selected.update(path=str(src), sha256=expected, source="original", warning=warning)
    except ValueError as exc:
        selected["warning"] = str(exc) or _NO_DOC
    except Exception:
        selected["warning"] = _NO_DOC
    selected["rows"] = [_row_result(row if isinstance(row, dict) else {}, selected["source"],
                                   selected["warning"]) for row in rows]
    return selected


def inspect_volumes(project: str, rep: dict) -> list[dict]:
    """Результаты в порядке перечня. При копировании сверить SHA-256 и актуальность решений заново."""
    return _inspect_volumes(project, rep)


def _inspect_volumes(project, rep, *, meta=None):
    volumes = rep.get("volumes") if isinstance(rep, dict) else None
    if not isinstance(volumes, list):
        return []
    try:
        current = review.report_view(project, meta=meta)
        if (any(report.get(key) for report in (rep, current)
                for key in ("broken", "report_error", "review_error", "stale", "changed"))
                or current["project"] != project or len(current["volumes"]) != len(volumes)
                or not current["review_release"]
                or any(current[k] != rep.get(k) for k in ("project", "review_release", "output_keys"))):
            current = None
    except Exception:
        current = None
    return [_inspect(project, rep, current, i) for i in range(len(volumes))]


def manual_receipts(project, report, *, meta=None):
    """Места, которые можно назвать принятыми именно в отдельном возвращённом файле."""
    if not any(row.get("mode") == "manual" for v in report.get("volumes") or [] for row in v.get("rows") or []):
        return {}
    if not (project_paths(project)["root"] / "manual_returns").is_dir():
        return {}
    # Для рабочих таблиц ответы и перечень уже сверены вместе. Файлы возврата
    # и журнал ручной проверки по-прежнему проверяем на диске.
    current = review.report_view(project, meta=meta)
    if current.get("review_release") != review.release_key(project, report):
        return {}
    if not any((v.get("returned") or {}).get("accepted") for v in current["volumes"]):
        return {}
    result = {}
    for volume in _inspect_volumes(project, current, meta=meta):
        if volume.get("source") != "returned":
            continue
        for item in volume["rows"]:
            if item["kind"] == "manual":
                result[volume["volume"], item["number"]] = item["place"]
    return result
