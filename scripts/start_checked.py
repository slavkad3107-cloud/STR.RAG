"""Автономный комплект Windows. Данные и обе исходные упаковки хранятся рядом с папкой запуска."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import zipfile


def checked_unpack(path: Path, expected: str, dest: Path, top: str = "") -> None:
    # Читаем и распаковываем через один дескриптор, в новую временную папку.
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise ValueError(f"{path.name} не совпадает с описью. Скачайте эту версию целиком.")
        f.seek(0)
        with zipfile.ZipFile(f) as z:
            seen = set()
            for item in z.infolist():
                name = item.filename
                parts = name.split("/")
                if (any(p in {"", ".", ".."} or p.endswith((" ", ".")) for p in parts)
                        or "\\" in name or ":" in name or name.casefold() in seen
                        or (top and (len(parts) < 2 or parts[0] != top))
                        or (not top and (len(parts) != 1 or not name.endswith(".whl")))):
                    raise ValueError(f"Недопустимый путь в архиве {path.name}.")
                seen.add(name.casefold())
            z.extractall(dest)


def _check(exe: Path, app: Path, env: dict) -> bool:
    if not exe.is_file():
        return False
    try:
        # Не загружаем настройки и проекты ради проверки библиотек.
        checks = [["scripts/check_install.py", "--launch"],
                  ["-c", "import pymupdf, pypdfium2, docx, openpyxl, yaml, numpy, PIL.Image, qdrant_client"]]
        return all(subprocess.run([str(exe), "-I", "-B", *args], cwd=app, env=env,
                                  timeout=90).returncode == 0 for args in checks)
    except (OSError, subprocess.TimeoutExpired):
        return False


def wheel_archive(kit: Path, wheels: str) -> Path:
    """Старые комплекты автономны. Новые могут использовать общий архив той же версии."""
    if not re.fullmatch("[a-f0-9]{64}", wheels):
        raise ValueError("Неверная запись о библиотеках.")
    bundled = kit / "Библиотеки_Python311_Win64.zip"
    if bundled.exists():
        return bundled
    shared = kit.parent / "Библиотеки" / (wheels + ".zip")
    if not shared.is_file():
        raise ValueError(f"Откройте папку «Библиотеки» рядом с «{kit.name}» "
                         f"и скачайте архив {shared.name} на этот компьютер.")
    return shared


def runtime(kit: Path, app: Path, wheels: str, cache: Path, env: dict) -> Path:
    from scripts.check_install import release_errors
    errors = release_errors(app)
    if errors:
        raise ValueError(errors[0])
    if not re.fullmatch("[a-f0-9]{64}", wheels):
        raise ValueError("Неверная запись о библиотеках.")
    cache.mkdir(parents=True, exist_ok=True)
    pointer = cache / f"python311-{wheels}.txt"
    if pointer.exists():
        try:
            name = pointer.read_text("ascii")
        except (OSError, UnicodeError):
            name = ""
        if re.fullmatch(r"env-[a-zA-Z0-9_-]+", name):
            previous = cache / name / "Scripts/python.exe"
            if _check(previous, app, env):
                return previous
    print("Готовлю библиотеки на этом компьютере без сети. При первом запуске это займёт несколько минут.",
          flush=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        folder = Path(tmp)
        checked_unpack(wheel_archive(kit, wheels), wheels, folder)
        venv = Path(tempfile.mkdtemp(prefix="env-", dir=cache))
        exe = venv / "Scripts/python.exe"
        offline = {k: v for k, v in env.items() if not k.startswith("PIP_")}
        offline.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
        subprocess.run([sys.executable, "-I", "-m", "venv", str(venv)], env=offline, check=True)
        subprocess.run([str(exe), "-I", "-m", "pip", "install", "--no-compile", "--no-index",
                        "--no-cache-dir", "--quiet", "--find-links", str(folder), "-r",
                        str(app / "requirements.txt"), "torch==2.6.0", "tesserocr", "sentencepiece"],
                       cwd=app, env=offline, check=True)
        subprocess.run([str(exe), "-I", "-m", "pip", "check"], cwd=app, env=offline, check=True)
        if not _check(exe, app, env):
            raise RuntimeError("Новая среда не прошла проверку. Старый набор оставлен на месте.")
        tmp_pointer = folder / "chosen.txt"
        tmp_pointer.write_text(venv.name, "ascii")
        os.replace(tmp_pointer, pointer)
        return exe


def prepare(kit: Path, work: Path, expected: str, *, review: bool = False,
            interactive: bool = False) -> tuple[Path, Path, dict]:
    meta = json.loads((kit / "Поставка.json").read_bytes())
    version = meta["version"]
    if version != expected or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Проверьте номер выпуска в описи.")
    top = "STR.RAG-v" + version
    checked_unpack(kit / (top + ".zip"), meta["archive"], work, top)
    app = work / top
    if json.loads((app / "RELEASE.json").read_bytes())["version"] != version:
        raise ValueError("Ожидалась другая версия. Сверьте номер на ярлыке.")
    spec = meta.get("review") if review else meta
    if not isinstance(spec, dict) or not spec.get("profile"):
        raise ValueError("Для этого комплекта не настроена папка данных для сверки.")
    profile = kit.parent / ("Сверка СтройРАГ" if review else "Данные СтройРАГ")
    # При обрыве projects.json может отсутствовать. Сначала проверяем метку установки.
    sys.path.insert(0, str(app))
    _profile_marker(profile, spec["profile"])
    from pmoos.core.transfer_recovery import on_start
    on_start(profile, interactive and not review)
    profile_check(profile, spec["profile"])
    if review:
        if spec["profile"] == meta.get("profile"):
            raise ValueError("Для сверки необходим отдельный профиль.")
        print("Проверяю объект, замечания и исходные файлы в папке сверки…", flush=True)
    env = dict(os.environ, PMOOS_DATA_DIR=str(profile), PYTHONDONTWRITEBYTECODE="1",
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONIOENCODING="utf8")
    cache = Path(os.environ["LOCALAPPDATA"]) / "STRRAG" / "runtime"
    if review:
        env["STRRAG_LOCAL_ONLY"] = "1"
    exe = runtime(kit, app, meta["wheels"], cache, env)
    profile_check(profile, spec["profile"])
    env.pop("STRRAG_REVIEW_PROJECT", None)
    env.pop("STRRAG_REVIEW_MANIFEST", None)
    if review:
        from pmoos.core.review_profile import review_check
        env.update(STRRAG_REVIEW_PROJECT=review_check(profile, spec),
                   STRRAG_REVIEW_MANIFEST=spec["manifest"])
    return app, exe, env


def _profile_marker(profile: Path, expected: str) -> None:
    marker = profile / "Профиль.txt"
    if (not marker.is_file() or not isinstance(expected, str) or not expected.strip()
            or marker.read_text("utf8").strip() != expected):
        raise ValueError(f"Рабочий профиль не найден или отличается. Проверьте папку «{profile.name}» "
                         "рядом с папкой запуска. Новая пустая база не создана.")


def profile_check(profile: Path, expected: str) -> None:
    from pmoos.paths import require_ready
    _profile_marker(profile, expected)
    require_ready(profile)
    # При потере реестра имеющиеся объекты нельзя показывать как пустой список.
    projects = profile / "projects"
    if projects.is_dir() and any(projects.iterdir()) and not (profile / "projects.json").is_file():
        raise ValueError("Есть папки объектов, но недоступен projects.json. Дождитесь синхронизации всего профиля.")
    for name in ("config.yaml", "projects.json"):
        path = profile / name
        if path.exists():
            path.read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected", required=True, help="номер версии, указанный на ярлыке")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--review", action="store_true", help="открыть подготовленную копию для сверки")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 11) or struct.calcsize("P") != 8 or os.name != "nt":
        raise RuntimeError("Для этого автономного комплекта нужен Python 3.11 x64 на Windows.")
    if args.port is None:
        args.port = 8895 if args.review else 8875
    if not 1 <= args.port <= 65526:
        raise ValueError("Укажите порт в диапазоне от 1 до 65526.")
    kit = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="STRRAG-") as work:
        app, exe, env = prepare(kit, Path(work), args.expected, review=args.review,
                                interactive=not (args.check or args.no_browser))
        print(f"Проверен {app.name}. Профиль {env['PMOOS_DATA_DIR']}", flush=True)
        if args.check:
            return 0
        args_server = [str(exe), "-I", "-B", "-X", "utf8", "app/gui/server.py", "--port", str(args.port)]
        if args.no_browser:
            args_server.append("--no-browser")
        return subprocess.call(args_server, cwd=app, env=env)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile, ValueError, KeyError, TypeError) as e:
        print(f"СтройРАГ не запущен. {e}\nПроверьте доступность файлов комплекта и профиля рядом с папкой запуска.")
        raise SystemExit(1)
