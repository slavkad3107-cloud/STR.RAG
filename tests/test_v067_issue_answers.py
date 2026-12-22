"""Сдаточные документы с подтверждёнными приложениями и первоисточниками."""
from copy import deepcopy
import json

from docx import Document
from openpyxl import load_workbook
import pytest

from pmoos.output import answers_table as table
from pmoos.output.docx_writer import _REPORT_NAME
from pmoos.paths import project_paths


PROJECT = "Порт"
NOTICE = "Внесение правки не подтверждено"
TITLE = "Протокол измерений"
FILENAME = "Приложения/001_01_файл.pdf"


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    pp = project_paths(PROJECT)
    pp["answers"].write_bytes(b'{"answers":[]}')
    pp["out"].mkdir()
    return pp


def answer(**kwargs):
    a = dict(number="7", status="accepted", remark="Уточнить сведения", answer="Изменения внесены.",
             edit_location="Том 6.1, раздел 4", edit_was="До", edit_shall="После", target_volumes=["6.1"],
             attachments=[TITLE], requires_docs=True,
             sources=[dict(file="Отчёт.pdf", section="OOS", loc="17, таблица 4", snippet="Закрытая выдержка")])
    return dict(a, **kwargs)


def file(**kwargs):
    entry = dict(slot="a1", title=TITLE, name="файл.pdf", filename=FILENAME, available=True, verified=True,
                 sha256="d" * 64, size=1, comment="Внутренняя запись", reason="Подтверждено")
    return dict(entry, **kwargs)


def source(**kwargs):
    ref = dict(file="Отчёт.pdf", loc="17, таблица 4", text="Закрытая выдержка", verified=True,
               proof="Служебное обоснование", sha256="c" * 64, reason="Сверено")
    return dict(ref, **kwargs)


def decision(**kwargs):
    checked = dict(kind="manual", place="Таблица 4", filename="Том 6.1.docx", before="До", after="После")
    d = dict(complete=True, volumes={"6.1": checked}, attachments=[file()], sources=[source()])
    return {"7": dict(d, **kwargs)}


def build(dest, a, d):
    backup = deepcopy((a, d))
    result = table.build_issue_documents(PROJECT, dest, d, answers=[a])
    assert (a, d) == backup
    text = {}
    for key, path in result.items():
        if key == "answers_docx":
            row = Document(path).tables[0].rows[1]
            text[key] = "\n".join(c.text for c in row.cells)
            continue
        wb = load_workbook(path)
        try:
            for ws in wb:
                cells = [c for row in ws for c in row]
                assert all(c.data_type != "f" for c in cells)
                if ws is wb.active:
                    text[key] = "\n".join(str(c.value or "") for c in cells)
                elif ws.title == "Приложения и источники":
                    text["details"] = "\n".join(str(c.value or "") for c in cells)
        finally:
            wb.close()
    assert "details" in text
    return text


def report(project, *titles):
    row = dict(number="7", status="вручную", mode="manual", attachments=list(titles))
    data = {"volumes": [{"volume": "Том 6.1.docx", "rows": [row]}]}
    dest = project["out"] / (_REPORT_NAME + ".json")
    dest.write_text(json.dumps(data), "utf8")
    return dest


def test_exact_materials_in_all_documents(project, tmp_path):
    path = report(project, TITLE)
    original = path.read_bytes()
    output = build(tmp_path / "new", answer(), decision())
    assert path.read_bytes() == original and project["answers"].read_bytes() == b'{"answers":[]}'
    assert TITLE not in output.pop("gaps")
    for value in output.values():
        assert value.count(TITLE) == 1 and value.count(FILENAME) == 1
        assert "Включено в комплект" in value and "ПРИЛОЖИТЬ" not in value.upper()
        assert "Первоисточник проверен" in value
        assert "Отчёт.pdf" in value and "17, таблица 4" in value
        assert "Закрытая выдержка" not in value and "Служебное обоснование" not in value
        assert "Внутренняя запись" not in value and "d" * 64 not in value and "c" * 64 not in value
        assert NOTICE not in value


def test_volume_only_requirement(project, tmp_path):
    extra = "Дополнительная выписка"
    report(project, TITLE, extra)
    with pytest.raises(ValueError, match="№7.*выписка"):
        build(tmp_path / "bad", answer(), decision())
    output = build(tmp_path / "work", answer(), decision(complete=False))
    for value in output.values():
        assert extra in value and "Приложение не включено" in value
    assert FILENAME not in output["gaps"] and TITLE not in output["gaps"]
    second = "Приложения/001_02_выписка.pdf"
    files = [file(), file(title=extra, slot="a2", name="выписка.pdf", filename=second)]
    output = build(tmp_path / "ready", answer(), decision(attachments=files))
    assert extra not in output.pop("gaps")
    for value in output.values():
        assert extra in value and second in value


@pytest.mark.parametrize("change", [
    {"verified": False}, {"verified": 1}, {"available": False}, {"size": 0}, {"size": True},
    {"sha256": ""}, {"name": ""}, {"comment": " "}, {"slot": ""}, {"filename": ""},
    {"filename": "../файл.pdf"}, {"filename": "Приложения/../файл.pdf"}, {"title": "Другое требование"},
])
def test_bad_proof_never_publishes(project, tmp_path, change):
    bad = [file(**change)]
    with pytest.raises(ValueError, match="№7"):
        build(tmp_path / "bad", answer(), decision(attachments=bad))
    assert not (tmp_path / "bad").exists()
    assert table.issue_needs_data(answer(), bad)


@pytest.mark.parametrize("change", [
    {"verified": False}, {"verified": 1}, {"file": "Другой.pdf"}, {"loc": "12"},
    {"text": "Иная выдержка"}, {"proof": None}, {"sha256": "bad"},
])
def test_missing_or_different_sources(project, tmp_path, change):
    with pytest.raises(ValueError, match="№7"):
        build(tmp_path / "bad", answer(), decision(sources=[source(**change)]))
    assert not (tmp_path / "bad").exists()


def test_unverified_source_is_not_support(project, tmp_path):
    d = decision(complete=False, sources=[source(verified=False, reason="Изменилась редакция")])
    output = build(tmp_path / "work", answer(), d)
    for value in output.values():
        assert "Первоисточник не проверен" in value and "Изменилась редакция" in value
        assert "17, таблица 4" in value and "Отчёт.pdf" in value
    assert TITLE not in output["gaps"]
    assert NOTICE in output["answers_xlsx"]
    with pytest.raises(ValueError, match="№7"):
        build(tmp_path / "missing", answer(), decision(sources=[]))


def test_unavailable_file_never_listed_as_included(project, tmp_path):
    d = decision(complete=False, attachments=[file(verified=False, reason="Решение отозвано")])
    output = build(tmp_path / "work", answer(), d)
    for value in output.values():
        assert "Приложение не включено" in value and "Решение отозвано" in value
        assert FILENAME not in value


def test_attachment_only_explanation(project, tmp_path):
    a = answer(answer="Данные приведены в приложении.", target_volumes=[], edit_was="", edit_shall="",
               edit_location="")
    assert table._explanation(a, attachments=[file()])
    assert not table.issue_needs_data(a, [file()])
    assert not table._explanation(a)
    for fields in (dict(missing_data="Нужна справка"), dict(answer="Требуется справка."),
                   dict(answer="Не хватает данных.")):
        assert table.issue_needs_data(dict(a, **fields), [file()])
    d = decision(no_change=True, volumes={}, sources=[source(sha256="")])
    output = build(tmp_path / "new", a, d)
    assert "Разъяснение проверено" in output["answers_docx"]
    assert "Разъяснение без правки томов" in output["changes"]
    assert FILENAME in output["changes"] and TITLE not in output["gaps"]


def test_separate_same_titles_and_preserve_distinct_requisites():
    one, two = "Протокол № 11 от 15.06.2026", "Протокол № 12 от 15.06.2026"
    a = answer(attachments=[one, two])
    rows = [dict(attachments=[one.replace(" ", "   "), two, TITLE]), dict(attachments=[TITLE])]
    assert table.issue_attachment_titles(a, rows) == [one, two, TITLE]
