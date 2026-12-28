"""Оригиналы и подсказки для листов, которые нельзя найти по тексту."""
import json
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.output import source_books as books

sample = runpy.run_path(str(Path(__file__).with_name("test_v069_source_page.py")))["Sample"]


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc = sample(tmp_path)
    doc.registry = doc.root / "versions.json"
    doc.row = dict(file=doc.name, is_current=True, raw_sha=doc.sha)
    doc.group = dict(current_file=doc.name, versions=[doc.row])

    def save():
        doc.registry.write_text(json.dumps(dict(project=doc.project, groups={"g": doc.group})), "utf8")

    doc.register = save
    save()
    doc.answer = dict(number="7", status="draft", sources=[], retrieved_sources=[],
                      target_volumes=["2"], remark="Проверить графику")
    doc.args = dict(project=doc.project, number="7", revision="R")
    monkeypatch.setattr(server, "_citation_card", lambda q: ({}, doc.answer))
    return doc


def request(doc, page=1):
    menu = server.api_source_review({}, dict(doc.args, action="books"))
    book, = menu["books"]
    assert book["file"] == doc.name and book["sha256"] == doc.sha
    return dict(doc.args, book=book["book"], page=str(page))


def test_raw_without_search_or_corpus(case):
    q = request(case)
    before = json.dumps(case.answer)
    assert server.api_source_page(q, b"")["missing"]
    result = server.api_source_page(q, case.raw)
    assert result["image"].startswith("data:image/png;base64,") and result["pages"] == 2
    assert result["navigation"]["status"] and result["navigation"]["hints"] == []
    assert server.api_source_page(dict(q, page="2", nav="0"), case.raw)["image"] != result["image"]
    assert not (case.root / "tmp_uploads").exists() and json.dumps(case.answer) == before


@pytest.mark.parametrize("key,value", [
    ("page", ""), ("page", False), ("page", 0), ("page", "01"), ("page", "3"),
    ("page", "1.0"), ("page", -1), ("page", "1\n"), ("page", "1"*50),
    ("number", "8"), ("revision", "R2"), ("pool", "found"), ("ordinal", "0"),
    ("book", "other.pdf"), ("book", None), ("check", "mass"), ("lookup", "X"),
    ("file", "../Том №2.PDF"), ("action", "add_found"),
])
def test_wrong_card_page_or_mixed_request(case, key, value):
    with pytest.raises(ValueError):
        server.api_source_page(dict(request(case), **{key: value}), case.raw)


@pytest.mark.parametrize("change", ["duplicate", "absent", "edition", "hash", "disabled",
                                    "path", "new", "index", "project", "status"])
def test_stale_selection(case, change):
    q = request(case)
    if change == "index":
        case.index["index_generation"] = 2
    elif change == "status":
        case.info["status"] = "error"
    elif change == "new":
        case.info["version"] = "новая"
    elif change == "edition":
        case.row["raw_sha"] = "0"*64
    elif change == "hash":
        case.info.pop("raw_sha")
    elif change == "duplicate":
        case.group["versions"].append(case.row)
    elif change == "disabled":
        case.row["is_current"] = False
    elif change == "path":
        case.row["file"] = case.group["current_file"] = case.name.split("/")[-1]
    case.save()
    case.register()
    if change == "absent":
        case.registry.rename(case.root / "old.json")
    if change == "project":
        data = json.loads(case.registry.read_text("utf8"))
        case.registry.write_text(json.dumps(dict(data, project="Другой")), "utf8")
    with pytest.raises(ValueError):
        server.api_source_page(q, case.raw)


@pytest.mark.parametrize("folder", ["tmp_uploads", "corr_sources/_orig"])
def test_recheck_local_after_navigation(case, folder, monkeypatch):
    path = case.place(folder)
    q = request(case)
    monkeypatch.setattr(books.corpus, "_index", lambda *a: (None, {}, {case.name: []}))
    monkeypatch.setattr(books.corpus, "_document", lambda *a: None)

    def replace(*_):
        path.write_bytes(case.raw + b"\n")
        return {"hints": []}

    monkeypatch.setattr(books, "_navigation", replace)
    with pytest.raises(ValueError, match="изменился"):
        server.api_source_page(q, b"")


def rows(*pairs):
    return [(None, text, dict(page_number=n, chunk_index=i)) for i, (n, text) in enumerate(pairs)]


def test_footer_on_separate_line():
    line = "Приложение 3.2\nРасчет максимально-разовых и валовых выбросов\n184"
    item = books._navigation(rows((1, line)), 2)["hints"][-1]
    assert item["after"] == 1 and "Приложение 3.2" in item["title"] and "184" not in item["title"]


def test_navigation_is_physical_and_separate():
    line = "Приложение 3.2. Расчет выбросов загрязняющих веществ в период эксплуатации"
    parts = rows((1, "Лист 184\nПодп. Дата\n"+line), (2, "185"), (4, "| "*240+"ПЛАН ПОТОКА"))
    result = books._navigation(parts, 4)
    a, b, c = result["hints"]
    assert a == dict(page=2, title="После PDF 1 · "+line, after=1)
    assert b["page"] == 3 and b["after"] is None
    assert c["page"] == 4 and "ПЛАН ПОТОКА" in c["title"] and c["after"] is None


@pytest.mark.parametrize("heading", [
    "Оглавление\nПриложение 3.2 Расчёт движения на перспективу 186",
    "Содержание\nПриложение 3.2 Расчёт движения на перспективу",
    "Приложение 3.2. Заголовок ............ 186",
    "Приложение 3.2. Заголовок\nПриложение 3.3. Другой заголовок",
    "Как указано в приложении 3.2", "Приложение 3.2 Расчёт движения 186",
])
def test_no_label_from_contents(heading):
    result = books._navigation(rows((1, heading)), 2)
    assert result["hints"][-1] == dict(page=2, title="Нет текста в индексе", after=None)


@pytest.mark.parametrize("n", [None, "1", True, 0, -1, 3])
def test_no_guess_when_page_unknown(n):
    assert not books._navigation(rows((n, "Подпись")), 2)["hints"]
