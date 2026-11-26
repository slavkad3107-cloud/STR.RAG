"""Общая настройка тестов: корень репозитория в sys.path, чтобы `import pmoos`
работал при запуске pytest из любой папки (в т.ч. двойным кликом run_tests.bat).

Плюс ИЗОЛЯЦИЯ КАТАЛОГА ДАННЫХ: каждый тест работает в своей временной папке,
поэтому прогон тестов физически не может испортить рабочие config.yaml, .env,
provider_health.json и базу пользователя.
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


# ───────── настоящий каталог данных пользователя: тесты не должны его ни читать, ни менять (v0.63, проверка R_D) ─────────
# Три слоя. (1) Каталог данных временный уже на время импорта и сбора тестов: раньше модули при импорте читали настоящий
# (pmoos.config загружал в окружение тестов ключи из настоящего .env, pmoos.entities запоминал настоящий путь).
# (2) Обращение к настоящему каталогу из процесса тестов — исключение на месте: изоляцию нельзя снять ни
# monkeypatch.undo(), ни monkeypatch.delenv("PMOOS_DATA_DIR"), ни пустым значением переменной. (3) «Сторож»: снимок
# настоящего каталога (только списки: имена, время, размер) в начале и в конце прогона; изменилось — прогон падает и
# называет, что изменилось (ловит и дочерние процессы, запущенные тестом без PMOOS_DATA_DIR).
def _norm(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


_REAL_DIRS = [_norm(Path.home() / ".pmoos-rag")]
if os.environ.get("PMOOS_DATA_DIR", "").strip():
    _REAL_DIRS.append(_norm(Path(os.environ["PMOOS_DATA_DIR"].strip()).expanduser()))
_SESSION_DIR = tempfile.mkdtemp(prefix="pmoos-tests-")
os.environ["PMOOS_DATA_DIR"] = _SESSION_DIR         # (1) до первого import pmoos

import pmoos.paths as _paths  # noqa: E402 — после подмены каталога данных

_orig_data_root = _paths.data_root


def _guarded_data_root():
    """(2) data_root() для тестов: настоящий каталог данных — исключение (другие модули получают эту же функцию:
    conftest импортируется раньше них и подменяет имя в pmoos.paths)."""
    env = os.environ.get("PMOOS_DATA_DIR", "").strip()
    root = Path(env).expanduser() if env else (Path.home() / ".pmoos-rag")
    if _norm(root) in _REAL_DIRS:
        raise RuntimeError(
            f"ТЕСТ ВЫШЕЛ ИЗ ПЕСОЧНИЦЫ: каталог данных указывает на настоящий каталог пользователя ({root}). "
            f"Переменная PMOOS_DATA_DIR снята или пуста (monkeypatch.delenv / setenv('')). Тест должен работать во "
            f"временной папке: используйте monkeypatch.setenv('PMOOS_DATA_DIR', str(tmp_path))")
    return _orig_data_root()


_paths.data_root = _guarded_data_root

_SKIP_TOP = ("venv", "models", "pip-cache")          # не данные программы (и слишком велики для списка)
_WATCH = ("projects", "qdrant/collection", "qdrant/meta.json", "projects.json", "config.yaml")
_SUSPECTS: list = []                                 # тесты, во время которых изменился настоящий каталог


def _stat(p):
    try:
        s = os.stat(p)
        return (s.st_mtime_ns, -1 if os.path.isdir(p) else s.st_size)
    except OSError:
        return None


def _listing(d, depth):
    out = {}
    try:
        with os.scandir(d) as it:
            for e in it:
                out[e.path] = _stat(e.path)
                if depth > 0 and e.is_dir(follow_symlinks=False):
                    out.update(_listing(e.path, depth - 1))
    except OSError:
        pass
    return out


def _real_snapshot() -> dict:
    """Снимок настоящего каталога данных ТОЛЬКО чтением списков: верхний уровень, объекты и их файлы, база."""
    snap = {}
    for base in _REAL_DIRS:
        if not os.path.isdir(base):
            snap[base] = None
            continue
        try:
            with os.scandir(base) as it:
                for e in it:
                    if e.name in _SKIP_TOP or e.name.startswith(("_wt_", "_проверка")):
                        continue
                    snap[e.path] = _stat(e.path)
        except OSError:
            pass
        snap.update(_listing(os.path.join(base, "projects"), 2))
        snap.update(_listing(os.path.join(base, "qdrant"), 2))
        snap.update(_listing(os.path.join(base, "_trash"), 0))
    return snap


def _real_signature() -> tuple:
    """Дешёвый признак для каждого теста (несколько stat): появились/исчезли объекты, коллекции, сменились списки."""
    return tuple(_stat(os.path.join(base, *rel.split("/"))) for base in _REAL_DIRS for rel in _WATCH)


def pytest_sessionstart(session):
    session.config._pmoos_real_before = _real_snapshot()


def pytest_sessionfinish(session, exitstatus):
    before = getattr(session.config, "_pmoos_real_before", None)
    shutil.rmtree(_SESSION_DIR, ignore_errors=True)
    if before is None:
        return
    after = _real_snapshot()
    diff = ([f"ПОЯВИЛОСЬ: {k}" for k in sorted(set(after) - set(before))]
            + [f"ИСЧЕЗЛО: {k}" for k in sorted(set(before) - set(after))]
            + [f"ИЗМЕНИЛОСЬ: {k}" for k in sorted(set(before) & set(after)) if before[k] != after[k]])
    session.config._pmoos_real_diff = diff
    if diff:
        session.exitstatus = 1                       # прогон считается проваленным


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    diff = getattr(config, "_pmoos_real_diff", None)
    if not diff:
        return
    tr = terminalreporter
    tr.section("ТЕСТЫ ИЗМЕНИЛИ НАСТОЯЩИЙ КАТАЛОГ ДАННЫХ ПОЛЬЗОВАТЕЛЯ", sep="!", red=True, bold=True)
    tr.line("За время прогона изменился настоящий каталог данных (не временная папка тестов):", red=True)
    for line in diff[:40]:
        tr.line("  " + line, red=True)
    if len(diff) > 40:
        tr.line(f"  … и ещё {len(diff) - 40}", red=True)
    if _SUSPECTS:
        tr.line("Изменение замечено во время тестов: " + ", ".join(_SUSPECTS[:20]), red=True)
    tr.line("Причина — тест (или запущенный им процесс) работал без PMOOS_DATA_DIR, либо во время прогона работала "
            "сама программа. Проверьте перечисленное и уберите лишнее.", red=True)


@pytest.fixture(autouse=True)
def _isolate_data_dir(tmp_path_factory):
    """PMOOS_DATA_DIR → своя временная папка на каждый тест.
    Тест может переопределить её своим monkeypatch.setenv — это нормально.

    v0.63 (круг 3): подмена ставится СВОИМ MonkeyPatch, а не общим monkeypatch теста. Раньше вызов monkeypatch.undo()
    в теле теста снимал и её — остаток теста работал с настоящим каталогом данных пользователя (так в нём появлялись
    пустые папки «БЕЗ», «Д18б», а 26.11.2026 — объект «Пусто2» с коллекцией в настоящей базе)."""
    d = tmp_path_factory.mktemp("pmoos-data")
    mp = pytest.MonkeyPatch()
    mp.setenv("PMOOS_DATA_DIR", str(d))
    sig = _real_signature()
    try:
        yield d
    finally:
        mp.undo()
        if _real_signature() != sig:                 # «сторож»: кто именно — назовёт итог прогона
            _SUSPECTS.append(os.environ.get("PYTEST_CURRENT_TEST", "?").split(" ")[0])


# v0.62 (A-10, доработка по проверке R_A): пусковой комплекс тома берётся из его ТИТУЛА (volumes.pk_scheme — по кэшу
# страниц проекта), а не из последней цифры номера тома. Прежние тесты строят синтетические тома Опочки без титульных
# страниц — им дана таблица ПК по титулам настоящей Опочки (сверено по кэшу страниц проекта ОПОЧКА-ПРОВЕРКА: ПОС.СВСУ1
# 5.1.1.2, ПОС3.1 5.3.1.2, ТКР.ИС 3.2.1.2, ТСОДД 3.8.2 — I ПК, ЖД 3.9 — III ПК; у 10.1 и 10.2 ПК в титуле не назван).
OPOCHKA_TITLE_PK = {"10.3.1": "1", "10.3.2": "2", "10.3.3": "3", "10.4.1": "1", "10.4.2": "2", "10.4.3": "3",
                    "10.5.1": "1", "10.5.2": "2", "10.5.3": "3", "2.1": "1", "2.2": "2", "2.3": "3", "3.1.1": "1",
                    "3.1.2": "2", "3.1.3": "3", "3.2.1.1": "1", "3.2.1.2": "1", "3.2.2": "2", "3.2.3": "3",
                    "3.3.2": "2", "3.4.1": "1", "3.4.2": "2", "3.4.3": "3", "3.5.1": "1", "3.5.2": "2", "3.5.3": "3",
                    "3.6.1": "1", "3.6.3": "3", "3.7.1": "1", "3.7.2": "2", "3.8.1": "1", "3.8.2": "1", "3.8.3": "3",
                    "3.9": "3", "5.1.1.1": "1", "5.1.1.2": "1", "5.1.2": "2", "5.1.3": "3", "5.2.1": "1",
                    "5.2.2": "2", "5.2.3": "3", "5.3.1.2": "1", "6.1": "1", "6.2": "2", "6.3": "3", "7.1": "1",
                    "7.2": "2", "7.3": "3"}


@pytest.fixture
def opochka_title_pks(monkeypatch):
    """ПК томов — по титулам Опочки (OPOCHKA_TITLE_PK) для любого проекта теста."""
    from pmoos.pipeline import volumes as V
    sc = {"mode": "auto", "volumes": dict(OPOCHKA_TITLE_PK), "detected": {}, "manual": {}, "note": "", "problem": ""}
    monkeypatch.setattr(V, "pk_scheme", lambda project=None: sc)
    monkeypatch.setattr(V._PK_TL, "project", "ОПОЧКА-ТИТУЛЫ", raising=False)
    return sc
