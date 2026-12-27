"""Предложение по нумерации на других номерах и разметке Word."""
import json
from pathlib import Path
import runpy

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor

from pmoos.output import docx_compare as dc, returned_docx as rd, table_reference as ref

REMARK = ("Уточнить одновременную работу строительной техники и нумерацию таблиц. "
          "Том 6.1, п.7.2.4 (лист 14; табл.7.9, табл.7.10).")
FILE = "Работы_том 6.1.docx"
OLD = "ны в таблице 7.9-7.5."
NEW = "ны в таблицах 7.9–7.10."
BASE = "Результаты расчётов уровня шума одновременной работы при выполнении "
LINES = ["стр. 1", "ПР-7", "Лист", "14", "7.2.4. Воздействие шума",
         "12) Одновременная работа техники. Результаты вычислений представле-", OLD,
         "Таблица 7.9.", BASE + "земляных работ", "Экскаватор", "стр. 2",
         "Таблица 7.10.", BASE + "работ по благо-", "устройству", "Машины",
         "Допустимые уровни звука представлены в таблице 7.11.", "Таблица 7.11.", "Допустимые уровни звука"]


def hint(texts=LINES, remark=REMARK, name=FILE):
    blocks = [dc._Block(f"Абзац {i+1}", t) for i, t in enumerate(texts)]
    return ref.suggest(blocks, ref.requested(remark, name), remark)


@pytest.mark.parametrize("dash", ["-", "—", "–", "−", " - ", " ‑ "])
def test_uses_ordered_captions_and_preserves_surrounding_text(dash):
    lines = LINES.copy()
    lines[6] = OLD.replace("-", dash) + "  "
    h = hint(lines)
    assert h["after"] == NEW + "  " and h["index"] == 6 and h["sheet"] == 14 and h["page"] == 1
    assert h["captions"][-1]["title"].endswith("благоустройству")
    assert h["captions"][-1]["page"] == 2 and h["following"]["number"] == "7.11"


@pytest.mark.parametrize("old,new", [
    ("Том 6.1", "Том 6.2"), ("Том 6.1", "Том 6.1 и 6.2"),
    ("Том 6.1", "По данным тома 6.1"), ("Том 6.1", "См. том 6.1"),
    ("Том 6.1", "Том 6.1Б"), ("Том 6.1", "Том 6.1 не править"),
    ("Том 6.1", "Том 6.1 оставить без изменений"), ("Том 6.1", "Тома 6.1/6.2"),
    ("лист 14", "л. 120"), ("лист 14", "листы 9 и 11"), ("лист 14", "лист 14-16"),
    ("п.7.2.4", "п.7.2.8"), ("п.7.2.4", "раздел 9, п.7.2.4"), ("п.7.2.4", "п.8.2.4"),
    ("табл.7.10", "табл.7.11"), ("табл.7.10", "табл.7.10 ГОСТ 1234"),
    ("табл.7.10", "табл.7.10 приложения Б"), ("табл.7.9", "7.8, табл.7.9"),
    ("табл.7.10", "табл.7.10, 7.11"), ("табл.7.10", "табл.7.9"),
    ("нумерацию", "значения"), ("нумерацию таблиц", "нумерацию таблиц не менять"),
    ("нумерацию таблиц", "нумерацию таблиц. Правки по нумерации не нужны"),
])
def test_external_or_conflicting_instruction(old, new):
    assert not hint(remark=REMARK.replace(old, new))


@pytest.mark.parametrize("file", ["Том 6.2.docx", "Том 6.1 и Том 6.2.docx", "Том 6.1-6.2.docx",
                                  "Том 6.1 (взамен 6.2).docx", "Проект 6.1.docx"])
def test_mixed_file_labels(file):
    assert not hint(name=file)


@pytest.mark.parametrize("where,text", [
    (3, "15"), (4, "7.2.4. Содержание ........ 8"), (6, NEW), (6, NEW.replace("–", "-")),
    (6, "ны в таблице 7.9-7.9."), (6, "ны в таблице 7.9-6.1."), (6, "ны в таблице 7.9-7.5 ГОСТ 99."),
    (6, "ны в таблице 7.9-7.5. Это цитата."), (7, "Таблица 7.9б"), (8, "Расход воды"),
    (8, BASE + "..."), (8, BASE + "работ из тома 6.2"), (8, BASE + "������"),
    (9, "Таблица 7.10."), (9, "Таблица 7.9–7.10."), (9, "8 Начало другого раздела"),
    (10, "стр. 1"), (10, "стр. 20"), (11, "Таблица 7.12"), (12, BASE + "земляных работ"),
    (15, "Результаты приведены в таблице 7.9."), (16, "Таблица 7.10."), (17, BASE + "других работ"),
])
def test_ambiguous_or_already_correct_text(where, text):
    lines = LINES.copy()
    lines[where] = text
    assert not hint(lines)


@pytest.mark.parametrize("other", ["4.2.1 объём работ", "4.2.1.1 Результаты других расчётов",
                                   "Из тома 6.2 приводится цитата:", "В табл. 7.9-7.4.",
                                   "Глава 4. Другие объекты"])
def test_competing_reference_or_other_chapter(other):
    assert not hint(LINES[:5] + [other, ""] + LINES[5:])


def test_separate_subject_and_unconfirmed_calculations_do_not_block_text_check():
    lines = LINES.copy()
    lines[15] = "Допустимые уровни звука по ГОСТ 1234 представлены в таблице 7.11."
    assert hint(lines, REMARK.replace("лист", "л.") + " Не подтверждены расчёты.")["after"] == NEW


@pytest.mark.parametrize("style", ["simple", "prefix", "period", "broken", "bookmark", "hidden",
                                   "white", "white_caption", "tab", "break"])
def test_hint_and_draft_agree_on_word_format(tmp_path, style):
    path = tmp_path / FILE
    doc = Document()
    for i, line in enumerate(LINES):
        p = doc.add_paragraph()
        if i == 6 and style in {"prefix", "period", "broken"}:
            n = {"prefix": 3, "period": -1, "broken": -4}[style]
            p.add_run(line[:n])
            p.add_run(line[n:])
        else:
            run = p.add_run(line)
            if i == 6:
                if style == "hidden":
                    run.font.hidden = True
                if style == "white":
                    run.font.color.rgb = RGBColor(255, 255, 255)
                if style in {"tab", "break"}:
                    run.text = line.replace(" 7.", ("\t" if style == "tab" else "\n") + "7.")
                if style == "bookmark":
                    start = OxmlElement("w:bookmarkStart")
                    start.set(qn("w:name"), "_GoBack")
                    start.set(qn("w:id"), "15")
                    end = OxmlElement("w:bookmarkEnd")
                    end.set(qn("w:id"), "15")
                    run._r.addprevious(start)
                    run._r.addnext(end)
            if i == 8 and style == "white_caption":
                run.font.color.rgb = RGBColor(255, 255, 255)
    doc.save(path)
    original = path.read_bytes()
    vol = dict(volume=FILE, rows=[dict(mode="manual", number="2", remark=REMARK)])
    state = {"targets": {}, "result": {"accepted": True}}
    req = dict(action="search", query="Слова для проверки", number="2", row_index=0)
    result = rd._choose(None, req, vol, state, None, path)
    assert not result["hits"] and path.read_bytes() == original
    assert state == {"targets": {}, "result": {"accepted": True}}
    h = result["reference"]
    if style not in {"simple", "prefix", "period"}:
        assert not h
        return
    assert h["text"] == OLD and h["after"] == NEW
    dst = tmp_path / "draft.docx"
    rd._draft(path, dst, [dict(mode="manual", number="2", was=OLD, shall=NEW, _target_index=h["index"])])
    assert [t for _, t in dc.text_blocks(dst)] == LINES[:6] + [NEW] + LINES[7:]
    assert not rd._choose(None, req, vol, state, None, dst)["reference"]


@pytest.mark.parametrize("case", ["normal", "saved", "wrong_number", "bad_text"])
def test_review_does_not_save_proposal_implicitly(tmp_path, case):
    run = runpy.run_path(str(Path(__file__).with_name("test_v065_return_ui.py")))["run"]
    h = hint()
    if case == "wrong_number":
        h["captions"][1]["number"] = "7.16"
    if case == "bad_text":
        h.update(replacement="в таблицах 7.9–7.16", after=NEW.replace("7.10", "7.16"))
    data = json.dumps(dict(h=h, remark=REMARK, saved=case == "saved"))
    result = run(tmp_path, "const model=" + data + ";\n" + """
    chooseReturnTarget=targetDialog;
    const rep=report(), r=rep.volumes[1].rows[0];
    r.was="";r.remark=model.remark;
    if(model.saved)r.target={place:model.h.place,index:model.h.index,before:model.h.text,after:"Свой текст"};
    else delete r.target;
    _replies.corr_return=(url,opt)=>{sent.push(JSON.parse(opt.body));return {hits:[],next:0,reference:model.h};};
    show(rep);inspectChange(1,0);field("returnTarget").onclick();await tick();
    out.shown=!field("targetReference").hidden;
    out.help=field("targetProof").innerHTML;
    if(out.shown&&!field("targetTry").hidden)field("targetTry").onclick();
    out.value=field("targetAfter").value;out.sent=sent;out.before=field("targetBefore").textContent;
    out.status=field("targetHits").textContent;out.preview=field("targetPreview").innerHTML;
    """)
    assert [q["action"] for q in result["sent"]] == ["search"]
    if case == "normal":
        assert result["shown"] and result["value"] == NEW and result["before"] == OLD
        assert "лист 14" in result["help"] and "метка «стр. 1»" in result["help"] and "Ctrl+F" in result["help"]
        assert "Станет" in result["preview"]
    elif case == "saved":
        assert result["value"] == "Свой текст"
    else:
        assert not result["shown"] and "показано выше" not in result["status"]
