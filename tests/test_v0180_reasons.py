"""Дополнительные причины отказа. Учебная строка №3 из приёмки 0.179."""
import pytest
from docx import Document

from pmoos.output import docx_writer as writer


def _text(number):
    return f"Пост сравнения расположен на высоте {number} м относительно условной отметки."


def _row(**overrides):
    return dict(number="3", status="accepted", remark="Сверить высоту поста с журналом наблюдений.",
                edit_location="Том 4.1, п. 2.3", edit_was=_text("+12,5"),
                edit_shall="Пост сравнения расположен на высоте +12,5 м согласно уточнённому журналу наблюдений.",
                was_verified=True, target_volumes=["4.1"], attachments=[]) | overrides


def _plan(*paragraphs, **fields):
    doc = Document()
    doc.add_heading("2.3 Сведения об отдельном участке контроля", 1)
    doc.add_paragraph("Данные проверки относятся к учебной площадке. Все значения условны.")
    for p in paragraphs:
        doc.add_paragraph(p)
    plan, ix = writer.plan_corrections(doc, [_row(**fields)], "4.1")
    return doc, plan[0], ix


@pytest.mark.parametrize("value", ["−12,5", "±12,5", "−10,5", "+125"])
def test_failed_topic_and_value_explained_once(value, tmp_path):
    doc, entry, ix = _plan(_text(value))
    assert entry["mode"] == "manual" and not entry.get("candidate")
    assert "_manual_quantity_note" not in entry
    before = doc._element.xml
    aux = Document()
    stats = writer._apply_plan(doc, [entry], ix, aux_doc=aux)
    assert stats["manual"] == 1 and doc._element.xml == before
    src, dest = tmp_path / "Исходник.docx", tmp_path / "Правки.docx"
    doc.save(src)
    aux.save(dest)
    row = writer.verify_corrected(src, [entry], dest)[0]
    assert row["status"] == "вручную"
    for text in (entry["hint"], entry["candidate_blocked"], row["note"], Document(dest).paragraphs[-1].text):
        assert text.count("не по теме") == text.count("Расхождение") == 1
        assert "+12,5 м" in text and value + " м" in text
        assert "цитата «было» найдена" not in text
        assert ".;" not in text and ".." not in text


@pytest.mark.parametrize("other", ["+12,5", "−12,5", "−15,2"])
def test_multiple_matching_passages_no_second_diagnosis(other):
    _, entry, _ = _plan(_text("−12,5"), _text(other))
    assert entry["mode"] == "manual" and "не по теме" in entry["hint"]
    assert "Расхождение" not in entry["hint"]


@pytest.mark.parametrize("actual,fields", [
    (_text("−12,5").replace("сравнения", "измерения"), {}),
    (_text("−12,5"), {"edit_location": "Том 4.1, п. 2.4"}),
    (_text("+12,5"), {}),
    (_text("+12.5"), {}),
    (_text("−12,5"), {"edit_was": "на высоте +12,5 м"}),
    (_text("−12,5") + " " + _text("+12,5"), {}),
])
def test_unconfirmed_or_equivalent_is_not_a_numeric_conflict(actual, fields):
    _, entry, _ = _plan(actual, **fields)
    assert "Расхождение" not in entry["hint"]


@pytest.mark.parametrize("force", [False, True])
def test_existing_quantity_refusal_not_repeated(force):
    _, entry, _ = _plan(_text("−12,5"), remark="Уточнить.", force_apply={"4.1": force})
    assert entry["mode"] == "manual"
    assert entry["hint"].count("Расхождение") == 1 and not entry.get("forced")


def test_correct_original_allows_deliberate_sign_change():
    _, entry, _ = _plan(_text("−12,5"), remark="Уточнить.", edit_was=_text("−12,5"))
    assert entry["mode"] == "replace" and "Расхождение" not in entry.get("hint", "")
