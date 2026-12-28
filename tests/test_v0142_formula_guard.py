"""Безопасность замены формул и границ цитаты в рабочей копии."""
from docx import Document
import pytest

from pmoos.output import answer_changes, docx_writer as writer, issue_register
from pmoos.output.calculation_guard import loss, window_loss
from pmoos.output.docx_compare import compare_docx
from pmoos.output.returned_docx import _draft
from pmoos.pipeline.block1_answers import _require_final_text


PAIR = "(Свх œ Свых)"
BASE = f"M = ({PAIR} + {PAIR}) * Q * N * [100 / (100- g)] *10-6, т/год,"
SHORT = BASE.replace(f"({PAIR} + {PAIR})", PAIR) + " где Свх = 15, Свых = 8."
GOOD = BASE.replace("œ", "−").replace("*", "×").replace("10-6", "10⁻⁶")
OTHER = "М = F * Нсм, т/год,"
INTRO = "Расчёт количества осадка выполнен по формуле:"
BEFORE = INTRO + "\n" + BASE + "\nгде:"
AFTER = "Масса определена по формуле " + GOOD + " где:"


def document(*paragraphs):
    doc = Document()
    for par in paragraphs:
        doc.add_paragraph(par)
    return doc


def card(**kw):
    return dict(dict(number="7", status="accepted", remark="Уточнить массу.",
                     target_volumes=["6.2"], answer="Масса уточнена.", was_verified=True,
                     edit_was=BASE, edit_shall=SHORT, edit_location="Том 6.2, раздел 1."), **kw)


@pytest.mark.parametrize("old,new", [
    (" + ", " * "), (" + ", " - "), ("Q", "q"), ("M", "V"),
    ("100-", "100+"), (" / ", " * "), (" * N", ""), ("10-6", "10 - 6"),
    ("10-6", "10+6"), ("10-6", "10-7"), ("10-6", "10-6 * 2"),
    ("т/год", "кг/год"), ("т/год", "т/сут"), ("т/год", "т/год/км"),
    ("Свх", "Свх₁"), ("Свх œ Свых", "Свых œ Свх"), ("((", "("),
])
def test_formula_change(old, new):
    assert "формул" in loss(BASE, BASE.replace(old, new))


def test_two_occurrences_outside_the_expression_are_not_enough():
    assert BASE.count("Свх") == SHORT.count("Свх")
    assert "две разности" in loss(BASE, SHORT)
    assert loss(BASE + "\n" + BASE, BASE)
    assert loss(BASE + "\n" + OTHER, BASE + "\n" + BASE)
    assert loss(BASE, BASE + " " + SHORT)
    assert loss(OTHER, OTHER + " М = F.")
    assert loss(OTHER, OTHER + " М = 0,005.")


@pytest.mark.parametrize("value", [
    "М = FхНсм", "М = F·Нсм", "М = F × Нсм", "L зд.(РТ1) экв = L экв +10 lg n*t/T -15lg (r/ro)",
    "M = Q * (A - B)", "F = S / T", "M = A * 10", "x = 2 * a",
])
def test_letters(value):
    assert loss(value, "Расчёт приведён выше.")


@pytest.mark.parametrize("new", [BASE.replace("10-6", "10^-6"), GOOD, GOOD.replace("−", "–"),
                                 GOOD.replace(" ", ""), GOOD.replace(" × ", "\n×\t")])
def test_same_expression(new):
    assert not loss(BASE, "Уточнение. " + new + " где приведены обозначения.")


def test_units():
    assert not loss(OTHER, "М = F × Нсм (т/год).")
    assert not loss("Q = 0,6 (м3/час)", "Q = 0,6 м3/час")
    assert not loss("Площадь (S = 17 м2)", "Площадь 17 м²")
    assert not loss("М = F * Нсм (1)", "М = F * Нсм (1а)")
    assert "единиц" in loss("М = F * Нсм.", "М = F * Нсм (т/год).")
    assert loss("Q œ производительность установки, м3/сут", "Q — производительность установки, м3/час")
    assert loss("2 / 4 = 0,5 м3/год", "2 / 4 = 0,5 т/год")
    assert not loss("2 / 4 = 0,5 м3/год", "2 / 4 = 0,50 м³/год")
    assert loss("М = F * Нсм = 30", "М = F * Нсм = 20")


@pytest.mark.parametrize("change", ["swap", "more", "omit", "name"])
def test_wash_limits(change):
    inlet = "Нефтепродукты в смываемой с автомобиля воде œ не более 150 мг/л."
    outlet = "Нефтепродукты в очищенной воде œ не более 20 мг/л."
    text = inlet + "\n" + outlet
    new = {"swap": inlet.replace("150", "20") + "\n" + outlet.replace("20", "150"),
           "more": text + "\n" + outlet.replace("20", "15"), "omit": inlet,
           "name": text.replace("очищенной", "другой")}[change]
    assert "концентрации" in loss(text, new)
    assert "концентрации" in window_loss("150", "20", inlet.split("150")[0], "мг/л.")


def test_window_across_paragraphs():
    left, right = BASE.split(" * N * ")
    assert window_loss("* N *", "*", left, right)
    assert not window_loss("где:", "обозначения", BASE, "Q – производительность")
    assert not window_loss(" * N *", "× N ×", left, right)
    assert window_loss(BASE, "0,12 × 3 = 0,36 т", INTRO, OTHER)


@pytest.mark.parametrize("force", [{}, {"6.2": True}, {"*": True}])
def test_review_and_apply(tmp_path, monkeypatch, force):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    a = card(force_apply=force)
    assert "две разности" in answer_changes.unsafe_replacement(a, "6.2", BASE, SHORT)
    with pytest.raises(ValueError, match="две разности"):
        _require_final_text(a)
    doc = document(BASE)
    plan, ix = writer.plan_corrections(doc, [a], "6.2")
    assert plan[0]["mode"] == "manual" and "две разности" in plan[0]["hint"]
    assert writer._apply_plan(doc, plan, ix, aux_doc=Document())["replace"] == 0
    assert doc.paragraphs[0].text == BASE


def test_return_and_old_signature(tmp_path):
    src, dst = tmp_path / "source.docx", tmp_path / "draft.docx"
    document(BASE).save(src)
    plan = [dict(mode="manual", was=BASE, shall=SHORT, number="7", _target_index=0)]
    with pytest.raises(ValueError, match="две разности"):
        _draft(src, dst, plan)
    assert not dst.exists()
    document(SHORT).save(dst)
    with pytest.raises(ValueError, match="две разности"):
        compare_docx(src, dst, plan)
    row = dict(mode="replace", verified=True, answer_key="key", was=BASE, found=BASE,
               shall=GOOD, written_paragraph=SHORT)
    rows = [(dict(filename="1.docx"), row, dict(reason="", place="абз. 2", kind="auto"))]
    result = issue_register._evidence("6.2", rows, "", "key", False, False)
    assert "две разности" in result["reason"]


@pytest.mark.parametrize("head", ["До расчёта. ", "Q: ", "А.\u00a0", "("])
def test_edges(head):
    tail = " Пояснение после расчёта."
    doc = Document()
    par = doc.add_paragraph()
    par.add_run(head + INTRO + "  ").bold = True
    par.add_run(BASE + "\u00a0где:" + tail).italic = True
    assert "форматирован" in writer._shape_reason(writer._Index(doc), 0, 1, BEFORE)
    span = writer._literal_span(par, BEFORE.replace("œ", "–"))
    assert span and span.before == head and span.after == tail
    writer._splice_text(par, span, AFTER)
    assert par.text == head + AFTER + tail
    assert par.runs[0].bold and par.runs[-1].italic
    assert writer._span_context([head + INTRO, BASE + " где:" + tail], BEFORE) == (head.strip(), tail.strip())


@pytest.mark.parametrize("sep", ["\n", "\t"])
def test_word_objects(sep):
    par = document(INTRO + sep + BASE + " где:").paragraphs[0]
    assert writer._literal_span(par, BEFORE) is None


def test_repeat():
    body = " ".join(BEFORE.split())
    doc = document(body + " " + body.replace(" ", "  "))
    ix = writer._Index(doc)
    assert "повторяется" in writer._shape_reason(ix, 0, 1, BEFORE)


@pytest.mark.parametrize("end", ["0", "0,", "0,8"])
@pytest.mark.parametrize("multi", [False, True])
def test_partial_number(end, multi):
    title = "Количество осадка за период"
    text = "0,006 х 125 = 0,84 т."
    doc = document(title, text) if multi else document(title + " " + text)
    ix = writer._Index(doc)
    quote = title + " " + text.split("0,84")[0] + end
    assert "число" in writer._shape_reason(ix, 0, 1 + multi, quote)


@pytest.mark.parametrize("full,cut", [("0,84", "0,8"), ("4  500", "4"), ("10⁻⁶", "10"),
                                     ("м3/час", "м3"), ("м³", "м"), ("мг/л", "мг")])
def test_unit_and_scale(full, cut):
    prefix = "Предельная концентрация составляет "
    ix = writer._Index(document(prefix + full))
    assert "границы" in writer._shape_reason(ix, 0, 1, prefix + cut)


def test_wrong_boundary_plus_changed_format():
    prefix = "Осадок за период 0,006 х 125 = "
    ix = writer._Index(document(prefix + "0,84 т"))
    for changed in [prefix.replace(",", "."), prefix.replace("х", "×")]:
        assert "границы" in writer._shape_reason(ix, 0, 1, changed + "0,8")
    assert writer._doubled_unit("3500 мг/л мг/л")
    assert not writer._doubled_unit("3500 мг/л для мойки")


def test_two_rates_one_name():
    text = "Q œ производительность установки, м3/сут, по паспорту 0,6 м3/час."
    assert "производительности" in loss(text, text.replace("час", "сут"))
    assert "производительности" in loss(text, text.replace("0,6", "6,0"))
    assert not loss(text, text.replace("м3/час", "м³/ч"))
    assert not loss(text, "Q — производительность установки 0,6 м³/час.")
