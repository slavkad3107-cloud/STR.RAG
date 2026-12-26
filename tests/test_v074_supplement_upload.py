"""Дозагрузка по замечанию не меняет прежние документы, в том числе после очистки tmp_uploads."""
import hashlib
from io import BytesIO
import json
from urllib.parse import quote
from zipfile import ZipFile

import pytest

from app.gui import server
from pmoos.ingest import convert, uploads
from pmoos.ingest.supplements import supplement_number
from pmoos.paths import project_paths
from pmoos.projects import register_project

PROJECT = "Проверка дозагрузки"
LONG = "15.8.12.015.31415-А"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    register_project(PROJECT)
    return project_paths(PROJECT)


def send(name, data, n="31"):
    q = dict(project=PROJECT, name=quote(name), remark=quote(n))
    return server.api_upload(q, data)


def archive(files):
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        for name, value in files.items():
            z.writestr(name, value)
    return stream.getvalue()


def contents(paths):
    return {f.name: f.read_bytes() for f in paths["uploads"].iterdir() if f.is_file()}


@pytest.mark.parametrize(("filename", "expected"), [
    ("ЗАМ№31_Паспорт_с_приложениями.pdf", "31"),
    ("папка/ЗАМ№31.2_Паспорт_и_приложения.pdf", "31.2"),
    ("папка\\ЗАМ№А-2_раздел__лист.docx", "А-2"),
    ("ЗАМ№31_папка/письмо.pdf", ""),
    ("Акт_ЗАМ№31_копия.pdf", ""),
    ("ЗАМ№_письмо.pdf", ""),
    ("ЗАМ№31_", ""),
    ("ЗАМ№31", ""),
    ("объект.pdf", ""),
])
def test_number_uses_only_first_delimiter_in_file_name(filename, expected):
    assert supplement_number(filename) == expected


def test_long_number_and_zip_subfolders(paths):
    result = send("Формы.zip", archive({
        "Лист 1/Справка_о_фоне.pdf": b"one",
        "Лист 2/Справка_о_фоне.pdf": b"two",
        "Лист 2/Прочее_вложение.xls": b"no",
        "Лист 2/Копии.zip": b"unsupported",
        "../вне.pdf": b"outside",
    }), LONG)
    first, second = result["saved"]
    assert first == f"ЗАМ№{LONG}_Лист 1__Справка_о_фоне.pdf"
    assert second == f"ЗАМ№{LONG}_Лист 2__Справка_о_фоне.pdf"
    assert all(supplement_number(name) == LONG for name in result["saved"])
    assert contents(paths) == {first: b"one", second: b"two"}
    assert len(result["skipped"]) == 3 and all(i["reason"] for i in result["skipped"])
    assert any("Вложенный ZIP" in i["reason"] for i in result["skipped"])
    other, = send("Лист 1__Справка_о_фоне.pdf", b"three", LONG[:-1]+"Б")["saved"]
    assert supplement_number(other) != supplement_number(first)


@pytest.mark.parametrize("number", ["31_7", "31/7", "../7", "31:7"])
def test_number_never_silently_truncated_or_assigned_to_another_remark(paths, number):
    with pytest.raises(ValueError, match="номер"):
        send("справка.pdf", b"data", number)
    assert not paths["uploads"].exists() or not contents(paths)


@pytest.mark.parametrize("n", ["31", ""])
def test_new_revision_preserves_old_while_identical_bytes_are_idempotent(paths, n):
    first, = send("Справка_1.pdf", b"alpha", n)["saved"]
    second, = send("справка_1.PDF", b"bravo", n)["saved"]
    assert first.casefold() != second.casefold()
    assert send("Справка_1.pdf", b"bravo", n)["saved"] == [second]
    assert send("Справка_1.pdf", b"alpha", n)["saved"] == [first]
    assert supplement_number(second) == n
    assert contents(paths) == {first: b"alpha", second: b"bravo"}


def test_zip_flatten_and_sanitized_name_collision_do_not_overwrite(paths):
    data = archive({"Каталог/а?б.pdf": b"one", "Каталог__а_б.pdf": b"two"})
    files = send("документы.zip", data)["saved"]
    assert len(set(files)) == 2 and files[0] == "ЗАМ№31_Каталог__а_б.pdf"
    assert contents(paths) == dict(zip(files, [b"one", b"two"]))
    assert send("документы.zip", data)["saved"] == files


def test_distinct_remarks_differing_in_case_do_not_share_a_path(paths):
    a, = send("Акт.pdf", b"one", "31А")["saved"]
    b, = send("Акт.pdf", b"one", "31а")["saved"]
    assert a.casefold() != b.casefold()
    assert [supplement_number(name) for name in (a, b)] == ["31А", "31а"]


def test_empty_office_document_not_sent_to_converter(paths, monkeypatch):
    monkeypatch.setattr(convert, "soffice_path", lambda: pytest.fail("Пустой файл передан на конвертацию"))
    result = send("Документы.zip", archive({"Акт.doc": b""}))
    assert not result["saved"] and "Пустой" in result["skipped"][0]["reason"]


def test_new_revision_can_be_indexed_separately_and_selected(paths):
    from pmoos.index.indexer import _changed_upload
    from pmoos.versioning.versions import analyze_versions, inactive_files

    def indexed(value):
        return dict(status="done", chunks=1, raw_sha=hashlib.sha256(value).hexdigest())

    first, = send("Паспорт_тепло.pdf", b"old")["saved"]
    state = dict(status="done", files={first: indexed(b"old")})
    paths["index_state"].write_text(json.dumps(state), encoding="utf-8")
    analyze_versions(PROJECT)
    second, = send("Паспорт_тепло.pdf", b"new")["saved"]
    assert second not in state["files"]
    assert not _changed_upload(list(paths["uploads"].glob("*.pdf")), paths["uploads"], state)
    state["files"][second] = indexed(b"new")
    paths["index_state"].write_text(json.dumps(state), encoding="utf-8")
    group, = analyze_versions(PROJECT)["groups"].values()
    assert group["current_file"] == second
    assert inactive_files(PROJECT) == {first}


@pytest.mark.parametrize("known_digest", [True, False])
def test_prior_index_reserves_name_after_cleanup(paths, known_digest):
    key = "ЗАМ№31_Справка.pdf"
    info = dict(status="done", chunks=1)
    if known_digest:
        info["raw_sha"] = hashlib.sha256(b"old").hexdigest()
    prior = json.dumps({"status": "done", "files": {key: info}})
    paths["index_state"].write_text(prior, encoding="utf-8")
    new, = send("Справка.pdf", b"new")["saved"]
    assert new != key and supplement_number(new) == "31"
    assert contents(paths) == {new: b"new"}
    if known_digest:
        assert send("Справка.pdf", b"old")["saved"] == [key]
        assert contents(paths) == {key: b"old", new: b"new"}
    assert paths["index_state"].read_text("utf-8") == prior


def test_prior_upload_is_not_overwritten_when_index_is_unreadable(paths):
    prior, = send("Справка.pdf", b"first")["saved"]
    paths["index_state"].write_text("{broken", "utf-8")
    with pytest.raises(ValueError, match="индекс"):
        send("Справка.pdf", b"next")
    assert contents(paths) == {prior: b"first"}


def test_zip_conversions_numbered_preserve_docx_and_report_errors(paths, monkeypatch):
    def fake(src, out, **kw):
        if src.suffix == ".rtf":
            raise ValueError("Повреждён документ")
        out.mkdir(exist_ok=True)
        dst = out / (src.stem + ".docx")
        dst.write_bytes(b"converted " + src.read_bytes())
        return {"path": dst, "method": "test"}

    monkeypatch.setattr(convert, "soffice_path", lambda: "offline")
    monkeypatch.setattr(convert, "to_docx", fake)
    monkeypatch.setattr(uploads, "_word_ok", lambda: False)
    first, = send("Лист__Акт (из doc).docx", b"native", LONG)["saved"]
    result = send("Файлы.zip", archive({"Лист/Акт.doc": b"old", "Лист/отказ.rtf": b"bad"}), LONG)
    second, = result["saved"]
    third, = send("Лист__Акт.doc", b"new", LONG)["saved"]
    assert contents(paths) == {first: b"native", second: b"converted old", third: b"converted new"}
    assert all(supplement_number(f) == LONG for f in contents(paths))
    assert len(result["notes"]) == 1 and second in result["notes"][0]
    assert len(result["skipped"]) == 1 and "отказ" in result["skipped"][0]["name"]


def test_bad_entry_does_not_leave_partial_file_or_hide_valid_documents(paths):
    first, = send("Акт.pdf", b"previous")["saved"]
    raw = archive({"Акт.pdf": b"defective data", "исправный.pdf": b"ok"})
    result = send("Архив.zip", raw.replace(b"defective data", b"corrupted data"))
    second, = result["saved"]
    assert len(result["skipped"]) == 1 and "Акт.pdf" in result["skipped"][0]["name"]
    assert contents(paths) == {first: b"previous", second: b"ok"}
    assert not list(paths["root"].glob(".upload-*"))
    assert send("Архив.zip", b"not a zip")["skipped"]
    assert send("Акт.pdf", b"")["skipped"]
    assert contents(paths) == {first: b"previous", second: b"ok"}


def test_copy_folder_and_disk_zip_use_same_collision_protection(tmp_path, paths):
    first, = send("Письмо.pdf", b"first", "")["saved"]
    source = tmp_path / "src"
    source.mkdir()
    (source / first).write_bytes(b"second")
    assert uploads.copy_folder(PROJECT, source) == 1
    packed = tmp_path / "folder.zip"
    packed.write_bytes(archive({first: b"third"}))
    assert len(uploads.unpack_zip_path(PROJECT, packed)) == 1
    assert set(contents(paths).values()) == {b"first", b"second", b"third"}


def test_url_download_staged_before_replacing_existing_document(paths, monkeypatch):
    from pmoos.ingest import remarks_fetch

    first, = send("Документ.pdf", b"first", "")["saved"]
    url = dict(project=PROJECT, url="https://invalid.example/doc")
    data = [(first, b"second"), (first, b"third"),
            ("Письма.zip", archive({first: b"fourth", "Акт.xls": b"old format"})),
            ("Обрыв.zip", b"damaged"), ("Без-файлов.zip", archive({}))]

    def offline(_, dest_dir):
        assert dest_dir != paths["uploads"] and dest_dir.parent == paths["root"]
        name, raw = data.pop(0)
        dst = dest_dir / name
        dst.write_bytes(raw)
        if raw == b"third":
            raise RuntimeError("Обрыв скачивания")
        return dst

    monkeypatch.setattr(remarks_fetch, "fetch_to", offline)
    second, = server.api_fetch_url({}, url)["saved"]
    with pytest.raises(RuntimeError, match="скачивания"):
        server.api_fetch_url({}, url)
    zipped = server.api_fetch_url({}, url)
    fourth, = zipped["saved"]
    assert zipped["skipped"][0]["name"] == "Акт.xls"
    assert contents(paths) == {first: b"first", second: b"second", fourth: b"fourth"}
    for _ in range(2):
        bad_archive = server.api_fetch_url({}, url)
        assert not bad_archive["saved"] and bad_archive["skipped"][0]["reason"]
    assert not list(paths["root"].glob(".download-*"))


def test_url_office_conversion_and_zip_crc_are_distinct_errors(paths, monkeypatch):
    from pmoos.ingest import remarks_fetch

    first, = send("Письмо (из doc).docx", b"old", "")["saved"]
    data = [("Письмо.doc", b"new"), ("Письмо.doc", b"bad"),
            ("Документы.zip", archive({"Письмо.doc": b"defect"}).replace(b"defect", b"broken"))]
    url = dict(project=PROJECT, url="https://invalid.example/test")

    def offline(_, dest_dir):
        n, b = data.pop(0)
        dst = dest_dir / n
        dst.write_bytes(b)
        return dst

    def fake(src, out, **kw):
        if src.read_bytes() == b"bad":
            raise ValueError("Повреждение")
        out.mkdir(exist_ok=True)
        dst = out / (src.stem + ".docx")
        dst.write_bytes(src.read_bytes())
        return {"path": dst, "method": "test"}

    monkeypatch.setattr(remarks_fetch, "fetch_to", offline)
    monkeypatch.setattr(convert, "soffice_path", lambda: "offline")
    monkeypatch.setattr(convert, "to_docx", fake)
    monkeypatch.setattr(uploads, "_word_ok", lambda: False)
    first_download = server.api_fetch_url({}, url)
    second, = first_download["saved"]
    assert second in first_download["notes"][0]
    assert "LibreOffice" in server.api_fetch_url({}, url)["skipped"][0]["reason"]
    assert "ZIP" in server.api_fetch_url({}, url)["skipped"][0]["reason"]
    assert contents(paths) == {first: b"old", second: b"new"}
    assert not list(paths["root"].glob(".download-*"))


def test_concurrent_uploads_do_not_overwrite(paths):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda value: send("Паспорт.pdf", value), [b"one", b"two", b"one", b"three"]))
    assert all(len(r["saved"]) == 1 for r in results)
    assert results[0]["saved"] == results[2]["saved"]
    assert set(contents(paths).values()) == {b"one", b"two", b"three"}
