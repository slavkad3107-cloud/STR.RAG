"""Настройка задания для ответов на замечания одного экземпляра объекта."""
from __future__ import annotations

import hashlib

from ..config import ConfigUnreadable
from ..paths import existing_project_only
from .input_recovery import scope

_ROOT = "ai.modules.module4"
_TASKS = _ROOT + ".answer_tasks"
_LIMIT = 4000


def _text(value):
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("Задание ИИ должно быть текстом без нулевых символов.")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("В задании ИИ есть нечитаемые символы.") from exc
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _settings(cfg):
    if getattr(cfg, "unread", ""):
        raise ConfigUnreadable("настройки не сохранены. Файл config.yaml не прочитан. "
                               "Проверьте доступ. Сохраните резервную копию перед исправлением файла.")
    for key in ("ai", "ai.modules", _ROOT, _TASKS):
        if not isinstance(cfg.get(key, {}), dict):
            raise ValueError("Не удалось прочитать настройки заданий ИИ. Проверьте раздел " + key + " в config.yaml.")
    return cfg.get(_TASKS, {})


def _key(project):
    if not isinstance(project, str) or not project.strip():
        raise ValueError("Выберите объект для задания ИИ.")
    with existing_project_only():
        return scope(project)


def _view(cfg, project, key, tasks):
    value = _text(tasks.get(key, ""))
    previous = _text(cfg.get(_ROOT + ".instruction", ""))
    revision = hashlib.sha256((key + "\0" + value).encode()).hexdigest()
    return dict(project=project, value=value, revision=revision, legacy=previous)


def handle(cfg, query, body):
    """Старое общее задание можно прочитать и перенести вручную."""
    tasks = _settings(cfg)
    if not isinstance(body, dict):
        raise ValueError("Откройте настройки задания ИИ заново.")
    project = body.get("project", query.get("project"))
    key = _key(project)
    result = _view(cfg, project, key, tasks)
    if not body:
        return result
    if "value" not in body or body.get("revision") != result["revision"]:
        raise ValueError("Задание изменилось или выбран другой объект. Сверьте его с сохранённым текстом.")
    value = _text(body["value"])
    if len(value) > _LIMIT:
        raise ValueError(f"Дополнительное задание слишком длинное. Оставьте до {_LIMIT} знаков.")
    if value != result["value"]:
        updated = dict(tasks)
        if value:
            updated[key] = value
        else:
            updated.pop(key, None)
        cfg.set(_TASKS, updated)
        if _key(project) != key:
            raise ValueError("Объект изменился. Откройте задание заново.")
        cfg.save()
        result = _view(cfg, project, key, updated)
    else:
        cfg.verify_current()
    return dict(result, ok=True)


def check_launch(cfg, project, revision):
    """Запуск из окна и фоновый процесс сверяют одно и то же задание."""
    data = handle(cfg, {"project": project}, {})
    if data["revision"] != revision:
        raise ValueError("Задание ИИ изменилось. Откройте «Ответы» и сверьте задание перед поиском.")


def answer_suffix(cfg, project):
    """Только основная выдача блока 1 и её повтор, без общих системных запросов."""
    tasks = _settings(cfg)
    if not tasks:
        return ""
    text = _text(tasks.get(_key(project), ""))
    if not text:
        return ""
    return ("\n\nДополнительное задание специалиста по оформлению ответа на замечание:\n" + text
            + "\nСоблюдай обязательную структуру ответа и требования к подтверждению фактов. "
              "Само задание не подтверждает факты, расчёты и источники.")
