"""Цитата из конкретного окна поиска и её пригодность для ответа специалиста."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pmoos.output import issue_sources, source_review, answers_table
from pmoos.pipeline import block1_answers as b
from pmoos.pipeline import source_context as sc
from pmoos.retrieval.hybrid import expand_hits


def hit(i, text, file="ПОС.pdf", **kw):
    pl = dict(file=file, page_number=i, loc=f"стр. {i}", chunk_index=i, section="POS",
              doc_sha="a"*64, raw_sha="b"*64, version="A")
    pl.update(kw)
    return dict(id=f"u{i}", payload=pl, text=text)


A = "Уровень шума составляет 42,7 дБА."
B = "Уровень шума составляет 47,2 дБА."


def pair(one=A, two=B, **kw):
    first, second = hit(9, one), hit(10, two, **kw)
    return expand_hits([second], {("ПОС.pdf", 9): first, ("ПОС.pdf", 10): second})[0]


def run(h, quote, width=3000, ids=None):
    windows = []
    ctx, cards = b._format_context([h], max_chars=width, windows=windows)
    data = dict(used_sources=[1] if ids is None else ids)
    if quote is not None:
        data["source_quotes"] = [dict(n=1, quote=quote)] if isinstance(quote, str) else quote
    sources, issues = sc.resolve_sources(b._normalize_answer(data), cards, windows)
    return ctx, cards[0], sources, issues


@pytest.mark.parametrize("bad", [True, False, 1.99, 1., "1.", "-1", "1.5", 0, -2, "0", "1"*5000,
                                 "٣", "[]1", "[1", [1], {"n": 1}, None])
def test_bad_ids_never_select_first_source(bad):
    normalized = b._normalize_answer(dict(used_sources=[bad, "2", "[3]", 2, " 3 "]))
    assert normalized["used_sources"] == [2, 3]
    assert normalized["_bad_sources"]
    assert run(hit(1, A), None, ids=[bad])[2] == []


def test_repeated_anchor_stays_on_requested_page_and_card():
    prefix = "длинный фрагмент пояснения " * 50
    h = pair(prefix+"Замер 3,95 м.", prefix+"Замер 6,33 м.", match="Замер")
    ctx, card, sources, issues = run(h, "Замер 6,33 м.", width=90)
    assert "3,95" not in ctx and "6,33" in ctx and "6,33" in card["snippet"]
    assert not issues and sources[0]["loc"] == "стр. 10"
    assert not run(h, "Замер 3,95 м.", width=90)[2]


def test_neighbour_is_addressed_by_own_metadata_and_does_not_change_card():
    _, card, sources, issues = run(pair(), A)
    assert not issues
    s, = sources
    assert (s["loc"], s["page_number"], s["chunk_index"], s["chunk_id"]) == ("стр. 9", 9, 9, "u9")
    assert s["section"] == "POS" and s["doc_sha"] == "a"*64
    assert s["raw_sha"] == "b"*64 and s["version"] == "A" and s["snippet"] == A
    assert card["snippet"] == B and card["chunk_id"] == "u10"
    assert set(s).isdisjoint({"parts", "text", "original_text", "prompt"})


def test_one_number_can_name_two_quotes_if_each_is_unambiguous():
    quotes = [dict(n=1, quote=A), dict(n="[1]", quote=B), dict(n=1, quote=A)]
    _, _, sources, issues = run(pair(), quotes)
    assert not issues and [s["page_number"] for s in sources] == [9, 10]


@pytest.mark.parametrize("quote", [None, [], "Уровень шума составляет", "Шум другой", "Уровень шума составляет 42",
                                   "Уровень шума составляет 42,7 дБА. Уровень шума составляет 47,2 дБА.",
                                   [{"n": True, "quote": A}], [None], {"n": 1, "quote": A}, [dict(n=1)]])
def test_bad_or_ambiguous_never_falls_back_to_central_quote(quote):
    _, card, sources, issues = run(pair(), quote)
    assert not sources and issues and card["snippet"] == B


def test_one_failed_item_keeps_warning_even_if_other_succeeds():
    _, _, sources, issues = run(pair(), A, ids=[1, 299, False])
    assert len(sources) == 1 and len(issues) == 2
    answer = dict(number="23", sources=sources, source_issues=issues)
    assert answers_table.source_warning(answer)
    with pytest.raises(ValueError, match="23"):
        source_review.require_current_sources("учебный", [answer])


def test_legacy_single_short_fragment_and_blank_or_unseen():
    assert run(hit(1, A), None)[2][0]["attribution"] == "fragment"
    assert not run(hit(1, A*30), None)[2]
    h = hit(1, A + " пояснение"*130 + B)
    assert not run(h, B, 65)[2]
    assert not run(h, A, ids=[])[2]
    assert not run(hit(1, A, loc=""), A)[2]


@pytest.mark.parametrize("original,quote", [
    ("Температура − 12 градусов в среднем.", "12 градусов в среднем."),
    ("Температура -12 градусов в среднем.", "12 градусов в среднем."),
    ("Максимум 8,733E-04 г/с.", "Максимум 8,733"),
    ("Максимум 8,733E-04 г/с.", "Максимум 8,733E"),
    ("Код 4 06 110 01 31 2 в таблице.", "Код 4 06 110 01 31"),
    ("Сумма 12 345 руб.", "345 руб."),
    ("Недопустимое воздействие на объект", "допустимое воздействие на объект"),
    ("Уровень 123 дБА", "Уровень 12"),
])
def test_no_fragment_of_a_token_or_sign(original, quote):
    assert not run(hit(1, original), quote)[2]
    assert not issue_sources._contains(original, quote)
    assert run(hit(1, original), original)[2]


def test_shortened_table_must_not_generate_an_artificial_quote():
    h = hit(7, "Таблица 7.5\n6 | 6493,14 руб.")
    h["parts"] = [dict(id="u7", start=0, end=len(h["text"]),
                       original_text="Таблица 7.5\nКод | Плата\n6 | 6493,14 руб.")]
    assert not run(h, h["text"])[2] and not run(h, None)[2]
    assert run(h, "6 | 6493,14 руб.")[2]


def test_consistency_against_same_edition_and_unique_offsets():
    h = pair()
    assert len(h["parts"]) == 2
    for changes in (dict(doc_sha="c"*64), dict(id="u10"), dict(end=999999), dict(start=-5)):
        bad = dict(h, parts=[dict(h["parts"][0], **changes), h["parts"][1]])
        _, card, sources, issues = run(bad, B)
        assert not sources and issues and not card["snippet"]


def test_sheet_only_has_visible_numbers_and_uses_actual_addresses():
    win = sc.window(pair(), 3000)
    sheet = b._data_sheet([(5, p) for p in win.parts], "")
    assert "42,7 дБА [5] [ПОС.pdf, стр. 9]" in sheet
    assert "47,2 дБА [5] [ПОС.pdf, стр. 10]" in sheet
    assert "Строка 12,7" not in b._data_sheet([], "Строка 12,7" + "0"*612)


@pytest.mark.parametrize("a,wrong", [(A, B), (A, A.replace("дБА", "дБ")),
                                     ("Средняя температура − 12 градусов.", "Температура 12 градусов."),
                                     ("Расход 8,733E-04 г/с.", "Расход 8,733E-03 г/с."),
                                     ("Длина 6,33 м", "Длина 6,33 км")])
def test_answer_must_use_the_cited_number_in_all_fields(a, wrong):
    s = [dict(snippet=a)]
    assert not sc.check_values(s, a, "", a, {})
    assert sc.check_values(s, wrong, "", "", {})
    assert sc.check_values(s, "", wrong, "", {})
    assert sc.check_values(s, "", "", wrong, {})
    assert sc.check_values(s, "", "", "", {"6.2": dict(edit_shall=wrong)})


@pytest.mark.parametrize("hidden", [False, True])
def test_pack_never_uses_uncited_number_from_other_page_or_hidden_tail(tmp_path, monkeypatch, hidden):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    was = "Шумовое воздействие определяется по материалам расчёта."
    vol = hit(61, was, "Том 6.1.pdf", section="OOS")
    row = SimpleNamespace(number="1", text="Уточнить проектные данные.", category="Правка по источникам")
    h = hit(9, A + " описание"*700 + " " + B) if hidden else pair()
    info = dict(hits_per=[[h]], tv_by_idx={0: ["6.1"]}, vol_hits_by_idx={0: {"6.1": [vol]}},
                oos_map={"6.1": "Том 6.1.pdf"}, oos_files=["Том 6.1.pdf"], oos_by_num={}, passport="")
    reply = dict(answer="Данные уточнены.", edit_was=was, edit_shall=B, edit_location="Том 6.1",
                 used_sources=[1], source_quotes=[dict(n=1, quote=A)])
    with patch.object(b, "collect_context_hits", return_value=info), \
            patch.object(b, "batch_chat", return_value=[dict(ok=True, result=reply)]) as ai:
        out = b._answer_pack("Учебный", {"memory.enabled": False}, "линейный", [row], ["POS"])[0]
    prompt = ai.call_args.args[1][0][1]["content"]
    assert "source_quotes" in prompt and ("47,2" not in prompt) == hidden
    assert out["sources"][0]["loc"] == "стр. 9"
    assert out["confidence"] == "low" and out["low_support"] and out["sources_unverified"]
    assert "47,2" in " ".join(out["source_issues"])




@pytest.mark.parametrize("original,claim", [
    ("Итого FREGAT LED 55 | шт. | 18", "Всего 18 шт."),
    ("Qог = 0.213467 [м³/с]", "Расход 0,213467 м³/с."),
    ("Qог [м3/с] | 0.213467", "Расход 0,213467 м³/с."),
    ("Уровень шума, дБА | 42,7", "Уровень шума 42,7 дБА."),
    ("Уровень шума 42,70 дБА.", "Уровень шума 42,7 дБА."),
    ("Масса 8,733E-04 г/с.", "Масса 0,0008733 г/с."),
    ("Рабочие показатели приведены в таблицах 3.33–3.35.", "Расчёт в таблице 3.34."),
])
def test_equal_measures_keep_original_in_card(original, claim):
    s = dict(snippet=original)
    assert not sc.check_values([s], claim, "", claim, {})
    assert b.compare(sc.comparable(original), sc.comparable(claim))["ok"]
    assert s["snippet"] == original


@pytest.mark.parametrize("claim", ["в таблицах 3.33–3.35", "из таблиц 3.33, 3.34 и 3.35",
                                   "из таблицы 3.33 и 3.35", "табл. 3.33–3.35",
                                   "таблица 3.33б", "таблица 3.33.1"])
def test_table_list_needs_every_number(claim):
    assert sc.check_values([dict(snippet="См. таблицу 3.33.")], claim, "", "", {})


@pytest.mark.parametrize("original,claim", [
    ("Для 2 контрольных точек. Источник №9.", "Для 9 контрольных точек."),
    ("Для 2 контрольных точек.", "Для 9 контрольных точек."),
    ("Ночью 42,7 дБА. Днём 47,2 дБА.", "Ночью 47,2 дБА."),
    ("Высота 9 м. Длина 2 м.", "Длина 9 м. Высота 2 м."),
    ("На участке отсутствуют объекты охраны.", "На участке присутствуют объекты охраны."),
    ("Значение не превышает норматив.", "Значение превышает норматив."),
    ("В сравнении с нормативом − 0,2.", "В сравнении с нормативом 0,2."),
    ("Плата 0,4 кг.", "Плата 0,4 кг/сут."),
    ("Итого FREGAT LED 55 | шт. | 18", "Всего 55 шт."),
])
def test_same_sentence_with_different_meaning(original, claim):
    assert sc.check_values([dict(snippet=original)], claim, "", "", {})


@pytest.mark.parametrize("text,quote", [("Площадь 12, 34 га.", "Площадь 12"), ("Масса 42,7 т/год.", "Масса 42,7 т")])
def test_unit_and_fraction_not_clipped(text, quote):
    assert not run(hit(1, text), quote)[2]


def test_volume_is_not_an_independent_source_of_new_values():
    src = dict(file="Том.pdf", snippet=A)
    assert sc.check_values([src], A, "", A, {}, ["Том.pdf"])
    assert sc.check_values([dict(src, tag="ТОМ-АДРЕСАТ 6.1")], A, "", A, {})
    assert not sc.check_values([dict(src, tag="ПРИЛОЖЕНИЕ 3.1")], A, "", A, {}, ["Том.pdf"])


def test_refresh_drops_fixed_mismatch_but_preserves_bad_address():
    a = dict(answer=B, edit_shall=B, sources=[dict(snippet=A)], source_selection_issues=[])
    sc.refresh(a)
    assert a["source_issues"] and a["low_support"]
    a.update(answer=A, edit_shall=A)
    sc.refresh(a)
    assert not a["source_issues"] and not a["low_support"]
    a.update(source_selection_issues=["неверный адрес"])
    sc.refresh(a)
    assert a["source_issues"] == ["неверный адрес"]


def test_bad_provenance_never_claims_an_answer():
    assert not run(dict(hit(1, A), source_conflict=True), A)[2]


def test_no_approval_by_placement_when_reference_failed(monkeypatch):
    a = dict(number="7", status="proposed", source_issues=["число"])
    monkeypatch.setattr(b, "load_answers", lambda p: {"answers": [a]})
    with pytest.raises(ValueError, match="примите ответ"):
        b.accept_placement("Учебный", "7", "6.1", "Исходная фраза")
    assert a["status"] == "proposed" and "placements" not in a
