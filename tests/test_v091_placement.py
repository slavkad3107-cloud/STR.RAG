"""Согласие на место действует только в выбранной редакции Word. Номер 31 здесь учебный."""
import os
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document

from app.gui import server
from pmoos.output import docx_writer as writer
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block, volumes

P = "М91"
Q = dict(project=P)
FILE = "ООС том 6.2.docx"
FIRST = "3.5.2 Обращение с отходами строительства"
MOVED = "8.4 Обращение с отходами при эксплуатации"
RETITLED = "3.5.2 Водоснабжение во время эксплуатации"
OLD = "На территории строительной площадки предусмотрен раздельный сбор отходов в закрытые контейнеры."
NEAR = "На территории строительной площадки предусмотрен раздельный сбор отходов в специальные емкости."
NEW = "На территории строительной площадки предусмотрен раздельный сбор отходов в маркированные закрытые контейнеры."
ADD = "Перед началом работ ответственное лицо осматривает места временного накопления отходов."
SIDE = "Работы проводятся в границах площадки по технологической карте в соответствии с проектной документацией."


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_placement_previews", {})
    monkeypatch.setattr(volumes, "_PK_CACHE", {})
    monkeypatch.setattr(writer, "_PLAN_CACHE", {})


def book(heading):
    doc = Document()
    doc.add_heading("Мероприятия по охране окружающей среды", 0)
    for _ in range(3):
        doc.add_paragraph(SIDE)
    doc.add_heading(heading, 2)
    if heading != FIRST:
        doc.add_paragraph("Для периода эксплуатации действует отдельная схема.")
    doc.add_paragraph(OLD)
    for _ in range(4):
        doc.add_paragraph(SIDE)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def revision():
    return server.api_corr_list(Q, {})["source_revision"]


def upload(data, name=FILE):
    r = server.api_corr_upload(dict(Q, name=name, source_revision=revision()), data)
    assert r["saved"] == name
    return r["source_revision"]


def card():
    row = server.api_answers(Q, {})["answers"][0]
    return dict(Q, number="31", revision=row["revision"])


def change(plan):
    row, = [c for v in plan["volumes"] for c in v["changes"] if c["volume_token"] == "6.2"]
    assert row["number"] == "31"
    return row


def prepare(mode, *, own=False, original=None, conversion=None):
    a = dict(number="31", remark="Уточнить раздельный сбор отходов на строительной площадке.",
             answer="Для раздельного сбора отходов на территории строительной площадки предусмотрены маркированные контейнеры.",
             target_volumes=["6.2"], status="accepted", edit_location="Том 6.2, п. 3.5.2", sources=[],
             edit_was=NEAR if mode == "replace" else "", edit_shall=NEW if mode == "replace" else ADD)
    if own:
        a["volume_edits"] = {"6.2": dict(edit_was=NEAR, edit_shall=NEW, edit_location=a["edit_location"])}
    block._save(P, dict(target="OOS", answers=[a]))
    if original is None:
        original = book(FIRST)
    upload(original)
    if conversion is not None:
        conversion.write_bytes(source_document(conversion.suffix, "A"))
    plan = server.api_corr_preview({}, Q)
    row = change(plan)
    assert row["mode"] == "manual" and not row.get("candidate_blocked")
    c = row["candidate"]
    assert (c.get("mode") or "replace") == mode
    if mode == "replace":
        assert c["text"] == OLD
    else:
        assert c["heading"] == "3.5.2" and FIRST in c["text"]
    request = dict(Q, number="31", volume="6.2", revision=plan["answer_revisions"]["31"],
                   preview_id=plan["preview_id"], text=c["text"], mode=mode, heading=c.get("heading") or "")
    return original, request


def accept(mode, **options):
    data, request = prepare(mode, **options)
    assert server.api_corr_accept({}, request)["ok"]
    place = block.load_answers(P)["answers"][0]["placements"]["6.2"]
    if mode == "replace":
        assert place["was"] == OLD
    else:
        assert place["insert_after"] == "3.5.2"
    return data


def reopen():
    current = revision()
    server.api_corr_report(dict(Q, source_revision=current), {})
    card()
    return current


def paragraphs(data):
    return [p.text for p in Document(BytesIO(data)).paragraphs]


def check_word(data, expected, route="gui"):
    """Читаем итоговый Word. Запрет переноса должен работать и без вызова предпросмотра."""
    src = project_paths(P)["root"] / "corr_sources" / FILE
    current = reopen()
    plan = None
    if route == "direct":
        plan = change(writer.preview_corrections(P, [str(src)]))
        outs, failed = writer.write_corrected_volumes(P, [str(src)])
        report = writer.last_written_report(P)
    else:
        if route == "gui":
            plan = change(server.api_corr_preview({}, Q))
        result = server.api_corr_write({}, Q if route == "old_api" else dict(Q, source_revision=current))
        assert not result.get("reverify_error")
        outs, failed, report = result["outputs"], result["failed"], result["report"]
    assert not failed and src.read_bytes() == data
    output, = [Path(p) for p in outs if Path(p).name == "ООС том 6.2_КОРР.docx"]
    row, = [r for v in report["volumes"] if v["volume"] == FILE for r in v["rows"] if r["number"] == "31"]
    before = paragraphs(data)
    after = paragraphs(output.read_bytes())
    # Проверяем весь блок под заголовком, включая неизменённые соседние абзацы.
    if expected == "replace":
        before[before.index(OLD)] = NEW
    elif expected == "insert":
        before.insert(before.index(FIRST) + 1, ADD)
    assert after == before, (plan, row)
    assert row["mode"] == expected
    if plan is not None:
        assert plan["mode"] == expected
        if expected == "manual":
            assert plan["hint"] and not plan.get("forced")
    if expected == "manual":
        assert not row.get("forced")
    else:
        assert "принятому экспертом" in row["status"] and "проверить текст" in row["status"]


def test_cannot_accept_after_book_changed_before_click():
    _, request = prepare("replace")
    upload(book(MOVED))
    data = block.load_answers(P)
    with pytest.raises(ValueError):
        server.api_corr_accept({}, request)
    assert block.load_answers(P) == data


@pytest.mark.parametrize("mode", ["replace", "insert"])
@pytest.mark.parametrize("action", ["unchanged", "same_bytes", "other_volume"])
def test_acceptance_survives_only_unchanged_book(mode, action):
    original = accept(mode)
    if action == "same_bytes":
        upload(original)
    elif action == "other_volume":
        upload(book("2.8 Другие принятые решения"), "ООС том 6.1.docx")
    check_word(original, mode)


@pytest.mark.parametrize("mode", ["replace", "insert"])
@pytest.mark.parametrize("route", ["gui", "direct", "no_preview", "old_api"])
def test_previous_consent_cannot_move_to_new_book(mode, route):
    accept(mode)
    old_revision = revision()
    updated = book(MOVED if mode == "replace" else RETITLED)
    assert upload(updated) != old_revision
    with pytest.raises(RuntimeError, match="изменился"):
        server.api_corr_write({}, dict(Q, source_revision=old_revision))
    check_word(updated, "manual", route)


@pytest.mark.parametrize("mode", ["replace", "insert"])
def test_checked_mark_does_not_authorize_another_book(mode):
    accept(mode)
    server.api_corr_force({}, dict(card(), volume="6.2", on=True))
    assert block.load_answers(P)["answers"][0]["force_apply"]["6.2"]
    updated = book(MOVED if mode == "replace" else RETITLED)
    upload(updated)
    check_word(updated, "manual")


@pytest.mark.parametrize("own,edit", [(True, False), (False, True), (True, True)])
def test_volume_was_cannot_reapply_after_answer_edit(own, edit):
    accept("replace", own=own)
    if own:
        assert block.load_answers(P)["answers"][0]["volume_edits"]["6.2"]["edit_was"] == OLD
    updated = book(MOVED)
    upload(updated)
    if edit:
        answer = block.load_answers(P)["answers"][0]["answer"] + " Уточнена маркировка."
        assert server.api_answer_edit({}, dict(card(), fields={"answer": answer}))["ok"]
        saved = block.load_answers(P)["answers"][0]
        assert saved["answer"] == answer and saved["status"] == "draft"
        assert not server.api_corr_preview({}, Q)["accepted"]
        # Согласуем только ответ. Прежнее место в изменённом томе по-прежнему недействительно.
        assert server.api_decide({}, dict(card(), numbers=["31"], status="accepted", confirm_flags=True))["count"] == 1
    check_word(updated, "manual")


@pytest.mark.parametrize("mode", ["replace", "insert"])
@pytest.mark.parametrize("changed", [False, True])
def test_pre091_placement_needs_new_agreement(mode, changed):
    original = accept(mode)
    data = block.load_answers(P)
    a = data["answers"][0]
    # Полностью воссоздаём формат 0.90, без новых полей ни в корне placements, ни у тома.
    stamp = a["placements"]["6.2"]["accepted_at"]
    if mode == "replace":
        a["placements"] = {"_orig_was": NEAR, "_orig_verified": False,
                           "6.2": dict(was=OLD, accepted_at=stamp)}
    else:
        a["placements"] = {"6.2": dict(insert_after="3.5.2", accepted_at=stamp)}
    block._save(P, data)
    if changed:
        original = book(MOVED if mode == "replace" else RETITLED)
        upload(original)
    check_word(original, "manual")


def test_file_replaced_outside_app_with_same_name_size_and_time():
    def padded(data):
        # Комментарий ZIP задаёт размер, не меняя ни один элемент разметки Word.
        buf = BytesIO(data)
        with ZipFile(buf, "a") as doc:
            doc.comment = b"." * (length - len(data))
        return buf.getvalue()

    first, second = book(FIRST), book(MOVED)
    length = max(len(first), len(second)) + 8
    first, second = padded(first), padded(second)
    assert len(first) == len(second) and first != second
    accept("replace", original=first)
    src = project_paths(P)["root"] / "corr_sources" / FILE
    before = src.stat()
    src.write_bytes(second)
    os.utime(src, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert src.stat().st_size == before.st_size and src.stat().st_mtime_ns == before.st_mtime_ns
    check_word(second, "manual")


def source_document(suffix, mark):
    if suffix == ".rtf":
        return (r"{\rtf1\ansi Revision " + mark + "}").encode("ascii")
    buf = BytesIO()
    with ZipFile(buf, "w") as odt:
        odt.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        odt.writestr("META-INF/manifest.xml",
                     '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">'
                     '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/>'
                     '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
                     '</manifest:manifest>')
        odt.writestr("content.xml",
                     '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                     'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
                     f'<office:body><office:text><text:p>Revision {mark}</text:p></office:text></office:body>'
                     '</office:document-content>')
    return buf.getvalue()


@pytest.mark.parametrize("suffix", [".rtf", ".odt"])
def test_changed_conversion_source_invalidates_place_even_if_docx_is_same(suffix):
    # Воспроизводим сохранённую пару файлов. Запуск Word или LibreOffice не требуется.
    folder = project_paths(P)["root"] / "corr_sources"
    source = (folder / "_orig" / FILE).with_suffix(suffix)
    unchanged = accept("replace", conversion=source)
    assert change(server.api_corr_preview({}, Q))["mode"] == "replace"
    source.write_bytes(source_document(suffix, "B"))
    assert (folder / FILE).read_bytes() == unchanged
    check_word(unchanged, "manual")
