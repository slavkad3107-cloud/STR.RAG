"""Регрессия перехода на текущую версию. Не подменяем принимающую версию."""
import json

import pytest

import pmoos
from pmoos.pipeline import section_gen as gen


@pytest.mark.parametrize("old_version", ["0.130.0", "0.131.0", "0.132.0", "0.185.0"])
@pytest.mark.parametrize("change", ["", "source", "indicator", "prompt", "title"])
def test_resume_on_installed_version(monkeypatch, tmp_path, old_version, change):
    units = [dict(n="1", title="Введение")]
    args = ("ООС", "показатели", units)
    options = dict(indicators_t="Текст", object_type="линейный", source_sig="зарегистрированные тома")
    path = tmp_path / "section_gen_partial.json"
    monkeypatch.setattr(gen, "_partial_path", lambda name: path)
    monkeypatch.setattr(gen, "_reserve_path", lambda name: tmp_path / "reserve.json")
    with monkeypatch.context() as old:
        old.setattr(pmoos, "__version__", old_version)
        # 0.132 сохраняла тот же формат, что и 0.131.
        sig = gen._partial_sig(*args, project="тест", **options)
    saved = {"1": dict(n="1", text="Незавершённое введение со сверенными данными.")}
    before = json.dumps(dict(units=saved, sig=sig), ensure_ascii=False).encode("utf-8")
    path.write_bytes(before)
    if change == "source":
        options["source_sig"] += " заменены"
    elif change == "indicator":
        options["indicators_t"] += " изменён"
    elif change == "prompt":
        monkeypatch.setattr(gen, "_SYS", gen._SYS + " дополнение")
    elif change == "title":
        units[0]["title"] = "Заключение"
    actual = gen._partial_sig(*args, project="тест", **options)
    got = gen._resume_units("тест", actual, *args, **options)
    assert got == ({} if change else saved)
    assert path.read_bytes() == before
    if old_version == "0.130.0" or change:
        backups = list(tmp_path.glob("section_gen_partial.before-fees-*.json"))
        assert len(backups) == 1 and backups[0].read_bytes() == before
    else:
        assert actual == sig
