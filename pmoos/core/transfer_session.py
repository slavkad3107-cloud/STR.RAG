"""Перенос базы из рабочего окна. Решение привязано к одному просмотру.

Обычный запрос может записывать данные даже при чтении страниц. На время
проверки или переноса закрываем вход и ждём завершения активных запросов.
После получения новой базы прежний процесс больше не обслуживает проект.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from contextlib import contextmanager

from ..paths import data_root
from . import transfer as t
from . import transfer_snapshot as snap


class Busy(ValueError):
    """Профиль занят или это окно подключено к предыдущему процессу."""


def _last_path(root):
    folder = root / "_transfer"
    snap.check_path(folder)
    path = folder / "folder.json"
    if os.path.lexists(path):
        snap._check(path.lstat())
    return path


def settings():
    root = data_root()
    previous = (t._read_json(_last_path(root)) or {}).get("folder")
    return {
        "profile": str(root),
        "default": t.default_dest(),
        "folder": previous if isinstance(previous, str) and previous else t.default_dest(),
    }


def use_default_key_source():
    """При переносе с внешнего диска не подменять доступ из другой облачной копии."""
    try:
        p = _last_path(data_root())
        if os.path.lexists(p.with_name("restored.json")):
            return False
        if not p.exists():
            return True
        meta = t._read_json(p)
        return bool(meta and not meta.get("pending") and meta.get("received", "") in ("", t.default_dest()))
    except (OSError, ValueError):
        return False


def protect_received_settings(root, path):
    """Запретить подмену доступа до замены, в том числе при обрыве записи."""
    if str(path) == t.default_dest():
        return
    try:
        p = _last_path(root)
        p.parent.mkdir(exist_ok=True)
        meta = t._read_json(p) or {}
        meta["pending"] = True
        snap.atomic_text(p, json.dumps(meta, ensure_ascii=False))
    except (OSError, ValueError) as exc:
        raise snap.Incomplete(
            "Не удалось защитить источник настроек. Проверьте доступ к папке _transfer."
        ) from exc


def remember(root, path, received):
    try:
        p = _last_path(root)
        p.parent.mkdir(exist_ok=True)
        meta = t._read_json(p) or {}
        if received:
            meta.update(received=str(path), pending=False)
        meta.update(folder=str(path))
        snap.atomic_text(p, json.dumps(meta, ensure_ascii=False))
        if received:
            p.with_name("restored.json").unlink(missing_ok=True)
        return ""
    except (OSError, ValueError):
        return " Путь запомнить не удалось. В следующий раз укажите его заново."


def _destination(body):
    direction = body.get("direction")
    if direction not in ("in", "out"):
        raise ValueError("Выберите, откуда и куда перенести базу.")
    path = body.get("folder")
    if not isinstance(path, str) or not path.strip() or len(path) > 2048:
        raise ValueError("Укажите полный путь к папке переноса.")
    folder, reason = t._normalize(path.strip().strip('"'))
    if folder is None:
        raise ValueError(reason)
    return direction, folder


def _idle(incoming):
    from ..projects import ProjectsUnreadable
    from ..paths import slugify

    root = data_root()
    try:
        for name in t._projects_of(root):
            if not (root / "projects" / slugify(name)).is_dir():
                raise Busy(
                    f"Не найдена папка объекта «{name}». Проверьте projects.json и комплектность базы."
                )
        return _check_idle(incoming)
    except ProjectsUnreadable as exc:
        raise Busy("Не удалось проверить реестр объектов projects.json. Сверьте имена и папки.") from exc


def _check_idle(incoming):
    from ..pipeline.input_recovery import has_input, scope, generation, _read
    from ..paths import existing_project_only
    from ..projects import list_projects

    detached = 0
    if incoming and has_input(data_root()):
        history = data_root() / "_answer_input"
        prefix = generation(data_root())
        paths = list(history.glob(prefix + "*/*.json"))
        with existing_project_only():
            projects = {scope(p): p for p in list_projects(cleanup=False)}
        for path in paths:
            import re

            if not re.fullmatch("[0-9a-f]{64}", path.parent.name):
                raise Busy(
                    "Есть незавершённый ввод с повреждённой привязкой. Проверьте копии в «Ответах» или сохраните рабочую папку отдельно перед переносом."
                )
            if project := projects.get(path.parent.name):
                try:
                    record = _read(path)
                except (ValueError, OSError, RecursionError):
                    detached += 1
                else:
                    number = record["item"]["number"]
                    raise Busy(
                        f"Есть незавершённый ввод. Откройте «Ответы» в объекте «{project}», замечание №{number}. Перед заменой сохраните или отмените правку."
                    )
            else:
                detached += 1
    if reason := t._indexing_running():
        raise Busy("Перенос пока недоступен. " + reason + ".")
    return detached


def _preview(direction, folder):
    root = data_root()
    detached = _idle(direction == "in")
    policy = {}
    notes = []
    if direction == "out":
        if folder.exists() and any(folder.iterdir()) and not t._our_folder(folder):
            raise ValueError(
                "В папке уже есть посторонние файлы. Укажите пустую папку или прежнюю выгрузку СтройРАГ."
            )
        stamp = t._preview_stamp(folder)
        t._verify_destination(folder, stamp)
        if stamp[1] and snap.legacy(stamp[1]):
            notes.append(t._LEGACY_NOTICE)
        files = stamp[3]
        if reason := t._problem(root, files):
            raise ValueError(reason)
        if warning := t.sync_out_check(str(folder)):
            notes.append(warning)
        elif stamp[1]:
            notes.append(
                f"Прежняя выгрузка с компьютера {stamp[1]['host']} от {stamp[1]['time']} будет заменена."
            )
        if t._projects_of(folder):
            notes.append(
                "В выбранной папке сейчас находятся объекты — " + ", ".join(t._projects_of(folder)) + "."
            )
        from ..pipeline.input_recovery import has_input

        if has_input(root):
            notes.append("Есть несохранённый ввод. В копию войдут только сохранённые ответы.")
        source = root
    else:
        man, files = t._incoming(folder)
        stamp = (root, man, files, snap.capture(root), t._local_state(root))
        policy = t._policy_change(folder)
        notes.append(
            t.sync_in_preview(str(folder), stamp=stamp)["text"].replace(
                "Будут заменены облачными:", "Будут заменены файлами из выбранной папки —"
            )
        )
        if stamp[3] != files and (reason := t._backup_space_problem()):
            raise ValueError(reason)
        source = folder
    notes.append(
        "Сохранённые документы корректировки и оригиналы входят в копию. Временные загрузки томов, модели и метка этого ПК остаются на месте."
    )
    if any(n.lower() == ".env" for n in files):
        notes.append("В копии есть файл доступа .env. Используйте только свою закрытую папку.")
    if direction == "out" and "qdrant/meta.json" not in files:
        notes.append("При первой выгрузке может добавиться служебный файл поисковой базы.")
    if direction == "in":
        notes.append(
            f"Режим ИИ в получаемых настройках — {policy['mode']}. Получайте базу только из доверенной папки. После замены потребуется новый запуск."
        )
        if os.getenv("STRRAG_LOCAL_ONLY") == "1" and policy["mode"] != "только локальные модели":
            notes.append(
                "В этом запуске принудительно разрешена только локальная обработка. При запуске без этого ограничения будут действовать перенесённые настройки."
            )
        if str(folder) != t.default_dest():
            notes.append(
                "После получения настройки доступа из стандартной папки OneDrive автоматически подставляться не будут."
            )
    return stamp, {
        "source": str(source),
        "profile": str(root),
        "folder": str(folder),
        "direction": direction,
        "projects": t._projects_of(source),
        "policy": policy,
        "detached": detached,
        "count": len(files),
        "bytes": sum(v[0] for v in files.values()),
        "note": "\n\n".join(notes),
    }


class TransferSession:
    def __init__(self):
        self.instance = secrets.token_urlsafe(24)
        self._condition = threading.Condition()
        self._active = 0
        self._working = False
        self._closed = False
        self.sealed = False
        self._pending = None
        self.result = None

    @contextmanager
    def request(self):
        with self._condition:
            if self.sealed or self._closed:
                raise Busy("База получена. Снова запустите СтройРАГ и откройте новое окно.")
            if self._working:
                raise Busy("Идёт перенос базы. Дождитесь окончания и повторите действие.")
            self._active += 1
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()

    def wait_on_close(self):
        with self._condition:
            self._closed = True
            self._condition.wait_for(lambda: not self._working)

    @contextmanager
    def exclusive(self, background):
        with self._condition:
            if self._working or self._closed or self.sealed:
                raise Busy("Перенос уже выполняется или завершён. Проверьте текущее состояние.")
            self._working = True
        try:
            with self._condition:
                if not self._condition.wait_for(lambda: not self._active, timeout=1.5):
                    raise Busy("В другом окне идёт работа с базой. Дождитесь окончания и повторите.")
            if background():
                raise Busy("Ещё выполняется фоновая операция. Дождитесь окончания и повторите проверку.")
            yield
        finally:
            with self._condition:
                self._working = False
                self._condition.notify_all()

    def handle(self, body, background):
        if os.environ.get("STRRAG_REVIEW_PROJECT"):
            raise ValueError("Для переноса откройте рабочую сборку.")
        if not isinstance(body, dict):
            raise ValueError("Откройте форму переноса заново.")
        action = body.get("action")
        if action == "status":
            with self._condition:
                return {"busy": self._working, "sealed": self.sealed, "result": self.result}
        if action == "setup":
            with self.request():
                return settings()
        if action not in ("preview", "apply", "cancel"):
            raise ValueError("Неизвестное действие переноса.")
        with self.exclusive(background):
            if action == "cancel":
                if self._pending and body.get("ticket") == self._pending[0]:
                    self._pending = None
                return {"cancelled": True}
            if action == "preview":
                self._pending = None
                self.result = None
                direction, folder = _destination(body)
                stamp, view = _preview(direction, folder)
                ticket = secrets.token_urlsafe(24)
                self._pending = (
                    ticket,
                    time.monotonic(),
                    direction,
                    folder,
                    stamp,
                    dict(view["policy"]),
                    view["detached"],
                )
                return dict(view, ticket=ticket)
            pending = self._pending
            if not pending or pending[0] != body.get("ticket"):
                raise Busy("Этот просмотр устарел. Проверьте папку и состав базы ещё раз.")
            self._pending = None
            ticket, when, direction, folder, stamp, policy, detached = pending
            if (
                body.get("confirm") is not True
                or time.monotonic() - when > 600
                or _destination(body) != (direction, folder)
                or data_root() != stamp[0]
            ):
                raise Busy("Перенос не подтверждён или данные формы изменились. Выполните проверку заново.")
            receive = direction == "in"
            if _idle(receive) != detached:
                raise Busy("Черновики изменились после просмотра. Повторите проверку.")
            if receive and (
                policy != t._policy_change(folder)
                or (policy["cloud"] and body.get("confirm_cloud") is not True)
                or (policy["paid"] and body.get("confirm_paid") is not True)
            ):
                raise Busy("Проверьте режим ИИ и подтвердите новые разрешения отдельно.")
            if detached and body.get("confirm_detached") is not True:
                raise Busy("Подтвердите сохранение непривязанных копий ввода отдельно.")

            # Установленный сервер уже удерживает блокировку профиля.
            def seal():
                # После начала замены в процессе остаются кэш и настройки старого профиля.
                self.sealed = True

            def install(dest, force, expected):
                return t._sync_in(dest, force, expected, before_install=seal)

            ok, message = t._guarded(
                install if receive else t._sync_out, str(folder), True, stamp, in_app=True
            )
            if receive and t.recovery.pending(stamp[0]):
                self.sealed = True
            self.result = {
                "ok": ok,
                "message": message,
                "restart": self.sealed,
                "direction": direction,
                "ticket": ticket,
            }
            return self.result
