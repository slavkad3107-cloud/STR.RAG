"""Плата в ООС. Произведения, итоги, периоды, печать, сохранённые главы."""
import copy
from decimal import localcontext
import io
import json

import pytest
from docx import Document

import pmoos
from pmoos.pipeline import fee_review as fees, section_gen as gen, volume_tables as vt
from pmoos.pipeline.section_status import report


def row(no="1", vals=("13,4", "17,3", "1,19", "275,86"), *, period=vt.PER_C):
    return dict(type="row", no=no, vals=list(vals), name="Лом бетона", page=108,
                period=period, **{"class": "5"})


def total(value="275,86", label="ИТОГО за период реконструкции", period=vt.PER_C):
    return dict(type="total", label=label, value=value, period=period, page=108)


def section(text="ТКО", period=vt.PER_C):
    return dict(type="section", text=text, page=107, period=period)


def check(items):
    return fees.review(items)["issues"]


@pytest.mark.parametrize(("vals", "exact", "rounded"), [
    (("13,4", "17,3", "1,19", "275,86"), "275,8658", "275,87"),
    (("13525", "17,3", "1,19", "278439,17"), "278439,175", "278439,18"),
    (("0.001", "5", "1", "0"), "0,005", "0,01"),
    (("0,0001", "49", "1", "0,01"), "0,0049", "0,00"),
    (("2", "12,34", "0,5", "12,35"), "12,340", "12,34"),
])
def test_multiplication_uses_printed_values(vals, exact, rounded):
    data = [row(vals=vals), total(vals[-1])]
    before = copy.deepcopy(data)
    with localcontext() as ctx:
        ctx.prec = 4
        ctx.rounding = "ROUND_DOWN"
        item, = check(data)
    assert item["kind"] == "product"
    assert (item["exact"], item["rounded"], item["printed"]) == (exact, rounded, vals[-1])
    assert item["page"] == 108 and item["row"] == "1"
    assert data == before
    assert vt.fee_status(dict(items=data)).startswith("проверить")
    fixed = [row(vals=(*vals[:3], rounded)), total(rounded)]
    assert check(fixed) == []


@pytest.mark.parametrize("vals", [
    ("5170,0", "663,2", "1,19", "4080205,36"),
    ("0", "1,11", "2", "0,00"),
    ("1,00", "0,00", "1", "0"),
    ("1", "1", "1", "1.00"),
    ("10000000000000000000", "100", "1,123456789", "1123456789000000000000"),
])
def test_equal_amount_not_marked(vals):
    items = [row(vals=vals), total(vals[-1])]
    assert check(items) == []
    assert vt.fee_status(dict(items=items)).startswith("сверено")


@pytest.mark.parametrize("missing", ["-", "—", "–", "", "1e2", "1,2.3", "÷", "NaN", "inf", "9" * 41, None])
def test_unreadable_is_not_zero(missing):
    data = [row(vals=("1", missing, "1", "0")), total("0")]
    assert check(data)[0]["kind"] == "missing"
    assert vt.fee_status(dict(items=data)).startswith("проверить")


@pytest.mark.parametrize("dash", ["-", "—", "–"])
def test_tko_dashes_separate(dash):
    items = [section("Период строительства. Твердые коммунальные отходы"),
             row(vals=("2", dash, dash, dash)), total(dash, "ИТОГО по ТКО"),
             section("Период строительства. За исключением ТКО"),
             row("2", ("2", "3", "4", "24")), total("24", "ИТОГО по прочим отходам"), total("24")]
    assert fees.review(items) == dict(issues=[], dashes=1, checked=1, totals=2)
    assert vt.fee_status(dict(items=items)).startswith("сверено")
    items[2]["value"] = "0,00"
    assert check(items)[0]["kind"] == "empty_total"
    items[2]["value"] = dash
    items[4]["vals"][1:] = [dash] * 3
    assert check(items)[0]["kind"] == "missing"


@pytest.mark.parametrize("i", [0, 1, 2, 3])
def test_missing_column(i):
    item = row()
    item["vals"].pop(i)
    assert "разобраны не все" in vt.fee_status(dict(items=[item, total()]))
    assert check([item, total()])[0]["kind"] == "fields"


@pytest.mark.parametrize("wrong", ["126550,91", "126550,93", "126550,95", "126551,92", "-"])
def test_subtotal_and_period_total_checked_independently(wrong):
    data = [row(vals=("126550,92", "1", "1", "126550,92")),
            total(wrong, "ИТОГО без ТКО"), total("126550,92")]
    problem, = check(data)
    assert problem["kind"] == ("missing_total" if wrong == "-" else "sum")
    assert vt.fee_status(dict(items=data)).startswith("проверить")
    data[1]["value"], data[2]["value"] = "126550,92", wrong
    assert check(data)[0]["kind"] == problem["kind"]


@pytest.mark.parametrize("label", ["ИТОГО по группе", "ИТОГО за период строительства"])
def test_no_unchecked_rows_after_last_total(label):
    data = [row(vals=("1", "1", "1", "1")), total("1", label),
            row("2", ("3", "1", "1", "3"))]
    assert any(issue["kind"] == "uncovered" for issue in check(data))
    assert vt.fee_status(dict(items=data)).startswith("проверить")


def split(monkeypatch, items, *, error=None, dropped=None):
    f = "ООС_том 6.2.pdf"
    tab = dict(items=items, table_no="7.5", page=107, dropped=dropped or [])
    tab.update(vt._fee_check(tab))
    monkeypatch.setattr(vt, "parse_fee_tables", lambda units: [tab])
    return vt.fee_tables([dict(file=f, page_number=108, error=error)], {"2": f}, {f: []})


@pytest.mark.parametrize("which", ["first", "second", "none", "missing_total"])
def test_two_periods_independent(monkeypatch, which):
    items = [row(vals=("2", "1", "1", "2,01" if which == "first" else "2")),
             total("2,01" if which == "first" else "2"),
             section("Период эксплуатации", vt.PER_O),
             row("2", ("5", "1", "1", "5,01" if which == "second" else "5"), period=vt.PER_O)]
    if which != "missing_total":
        items.append(total("5,01" if which == "second" else "5", "ИТОГО за период эксплуатации", vt.PER_O))
    out = split(monkeypatch, items)
    a, b = [out["2", per][0] for per in (vt.PER_C, vt.PER_O)]
    assert a["ok"] == (which != "first")
    assert b["ok"] == (which not in {"second", "missing_total"})
    assert a["fee_review"]["checked"] == b["fee_review"]["checked"] == 1
    assert "строк 2" not in a["status"] + b["status"]


@pytest.mark.parametrize("problem", ["read", "dropped", "gap", "orphan_total"])
def test_structural_errors_are_not_lost(monkeypatch, problem):
    items = [row(vals=("3", "1", "1", "3")), total("3")]
    if problem == "gap":
        items[0]["no"] = "2"
    if problem == "orphan_total":
        items.append(total("3", period=vt.PER_O))
    out = split(monkeypatch, items, error="Не разобрано" if problem == "read" else None,
                dropped=["3"] if problem == "dropped" else None)
    a = out["2", vt.PER_C][0]
    assert not a["ok"] and a["fee_parse_issue"]


def test_output_keeps_source_and_alert(monkeypatch):
    x = split(monkeypatch, [row(), total()])
    table = x["2", vt.PER_C][0]
    md = vt.fee_md(table, "10.2.1")
    assert md.count("◈ ПРОВЕРИТЬ") == 1
    assert "[ООС_том 6.2.pdf, стр. 108]" in md
    assert "13,4 × 17,3 × 1,19 = 275,8658" in md
    assert "до копеек 275,87" in md
    assert "| 275,86 |" in md and "| 275,87 |" not in md
    doc = Document()
    gen._write_body(doc, md, "10.2", 2)
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    saved = Document(buf)
    assert saved.tables[0].cell(1, 6).text == saved.tables[0].cell(2, 6).text == "275,86"
    assert any("275,87" in p.text for p in saved.paragraphs)
    result = report([dict(n="10.2", chapter="Плата", text=md)], 1, "")
    assert "275,87" in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("old_version", ["0.114.0", "0.115.0", "0.116.0"])
def test_previous_cache_keeps_only_unaffected_chapters(monkeypatch, old_version):
    units = [dict(n=n, title=title) for n, title in (
        ("1", "Введение"), ("10.2", "Расчёт"), ("11", "Новая плата за отходы"),
        ("12", "Иные таблицы"), ("13", "Приложения"))]
    cached = {u["n"]: dict(n=u["n"], text="Ранее проверено") for u in units}
    cached["12"]["vtables"] = [{"kind": "fee"}]
    args = ("OOS", "данные", units)
    options = dict(indicators_t="", object_type="линейный", source_sig="тот же том")
    monkeypatch.setattr(pmoos, "__version__", old_version)
    old = gen._partial_sig(*args, project="тест", **options)
    monkeypatch.setattr(pmoos, "__version__", "0.117.0")
    new = gen._partial_sig(*args, project="тест", **options)
    assert new != old
    states = {old: cached}
    monkeypatch.setattr(gen, "_load_partial", lambda p, k: copy.deepcopy(states.get(k, {})))
    assert list(gen._resume_units("тест", new, *args, **options)) == ["1", "13"]
    changed = dict(options, source_sig="другая редакция")
    key = gen._partial_sig(*args, project="тест", **changed)
    assert gen._resume_units("тест", key, *args, **changed) == {}
    states[new] = {"10.2": dict(n="10.2", text="Новая сверка")}
    assert gen._resume_units("тест", new, *args, **options) == states[new]


@pytest.mark.parametrize("sep", [" ", "\u202f", "\u00a0"])
def test_grouped_numbers_kept_in_one_column(sep):
    amount = "4 080 205,36".replace(" ", sep)
    lines = [(108, s) for s in ("5170,0", "663,2", "1,19", amount)]
    vals, next_line = vt._w_values(lines, 0, 4, limit=6, fee=True)
    assert vals[-1] == amount and next_line == 4
    assert check([row(vals=vals), total(amount)]) == []
    assert vt.fee_status(dict(items=[row(vals=vals), total(amount)])).startswith("сверено")
    assert vt._F_TAIL_VAL_RX.search("ИТОГО за период: " + amount)[1] == amount


def test_extra_value_not_silently_truncated():
    vals, _ = vt._w_values([(1, s) for s in ("2", "3", "4", "24,00 8,23")], 0, 4, fee=True)
    assert vals == ["2", "3", "4"]
    assert check([row(vals=vals), total("24")])[0]["kind"] == "fields"


@pytest.mark.parametrize("sep", [" ", "\u202f", "\u00a0"])
@pytest.mark.parametrize("mass,rate,payment", [
    ("5 170,0", "663,2", "4 080 205,36"), ("13 525", "17,3", "278 439,17")
])
def test_grouped_mass_does_not_move_columns(sep, mass, rate, payment):
    fields = [mass.replace(" ", sep), rate, "1,19", payment.replace(" ", sep)]
    lines = [(108, val) for val in [*fields, "10", "Наименование"]]
    vals, pos = vt._w_values(lines, 0, 4, limit=6, fee=True)
    assert vals == fields and pos == 4
    issues = check([row(vals=vals), total(fields[3])])
    assert [x["kind"] for x in issues] == (["product"] if mass == "13 525" else [])


def test_next_number_is_not_a_payment():
    lines = [(108, s) for s in ["5 170,0", "663,2", "1,19", "10", "Лом бетона"]]
    vals, pos = vt._w_values(lines, 0, 4, limit=6, fee=True)
    assert vals == ["5 170,0", "663,2", "1,19"] and pos == 3


@pytest.mark.parametrize("reason", ["source_conflict", "address", "missing_pages"])
def test_source_error_in_relevant_page(monkeypatch, reason):
    f = "том 6.2.pdf"
    first = row(vals=("2", "1", "1", "2"))
    tab = dict(items=[first, dict(total("2"), page=111)], page=108, table_no="7.5")
    chunks = [dict(file=f, page_number=i, loc=f"стр. {i}", text="строка") for i in range(108, 112)]
    if reason == "source_conflict":
        chunks[-1]["source_conflict"] = True
    elif reason == "address":
        chunks[-1]["loc"] = "стр. 125"
    else:
        chunks.pop(2)
    monkeypatch.setattr(vt, "parse_fee_tables", lambda units: [tab])
    table = vt.fee_tables(chunks, {"2": f}, {f: []})["2", vt.PER_C][0]
    assert not table["ok"]
    if reason != "missing_pages":
        assert not table["pages"]
        assert "стр." not in vt.fee_md(table, "10.2.1")


def test_old_chapter_rechecked_without_ai(monkeypatch):
    x = split(monkeypatch, [row(), total()])
    table = x["2", vt.PER_C][0]
    volumes = vt.VolumeTables({"2": table["file"]}, fee=x)
    num = "10.2.1"
    md = vt.fee_md(dict(table, fee_review={}), num)
    info = dict(kind="fee", pk="2", period=vt.PER_C, pages=table["pages"], file=table["file"],
                src_table="7.5", num=num, ok=True)
    saved = dict(n="10.2", text=md, vtables=[info])
    again = fees.refresh_saved(saved, volumes)
    assert "◈" not in saved["text"] and "275,87" in again["text"]
    assert not again["vtables"][0]["ok"]
    assert fees.refresh_saved(again, volumes) == again
    assert gen._mark_stats(again["text"])["плата за отходы"] == 1
    assert fees.refresh_saved(dict(again, text=md), volumes) is None
    assert fees.refresh_saved(dict(again, text=again["text"].replace("275,86", "275,80")), volumes) is None
    assert fees.refresh_saved(dict(saved, text=md + "\n| 2 | иное |"), volumes) is None
    both = md + "\n\n" + md.replace("10.2.1", "10.2.2")
    assert fees.refresh_saved(dict(saved, text=both, vtables=[info, info]), volumes) is None
    assert fees.refresh_saved(dict(saved, text=both, vtables=[info, dict(info, num="10.2.2")]), volumes)


def test_copy_before_new_signature(tmp_path, monkeypatch):
    p = tmp_path / "section_gen_partial.json"
    monkeypatch.setattr(gen, "_partial_path", lambda pr: p)
    versions = []
    for path in (p, gen._reserve_path("test")):
        raw = json.dumps(dict(sig="старый", units={"10.2": dict(n="10.2", text=path.name)})).encode()
        path.write_bytes(raw)
        versions.append(raw)
    for _ in range(2):
        gen._backup_fee_pause("test", except_sig="сменился том")
    copies = list(tmp_path.glob("*.before-fees-*.json"))
    assert sorted(x.read_bytes() for x in copies) == sorted(versions)
    copies[0].write_bytes(b"other")
    with pytest.raises(RuntimeError, match="сохранить прежнюю"):
        gen._backup_fee_pause("test", except_sig="сменился том")
    assert copies[0].read_bytes() == b"other"


def test_machine_caption_not_attributed_to_model():
    final = "Таблица 10.2.1 — Плата [Том 6.2.pdf, стр. 108]"
    body = gen.mark_no_refs(final, ai_text="Данные об оплате приведены в таблице.")
    assert "в ответе ИИ" in body and "в подразделе нет" not in body
    assert final in body
