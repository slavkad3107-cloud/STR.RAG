"""Предпросмотр и реальная запись должны одинаково отводить повреждённое место."""

from pathlib import Path
import runpy

import pytest

from pmoos.output import docx_writer as writer, word_preview


examples = runpy.run_path(str(Path(__file__).with_name("test_v0202_paragraphs.py")))
volume, answer, record = (examples[name] for name in ("volume", "answer", "record"))
old, new = examples["OLD"], examples["NEW"]


def damaged(text):
    return "".join(chr(ord(c) - 0x1D6) if "А" <= c <= "я" else c for c in text)


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("kind", ["source", "suffix", "before", "after", "where", "valid", "other"])
def test_word_does_not_replace_a_decoded_guess(tmp_path, monkeypatch, kind, force):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = volume()
    if kind == "source":
        target.text = damaged(old)
    if kind == "suffix":
        target.text = old + " Высота 10 ɦ."
    if kind == "other":
        doc.add_paragraph(damaged("Соседняя строка."))
    original = target.text
    data = answer(damaged(old) if kind == "before" else old, damaged(new) if kind == "after" else new)
    if kind == "where":
        data["edit_location"] = damaged(data["edit_location"])
    if force:
        data["force_apply"] = {"6.2": True}
    row, paragraphs = record(tmp_path, doc, data)
    if kind in {"valid", "other"}:
        assert row["mode"] == "replace" and new in paragraphs and old not in paragraphs
        if kind == "other":
            assert damaged("Соседняя строка.") in paragraphs
    else:
        assert row["mode"] == "manual" and not row.get("forced")
        assert "кодировк" in row["hint"] and original in paragraphs and new not in paragraphs
        if force:
            assert row["force_failed"]


@pytest.mark.parametrize("mode", ["insert", "replace"])
def test_final_check_rejects_bad_site_or_repeat(mode):
    doc, paragraph = volume()
    doc.add_paragraph(damaged(old))
    ix = writer._Index(doc)
    first, last = ix.text.index(old), ix.text.index(damaged(old))
    entry = dict(mode=mode, idx=last if mode == "insert" else first, k=1, force=True)
    if mode == "replace":
        entry.update(extra=[dict(idx=last, k=1)])
    writer._check_word_site(entry, ix)
    assert entry["mode"] == "manual" and entry["force_failed"]
    assert entry["candidate_blocked"] == word_preview.READ_ONLY


def test_final_check_rejects_bad_new_text_even_with_valid_position():
    doc, _ = volume()
    ix = writer._Index(doc)
    entry = dict(mode="replace", idx=ix.text.index(old), k=1, shall=damaged(new))
    writer._check_word_site(entry, ix)
    assert entry["mode"] == "manual" and "кодировк" in entry["hint"]


def test_transcription_is_not_decoded_into_cyrillic(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, _ = volume()
    replacement = new + " Транскрипция [ɡɐɫ]."
    row, paragraphs = record(tmp_path, doc, answer(old, replacement))
    assert row["mode"] == "replace"
    assert replacement in paragraphs
