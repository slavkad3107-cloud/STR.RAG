"""Запоздавшие результаты поиска и сохранение выбранного места в Word."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from types import SimpleNamespace

from docx import Document
import pytest

from pmoos.output import docx_writer as writer
from pmoos.output.answers_table import volume_parts
from pmoos.pipeline import block1_answers as block
from pmoos.pipeline import volumes


OLD = ("Для 2 контрольных точек представлены результаты оценки одновременной работы "
       "строительной техники при проведении земляных работ на участке проектируемой "
       "автомобильной дороги по данным расчётных листов акустического воздействия.")
NEW = "В ходе испытаний предусмотрены три контрольные точки наблюдения."


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


def row(**kw):
    return {**dict(number="12", status="accepted", remark="Уточнить точки", answer="Ответ",
                   edit_was=OLD, edit_shall=NEW, target_volumes=["6.1"], expert_fields=["edit_was"]), **kw}


@pytest.mark.parametrize("status", ["draft", "rejected", "edited"])
@pytest.mark.parametrize("partial", [True, False])
def test_slow_background_batch_preserves_user_change(status, partial):
    project = "Слияние"
    remarks = [SimpleNamespace(number="12", text="Уточнить точки")]
    block._save(project, {"answers": [row()]})
    started, resume = Event(), Event()

    def background():
        item = block.load_answers(project)["answers"][0]
        initial = {"12": deepcopy(item)}
        started.set()
        assert resume.wait(8)
        return block._save_merged(project, remarks, {"12": item}, {}, "линейный",
                                  partial=partial, initial=initial)

    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(background)
        assert started.wait(8)
        fresh = row(status=status, user_answer="Новый текст специалиста")
        try:
            block._save(project, {"answers": [fresh]})
        finally:
            resume.set()
        assert job.result(10)["answers"] == [fresh]
    assert block.load_answers(project)["answers"] == [fresh]


def test_rejection_before_search_allows_new_answer():
    project = "Повтор"
    first = row(status="rejected")
    block._save(project, {"answers": [first]})
    fresh = row(status="proposed", answer="Новый ответ без согласования")
    result = block._save_merged(project, [SimpleNamespace(number=12, text=first["remark"])],
                                {"12": fresh}, {}, "линейный", partial=False, initial={"12": first})
    assert result["answers"] == [fresh]


def test_background_cannot_reverse_reset():
    project = "Сброс"
    block._save(project, {"answers": [row()]})
    block.reset_answers(project)
    with pytest.raises(ValueError, match="сброшены"):
        block._save_merged(project, [SimpleNamespace(number=12, text=row()["remark"])],
                           {"12": row()}, {}, "линейный", partial=True, initial={"12": row()})
    assert not block.load_answers(project)["answers"]


def make_plan(a, tmp_path, repeat=False, tok="6.1"):
    doc = Document()
    doc.add_paragraph("Том " + tok)
    doc.add_heading("1. Введение", 1)
    doc.add_paragraph(OLD)
    if repeat:
        doc.add_paragraph(OLD)
    path = tmp_path / ("Том " + tok + ".docx")
    target = writer._volume_answers([a], [path], 0, path)
    plan, ix = writer.plan_corrections(doc, target, vol_token=tok)
    return plan[0], doc, ix


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("case", ["number", "duplicate", "empty"])
def test_manual_was_never_changes_another_number_or_ambiguous_place(own, force, case, monkeypatch, tmp_path):
    phrase = dict(number=OLD.replace("2", "9"), duplicate=OLD, empty="")[case]
    manual = {"edit_was": phrase, "edit_was_unverified": OLD, "edit_shall": NEW}
    a = row(force_apply={"6.1": force})
    if own:
        a.update(expert_fields=["volume_edits.6.1.edit_was"], volume_edits={"6.1": manual})
    else:
        a.update(manual)
    monkeypatch.setattr(volumes, "volume_texts", lambda project: {"6.1": OLD})
    volumes.reverify_answers("Сверка", [a])
    assert (a["volume_edits"]["6.1"] if own else a)["edit_was"] == phrase
    change, doc, ix = make_plan(a, tmp_path, repeat=case == "duplicate")
    assert change["mode"] not in ("replace", "insert")
    writer._apply_plan(doc, [change], ix, aux_doc=Document())
    assert doc.paragraphs[2].text == OLD


def test_single_exact_manual_place_still_works(tmp_path):
    change, doc, ix = make_plan(row(), tmp_path)
    assert change["mode"] == "replace"
    writer._apply_plan(doc, [change], ix, aux_doc=Document())
    assert doc.paragraphs[2].text == NEW


def test_cleared_shall_never_brings_back_correction(tmp_path):
    change, _, _ = make_plan(row(edit_shall="", correction=NEW, expert_fields=["edit_shall"]), tmp_path)
    assert not change["shall"] and change["mode"] == "manual"


def test_clearing_own_volume_keeps_other_volume(tmp_path):
    a = row(expert_fields=["volume_edits.6.1.edit_shall"], volume_edits={"6.1": {"edit_shall": ""}},
            target_volumes=["6.1", "6.2"])
    assert volume_parts(a)[0]["volumes"] == ["6.2"]
    first, _, _ = make_plan(a, tmp_path)
    other, _, _ = make_plan(a, tmp_path, tok="6.2")
    assert not first["shall"] and first["mode"] == "manual"
    assert other["shall"] == NEW and other["mode"] == "replace"
