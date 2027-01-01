"""Чтение повреждённого текста в Word без подмены оригинала и без автоправки."""

import zipfile

from docx import Document
from docx.shared import Pt
import pytest

from pmoos.output import returned_docx as rd


def _encoded(text):
    return "".join(chr(ord(c) - 0x1D6) if "А" <= c <= "я" else c for c in text)


def _inputs():
    volume = dict(volume="Справка.docx", rows=[dict(number="42", remark="Уточнить фразу", mode="manual")])
    body = dict(number="42", row_index=0, action="search", query="переход")
    return volume, body


@pytest.mark.parametrize("table", [True, False])
def test_decode_only_for_reading_and_reject_direct_assignment(tmp_path, table):
    vol, req = _inputs()
    source = tmp_path / vol["volume"]
    doc = Document()
    doc.add_paragraph(_encoded("Образец"))
    p = doc.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0] if table else doc.add_paragraph()
    p.add_run(_encoded("Пере")).bold = True
    p.add_run(_encoded("ход к фрагменту в таблице"))
    doc.add_paragraph(_encoded("Продолжение"))
    doc.save(source)
    raw = source.read_bytes()
    target = tmp_path / "draft.docx"
    response = rd._choose(None, req, vol, None, None, source)
    assert len(response["hits"]) == 1
    item = response["hits"][0]
    assert item["read_only"] and item["text"] == p.text
    assert item["preview"] == "Переход к фрагменту в таблице"
    assert item["prev"] == "Образец" and item["next"] == "Продолжение"
    assert ("ячейка 1" in item["place"]) == table
    site = dict(index=item["index"], before=p.text, after="Изменённый текст", place=item["place"])
    with pytest.raises(ValueError, match="кодировк"):
        rd._choose(None, dict(req, **site, action="target"), vol, {"targets": {}}, None, source)
    with pytest.raises(ValueError, match="абзац изменился"):
        rd._choose(
            None,
            dict(req, index=site["index"], before=item["preview"], after="Новая строка", action="target"),
            vol,
            {"targets": {}},
            None,
            source,
        )
    vol["rows"][0]["target"] = site
    with pytest.raises(ValueError, match="кодировк"):
        rd._draft(source, target, rd._plan(vol))
    assert not target.exists() and source.read_bytes() == raw


def test_search_split_word_but_never_insert_missing_number_or_join_digits():
    blocks = [("Абзац 1", _encoded("Полу чены сведения, в таблице 5 7")), ("Абзац 2", "Полу чены сведения")]
    assert len(rd._search(blocks, {"query": "получены сведения"})["hits"]) == 1
    assert not rd._search(blocks, {"query": "57"})["hits"]
    missing = rd._search(blocks, {"query": "таблице 5.7"})
    assert not missing["hits"] and "без цифр" in missing["search_note"]
    assert "search_note" not in rd._search([("Абзац 1", "Обычный текст")], {"query": "57"})
    hit = rd._search(blocks, {"query": "в таблице"})["hits"][0]
    assert hit["preview"].endswith("5 7")
    assert rd._search(blocks, {"query": _encoded("Получены")})["hits"] == []


def test_read_only_pagination_preserves_indices_and_clean_text():
    blocks = [(str(i), _encoded("Подпись")) for i in range(25)]
    blocks.extend([("чистый", "Подпись ɐ"), ("ещё", _encoded("Подпись"))])
    first = rd._search(blocks, {"query": "подпись"})
    assert len(first["hits"]) == first["next"] == 25
    second = rd._search(blocks, {"query": "подпись", "start": first["next"]})
    clean, damaged = second["hits"]
    assert clean["index"] == 25 and "preview" not in clean and "read_only" not in clean
    assert damaged["index"] == 26 and damaged["read_only"] and not second["next"]


def test_intact_reference_preserves_original_styles_and_other_parts(tmp_path):
    vol, req = _inputs()
    file = tmp_path / vol["volume"]
    dst = tmp_path / "Работа.docx"
    doc = Document()
    doc.add_paragraph(_encoded("Повреждено в ином абзаце"))
    p = doc.add_paragraph()
    p.add_run("Переход ").bold = True
    r = p.add_run("в таблице 7.8-7.6.")
    r.italic = True
    r.font.size = Pt(11)
    doc.save(file)
    raw = file.read_bytes()
    item = rd._choose(None, req, vol, None, None, file)["hits"][0]
    assert not item.get("read_only") and item["index"] == 1
    vol["rows"][0]["target"] = dict(
        index=1, place=item["place"], before=item["text"], after="Переход в таблицах 7.8–7.9."
    )
    rd._draft(file, dst, rd._plan(vol))
    edited = Document(dst)
    assert edited.paragraphs[0].text == doc.paragraphs[0].text
    a, b = edited.paragraphs[1].runs
    assert a.bold and a.text == "Переход "
    assert b.italic and b.font.size == Pt(11) and b.text == "в таблицах 7.8–7.9."
    assert file.read_bytes() == raw
    with zipfile.ZipFile(file) as s, zipfile.ZipFile(dst) as d:
        assert s.namelist() == d.namelist()
        assert [p for p in s.namelist() if s.read(p) != d.read(p)] == ["word/document.xml"]


def test_target_dialog_renders_warning_and_escapes_preview(tmp_path):
    from pathlib import Path
    import runpy

    run = runpy.run_path(str(Path(__file__).with_name("test_v065_return_ui.py")))["run"]
    result = run(
        tmp_path,
        """
    chooseReturnTarget=targetDialog;
    const rep=report();
    delete rep.volumes[1].rows[0].target;
    _replies.corr_return=()=>({hits:[{index:5,place:"Ячейка 2",text:"<исходник>",
      preview:"Ветка <img src=x>",read_only:"Сверьте <оригинал>",prev:"Начало",next:"Конец"}],next:0});
    show(rep); inspectChange(1,0); field("returnTarget").onclick(); await tick();
    const item=field("targetMatches").children[0];
    out.disabled=field("targetSave").disabled&&field("targetAfter").disabled;
    out.readonly=!!item&&!item.onclick;
    out.text=item.innerHTML;
    """,
    )
    assert result["disabled"] and result["readonly"]
    assert "Ячейка 2 · только чтение" in result["text"]
    assert "Ветка &lt;img src=x&gt;" in result["text"] and "<img" not in result["text"]
    assert "&lt;исходник&gt;" in result["text"] and "&lt;оригинал&gt;" in result["text"]
