"""Номера цитат и выбор конкретной записи в карточке специалиста."""

from pathlib import Path
import runpy
import json

import pytest

from app.gui import server
from pmoos.output import answer_form, source_review
from pmoos.output.source_labels import card_labels, check_request, labels
from pmoos.pipeline import source_roles


def load_test(filename):
    return runpy.run_path(str(Path(__file__).with_name(filename)))


base = load_test("test_v069_review.py")
ledger = load_test("test_v081_ledger.py")
case = base["case"]
run = load_test("test_v063_d_ui.py")["_run"]


def selected(case):
    return server.api_answers(dict(project=case.project), None)["answers"][0]


def start(case, first=7, second=13):
    case.source["n"] = first
    case.other["n"] = second
    body = ledger["seed"](case)
    data = selected(case)
    return dict(body, pool="selected", citation_key=data["sources"][0]["citation"]["key"]), data


def inspect(params):
    return server.api_source_review({}, dict(params, action="inspect"))


@pytest.mark.parametrize(
    "n,number",
    [
        (1, 1),
        (999999, 999999),
        (" 7 ", 7),
        ("[3]", 3),
        (" [456] ", 456),
        (None, None),
        ("", None),
        (0, None),
        (-2, None),
        (True, None),
        (False, None),
        (4.5, None),
        (1.0, None),
        ("1234567", None),
        (9999999, None),
        ("٣", None),
        ("007", None),
        ("[-1]", None),
        ("3] [5", None),
        ("<img>", None),
        ({"n": 8}, None),
        ([1], None),
        ("[99] x", None),
        ("1.", None),
        ("3-4", None),
    ],
)
def test_card_and_form_use_the_same_notation(n, number):
    src = dict(n=n, file="Основа.pdf")
    (marker,) = labels([src])
    ref = answer_form._references({"sources": [src]}, [dict(file=src["file"], loc="стр. 1", verified=True)])
    assert marker.number == number
    prefix = f"[{number}]" if number else "1."
    assert ref.startswith(prefix + " ")
    assert ref.count("[") == int(bool(number))
    (entry,) = card_labels([src], pool="selected", revision="r")
    assert entry["mark"] == (prefix if number else "") and entry["caption"] == marker.caption
    assert "<img>" not in ref


@pytest.mark.parametrize(
    "left,right", [(7, 13), ("12", "[4]"), (7, "[7]"), ("1", 1), (None, 1), (1, None), (3, 3)]
)
def test_repeat_or_missing_number_keeps_every_reference(case, left, right):
    body, row = start(case, left, right)
    a, b = row["sources"]
    markers = labels([a, b])
    for i, ref in enumerate((a, b)):
        assert ref["citation"]["caption"] == markers[i].caption
        assert ref["citation"]["repeated"] == markers[i].repeated
        v = inspect(dict(body, ordinal=i, citation_key=ref["citation"]["key"]))
        assert v["loc"] == ref["loc"] and v["text"] == ref["snippet"]
    assert a["citation"]["key"] != b["citation"]["key"]
    assert markers[0].caption != markers[1].caption
    if markers[0].repeated:
        printed = answer_form._references(
            row, [dict(file=s["file"], loc=s["loc"], verified=True) for s in (a, b)]
        )
        assert all(m.caption in printed for m in markers)


@pytest.mark.parametrize(
    "key,value",
    [
        ("ordinal", 1),
        ("ordinal", -1),
        ("ordinal", True),
        ("ordinal", 0.0),
        ("ordinal", [0]),
        ("pool", "FOUND"),
        ("pool", "found"),
        ("pool", ""),
        ("pool", None),
        ("citation_key", "stale"),
        ("citation_key", ""),
        ("n", 7),
        ("book", "B"),
        ("lookup", "L"),
        ("revision", "other"),
    ],
)
@pytest.mark.parametrize("route", ["inspect", "page"])
def test_mixed_requests_never_redirect(case, key, value, route, monkeypatch):
    from pmoos.output import source_page

    body, _ = start(case)
    original = base["saved"](case)
    body[key] = value
    monkeypatch.setattr(source_page, "read_page", lambda *a, **kw: pytest.fail("чужая страница"))
    with pytest.raises(ValueError):
        if route == "inspect":
            inspect(body)
        else:
            server.api_source_page(dict(body, page="1"), b"")
    assert base["saved"](case) == original


@pytest.mark.parametrize(
    "value", ["00", "01", " 1", "1.0", "+1", "-1", True, False, None, [], {}, 1.9, "٢", "", 10**12]
)
def test_page_uses_only_decimal_ordinal(case, value):
    q = base["start"](case)
    with pytest.raises(ValueError):
        server.api_source_page(dict(q, ordinal=value, page=1), b"")


@pytest.mark.parametrize("field", ["ordinal", "pool", "citation_key", "book", "lookup", "n", "page"])
@pytest.mark.parametrize("value", ["", "%20", "1&{field}=2"])
def test_ambiguous_request_in_url(field, value):
    with pytest.raises(ValueError):
        server._source_query(f"{field}=" + value.format(field=field))


def test_url_with_unicode_filename():
    query = server._source_query("project=Площадка&ordinal=0&pool=selected&citation_key=a&page=3&check=")
    assert query == dict(project="Площадка", ordinal="0", pool="selected", citation_key="a", page="3")


@pytest.mark.parametrize(
    "key", ["n", "file", "loc", "snippet", "section", "doc_sha", "chunk_index", "raw_sha"]
)
def test_stamp_pins_exact_source_even_if_mark_remains(key):
    src = dict(n=7, file="Том", loc="стр. 2", snippet="Выдержка")
    first, second = card_labels([src, src], pool="selected", revision="v")
    assert first["key"] != second["key"]
    args = dict(revision="v", pool="selected", citation_key=first["key"])
    check_request(dict(sources=[src]), args, 0, found=False)
    with pytest.raises(ValueError):
        check_request(dict(sources=[dict(src, **{key: "изменено"})]), args, 0, found=False)


@pytest.mark.parametrize(
    "wrong",
    [
        {"n": 1},
        {"pool": "found"},
        {"citation_key": "one"},
        {"citation_keys": []},
        {"citation_keys": None},
        {"citation_keys": ["b", "a"]},
    ],
)
def test_set_cannot_be_checked_as_a_single_fragment(case, wrong):
    _, row = start(case)
    batch = dict(project=case.project, number="7", revision=row["revision"], action="check_set")
    keys = [s["citation"]["key"] for s in row["sources"]]
    result = server.api_source_review({}, dict(batch, citation_keys=keys))
    assert [r["ordinal"] for r in result["checks"]] == [0, 1]
    for invalid in [wrong, dict(citation_keys=keys[::-1])]:
        with pytest.raises(ValueError):
            server.api_source_review({}, dict(batch, **invalid))


def test_selection_and_restoration_renumber_only_the_positions(case):
    body, row = start(case)
    old = base["saved"](case)
    assert [s["citation"]["caption"] for s in row["sources"]] == ["[7] · позиция 1", "[13] · позиция 2"]
    server.api_source_review({}, ledger["remove"](body))
    after = selected(case)
    assert after["sources"][0]["citation"]["caption"] == "[13] · позиция 1"
    assert after["excluded_sources"][0]["mark"] == "[7]"
    with pytest.raises(ValueError):
        inspect(body)
    server.api_source_review({}, ledger["undo"](case))
    restored = base["saved"](case)
    assert restored["sources"] == old["sources"]
    assert all("citation" not in s for s in restored["sources"])
    assert [s["citation"]["mark"] for s in selected(case)["sources"]] == ["[7]", "[13]"]
    assert restored["status"] == "draft"


def test_old_search_without_a_selected_reference_is_not_a_page_request(case):
    q = base["start"](case, sources=[], retrieved_sources=[case.source])
    v = inspect(q)
    assert v["fallback"] and "поиска" in v["warning"] and all(not o["key"] for o in v["options"])
    with pytest.raises(ValueError):
        server.api_source_page(dict(q, page=1), b"")


def test_found_results_skip_old_empty_records_without_changing_original(case):
    q = base["start"](case, sources=[], retrieved_sources=[None, case.source, "—", case.other])
    row = selected(case)
    entry = row["found_sources"][1]
    v = server.api_source_review(
        {}, dict(q, ordinal=1, action="inspect_found", pool="found", citation_key=entry["citation"]["key"])
    )
    assert v["loc"] == case.other["loc"]
    assert base["saved"](case)["retrieved_sources"][0] is None


def test_empty_used_record_never_shifts_the_selection():
    with pytest.raises(ValueError):
        source_review.reference({"sources": [None, dict(n=2)]}, 0)


def test_changed_choice_keeps_number_and_reopens(case):
    case.source.update(n=7)
    body = base["start"](case)
    s = selected(case)["sources"][0]
    request = dict(body, pool="selected", citation_key=s["citation"]["key"])
    change = base["choice"](request)
    with pytest.raises(ValueError):
        server.api_source_review({}, dict(change, ordinal=1))
    server.api_source_review({}, change)
    assert base["saved"](case)["sources"][0]["n"] == 7
    assert selected(case)["sources"][0]["citation"]["mark"] == "[7]"
    with pytest.raises(ValueError):
        inspect(request)


def test_diagnostics_show_mark_for_failed_reference(case):
    case.source.update(n=13)
    base["start"](case)
    report = source_review.citation_report(case.project, [base["saved"](case)])
    assert "Источник [13] · позиция 1" in report["issues"]["7"][0]


@pytest.mark.parametrize("changed", ["later", "gap", "other_section", "reverse", "duplicate", "same_page"])
def test_separated_parts_are_view_only(changed):
    places = {}

    def add(idx, page, text, section="OOS"):
        loc = f"стр. {page}"
        places.setdefault(loc, []).append((str(idx), text, dict(chunk_index=idx, section=section)))

    add(0, 20, "Приложение. Ведомость")
    add(
        2 if changed == "gap" else 1,
        20 if changed == "same_page" else (5 if changed == "reverse" else 50),
        "Данные по площадке",
        "ABC" if changed == "other_section" else "OOS",
    )
    if changed == "duplicate":
        add(2, 70, "Ведомость")
        add(3, 71, "Данные")
    item = dict(text="Ведомость … Данные", loc="стр. 20", verified=False, hint="Сверьте.")
    opts, choices = source_review._choices((places, {}, "abc", None), dict(section="OOS"), item)
    assert not choices and all(not o["key"] for o in opts)
    n = 2 if changed == "duplicate" else 0 if changed in ("gap", "other_section") else 1
    assert [(v["pair"], v["part"]) for v in opts] == [(i, j) for i in range(1, n + 1) for j in (1, 2)]
    if n:
        assert [o["snippet"] for o in opts[:2]] == ["Ведомость", "Данные"]


@pytest.mark.parametrize("n", [None, 4, "[4]"])
def test_fact_identity_is_independent_of_printed_number(n):
    def item(txt):
        return dict(n=n, file="Текст", loc="стр. 1", snippet=txt)

    first = "Приток — 37 м³/ч."
    second = "Отток — 15 м³/ч."
    claim = "Отток — 37 м³/ч."
    assert not source_roles.diagnose([item(first), item(second)], claim, "", "", {})
    warning = source_roles.diagnose([item(first + " " + second)], claim, "", "", {})
    assert warning
    if n is not None:
        assert "цитата [4]" in warning[0]


def test_buttons_and_pair_heading_are_readable_and_escaped(tmp_path):
    refs = [dict(n=n, file='<Том>"', loc="стр. 5", snippet="Земля") for n in (7, 13, 7, None)]
    for src, meta in zip(refs, card_labels(refs, pool="selected", revision="v")):
        src["citation"] = meta
    result = run(
        tmp_path,
        "const refs="
        + json.dumps(refs, ensure_ascii=False)
        + ";"
        + r"""
    out.panel=selectedSources({sources:refs});
    out.args=citationArgs(refs[0]);
    out.found=citationArgs(refs[0],true);
    out.parts=placeHeading([{pair:1,part:1,page:45},{pair:1,part:2,page:6}],0);
    out.single=placeHeading([{page:7}],0);
    """,
    )
    assert "<Том>" not in result["panel"]
    assert result["args"] == dict(pool="selected", citation_key=refs[0]["citation"]["key"])
    assert result["found"]["pool"] == "found"
    assert "Страницы PDF 45 и 6" in result["parts"] and "другие страницы" in result["parts"]
    assert not result["single"]
    assert result["panel"].count("data-citation-jump=") == 4
    for part in ("[7] · позиция 1", "[7] · позиция 3", "[13] · позиция 2", "на позиции 4"):
        assert part in result["panel"]


@pytest.mark.parametrize("broken", [{"file": "Повреждение"}, [None], ["слово"], [None, {"file": "Документ"}]])
def test_broken_selected_sources_do_not_offer_another_ordinal(case, broken):
    from pmoos.output.docx_writer import _force_shall_view

    row = dict(sources=broken)
    assert "Повреждён список" in source_review.missing_basis(row)
    assert _force_shall_view(row, None, "", "placeholders") == {"*": []}
    body = base["start"](case, sources=broken)
    card = selected(case)
    assert not card["sources"] and card["basis_missing"]
    with pytest.raises(ValueError):
        inspect(body)
    assert base["saved"](case)["sources"] == broken


def test_pdf_visibility_after_link(tmp_path):
    result = run(
        tmp_path,
        """
    window.innerWidth=1366;window.innerHeight=800;
    out.delta=[[0,410],[20,430],[175,280],[300,350],[160,160]].map(([visible,height])=>{
      const dlg={scrollTop:0,querySelector:()=>({getBoundingClientRect:()=>({bottom:92})}),getBoundingClientRect:()=>({bottom:700})};
      const box={closest:()=>dlg,getBoundingClientRect:()=>({height,top:700-visible,bottom:700-visible+height})};
      scrollToPdf(box,850,true);
      return dlg.scrollTop;
    });
    """,
    )
    assert result["delta"] == [600, 580, 425, 0, 0]


@pytest.mark.parametrize("old", ["0.131.0", "0.156.0", "0.194.0", "0.195.0"])
@pytest.mark.parametrize("field", ["", "source_sig", "indicators_t", "object_type"])
def test_reference_captions_keep_existing_chapters(monkeypatch, old, field, tmp_path):
    import pmoos
    from pmoos.pipeline import section_gen

    payload = ("ООС", "показатели", [dict(n="1", title="Цель работы")])
    options = dict(
        project="Площадка", indicators_t="Площадь", object_type="линейный", source_sig="Редакция А"
    )
    current = section_gen._partial_sig(*payload, **options)
    with monkeypatch.context() as prior:
        prior.setattr(pmoos, "__version__", old)
        stored = section_gen._partial_sig(*payload, **options)
    assert stored == current
    path = tmp_path / "section_gen_partial.json"
    backup = tmp_path / "reserve.json"
    monkeypatch.setattr(section_gen, "_partial_path", lambda name: path)
    monkeypatch.setattr(section_gen, "_reserve_path", lambda name: backup)
    saved = {"1": dict(n="1", text="Проверенный текст главы.")}
    before = json.dumps(dict(units=saved, sig=stored), ensure_ascii=False).encode()
    path.write_bytes(before)
    if field:
        options[field] += " с изменениями"
    fresh = section_gen._partial_sig(*payload, **options)
    assert (fresh == stored) == (not field)
    result = section_gen._resume_units(
        "Площадка", fresh, *payload, **{k: v for k, v in options.items() if k != "project"}
    )
    assert result == ({} if field else saved)
    assert path.read_bytes() == before
