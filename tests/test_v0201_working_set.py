"""Четыре рабочих документа. Проверяем материал на диске и открытие через сервер."""

import json
import os
from pathlib import Path
from unittest.mock import Mock
from zipfile import ZipFile

from docx import Document
from docx.document import Document as Word
from openpyxl import Workbook, load_workbook
import pytest

from app.gui import server
from pmoos.output import answer_form, docx_writer, working_set
from pmoos.paths import project_paths
from pmoos.pipeline import table_location

PROJECT = "Учебный объект"
FORMATS = {"answers_docx", "answers_xlsx", "changes", "gaps"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    monkeypatch.delenv("STRRAG_REVIEW_MANIFEST", raising=False)
    monkeypatch.setattr(os, "startfile", Mock(), raising=False)


def save(project=PROJECT, label="январский", **updates):
    data = dict(
        project=project,
        count=1,
        answers=[
            dict(
                number="031",
                status="draft",
                remark="Уточнить состав работ.",
                answer=f"Проверен {label} состав.",
                target_volumes=["8.1"],
                edit_location="Том 8.1, раздел 4",
                edit_was="Старый состав.",
                edit_shall=f"Указан {label} состав.",
                missing_data=f"Требуется {label} отчёт.",
                sources=[],
            )
        ],
    )
    data.update(updates)
    project_paths(project)["answers"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def export(kind="working_set", project=PROJECT, **values):
    return server.api_export({}, dict(kind=kind, project=project, **values))


@pytest.mark.parametrize("kind", sorted(FORMATS))
@pytest.mark.parametrize("problem", ["broken", "interrupted"])
def test_single_export_preserves_original(monkeypatch, kind, problem):
    save()
    dest = Path(export(kind)["path"])
    before = dest.read_bytes()
    save(label="февральский")

    def damage(self, path):
        Path(path).write_bytes(b"abcd")
        if problem == "interrupted":
            raise OSError("Запись прервалась")

    with monkeypatch.context() as m:
        m.setattr(Word if kind == "answers_docx" else Workbook, "save", damage)
        with pytest.raises(OSError if problem == "interrupted" else ValueError):
            export(kind)
    assert dest.read_bytes() == before and list(dest.parent.iterdir()) == [dest]
    assert Path(export(kind)["path"]) == dest and dest.read_bytes() != before


def contents(out):
    return {f.relative_to(out): f.read_bytes() if f.is_file() else None for f in out.rglob("*")}


def text(path):
    if path.suffix == ".docx":
        return "\n".join(c.text for t in Document(path).tables for row in t.rows for c in row.cells)
    book = load_workbook(path, read_only=True)
    try:
        return "\n".join(str(v) for ws in book for row in ws.values for v in row if v is not None)
    finally:
        book.close()


def test_single_view_and_four_files(monkeypatch):
    data = save()
    paths = project_paths(PROJECT)
    original = paths["answers"].read_bytes()
    checks = [
        (docx_writer, "volume_statuses_meta"),
        (docx_writer, "volume_statuses"),
        (table_location, "detect"),
        (working_set, "load_answers"),
    ]
    for mod, func in checks:
        monkeypatch.setattr(mod, func, Mock(wraps=getattr(mod, func)))
    result = export(expected=answer_form.revision(data))
    for mod, func in checks:
        assert getattr(mod, func).call_count == 1, func
    assert paths["answers"].read_bytes() == original
    assert result["project"] == PROJECT and result["count"] == 1
    assert set(result["files"]) == FORMATS
    folder = paths["out"] / result["folder"]
    files = {folder / name for name in result["files"].values()}
    assert len(files) == 4 and set(folder.iterdir()) == files
    for f in files:
        assert "январский" in text(f)
    again = export()
    assert result["revision"] != again["revision"] and result["folder"] != again["folder"]
    for fmt in (*FORMATS, "folder"):
        assert export("working_set_open", revision=result["revision"], format=fmt) == {"ok": True}
        expected = folder if fmt == "folder" else folder / result["files"][fmt]
        os.startfile.assert_called_with(expected.resolve())
    assert os.startfile.call_count == 5


@pytest.mark.parametrize("change", ["answers", "versions", "inventory", "decisions"])
@pytest.mark.parametrize("moment", ["writing", "open"])
def test_inputs_changed_same_length_and_date(monkeypatch, change, moment):
    save()
    paths = project_paths(PROJECT)
    changed = paths[change]
    if change != "answers":
        changed.write_bytes(b"{} ")
    before = changed.stat()
    first = export()
    old = contents(paths["out"])

    def replace():
        if change == "answers":
            save(label="проектный")
        else:
            changed.write_bytes(b"{}" + b"\n")
        os.utime(changed, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert changed.stat().st_size == before.st_size

    if moment == "writing":
        original = working_set.write_checked

        def write(path, writer):
            digest = original(path, writer)
            if path.name == first["files"]["gaps"]:
                replace()
            return digest

        monkeypatch.setattr(working_set, "write_checked", write)
        with pytest.raises(ValueError, match="изменились"):
            export()
    else:
        replace()
        with pytest.raises(ValueError, match="изменились"):
            export("working_set_open", revision=first["revision"], format="answers_docx")
    os.startfile.assert_not_called()
    assert contents(paths["out"]) == old


@pytest.mark.parametrize("fmt", sorted(FORMATS))
@pytest.mark.parametrize("failure", ["write", "xml"])
def test_partial_or_malformed_file_never_published(monkeypatch, fmt, failure):
    save()
    out = project_paths(PROJECT)["out"]
    first = export()
    before = contents(out)
    save(label="июльский")
    name = first["files"][fmt]
    cls = Word if fmt == "answers_docx" else Workbook
    original = cls.save
    hits = []

    def damaged(self, path):
        original(self, path)
        path = Path(path)
        if path.name != name:
            return
        hits.append(path.name)
        if failure == "write":
            path.write_bytes(b"PK")
            raise OSError("Запись прервана")
        # Эта часть ZIP обычно не читается библиотекой Word / Excel.
        with ZipFile(path, "a") as z:
            z.writestr("customXml/incomplete.xml", "<broken")
        with ZipFile(path) as z:
            assert z.testzip() is None

    with monkeypatch.context() as m:
        m.setattr(cls, "save", damaged)
        with pytest.raises((OSError, ValueError), match="прервана|проверку"):
            export()
    assert hits == [name] and contents(out) == before
    replacement = export()
    for filename in replacement["files"].values():
        assert "июльский" in text(out / replacement["folder"] / filename)
    assert all(contents(out)[p] == value for p, value in before.items())


def test_open_only_own_unchanged_files():
    save()
    save("Другой")
    result = export()
    token = result["revision"]
    out = project_paths(PROJECT)["out"]
    folder = out / result["folder"]
    request = dict(kind="working_set_open", revision=token, format="answers_docx")
    for update in (
        dict(project="Другой"),
        dict(path=str(out)),
        dict(format="../docx"),
        dict(format=[]),
        dict(revision=".."),
        dict(revision=None),
        dict(revision=token + ".backup"),
    ):
        with pytest.raises(ValueError):
            export(**{**request, **update})
    (folder / result["files"]["gaps"]).write_bytes(b"changed")
    for fmt in (*FORMATS, "folder"):
        with pytest.raises(ValueError):
            export(**{**request, "format": fmt})
    os.startfile.assert_not_called()


def test_does_not_create_project_and_does_not_export_other_answers():
    missing = project_paths(PROJECT)["root"].parent / "Удалён"
    with pytest.raises(FileNotFoundError):
        export(project="Удалён")
    assert not missing.exists()
    save()
    with pytest.raises(ValueError, match="изменились"):
        export(expected="устаревшая редакция")
    save(partial=True)
    with pytest.raises(ValueError, match="не полностью"):
        export()
    save(count=2)
    with pytest.raises(ValueError, match="не полностью"):
        export()
    data = save()
    data["project"] = "Другой"
    paths = project_paths(PROJECT)
    paths["answers"].write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="другому объекту"):
        export()
    assert not contents(paths["out"])


def test_legacy_replaces_only_successful_files(monkeypatch):
    save()
    paths = export("deliverables")["paths"]
    old = Path(paths["changes"]).read_bytes()
    save(label="июльский")
    original = Workbook.save

    def stop(self, path):
        if Path(path).name.startswith("ТАБЛИЦА"):
            Path(path).write_bytes(b"PK")
            raise OSError("Запись прервана")
        original(self, path)

    monkeypatch.setattr(Workbook, "save", stop)
    result = export("deliverables")
    assert set(result["paths"]) == FORMATS - {"changes"} and len(result["not_updated"]) == 1
    assert Path(paths["changes"]).read_bytes() == old
    assert all("июльский" in text(Path(p)) for p in result["paths"].values())
    assert set(project_paths(PROJECT)["out"].iterdir()) == {Path(p) for p in paths.values()}


def test_replacement_during_initial_read(monkeypatch):
    """Замена внешней программой между чтением JSON и первой проверкой материалов."""
    save()
    before = working_set.load_answers

    def switched(project):
        data = before(project)
        save(label="проектный")
        return data

    monkeypatch.setattr(working_set, "load_answers", switched)
    with pytest.raises(ValueError, match="изменились"):
        export()
    assert not contents(project_paths(PROJECT)["out"])


@pytest.mark.parametrize("event", ["rename", "overwrite", "extra"])
def test_final_folder_is_all_or_nothing(monkeypatch, event):
    save()
    first = export()
    out = project_paths(PROJECT)["out"]
    before = contents(out)
    original = working_set.write_checked

    def after(path, writer):
        value = original(path, writer)
        if path.name == first["files"]["gaps"]:
            if event == "overwrite":
                (path.parent / first["files"]["answers_docx"]).write_bytes(b"other document")
            elif event == "extra":
                (path.parent / "лишний.docx").write_bytes(b"other document")
        return value

    def rename(path, dest):
        assert dest.parent == out
        raise PermissionError("Отказ при переносе")

    with monkeypatch.context() as m:
        if event == "rename":
            m.setattr(Path, "rename", rename)
        else:
            m.setattr(working_set, "write_checked", after)
        with pytest.raises((ValueError, RuntimeError)):
            export()
    assert contents(out) == before
    assert export("working_set_open", revision=first["revision"], format="folder")["ok"]


def test_same_status_for_returned_word(monkeypatch):
    from test_v066_issue_package import Object

    obj = Object(answer="Изменения внесены.")
    obj.change()
    original = docx_writer.volume_statuses_meta
    monkeypatch.setattr(docx_writer, "volume_statuses_meta", Mock(wraps=original))
    result = export(project=obj.name)
    assert docx_writer.volume_statuses_meta.call_count == 1
    for key in ("answers_docx", "answers_xlsx", "changes"):
        f = obj.paths["out"] / result["folder"] / result["files"][key]
        assert "принята в возвращённом Word" in text(f)
    obj.change(revoke=True)
    with pytest.raises(ValueError, match="изменились"):
        export("working_set_open", obj.name, revision=result["revision"], format="changes")
    os.startfile.assert_not_called()


def test_legacy_uses_one_snapshot_even_if_answers_change(monkeypatch):
    save()
    before = Word.save

    def replace(self, dest):
        before(self, dest)
        save(label="проектный")

    monkeypatch.setattr(Word, "save", replace)
    result = export("deliverables")
    assert set(result["paths"]) == FORMATS
    for path in result["paths"].values():
        value = text(Path(path))
        assert "январский" in value and "проектный" not in value


def test_concurrent_volume_writer_blocks_export_and_open():
    save()
    result = export()
    out = project_paths(PROJECT)["out"]
    before = contents(out)
    with server._single("corr_write", PROJECT, "Занято"):
        with pytest.raises(RuntimeError, match="обработки томов"):
            export()
        with pytest.raises(RuntimeError, match="обработки томов"):
            export("working_set_open", revision=result["revision"], format="answers_docx")
    assert contents(out) == before
    os.startfile.assert_not_called()
