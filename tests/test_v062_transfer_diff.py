# -*- coding: utf-8 -*-
"""v0.62 (проверка R_E): «Забрать» называет файл настроек, изменённый без смены размера."""
from pathlib import Path


def test_same_size_changed_config_is_reported(tmp_path, monkeypatch):
    local = tmp_path / "local"
    cloud = tmp_path / "cloud"
    for d in (local, cloud):
        (d / "exports").mkdir(parents=True)
        (d / "exports" / "a.csv").write_text("1;2\n", encoding="utf-8")
    (local / "config.yaml").write_text("model: aaaa\n", encoding="utf-8")
    (cloud / "config.yaml").write_text("model: bbbb\n", encoding="utf-8")      # тот же размер, другое содержимое
    (local / "normatives_user.yaml").write_text("x: 1\n", encoding="utf-8")   # в облаке нет — пропадёт
    monkeypatch.setenv("PMOOS_DATA_DIR", str(local))
    from pmoos.core import transfer as T
    lost, repl = T._own_files_diff(Path(cloud))
    assert any(x.startswith("normatives_user.yaml") for x in lost), lost
    assert any(x.startswith("config.yaml") for x in repl), repl
    assert not any(x.startswith("exports") for x in repl + lost)              # одинаковая папка — не названа
