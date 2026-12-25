"""Подстановка в Word и границы цитат. Все объекты вымышленные."""
from io import BytesIO
import json
from pathlib import Path
import runpy

from docx import Document
from docx.enum.text import WD_COLOR_INDEX
import pytest

from app.gui import server
from pmoos.ingest.chunking import deterministic_id
from pmoos.output import issue_attachments, issue_sources, returned_docx
from pmoos.pipeline.block1_answers import _card_excerpt, _format_context


def helpers(name):
    return runpy.run_path(str(Path(__file__).with_name(name)))


flow = helpers("test_v065_returned_docx.py")["flow"]
case = helpers("test_v067_issue_sources.py")["case"]
run = helpers("test_v065_return_ui.py")["run"]


def test_preview_is_separate_and_rejected_even_after_resave(flow):
    before = flow.initial.read_bytes()
    flow.target()
    target = flow.report()["volumes"][0]["rows"][0]["target"]
    assert "Участки" in target["prev"] and "Сведения" in target["next"]
    shown = Path(flow.call("marked")["path"])
    clean = Path(flow.call("draft")["path"])
    marked = Document(shown)
    yellow = [i for i, p in enumerate(marked.paragraphs)
              if any(r.font.highlight_color == WD_COLOR_INDEX.YELLOW for r in p.runs)]
    assert yellow == [1] and marked.paragraphs[1].text == "Участок 22 м."
    assert not Document(clean).paragraphs[1].runs[0].font.highlight_color
    result = flow.upload(clean.read_bytes())
    assert result["returned"]["matches"] == 1 and not result["returned"]["accepted"]
    saved = BytesIO()
    marked.save(saved)
    for data in (shown.read_bytes(), saved.getvalue()):
        with pytest.raises(ValueError, match="подсветкой"):
            flow.upload(data)
        with pytest.raises(ValueError, match="подсветкой"):
            issue_attachments.validate(data, "Иное имя.docx")
        with pytest.raises(ValueError, match="подсветкой"):
            server.api_corr_upload(dict(project=flow.p, name="Том.docx"), data)
    assert flow.initial.read_bytes() == before
    assert result["returned"] == flow.report()["volumes"][0]["returned"]


def test_legacy_target_does_not_invalidate_comparison(flow):
    flow.target()
    flow.upload(Path(flow.call("draft")["path"]).read_bytes())
    path = flow.folder() / "review.json"
    record = json.loads(path.read_text("utf8"))
    for key in ("prev", "next"):
        del record["targets"]["0"][key]
    record["result"]["targets_key"] = returned_docx._digest(record["targets"])
    del record["checksum"]
    path.write_text(json.dumps(dict(record, checksum=returned_docx._digest(record))), "utf8")
    saved = path.read_bytes()
    with pytest.raises(ValueError, match="уже сохранено"):
        flow.target()
    assert saved == path.read_bytes()


def test_new_table_value_has_highlight_without_changing_headers(flow):
    hit = flow.call("search", query="12,0", row_index=1, number="2")["hits"][0]
    flow.call("target", row_index=1, number="2", index=hit["index"], before="12,0", after="13,0")
    table = Document(flow.call("marked")["path"]).tables[0]
    assert table.cell(1, 1).text == "13,0"
    assert table.cell(1, 1).paragraphs[0].runs[0].font.highlight_color == WD_COLOR_INDEX.YELLOW
    assert not table.cell(0, 1).paragraphs[0].runs[0].font.highlight_color


def test_alternate_location_is_not_a_proof(case):
    case.source["loc"] = "стр. 99"
    row = case.inspect()[0]
    assert not row["verified"] and not row["proof"] and row["loc"] == "стр. 99"
    assert "стр. 1" in row["hint"] and "стр. 2" not in row["hint"]
    assert not case.inspect([case.file])[0].get("hint")
    case.source["version"] = "другая"
    assert not case.inspect()[0].get("hint")


def test_multiple_candidates_are_distinguished_from_joined_excerpt(case):
    case.source.update(snippet="Источник", loc="стр. 40")
    row = case.inspect()[0]
    assert "стр. 2 (таблица)" in row["hint"] and not row["verified"]
    case.source.update(snippet="Высота…данные.")
    row = case.inspect()[0]
    assert "многоточие" in row["hint"] and not row["verified"]
    case.source.update(snippet="Температура 5 °C.")
    assert "не найден целиком" in case.inspect()[0]["hint"]


@pytest.mark.parametrize("cut,tail", [("=1","94"), ("23","9,30"), ("раздел 3.","35"), ("до 2,","00"),
                                      ("АК-36/","12"), ("12"," 345"), ("№2","1Б")])
def test_legacy_numeric_window_is_flagged_with_original_context(case, cut, tail):
    excerpt = "я " * 150
    excerpt = excerpt[:300-len(cut)] + cut
    text = excerpt + tail + " единиц"
    case.corpus.texts[0] = case.corpus.payloads[0]["text"] = text
    case.corpus.ids[0] = deterministic_id(case.file, "стр. 1", "0", text)
    case.save()
    case.source["snippet"] = excerpt
    row = case.inspect()[0]
    assert not row["verified"] and row["text"] == excerpt and "обрывается" in row["reason"]
    assert cut+tail in row["hint"]


@pytest.mark.parametrize("text,quote", [("минус -5 °C", "5 °C"), ("состав 42,7", "…,7"),
                                        ("стр. 3.35", "стр. 3."), ("сумма 12 345", "345"),
                                        ("диапазон 10/14", "…/14")])
def test_no_cut_numeric_token(text, quote):
    assert not issue_sources._contains(text, quote)


@pytest.mark.parametrize("anchor", ["3.33", "194", "239,30", "12 345"])
def test_quote_round_trip(anchor):
    text = "Таблица 3.33 " + "37,7 31,7 " * 52 + "| Результат = 194 | 239,30 ед. | 12 345 м |"
    _, src = _format_context([dict(text=text, payload=dict(match=anchor, is_table=True))])
    quote = src[0]["snippet"]
    assert len(quote) <= 300 and anchor in quote
    assert issue_sources._contains(text, quote)


def test_unbroken_long_id_cannot_be_substituted_by_a_heading():
    assert not _card_excerpt("Результат " + "1"*350, "1"*320)


def test_target_preview_and_location_hint_are_escaped(tmp_path):
    out = run(tmp_path, """
    chooseReturnTarget=targetDialog;
    const rep=report(true);
    _replies.corr_return=()=>({hits:[],next:0});
    show(rep);inspectChange(1,0);field("returnTarget").onclick();await tick();
    type("targetAfter","После <img>");field("targetAfter").oninput();
    out.preview=field("targetPreview").innerHTML;
    out.hint=issueSources([{verified:false,loc:"1",file:"Отчёт",hint:"<img>"}]);
    _replies.corr_return=(url,opt)=>({path:JSON.parse(opt.body).action+".docx"});
    await _el("returnMarked").onclick();
    out.opened=opened;
    """)
    assert "<mark>" in out["preview"] and "Что сверить вручную" in out["hint"]
    for key in ("preview", "hint"):
        assert "&lt;img&gt;" in out[key] and "<img>" not in out[key]
    assert out["opened"] == ["marked.docx"]
