"""Нельзя заменить строку другого расчёта на основании похожей цитаты."""
from copy import deepcopy

import pytest

from app.gui import server
from pmoos.output import answer_changes, quote_location as q, source_books as books
from pmoos.pipeline import volumes
from test_v0151_source_books import case  # noqa: F401
from test_v074_reask_ui import _run

WAS = "Расчёт воздействия выполнен программой рассеивания версии 4.70 по условиям проекта."
OTHER = WAS.replace("4.70", "4.6")
AFTER = "Расчёт воздействия выполнен программой рассеивания с учётом изменений проекта."


def card(quote=WAS, snippet=OTHER):
    return dict(number="7", edit_was=quote, edit_shall=AFTER, was_verified=True, target_volumes=["6.1"],
                edit_location="Том 6.1, п. 2.1 (стр. 29)",
                edit_was_src=dict(file="Книга.pdf", loc="стр. 29", snippet=snippet))


@pytest.mark.parametrize("x,y", [
    ("4.70", "4.6"), ("4.7", "4.70"), ("4.6", "4.60"), ("73", "173"), ("2 м", "5 м"),
    ("2 м", "2 км"), ("не менее 5", "не более 5"), ("5", "−5"), ("< 5", "> 5"),
    ("15,6", "15,7"), ("1.5", "1,6"), ("300", "330"), ("2026", "2030")])
def test_one_complete_phrase_changed_number(x, y):
    a = card("Расчётная величина составляет "+x, "Участок. Расчётная величина составляет "+y+".")
    message = q.conflict(a)
    assert "29" in message and "Было" in message and x.lower() in message and y.lower() in message
    assert message in answer_changes.issues(a)
    assert answer_changes.unsafe_replacement(a, "6.1", a["edit_was"], AFTER) == message


@pytest.mark.parametrize("s", ["", "Коротко", WAS, WAS.upper(), WAS.replace("воздействия", "воздейст-\nвия"),
                                WAS+" "+OTHER, OTHER+" "+OTHER, OTHER[:50], OTHER[16:], "Другое число 4.6."])
def test_short_or_ambiguous_evidence_is_not_a_contradiction(s):
    assert q.conflict(card(snippet=s)) == ""


@pytest.mark.parametrize("s", ["лист 19, стр. 34", "стр. 29", "стр. 20–29", "стр. 5, 6, 8",
                                 "стр. 32 и 33", "стр. 26 по 31", "стр. 3/7", "стр. 3-4",
                                 "стр. 30, стр. 35", "п. 2.1", "штамп стр. 30", "стр. 0",
                                 "стр. 29 («Было»: стр. 29)"])
def test_do_not_guess_a_page(s):
    assert q.conflict(dict(card(snippet=WAS), edit_location=s)) == ""


@pytest.mark.parametrize("s", ["стр.35", "Страница 35", "том 6.1, стр. 35, п. 2",
                                 "стр. 35 («Было»: стр. 29)"])
def test_address_is_not_proof_of_location(s):
    msg = q.conflict(dict(card(snippet=WAS), edit_location=s))
    assert "29" in msg and "35" in msg


@pytest.mark.parametrize("text", [AFTER, "см. поле edit_shall"])
@pytest.mark.parametrize("kind", ["match", "snippet", "address", "inactive"])
def test_same_inherited_address_and_own_was_as_in_volume(text, kind):
    a = card(snippet=WAS if kind != "match" else OTHER)
    own = dict(card(snippet=OTHER if kind in {"snippet", "inactive"} else WAS),
               edit_location="", edit_shall=text)
    if kind == "address":
        own["edit_was_src"]["loc"] = "стр. 35"
    a["volume_edits"] = {"6.2" if kind == "inactive" else "6.1": own}
    assert bool(q.reason(a)) == (kind in {"snippet", "address"})
    a["no_change"] = True
    assert not q.reason(a)


@pytest.mark.parametrize("src", [{}, None, "архив", dict(loc="стр. 29", snippet=WAS[:44])])
def test_two_paragraphs_and_no_full_source(src):
    a = dict(card(), edit_was_src=src)
    assert not q.conflict(a)
    assert "стр. 29" in q.ambiguous(a, [OTHER, WAS])
    assert not q.ambiguous(a, [WAS])
    assert not q.ambiguous(dict(a, _place_accepted=True), [OTHER, WAS])
    assert not q.ambiguous(dict(a, edit_location="п. 2.1"), [OTHER, WAS])
    assert not q.ambiguous(card(snippet=WAS), [OTHER, WAS])


@pytest.mark.parametrize("kind", ["number", "address", "truncated", "good"])
def test_reverify_does_not_restore_stale_status(monkeypatch, kind):
    a = card(snippet={"number": OTHER, "truncated": OTHER[:40]}.get(kind, WAS))
    if kind == "address":
        a["edit_was_src"]["loc"] = "стр. 35"
    a["volume_edits"] = {"6.1": dict(a, edit_location="")}
    original = deepcopy(a)
    monkeypatch.setattr(volumes, "use_project", lambda *args: None)
    monkeypatch.setattr(volumes, "volume_texts", lambda project: {"6.1": OTHER+"\n"+WAS})
    monkeypatch.setattr(volumes, "_reflag", lambda *args: dict(changed=0, cleared=0, added=0, no_change=0))
    monkeypatch.setattr(q, "inspect", lambda *args: dict(pages=[35], count=1))
    volumes.reverify_answers("Тест", [a])
    assert a["was_verified"] == a["volume_edits"]["6.1"]["was_verified"] == (kind=="good")
    for key in ("edit_was", "edit_location", "edit_was_src", "edit_shall"):
        assert a[key] == original[key]


def row(text, page=29, index=0, table=False):
    return (0, text, dict(page_number=page, chunk_index=index, is_table=table))


def test_equivalent_decimal_separator_is_not_an_exact_quote():
    converted = WAS.replace("4.70", "4,70")
    assert not q.conflict(card(snippet=converted))
    assert not q.matches(WAS, {"стр. 29": [row(converted)]})


@pytest.mark.parametrize("x,y", [("МВт","мВт"), ("MW","mW"), ("кВт","МВт"), ("МПа","Па")])
def test_unit_case_matters(x,y):
    a = card("Расчётное значение 15 "+x, "Расчётное значение 15 "+y)
    assert q.conflict(a)
    assert not q.matches(a["edit_was"], {"стр. 29": [row(a["edit_was_src"]["snippet"])]})


@pytest.mark.parametrize("cut", [1, 2, 4, 6, 8])
@pytest.mark.parametrize("order", [True, False])
def test_alternate_number_across_docx_paragraphs(cut,order):
    a = dict(card(), edit_was_src={})
    words = OTHER.split()
    parts = [" ".join(words[:cut]), " ".join(words[cut:])]
    chunks = parts+[WAS] if order else [WAS]+parts
    assert q.ambiguous(a, chunks)
    assert q.ambiguous(a, [OTHER.replace("рассеивания", "рассеи-"), WAS]) == ""
    assert q.ambiguous(a, [OTHER.replace("рассеивания", "рассеи-\nвания"), WAS])
    assert not q.ambiguous(a, [WAS, WAS])


def test_review_defers_opening_until_necessary_and_reuses_document(monkeypatch):
    calls = []
    def texts(project):
        calls.append(project)
        return {"6.1": OTHER+"\n"+WAS}
    monkeypatch.setattr(volumes, "volume_texts", texts)
    check = q.reviewer("Проверка")
    assert not q.reason(card(snippet=WAS), review=check)
    assert not calls
    for i in range(2):
        assert q.reason(dict(card(), edit_was_src=None), review=check)
    assert calls == ["Проверка"]


@pytest.mark.parametrize("pages,ok", [([29],True), ([35],False), ([29,35],False), ([],False)])
def test_review_can_use_verified_index_for_incomplete_excerpt(monkeypatch, pages, ok):
    check = q.reviewer("Проверка", {"6.1":OTHER+"\n"+WAS})
    monkeypatch.setattr(q, "inspect", lambda *args: dict(pages=pages, count=len(pages), target=True))
    assert bool(q.reason(card(snippet=WAS[:24]), review=check)) != ok


def test_pages_repeated_phrase_not_duplicate_chunks():
    assert q.matches(WAS, {"стр. 35": [row(WAS, 35)], "стр. 29": [row(WAS), row(WAS)],
                           "стр. 30": [row(WAS, 31)], "таблица": [row(WAS)]}) == [29, 35]
    assert q.matches(WAS, {"стр. 29": [row(OTHER)]}) == []


@pytest.mark.parametrize("kind", ["normal", "broken", "table", "next", "gap", "short"])
def test_only_join_contiguous_proven_overlap(kind):
    text = "Первая строка. "+WAS+" Дополнительная строка."
    left = row(text[:85]+("-" if kind=="broken" else ""))
    right = row(text[50 if kind=="short" else 9:], index=2 if kind=="gap" else 1, table=kind=="table")
    pages = {"стр. 29": [right, left]}
    if kind=="next":
        pages = {"стр. 29": [left], "стр. 30": [row(right[1], 30, 1)]}
    assert q.matches(text, pages) == ([29] if kind in {"normal","broken"} else [])


@pytest.mark.parametrize("s", ["", "123", "12. "*10+"а"*41000, " " * 20, "—"*20])
def test_empty_or_invalid_quote(s):
    with pytest.raises(ValueError):
        q.matches(s, {})


@pytest.fixture
def book(case, monkeypatch):
    case.answer.update(card())
    case.answer["edit_was_src"]["file"] = case.name
    case.args.update(action="quote_location")
    monkeypatch.setattr(books.corpus, "_index", lambda *args: object())
    monkeypatch.setattr(books.corpus, "_document", lambda *args: (
        {"стр. 29": [row(OTHER)], "стр. 35": [row(WAS, 35)]}, 2, "f"*64, True))
    return case


@pytest.mark.parametrize("kind", ["ok", "own", "missing", "full", "wrong", "stale", "sha", "signature",
                                 "file", "raw", "text", "volume", "volume-type", "version", "uncertain"])
def test_api_uses_current_card_only(book, kind):
    body, a = book.args, book.answer
    src = a["edit_was_src"]
    if kind == "own":
        a["volume_edits"] = {"6.1": dict(a, edit_was=OTHER)}
        body["volume"] = "6.1"
    if kind == "missing":
        src.pop("loc")
    if kind == "full":
        a["edit_was"] = OTHER
    if kind == "wrong":
        src["file"] = "Не тот.pdf"
    if kind == "stale":
        book.row["is_current"] = False
        book.register()
    if kind in {"sha", "signature"}:
        src["sha256" if kind=="sha" else "doc_sha"] = "0"*64
    if kind in {"file","raw","text","volume","volume-type"}:
        body["volume" if kind=="volume-type" else kind] = [] if kind=="volume-type" else "иной"
    if kind == "version":
        src["version"] = "Другая редакция"
    if kind == "uncertain":
        src["source_conflict"] = True
    before = deepcopy(a)
    if kind in {"ok","own","missing","full"}:
        result = server.api_source_review({}, body)
        assert result["pages"] == ([29] if kind in {"full","own"} else [35])
        assert result["saved"] == (None if kind=="missing" else 29)
        assert bool(result["problem"]) == (kind in {"ok","missing"})
    else:
        with pytest.raises(ValueError):
            server.api_source_review({}, body)
    assert a == before


def test_ui_displays_link_and_actual_page_without_applying(tmp_path):
    _run(tmp_path, r"""
const p=quotePageLinks({saved:29,pages:[35],count:1,target:true,local:true});
assert.match(p,/другой странице/);
assert.match(p,/Ссылка · PDF 29/);
assert.match(p,/Текст · PDF 35/);
assert.doesNotMatch(p,/Принять/);
assert.match(quotePageLinks({saved:1,pages:[1,2],count:2}),/нескольких/);
assert.match(quotePageLinks({saved:1,pages:[],count:0}),/Не удалось/);
assert.match(quotePageLinks({pages:[12],count:1}),/нет номера/);
const html=quoteLocationPanel({edit_was:"есть",edit_was_src:{file:"Безопасно.PDF"},quote_problem:"В «Было» <svg>"}, "Vol4");
assert.match(html,/quoteFindVol4/);
assert.match(html,/В сохранённом «Было»/);
assert.doesNotMatch(html,/<svg>/);
assert.equal(quoteLocationPanel({edit_was:"есть",edit_was_src:{file:"Том.docx"}}),"");
""")


def test_late_quote_response_does_not_replace_another_card(tmp_path):
    _run(tmp_path, r"""
let active=true;
answerCurrent=()=>active;
const b=element("quoteFind"),out=element("quotePages");
b.isConnected=out.isConnected=true;
const hold=deferred();replies.source_review=()=>hold.promise;
out.innerHTML="Исходный текст";
const job=inspectQuote({number:"7",revision:"R"});
active=false;
hold.resolve({saved:29,pages:[35],count:1});
await job;
assert.equal(out.innerHTML,"Исходный текст");
assert.equal(b.disabled,false);
""")
