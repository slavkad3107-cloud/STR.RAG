# -*- coding: utf-8 -*-
"""Собрать нумерованный релиз STR.RAG в releases/STR.RAG-v{версия}/ (+ .zip).

Как в ЭКО.DOC: каждая версия — ОТДЕЛЬНАЯ ПАПКА С НОМЕРОМ в имени
(releases/STR.RAG-vX.Y.Z), из которой и запускают приложение — так всегда видно,
какая версия у тебя. Рядом кладётся такой же .zip (для переноса/архива).
Версия берётся из pmoos/__init__.__version__ — имя всегда совпадает с кодом.

venv НЕ копируется: он общий (%USERPROFILE%\\.pmoos-rag\\venv) и СТРОЙРАГ.bat находит
его сам — поэтому папка релиза лёгкая (только код).

Проверка — python scripts/build_release.py
Поставка — python scripts/build_release.py --runtime
   либо:  собрать_релиз.bat                       (двойным кликом)

В релиз НЕ кладём мусор и приватное: __pycache__, .git, venv, кэши, ключи.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

APP = Path(__file__).resolve().parent.parent   # папка приложения (где pmoos/)
sys.path.insert(0, str(APP))
from pmoos import __version__, __codename__     # noqa: E402
from scripts.check_install import STAMP, conflict_errors, receipt, release_errors  # noqa: E402

# Поставляем только исходники и штатные ресурсы. Имя случайного документа,
# копии ключей или выгрузки может быть любым, чёрного списка недостаточно.
SOURCE_DIRS = {"app", "modules", "pmoos", "scripts", "tests"}
ROOT_FILES = {
    ".env.example", ".gitattributes", ".gitignore", "README.md", "config.example.yaml",
    "docker-compose.yml", "install.bat", "install.sh", "requirements-dev.txt",
    "requirements.txt", "run.sh", "run_module.bat", "run_tests.bat", "setup_models.py",
    "СТРОЙРАГ.bat", "база_в_облако.bat", "база_из_облака.bat", "собрать_релиз.bat",
}
DATA_FILES = {"data/normatives.yaml", "data/entities/equipment.yaml",
              "data/entities/pollutants.yaml", "data/entities/waste.yaml"}
SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv", "pip-cache", "releases",
             ".pytest_cache", ".ruff_cache", "models", "_runtime_history",
             ".pmoos-rag", "projects", "qdrant", "exports", ".hf", ".cache", "wheelhouse",
             "out", "tmp_uploads", "corr_sources", "remarks", "backup", "_trash"}


def _keep(p: Path) -> bool:
    if any(part.lower() in SKIP_DIRS for part in p.parts):
        return False
    if len(p.parts) == 1:
        return p.name in ROOT_FILES
    if p.name.startswith("."):
        return False
    if p.as_posix() in DATA_FILES:
        return True
    if p.parts[:2] == ("app", "gui") and p.suffix in {".html", ".js", ".css", ".svg", ".png"}:
        return True
    return p.parts[0] in SOURCE_DIRS and p.suffix == ".py"


def _destination():
    """Временные файлы и блокировки остаются на локальном диске."""
    import os
    value = os.environ.get("STRRAG_RELEASES_DIR", "").strip()
    if value:
        dest = Path(value).absolute()
        if dest.name != "releases":
            dest /= "releases"
    elif APP.name == "Код" and (APP.parent / "Проверки").is_dir():
        dest = APP.parent / "Проверки" / "Сборки" / "releases"
    else:
        dest = APP / "releases"
    # Проверить до mkdir и file_lock. Витрина может быть junction в облако.
    resolved = dest.resolve()
    for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        cloud = os.environ.get(key)
        if cloud and resolved.is_relative_to(Path(cloud).resolve()):
            raise SystemExit("Для сборки укажите локальную папку вне OneDrive.")
    if any(part.casefold() == "onedrive" for part in resolved.parts) or (
            os.name == "nt" and resolved != Path(os.path.abspath(dest))):
        raise SystemExit("Путь сборки ведёт через ссылку или OneDrive. Выберите локальную папку.")
    return resolved


def _tracked():
    """Ограничить поставку файлами индекса Git, включая добавленные в текущую проверку."""
    if not (APP / ".git").exists():
        return None
    import subprocess
    try:
        raw = subprocess.check_output(["git", "ls-files", "-z", "--cached"], cwd=APP)
        names = {Path(x.decode("utf8")) for x in raw.split(b"\x00") if x}
    except (OSError, UnicodeError, subprocess.CalledProcessError) as exc:
        raise SystemExit("Не удалось прочитать список исходников Git.") from exc
    if not names:
        raise SystemExit("Пустой список файлов в Git.")
    return names


def build(*, runtime=False) -> Path:
    rel_dir = _destination()
    showcase = rel_dir.parent
    rel_dir.mkdir(parents=True, exist_ok=True)
    top = f"STR.RAG-v{__version__}"
    folder = rel_dir / top                 # РАСПАКОВАННАЯ папка релиза (запускать из неё)
    zip_out = rel_dir / f"{top}.zip"        # zip рядом (перенос/архив)

    # При повторной сборке сохраняем и папку, и соответствующий ей архив.
    # Одиночный ZIP может быть последней исправной копией после синхронизации.
    from pmoos.core.filelock import file_lock
    with file_lock(rel_dir / (top + ".lock"), timeout=2, what="сборка выпуска"):
        with tempfile.TemporaryDirectory(prefix="_build-", dir=rel_dir) as work:
            staged = Path(work) / top
            archive = Path(work) / zip_out.name
            count = _stage(showcase, staged, archive, runtime=runtime)
            old = None
            if folder.exists() or zip_out.exists():
                if not folder.is_dir() or not zip_out.is_file() or release_errors(folder):
                    raise SystemExit("Предыдущий выпуск неполный или изменён. Сохраните его, выберите другую папку сборки.")
                _verify_zip(folder, zip_out)
                old = Path(tempfile.mkdtemp(prefix="_previous-", dir=rel_dir)) / top
                folder.rename(old)
                try:
                    zip_out.rename(old.parent / zip_out.name)
                except OSError:
                    old.rename(folder)
                    raise
            try:
                staged.rename(folder)
                try:
                    _publish_zip(archive, zip_out)
                except OSError:
                    folder.rename(staged)
                    raise
            except OSError as exc:
                if old is not None:
                    try:
                        if folder.exists() or zip_out.exists():
                            raise FileExistsError("Путь снова занят")
                        old.rename(folder)
                        try:
                            _publish_zip(old.parent / zip_out.name, zip_out)
                        except OSError:
                            folder.rename(old)
                            raise
                    except OSError as restore:
                        raise SystemExit(f"Сборка остановлена. Проверьте прежний выпуск в {old.parent}. "
                                         f"Ошибка возврата: {restore}") from exc
                raise
    size_mb = zip_out.stat().st_size / 2**20
    print(f"Собран релиз v{__version__} «{__codename__}» ({count} файлов):")
    print(f"  папка (запускать отсюда): {folder}\\СТРОЙРАГ.bat")
    print(f"  архив (перенос):          {zip_out.name}  ({size_mb:.1f} МБ)")
    if old is not None:
        print(f"  прежняя сборка:           {old}")
    return folder


def _stage(showcase: Path | None, folder: Path, zip_out: Path, *, runtime=False) -> int:
    top = folder.name
    conflicts = conflict_errors(APP)
    if conflicts:
        raise SystemExit("Проверьте исходники перед сборкой. " + "\n".join(conflicts[:8]))
    candidates = (APP / name for name in sorted(ROOT_FILES | DATA_FILES))
    sources = (p for d in sorted(SOURCE_DIRS) for p in (APP / d).rglob("*"))
    files = [p for p in sorted([*candidates, *sources])
             if p.is_file() and not p.is_symlink() and _keep(p.relative_to(APP))]

    tracked = _tracked()
    if runtime and tracked is None:
        raise SystemExit("Для публикации нужен проверенный состав Git.")
    if tracked is not None:
        files = [p for p in files if p.relative_to(APP) in tracked]
    if runtime:
        exclude = {"run_tests.bat", "requirements-dev.txt", ".gitignore", ".gitattributes"}
        files = [p for p in files if p.relative_to(APP).parts[0] != "tests" and p.name not in exclude]
    if any(not p.resolve().is_relative_to(APP) for p in files):
        raise SystemExit("Файл выпуска ведёт за пределы исходников.")

    # Занятые файлы копируем с повторами.
    import time as _t
    expected: set[Path] = set()
    failed: list[str] = []
    for p in files:
        rel = p.relative_to(APP)
        expected.add(rel)
        dst = folder / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(4):
            try:
                shutil.copy2(p, dst)
                break
            except (PermissionError, OSError):
                _t.sleep(0.4)          # файл занят синхронизацией — подождём
        else:
            failed.append(str(rel))

    # 2а) описание ЭТОЙ версии (РЕЗЮМЕ_vX.Y.Z.md лежит в витрине) — в папку выпуска:
    #     старые резюме из репозитория убраны (v0.62), а «что нового» должно лежать
    #     рядом с пускачом. Нет файла — выпуск собирается без него (не ошибка).
    summary = (showcase / f"РЕЗЮМЕ_v{__version__}.md") if showcase else None
    if summary is not None and summary.is_file():
        try:
            shutil.copy2(summary, folder / summary.name)
            expected.add(Path(summary.name))
        except OSError as e:
            print(f"  [!] описание версии не скопировано: {e}")
            summary = None
    else:
        summary = None
    # 3) ПРОВЕРКА ЦЕЛОСТНОСТИ: релиз без этих файлов не запустится
    must = ["app/gui/server.py", "app/gui/index.html", "pmoos/__init__.py",
            "СТРОЙРАГ.bat", "install.bat", "setup_models.py", "requirements.txt",
            "scripts/check_install.py", "scripts/install_runtime.py", ".env.example",
            "config.example.yaml", "pmoos/paths.py", "pmoos/projects.py",
            "pmoos/core/local_ai.py", "pmoos/organization_names.py", "pmoos/table_refs.py",
            "pmoos/index/safe_reindex.py",
            "pmoos/output/manual_review.py",
            "pmoos/output/docx_compare.py", "pmoos/output/returned_docx.py",
            "pmoos/output/issue_volumes.py", "pmoos/output/issue_package.py",
            "pmoos/output/issue_register.py",
            "pmoos/output/issue_attachments.py", "pmoos/output/issue_sources.py",
            "pmoos/output/source_review.py", "pmoos/output/source_page.py",
            "pmoos/pipeline/source_context.py",
            "pmoos/output/working_copy.py", "pmoos/output/volume_origin.py",
            "pmoos/pipeline/reask.py", "pmoos/pipeline/supplement_index.py", "pmoos/ingest/supplements.py",
            "pmoos/pipeline/supplement_search.py",
            "pmoos/pipeline/value_units.py", "pmoos/ingest/loaders.py",
            "pmoos/output/uprza_import.py", *sorted(DATA_FILES)]
    missing = [m for m in must if not (folder / m).exists()]
    if missing or failed:
        print("ОШИБКА СБОРКИ: релиз НЕПОЛНЫЙ.")
        if missing:
            print("  нет обязательных файлов:", ", ".join(missing))
        if failed:
            print("  не скопировались (заняты):", ", ".join(failed[:8]))
        print("  Закройте приложение/подождите синхронизации OneDrive и повторите.")
        raise SystemExit(2)
    # 3а) D-12: bat/cmd — только CRLF (с LF cmd.exe режет строки: install.bat из архива не работал)
    lf_bats = bat_lf_problems(folder)
    if lf_bats:
        print("ОШИБКА СБОРКИ: в bat-файлах переводы строк LF, нужен CRLF:", ", ".join(lf_bats))
        print("  Пересохраните их с переводами строк Windows (CRLF) и соберите снова.")
        raise SystemExit(2)

    # В архив попадают ровно проверенные копии. Исходники могут уже измениться.
    manifest = Path("MANIFEST.sha256")
    (folder / manifest).write_text("".join(
        f"{hashlib.sha256((folder / p).read_bytes()).hexdigest()}  {p.as_posix()}\n"
        for p in sorted(expected)
    ), encoding="utf-8")
    expected.add(manifest)
    (folder / STAMP).write_bytes(receipt(__version__, (folder / manifest).read_bytes()))
    expected.add(Path(STAMP))
    problems = release_errors(folder)
    if problems:
        raise SystemExit("Проверка выпуска не пройдена. " + "\n".join(problems[:8]))
    # Время выгрузки из Git и дата синхронизации не меняют архив.
    with zipfile.ZipFile(zip_out, "w") as z:
        for rel in sorted(expected, key=lambda x: x.as_posix()):
            info = zipfile.ZipInfo(f"{top}/{rel.as_posix()}", (1980, 1, 1, 0, 0, 0))
            info.create_system = 0
            info.external_attr = 0x20
            z.writestr(info, (folder / rel).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    _verify_zip(folder, zip_out)
    return len(expected)


def _publish_zip(staged: Path, dest: Path):
    # На Windows rename не замещает файл, внезапно появившийся из облака.
    if sys.platform == "win32":
        staged.rename(dest)
    else:
        import os
        os.link(staged, dest)
        staged.unlink()


def _verify_zip(folder: Path, archive: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as z:
            local = {f"{folder.name}/{p.relative_to(folder).as_posix()}": p
                     for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
            if (len(z.namelist()) == len(local) and set(z.namelist()) == set(local)
                    and all(z.read(name) == path.read_bytes() for name, path in local.items())):
                return
    except (OSError, zipfile.BadZipFile, RuntimeError) as e:
        raise SystemExit(f"Архив не прочитан. Поставку не заменяю. {e}") from e
    raise SystemExit("Архив и папка не совпадают. Сохраните обе копии отдельно.")


def bat_lf_problems(root: Path) -> list[str]:
    """D-12: .bat/.cmd в папке выпуска, где не каждый перевод строки — CRLF."""
    bad = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in (".bat", ".cmd"):
            data = p.read_bytes()
            if data.count(b"\n") != data.count(b"\r\n"):
                bad.append(p.relative_to(root).as_posix())
    return bad


if __name__ == "__main__":
    try:
        import argparse
        parser = argparse.ArgumentParser(description="Сборка локального выпуска")
        parser.add_argument("--runtime", action="store_true", help="поставка без тестовых файлов")
        build(runtime=parser.parse_args().runtime)
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f"Сборка остановлена. Проверьте доступность папки и архивов. {exc}") from exc
