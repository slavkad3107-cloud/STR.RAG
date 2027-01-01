"""Свёртка пробелов между количеством и номером следующей строки не меняет единицы."""

from pmoos.output import issue_sources as corpus
from pmoos.output.source_lookup_text import _finish_length_rows


def test_add_whole_adjacent_rows_on_both_numeric_edges():
    prev = "1 | Монтаж | шт. | 40"
    hit = "2 | Основание | м | 28,73"
    tail = "3 | Опоры | шт. | 18"
    text = "\n".join([prev, hit, tail])
    full = corpus._plain(text)
    assert not corpus._contains(full, hit)
    quote = _finish_length_rows(text, hit, full)
    assert quote == text and corpus._contains(full, quote)


def test_do_not_extend_to_another_paragraph_or_through_a_heading():
    hit = "7 | Основание | м | 28,73"
    for tail in ["8. Другая глава", "8 | " + "примечание " * 60, "8\n9 | Код"]:
        part = hit + "\n" + tail
        assert _finish_length_rows(part, hit, corpus._plain(part)) == hit


def test_no_extra_text_if_the_original_boundaries_can_be_verified():
    hit = "Основание | м | 28,73"
    text = "А | Пояснения\n" + hit + "\nБ | Другая строка"
    assert _finish_length_rows(text, hit, corpus._plain(text)) == hit
