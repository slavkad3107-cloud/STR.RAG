"""Оглавление читается без запуска Word. Номера требуют независимой повторной пагинации."""
import io
import subprocess
import zipfile

from docx import Document
from lxml import etree as ET
import pytest

from app.gui import server
from pmoos.ingest.sections import target_name
from pmoos.output import section_contents as toc
from pmoos.pipeline import section_gen as gen, section_status
from test_v062_E_gen import _env

NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def xml(data, name="word/document.xml"):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return ET.fromstring(archive.read(name))


def path(e, query):
    return e.xpath(query, namespaces=NS)


def pages(data):
    return path(xml(data), "//w:sdt//w:fldSimple/w:r/w:t/text()")


def make(n):
    doc = Document()
    doc.add_paragraph("Образец")
    pos = toc.placeholder(doc)
    for i in range(n):
        doc.add_heading(f"{i+1}. Имя {i%5} & <проверка>", level=1+i%4)
        doc.add_paragraph("Обычный абзац с текстом «Содержание».")
        if i % 10 == 0:
            doc.add_table(rows=2, cols=2)
    toc.service_heading(doc, "Аудит")
    return doc, pos


@pytest.mark.parametrize("size", [1, 4, 71, 251])
def test_internal_links_match_real_headings(size, monkeypatch):
    monkeypatch.setattr(toc, "_measure", lambda *_: pytest.fail("Запуск Word выключен"))
    data, summary = toc.render(*make(size), False)
    tree = xml(data)
    assert summary == {"entries": size, "pages": None, "status": "links"}
    assert pages(data) == ["→"] * size
    assert path(tree, "//w:instrText/text()") == [' TOC \\o "1-4" \\h \\z ']
    assert path(tree, "//w:fldChar/@w:fldCharType") == ["begin", "separate", "end"]
    assert path(xml(data, "word/footer1.xml"), "//w:fldSimple/@w:instr") == ["PAGE"]
    href = path(tree, "//w:hyperlink/@w:anchor")
    assert len(set(href)) == size
    assert href == path(tree, "//w:bookmarkStart/@w:name")
    assert path(tree, "//w:bookmarkStart/@w:id") == path(tree, "//w:bookmarkEnd/@w:id")
    assert [f"PAGEREF {a} \\h" for a in href] == path(tree, "//w:sdt//w:fldSimple/@w:instr")
    assert path(tree, "//w:hyperlink/w:r/w:t/text()") == path(tree, "//w:p[w:bookmarkStart]/w:r/w:t/text()")
    assert path(tree, "//w:sdt//w:pStyle/@w:val") == [f"TOC{1+i%4}" for i in range(size)]
    styles = xml(data, "word/styles.xml")
    for level in range(1, 5):
        prefix = f"//w:style[@w:styleId='TOC{level}']"
        assert path(styles, prefix + "/w:name/@w:val") == [f"toc {level}"]
        assert not path(styles, prefix + "/@w:customStyle")
    assert not path(tree, "//w:sdt//w:bookmarkStart|//w:sdt//w:tbl")
    assert "Аудит" not in "".join(path(tree, "//w:sdt//w:t/text()"))
    assert not path(tree, "//w:hyperlink/@*[local-name()='id']")
    assert len(Document(io.BytesIO(data)).tables) == (size+9)//10


@pytest.mark.parametrize("sets", [
    [(7, 2, 4), (7, 2, 4)], [(6, 2, 3), (7, 3, 5), (7, 3, 5)],
])
def test_confirmed_pages_must_have_been_measured_again(monkeypatch, sets):
    measured = []
    def measure(data, n):
        assert n == 2
        previous = sets[len(measured)-1]
        assert pages(data) == (list(map(str, previous[1:])) if measured else ["→", "→"])
        measured.append(data)
        return sets[len(measured)-1]
    monkeypatch.setattr(toc, "_measure", measure)
    data, report = toc.render(*make(2), True)
    assert data == measured[-1] and len(measured) == len(sets)
    assert report == dict(status="word", entries=2, pages=7)


@pytest.mark.parametrize("fail", [
    FileNotFoundError(), PermissionError(), subprocess.TimeoutExpired("Word", 100), ValueError(),
    subprocess.CalledProcessError(1, ["word"]), (3, 2), (4, 3, 2), (4, 2, 5), (5, 1, 4), (),
])
def test_failed_measurement_cannot_leak_unconfirmed_pages(monkeypatch, fail):
    def measure(data, n):
        if pages(data) == ["→", "→"]:
            return (6, 2, 5)
        if isinstance(fail, Exception):
            raise fail
        return fail
    monkeypatch.setattr(toc, "_measure", measure)
    data, report = toc.render(*make(2), True)
    assert pages(data) == ["→", "→"]
    assert report == dict(status="unavailable", entries=2, pages=None)


def test_drifting_layout_does_not_loop_forever(monkeypatch):
    seq = iter([(3, 2), (4, 2), (4, 3)])
    monkeypatch.setattr(toc, "_measure", lambda *_: next(seq))
    data, report = toc.render(*make(1), True)
    assert pages(data) == ["→"] and report["status"] == "unstable"


@pytest.mark.parametrize("target", ["OOS", "IEI", "OCENKA"])
def test_real_forms_legacy_reader_does_not_treat_index_as_body(target, tmp_path, monkeypatch):
    name = "Проверка"
    _env(tmp_path, monkeypatch, name)
    original_units = gen.form_units(target)
    out = gen.run_section_gen(name, target, retrieve=lambda _: [], chat=lambda *_: pytest.fail("ИИ"))
    public = server.api_gen_state({"project": name}, None)
    assert public["output"] == str(out)
    info = public["report"]["contents"]
    assert info["status"] == "links" and info["entries"] >= len(original_units)+1
    assert public["report"]["empty"] == len(original_units)
    document = Document(out)
    assert document.paragraphs[0].text == f"{target_name(target)} — проект раздела, сформированный ИИ ({name})"
    assert not any("F9" in p.text for p in document.paragraphs)
    legacy = section_status._legacy(document, target, len(original_units), len(original_units))
    assert legacy["empty"] == len(original_units) and legacy["formed"] == 0
    assert sum(1 for r in legacy["rows"] if r["kind"] == "search") == len(original_units)
    assert not any("Ведомость мест" in t or "использованные при генерации" in t
                   for t in path(xml(out.read_bytes()), "//w:sdt//w:t/text()"))


def test_new_files_are_rechecked_even_after_layout(tmp_path, monkeypatch):
    name = "Контроль"
    _env(tmp_path, monkeypatch, name)
    out = gen.run_section_gen(name, retrieve=lambda _: [], chat=lambda *_: "")
    expected = out.read_bytes()
    sig = gen._source_signature(name)
    calls = []
    def changed(data, n):
        calls.append(n)
        monkeypatch.setattr(gen, "_source_signature", lambda _: "другая редакция")
        return (3, *([2]*n))
    monkeypatch.setattr(toc, "_measure", changed)
    with pytest.raises(RuntimeError, match="изменились"):
        gen._write_docx(name, "OOS", "Черновик", [], "", source_sig=sig, paginate=True)
    assert len(calls) == 2 and out.read_bytes() == expected
    assert list(out.parent.glob("*.docx")) == [out]


@pytest.mark.parametrize("value,expected", [(True, True), (False, False), ("false", False), (None, False)])
def test_page_measurement_passes_only_explicit_setting(value, expected, tmp_path, monkeypatch):
    name = "Пример"
    _env(tmp_path, monkeypatch, name)
    received = {}
    def start(p, target, **kw):
        received.update(kw)
        return 81
    monkeypatch.setattr(gen, "start_background", start)
    assert server.api_gen({}, dict(project=name, target="OOS", word_pages=value))["pid"] == 81
    assert received["paginate"] is expected


@pytest.mark.parametrize("line", [
    "### Источники:", "### Примечание:", "### ◈ ВНЕСТИ: данные по объёмам", "### ◈ ПРОВЕРИТЬ: таблицу",
    "### 4.2. Содержание", "1. Введение ....... 3", "### Список литературы", "### Приложения",
    "### Приложения (текстовая часть)", "### Приложения (графическая часть)", "### Источники: том ПОС",
])
def test_artificial_headings_stay_in_body(line):
    doc = Document()
    raw = line + "\n### Источники выбросов\nТекст.\n### Период строительства\nОписание состава работ."
    gen._write_body(doc, raw, "5.4", 2)
    assert gen._body_heading_count(raw) == 2
    assert [p.text for p in doc.paragraphs if p.style.name == "Heading 3"] == [
        "5.4.1. Источники выбросов", "5.4.2. Период строительства"]
    first = doc.paragraphs[0]
    assert first.style.name == "Normal" and line.split()[-1] in first.text


@pytest.mark.parametrize("punctuation", [".", ")"])
def test_no_phantom_heading_at_end_of_list(punctuation):
    lines = ["Снятие почвы", "Накопление почвы", "Вывоз почвы"]
    text = "\n\n".join(f"{i}{punctuation} {s}" for i, s in enumerate(lines, 1))
    doc = Document()
    gen._write_body(doc, text, "5.4", 2)
    assert gen._body_heading_count(text) == 0
    assert [p.text for p in doc.paragraphs] == [f"{i}) {s}" for i, s in enumerate(lines, 1)]


def test_table_rows_keep_values_and_names_on_the_same_page():
    doc = Document()
    pos = toc.placeholder(doc)
    doc.add_heading("Выбросы", 1)
    raw = ("| Код | Наименование | Выброс, т/год |\n|---|---|---|\n"
           + "| 0304 | Азот (II) оксид (Азота оксид) | 0,582817 |\n" * 50)
    gen._write_body(doc, raw, "5.4", 2)
    data, _ = toc.render(doc, pos, False)
    tree = xml(data)
    assert len(path(tree, "//w:tbl/w:tr/w:trPr/w:cantSplit")) == 51
    assert len(path(tree, "//w:tbl/w:tr/w:trPr/w:tblHeader")) == 1
    assert path(tree, "//w:tbl/w:tr[last()]/w:tc/w:p/w:r/w:t/text()") == [
        "0304", "Азот (II) оксид (Азота оксид)", "0,582817"]
