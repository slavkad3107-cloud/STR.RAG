"""Срок проекта и расчёты отдельных работ. Реестр, карточка, выбор и паспорт."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.gui import server
from pmoos.data import duration, registry as R
from pmoos.index import vectorstore
from pmoos.pipeline import section_gen, volumes

REPORT = ("19. Технико-экономические показатели | Единицы измерения | Значения\n"
          "Продолжительность производства работ | | | мес. | 23,0 |\n"
          "в т.ч. подготовительный период | мес. | 1,0 | Максимальная численность работающих чел. 91")
PART = "Продолжительность строительства участка длиной 500м: Т = 8,0 × √0,5 ≈6,3мес"
OTHER = "Общая продолжительность строительства 3-х ЛОС составляет 3шт х 1,5мес = 4,5мес"
NAME = "ПОС том 5.1.1.pdf"
P = "Учебный объект"


@pytest.mark.parametrize("text,values", [
    (REPORT, ["23"]), (REPORT.replace("|", "\n"), ["23"]),
    ("ТЭП\nПродолжительность производства работ (месяцев) 20", ["20"]),
    ("Продолжительность строительства 8,0 мес в т.ч. подготовительный период 1,0 мес", ["8"]),
    ("Общая продолжительность производства работ с параллельным переустройством "
     "инженерных сетей составляет 9,5мес.", ["9.5"]),
    ("Срок строительства — 10 месяцев", ["10"]),
    ("Общая продолжительность работ составит 7 месяцев", ["7"]),
    ("Срок строительства объекта, мес. 9,50", ["9.5"]),
    ("Срок строительства, мес. 12", ["12"]),
    ("Продолжительность строительства, мес. 1.5", ["1.5"]),
    ("Продолжительность строительства объекта в целом составит 0,5 месяца", ["0.5"]),
    ("Срок строительства, мес. 120", ["120"]),
    ("Стоим. СМР 263 млн. руб Продолжительность строительства 10,0 мес", ["10"]),
    ("Срок строительства — 10 месяцев. Продолжительность строительства 9,5 мес.", ["10", "9.5"]),
    (PART + ". " + REPORT, ["23"]), (OTHER + ". Срок строительства 8 мес", ["8"]),
    (PART, []), (OTHER, []), ("", []),
    ("Срок строительства, дней 210 Потребность 10 мес", []),
    ("Продолжительность производства работ с учётом экстраполяции 6 мес", []),
    ("Продолжительность производства работ 3 месяца", []),
    ("Продолжительность производства работ мес. 5", []),
    ("Продолжительность строительства ул. Дальняя 3.5 мес.", []),
    ("Продолжительность строительства переулка 2 месяца", []),
    ("Продолжительность строительства одного локального очистного сооружения 1,5 мес.", []),
    ("Продолжительность строительства кабельной линии 5 мес", []),
    ("Продолжительность строительства 6 месяцев для участка длиной 500м", []),
    ("Для одного участка срок строительства 5 месяцев", []),
    ("Нормативная продолжительность строительства, мес. 16", []),
    ("Срок строительства не менее 13 месяцев", []),
    ("Срок строительства 0,25 мес", []),
    ("Срок строительства 121 месяц", []),
    ("Срок строительства 10–12 мес", []),
    ("Срок строительства 8 мес - 10 мес", []),
    ("Срок строительства 1 месяц для ЛОС", []),
    ("Срок строительства 8 мес без учёта подготовки", []),
    ("Срок строительства, мес. 10/12", []),
    ("Срок строительства, мес. 2026", []),
    ("Срок строительства 2 года, подготовка 1,5 месяца", []),
    ("Продолжительность строи-\nтельства 20 месяцев", ["20"]),
    ("Срок строительства, включая подготовительный период 1 месяц, составляет 23 месяца", ["23"]),
    ("По ул. Берёзовой срок строительства составляет 6,3 мес.", []),
    ("Для ПК 1 срок строительства 6,3 мес. Для ПК 2 срок строительства 23 месяца.", []),
    ("Расчет для участка длиной 500 м. Срок строительства 6,3 мес.", []),
    ("Продолжительность строительства 6,3 месяца — только для участка 500 м.", []),
    ("Продолжительность строительства 6,3 месяца (участок 500 м).", []),
    ("Продолжительность строительства 6,3 мес. по СНиП 1.04.03-85.", []),
    ("Срок строительства 6,3 мес. не принят. Окончательный срок строительства 23 месяца.", ["23"]),
])
def test_direct_only(text, values):
    assert R._scan_text(text, R._BY_KEY["duration"]) == values


def source(page, file=NAME):
    return {"file": file, "section": "POS", "loc": f"стр. {page}"}


def variant(value, page, file=NAME):
    return {"value": value, "unit": "мес.", "count": 1, "sources": [source(page, file)]}


def legacy():
    return {"duration": {"value": "6.3", "source": "chosen", "provenance": source(63),
                         "unit": "мес.", "conflict": False, "variants": [
                             variant("6.3", 63), variant("5", 62),
                             variant("9.5", 125, "ПОС том 5.1.2.pdf"),
                             variant("8", 136, "ПОС том 5.1.3.pdf")]}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    original = legacy()
    R.save_registry(P, {"indicators": original})
    points = [SimpleNamespace(id=n, payload=dict(source(n), text=t)) for n, t in
              [(63, PART), (63, PART), (64, OTHER), (73, REPORT), (73, REPORT)]]
    store = SimpleNamespace(client=lambda: store, scroll=lambda **kw: (points, None), close=lambda: None)
    monkeypatch.setattr(vectorstore, "VectorStore", lambda cfg, dim: store)
    monkeypatch.setattr(R, "render_source_page", lambda project, file, loc: loc.encode())
    monkeypatch.setattr(section_gen, "_base_files", lambda project: {NAME})
    return points


def row():
    return next(x for x in server.api_registry({"project": P}, {})["rows"] if x["key"] == "duration")


def collect():
    return R.extract_from_index(P, cfg=object())["indicators"]["duration"]


def choose(value, **more):
    return server.api_reg_choose({}, dict(project=P, key="duration", value=value, **more))


def page(**more):
    return server.api_scan(dict(project=P, key="duration", **more), {})[1].decode()


def test_no_silent_rewrite(setup):
    path = R.registry_path(P)
    raw = path.read_bytes()
    assert row()["legacy"] and row()["review"] and row()["conflict"]
    with pytest.raises(ValueError, match="заново"):
        choose("6.3")
    assert path.read_bytes() == raw
    assert not section_gen._generation_indicators(P)["duration"]["value"]
    assert path.read_bytes() == raw
    d = collect()
    assert d["source"] == "chosen" and d["value"] == "6.3" and d["conflict"]
    assert page() == "стр. 63"
    assert row()["review"] and not row()["legacy"]
    one, = row()["variants"]
    assert one["value"] == "23" and "23,0" in one["quote"] and "1,0" not in one["quote"]
    assert not section_gen._generation_indicators(P)["duration"]["value"]
    assert not section_gen._generation_indicators(P)["duration"]["variants"]
    assert page(vi="0") == "стр. 73"
    choose("23", stamp=row()["stamp"])
    assert row()["value"] == "23" and not row()["review"] and not row()["conflict"]
    assert page() == "стр. 73"
    assert section_gen._generation_indicators(P)["duration"]["value"] == "23"
    assert not collect()["conflict"]


def test_preserve_other_complexes(monkeypatch, setup):
    monkeypatch.setattr(volumes, "pk_of", lambda token, project: token[-1] if token else None)
    current = legacy()
    snapshot = deepcopy(current)
    out = volumes.passport(P, indicators=current)
    assert {k: v["duration"]["value"] for k, v in out.items()} == {"2": "9.5", "3": "8"}
    assert snapshot == current


def test_no_bridge_fallback(monkeypatch, setup):
    monkeypatch.setattr(volumes, "pk_of", lambda token, project: token[4] if token else None)
    current = legacy()
    current["duration"]["variants"].append(variant("4.5", 12, "ПОС том 5.1.1.2.pdf"))
    out = volumes.passport(P, indicators=duration.for_documents(current))
    assert "1" not in out
    assert {k: v["duration"]["value"] for k, v in out.items()} == {"2": "9.5", "3": "8"}


def test_two_durations_in_a_single_file(monkeypatch, setup):
    R.save_registry(P, {"indicators": {}})
    setup.insert(0, SimpleNamespace(id=12, payload=dict(source(12), text="Срок строительства 7 мес.")))
    assert collect()["conflict"] and row()["review"] and not row()["legacy"]
    assert not section_gen._generation_indicators(P)["duration"]["value"]
    monkeypatch.setattr(volumes, "pk_of", lambda token, project: "1")
    assert not volumes.passport(P).get("1", {}).get("duration")
    choose("23")
    assert not row()["review"]
    assert volumes.passport(P)["1"]["duration"]["value"] == "23"


def test_single_legacy_choice_requires_rescan(setup):
    rec = legacy()
    rec["duration"]["variants"] = rec["duration"]["variants"][:1]
    assert not duration.for_documents(rec)["duration"]["value"]


def test_source_in_specific_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    root = R.project_paths(P)["uploads"]
    (root / "папка").mkdir(parents=True, exist_ok=True)
    (root / "папка" / "том.png").write_bytes(b"right")
    (root / "том.png").write_bytes(b"wrong")
    for path in ["папка/том.png", "папка\\том.png"]:
        assert R.render_source_page(P, path, "") == b"right"
    for path in ["чужая/том.png", "../том.png", "папка/../том.png", "/том.png", "C:\\том.png"]:
        assert not R.render_source_page(P, path, "")


def test_damaged_saved_page(setup, monkeypatch):
    d = collect()
    path = R.project_paths(P)["root"] / d["scan"]
    path.write_bytes(b"wrong page")
    assert page() == "стр. 63"
    monkeypatch.setattr(R, "render_source_page", lambda *args: None)
    with pytest.raises(FileNotFoundError):
        page()


def test_unrelated_scan_does_not_replace_selected(setup, monkeypatch):
    collect()
    reg = R.load_registry(P)
    d = reg["indicators"]["duration"]
    d["scan"] = d["variants"][0]["scan"]
    R.save_registry(P, reg)
    assert page() == "стр. 63"
    monkeypatch.setattr(R, "render_source_page", lambda *args: None)
    with pytest.raises(FileNotFoundError):
        page()
    assert page(vi=0) == "стр. 73"


def test_manual_form_changed(setup):
    old = dict(project=P, key="duration", value="24", stamp=row()["stamp"])
    server.api_reg_set({}, old)
    with pytest.raises(ValueError, match="изменился"):
        server.api_reg_set({}, dict(old, value="25"))
    assert row()["value"] == "24"


def test_clean_project(setup):
    R.save_registry(P, {"indicators": {}})
    rec = collect()
    assert rec["value"] == "23" and rec["source"] == "auto"
    assert not rec["conflict"] and page() == "стр. 73"
    assert len(rec["variants"][0]["sources"]) == 1
    assert row()["quote"].endswith("23,0")


def test_no_overwriting_manual(setup):
    collect()
    old = row()["stamp"]
    R.set_value(P, "duration", "24", note="Решение специалиста")
    with pytest.raises(ValueError, match="изменился"):
        choose("23", stamp=old)
    with pytest.raises(ValueError, match="изменился"):
        page(vi="0", stamp=old)
    with pytest.raises(ValueError, match="больше нет"):
        choose("5")
    assert not row()["has_scan"] and row()["manual"]
    with pytest.raises(FileNotFoundError):
        page()
    d = collect()
    assert d["value"] == "24" and d["note"] == "Решение специалиста" and not d.get("scan")
    assert page(vi="0") == "стр. 73"
    choose("23", stamp=row()["stamp"])
    assert page() == "стр. 73"
    assert not R.load_registry(P)["indicators"]["duration"].get("note")


@pytest.mark.parametrize("vi", ["-1", "4", "999"])
def test_stale_index(setup, vi):
    with pytest.raises(ValueError):
        page(vi=vi)


def test_same_number_other_page(setup):
    collect()
    choose("23")
    setup[-1].payload["loc"] = "стр. 75"
    setup.pop(-2)
    d = collect()
    assert d["conflict"] and row()["review"]
    assert page() == "стр. 73" and page(vi="0") == "стр. 75"
    choose("23")
    assert not row()["review"] and page() == "стр. 75"


def test_rebuild_while_user_is_editing(setup, monkeypatch):
    saved = R.render_source_page
    def render(*args):
        R.set_value(P, "duration", "16", note="ручное")
        return saved(*args)
    monkeypatch.setattr(R, "render_source_page", render)
    d = collect()
    assert not d.get("scan") and d["source"] == "manual" and d["value"] == "16"
    assert d["note"] == "ручное" and not d["conflict"]
