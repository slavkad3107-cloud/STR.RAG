"""Проверка текстов, согласования и реального DOCX без сети и исходников заказчика."""
from copy import deepcopy
import json

from docx import Document
import pytest

from pmoos.output import answer_changes, text_signs, docx_writer, section_draft
from pmoos.pipeline import volumes, block1_answers
from test_v074_reask_ui import _run


DIRTY = ["Aœ12", "12œm", "œœ", "город œ граница", "вариант Œ 3", "12œ15 м", "словоœ", "œисходный", "A \ufffd B",
         "ρ=\uf072", "х\uf043", "\ue000", "\uf8ff", "\U000f0000", "\U0010fffd"]
CLEAN = ["cœur", "œuvre", "Œdipe", "vœux", "Éœ", "±0,1", "А — Б", "12–15", "−3,5", "ρ", "Xᵢ", "😀",
         "\ud7ff", "\uf900", "\U000effff", "\U000ffffe", "🧱", "U+F043"]
OK = "Параметр приведён в приложении."
OLD = "Старая подпись соответствующего участка."
NEW = "Пересмотренная подпись соответствующего участка."


@pytest.mark.parametrize("text", DIRTY)
@pytest.mark.parametrize("key", ["edit_shall", "answer", "user_answer", "correction", "edit_location"])
def test_decision_and_approved_legacy_text(text, key):
    a = dict(number="5", answer=OK, edit_was=OLD, edit_shall=NEW, target_volumes=["4.1"],
             status="accepted", force_apply={"*": True}, expert_fields=["answer", "edit_shall"])
    a[key] = text
    original = deepcopy(a)
    hit, = text_signs.findings(a)
    assert hit["field"] == ("answer" if key == "user_answer" else key)
    assert hit["reason"] in answer_changes.issues(a)
    assert hit["reason"] in answer_changes.issues(a, working=True)
    # Ответ из единственного нечитаемого знака уже отклоняется как пустой.
    empty = key in ("answer", "user_answer") and len(text) == 1
    with pytest.raises(ValueError, match="подготовить ответ" if empty else "сверить знак"):
        block1_answers._require_final_text(a)
    assert "сверить знак" in answer_changes.unsafe_replacement(a, "4.1", OLD, a["edit_shall"])
    assert a == original


@pytest.mark.parametrize("text", CLEAN)
def test_preserve_math_and_latin(text):
    assert not text_signs.findings({"answer": text, "edit_shall": text})
    assert not text_signs.replacement_reason({}, "4.1", text)


def test_use_actual_value_after_resolution():
    a = dict(answer="исходный œ текст", user_answer=OK, edit_was="А œ Б", edit_shall="ошибка œ",
             sources=[dict(snippet="\uf072")], target_volumes=["4.1", "4.2"],
             volume_edits={"4.1": dict(edit_shall=NEW), "4.3": dict(edit_shall="œ")},
             expert_fields=["volume_edits.4.2.edit_shall"])
    assert not text_signs.findings(a)
    assert not text_signs.replacement_reason(a, "4.1", NEW)
    assert "U+F072" in text_signs.replacement_reason(a, "4.1", NEW + "\uf072")
    a["expert_fields"] = []
    assert [h["volume"] for h in text_signs.findings(a)] == [""]
    a["volume_edits"]["4.1"]["edit_shall"] = "два œ знака œ"
    assert [h["volume"] for h in text_signs.findings(a)] == ["", "4.1"]
    assert not text_signs.findings(dict(a, no_change=True))
    assert text_signs.findings(dict(a, no_change=True, user_answer="ответ œ"))


@pytest.mark.parametrize("volume", ["", "4.1"])
@pytest.mark.parametrize("fixed", ["А -- Б, 7 −\u200b 8", "А — Б, 7 – 8", "А-Б, 7–8", "А Б, 78", "А + Б, 7 ± 8", "А œ Б, 7 − 8"])
def test_symbol_only_is_not_a_full_review(volume, fixed):
    key = volumes.ve_field(volume, "edit_shall") if volume else "edit_shall"
    edit = {"edit_shall": fixed}
    a = dict(expert_fields=[key], ai_shall={key: "А œ Б, 7 \uf043 8"})
    a.update(dict(target_volumes=[volume], volume_edits={volume: edit}) if volume else edit)
    assert volumes._expert_field(a, key)
    assert not volumes.reviewed_field(a, key)
    assert not volumes.expert_shall(a)
    assert not docx_writer.filled_reviewed(dict(a, _filled_field=key), volume)
    assert volumes.expert_shall(dict(a, ai_shall={}))
    if volume:
        edit["edit_shall"] = NEW
    else:
        a.update(edit_shall=NEW)
    assert volumes.expert_shall(a)


def test_substitution_must_not_erase_a_claim_check():
    a = dict(edit_shall="Участок А — Б. Длина составила 4 км.", expert_fields=["edit_shall"],
             ai_shall={"edit_shall": "Участок А œ Б. Длина составила 4 км."})
    assert "4 км" in block1_answers._changed_text(a)
    assert not text_signs.findings(a)
    assert not volumes.reviewed_field(a, "answer")


@pytest.mark.parametrize("top", ["", "Устаревший текст œ", "первое описание"])
@pytest.mark.parametrize("location", ["", "Охрана атмосферного воздуха"])
def test_section_uses_effective_edits(tmp_path, monkeypatch, top, location):
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    project = "Сверка"
    register_project(project)
    a = dict(number="5", answer=OK, status="edited", target_volumes=["4.1", "4.2"], edit_shall=top,
             volume_edits={"4.1": dict(edit_shall=NEW, edit_location=location),
                           "4.2": dict(edit_shall="Правка второго тома.")})
    blocked = dict(number="8", answer=OK, status="accepted", edit_shall="испорчено œ здесь")
    path = project_paths(project)["answers"]
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(dict(answers=[a, blocked]), ensure_ascii=False)
    path.write_text(data, encoding="utf-8")
    doc = Document(section_draft.build_section_draft(project))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert text.count("[том 4.1] " + NEW) == text.count("[том 4.2] Правка второго тома.") == 1
    assert not top or top not in text
    assert "№8" in text and "сверить знак" in text and "испорчено" not in text
    assert path.read_text("utf-8") == data


@pytest.mark.parametrize("delay", [False, True])
def test_formula_loss_stays_first_when_sign_is_unresolved(delay):
    pair = "(Свх œ Свых)"
    was = f"M = ({pair} + {pair}) * Q * N * [100 / (100- g)] *10-6, т/год,"
    shall = was.replace(f"({pair} + {pair})", pair)
    why = answer_changes.unsafe_replacement({}, "4.1", was, shall, defer_formula=delay)
    assert 0 <= why.index("две разности") < why.index("сверить знак")


def test_location_by_volume():
    a = dict(answer=OK, edit_location="старое œ место", target_volumes=["4.1", "4.2"],
             volume_edits={"4.1": dict(edit_location="место œ фрагмент", edit_shall=NEW),
                           "4.2": dict(edit_shall=NEW, edit_location="раздел 2")})
    hit, = text_signs.findings(a)
    assert hit["volume"] == "4.1" and hit["field"] == "edit_location"
    del a["volume_edits"]["4.2"]["edit_location"]
    assert {h["volume"] for h in text_signs.findings(a)} == {"4.1", ""}


def test_browser_and_server_use_same_boundaries(tmp_path):
    _run(tmp_path, "const bad=" + json.dumps(DIRTY) + ",good=" + json.dumps(CLEAN) + ";" + r"""
for(const text of bad)assert.equal(textSignHits(text).length,text==="œœ"?2:1,text);
for(const text of good)assert.equal(textSignHits(text).length,0,text);
assert.deepEqual(textSignHits("🙂 œ œ").map(m=>m.index), [3,5]);
const hit={label:"Стало <табы>",volume:"4.1",field:"edit_shall"};
const a={text_checks:[hit],edit_shall:"верх",volume_edits:{"4.1":{edit_shall:"низ œ"}}};
assert.equal(textSignField(a,hit),"низ œ");
assert.ok(!textSignPanel(a).includes("<табы>"));
assert.equal(textSignPanel({...a,status:"rejected"}),"");
""")
