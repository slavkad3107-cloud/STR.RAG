"""Автосбор использует редакцию, выбранную специалистом в «Версиях документов»."""
from types import SimpleNamespace

from pmoos.data import registry
from pmoos.index import vectorstore
from pmoos.paths import project_paths
from pmoos.versioning import versions


def test_extract_from_index_respects_selected_file(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    project = "Проверка редакций"
    up = project_paths(project)["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    first, second = "ПЗ изм1.txt", "ПЗ изм2.txt"
    points = []
    for i, (name, value) in enumerate(((second, "2537"), (first, "7851"))):
        text = f"Площадь участка {value} м²."
        (up / name).write_text(text, encoding="utf-8")
        points.append(SimpleNamespace(id=i, payload={"file": name, "section": "PZ",
                                                     "loc": "стр. 1", "text": text}))
    group, = versions.analyze_versions(project)["groups"]

    class Store:
        def __init__(self, cfg, dim):
            pass

        def client(self):
            return self

        def scroll(self, **kwargs):
            return points, None

        def close(self):
            pass

    monkeypatch.setattr(vectorstore, "VectorStore", Store)
    monkeypatch.setattr(registry, "render_source_page",
                        lambda project, file, loc: b"preview" if file == second else None)

    def collect():
        registry.extract_from_index(project, cfg=object())
        return registry.load_registry(project)["indicators"]["area_plot"]

    versions.set_current_version(project, group, second)
    old = collect()
    assert old["value"] == "2537" and old["scan"]
    versions.set_current_version(project, group, first)
    active = collect()
    assert active["value"] == "7851" and not active["conflict"]
    assert active["provenance"]["file"] == first and not active.get("scan")
    assert [v["value"] for v in active["variants"]] == ["7851"]

    registry.set_value(project, "area_plot", "8642")
    versions.set_current_version(project, group, second)
    manual = collect()
    assert manual["source"] == "manual" and manual["value"] == "8642"
    assert [v["value"] for v in manual["variants"]] == ["2537"]
