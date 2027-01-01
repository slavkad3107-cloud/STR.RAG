"""Учебный обмен DOCX. Точное совпадение не восстанавливает утраченные символы."""

from pathlib import Path
import json
import runpy

import pytest
from docx import Document

from pmoos.output import docx_writer, word_preview


_api = runpy.run_path(str(Path(__file__).with_name("test_v065_returned_docx.py")))
flow, payload = _api["flow"], _api["doc_bytes"]
_ui = runpy.run_path(str(Path(__file__).with_name("test_v065_return_ui.py")))["run"]
encode = runpy.run_path(str(Path(__file__).with_name("test_v0204_word_preview.py")))["_encoded"]
BROKEN = encode("Данные приведены в таблице")


def prepare(flow, before, after, *, quote=None, other=None):
    doc = Document(flow.initial)
    doc.paragraphs[1].text = before
    if other:
        doc.paragraphs[2].text = other
    doc.save(flow.initial)
    flow.data["output_keys"][flow.initial.name] = docx_writer._file_key(flow.initial)
    row = flow.data["volumes"][0]["rows"][0]
    was, shall = quote or (before, after)
    row.update(was=was, shall=shall)
    flow.report_file.write_text(json.dumps(flow.data), "utf-8")
    return flow.initial.read_bytes()


@pytest.mark.parametrize(
    "old,new,quote",
    [
        (BROKEN, BROKEN + " 5.2", None),
        (BROKEN + " 10 м.", BROKEN + " 12 м.", ("10 м.", "12 м.")),
        ("Колонка 10 м.", BROKEN, None),
        (" ".join(BROKEN), "Таблица 5.2", None),
        (encode("См на км") + " далее", "Таблица 5.2", None),
        ("Высота 10 " + encode("см"), "Высота 10 см", None),
        ("Высота 10 " + " ".join(encode("см")), "Высота 10 см", None),
        ("Высота 10 " + encode("м"), "Высота 10 м", None),
        ("Номер ʋ 31", "Номер № 31", None),
        ("Значение 10ʌ12", "Значение 10/12", None),
        ("Высота 10 �м", "Высота 10 см", None),
        ("Высота 10 см", "Высота 10 �м", None),
    ],
)
def test_protect_both_sides_of_return_and_target(flow, old, new, quote):
    data = prepare(flow, old, new, quote=quote)
    hit = next(x for x in flow.call("search", query="")["hits"] if x["index"] == 1)
    if old not in ("Колонка 10 м.", "Высота 10 см"):
        assert hit.get("read_only") and hit["text"] == old
    with pytest.raises(ValueError, match="кодировк"):
        flow.call("target", index=1, before=old, after=new)
    with pytest.raises(ValueError, match="Абзац 2.*кодировк"):
        flow.upload(flow.change(new))
    assert not flow.report()["volumes"][0]["returned"]["name"]
    assert flow.initial.read_bytes() == data


@pytest.mark.parametrize(
    "line",
    [
        "Транскрипция [ɡɐɫ] приведена в таблице 5.2.",
        "Произношение /ɡɐɫ/ по данным таблицы 5.2.",
        "Обозначение буквы ɐ в таблице 5.2.",
        "Параметр ɦ, см. таблицу 5.2.",
        "Расстояние 10 м, см. таблицу 5.2.",
        "Таблица 5.2.",
    ],
)
def test_clean_target_next_to_damaged_text_stays_editable(flow, line):
    new = line.replace("5.2", "5.3")
    original = prepare(flow, line, new, other=BROKEN)
    (hit,) = flow.call("search", query="5.2")["hits"]
    assert not hit.get("read_only") and "примерное чтение" in hit["context_note"]
    flow.call("target", index=hit["index"], before=line, after=new)
    dst = Path(flow.call("draft")["path"])
    doc = Document(dst)
    assert doc.paragraphs[1].text == new and doc.paragraphs[2].text == BROKEN
    assert flow.upload(dst.read_bytes())["returned"]["matches"] == 1
    flow.call("accept", comment="Сверено с исходником")
    assert flow.report()["volumes"][0]["returned"]["accepted"] == 1
    assert flow.initial.read_bytes() == original


def test_rejected_unrelated_damage_does_not_replace_valid_return(flow):
    prepare(flow, "Колонка 10 м.", "Колонка 12 м.", other=BROKEN)
    checked = flow.upload(flow.change())
    flow.call("accept", comment="Первая версия проверена")
    doc = Document(flow.initial)
    doc.paragraphs[1].text = "Колонка 12 м."
    doc.paragraphs[2].text = "Подмена цифр в соседнем абзаце 5.2."
    with pytest.raises(ValueError, match="Абзац 3.*кодировк"):
        flow.upload(payload(doc))
    status = flow.report()["volumes"][0]["returned"]
    assert status["sha256"] == checked["returned"]["sha256"] and status["accepted"] == 1


@pytest.mark.parametrize("accepted", [False, True])
def test_legacy_saved_result_does_not_authorize_acceptance(flow, monkeypatch, accepted):
    new = BROKEN + " 5.2"
    prepare(flow, BROKEN, new)
    # Состояние из версии без проверки кодировки при обратной загрузке.
    with monkeypatch.context() as m:
        m.setattr(word_preview, "preview", lambda text: None)
        flow.call("target", index=1, before=BROKEN, after=new)
        flow.upload(flow.change(new))
        if accepted:
            flow.call("accept", comment="Прежняя отметка")
    status = flow.report()["volumes"][0]
    assert status["returned"]["accepted"] == status["returned"]["matches"] == 0
    assert status["rows"][0]["target"]["read_only"]
    assert "кодировк" in status["rows"][0]["comparison"]["reason"]
    if not accepted:
        with pytest.raises(ValueError, match="кодировк"):
            flow.call("accept", comment="Нельзя одобрить")
    flow.call("clear")
    assert "target" not in flow.report()["volumes"][0]["rows"][0]


def test_legacy_readonly_target_has_clear_action_but_no_save(tmp_path):
    result = _ui(
        tmp_path,
        """
    chooseReturnTarget=targetDialog;
    const rep=report();
    rep.volumes[1].rows[0].target={...target,read_only:"Сверьте кодировку"};
    _replies.corr_return=()=>({hits:[],next:0});
    show(rep); inspectChange(1,0); field("returnTarget").onclick(); await tick();
    out.disabled=field("targetSave").disabled&&field("targetAfter").disabled;
    out.clear=!field("targetClear").hidden&&!field("targetClear").disabled;
    out.label=field("targetPlace").textContent;
    """,
    )
    assert result["disabled"] and result["clear"] and "только чтение" in result["label"]
