"""Числа, операторы и единицы в цитате до подтверждения замены."""
from copy import deepcopy

import pytest
from docx import Document

from pmoos.output import docx_writer as writer
from pmoos.output.placement_source import report_problem
from pmoos.pipeline import volumes
from pmoos.quote_values import difference, excerpt_difference


@pytest.mark.parametrize("a,b", [
    ("1,25", "125"), ("1.25", "12.5"), ("1,25", "1,2"), ("1,25", "1,25 %"),
    ("−12", "12"), ("- 12", "12"), ("+12", "12"), ("± 12", "+12"), ("∓12", "±12"),
    ("≥12", "≤12"), ("<12", "≤12"), ("12:15", "12/15"), ("12…15", "12,15"),
    ("12,5 м²", "12,5 м³"), ("12 м2", "12 м"), ("12 м⁻¹", "12 м¹"),
    ("12 МВт", "12 мВт"), ("12 мг/л", "12 г/л"), ("12 мг/л", "12 мгл"),
    ("12 х 25", "12 25"), ("1,25·10⁻³", "1,25·10³"), ("1E-2", "1E2"),
    ("не выше 12 м", "выше 12 м"), ("минус 5 °C", "плюс 5 °C"),
    ("12 кг и более", "12 кг и менее"), ("15 тыс. т/год", "15 млн т/год"),
    ("15 м³ в год", "15 м³ в час"), ("15 чел./га", "15 чел./км²"),
    ("15 ПДК", "15 ПДУ"), ("15 кБк", "15 Бк"), ("1,5 Гкал/ч", "1,5 Мкал/ч"),
    ("5 кгс/см²", "5 кгс/м²"), ("15 авт./ч", "15 авт./сут"), ("15 %", "15 ‰"),
    ("15 мкЗв/ч", "15 мЗв/ч"), ("(42±2) см", "(42±2) мм"), ("15 тонн", "15 метров"),
    ("15,5 м и 12 м", "12 м и 15,5 м"), ("15 м и 15 м", "15 м"),
    ("+ слой осадка", "− слой осадка"), ("Q ± расход", "Q — расход"),
    ("снижение на 4 м", "повышение на 4 м"), ("увеличить до 12 м", "уменьшить до 12 м"),
    ("возросла на 5 %", "снизилась на 5 %"), ("рост на 5 %", "падение на 5 %"),
    ("не повышать до 12 м", "повышать до 12 м"),
])
def test_conflicting_quantity(a, b):
    assert difference(a, b) and difference(b, a)
    assert not difference(a, a) and not difference(b, b)
    assert not writer._same_text("В расчёте для участка принято " + a,
                                 "В расчёте для участка принято " + b)


@pytest.mark.parametrize("a,b", [
    ("1.25", "1,25"), ("1 234,5 м³", "1234.5 м3"), ("12 м²", "12 м^2"),
    ("−12", "-12"), ("±12", "+/-12"), ("12–15 м", "12-15 м"),
    ("15\u202f000", "15000"), ("12х25", "12 × 25"), ("15 °C", "15 °С"),
])
def test_typography_in_longer_paragraph(a, b):
    assert not difference(a, b)
    assert not excerpt_difference(f"Принято {a} для расчёта.", f"Участок 4.1. Принято {b} для расчета. Пост 23.")


@pytest.mark.parametrize("a,b", [
    ("15 м в зоне", "не менее 15 м в зоне"), ("15 м в зоне", "− 15 м в зоне"),
    ("в объёме 15", "в объёме 15 тонн"), ("в объёме 15", "в объёме 15 , 25"),
    ("в объёме 15", "в объёме 15–25"), ("15 м в зоне", "115 м в зоне"),
    ("в объёме 15", "в объёме 15,25 м³"), ("в объёме 15", "в объёме 15 тыс. т"),
])
def test_quote_boundary(a, b):
    assert excerpt_difference(a, b)


def _phrase(n):
    return f"Значение показателя для очистного оборудования принято равным {n} в расчёте для строительного периода."


def _answer(was, shall):
    return dict(number="1", status="accepted", remark="Уточнить значение показателя для оборудования.",
                edit_location="Том 4.1, п. 2.2", edit_was=_phrase(was), edit_shall=_phrase(shall),
                was_verified=True, target_volumes=["4.1"], attachments=[])


def _book(*values):
    doc = Document()
    doc.add_paragraph("2.2 Технические параметры устройства очистки")
    for index, value in enumerate(values):
        if index:
            doc.add_paragraph(f"2.2.{index} Параметры участка")
        doc.add_paragraph(_phrase(value))
    return doc


def test_repeated_quote_and_intentional_correction(tmp_path):
    doc = _book("−12", "12", "12")
    rows, ix = writer.plan_corrections(doc, [_answer("12", "+12")], "4.1")
    assert rows[0]["mode"] == "replace" and rows[0]["idx"] == 3
    writer._apply_plan(doc, rows, ix)
    path = tmp_path / "out.docx"
    doc.save(path)
    assert [p.text for p in Document(path).paragraphs][1::2] == [_phrase(x) for x in ("−12", "+12", "+12")]


def test_an_extra_window_cannot_change_wrong_value():
    doc = _book("12", "−12")
    rows, ix = writer.plan_corrections(doc, [_answer("12", "14")], "4.1")
    e = rows[0]
    assert e["mode"] == "replace" and not e.get("extra")
    e.update(extra=[dict(idx=3, k=1)], forced=True)
    writer._apply_plan(doc, rows, ix, aux_doc=Document())
    assert e["mode"] == "manual" and not e.get("forced") and not e.get("candidate")
    assert [p.text for p in doc.paragraphs][1:4:2] == [_phrase("12"), _phrase("−12")]


@pytest.mark.parametrize("source,proposed", [("±12", "12"), ("≤12", "≥12"), ("12 МВт", "12 мВт")])
def test_verification_and_no_change(source, proposed):
    a, b = _phrase(source), _phrase(proposed)
    assert not volumes.verify_was(b, [dict(text=a)])["verified"]
    assert volumes.verify_was(b, [dict(text=b)])["verified"]
    assert not volumes._already_in_volume(b, {}, ["4.1"], {"4.1": a})
    assert volumes._already_in_volume(b, {}, ["4.1"], {"4.1": b})
    assert not volumes._unchanged_edit(a, b, writer._same_text)


@pytest.mark.parametrize("marker", [None, 0, True, 1.0, "1"])
def test_old_numeric_report_requires_rebuild(marker, tmp_path):
    row = dict(number="1", mode="replace", found=_phrase("−12"))
    doc = dict(placement_check=2, output_keys=["old"], quantity_check=marker,
               volumes=[dict(volume="Том 4.1.docx", rows=[row])])
    assert "числа" in report_problem(doc, [], tmp_path)
    assert not report_problem(dict(doc, quantity_check=1), [], tmp_path)
    row["found"] = "Текст без величин."
    assert not report_problem(doc, [], tmp_path)
    row.update(found="", where="Том 4.1, п. 5")
    assert not report_problem(doc, [], tmp_path)
    row["where"] = "п. 5. «Глубина снижена на 4 м»"
    assert "числа" in report_problem(doc, [], tmp_path)


def test_wrong_candidate_cannot_be_accepted_even_from_old_preview(monkeypatch):
    from pmoos.pipeline import block1_answers as answers
    entry = _answer("12 МВт", "11 МВт")
    before = deepcopy(entry)
    monkeypatch.setattr(answers, "load_answers", lambda project: dict(answers=[entry]))
    monkeypatch.setattr(answers, "_save", lambda *args: pytest.fail("Запись без сверки"))
    with pytest.raises(ValueError, match="МВт"):
        answers.accept_placement("Учебный", "1", "4.1", _phrase("12 мВт"))
    assert entry == before
