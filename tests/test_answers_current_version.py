import pickle

import pytest

from pmoos.output.answers_table import _delivery_statuses, _with_corr, review_flags
from pmoos.paths import project_paths
from pmoos.pipeline import volumes
from pmoos.pipeline.volume_tables import volume_chunks
from pmoos.retrieval.hybrid import HybridRetriever
from pmoos.versioning import versions


def test_selected_document_controls_source_and_number_checks_without_restart():
    project = "Смена редакции"
    pp = project_paths(project)
    pp["uploads"].mkdir(parents=True, exist_ok=True)
    first, second = "ПЗ изм1.txt", "ПЗ изм2.txt"
    rows = ["Площадь участка 7851 м².", "Площадь участка 2537 м²."]
    payloads = []
    for file, text in zip((first, second), rows):
        (pp["uploads"] / file).write_text(text, encoding="utf-8")
        payloads.append({"file": file, "section": "PZ", "page_number": 2})
    (pp["root"] / "bm25_corpus.pkl").write_bytes(pickle.dumps(dict(texts=rows, payloads=payloads)))
    key, = versions.analyze_versions(project)["groups"]
    retriever = HybridRetriever.__new__(HybridRetriever)
    a = {"answer": rows[1], "number": "1", "status": "proposed",
         "sources": [{"file": second, "loc": "стр. 2", "snippet": rows[1]}]}
    try:
        for selected, other, expected in ((second, first, "2537"), (first, second, "7851"), (second, first, "2537")):
            versions.set_current_version(project, key, selected)
            assert retriever._inactive(project) == {other}
            assert volumes.project_number_pairs(project)[1] == {(expected, "m2")}
            assert set(volumes._project_corpus(project)["pages"]) == {(selected, 2)}
            assert [r["file"] for r in volume_chunks(project, [first, second])] == [selected]
            _, statuses, meta = _delivery_statuses(project, [a])
            flags = review_flags(_with_corr(a, statuses, meta=meta))
            assert any("отключённая редакция" in f for f in flags) == (other == second)
        with pytest.raises(ValueError):
            versions.set_current_version(project, key, "Отсутствует.txt")
        assert versions.inactive_files(project) == {first}
    finally:
        volumes._PROJECT_KEYS.clear()
