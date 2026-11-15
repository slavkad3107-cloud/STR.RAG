# -*- coding: utf-8 -*-
"""v0.62: сборка выпуска — без копий файла ключей, с описанием своей версии, без старых резюме."""
import importlib.util
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _mod():
    spec = importlib.util.spec_from_file_location("build_release_v062", ROOT / "scripts" / "build_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_env_copies_never_shipped():
    m = _mod()
    for name in (".env", ".env.bak", ".env.backup-2026-07-26", ".env.local", ".ENV.old"):
        assert not m._keep(Path(name)), name
    assert m._keep(Path(".env.example"))
    assert m._keep(Path("pmoos/config.py"))
    assert not m._keep(Path("pmoos/__pycache__/config.cpython-311.pyc"))


def test_release_has_own_summary_and_no_stale_ones(tmp_path, monkeypatch):
    m = _mod()
    show = tmp_path / "витрина"
    rel = show / "releases"
    rel.mkdir(parents=True)
    summ = show / f"РЕЗЮМЕ_v{m.__version__}.md"
    summ.write_text("# что нового\n", encoding="utf-8")
    monkeypatch.setenv("STRRAG_RELEASES_DIR", str(rel))
    folder = m.build()
    assert folder == rel / f"STR.RAG-v{m.__version__}"
    assert (folder / "СТРОЙРАГ.bat").is_file()
    assert (folder / summ.name).read_text(encoding="utf-8") == "# что нового\n"
    # старые резюме (v0.17–v0.34) в выпуск больше не едут
    stale = [p.name for p in folder.glob("РЕЗЮМЕ_*.md") if p.name != summ.name]
    assert stale == [], stale
    names = zipfile.ZipFile(rel / f"STR.RAG-v{m.__version__}.zip").namelist()
    assert f"STR.RAG-v{m.__version__}/{summ.name}" in names
    assert not [n for n in names if "/.env" in n and not n.endswith(".env.example")]
    assert not [n for n in names if n.endswith(".pyc")]
    # повторная сборка без резюме: прежний файл описания не остаётся висеть устаревшим
    summ.unlink()
    m.build()
    assert not (folder / summ.name).exists()
