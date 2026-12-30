"""Управление путями.

Ключевое требование пользователя:
  «База данных RAG должна находиться ОТДЕЛЬНО от приложения, чтобы не
   индексироваться заново».
  «Не сохранять сами проекты … только название и базу данных с чанками и токенами».

Поэтому всё, что должно ПЕРЕЖИВАТЬ переустановку/обновление приложения
(векторная база, кэш эмбеддингов, графы, решения, реестр проектов), хранится
в отдельном каталоге данных ВНЕ папки с кодом.

Каталог данных определяется так (по приоритету):
  1. переменная окружения PMOOS_DATA_DIR
  2. ~/.pmoos-rag  (домашняя папка пользователя)

Внутри каталога данных:
  data_dir/
    projects.json            — реестр проектов (только метаданные, без самих файлов ПД)
    qdrant/                  — векторная база Qdrant (embedded-режим)
    emb_cache/               — кэш эмбеддингов (sqlite)
    models/                  — локальный кэш скачанных моделей (HF)
    projects/<slug>/
        inventory.json       — карта разделов проекта
        contacts.json        — контакты проектировщиков/экспертов
        versions.json        — версии документов
        graph.json           — граф связей разделов
        decisions.jsonl      — принятые пользователем решения (human-in-the-loop)
        answers.json         — найденные ответы на замечания
        index_state.json     — состояние индексации (прогресс/пауза/возобновление)
        tmp_uploads/         — ВРЕМЕННЫЕ файлы ПД (удаляются после индексации)
        remarks/             — файлы замечаний для М4 (ПОСТОЯННЫЕ, очисткой не трогаются)
        out/                 — сформированные DOCX/XLSX/экспорт УПРЗА
"""
from __future__ import annotations

import os
import re
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

# Корень приложения (папка с кодом). Используется только для чтения шаблонов.
APP_ROOT = Path(__file__).resolve().parent.parent


def profile_location() -> Path:
    """Адрес профиля до чтения файлов. Восстановление возможно и при незавершённой замене."""
    env = os.environ.get("PMOOS_DATA_DIR", "").strip()
    return Path(env).expanduser() if env else (Path.home() / ".pmoos-rag")


class TransferPending(ValueError):
    """Приложение не должно читать смешанные данные, в том числе настройки ИИ."""


def require_ready(root: Path) -> None:
    try:
        (root / "_transfer" / "receiving.json").lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise TransferPending("Не удалось проверить завершение переноса. Проверьте доступ к профилю.") from exc
    raise TransferPending(
        "Получение базы не завершено. Закройте другие окна, запустите СтройРАГ обычным ярлыком "
        "и подтвердите возврат прежней базы. Сохраните папку со страховочными копиями."
    )


def data_root() -> Path:
    """Корневой каталог данных (вне приложения)."""
    root = profile_location()
    require_ready(root)
    if not _READ_EXISTING.get():
        root.mkdir(parents=True, exist_ok=True)
    return root


def slugify(name: str) -> str:
    """Безопасное имя каталога из названия проекта (сохраняет кириллицу читаемой
    через транслит не делаем — просто чистим запрещённые символы)."""
    name = (name or "project").strip()
    name = re.sub(r"[\\/:*?\"<>|]+", "_", name)
    name = re.sub(r"\s+", "_", name)
    return name[:120] or "project"


def valid_component(part: str) -> bool:
    """Одно имя файла или каталога, однозначное в Windows, включая зарезервированные устройства."""
    return bool(part and part == part.rstrip(". ")
                and not re.search(r'[\\/:*?"<>|\x00-\x1f]', part)
                and not re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]",
                                     part.split(".", 1)[0].rstrip(" "), re.IGNORECASE))


def project_slug(name: str) -> str:
    """Старый ключ сохраняется. Проверяем также результат усечения до 120 символов."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("пустое имя проекта")
    slug = slugify(name)
    if name.strip().endswith(".") or slug.endswith("."):
        raise ValueError("название объекта и первые 120 символов не должны заканчиваться точкой")
    if not valid_component(slug) or re.search(r"[\x00-\x1f]", name):
        raise ValueError("недопустимое название объекта для Windows — выберите другое имя")
    return slug


def is_link_like(info) -> bool:
    """Запрещаем перенаправление пути, сохраняя поддержку меток Windows Cloud Files."""
    if not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    # IO_REPARSE_TAG_CLOUD и CLOUD_1 .. CLOUD_F отличаются четырьмя битами.
    # Неизвестный тег, junction и символическая ссылка не допускаются.
    tag = getattr(info, "st_reparse_tag", 0)
    return (tag & 0xFFFF0FFF) != 0x9000001A


def check_directory(path: Path) -> None:
    """Не использовать ссылку или соединение Windows в качестве каталога объекта."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(info.st_mode) or is_link_like(info):
        raise ValueError(f"путь «{path}» занят файлом или ссылкой — выберите другой каталог")


_READ_EXISTING = ContextVar("read_existing", default=False)


@contextmanager
def existing_project_only():
    """Запрос просмотра не должен создать удалённый объект или переключить индекс."""
    token = _READ_EXISTING.set(True)
    try:
        yield
    finally:
        _READ_EXISTING.reset(token)


def project_dir(project: str) -> Path:
    if _READ_EXISTING.get():
        q = data_root() / "qdrant"
        check_directory(q)
        try:
            (q / ".reindex-pending.json").lstat()
        except FileNotFoundError:
            return _checked_project_dir(project, create=False)
        raise RuntimeError("Не завершено обновление индекса. Повторно откройте объект перед проверкой.")
    # Первый запрос после обрыва может читать BM25 напрямую, минуя векторную базу.
    from .index.safe_reindex import recover_pending
    recover_pending()
    return _checked_project_dir(project)


def _checked_project_dir(project: str, *, create=True) -> Path:
    """Рабочий путь для восстановления под замком, без повторного входа в восстановление."""
    from .projects import check_project_owner
    slug = project_slug(project)
    d = data_root() / "projects" / slug
    check_directory(d.parent)
    check_directory(d)
    check_project_owner(project, slug)
    if create:
        d.mkdir(parents=True, exist_ok=True)
    elif not d.is_dir():
        raise FileNotFoundError("Объект не найден. Откройте список объектов заново.")
    return d


def project_paths(project: str) -> dict[str, Path]:
    d = project_dir(project)
    return {
        "root": d,
        "inventory": d / "inventory.json",
        "contacts": d / "contacts.json",
        "versions": d / "versions.json",
        "graph": d / "graph.json",
        "decisions": d / "decisions.jsonl",
        "answers": d / "answers.json",
        "index_state": d / "index_state.json",
        "uploads": d / "tmp_uploads",   # временные файлы ПД
        "remarks_dir": d / "remarks",   # ПОСТОЯННАЯ папка файлов замечаний (М4)
        "out": d / "out",
    }


def qdrant_dir() -> Path:
    d = data_root() / "qdrant"
    d.mkdir(parents=True, exist_ok=True)
    return d


def emb_cache_path() -> Path:
    d = data_root() / "emb_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d / "embeddings.sqlite"


def models_dir() -> Path:
    d = data_root() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def projects_registry() -> Path:
    return data_root() / "projects.json"
