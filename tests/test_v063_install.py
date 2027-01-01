"""Установка без сети, замена OCR и выпуск. Только временные каталоги и фиктивные данные."""
import hashlib
import io
import os
import subprocess
import zipfile
from pathlib import Path

import pytest

import setup_models as models
from pmoos.paths import data_root
from scripts import build_release, check_install, install_runtime


@pytest.fixture
def languages(monkeypatch):
    files = {"rus": b"test-rus", "eng": b"test-eng"}
    monkeypatch.setattr(models, "OCR_HASHES", {n: hashlib.sha256(b).hexdigest() for n, b in files.items()})

    def fake_open(url, timeout):
        assert url.startswith(models.OCR_BASE)
        return io.BytesIO(files[Path(url).stem])
    monkeypatch.setattr(models.urllib.request, "urlopen", fake_open)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    return files


def test_ocr_offline_and_idempotent(languages, monkeypatch):
    assert models.main(["--ocr-only", "--skip-download"]) == 1
    directory = models.setup_ocr()
    assert directory == data_root() / "models" / "tessdata"
    monkeypatch.setattr(models.urllib.request, "urlopen", lambda *a, **k: pytest.fail("вызов сети"))
    assert models.main(["--ocr-only", "--skip-download"]) == 0
    assert models.main(["--ocr-only"]) == 0
    monkeypatch.setattr(models, "verify_models", lambda: None)
    monkeypatch.setattr(models, "download_all", lambda *a: pytest.fail("вызов сети"))
    assert models.main(["--with-ocr", "--skip-download"]) == 0


@pytest.mark.parametrize("failure", ["checksum", "rename"])
def test_ocr_failed_update_retains_original_files(failure, languages, monkeypatch):
    dest = data_root() / "models" / "tessdata"
    dest.mkdir(parents=True)
    for lang in languages:
        (dest / f"{lang}.traineddata").write_bytes(b"old")
    if failure == "checksum":
        languages["eng"] += b"broken"
    else:
        replace = os.replace
        def fail_once(src, dst):
            if Path(dst) == dest / "eng.traineddata" and Path(src).parent.parent == dest:
                raise PermissionError("отказ")
            return replace(src, dst)
        monkeypatch.setattr(os, "replace", fail_once)
    assert models.main(["--ocr-only"]) == 1
    for lang in languages:
        assert (dest / f"{lang}.traineddata").read_bytes() == b"old"


def test_check_versions_and_requirements_hash(tmp_path, monkeypatch):
    path = tmp_path / "requirements.txt"
    path.write_bytes(b"pymupdf==1.26.7\r\npython-docx>=1.1  # comments\r\n")
    before = check_install.requirements_digest(path)
    path.write_bytes(b"python-docx>=1.1\npymupdf==1.26.7\n")
    assert check_install.requirements_digest(path) == before
    versions = {"torch": "2.6.0+cpu", "pymupdf": "1.26.7", "python-docx": "1.2"}
    modules = {"torch", "fitz", "docx"}
    monkeypatch.setattr(check_install.metadata, "version", versions.__getitem__)
    monkeypatch.setattr(check_install.importlib.util, "find_spec", lambda name: name if name in modules else None)
    assert check_install.dependency_errors(path) == []
    versions["pymupdf"] = "1.27.0"
    modules.remove("docx")
    errors = check_install.dependency_errors(path)
    assert len(errors) == 2 and "docx" in errors[0] and "1.27.0" in errors[1]


def test_previous_docx_without_comments_is_rejected(monkeypatch):
    def version(name):
        if name == "python-docx":
            return "1.1.2"
        raise check_install.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(check_install.metadata, "version", version)
    errors = check_install.dependency_errors(check_install.ROOT / "requirements.txt")
    assert any("python-docx" in e and "1.1.2" in e for e in errors)


def test_offline_wheelhouse_does_not_inherit_network_settings(tmp_path, monkeypatch):
    wheels = tmp_path / "wheelhouse"
    wheels.mkdir()
    (wheels / "fake.whl").touch()
    monkeypatch.setenv("PIP_FIND_LINKS", "https://invalid.invalid")
    monkeypatch.setenv("PIP_INDEX_URL", "https://invalid.invalid")

    def subprocess_mock(args, env, cwd):
        assert "--worker" in args
        assert "PIP_INDEX_URL" not in env and "PIP_FIND_LINKS" not in env
        assert env["HF_HUB_OFFLINE"] == env["PIP_NO_INDEX"] == env["STRRAG_OFFLINE_INSTALL"] == "1"
        assert Path(env["STRRAG_WHEELHOUSE"]) == wheels
        assert env["STRRAG_PACKAGES_ONLY"] == "1"
        assert env["STRRAG_REUSE"] == "0"
        return subprocess.CompletedProcess(args, 0)
    monkeypatch.setattr(subprocess, "run", subprocess_mock)
    assert install_runtime.update(tmp_path, offline=True, packages_only=True) == 0


def test_failed_first_venv_does_not_block_retry(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        (tmp_path / "venv").mkdir()
        return 1
    monkeypatch.setattr(install_runtime, "_run_worker", fail)
    assert install_runtime.update(tmp_path) == 1
    assert not (tmp_path / "venv").exists()
    assert list((tmp_path / "_runtime_history").glob("incomplete_*"))


@pytest.mark.parametrize("code", [0, 1])
def test_runtime_rolls_back_without_touching_data(tmp_path, monkeypatch, code):
    venv = tmp_path / "venv"
    venv.mkdir()
    cfg = venv / "pyvenv.cfg"
    cfg.write_bytes(b"old")
    data = tmp_path / "projects.json"
    data.write_bytes(b"test data")

    def worker(reuse, offline, **kwargs):
        assert not reuse and not offline
        venv.mkdir()
        cfg.write_bytes(b"new")
        return code
    monkeypatch.setattr(install_runtime, "_environment_ok", lambda path: False)
    monkeypatch.setattr(install_runtime, "_run_worker", worker)
    assert install_runtime.update(tmp_path) == code
    if code == 0:
        assert cfg.read_bytes() == b"new"
        # Здесь имитируются обе установки. Запуск резервного Python проверяется отдельно.
        monkeypatch.setattr(install_runtime, "_check_previous", lambda previous: None)
        install_runtime.rollback(tmp_path)
    assert cfg.read_bytes() == b"old"
    assert data.read_bytes() == b"test data"


def test_offline_never_installs_packages(tmp_path, monkeypatch):
    monkeypatch.setattr(install_runtime, "_run_worker", lambda *a, **k: pytest.fail("установка"))
    with pytest.raises(RuntimeError, match="автономном"):
        install_runtime.update(tmp_path, offline=True)
    assert not list(tmp_path.iterdir())
    venv = tmp_path / "venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_bytes(b"old")
    monkeypatch.setattr(install_runtime, "_environment_ok", lambda path: False)
    with pytest.raises(RuntimeError, match="автономном"):
        install_runtime.update(tmp_path, offline=True)
    assert list(tmp_path.iterdir()) == [venv]
    monkeypatch.setattr(install_runtime, "_environment_ok", lambda path: True)
    monkeypatch.setattr(install_runtime, "_run_worker", lambda reuse, offline, **kw: 0 if reuse and offline else 1)
    assert install_runtime.update(tmp_path, offline=True) == 0


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe")
def test_offline_bat_empty_profile(tmp_path):
    env = dict(os.environ, PMOOS_DATA_DIR=str(tmp_path), PYTHONHOME=str(tmp_path / "old-python"),
               PYTHONPATH=str(tmp_path / "old-modules"))
    result = subprocess.run(["cmd.exe", "/d", "/c", "install.bat", "--offline"], env=env,
                            cwd=install_runtime.ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    assert result.returncode == 1
    assert "автономном" in result.stdout.decode("utf-8", "replace")
    assert not (tmp_path / "venv").exists()


def test_release_integrity_includes_new_runtime_files(tmp_path, monkeypatch):
    monkeypatch.setenv("STRRAG_RELEASES_DIR", str(tmp_path / "releases"))
    for private in ["qdrant/meta.json", "projects/Один/answers.json", "projects.json", ".env.old", "config.yaml",
                    "out/том.docx", "tmp_uploads/отчёт.docx", "backup/config.old.yaml", "data/config.old.yaml",
                    "объект.xlsx", "app/.env.bak", "wheelhouse/files.whl", "app/gui/tmp_uploads/old.html"]:
        assert not build_release._keep(Path(private))
    folder = build_release.build()
    assert not check_install.release_errors(folder)
    archive = folder.parent / (folder.name + ".zip")
    with zipfile.ZipFile(archive) as data:
        for path in ["scripts/install_runtime.py", "scripts/check_install.py", "pmoos/core/local_ai.py",
                     "pmoos/organization_names.py", "pmoos/table_refs.py", "pmoos/pipeline/value_units.py",
                     "pmoos/output/manual_review.py", "pmoos/output/docx_compare.py",
                     "pmoos/output/returned_docx.py", "pmoos/output/issue_package.py",
                     "pmoos/output/issue_register.py", "pmoos/output/issue_volumes.py",
                     "pmoos/output/issue_attachments.py", "pmoos/output/issue_sources.py", "MANIFEST.sha256"]:
            assert data.read(f"{folder.name}/{path}") == (folder / path).read_bytes()
    saved = archive.read_bytes()
    (folder / "pmoos/core/local_ai.py").write_bytes(b"changed")
    assert "local_ai.py" in check_install.release_errors(folder)[0]
    monkeypatch.setattr(build_release, "bat_lf_problems", lambda folder: ["broken.bat"])
    with pytest.raises(SystemExit):
        build_release.build()
    assert (folder / "pmoos/core/local_ai.py").read_bytes() == b"changed"
    assert archive.read_bytes() == saved
