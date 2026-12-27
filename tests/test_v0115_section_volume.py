"""Содержание тома не следует ни из оглавления, ни из марки титула."""
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

from docx import Document
from lxml import etree as ET
import pytest

import pmoos
from app.gui import server
from pmoos import projects
from pmoos.output import section_cover as cv, section_volume as volume
from pmoos.paths import project_paths
from pmoos.pipeline import section_gen as gen


P = "Печать"
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def api(action, name=P, sheet="volume", **kwargs):
    return server.api_gen_cover({}, dict(project=name, target="OOS", action=action, sheet=sheet, **kwargs))


def xml(doc):
    with ZipFile(BytesIO(doc.read_bytes())) as z:
        assert z.testzip() is None
        return ET.fromstring(z.read("word/document.xml"))


def xp(el, path):
    return el.xpath(path, namespaces=NS)


def volumes(doc):
    return xp(xml(doc), '//w:sdt[starts-with(w:sdtPr/w:tag/@w:val, "STRRAG_Volume_")]')


def rows(block):
    table, label = xp(block, "./w:sdtContent/w:tbl")
    assert xp(table, './/w:tr[1]/w:trPr/w:tblHeader')
    assert all(xp(tr, "./w:trPr/w:cantSplit") for tr in xp(table, "./w:tr"))
    cells = [["".join(xp(c, ".//w:t/text()")) for c in xp(tr, "./w:tc")] for tr in xp(table, "./w:tr")]
    assert cells[0] == ["Обозначение", "Наименование", "Примечание"]
    assert "Содержание тома" in xp(label, ".//w:t/text()")
    return cells[1:]


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    projects.register_project(P)
    old = api("load")
    assert old["form"] == volume.empty()
    form = old["form"]
    form.update(code="АБ-01 – ВВ.С", stage="П", source="Исходный образец, с. 2", designer="Организация",
                rows=[["АБ-01 – ВВ", n, ""] for n in ("Изменения", "Содержание тома", "Пояснительная записка")])
    return api("save", revision=old["revision"], form=form)


def save(base, **changes):
    return api("save", revision=base["revision"], form={**base["form"], **changes})


def preview(base):
    return Path(api("preview", revision=base["revision"])["path"])


def title():
    old = api("load", sheet="cover")
    old["form"].update(name="Учебный проект", section="Раздел 8", code="Другой шифр")
    return api("save", sheet="cover", revision=old["revision"], form=old["form"])


@pytest.mark.parametrize("change", [{"rows": True}, {"rows": []}, {"rows": [["", ""]] * 61},
                                    {"rows": [["1", "код", "наименование", "П"]]},
                                    {"rows": ["ABC"]}, {"rows": [["", "А\tБ", ""]]},
                                    {"rows": [[False, "А", ""]]}, {"rows": [["", [], ""]]},
                                    {"code": 42}, {"designer": None}, {"stage": "П"*17}, {"stage": "\x00"},
                                    {"added": 1}, {"source": "\x0b"}])
def test_bad_row_cannot_destroy_previous(base, change):
    with pytest.raises(ValueError):
        save(base, **change)
    assert api("load") == base


@pytest.mark.parametrize("length,column", [(100, 0), (350, 1), (140, 2)])
def test_limits(base, length, column):
    row = ["", "Документ", ""]
    row[column] = "Я"*length
    current = save(base, rows=[row])
    row[column] += "Я"
    with pytest.raises(ValueError):
        save(current, rows=[row])
    assert api("load") == current


def test_incomplete_is_saved_but_never_inserted(base):
    data = save(base, rows=[["", "Начало", ""], ["ГД", "  ", "Пусто"]])
    assert api("load") == data
    with pytest.raises(ValueError, match="Строка 2"):
        preview(data)
    updated = save(data, rows=[["", "Пояснительная записка", ""]])
    assert api("preview", revision=updated["revision"])["missing"] == ["Обозначения в строках 1"]


def test_true_duplicate_rows_empty_cells_and_own_mark(base):
    data = save(base, rows=base["form"]["rows"]*2)
    sample = preview(data)
    block, = volumes(sample)
    assert rows(block) == data["form"]["rows"]
    texts = xp(block, ".//w:t/text()")
    assert texts.count("АБ-01 – ВВ.С") == 1
    assert texts.count("АБ-01 – ВВ") == 6 and texts.count("Содержание тома") == 3
    assert "Исходный образец" not in str(texts)
    assert not xp(block, ".//w:instrText | .//w:lock")
    assert Document(sample).tables == []


@pytest.mark.parametrize("size", [1, 2, 20, 21, 22, 42, 43, 50, 60])
def test_paginated_preserves_each_position_once(base, size):
    entries = [[str(i), "Позиция " + str(i), ""] for i in range(size)]
    saved = save(base, rows=entries)
    sample = api("preview", revision=saved["revision"])
    blocks = volumes(Path(sample["path"]))
    assert len(blocks) == sample["pages"] == (size+20)//21
    assert sample["entries"] == size
    assert [r for block in blocks for r in rows(block)] == entries
    for i, block in enumerate(blocks, 1):
        assert xp(block, ".//w:bookmarkStart/@w:name") == [f"SRVolumeStart{i}", f"SRVolumeEnd{i}"]


def test_long_row_has_no_partial_file(base):
    saved = save(base, rows=[["", "А\n"*90, ""]])
    with pytest.raises(ValueError, match="Строка 1"):
        preview(saved)
    assert not list(project_paths(P)["out"].glob("*.docx"))


def test_volume_and_cover_independent_with_guarded_preview(base, monkeypatch):
    cover = title()
    assert base == api("load")
    sample = api("preview", revision=base["revision"])
    previous = Path(sample["path"])
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    args = dict(project=P, target="OOS", sheet="volume", revision=base["revision"], **sample)
    server.api_open({}, args)
    with pytest.raises(ValueError):
        server.api_open({}, {**args, "sheet": "cover"})
    with pytest.raises(ValueError):
        save(cover, stage="Изменить не тот лист")
    current = save(base, stage="Д")
    assert api("load", sheet="cover") == cover and current != base
    with pytest.raises(ValueError):
        server.api_open({}, args)
    previous.write_bytes(b"manual")
    assert preview(current) != previous and previous.read_bytes() == b"manual"
    assert opened == [previous]


@pytest.mark.parametrize("bad", [None, False, {}, 1, [], "", "ошибка"])
def test_failed_confirmation_does_not_send_request(base, monkeypatch, bad):
    monkeypatch.setattr(gen, "start_background", lambda *a, **k: pytest.fail("запуск"))
    with pytest.raises(ValueError):
        server.api_gen({}, dict(project=P, target="OOS", volume_revision=bad))


@pytest.mark.parametrize("use_cover,use_volume", [(False, False), (False, True), (True, False), (True, True)])
def test_open_and_resume_each_mode(base, use_cover, use_volume):
    options = {}
    if use_cover:
        options["cover_revision"] = title()["revision"]
    if use_volume:
        options["volume_revision"] = base["revision"]
    path = gen.run_section_gen(P, retrieve=lambda _: [], chat=lambda *_: pytest.fail("ИИ"), **options)
    state = server.api_gen_state({"project": P}, {})
    assert state["output"] == str(path)
    assert ("volume_contents" in state["report"]) is use_volume
    assert ("cover" in state["report"]) is use_cover
    tags = xp(xml(path), "/w:document/w:body/w:sdt/w:sdtPr/w:tag/@w:val")
    start = (["STRRAG_Front_1", "STRRAG_Front_2"] if use_cover else []) + (["STRRAG_Volume_1"] if use_volume else [])
    assert tags[:len(start)] == start
    assert len(volumes(path)) == int(use_volume)
    assert ("Другой шифр" in Document(path).element.xml) == use_cover
    assert state["report"]["empty"] == len(gen.form_units("OOS"))


@pytest.mark.parametrize("name", ["inventory.json", "versions.json", "index_state.json", "content_sigs.json"])
def test_invalidated_by_change(base, name):
    (project_paths(P)["root"]/name).write_text('{"value": "changed"}', "utf-8")
    new = api("load")
    assert new["warning"]
    for record in [base, new]:
        with pytest.raises(ValueError):
            preview(record)
    assert preview(save(new)).exists()


def test_never_publish_changed_list(base, monkeypatch):
    def late(_):
        save(base, rows=[["", "Важная замена", ""]])
        return "stable"
    monkeypatch.setattr(gen, "_source_signature", late)
    with pytest.raises(ValueError, match="Сменился"):
        gen._write_docx(P, "OOS", "Черновик", [], "", volume_revision=base["revision"], source_sig="stable")
    assert not list(project_paths(P)["out"].glob("*docx"))


def test_no_cross_import_confirmation(base):
    other = projects.import_project(projects.export_project(P), name="Другой объект")
    old = api("load", name=other)
    assert old["form"] == base["form"] and old["warning"]
    with pytest.raises(ValueError):
        api("preview", name=other, revision=old["revision"])
    assert base == api("load")


def test_only_compatible_cache(base, monkeypatch):
    def sig(v, text=""):
        monkeypatch.setattr(pmoos, "__version__", v)
        return gen._partial_sig("OOS", text, [], project=P, indicators_t="", object_type="линейный")
    before = sig("0.114.0")
    assert sig("0.115.0") == before
    for v in ("0.113.0", "99.0.0"):
        assert sig(v) != before
    assert sig("0.115.0", "новый показатель") != before
    (project_paths(P)["root"]/"versions.json").write_text("{}", "utf-8")
    assert sig("0.115.0") != before


@pytest.mark.skipif(os.name != "nt", reason="Word для Windows")
def test_overflow_in_second_sheet_stops(base, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0, stdout=b"volume 2"))
    with pytest.raises(RuntimeError, match="листе 2 содержания тома"):
        gen._write_docx(P, "OOS", "Черновик", [], "", volume_revision=base["revision"], paginate=True)



@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки разметки нужен Node")
def test_input_and_independent_one_time_choices(tmp_path):
    html = (Path(__file__).parents[1] / "app/gui/index.html").read_text(encoding="utf-8")
    script = tmp_path / "volume_ui.js"
    script.write_text(r"""
const assert = require("node:assert/strict");
const P="Первый",calls=[],els={genBox:{},genStart:{},tgt:{value:"OOS"},coverFlag:{},volumeFlag:{},
 coverUse:{},volumeUse:{},genVolumeBody:{},genCoverBody:{}};
const $=k=>els[k], err=e=>{throw e}, toast=()=>{},pollGen=()=>{els.genStart.disabled=false};
const vol={project:P,host:els.genVolumeBody,record:{revision:"v1"}};
globalThis.window={_volume:vol,_cover:{project:P,host:els.genCoverBody,record:{revision:"c1"}}};
const api=async(n,b)=>{calls.push(b);return {pid:23};};
""" + html[html.index("function parseVolumeRows("):html.index("async function genStop()")] + r"""
(async()=>{
 const table="Обозначение\tНаименование\tПримечание\r\nК-01\tРасчёт\t\r\nК-01\tРасчёт\t\r\nК-01\tДокумент\tКнига 1";
 assert.deepEqual(parseVolumeRows(table),[["К-01","Расчёт",""],["К-01","Расчёт",""],["К-01","Документ","Книга 1"]]);
 assert.deepEqual(parseVolumeRows("\tОписание"),[["","Описание",""]]);
 for(const bad of ["", "Код\t\t", "Описание", "1\tКод\tНазвание\tНет", "А\tЧасть\nстроки", "А\t"+"а".repeat(351)]) {
   assert.throws(()=>parseVolumeRows(bad));
 }
 for(const [cover,volume] of [[false,false],[false,true],[true,false],[true,true]]) {
   els.coverUse.checked=cover;
   els.volumeUse.checked=volume;
   await genStart();
   const body=calls.at(-1);
   assert.equal(body.cover_revision,cover?"c1":undefined);
   assert.equal(body.volume_revision,volume?"v1":undefined);
   assert.equal(els.coverUse.checked,false);
   assert.equal(els.volumeUse.checked,false);
 }
 els.volumeUse.checked=true;
 for(const state of [{project:"Второй"},{record:{revision:"v1",warning:"Сменился объект"}},{dirty:true},{busy:true}]){
   window._volume={...vol,...state};
   await genStart();
 }
 assert.equal(calls.length,4);
})().catch(e=>{console.error(e);process.exitCode=1;});
""", encoding="utf-8")
    subprocess.run(["node", str(script)], check=True, timeout=15)
