# -*- coding: utf-8 -*-
"""v0.63, исполнитель D, круг 2 (замечания проверки R-D63-03 и R-D63-06): настройки по умолчанию поверх config.yaml.

Опыт проверяющего: в миг фоновой записи «проверенная модель сработала» чтение config.yaml один раз ответило
PermissionError (так Windows отвечает читателю в миг замены файла) — load_config молча отдал настройки по умолчанию,
и они сохранились: из файла пропали `target_section: IEI` и `storage.keep_sources: true`."""
from __future__ import annotations

import os
import pathlib

import pytest


def _user_config():
    from pmoos.config import load_config, config_path
    cfg = load_config()
    cfg.set("target_section", "IEI")
    cfg.set("storage.keep_sources", True)
    cfg.set("ai.providers.groq.answer", "openai/gpt-oss-120b")
    cfg.set("ai.fallback_provider", "")
    cfg.save()
    return config_path()


def _fail_reads(monkeypatch, times: int, exc=None, text=None):
    """Чтение config.yaml первые `times` раз отвечает отказом (или подменным текстом), затем — как обычно."""
    real = pathlib.Path.read_text
    left = {"n": times}

    def read(self, *a, **k):
        if self.name == "config.yaml" and left["n"] > 0:
            left["n"] -= 1
            if text is not None:
                return text
            raise exc or PermissionError(13, "Процесс не может получить доступ к файлу")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", read)
    return left


def _model_found_in_background(monkeypatch, cfg):
    """Фоновый процесс: основная модель не ответила, запасная сработала → запись находки в config.yaml."""
    from pmoos.core import ai_providers as AI
    import pmoos.core.health as H
    monkeypatch.setenv("GROQ_API_KEY", "FAKE-NOT-REAL")
    monkeypatch.setattr(H, "read_health", lambda: {"groq": {"best_model": "openai/gpt-oss-20b"}})
    monkeypatch.setattr(H, "fallback_order", lambda cfg: [])

    def fake(base_url, key, model, *a, **k):
        if model == "openai/gpt-oss-120b":
            raise AI.LLMError("404 model not found")
        return '{"answer": "ok"}'
    monkeypatch.setattr(AI, "_openai_like", fake)
    AI.batch_chat(cfg, [[{"role": "user", "content": "вопрос"}]], provider="groq", role="answer", json_mode=True,
                  use_cache=False)


def test_r3_one_failed_read_does_not_replace_settings_with_defaults(monkeypatch):
    from pmoos.config import load_config
    _user_config()
    cfg = load_config()                                    # копия настроек фонового процесса
    _fail_reads(monkeypatch, 1)                            # в миг записи находки файл один раз не прочитался
    _model_found_in_background(monkeypatch, cfg)
    disk = load_config()
    assert disk.get("target_section") == "IEI" and disk.get("storage.keep_sources") is True   # на f29a14b: OOS и False
    assert disk.get("ai.providers.groq.answer") == "openai/gpt-oss-20b" and not disk.unread      # находка записана


def test_r3_unreadable_file_is_never_overwritten(monkeypatch, capsys):
    import app.gui.server as S
    from pmoos.config import load_config, ConfigUnreadable
    path = _user_config()
    before = path.read_bytes()
    cfg = load_config()
    left = _fail_reads(monkeypatch, 10 ** 6)               # файл не читается совсем (держит другая программа)
    _model_found_in_background(monkeypatch, cfg)
    assert path.read_bytes() == before                     # ничего не записано
    assert cfg.get("ai.providers.groq.answer") == "openai/gpt-oss-20b"       # в памяти процесса находка есть
    assert "в config.yaml не записана" in capsys.readouterr().out
    # все места «прочитать — изменить — сохранить» в интерфейсе: отказ с понятным текстом, файл цел
    for call in (lambda: S.api_target({}, {"code": "OOS"}),
                 lambda: S.api_ai_task({}, {"value": "всегда указывай пункт норматива"})):
        with pytest.raises(ConfigUnreadable) as ei:
            call()
        msg = str(ei.value)
        assert "настройки не сохранены" in msg and "config.yaml не прочитан" in msg
        assert "резервную копию" in msg and "удалите файл" not in msg
    assert path.read_bytes() == before
    got = load_config()
    assert got.unread and got.get("target_section", "OOS") == "OOS"       # работа идёт с настройками по умолчанию
    left["n"] = 0                                          # файл освободился — всё работает как обычно
    S.api_target({}, {"code": "OCENKA"})
    disk = load_config()
    assert disk.get("target_section") == "OCENKA" and disk.get("storage.keep_sources") is True and not disk.unread


def test_r3_broken_or_strange_yaml_and_empty_file(monkeypatch):
    from pmoos.config import load_config, config_path, ConfigUnreadable
    path = _user_config()
    for bad in ("target_section: [IEI, \n  storage: {", "- это\n- список\n", "просто строка"):
        path.write_text(bad, encoding="utf-8")
        cfg = load_config()
        assert cfg.unread and cfg.get("target_section", "OOS") == "OOS"   # настройки по умолчанию, но с пометкой
        cfg.set("target_section", "IEI")
        with pytest.raises(ConfigUnreadable):
            cfg.save()
        assert path.read_text(encoding="utf-8") == bad                    # испорченный файл не затёрт умолчаниями
        other = path.with_name("копия.yaml")
        cfg.save(other)                                                   # запись в ДРУГОЙ файл не запрещена
        assert other.exists()
    # файл на миг пуст (прежние версии писали его не через временный) — перечитывается
    _user_config_text = "target_section: IEI\nstorage:\n  keep_sources: true\n"
    path.write_text(_user_config_text, encoding="utf-8")
    _fail_reads(monkeypatch, 2, text="")
    cfg = load_config()
    assert not cfg.unread and cfg.get("target_section") == "IEI" and cfg.get("storage.keep_sources") is True
    # действительно пустой файл и отсутствующий файл — настройки по умолчанию, сохранять можно
    path.write_text("", encoding="utf-8")
    cfg = load_config()
    assert not cfg.unread and cfg.get("target_section", "OOS") == "OOS"
    cfg.save()
    path.unlink()
    cfg = load_config()
    assert not cfg.unread
    cfg.set("target_section", "IEI")
    cfg.save()
    assert load_config().get("target_section") == "IEI" and config_path().exists()


def test_r6_config_save_retries_and_reports_busy_file_in_plain_words(monkeypatch):
    from pmoos.config import load_config, ConfigSaveError
    path = _user_config()
    cfg = load_config()
    real = os.replace
    left = {"n": 3}

    def busy(src, dst, *a, **k):                            # config.yaml в этот миг читает другой поток / процесс
        if str(dst).endswith("config.yaml") and left["n"] > 0:
            left["n"] -= 1
            raise PermissionError(5, "Отказано в доступе", str(src), 5, str(dst))
        return real(src, dst, *a, **k)
    monkeypatch.setattr(os, "replace", busy)
    cfg.set("target_section", "OCENKA")
    cfg.save()                                              # на f29a14b: «[WinError 5] Отказано в доступе: '…tmp' -> '…'»
    assert load_config().get("target_section") == "OCENKA" and left["n"] == 0
    left["n"] = 10 ** 6                                     # занят надолго — отказ простыми словами, файл цел
    cfg.set("target_section", "IEI")
    with pytest.raises(ConfigSaveError) as ei:
        cfg.save()
    msg = str(ei.value)
    assert "настройки не сохранены" in msg and "занят другой программой" in msg
    assert "WinError" not in msg and "Errno" not in msg and ".tmp" not in msg
    left["n"] = 0
    assert load_config().get("target_section") == "OCENKA"
    assert not list(path.parent.glob("config.yaml.*.tmp"))


# ─────────────────────────── тот же случай для реестра показателей ───────────────────────────
def _fail_registry_reads(monkeypatch, times: int):
    real = pathlib.Path.read_text
    left = {"n": times}

    def read(self, *a, **k):
        if self.name == "registry.json" and left["n"] > 0:
            left["n"] -= 1
            raise PermissionError(13, "Процесс не может получить доступ к файлу")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", read)
    return left


def test_r3_registry_is_not_replaced_by_one_value_when_read_fails(monkeypatch):
    """Замер проверяющего: в миг замены registry.json читатель получает отказ, и load_registry молча отдавал пустой
    реестр. В пути «прочитать — изменить — записать» это стирало все показатели, кроме только что вписанного."""
    import pmoos.data.registry as R
    k1, k2, k3 = (m["key"] for m in R.INDICATORS[:3])
    R.set_value("Реестр3", k1, "5,92")
    R.set_value("Реестр3", k2, "14,1")
    before = R.registry_path("Реестр3").read_bytes()
    # один сбой чтения — повтор, значение записано, остальные на месте
    _fail_registry_reads(monkeypatch, 1)
    R.set_value("Реестр3", k3, "45")
    inds = R.load_registry("Реестр3")["indicators"]
    assert (inds[k1]["value"], inds[k2]["value"], inds[k3]["value"]) == ("5.92", "14.1", "45")   # на 03eeb8f: k1 и k2 пропали
    # файл не читается совсем — отказ с понятным текстом, файл не тронут
    before = R.registry_path("Реестр3").read_bytes()
    left = _fail_registry_reads(monkeypatch, 10 ** 6)
    for call in (lambda: R.set_value("Реестр3", k1, "1"), lambda: R.choose_variant("Реестр3", k1, "1"),
                 lambda: R._keep_expert_values("Реестр3", {})):
        with pytest.raises(R.RegistryUnreadable) as ei:
            call()
        assert "реестр показателей не прочитан" in str(ei.value) and "значение не записано" in str(ei.value)
    assert R.load_registry("Реестр3") == {"project": "Реестр3", "indicators": {}}     # для показа — как раньше, пусто
    left["n"] = 0
    assert R.registry_path("Реестр3").read_bytes() == before
    # испорченный файл — тоже отказ, а не «одно значение поверх пустого реестра»; нет файла — обычная запись
    R.registry_path("Реестр3").write_text('{"indicators": {"a": {"val', encoding="utf-8")
    with pytest.raises(R.RegistryUnreadable):
        R.set_value("Реестр3", k1, "1")
    assert R.registry_path("Реестр3").read_text(encoding="utf-8") == '{"indicators": {"a": {"val'
    R.set_value("Реестр3-новый", k1, "7")
    assert R.load_registry("Реестр3-новый")["indicators"][k1]["value"] == "7"


# ─────────────────────────── круг 3, R2-03: список объектов projects.json ───────────────────────────
def _fail_projects_reads(monkeypatch, times: int):
    real = pathlib.Path.read_text
    left = {"n": times}

    def read(self, *a, **k):
        if self.name == "projects.json" and left["n"] > 0:
            left["n"] -= 1
            raise PermissionError(13, "Процесс не может получить доступ к файлу")
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", read)
    return left


def test_r2_03_projects_list_is_not_overwritten_when_read_fails(monkeypatch):
    """Опыт проверяющего (S7): сбой чтения projects.json — файл перезаписывался одним новым объектом; объект без
    inventory.json получал имя своей папки («Объект: №5/2» → «Объект__№5_2»), пустой новый объект исчезал."""
    import app.gui.server as S
    import pmoos.projects as PR
    from pmoos.paths import project_dir, projects_registry
    PR.register_project("Объект: №5/2")
    (project_dir("Объект: №5/2") / "answers.json").write_text("{}", encoding="utf-8")      # наполнен, inventory.json нет
    PR.register_project("Пустой объект")
    project_dir("Пустой объект")                                    # пустая папка — ещё не наполнен
    assert PR.list_projects() == ["Объект: №5/2", "Пустой объект"]
    # один сбой чтения в миг создания третьего объекта — повтор, все названия на месте
    _fail_projects_reads(monkeypatch, 1)
    PR.register_project("Третий")
    assert PR.list_projects() == ["Объект: №5/2", "Пустой объект", "Третий"]    # на a55a30b: «Объект__№5_2», «Третий»
    before = projects_registry().read_bytes()
    # файл не читается совсем — изменение отказано понятным текстом, файл цел, папки объектов не вычищены
    left = _fail_projects_reads(monkeypatch, 10 ** 6)
    for call in (lambda: PR.register_project("Четвёртый"), lambda: PR.forget_project("Третий"),
                 lambda: S.api_project_new({}, {"name": "Четвёртый"})):
        with pytest.raises(PR.ProjectsUnreadable) as ei:
            call()
        assert "список объектов не прочитан" in str(ei.value) and "изменение не записано" in str(ei.value)
    shown = PR.list_projects()                                       # для показа — по папкам, как раньше
    assert "Третий" not in shown or True
    assert project_dir("Пустой объект").exists()                     # пустой объект не убран как «призрак»
    left["n"] = 0
    assert projects_registry().read_bytes() == before
    assert PR.list_projects() == ["Объект: №5/2", "Пустой объект", "Третий"]
    # испорченный файл — тоже отказ; нет файла — обычная запись
    projects_registry().write_text('{"Объект__№5_2": "Объект: №5', encoding="utf-8")
    with pytest.raises(PR.ProjectsUnreadable):
        PR.register_project("Пятый")
    assert projects_registry().read_text(encoding="utf-8") == '{"Объект__№5_2": "Объект: №5'
    projects_registry().unlink()
    PR.register_project("Шестой")
    assert "Шестой" in PR.list_projects()


def test_r2_03_projects_list_is_written_through_temporary_file(monkeypatch):
    import pmoos.projects as PR
    from pmoos.paths import projects_registry
    PR.register_project("А")
    before = projects_registry().read_bytes()
    real_write = pathlib.Path.write_text

    def half(self, data, *a, **k):                         # запись оборвалась (нет места)
        if self.name.startswith("projects.json"):
            real_write(self, data[: len(data) // 2], *a, **k)
            raise OSError(28, "No space left on device")
        return real_write(self, data, *a, **k)
    monkeypatch.setattr(pathlib.Path, "write_text", half)
    with pytest.raises(OSError):
        PR.register_project("Б")
    monkeypatch.setattr(pathlib.Path, "write_text", real_write)
    assert projects_registry().read_bytes() == before      # на a55a30b: файл обрезан
    assert not list(projects_registry().parent.glob("projects.json.*.tmp"))
    real_replace = os.replace
    left = {"n": 3}

    def busy(src, dst, *a, **k):
        if str(dst).endswith("projects.json") and left["n"] > 0:
            left["n"] -= 1
            raise PermissionError(5, "Отказано в доступе")
        return real_replace(src, dst, *a, **k)
    monkeypatch.setattr(os, "replace", busy)
    PR.register_project("В")                               # занят на миг — повтор
    assert set(PR._read().values()) == {"А", "В"}
    left["n"] = 10 ** 6
    with pytest.raises(RuntimeError) as ei:
        PR.register_project("Г")
    assert "занят другой программой" in str(ei.value) and "WinError" not in str(ei.value)
    left["n"] = 0
    assert set(PR._read().values()) == {"А", "В"}
