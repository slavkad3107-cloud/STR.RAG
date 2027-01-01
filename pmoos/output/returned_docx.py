"""Обратная сверка DOCX. Выпуск, исходники и решения по ответам не изменяются."""
from __future__ import annotations

import json
import re
import shutil
import zipfile
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..paths import check_directory, project_paths
from . import word_targets, word_preview
from .docx_writer import _atomic_save, _file_key
from .manual_review import STALE, _checked, _digest, _path, _read, _validate_note

CHANGED = "Версия сверки Word изменилась в другой вкладке. Обновите список и проверьте том."
DAMAGED = "Не удалось проверить журнал сверки Word. Он сохранён без изменений. Проверьте копию объекта."
UNAVAILABLE = "Возвращённый Word изменён или недоступен. Загрузите файл для повторной сверки."
MAX_DOCX = 256 * 1024**2
_PREVIEW = b"STR.RAG marked review copy"
_BOOKMARK = "STRRAG_ReviewOnly_"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class PreviewOnly(ValueError):
    """Версии с подсветкой не предназначены для выдачи."""


def reject_preview(book):
    """Метка ZIP для исходной копии и закладка Word на случай пересохранения."""
    from .docx_compare import _xml
    if book.comment == _PREVIEW or any(
        mark.get(_W+"name", "").startswith(_BOOKMARK)
        for mark in _xml(book, "word/document.xml", 256 << 20).iter(_W+"bookmarkStart")
    ):
        raise PreviewOnly("Это копия с подсветкой для просмотра. Выберите копию без подсветки.")


def check_size(n):
    if n <= 0 or n > MAX_DOCX:
        raise ValueError("Выберите непустой DOCX размером до 256 МБ.")


def _now():
    return datetime.now().astimezone().isoformat(timespec="microseconds")


def _directory(project, release, vi):
    parent = project_paths(project)["root"] / "manual_returns"
    folder = parent / (release[:20] + "_" + str(vi))
    check_directory(parent)
    check_directory(folder)
    return folder


def _read_state(folder, release, vol):
    path = folder / "review.json"
    try:
        if path.is_symlink():
            raise ValueError
        if not path.exists():
            if any(folder.glob("*.docx")):
                raise ValueError(DAMAGED)
            return dict(release=release, volume=vol["volume"], revision="", targets={}, events=[])
        record = json.loads(path.read_text(encoding="utf-8"))
        checksum = record.pop("checksum")
        if (checksum != _digest(record) or record["release"] != release or record["volume"] != vol["volume"]
                or not re.fullmatch("[0-9a-f]{32}", record["revision"])
                or not isinstance(record["targets"], dict) or not isinstance(record["events"], list)):
            raise ValueError
        word_targets.validate(record["targets"], vol["rows"])
        result = record.get("result")
        if result:
            if (not re.fullmatch("[0-9a-f]{32}", result["id"])
                    or len(result["rows"]) != len(vol["rows"])
                    or result["targets_key"] != _digest(record["targets"])
                    or not re.fullmatch("[0-9a-f]{64}", result["sha256"])):
                raise ValueError
            for ri, (row, item) in enumerate(zip(vol["rows"], result["rows"])):
                if (type(item["match"]) is not bool or type(item["accepted"]) is not bool
                        or not word_targets.consistent(record["targets"].get(str(ri)), item)
                        or (item["match"] and row["mode"] != "manual")
                        or (item["accepted"] and (not item["match"] or not item["comment"].strip()))):
                    raise ValueError
        return record
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as exc:
        raise ValueError(DAMAGED) from exc


def _returned_file(folder, result):
    path = folder / (result["id"] + ".docx")
    try:
        if path.is_symlink() or _file_key(path) != result["sha256"]:
            raise ValueError(UNAVAILABLE)
    except OSError as exc:
        raise ValueError(UNAVAILABLE) from exc
    return path


def _pdf_path(project, vol):
    """Парный PDF ищем только среди исходников этого объекта."""
    root = project_paths(project)["root"] / "corr_sources"
    check_directory(root)
    check_directory(root / "_orig")
    pdf = root / "_orig" / (Path(vol["volume"]).stem + ".pdf")
    if pdf.is_symlink():
        raise ValueError("Исходный PDF не должен быть ссылкой на другой файл.")
    return pdf if pdf.is_file() else None


@lru_cache(maxsize=32)
def _checked_origin(path, pdf, doc_key, pdf_key):
    """В журнале многократно открывают один том. Храним только результат для проверенных байтов."""
    from .working_copy import copy_reason, validate_pdf_pair
    with zipfile.ZipFile(path) as book:
        reason = copy_reason(book)
        if reason and pdf:
            validate_pdf_pair(book, pdf)
    if _file_key(path) != doc_key or (pdf and _file_key(pdf) != pdf_key):
        raise ValueError(CHANGED)
    return reason


def _copy_reason(path, pdf=None):
    try:
        path = Path(path)
        return _checked_origin(path, pdf, _file_key(path), _file_key(pdf) if pdf else None)
    except (OSError, zipfile.BadZipFile, KeyError, NotImplementedError, RuntimeError) as exc:
        raise ValueError("Не удалось проверить происхождение Word. Проверьте копию тома.") from exc


def pdf_metadata(rep, vol):
    """Признаки рабочего Word в том числе в старых перечнях, без открытия файлов."""
    name = Path(vol.get("volume") or "")
    return bool(vol.get("from_pdf") is True or vol.get("pdf") or name.suffix.lower() == ".pdf"
                or str(vol.get("output") or "").upper().endswith("_РАБОЧАЯ_КОПИЯ.DOCX")
                or any(str(key).casefold() == (name.stem + ".pdf").casefold()
                       for key in rep.get("source_keys") or {}))


def report_origin(project, rep, vol):
    """Для пояснений в рабочих таблицах. Путь берём из текущего профиля, а не из старого JSON."""
    if pdf_metadata(rep, vol):
        return True, ""
    if "from_pdf" in vol and not isinstance(vol["from_pdf"], bool):
        return False, "Не удалось проверить происхождение Word. Сверьте его с исходным томом."
    output = Path(vol.get("output") or "").name
    expected = (rep.get("output_keys") or {}).get(output)
    if not output.lower().endswith(".docx") or not expected or not vol.get("volume"):
        return False, ""
    try:
        root = project_paths(project)["out"]
        path = root / output
        if (path.is_file() and not path.is_symlink() and path.resolve().parent == root.resolve()
                and _file_key(path) == expected):
            return _from_pdf(project, rep, dict(vol, output_path=path)), ""
    except (ValueError, OSError, RuntimeError, zipfile.BadZipFile):
        pass
    return False, "Не удалось проверить происхождение Word. Сверьте его с исходным томом."


def _from_pdf(project, rep, vol):
    """Происхождение основы определяет выпуск, а не файл, присланный на сверку."""
    name = Path(vol["volume"])
    pdf = _pdf_path(project, vol)
    marked = _copy_reason(vol["output_path"], pdf)
    if marked or pdf or pdf_metadata(rep, vol):
        return True
    if "from_pdf" in vol and not isinstance(vol["from_pdf"], bool):
        raise ValueError("Не удалось проверить происхождение Word. Сверьте его с исходным томом.")
    # В прежних выпусках при записи результата могли потеряться свойства исходника.
    original = project_paths(project)["root"] / "corr_sources" / name.name
    if original.is_symlink():
        raise ValueError("Исходный Word не должен быть ссылкой на другой файл.")
    return bool(original.is_file() and _copy_reason(original))


def _check_return_origin(project, rep, vol, path):
    reason = _copy_reason(path, _pdf_path(project, vol))
    if reason and not _from_pdf(project, rep, vol):
        raise ValueError(f"{reason} Для сверки с исходным Word выберите правку на основе этого тома.")


def annotate(project, rep):
    """Только локальный журнал может добавлять состояния к отображаемым строкам."""
    for vi, vol in enumerate(rep["volumes"]):
        info = vol["returned"] = dict(revision="", at="", name="", matches=0, accepted=0,
                                      changes=0, blocks=0, warning="")
        for row in vol["rows"]:
            row.pop("target", None)
            row.pop("comparison", None)
        if not vol.get("rows") or not vol.get("volume"):
            continue
        try:
            folder = _directory(project, rep["review_release"], vi)
            data = _read_state(folder, rep["review_release"], vol)
            info["revision"] = data["revision"]
            for ri, target in data["targets"].items():
                for site in word_targets.items(target):
                    if word_preview.preview(site["before"]) is not None:
                        site["read_only"] = word_preview.READ_ONLY
                vol["rows"][int(ri)]["target"] = target
            result = data.get("result")
            if not result:
                continue
            info.update({k: result[k] for k in ("name", "at", "changes", "blocks", "sha256")})
            if rep.get("stale") or rep.get("report_error") or not vol.get("output_path"):
                info["warning"] = STALE
                continue
            try:
                path = _returned_file(folder, result)
                _check_return_origin(project, rep, vol, path)
            except ValueError as exc:
                info["warning"] = str(exc) or UNAVAILABLE
                continue
            from .returned_address import needed
            if result.get("address_check") != 1 and any(
                    item["match"] and needed(row) for row, item in zip(_plan(vol), result["rows"])):
                info["warning"] = ("В прежней сверке Word не проверялся адрес правки. "
                                   "Загрузите исправленную копию для повторной сверки.")
                continue
            for row, item in zip(vol["rows"], result["rows"]):
                if item["match"] and word_preview.damaged_change(item):
                    # Отметка предыдущей версии остаётся в истории.
                    item = dict(item, match=False, accepted=False, reason=word_preview.READ_ONLY)
                row["comparison"] = item
                info["matches"] += int(item["match"])
                info["accepted"] += int(item["accepted"])
        except (ValueError, OSError, TypeError, KeyError):
            info.update(warning=DAMAGED, broken=True)


def _context(project, body):
    path = _path(project)
    rep = _checked(project, body, _read(path))
    vi = body.get("volume_index")
    if isinstance(vi, str) and vi.isascii() and vi.isdecimal():
        vi = int(vi)
    if type(vi) is not int or not 0 <= vi < len(rep["volumes"]):
        raise ValueError(STALE)
    vol = rep["volumes"][vi]
    if vol.get("volume") != body.get("volume") or vol.get("error") or not vol.get("output_path"):
        raise ValueError(STALE)
    if vol["returned"].get("broken"):
        raise ValueError(DAMAGED)
    if body.get("revision", "") != vol["returned"]["revision"]:
        raise ValueError(CHANGED)
    folder = _directory(project, rep["review_release"], vi)
    return rep, vol, folder


def _row(vol, body):
    ri = body.get("row_index")
    if type(ri) is not int or not 0 <= ri < len(vol["rows"]):
        raise ValueError(STALE)
    row = vol["rows"][ri]
    if row["mode"] != "manual" or str(row["number"]) != str(body.get("number")):
        raise ValueError(STALE)
    return ri


def _save(project, body, folder, state, event, upload=None):
    """Повторная сверка после длинной операции. Указатель меняется последним."""
    from ..pipeline.block1_answers import _ANSWERS_LOCK
    from .manual_review import report_view
    with _ANSWERS_LOCK:
        _, current, _ = _context(project, body)
        if event["action"] in ("accept", "revoke") and current["returned"]["warning"]:
            raise ValueError(UNAVAILABLE)
        folder.mkdir(parents=True, exist_ok=True)
        state["revision"] = uuid4().hex
        state["events"].append(dict(event, at=_now(), revision=state["revision"]))
        data = dict(state, checksum=_digest(state))
        payload = json.dumps(data, ensure_ascii=False, indent=1)
        if upload:
            result = state["result"]
            target = folder / (result["id"] + ".docx")
            if target.exists() or _file_key(upload) != result["sha256"]:
                raise ValueError(CHANGED)
            upload.rename(target)
        try:
            _atomic_save(folder / "review.json", lambda path: Path(path).write_text(payload, encoding="utf-8"))
        except Exception:
            if upload:
                target.rename(upload)
            raise
        return {"report": report_view(project)}


def _plan(vol):
    from .docx_writer import _src_volume_token
    token = _src_volume_token(Path(vol.get("volume") or ""))
    result = []
    for row in vol["rows"]:
        copy = dict(row, _volume_token=token, _volume_name=vol.get("volume") or "")
        copy.pop("_address_group", None)
        copy.pop("_target_index", None)
        copy.pop("_sites", None)
        sites = word_targets.items(row.get("target"))
        if len(sites) > 1:
            copy["_sites"] = sites
        elif sites:
            target = sites[0]
            copy.update(was=target["before"], shall=target["after"], _target_index=target["index"])
        result.append(copy)
    return result


def _check_archive(path, *, allow_preview=False):
    try:
        with zipfile.ZipFile(path) as book:
            files = book.infolist()
            if len(files) > 16000 or sum(item.file_size for item in files) > 768 * 1024**2:
                raise ValueError("Слишком большой объём распакованных данных Word.")
            names = {item.filename.casefold() for item in files}
            if (len(names) != len(files) or "word/document.xml" not in names
                    or "[content_types].xml" not in names or any(item.flag_bits & 1 for item in files)):
                raise ValueError("Нужен обычный DOCX без пароля и повторяющихся файлов.")
            if any(name.endswith("vbaproject.bin") for name in names) or (
                    b"macroenabled" in book.read("[Content_Types].xml").lower()):
                raise ValueError("Сохраните копию Word без макросов в формате DOCX.")
            if book.testzip():
                raise ValueError("Повреждён документ Word. Сохраните его ещё раз.")
            if not allow_preview:
                reject_preview(book)
    except (zipfile.BadZipFile, KeyError, NotImplementedError, RuntimeError) as exc:
        raise ValueError("Не удалось прочитать DOCX. Проверьте, открывается ли документ без пароля.") from exc
    try:
        from docx import Document
        document = Document(path)
        if str(document.part.partname) != "/word/document.xml" or document.element.body is None:
            raise ValueError
    except Exception as exc:
        raise ValueError("Word не удалось открыть как DOCX с основной частью документа. "
                         "Сохраните файл в Word заново.") from exc


def _surroundings(blocks, i):
    return dict(prev=" · ".join(t for _, t in blocks[max(0, i-6):i] if t.strip())[-330:],
                next=" · ".join(t for _, t in blocks[i+1:i+7] if t.strip())[:330])


def _search(blocks, body):
    return word_preview.search(blocks, body)


def _choose(project, body, vol, state, folder, src):
    from .docx_compare import text_blocks
    ri = _row(vol, body)
    action = body["action"]
    target = None
    if action != "clear":
        if action == "search" and not body.get("start"):
            from .table_reference import requested, suggest
            numbers = requested(vol["rows"][ri].get("remark"), vol["volume"])
            if numbers:
                from .docx_compare import _read
                paragraphs, _ = _read(src, for_reference=True)
                blocks = [(b.place, b.text) for b in paragraphs]
                result = _search(blocks, body)
                hint = suggest(paragraphs, numbers, vol["rows"][ri]["remark"])
                if hint and _reference_editable(src, hint):
                    hint.update(_surroundings(blocks, hint["index"]))
                else:
                    hint = None
                return dict(result, reference=hint)
        from .returned_address import needed
        row = _plan(vol)[ri]
        maps = [] if action != "search" and needed(row) else None
        blocks = text_blocks(src, addresses=maps)
        if action == "search":
            return _search(blocks, body)
        index, before, after = body.get("index"), body.get("before"), body.get("after")
        if type(index) is not int or not 0 <= index < len(blocks) or blocks[index][1] != before:
            raise ValueError("Исходный абзац изменился. Найдите его заново.")
        if (not isinstance(after, str) or not before.strip() or not after.strip()
                or len(after) > 32000 or any(ord(c) < 32 and c != "\t" for c in after)):
            raise ValueError("Укажите текст одного абзаца до 32 000 знаков без переносов строк.")
        word_preview.editable(before, after)
        if after.strip() == before.strip():
            raise ValueError("Текст не изменился. Введите исправленный вариант абзаца.")
        from .calculation_guard import require
        require(before, after, "\n".join(b[1] for b in blocks[max(0, index-2):index]),
                "\n".join(b[1] for b in blocks[index+1:index+3]))
        target = dict(index=index, place=blocks[index][0], before=before, after=after)
        proposed = dict(row, was=before, shall=after, _target_index=index)
        if maps and (issue := maps[0].problem(proposed, [index], partial=True)):
            raise ValueError(issue)
        from .word_numbering import check_sites
        check_sites(src, [target])
        target.update(_surroundings(blocks, index))
    original = body.get("target_index")
    word_targets.change(state["targets"], ri, action, original, target)
    evt = dict(action="target" if str(ri) in state["targets"] else "clear", row=ri, number=body["number"],
               operation=action, target_index=original)
    if evt["action"] == "target":
        evt["target"] = state["targets"][str(ri)]
    previous = state.pop("result", None)
    if previous:
        evt["superseded"] = previous["id"]
    return _save(project, body, folder, state, evt)


def _edit_children(para):
    """При проверке сложности абзаца пропустить только пустую пару метки происхождения."""
    from .working_copy import _PREFIX, _SHORT
    for node in para:
        if node.tag in (_W+"bookmarkStart", _W+"bookmarkEnd"):
            start = node if node.tag == _W+"bookmarkStart" else node.getprevious()
            end = start.getnext() if start is not None else None
            if (start is not None and start.tag == _W+"bookmarkStart"
                    and re.fullmatch(re.escape(_PREFIX) + rf"[0-9a-f]{{{_SHORT}}}", start.get(_W+"name", ""), re.I)
                    and end is not None and end.tag == _W+"bookmarkEnd"
                    and start.get(_W+"id", "").isdecimal() and start.get(_W+"id") == end.get(_W+"id")
                    and not len(start) and not len(end)):
                continue
        yield node


def _edit_span(para, before, after):
    """Вернуть узел и новый текст без изменения документа. Условия общие для подсказки и копии."""
    w = _W
    parts = list(para.iter(w+"t"))
    if (not parts or "".join(t.text or "" for t in parts) != before or "\t" in after
            or any(elem.tag not in (w+"r", w+"pPr") for elem in _edit_children(para))
            or any(child.tag not in (w+"t", w+"rPr", w+"softHyphen") for run in para.findall(w+"r") for child in run)):
        return None
    breaks = list(para.iter(w+"softHyphen"))
    if breaks:
        from .docx_compare import _soft_word, soft_prefix_unchanged
        if len(breaks) != 1 or not _soft_word(breaks[0]):
            return None
        offset = sum(len(t.text or "") for t in parts[:parts.index(breaks[0].getnext())])
        if not soft_prefix_unchanged(offset, before, after):
            return None
    # Участок между общими началом и концом должен лежать в одном w:t.
    left = 0
    while left < min(len(before), len(after)) and before[left] == after[left]:
        left += 1
    right = 0
    while right < min(len(before), len(after)) - left and before[-right-1] == after[-right-1]:
        right += 1
    end = len(before) - right
    offset = 0
    for part in parts:
        s = part.text or ""
        if offset <= left <= end <= offset + len(s):
            return part, s[:left-offset] + after[left:len(after)-right] + s[end-offset:]
        offset += len(s)
    return None


def _reference_editable(src, hint):
    if word_preview.preview(hint["text"]) is not None or word_preview.preview(hint["after"]) is not None:
        return False
    from .docx_compare import _xml
    from .word_numbering import Labels
    try:
        with zipfile.ZipFile(src) as book:
            body = _xml(book, "word/document.xml", 256 << 20).find(_W+"body")
            para = next(p for i, p in enumerate(body.iter(_W+"p")) if i == hint["index"])
            Labels(book).check(para, hint["text"], hint["after"])
            return _edit_span(para, hint["text"], hint["after"]) is not None
    except (ValueError, StopIteration, KeyError, zipfile.BadZipFile):
        return False


def _draft(src, dst, plan, *, marked=False):
    """Только простой абзац. Внутренние файлы и форматирование Word не пересобираем."""
    from lxml import etree
    from .docx_compare import compare_docx

    w = _W
    plan = list(word_targets.flatten(plan))
    targets = [row for row in plan if "_target_index" in row]
    if not targets:
        raise ValueError("Сначала выберите абзац и сохраните исправленный текст в карточке.")
    from .word_numbering import Labels
    with zipfile.ZipFile(src) as book:
        labels = Labels(book)
        tree = etree.fromstring(book.read("word/document.xml"), parser=etree.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False))
        paragraphs = list(tree.find(w+"body").iter(w+"p"))
        if marked:
            ids = {x.get(w+"id") for x in tree.iter(w+"bookmarkStart")}
            bookmark = next(str(i) for i in range(len(ids)+1) if str(i) not in ids)
        for row in targets:
            para = paragraphs[row["_target_index"]]
            before, after = row["was"], row["shall"]
            word_preview.editable(before, after)
            from .calculation_guard import require
            require(before, after)
            labels.check(para, before, after)
            edit = _edit_span(para, before, after)
            if not edit:
                raise ValueError(f"№{row['number']}. В абзаце есть сложное оформление. "
                                 "Создайте обычную рабочую копию и внесите изменения в Word вручную.")
            part, replacement = edit
            part.text = replacement
            if part.text != part.text.strip():
                part.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            if marked:
                # Отдельная визуальная копия. Не меняем оформление чистовой версии.
                if row is targets[0]:
                    begin = etree.Element(w+"bookmarkStart", {w+"id": bookmark,
                                                             w+"name": _BOOKMARK + uuid4().hex[:12]})
                    para.find(w+"r").addprevious(begin)
                    etree.SubElement(para, w+"bookmarkEnd", {w+"id": bookmark})
                for run in para.findall(w+"r"):
                    if not run.findall(w+"t"):
                        continue
                    props = run.find(w+"rPr")
                    if props is None:
                        props = etree.Element(w+"rPr")
                        run.insert(0, props)
                    mark = props.find(w+"highlight")
                    if mark is None:
                        mark = etree.Element(w+"highlight")
                        later = {"u", "effect", "bdr", "shd", "fitText", "vertAlign", "rtl", "cs",
                                 "em", "lang", "eastAsianLayout", "specVanish", "oMath", "rPrChange"}
                        pos = next((i for i, x in enumerate(props) if x.tag in {w+t for t in later}), len(props))
                        props.insert(pos, mark)
                    mark.set(w+"val", "yellow")
        with zipfile.ZipFile(dst, "w") as archive:
            if marked:
                archive.comment = _PREVIEW
            for info in book.infolist():
                payload = (etree.tostring(tree, encoding="UTF-8", xml_declaration=True, standalone=True)
                           if info.filename == "word/document.xml" else book.read(info))
                archive.writestr(info, payload)
    checked = compare_docx(src, dst, plan)
    for row, item in zip(plan, checked["rows"]):
        if "_target_index" in row and not item["match"]:
            raise ValueError(f"№{row['number']}. {item['reason']} Внесите правку в отдельной копии вручную.")
    if checked["changes"] != len(targets):
        raise ValueError("Обнаружены незапланированные изменения. Проверьте копию вручную.")


def _history(folder, vol, current_id):
    """Поиск по тому внутри объекта, в том числе после импорта под новым именем."""
    parent = folder.parent
    if not parent.is_dir():
        return []
    items = []
    for sub in parent.iterdir():
        if not re.fullmatch(r"[a-f0-9]{20}_[0-9]+", sub.name):
            continue
        try:
            check_directory(sub)
            path = sub / "review.json"
            if not path.is_file() or path.is_symlink():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            checksum = data.pop("checksum")
            if data["volume"] != vol["volume"] or checksum != _digest(data):
                continue
            versions = {}
            for event in data["events"]:
                fid = event.get("file", "")
                if event["action"] == "compare" and re.fullmatch("[a-f0-9]{32}", fid):
                    versions[fid] = dict(id=fid, at=event["at"], name=event["name"],
                                         changes=event["changes"], matches=event["matches"],
                                         comments=[], current=sub == folder and fid == current_id,
                                         sha256=event["sha256"], folder=sub, decisions={})
                elif event["action"] in ("accept", "revoke") and fid in versions:
                    accepted = event["action"] == "accept"
                    moment = datetime.fromisoformat(event["at"]).strftime("%d.%m.%Y %H:%M:%S")
                    line = f"№{event['number']} · {moment} · " + ("принято" if accepted else "отозвано")
                    versions[fid]["comments"].append(line + " · " + event["comment"])
                    versions[fid]["decisions"][event["row"]] = accepted
            for item in versions.values():
                item["accepted"] = sum(item.pop("decisions").values())
                item["warning"] = ""
                try:
                    _returned_file(sub, item)
                except ValueError:
                    item.update(current=False, warning=UNAVAILABLE)
                items.append(item)
        except (ValueError, KeyError, AttributeError, OSError, TypeError):
            continue
    return sorted(reversed(items), key=lambda h: (h["current"], h["at"]), reverse=True)


def _copy(project, body, folder, state, vol, src):
    action = body["action"]
    digest = _file_key(src)
    if action == "open":
        if not state.get("result"):
            raise ValueError("Сначала загрузите исправленный Word.")
        src = _returned_file(folder, state["result"])
        digest = state["result"]["sha256"]
    if action in ("history", "history_open"):
        items = _history(folder, vol, (state.get("result") or {}).get("id"))
        if action == "history":
            return {"items": [{k: v for k, v in h.items() if k != "folder"} for h in items]}
        selected = [h for h in items if h["id"] == body.get("history_id")]
        if len(selected) != 1:
            raise ValueError("Копия не найдена в истории этого тома.")
        src = _returned_file(selected[0]["folder"], selected[0])
        digest = selected[0]["sha256"]
    work = project_paths(project)["root"] / "Работа в Word"
    check_directory(work)
    work.mkdir(exist_ok=True)
    label = {"copy": "Для правок", "draft": "Подстановка", "marked": "С подсветкой", "open": "После сверки",
             "history_open": "Из истории"}[action]
    name = Path(vol["volume"]).stem[:42].rstrip(". ")
    path = work / f"{label} · {name} · {datetime.now():%y%m%d_%H%M%S_%f}.docx"
    if path.exists() or path.is_symlink():
        raise ValueError("Имя копии уже занято. Повторите создание.")
    with TemporaryDirectory(dir=work, prefix=".word-") as tmp:
        staged = Path(tmp) / "copy.docx"
        if action in ("draft", "marked"):
            _draft(src, staged, _plan(vol), marked=action == "marked")
        else:
            shutil.copyfile(src, staged)
            if _file_key(staged) != digest:
                raise ValueError(CHANGED)
        _check_archive(staged, allow_preview=action == "marked")
        _context(project, body)
        if _file_key(src) != digest:
            raise ValueError(CHANGED)
        staged.rename(path)
    return {"path": str(path)}


def _upload(project, body, raw, rep, vol, folder, state, src):
    name = body.get("name")
    if (not isinstance(name, str) or Path(name).name != name or not name.lower().endswith(".docx")
            or name.startswith("~$") or len(name) > 255 or any(ord(c) < 32 for c in name)):
        raise ValueError("Выберите сохранённый документ Word с расширением .docx.")
    check_size(len(raw))
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder, prefix=".word-") as tmp:
        incoming = Path(tmp) / "return.docx"
        incoming.write_bytes(raw)
        digest = _file_key(incoming)
        old = state.get("result")
        if old and old["sha256"] == digest and not vol["returned"]["warning"]:
            raise ValueError("Эта редакция уже сверена. Прежние решения сохранены.")
        _check_archive(incoming)
        _check_return_origin(project, rep, vol, incoming)
        checked = word_targets.compare(src, incoming, _plan(vol))
        if not checked["changes"]:
            raise ValueError("Текст не изменился. Проверьте, что выбрана исправленная копия.")
        for item in checked["rows"]:
            item.update(accepted=False, decision_revision=0, comment="", decided_at="")
        state["result"] = dict(checked, id=uuid4().hex, name=name, at=_now(), sha256=digest,
                               address_check=1, encoding_check=1,
                               targets_key=_digest(state["targets"]))
        event = dict(action="compare", name=name, file=state["result"]["id"], sha256=digest,
                     changes=checked["changes"], matches=sum(item["match"] for item in checked["rows"]))
        return _save(project, body, folder, state, event, upload=incoming)


def _reference_pdf(project, body, rep, vol, src):
    """Сверить копию одной правки или создать новую, не меняя решения и выпуск."""
    from . import pdf_reference
    ri = _row(vol, body)
    row = vol["rows"][ri]
    sites = word_targets.items(row.get("target"))
    if len(sites) != 1:
        raise ValueError("Выберите одно сохранённое задание на исправление ссылки.")
    pdf = _pdf_path(project, vol)
    keys = rep.get("source_keys") or {}
    if not pdf or not keys.get(pdf.name):
        raise ValueError("Не найден исходный PDF этой редакции. Сверьте комплект загруженных томов.")
    digest, doc_key = keys[pdf.name], _file_key(src)
    hint = _choose(project, dict(body, action="search", query="", start=0),
                   vol, None, None, src).get("reference")
    site = sites[0]
    if (not hint or not hint.get("sheet") or not hint.get("page") or not hint.get("point")
            or (site["index"], site["before"], site["after"], site["place"]) !=
            (hint["index"], hint["text"], hint["after"], hint["place"])):
        raise ValueError("Задание отличается от проверенной ссылки. Проверьте абзац и текст в Word.")
    work = project_paths(project)["root"] / "Проверка PDF"
    check_directory(work)
    work.mkdir(exist_ok=True)
    name = pdf.stem[:42].rstrip(". ")
    prefix = f"Только ссылка · {name} · стр. {hint['page']} · "
    target = work / f"{prefix}{uuid4().hex[:12]}.pdf"
    with TemporaryDirectory(dir=work, prefix=".pdf-") as tmp:
        staged = Path(tmp) / "copy.pdf"
        proof = pdf_reference.create(pdf, digest, hint, staged)
        check_directory(work)
        found = pdf_reference.existing_copy(work, prefix, staged)
        current, current_vol, _ = _context(project, body)
        check_directory(work)
        if (current.get("source_keys") != keys or current_vol["rows"][ri].get("target") != row.get("target")
                or _file_key(src) != doc_key or _file_key(pdf) != digest or _file_key(staged) != proof["sha256"]
                or target.exists() or target.is_symlink()):
            raise ValueError(CHANGED)
        if found:
            saved, actual = found
            if saved.is_symlink() or not saved.is_file() or _file_key(saved) != actual:
                raise ValueError(CHANGED)
            return dict(proof, sha256=actual, path=str(saved), reused=True)
        staged.rename(target)
    return dict(proof, path=str(target), reused=False)


def process(project, body, raw=None):
    """Сервер сериализует изменения внутри объекта межпроцессным замком томов."""
    rep, vol, folder = _context(project, body)
    src = Path(vol["output_path"])
    state = _read_state(folder, rep["review_release"], vol)
    if raw is not None:
        return _upload(project, body, raw, rep, vol, folder, state, src)
    action = body.get("action")
    if action == "reference_pdf":
        return _reference_pdf(project, body, rep, vol, src)
    if action in ("copy", "open", "draft", "marked", "history", "history_open"):
        return _copy(project, body, folder, state, vol, src)
    if action in ("search", "target", "append", "clear"):
        return _choose(project, body, vol, state, folder, src)
    if action not in ("accept", "revoke"):
        raise ValueError("Неизвестное действие со сверкой Word.")
    ri = _row(vol, body)
    result = state.get("result")
    if not result or vol["returned"]["warning"]:
        raise ValueError(UNAVAILABLE)
    item = result["rows"][ri]
    if not item["match"]:
        raise ValueError("Принять можно только точное совпадение в нужном месте.")
    if (type(body.get("decision_revision")) is not int
            or body["decision_revision"] != item["decision_revision"]
            or item["accepted"] == (action == "accept")):
        raise ValueError(CHANGED)
    comment = body.get("comment")
    _validate_note("reviewed", comment)
    if action == "accept":
        from .calculation_guard import require
        for fragment in item.get("fragments") or [item]:
            word_preview.editable(fragment["before"], fragment["after"])
            require(fragment["before"], fragment["after"])
        from .word_numbering import check_sites
        check_sites(src, item.get("fragments") or [item])
        from .returned_address import needed
        plan = _plan(vol)
        if needed(plan[ri]) or result.get("encoding_check") != 1:
            checked = word_targets.compare(src, _returned_file(folder, result), plan)["rows"][ri]
            if not checked["match"]:
                raise ValueError(checked["reason"])
            if any(checked[key] != item[key] for key in ("place", "before", "after")):
                raise ValueError(CHANGED)
    item.update(accepted=action == "accept", decision_revision=item["decision_revision"]+1,
                comment=comment.strip(), decided_at=_now())
    event = dict(action=action, row=ri, number=body["number"], file=result["id"],
                 comment=item["comment"], decision_revision=item["decision_revision"])
    return _save(project, body, folder, state, event)
