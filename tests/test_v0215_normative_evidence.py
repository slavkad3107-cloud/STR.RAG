"""Проверка синтетических ссылок без обращения к справочникам или внешним сервисам."""

from pathlib import Path
import runpy

import pytest

from pmoos.output import normative_links as n, answers_table as table, docx_writer as w
from pmoos.pipeline.source_context import current_issues

CODE = "ГОСТ 987654-2098"
POINT = "п. 5.2 " + CODE
DATE = "01.01.2097"
LONG = " в редакции от " + DATE
SHORT = " (ред. от " + DATE + ")"
OLD = " в редакции от 01.01.2096"
source = "В учебном примере применён "
original = runpy.run_path(str(Path(__file__).with_name("test_v0203_norm_links.py")))


def record(ref, evidence):
    return dict(
        number="7",
        status="accepted",
        remark="Уточнить основание.",
        answer="Основание — " + ref + ".",
        sources=[dict(file="Материал.docx", loc="стр. 1", snippet=source + evidence)],
        unsupported_entities=[],
    )


def unresolved(ref, evidence):
    return n.unresolved(ref, evidence, "", lambda value: False)


@pytest.mark.parametrize(
    "text",
    [
        POINT + LONG + " отменён.",
        POINT + SHORT + " отменён.",
        POINT + SHORT + " — утратил силу.",
        POINT + SHORT + "\n— отменён.",
        POINT + SHORT + ". Отменён.",
        POINT + " не применяется.",
        POINT + LONG + " с 01.03.2098 отменён.",
        POINT + LONG + " признан утратившим силу.",
        POINT + LONG + " г., отменён.",
        POINT + LONG + " не действует.",
        POINT + " с 1.2.2098 не действует.",
        POINT + ". Документ отменён.",
        POINT + ". Свод правил утратил силу.",
        POINT + ". Соответствующий пункт отменён.",
        POINT + ". Данный стандарт не действует.",
        POINT + ". Этот пункт с 01.03.2098 отменён.",
        POINT + ". Статус документа — отменён.",
        POINT + ". " + POINT + " отменён.",
        POINT + "; документ заменён.",
        POINT + " (редакция: 2097) отменён.",
    ],
)
def test_negative_context_must_survive_new_check(text):
    item = record(POINT, text)
    assert unresolved(POINT, text) == [POINT]
    assert n.qualified_issues(POINT, [text])
    assert any("применим" in x for x in current_issues(item))
    assert table.review_flags(item)
    assert n.disputed_labels(item["answer"], item) == {POINT}
    item["unsupported_entities"] = [POINT]
    assert "проверьте применимость" in table._mark_answer(item["answer"], item)
    assert table.MARK_ENT not in table._mark_answer(item["answer"], item)


@pytest.mark.parametrize(
    "ref,quote",
    [
        (POINT, POINT),
        (POINT, POINT + LONG),
        (POINT, CODE + ", п. 5.2"),
        (POINT, POINT + SHORT + " не отменён."),
        (POINT, POINT + ". Учебный приказ по архиву отменён."),
        (POINT, POINT + ". Пункт 5.4 того же документа отменён."),
        (POINT, POINT + ". п. 5.4 " + CODE + " отменён."),
        (POINT, POINT + ". Другой стандарт отменён."),
        (POINT + LONG, POINT + SHORT),
        (POINT + LONG, CODE + SHORT + ", п. 5.2"),
        (CODE + SHORT + ", п. 5.2", POINT + LONG),
        (CODE + " (п. 5.2)" + LONG, POINT + LONG),
        (POINT + LONG, POINT + " в ред. 1.1.2097"),
        (POINT + LONG, POINT + OLD + " отменён. " + POINT + LONG + " действует."),
        (POINT + LONG, POINT + LONG + " применяется. Ранее документ отменён в иной редакции."),
        (POINT + LONG, POINT + LONG + " (действует). Старая редакция отменена."),
        (POINT + LONG, POINT + LONG + " не отменён."),
        (POINT + LONG, POINT + LONG + ". Приказ о регистрации отменён."),
        (CODE + LONG, POINT + LONG),
        (CODE + " в редакции 2097 года", CODE + " (ред. 2097)"),
        (CODE + ", приложение А", "Приложение А " + CODE),
        (CODE + ", подп. 5.2", "подпункт 5.2 " + CODE),
    ],
)
def test_positive_and_equivalent_spelling(ref, quote):
    assert not unresolved(ref, quote)
    assert not n.incomplete(ref)
    assert not n.qualified_issues(ref, [quote])
    assert not n.disputed_labels(ref, record(ref, quote))


@pytest.mark.parametrize(
    "ref,source_text",
    [
        (POINT, CODE),
        (POINT, "п. 5.1 " + CODE),
        (POINT, "п. 5.2 " + CODE.replace("2098", "2099")),
        (CODE + SHORT + ", п. 5.2", CODE + SHORT + ", п. 5.1"),
        (POINT + LONG, POINT + OLD),
        (POINT + " в редакции 2097 года", POINT + " в редакции 2096 года"),
        (CODE + ", подп. 5.2", CODE + ", подп. 5.1"),
        (CODE + ", приложение А", CODE + ", приложение Б"),
        (POINT + LONG, POINT + ". " + CODE + LONG),
        (POINT + LONG, POINT),
        (POINT + LONG, CODE + LONG),
        (POINT + LONG, POINT + LONG + " отменён. " + POINT + OLD + " действует."),
    ],
)
def test_same_point_and_edition_must_appear_together(ref, source_text):
    assert unresolved(ref, source_text) == [ref]
    assert n.qualified_issues(ref, [source_text])
    assert not w.req_keys(source_text, ref) or "отменён" in source_text


@pytest.mark.parametrize(
    "ref",
    [
        "п. " + CODE,
        "пункт ___ " + CODE,
        "п. __ " + CODE,
        "подп. ___ " + CODE,
        CODE + " в редакции ___",
        CODE + " в редакции от [дата]",
        CODE + " (в ред. от «__» ____ 20__ г.)",
        CODE + SHORT + ", п. ___",
        CODE + " (п. 5.2) в редакции ___",
        CODE + " (редакция: ___)",
        CODE + " (в ред. от [уточнить])",
        CODE + " в редакции от 31.02.2097",
        CODE + ", п. ...",
        POINT + " в ред. ___",
    ],
)
@pytest.mark.parametrize("field", ["answer", "user_answer", "edit_shall", "correction", "volume"])
def test_open_field_is_not_a_complete_answer(ref, field):
    row = record(POINT, POINT)
    if field == "volume":
        row["volume_edits"] = {"2.1": {"edit_shall": ref}}
    else:
        row[field] = ref
    assert n.incomplete(ref)
    assert n.field_gaps(row)
    assert n.field_gaps(row) in table.review_flags(row)
    assert table.pending_reason(row)


def test_date_or_point_changes_reset_confirmed_identity():
    keys = w.req_keys(POINT + LONG, POINT + LONG)
    assert keys and keys == w.req_keys(CODE + SHORT + ", п. 5.2", POINT + LONG)
    assert keys != w.req_keys(POINT + OLD, POINT + OLD)
    assert not w.req_keys(POINT + OLD, POINT + LONG)


def test_no_guessing_from_two_quotes_or_a_question():
    assert n.qualified_issues(POINT + LONG, [POINT, CODE + LONG])
    row = record(POINT, CODE)
    row["remark"] = "Согласно " + POINT
    assert any("вместе" in reason for reason in current_issues(row))


def test_changed_answer_clears_the_issue_not_the_previous_source():
    row = record(POINT, POINT + LONG + " отменён.")
    assert current_issues(row)
    row["user_answer"] = "Ссылка из текста исключена."
    row["status"] = "edited"
    assert not current_issues(row)


@pytest.mark.parametrize(
    "quote", [POINT + LONG + " отменён.", POINT + SHORT + " — утратил силу.", POINT + ". Документ отменён."]
)
def test_no_silent_write_even_if_old_warning_empty(quote):
    row = original["record"](POINT, quote)
    row["unsupported_entities_shall"] = []
    (check,) = w.requisite_checks(row)
    assert check["ent"] == POINT and check["kind"] == "norm"
    assert original["plan"](row)["mode"] == "manual"
