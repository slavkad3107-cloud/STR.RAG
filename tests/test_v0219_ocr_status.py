"""Проверка OCR без внешних программ, загрузок и настоящих словарей."""

import hashlib
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

import setup_models
from pmoos.ingest import ocr_status as status


@pytest.fixture
def languages(monkeypatch, tmp_path):
    blobs = {"rus": b"demo rus", "eng": b"demo eng"}
    expected = {name: hashlib.sha256(data).hexdigest() for name, data in blobs.items()}
    monkeypatch.setattr(setup_models, "OCR_HASHES", expected)
    monkeypatch.setattr(status, "_available", lambda name: True)
    monkeypatch.setattr(status, "_external", lambda: None)
    monkeypatch.setattr(status, "embedded_path", lambda folder: Path("tessdata"))
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)

    def put(*names, folder=None):
        target = folder or (tmp_path / "models/tessdata")
        target.mkdir(parents=True, exist_ok=True)
        for name in names:
            (target / f"{name}.traineddata").write_bytes(blobs.get(name, b"custom"))
        return target

    return put


@pytest.mark.parametrize("value", ["", "../rus", "rus+", "rus++eng", "rus+../eng", None, ["rus"]])
def test_suspicious_or_unknown_languages_do_not_produce_paths(tmp_path, monkeypatch, value):
    monkeypatch.setattr(status, "_external", lambda: pytest.fail("Проверка движка не нужна"))
    report = status.ocr_status(tmp_path, {"ocr.lang": value})
    assert report["ocr_state"] == "unknown" and not report["ocr"]
    assert not list(tmp_path.iterdir())


def test_settings_and_partial_dictionary(tmp_path, languages):
    languages("rus")
    assert status.ocr_status(tmp_path, {"ocr.enabled": False})["ocr_state"] == "disabled"
    assert status.ocr_status(tmp_path, {"ocr.lang": "rus"})["ocr"]
    missing = status.ocr_status(tmp_path)
    assert not missing["ocr"] and "eng" in missing["ocr_message"]
    assert missing["ocr_languages"] == ["rus", "eng"]
    languages("eng", "deu")
    assert status.ocr_status(tmp_path)["ocr"]
    custom = status.ocr_status(tmp_path, {"ocr.lang": "deu+eng"})
    assert custom["ocr_state"] == "custom" and "deu" in custom["ocr_message"]


def test_cache_follows_file_changes_and_distinguishes_empty(tmp_path, languages, monkeypatch):
    folder = languages("rus", "eng")
    status._digest.cache_clear()
    assert status.ocr_status(tmp_path)["ocr"]
    assert status.ocr_status(tmp_path)["ocr"]
    assert status._digest.cache_info().misses == 2
    path = folder / "rus.traineddata"
    path.write_bytes(b"")
    assert status.ocr_status(tmp_path)["ocr_state"] == "empty"
    path.write_bytes(b"custom file")
    report = status.ocr_status(tmp_path)
    assert report["ocr_state"] == "custom" and "найдены" in report["ocr_message"]
    languages("rus")
    monkeypatch.setattr(status, "_available", lambda name: False)
    assert status.ocr_status(tmp_path)["ocr_state"] == "engine"


def test_external_command_does_not_confirm_language_files(tmp_path, languages, monkeypatch):
    exe = tmp_path / "Tesseract-OCR" / "tesseract.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"test")
    monkeypatch.setattr(status, "_external", lambda: exe)
    assert status.ocr_status(tmp_path)["ocr_state"] == "unknown"
    languages("rus", "eng", folder=exe.parent / "tessdata")
    assert status.ocr_status(tmp_path)["ocr"]
    prefix = languages("rus", folder=tmp_path / "prefix")
    monkeypatch.setenv("TESSDATA_PREFIX", str(prefix))
    assert not status.ocr_status(tmp_path)["ocr"]
    # При наличии полного набора в профиле загрузчик указывает его явно.
    folder = languages("rus", "eng")
    assert status.ocr_status(tmp_path)["ocr"]
    (folder / "rus.traineddata").write_bytes(b"")
    assert status.ocr_status(tmp_path)["ocr_state"] == "empty"


def test_custom_command_and_no_startup_of_engines(monkeypatch, tmp_path):
    program = tmp_path / "custom.exe"
    program.write_bytes(b"test")
    mod = SimpleNamespace(pytesseract=SimpleNamespace(tesseract_cmd=str(program)))
    monkeypatch.setitem(sys.modules, "pytesseract", mod)
    monkeypatch.setattr(status, "_available", lambda name: True)
    called = []
    monkeypatch.setattr(status.shutil, "which", lambda cmd, **kw: called.append(cmd) or cmd)
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    assert status.ocr_status(tmp_path)["ocr_state"] == "unknown"
    assert called == [str(program)]


def test_embedded_path_requires_same_existing_directory(monkeypatch, tmp_path):
    folder = tmp_path / "Языки"
    folder.mkdir()
    alias = Path(tmp_path.anchor) / "short"
    monkeypatch.setattr(status.sys, "platform", "win32")
    monkeypatch.setattr(status, "_short_name", lambda path: str(alias))
    monkeypatch.setattr(Path, "samefile", lambda a, b: False)
    assert status.embedded_path(folder) == folder
    monkeypatch.setattr(Path, "samefile", lambda a, b: a == folder and Path(b) == alias)
    assert status.embedded_path(folder) == alias
    monkeypatch.setattr(status, "_short_name", lambda path: "")
    assert status.embedded_path(folder) == folder


def test_path_warning_if_no_alias_and_skip_cloud_files(tmp_path, languages, monkeypatch):
    root = tmp_path / "Профиль"
    folder = languages("rus", "eng", folder=root / "models/tessdata")
    monkeypatch.setattr(status.sys, "platform", "win32")
    monkeypatch.setattr(status, "embedded_path", lambda path: path)
    assert status.ocr_status(root)["ocr_state"] == "path"
    info = SimpleNamespace(st_mode=0o100644, st_file_attributes=0x1000)
    monkeypatch.setattr(Path, "stat", lambda p: info)
    monkeypatch.setattr(status, "_digest", lambda *args: pytest.fail("Запрос к облачному файлу"))
    assert status._language(folder, "rus") == "offline"
