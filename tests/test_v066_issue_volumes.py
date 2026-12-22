"""Проверка отбора документов из выпуска и сохранённых возвратов, только учебные проекты."""
import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from pmoos.output import docx_writer, manual_review, returned_docx
from pmoos.output.issue_volumes import inspect_volumes
from pmoos.paths import project_paths
from pmoos.projects import create_project


def _bytes(doc):
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _edit(raw, changes):
    buf = BytesIO()
    with ZipFile(BytesIO(raw)) as src, ZipFile(buf, "w") as dst:
        for name in src.namelist():
            value = src.read(name)
            if name in changes:
                value = changes[name](value)
            dst.writestr(name, value)
        for name in changes.keys() - set(src.namelist()):
            dst.writestr(name, changes[name](b""))
    return buf.getvalue()


class Case:
    def __init__(self):
        self.project = "Учебный выпуск 066"
        create_project(self.project)
        paths = project_paths(self.project)
        self.root, out = paths["root"], paths["out"]
        out.mkdir(exist_ok=True)
        self.src = out / "Том 6.1_КОРР.docx"
        self.report = out / (docx_writer._REPORT_NAME + ".json")
        self.rows = [
            dict(number="1", mode="manual", was="Высота 10 м.", shall="Высота 12 м."),
            dict(number="2", mode="manual", was="Азот", shall="Диоксид азота"),
            dict(number="3", mode="replace", verified=True, shall="Расход 110 л.", where="п. 5"),
            dict(number="4", mode="skip", note="Нет документа"),
        ]
        self.volume = dict(volume="Том 6.1.docx", output=self.src.name, rows=self.rows, from_pdf=True)
        self.data = dict(at="2026-01-01", release_id="sample", volumes=[self.volume], output_keys={})
        self.doc = Document()
        self.doc.add_heading("Источники", 1)
        self.doc.add_paragraph("Высота 10 м.")
        self.doc.add_paragraph("Расход 110 л.")
        self.doc.add_paragraph("Пояснение к параметрам.")
        self.doc.sections[0].header.paragraphs[0].text = "Редакция 1"
        table = self.doc.add_table(rows=2, cols=2)
        for cell, text in zip(table._cells, ["Вещество", "Группа", "Азот", "Основная"]):
            cell.text = text
        self.save()

    def save(self):
        self.doc.save(self.src)
        self.data["output_keys"][self.src.name] = docx_writer._file_key(self.src)
        self.report.write_text(json.dumps(self.data), "utf-8")

    def view(self):
        return manual_review.report_view(self.project)

    def args(self, i=0, **kw):
        report = self.view()
        v = report["volumes"][0]
        row = v["rows"][i]
        return dict(project=self.project, release=report["review_release"], volume_index=0,
                    volume=v["volume"], row_index=i, number=row["number"], revision=v["returned"]["revision"],
                    decision_revision=row.get("comparison", {}).get("decision_revision", 0), **kw)

    def change(self):
        doc = Document(self.src)
        doc.paragraphs[1].text = self.rows[0]["shall"]
        return doc

    def upload(self, data=None):
        return returned_docx.process(self.project, self.args(name="Редакция.docx"),
                                     data if data is not None else _bytes(self.change()))

    def decide(self, i=0, action="accept"):
        returned_docx.process(self.project, self.args(i, action=action, comment="Размер сверили."))

    def inspect(self, report=None):
        return inspect_volumes(self.project, self.view() if report is None else report)[0]

    def original(self, report=None):
        result = self.inspect(report)
        assert result["source"] == "original" and Path(result["path"]) == self.src
        assert result["sha256"] == docx_writer._file_key(self.src)
        assert result["warning"]
        assert [x["kind"] for x in result["rows"]] == ["open", "open", "auto", "open"]
        return result

    @property
    def journal(self):
        return next((self.root / "manual_returns").glob("*/review.json"))


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    return Case()


def test_accepted_one_change_keeps_other_manual_open_and_auto_verified(case):
    case.original()
    case.upload()
    case.original()
    case.decide()
    result = case.inspect()
    assert result["source"] == "returned", result["warning"]
    assert result["volume"] == case.volume["volume"] and result["token"] == "6.1"
    assert result["from_pdf"] is True and not result["warning"]
    assert result["sha256"] == docx_writer._file_key(Path(result["path"]))
    assert [r["number"] for r in result["rows"]] == list("1234")
    assert [r["kind"] for r in result["rows"]] == ["manual", "open", "auto", "open"]
    assert result["rows"][0]["place"] == "Абзац 2"
    assert result["rows"][2]["place"] == "п. 5"


def test_whole_return_only_after_both_exact_changes_including_selected_cell(case):
    returned_docx.process(case.project, case.args(1, action="target", index=6, before="Азот", after="Водород"))
    doc = case.change()
    doc.tables[0].cell(1, 0).text = "Водород"
    case.upload(_bytes(doc))
    case.decide()
    case.original()
    case.decide(1)
    old = case.view()
    result = case.inspect(old)
    assert result["source"] == "returned", result["warning"]
    assert "ячейка 1" in result["rows"][1]["place"]
    case.decide(1, "revoke")
    case.original(old)
    case.original()
    case.decide(1)
    assert case.inspect()["source"] == "returned"


def test_extra_change_outside_approved_text(case):
    doc = case.change()
    doc.paragraphs[3].text = "Примечание заменили."
    case.upload(_bytes(doc))
    case.decide()
    case.original()


@pytest.mark.parametrize("part", ["src", "returned", "report", "journal"])
@pytest.mark.parametrize("delete", [False, True])
def test_damage_after_approval_never_confirms_old_view(case, part, delete):
    case.upload()
    case.decide()
    old = case.view()
    path = dict(src=case.src, returned=next(case.journal.parent.glob("*.docx")), report=case.report,
                journal=case.journal)[part]
    if delete:
        path.unlink()
    else:
        path.write_bytes(b"damage")
    if part in ("src", "report"):
        result = case.inspect(old)
        assert result["source"] == "missing" and result["warning"]
        assert not result["path"] and not result["sha256"]
        assert all(row["kind"] == "open" for row in result["rows"])
    else:
        case.original(old)
        case.original()


@pytest.mark.parametrize("field", ["accepted", "place", "number", "sha256", "comment"])
def test_checksum_alone_does_not_replace_decision_and_repeat_comparison(case, field):
    case.upload()
    case.decide()
    data = json.loads(case.journal.read_text("utf-8"))
    data.pop("checksum")
    if field == "accepted":
        data["events"].pop()
        data["revision"] = data["events"][-1]["revision"]
    elif field in ("number", "comment"):
        data["events"][-1][field] = "подмена"
    elif field == "sha256":
        data["events"][0][field] = "0"*64
    else:
        data["result"]["rows"][0][field] = "Абзац 4"
    data["checksum"] = manual_review._digest(data)
    case.journal.write_text(json.dumps(data), "utf-8")
    case.original()



@pytest.mark.parametrize("part", ["header", "footer", "hidden", "field", "style", "drawing",
                                  "link", "embedding", "extra", "drawing-id", "comment", "settings"])
def test_text_alone_is_not_enough_for_issue(case, part):
    # Проверим изменение существующего объекта без изменения текста w:p, включая картинку и вложение.
    from base64 import b64decode
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    image = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIW2P4//8/AwAI/AL+KDv3NAAAAABJRU5ErkJggg==")
    case.doc.paragraphs[0].add_run().add_picture(BytesIO(image))
    case.doc.sections[0].footer.paragraphs[0].text = "Листов 10"
    case.doc.add_comment(case.doc.paragraphs[3].runs, "Не убирать", author="Специалист")
    case.doc.part.relate_to("https://example.invalid/old", RT.HYPERLINK, is_external=True)
    field = OxmlElement("w:instrText")
    field.text = "DATE"
    case.doc.paragraphs[3].add_run()._r.append(field)
    case.save()
    if part == "embedding":
        case.src.write_bytes(_edit(case.src.read_bytes(), {"word/embeddings/object.bin": lambda _: b"initial"}))
        case.data["output_keys"][case.src.name] = docx_writer._file_key(case.src)
        case.report.write_text(json.dumps(case.data), "utf-8")
    doc = case.change()
    if part == "hidden":
        doc.paragraphs[3].runs[0].font.hidden = True
    if part == "style":
        doc.styles["Heading 1"].font.hidden = True
    if part == "header":
        doc.sections[0].header.paragraphs[0].text = "Редакция 2"
    if part == "footer":
        doc.sections[0].footer.paragraphs[0].text = "Листов 20"
    if part == "settings":
        doc.settings.element.append(OxmlElement("w:trackRevisions"))
    changes = {
        "field": {"word/document.xml": lambda raw: raw.replace(b"DATE", b"TIME")},
        "drawing": {"word/media/image1.png": lambda raw: raw + b"changed"},
        "link": {"word/_rels/document.xml.rels": lambda raw: raw.replace(b"/old", b"/new")},
        "embedding": {"word/embeddings/object.bin": lambda _: b"changed"},
        "extra": {"word/embeddings/hidden.bin": lambda _: b"extra"},
        "drawing-id": {"word/document.xml": lambda raw: raw.replace(b'wp:docPr id="1"', b'wp:docPr id="4"')},
        "comment": {"word/comments.xml": lambda raw: raw.replace("Не убирать".encode(), b"OK")},
    }
    incoming = _edit(_bytes(doc), changes.get(part, {}))
    case.upload(incoming)
    case.decide()
    case.original()


def test_resaving_properties_run_division_proof_and_trailing_paragraph(case):
    doc = case.change()
    doc.paragraphs[1].text = "Высота "
    doc.paragraphs[1].add_run("12 м.")
    doc.paragraphs[1]._p.set(qn("w:rsidR"), "0011ACCA")
    doc.paragraphs[1]._p.append(OxmlElement("w:proofErr"))
    doc.paragraphs[0]._p.set(qn("w14:paraId"), "11223344")
    doc.core_properties.last_modified_by = "Проверяющий"
    doc.core_properties.revision = 15
    doc.add_paragraph()
    def reversed_xml(raw):
        root = etree.fromstring(raw)
        root[:] = list(reversed(root))
        return etree.tostring(root, encoding="utf-8", pretty_print=True)
    case.upload(_edit(_bytes(doc), {"word/_rels/document.xml.rels": reversed_xml}))
    case.decide()
    result = case.inspect()
    assert result["source"] == "returned", result["warning"]


@pytest.mark.parametrize("mark", [True, False])
def test_manual_change_cannot_overwrite_an_auto_change(case, mark):
    if mark:
        case.doc.add_comment(case.doc.paragraphs[2].runs, "изм. по замечанию №3", author="Автор")
        case.save()
    returned_docx.process(case.project, case.args(action="target", index=2, before="Расход 110 л.",
                                                 after="Расход 200 л."))
    doc = Document(case.src)
    doc.paragraphs[2].runs[0].text = "Расход 200 л."
    case.upload(_bytes(doc))
    case.decide()
    assert "№3" in case.original()["warning"]


def test_manual_change_cannot_alter_auto_table_after_the_mark(case):
    case.doc.add_comment(case.doc.paragraphs[3].runs, "изм. по замечанию №3", author="Автор")
    case.rows[2].update(mode="insert", shall="Вещество | Группа\nАзот | Основная")
    case.save()
    doc = Document(case.src)
    doc.tables[0].cell(1, 0).text = case.rows[1]["shall"]
    case.upload(_bytes(doc))
    case.decide(1)
    assert "№3" in case.original()["warning"]


def test_good_auto_marker_on_other_paragraph_retained(case):
    case.doc.add_comment(case.doc.paragraphs[2].runs, "изм. по замечанию №3", author="Автор")
    case.rows[2].update(mode="insert", shall="Расход")
    case.save()
    case.upload()
    case.decide()
    result = case.inspect()
    assert result["source"] == "returned", result["warning"]
    assert result["rows"][2]["kind"] == "auto"


@pytest.mark.parametrize("damage", ["row", "number", "changed", "stale", "output", "release"])
def test_mismatched_release_or_rows(case, damage):
    case.upload()
    case.decide()
    old = case.view()
    if damage == "row":
        old["volumes"][0]["rows"].reverse()
    elif damage == "number":
        old["volumes"][0]["rows"][0]["number"] = "33"
    elif damage == "output":
        old["volumes"][0]["output_path"] = "чужой.docx"
    elif damage == "release":
        old["review_release"] = "старое"
    else:
        old[damage] = True
    result = case.inspect(old)
    assert result["source"] == "missing" and all(r["kind"] == "open" for r in result["rows"])
    assert [r["number"] for r in result["rows"]] == [r["number"] for r in old["volumes"][0]["rows"]]


def test_more_than_one_volume_and_no_auto_without_verification(case):
    other = case.src.with_name("Том 6.2_КОРР.docx")
    case.doc.save(other)
    case.data["output_keys"][other.name] = docx_writer._file_key(other)
    case.data["volumes"].append(dict(volume="Том 6.2.docx", output=other.name,
                                     rows=[dict(case.rows[2], verified=False)]))
    case.save()
    case.upload()
    case.decide()
    first, second = inspect_volumes(case.project, case.view())
    assert first["source"] == "returned" and second["source"] == "original"
    assert not second["from_pdf"] and second["token"] == "6.2" and second["rows"][0]["kind"] == "open"



def test_blocked_manual_review_does_not_issue_returned_word(case):
    case.upload()
    case.decide()
    manual_review.save_review(case.project, dict(case.args(), revision=0, state="blocked", note="Нет согласования."))
    assert "Нужны данные" in case.original()["warning"]


def test_pdf_companion_survives_old_missing_origin_flag(case):
    source = case.root / "corr_sources" / case.volume["volume"]
    original = source.parent / "_orig" / (source.stem + ".pdf")
    original.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(case.src.read_bytes())
    original.write_bytes(b"%PDF-1.7\n%%EOF")
    case.data["source_keys"] = docx_writer._source_keys([source])
    case.volume.pop("from_pdf")
    case.save()
    assert case.original()["from_pdf"]
    old = case.view()
    original.write_bytes(b"change")
    assert case.inspect(old)["source"] == "missing"


def test_recheck_independent_of_previous_comparison(case):
    case.upload()
    case.decide()
    # Меняем и файл, и контрольные суммы записей о нём. Повторный разбор текста обязан заметить подмену.
    data = json.loads(case.journal.read_text("utf-8"))
    data.pop("checksum")
    doc = case.change()
    doc.paragraphs[1].text = "Высота 12,5 м."
    path = next(case.journal.parent.glob("*.docx"))
    path.write_bytes(_bytes(doc))
    data["result"]["sha256"] = data["events"][0]["sha256"] = docx_writer._file_key(path)
    data["checksum"] = manual_review._digest(data)
    case.journal.write_text(json.dumps(data), "utf-8")
    case.original()


def test_old_or_corrupt_comparison_shown_in_view_does_not_override_journal(case):
    case.upload()
    case.decide()
    old = case.view()
    old["volumes"][0]["rows"][0]["comparison"]["place"] = "Другой абзац"
    case.original(old)


def test_refuse_when_auto_mark_cannot_be_located(case):
    case.rows[2]["shall"] = "Текст без точного места"
    case.save()
    case.upload()
    case.decide()
    assert "№3" in case.original()["warning"]



def test_two_volumes_pointing_to_same_word_are_not_issued(case):
    case.data["volumes"].append(dict(volume="Том 6.2.docx", output=case.src.name, rows=[case.rows[2]]))
    case.save()
    result = inspect_volumes(case.project, case.view())
    assert len(result) == 2 and all(r["source"] == "missing" for r in result)
    assert all(r["warning"] and r["rows"][0]["kind"] == "open" for r in result)


def test_volume_name_cannot_be_swapped_even_if_hash_matches(case):
    case.volume["volume"] = "Том 6.3.docx"
    case.save()
    result = case.inspect()
    assert result["source"] == "missing" and not result["path"] and result["warning"]
