"""Подсветка исходной цитаты и выбор её места по окну замены Word."""
import fitz
import pytest

from pmoos.output import pdf_patch as pdf


def _book(tmp_path, *lines):
    source = tmp_path / "source.pdf"
    with fitz.open() as doc:
        for line in lines:
            page = doc.new_page(width=740, height=240)
            page.insert_text((60, 110), line, fontsize=11)
        doc.save(source)
    return source


def _apply(source, was, fragments=(), **options):
    target = source.with_name("result.pdf")
    item = dict(number="5", edit_location="Volume 6.2", edit_was=was,
                edit_shall="New text for the measured parameter.", applied=True,
                found_texts=list(fragments))
    item.update(options)
    result = pdf.annotate_pdf(source, [item], target)
    marks = []
    with fitz.open(target) as doc:
        for page in doc:
            for ann in page.annots():
                if ann.type[1] != "Highlight":
                    continue
                points = ann.vertices
                rects = [fitz.Quad(points[i:i + 4]).rect for i in range(0, len(points), 4)]
                words = [w[4] for w in page.get_text("words")
                         if any(fitz.Point((w[0]+w[2])/2, (w[1]+w[3])/2) in r for r in rects)]
                marks.append((page.number + 1, " ".join(words)))
    return result["rows"][0], marks


@pytest.mark.parametrize("source_value,quoted", [
    ("1,25 m", "1.25 m"), ("-15 m", "-15 m"), ("15m", "15 m"), ("15 m", "15m")
])
def test_highlight_only_quoted_part_of_applied_word_window(tmp_path, source_value, quoted):
    text = "The monitoring point is at " + source_value + " above the level."
    paragraph = "Area 4.1. " + text + " See appendix 12."
    source = _book(tmp_path, paragraph)
    row, marks = _apply(source, text.replace(source_value, quoted), [paragraph])
    assert row["page"] == 1 and marks == [(1, text)]


def test_repeated_quote_identified_by_its_paragraph(tmp_path):
    quote = "The water level is 15 m above the observation point."
    first, second = "North inlet. " + quote, "South outlet. " + quote
    source = _book(tmp_path, first, second)
    assert _apply(source, quote, [second])[1] == [(2, quote)]
    assert _apply(source, quote, [quote])[1] == []
    assert _apply(source, quote, [second], edit_location="стр. 1")[1] == []


def test_short_value_requires_the_full_context_but_only_value_is_highlighted(tmp_path):
    line = "The monitoring point is at -15 m above the reference level."
    source = _book(tmp_path, "Check the soil sample at -15 m.", line)
    assert _apply(source, "-15 m", [line])[1] == [(2, "-15 m")]
    assert not _apply(source, "15 m", [line])[1]
    assert not _apply(source, "-15 m", ["A different area at -15 m."])[1]
    assert not _apply(source, "-15 m", ["-15 m"])[1]


def test_independent_contexts_select_two_out_of_three_identical_quotes(tmp_path):
    quote = "The water level is 15 m above the observation point."
    lines = [name + ". " + quote for name in ("East inlet", "North outlet", "West basin")]
    source = _book(tmp_path, *lines)
    _, marks = _apply(source, quote, [lines[2], lines[0]], occurrences=2)
    assert marks == [(1, quote), (3, quote)]
    assert not _apply(source, quote, [lines[0], lines[0]], occurrences=2)[1]


@pytest.mark.parametrize("value,wrong", [
    ("-15 m", "15 m"), ("+5 m", "-5 m"), ("2 MW", "2 mW"),
    ("1,25 m", "125 m"), ("2 m/s", "2 m"), ("5", "7"),
])
def test_replaced_window_is_not_a_waiver_for_a_different_value(tmp_path, value, wrong):
    text = "The approved contract defines the reference value as " + value + " for this point."
    row, marks = _apply(_book(tmp_path, text), text.replace(value, wrong), [text])
    assert not marks and row["status"] == "сводка на стр. 1" and row.get("reason")


def test_incompatible_additional_window_cancels_the_set(tmp_path):
    quote = "The measured result is 15 m above the reference point."
    source = _book(tmp_path, quote, quote)
    row, marks = _apply(source, quote, [quote, quote.replace("15", "-15")], occurrences=2)
    assert not marks and row["status"] == "сводка на стр. 1"


def test_applied_editorial_wording_can_use_verified_fragment(tmp_path):
    text = "Waste is taken to the landfill under the contract with the regional operator number 5."
    row, marks = _apply(_book(tmp_path, text), text.replace("regional", "municipal"), [text])
    assert row["status"] == "аннотация" and marks == [(1, text)]


def test_separated_sign_and_percent_belong_to_highlight(tmp_path):
    quote = "- 15 % measured for the test specimen"
    source = _book(tmp_path, "Start. " + quote + " at noon.")
    assert _apply(source, quote)[1] == [(1, quote)]
    assert not _apply(source, quote[2:])[1]


def test_cached_tokens_without_source_characters_never_override_sign(tmp_path):
    text = "The recorded result at the station is -15 m."
    with fitz.open(_book(tmp_path, text)) as doc:
        old_cache = [list(page) for page in pdf.page_tokens_cache(doc)]
        assert not pdf.find_quote_all(doc, text.replace("-", ""), cache=old_cache)


def test_shall_anchor_keeps_the_operator_and_does_not_retry_before_it(tmp_path):
    text = "The average level measured at the outlet equals -15 m according to the final report."
    with fitz.open(_book(tmp_path, text)) as doc:
        cache = pdf.page_tokens_cache(doc)
        assert pdf._shall_anchor(doc, text, cache)
        assert not pdf._shall_anchor(doc, text.replace("-15", "15"), cache)
