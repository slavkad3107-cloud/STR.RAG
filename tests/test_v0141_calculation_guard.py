"""Числовая подстановка должна дойти до проверенного Word, включая ручные цели."""
from docx import Document
import pytest

from pmoos.output import answer_changes, docx_writer as writer, issue_register, word_targets
from pmoos.output.calculation_guard import loss, window_loss
from pmoos.output.docx_compare import compare_docx
from pmoos.output.returned_docx import _draft
from pmoos.pipeline.block1_answers import _require_final_text


TITLE = "Масса за расчётный период (125 дней, 1 установка мойки колёс)"
EXPR = "0,006 х 125 = 0,85 т"
OLD = f"{TITLE}. {EXPR}."
SHORT = f"{TITLE}. Принята масса 0,85 т."
NEW = f"{TITLE}. По расчёту 0,006 × 125 = 0,75 т."


def card(**kw):
    return dict(dict(number="7", status="accepted", remark="Уточнить массу.",
                     target_volumes=["6.2"], answer="Масса уточнена.", was_verified=True,
                     edit_was=OLD, edit_shall=SHORT, edit_location="Том 6.2, раздел 1."), **kw)


def document(*paragraphs):
    doc = Document()
    for par in paragraphs:
        doc.add_paragraph(par)
    return doc


@pytest.mark.parametrize("op", ["x", "Х", "х", "X", "×", "·", "∙", "*", "⋅"])
def test_products(op):
    expr = f"0.00600\u202f{op}\n125\u00a0= 0,85 т"
    assert "сохранить расчёт" in loss(expr, SHORT)
    assert not loss(expr, NEW)
    assert not loss(expr, "125×0,006=0,75 т")


@pytest.mark.parametrize("after", [
    "0,006 и 125, получено 0,85 т.", "1,7 × 0,5 = 0,85 т", "0,006 × 125",
    "0,006 × 12 = 0,85 т", "0,006 × 125 = ___ т", "0,006 × 125 × 2 = 1,5 т",
    "0,006 + 125 = 0,85 т", "0,006 × 125 = 0,85 т".replace("0,006", "-0,006"),
])
def test_numbers_and_different_products_are_not_enough(after):
    assert "0,006 х 125 = 0,85" in loss(OLD, TITLE + ". " + after)


def test_multiple_formulas():
    assert loss(EXPR + "\n" + EXPR, NEW)
    assert loss(EXPR + "; 130 × 2 = 260", NEW)
    assert not loss("5 * 6 * 7 = 210", "7 х 5 x 6 = 210")
    assert not loss("15 х 20 мм. Ширина = 20 мм.", "Размер 15×20 мм.")
    assert not loss("Толщина = 5 мм.", "Толщина 5 мм.")


@pytest.mark.parametrize("factor", ["− 0,006 х 125", "−(0,006 х 125)", "3 × (0,006 х 125)"])
def test_sign_or_extra_operand(factor):
    new = OLD.replace("0,006 х 125", factor)
    assert loss(OLD, new) and loss(new, OLD)


def test_condition_belongs_to_own_product():
    assert loss(OLD, NEW.replace("1 установка", "−1 установка"))
    assert loss(OLD, NEW.replace("1 установка", "2 установки") + " На другом объекте 1 установка.")
    assert loss(OLD + OLD.replace("125", "180"),
                NEW.replace("125 дней", "180 дней") + NEW.replace("× 125", "× 180"))
    assert not loss(OLD, NEW.replace("0,006 × 125 = 0,75", "0,75 = 0,006 × 125"))


def test_supported_daily_rate():
    update = OLD.replace("0,006", "0,007").replace("0,85", "0,875")
    assert loss(OLD, update)
    assert loss(OLD, update, ["0,007 × 125 = 0,85 т"])
    assert loss(OLD, update, ["0,007 ×", "125 = 0,875 т"])
    assert not loss(OLD, update, ["Справка. 0.007 × 125 = 0.875 т."])
    unrelated = "0,5 × 1,75 = 0,875 т"
    assert loss(OLD, TITLE + unrelated, [unrelated])
    assert loss(OLD + update, update, [update])
    no_file = dict(snippet=update, loc="л. 4")
    other_period = OLD.replace("х 125", "х 210")
    assert loss(OLD, other_period, [other_period])
    assert answer_changes.issues(card(edit_shall=update, sources=[dict(no_file, file="ООС_том 6.3.pdf")]))
    assert not answer_changes.issues(card(edit_shall=update, sources=[dict(no_file, file="ООС_том 6.2.pdf")]))
    assert answer_changes.issues(card(edit_shall=update, sources=[no_file]))
    assert not answer_changes.issues(card(edit_shall=update, sources=[dict(no_file, file="Том.docx")]))


@pytest.mark.parametrize("removed", ["1 установка", "125 дней"])
def test_conditions(removed):
    assert removed in loss(OLD, NEW.replace(removed, ""))
    assert not loss(OLD, NEW.replace("1 установка", "одной установки").replace("дней", "суток"))


@pytest.mark.parametrize("expr", ["(0,006 х 125) = 0,75 т", "0,006 т/сут × 125 сут. = 0,75 т"])
def test_annotated(expr):
    new = "За 125 рабочих дней,1 установка. " + expr
    assert not loss(OLD, new)
    assert loss(new, SHORT)
    assert "1 установка" in loss(OLD, NEW.replace("1 установка", "0,1 установка"))


def test_neighbors():
    assert window_loss("0,006 ×", "Итого", "", "125 = 0,85 т")
    assert window_loss("125 = 0,85 т", "результат", "0,006 ×", "")
    assert not window_loss("125 дней", "200 дней", "", EXPR)
    assert "1 установка" in window_loss(TITLE + ":", "За 125 дней", "", EXPR)
    assert "125 дней" in window_loss(TITLE + ":", TITLE.replace("125", "135"), "", EXPR)
    assert not window_loss(TITLE + ":", TITLE + " уточнённая:", "", EXPR)


def test_reverse_and_broken_decimal():
    msg = loss("Масса 0,40=16*0,02\n5", "Итого 0,4")
    assert "0,40=16*0,02 ↵ 5" in msg and "перенос цифр" in msg
    assert "16*0,02 =" not in msg
    assert not loss("1 = " + "1 * " * 8000, "значение")
    assert not loss("Таблица = нет. " + "1 * " * 8000, "значение")


@pytest.mark.parametrize("unit", ["м3", "м³", "м¹"])
def test_pair_with_volume(unit):
    a = EXPR + f" (0,50 {unit})"
    b = "0,006 × 125 ≈ 0,75 т (0,44 м³)"
    assert not loss(a, b)
    assert "единицу массы" in loss(a, "0,006 × 125 = 0,75")
    assert "объём" in loss(a, EXPR)
    assert "сохранить расчёт" in loss(b, "Объём уточнён.")
    assert not loss(OLD, NEW + " Пересмотр +1 день подтверждён.")


@pytest.mark.parametrize("operation", ["/", "÷"])
def test_volume_and_mass(operation):
    volume = "V = 24,50 / 0,625 = 39,2 м³"
    assert not loss(volume, f"24.5{operation}0.625=39,20")
    assert loss(volume, "0,625 / 24,50 = 39,2 м³")
    assert loss(volume, "24,50 × 0,625 = 39,2 м³")
    assert loss(EXPR + "\n" + volume, EXPR)
    assert loss("100/250 = 0,40", "Итого 0,40")
    assert loss("3 / 5 × 7 = 4,2", "3 × 5 / 7 = 4,2")


@pytest.mark.parametrize("working", [True, False])
def test_draft_and_confirmation(working):
    a = card(force_apply={"6.2": True})
    assert "том 6.2" in next(v for v in answer_changes.issues(a) if "сохранить расчёт" in v)
    with pytest.raises(ValueError, match="сохранить расчёт"):
        _require_final_text(a, working=working)
    _require_final_text(card(edit_shall=NEW), working=working)


def test_own_volume():
    own = {"6.1": dict(edit_was=OLD, edit_shall=SHORT)}
    a = card(target_volumes=["6.1", "6.2"], volume_edits=own, edit_shall=NEW)
    warnings = [s for s in answer_changes.issues(a) if "сохранить расчёт" in s]
    assert len(warnings) == 1 and "том 6.1" in warnings[0]
    assert not answer_changes.unsafe_replacement(a, "6.2", OLD, NEW)


def test_road_task_remains_first_without_losing_formula_warning():
    from pmoos.output.answer_pending import pending_reason
    a = card(answer="Протяжённость дороги уточнена и составляет 2,7 км.")
    messages = answer_changes.issues(a)
    assert "длина" in messages[0] and "2,7 км" in messages[0]
    assert pending_reason(a) == messages[0]
    assert any("сохранить расчёт" in v for v in messages[1:])
    note = answer_changes.unsafe_replacement(a, "6.2", OLD, SHORT)
    assert note.startswith(messages[0]) and "Также нужно сохранить расчёт" in note


@pytest.mark.parametrize("force", [{}, {"6.2": True}, {"*": True}])
def test_plan_and_old_flags(tmp_path, monkeypatch, force):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc = document(OLD)
    plan, ix = writer.plan_corrections(doc, [card(force_apply=force)], "6.2")
    assert plan[0]["mode"] == "manual" and "сохранить расчёт" in plan[0]["hint"]
    assert writer._apply_plan(doc, plan, ix, aux_doc=Document())["replace"] == 0
    assert doc.paragraphs[0].text == OLD


def test_extra_window_and_checked_fragment():
    doc = document(TITLE, OLD)
    ix = writer._Index(doc)
    entry = dict(is_table=False, idx=0, k=1, mode="replace", force=True, was=TITLE,
                 shall="Уточнённая масса за расчётный период (125 дней, 1 установка мойки колёс)",
                 extra=[dict(idx=1, k=1)])
    windows = writer._prepare_replacement(ix, entry)
    assert len(windows) == 2 and EXPR in windows[1][3][2]
    entry.update(was=OLD, shall=SHORT, idx=1, extra=[])
    assert writer._prepare_replacement(ix, entry) == []
    assert entry["mode"] == "manual" and entry["force_failed"]


@pytest.mark.parametrize("before,after", [(OLD, SHORT), (EXPR, "Итого 0,85 т")])
def test_existing_target_cannot_write_or_return(tmp_path, before, after):
    src, dst = tmp_path / "source.docx", tmp_path / "draft.docx"
    document(before).save(src)
    plan = [dict(mode="manual", was=before, shall=after, number="7", _target_index=0)]
    with pytest.raises(ValueError, match="сохранить расчёт"):
        _draft(src, dst, plan)
    assert not dst.exists()
    document(after).save(dst)
    with pytest.raises(ValueError, match="сохранить расчёт"):
        compare_docx(src, dst, plan)


def test_old_manual_confirmation():
    fragments = [dict(index=1, place="абз. 2", before="0,006 ×", after="Масса"),
                 dict(index=2, place="абз. 3", before="125 = 0,85 т", after="0,85 т")]
    issues = word_targets.content_issues(card(), dict(token="6.2", fragments=fragments))
    assert any("сохранить расчёт" in issue for issue in issues)


@pytest.mark.parametrize("was,found,after,written,allowed", [
    (OLD, "", SHORT, "", False), (TITLE, OLD, "Масса", "", False),
    (TITLE, OLD, TITLE + " уточнённая", NEW, True), (OLD, "", NEW, NEW, True),
])
def test_old_automatic_confirmation(was, found, after, written, allowed):
    row = dict(mode="replace", verified=True, answer_key="key", was=was, found=found, shall=after,
               written_paragraph=written)
    rows = [(dict(filename="1.docx"), row, dict(reason="", place="абз. 2", kind="auto"))]
    result = issue_register._evidence("6.2", rows, "", "key", False, False)
    assert (result["kind"] == "auto") == allowed
    assert ("сохранить расчёт" in result["reason"]) != allowed
