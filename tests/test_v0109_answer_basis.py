"""Проверки адресов оснований, названных в ответе, включая старые решения."""
import copy

from docx import Document
import openpyxl
import pytest

from app.gui import server
from pmoos.output import answers_table, common
from pmoos.output.answer_basis import warnings
from pmoos.pipeline import block1_answers as block, reask, source_context
from test_v066_issue_package import Object


def ref(token="5.1.1.1", page=126, **changes):
    return dict(dict(file=f"Том {token}_Проект-ПОС1.pdf", section="POS",
                     loc=f"стр. {page} (таблица)", snippet="Расстановка бригад приведена в таблице."), **changes)


def row(text, *sources):
    return dict(number="7", answer=text, remark="Основание решения?", sources=list(sources),
                status="proposed", retrieved_sources=[ref()], source_selection_issues=[])


TEXT = "Для расчёта использованы данные из раздела ПОС (том 5.1.1.1, стр. 126)."


@pytest.mark.parametrize("phrase", [
    "В проекте организации строительства (ПОС) предусмотрены две бригады.",
    "В ПОС предусмотрено ограждение.",
    "Согласно ПОС (том 5.1.1.1) требуется ограждение.",
    "Согласно данным ПОС1 (том 5.1.1.1), требуется освещение участка.",
    "По данным ПОС (том 5.1.1.1) требуется установка ограждения.",
    "Проектом организации строительства предусмотрено ограждение.",
    "Использованы актуальные данные раздела ПОС (том 5.1.1.1). После получения уточнений продолжим.",
    "Необходимо уточнить график, численность принята по данным ПОС.",
    "Учитывали календарный график с учётом плана работ (том 5.1.1.1, ПОС).",
    "Выявлено расхождение между разделами ТКР.АД и ПОС1.",
    "Требуется пересчёт. В разделе ПОС (том 5.1.1.1) указаны позиции.",
    "Даны ссылки на ведомости работ (том 5.1.1.1, приложение ВР1).",
    "В проектной документации (том 5.1.1.1) предусмотрено ограждение.",
])
def test_named_basis_needs_selected_source(phrase):
    a = row(phrase)
    assert warnings(a)
    a["sources"] = [ref()]
    assert not warnings(a)


@pytest.mark.parametrize("phrase", [
    "Потребуется уточнение данных.",
    "Необходимо получить актуальные данные ПОС (том 5.1.1.1).",
    "Согласно замечанию требуется актуализировать ПОС.",
    "Просим предоставить данные по ПОС (том 5.1.1.1).",
    "Уточнить состав техники в ПОС.",
    "Для корректировки необходимы актуальные данные ПОС. После получения будут пересчитаны выбросы.",
    "Для расчёта нужны данные из раздела ПОС.",
    "Требуется пересчёт количества отходов, лома на основании ведомости работ (том 5.1.1.1).",
    "Сведения по ПОС (том 5.1.1.1) пока не получены.",
    "Данные ПОС не приняты для расчёта.",
    "Данные ПОС не использованы.",
    "Данные по ПОС (том 5.1.1.1) требуются дополнительно.",
    "В пос. Лесной предусмотрено ограждение.",
    "В томе 6.2 приведена исправленная нумерация таблиц.",
    "В томе 6.2 указано новое наименование таблицы.",
    "В разделе уточнена численность строителей по ПОС.",
    "Расчёт выполнен по методике «Нормативы для составления ПОС».",
    "ПРАВКА НЕ ЗАВЕРШЕНА — требуется: проверить данные, согласно ПОС.\nЧерновик ответа: Дано пояснение.",
])
def test_not_an_assertion_of_use(phrase):
    a = row(phrase)
    a.update(remark=TEXT, missing_data=TEXT, calc_task=TEXT)
    assert warnings(a) == []


@pytest.mark.parametrize("label", [
    "По данным проекта организации строительства (ПОС), том 5.1.1.1, стр. 126",
    "Использованы данные ПОС из тома 5.1.1.1, стр. 126",
    "Согласно тому 5.1.1.1 (ПОС), стр. 126",
    "Согласно разделу «ПОС» (том 5.1.1.1, стр. 126)",
    "Согласно ПОС [том 5.1.1.1, стр. 126]",
    "Численность взята из ПОС (том 5.1.1.1), стр. 126",
    "Согласно ПОС. Том 5.1.1.1, стр. 126",
    "Согласно данным ПОС (том 5.1.1.1, п. 28, стр. 126)",
    "В томе 5.1.1.1, стр. 126, указано количество бригад",
    "Согласно ПОС, том 5.1.1.1, стр. 126, 82 человека работают на площадке",
    "По данным ПОС, том 5.1.1.1, стр. 126, 5,92 км составляет протяжённость дороги",
])
def test_pair_cannot_be_assembled_from_two_sources(label):
    work = row(label, ref())
    assert not warnings(work)
    work["sources"] = [ref(page=125), ref("5.1.2", 126)]
    warning, = warnings(work)
    assert "5.1.1.1" in warning and "126" in warning and "результатах поиска" in warning


@pytest.mark.parametrize("text", [
    "Изменена численность по ПОС (том 5.1.1.1).",
    "Уточнена численность до 82 человек по ПОС.",
    "Уточнена численность по данным ПОС.",
    "Уточнена численность, принято значение по ПОС.",
])
def test_concrete_basis_remains_required(text):
    assert warnings(row(text))


@pytest.mark.parametrize("fields", [
    dict(snippet=" "), dict(file=""), dict(loc=""), dict(section="OOS"),
    dict(file="Раздел ПД №6_ООС_том 5.1.1.1.pdf"), dict(page_number=80),
    dict(loc="лист 126"), dict(file="Том 5.1.1.pdf"),
])
def test_incomplete_or_conflicting_address(fields):
    assert warnings(row(TEXT, ref(**fields)))


def test_several_books_and_pages():
    x = "Использованы данные ПОС (том 5.1.1.1, стр. 126 и том 5.1.2, стр. 125)."
    assert "5.1.2" in warnings(row(x, ref()))[0]
    assert not warnings(row(x, ref(), ref("5.1.2", 125)))
    y = "В томе 6.2 (стр. 81–82) и томе 6.3 (стр. 79) указаны объёмы."
    refs = [ref("6.2", 81), ref("6.3", 79)]
    assert "82" in warnings(row(y, *refs))[0]
    assert not warnings(row(y, *refs, ref("6.2", 82)))
    z = "Объём принят по разделу ПД №3_ТКР.АД_том 3.1.2.pdf, стр. 22 и по ПОС (том 5.1.2, стр. 125)."
    msg, = warnings(row(z, ref("5.1.2", 125)))
    assert "3.1.2" in msg and "22" in msg and "125" not in msg


def test_multiple_designations_not_equivalent():
    x = "Расход принят по данным ПОС (том 012/23/45-П-1/ПОС1, 012/23/45-П-2/ПОС1, 012/23/45-П-3/ПОС1)."
    first = ref(file="Том 5.1.1.1_012-23-45-П-1-ПОС1.pdf")
    second = ref("5.1.2", snippet="012/23/45-П-2/ПОС1. Основные показатели.")
    warnings_left = warnings(row(x, first, second))
    assert len(warnings_left) == 1 and "П-3-ПОС1" in warnings_left[0]
    assert not warnings(row(x, first, second, ref("5.1.3", snippet="012-23-45-П-3-ПОС1")))


def test_no_stale_message_or_write_through():
    a = row(TEXT, ref("5.1.2"))
    original = copy.deepcopy(a)
    problem = warnings(a)[0]
    assert problem in source_context.current_issues(a)
    assert problem in reask._summary(a)["source_issues"]
    assert a == original
    a["user_answer"] = "Исправленная нумерация приведена в тексте."
    source_context.refresh(a)
    assert not source_context.current_issues(a)
    a.pop("user_answer")
    assert problem in source_context.current_issues(a)
    a["sources"] = [ref()]
    assert not source_context.current_issues(a)


def test_block_missing_approval_and_output(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    f = Object(answer=TEXT)
    f.change()
    before = f.paths["answers"].read_bytes()
    issues = server.api_answers(dict(project=f.name), {})["answers"][0]["source_issues"]
    assert any("5.1.1.1" in issue for issue in issues)
    with pytest.raises(ValueError, match="5.1.1.1"):
        block.set_decision(f.name, "7", status="accepted")
    with pytest.raises(ValueError, match="5.1.1.1"):
        common.checked_answers(f.name, dict(answers=[f.a]))
    assert not common.checked_answers(f.name, dict(answers=[f.a]), examples=True)
    view = f.call()
    assert not view["answers"][0]["eligible"] and not view["ready"]
    assert "5.1.1.1" in str(view["answers"][0]["flags"])
    assert f.paths["answers"].read_bytes() == before


def test_address_note_in_working_tables(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    f = Object(answer=TEXT, status="proposed")
    before = f.paths["answers"].read_bytes()
    word = answers_table.build_answers_table_docx(f.name, out_path=tmp_path/"work.docx")
    excel = answers_table.build_answers_table_xlsx(f.name, out_path=tmp_path/"work.xlsx")
    doc = Document(word)
    wb = openpyxl.load_workbook(excel, read_only=True)
    try:
        assert any("выбранных источников" in c.text for t in doc.tables for r in t.rows for c in r.cells)
        assert any("выбранных источников" in str(v) for row0 in wb.active.values for v in row0)
    finally:
        wb.close()
    assert f.paths["answers"].read_bytes() == before
