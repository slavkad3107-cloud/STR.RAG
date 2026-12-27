"""Оформление ООС привязано к объекту. Чужие поля и подписи не подставляются."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Barrier

from docx import Document
import pytest

from app.gui import server
from pmoos import projects
from pmoos.ingest import inventory
from pmoos.output import section_cover as cv
from pmoos.paths import project_paths
from pmoos.pipeline import section_gen as gen

NAME = "Участок 1"


def call(action, name=NAME, target="OOS", **kw):
    return server.ROUTES_JSON["gen_cover"]({}, dict(project=name, target=target, action=action, **kw))


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    projects.register_project(NAME)
    empty = call("load")
    form = empty["form"]
    form.update(name="Вторая очередь\nСтроительство", section="Раздел 8", code="АК-01-01-ООС 6.2")
    form["pairs"][0].update(designer="Проектный институт", source="Исходник.pdf, с. 2",
                            roles=["Инженер", "Инженер"], year="2026")
    return call("save", revision=empty["revision"], form=form)


def save(old, **values):
    return call("save", old["project"], form={**old["form"], **values}, revision=old["revision"])


@pytest.mark.parametrize("target", ["OOS", "IEI", "OTHER"])
def test_opening_unknown_makes_no_data(base, tmp_path, target):
    missing = tmp_path / "projects" / "Нет"
    with pytest.raises((ValueError, FileNotFoundError)):
        call("load", "Нет", target)
    assert not missing.exists()


@pytest.mark.parametrize("bad", [None, [], {"name": "А"}, {"code": 15}, {"volume": True},
                                 {"section": "\x00"}, {"name": "Я"*451}, {"pairs": []},
                                 {"pairs": [cv.empty_pair()]*3}, {"unknown": "нет поля"},
                                 {"pairs": [{**cv.empty_pair(), "roles": ["Директор"]*7}]},
                                 {"pairs": [{**cv.empty_pair(), "roles": ["Раз\nДва"]}]},
                                 {"pairs": [{**cv.empty_pair(), "roles": [" "]}]}])
def test_bad_input_preserves_saved_card(base, bad):
    form = {**base["form"], **bad} if isinstance(bad, dict) and len(bad) == 1 and "name" not in bad else bad
    with pytest.raises(ValueError):
        call("save", revision=base["revision"], form=form)
    assert call("load") == base


@pytest.mark.parametrize("key", ["name", "section"])
def test_empty_allowed_as_draft_only(base, key):
    draft = save(base, **{key: " "})
    assert call("load") == draft
    with pytest.raises(ValueError, match="название"):
        call("preview", revision=draft["revision"])


@pytest.mark.parametrize("asset", ["inventory.json", "index_state.json", "content_sigs.json",
                                    "versions.json", "pk_scheme.json", "section_cover.json"])
def test_source_changed_after_acceptance(base, asset):
    if asset == "section_cover.json":
        save(base, part="Комплекс 1")
    else:
        f = project_paths(NAME)["root"] / asset
        f.write_text(json.dumps({"mode": "none"}), encoding="utf-8")
        assert call("load")["warning"]
    with pytest.raises(ValueError):
        cv.confirmed(NAME, "OOS", base["revision"])
    with pytest.raises(ValueError):
        save(base, section="Нельзя записать")
    current = save(call("load"))
    assert cv.confirmed(NAME, "OOS", current["revision"])["code"] == "АК-01-01-ООС 6.2"


def test_first_search_cache_does_not_invalidate_card(base):
    root = project_paths(NAME)["root"]
    (root/"pk_scheme.json").write_text('{"mode":"auto","manual":{},"detected":{"files":["a"]}}')
    (root/"bm25_corpus.pkl").write_bytes(b"test")
    assert call("load") == base
    (root/"pk_scheme.json").write_text('{"manual":{"8.1":"1"}}')
    assert call("load")["warning"]


def test_import_copy_must_be_reviewed(base):
    other = projects.import_project(projects.export_project(NAME), name="Участок 2")
    moved = call("load", other)
    assert other != NAME and moved["warning"] and moved["form"] == base["form"]
    for token in [base["revision"], moved["revision"]]:
        with pytest.raises(ValueError):
            cv.confirmed(other, "OOS", token)
    approved = save(moved, volume="Том 9")
    assert cv.confirmed(other, "OOS", approved["revision"])["volume"] == "Том 9"
    assert call("load") == base


def test_restore_same_name_same_files_not_same_project(base):
    root = project_paths(NAME)["root"]
    other = root.with_name("copy")
    shutil.copytree(root, other)
    root.rename(root.with_name("previous"))
    other.rename(root)
    with pytest.raises(ValueError):
        save(base)
    assert call("load")["warning"]


def test_same_revision_cannot_be_committed_twice(base):
    start = Barrier(2)
    def change(n):
        start.wait(timeout=10)
        try:
            return save(base, part=str(n))
        except ValueError:
            return None
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(change, [1, 2]))
    assert [r for r in results if r] == [call("load")]


@pytest.mark.parametrize("file", ["section_cover.json", "inventory.json"])
@pytest.mark.parametrize("invalid", [b'{"', b"[]", b"false", b"x", b"\xff"])
def test_invalid_files_never_replace(file, invalid, base):
    f = project_paths(NAME)["root"]/file
    f.write_bytes(invalid)
    with pytest.raises((ValueError, projects.ProjectsUnreadable)):
        if file == "inventory.json":
            server.api_org({}, dict(project=NAME, organization="Организация"))
        else:
            save(base)
    assert f.read_bytes() == invalid


def test_origin_and_header_use_independent_fields(base):
    rev = inventory.checked_inventory(NAME)[1]
    result = server.api_org({}, dict(project=NAME, organization="Организация из шапки", header_revision=rev))
    with pytest.raises(ValueError):
        server.api_object_type({}, dict(project=NAME, value="линейный", header_revision=rev))
    server.api_object_type({}, dict(project=NAME, value="линейный", header_revision=result["header_revision"]))
    inv = inventory.load_inventory(NAME)
    assert inv == {"organization": "Организация из шапки", "object_type": "линейный"}
    form = call("load")["form"]
    assert form["customer"] == "" and form["pairs"][0]["designer"] == "Проектный институт"


def test_header_after_creation_and_unknown_name(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    server.api_project_new({}, {"name": NAME})
    server.api_org({}, dict(project=NAME, organization="Новая организация"))
    assert inventory.checked_inventory(NAME)[0]["organization"] == "Новая организация"
    with pytest.raises(FileNotFoundError):
        server.api_org({}, dict(project="Не существует", organization="Нет"))
    assert not (tmp_path/"projects"/"Не_существует").exists()


def test_two_header_changes_are_merged(base):
    start = Barrier(2)
    def change(n):
        start.wait(timeout=10)
        if n == 1:
            return server.api_org({}, dict(project=NAME, organization="Институт"))
        return server.api_object_type({}, dict(project=NAME, value="линейный"))
    with ThreadPoolExecutor(2) as pool:
        assert all(t["ok"] for t in pool.map(change, [1, 2]))
    assert inventory.load_inventory(NAME) == {"organization": "Институт", "object_type": "линейный"}


@pytest.mark.parametrize("pairs", [1, 2])
def test_preview_is_separate_and_editable(base, pairs, monkeypatch):
    form = deepcopy(base["form"])
    if pairs == 2:
        form["pairs"].append({**cv.empty_pair(), "designer": "Бюро", "roles": ["Руководитель"]})
    data = save(base, **form)
    sample = call("preview", revision=data["revision"])
    assert sample["pages"] == pairs*2 and "Вид документации" in sample["missing"]
    doc = Document(sample["path"])
    xml = doc.element.xml
    assert "Исходник.pdf" not in xml and "TOC" not in xml and "АК-01-01-ООС 6.2" in xml
    assert xml.count("STRRAG_Front_") == pairs*2 and xml.count(">Инженер<") == 2
    assert xml.count(">Бюро<") == 2*(pairs-1)
    assert "w:lock" not in xml
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    args = dict(project=NAME, target="OOS", revision=data["revision"], **sample)
    server.api_open({}, args)
    original = Path(sample["path"])
    original.write_bytes(b"manual")
    with pytest.raises(ValueError):
        server.api_open({}, args)
    new = call("preview", revision=data["revision"])
    save(data, volume="Том 3")
    with pytest.raises(ValueError):
        server.api_open({}, {**args, **new})
    assert opened == [original] and original.read_bytes() == b"manual"


def test_oversized_sheet_does_not_silently_run_onto_next_page(base):
    draft = save(base, name="А\n"*90)
    with pytest.raises(ValueError, match="Много текста"):
        call("preview", revision=draft["revision"])


def test_card_never_added_unasked(base):
    plain = gen.run_section_gen(NAME, retrieve=lambda _: [], chat=lambda *_: pytest.fail("ИИ"))
    first = plain.read_bytes()
    assert "STRRAG_Front" not in Document(plain).element.xml
    with_cover = gen.run_section_gen(NAME, cover_revision=base["revision"], retrieve=lambda _: [],
                                     chat=lambda *_: pytest.fail("ИИ"))
    status = server.api_gen_state({"project": NAME}, {})
    assert status["output"] == str(with_cover) and status["report"]["cover"]["pages"] == 2
    assert status["report"]["contents"]["status"] == "links"
    xml = Document(with_cover).element.xml
    assert xml.count("STRRAG_Front_") == 2 and "Исходник.pdf" not in xml
    assert plain.read_bytes() == first


def test_recheck_after_last_body_check(base, monkeypatch):
    out = project_paths(NAME)["out"]
    def changing(_):
        save(base, code="Замена")
        return "same"
    monkeypatch.setattr(gen, "_source_signature", changing)
    with pytest.raises(ValueError, match="Сменился"):
        gen._write_docx(NAME, "OOS", "Раздел", [], "", source_sig="same", cover_revision=base["revision"])
    assert not list(out.glob("*docx"))


@pytest.mark.parametrize("value", [False, "", "other", None, [], {}, True])
def test_invalid_confirmation_does_not_fall_back_to_silent_launch(base, value, monkeypatch):
    monkeypatch.setattr(gen, "start_background", lambda *a, **k: pytest.fail("запуск"))
    with pytest.raises(ValueError):
        server.api_gen({}, dict(project=NAME, target="OOS", cover_revision=value))


def test_cover_for_other_target_is_rejected(base):
    with pytest.raises(ValueError):
        call("preview", target="IEI", revision=base["revision"])


@pytest.mark.skipif(os.name != "nt", reason="Word для Windows")
def test_measured_overflow_is_a_stop_not_a_fallback(base, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 0, stdout=b"overflow 2"))
    with pytest.raises(RuntimeError, match="титульном листе 2"):
        gen._write_docx(NAME, "OOS", "Черновик", [], "", cover_revision=base["revision"], paginate=True)


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки разметки нужен Node")
def test_header_after_switch_and_before_submit(tmp_path):
    html = (Path(__file__).parents[1] / "app/gui/index.html").read_text(encoding="utf-8")
    script = tmp_path / "header.js"
    names = ("refreshHeader", "switchProject", "editOrg")
    starts = [html.index("async function " + key + "(") for key in names]
    script.write_text(r"""
const assert = require("node:assert/strict");
let P="Первый", META={mode:{}}, replies=[],writes=[],errors=[],remarksPath="",upRemarks={};
const window={}, document={querySelectorAll:()=>[]}, localStorage={setItem(){}};
const elements={prj:{value:"Второй"}}, $=id=>elements[id]??={classList:{toggle(){}}};
let askEntry=async(t,v)=>v??"Да";
const modeName=()=>"",esc=s=>s,err=e=>errors.push(String(e)),toast=()=>{};
const resetAnswerView=()=>{}, showTab=()=>{}, answerCanLeave=()=>true;
async function api(name,body) {
 if (name==="info") return replies.shift();
 if (name==="org") writes.push(body);
 return {};
}
""" + "\n".join(html[i:html.index("\n}", i)+2] for i in starts) + r"""
(async()=>{
 let release;
 const first={organization:"А",header_revision:"1"},second={organization:"Б",header_revision:"2"};
 replies.push(new Promise(r=>release=r),second,second);
 const old=refreshHeader();
 await switchProject();
 release(first);
 await old;
 assert.equal(window._info,second);
 await editOrg();
 assert.deepEqual(writes,[{project:"Второй",organization:"Б",header_revision:"2"}]);
 askEntry=async()=>{P="Третий";return "В"};
 await editOrg();
 assert.equal(writes.length,1);
 replies.push(Promise.reject(Error("Файл занят")));
 await refreshHeader();
 await editOrg();
 assert.equal(window._info,null);
 assert.equal(writes.length,1);
 assert.equal(errors.length,1);
})().catch(e=>{console.error(e);process.exitCode=1;});
""", encoding="utf-8")
    subprocess.run(["node", str(script)], check=True, timeout=15)


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки разметки нужен Node")
def test_confirm_exactly_one_start(tmp_path):
    html = (Path(__file__).parents[1] / "app/gui/index.html").read_text(encoding="utf-8")
    script = tmp_path / "confirm.js"
    script.write_text(r"""
const assert=require("node:assert/strict");
const P="Первый", calls=[], els={genBox:{},genStart:{},genCoverBody:{},coverFlag:{},coverUse:{checked:true},
 tgt:{value:"OOS"},genWordPages:{checked:true}};
const $=id=>els[id], toast=()=>{}, err=e=>{throw e}, pollGen=()=>{els.genStart.disabled=false};
const card={project:P,host:els.genCoverBody,record:{revision:"123"}};
globalThis.window={_cover:card};
const api=async(n,b)=>{calls.push(b);return {pid:100};};
""" + html[html.index("async function genStart()"):html.index("async function genStop()")] + r"""
(async()=>{
 await genStart();
 assert.equal(els.coverUse.checked,false);
 await genStart();
 assert.equal(calls[0].cover_revision,"123");
 assert.ok(!("cover_revision" in calls[1]));
 card.dirty=true;
 await genStart();
 card.dirty=false;
 els.coverUse.checked=true;
 els.tgt.value="IEI";
 await genStart();
 els.tgt.value="OOS";
 card.project="Другой";
 await genStart();
 assert.equal(calls.length,2);
})().catch(e=>{console.error(e);process.exitCode=1;});
""", encoding="utf-8")
    subprocess.run(["node", str(script)], check=True, timeout=15)



@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки разметки нужен Node")
def test_pending_import_or_failed_header_do_not_discard_input(tmp_path):
    script = tmp_path / "async_ui.js"
    script.write_text(r"""
const fs=require('node:fs'),path=require('node:path');
const src=fs.readFileSync(path.join(process.argv[2],'app/gui/index.html'),'utf8');
let P,META,remarksPath,upRemarks={},calls,header,errors,notes,job=null,pendingLoad=null,pendingSave=null,bad=false;
const window=globalThis,localStorage={setItem(){}}, document={querySelectorAll(){return []}},$=k=>header[k]??null;
globalThis.window=globalThis;function field(id,val=''){return header[id]={tagName:id.startsWith('cv_')?'TEXTAREA':'INPUT',disabled:false,checked:false,value:val,style:{},dataset:{},classList:{toggle(){}}};}
function removeFields(){for(const k of Object.keys(header))if(/^cv_|^cover/.test(k)&&k!=='coverFlag') delete header[k];}
function modeName(){return 'автономно'} function toast(t){notes.push(t)} function resetAnswerView(){} function showTab(){} function answerDirty(){return false}function pollGen(){}
const esc=s=>s,err=e=>errors.push(String(e)),askEntry=async(t,v)=>v??'перейти';
function init(){
 P='Альфа';META={mode:{},projects:[P,'Бета']};header={};calls=[];errors=[];notes=[];window._infoProject=P;window._info={organization:'Шапка А',header_revision:'revА'};window._cover=null;
 for(const id of ['hdrInfo','modeTag','prj','tgt','genCover','genCoverBody','coverFlag','impInp','genStart','genBox'])field(id);
 $('tgt').value='OOS';$('prj').value=P;
 const host=$('genCoverBody');
 Object.defineProperty(host,'textContent',{set(t){removeFields();this.text=t}});
 Object.defineProperty(host,'innerHTML',{set(html){removeFields();for(const m of html.matchAll(/id="((?:cv_|cover)[^"]+)"[^>]*>([^<]*)/g))field(m[1],m[2]);this.html=html;}});
 host.querySelectorAll=()=>Object.entries(header).filter(([id])=>/^cv_|^cover/.test(id)&&id!=='coverUse').map(([id,f])=>f);
}
const resp=v=>({json:async()=>v});
const rec=p=>({project:p,revision:'Штамп '+p,warning:'',form:{name:'Объект '+p,section:'ООС',customer:'',kind:'',volume:'',part:'',code:'',pairs:[{roles:['ГИП'],designer:'',city:'',year:'',source:''}]}});
async function fetch(url,req){
 const k=url.slice(5).split('?')[0]; const b=k!=='project_import'&&req.body?JSON.parse(req.body):{};
 calls.push([k,b]);
 if(k==='project_import')return await job;
 if(k==='meta')return resp(META);
 if(k==='info')return resp(bad?{error:'Временная ошибка чтения данных'}:{organization:'Шапка '+P,header_revision:'rev'+P});
 if(k==='gen')return resp({pid:42});
 if(k==='gen_cover'&&b.action==='save')return pendingSave? await pendingSave:resp({...rec(b.project),form:b.form});
 if(k==='gen_cover'&&b.action==='load')return pendingLoad? await pendingLoad:resp(rec(b.project));
 throw Error(url);
}
const fns=['api','refreshHeader','switchProject','setTarget','reloadProjects','answerCanLeave','importProject','resetCover','coverLive','drawCover','loadCover','genStart'].map(k=>{
 let start=src.indexOf('function '+k+'(');if(start<0)throw Error(k);
 if(src.slice(start-6,start)==='async ')start-=6;
 return src.slice(start,src.indexOf('\n}',start)+2)
}).join('\n');
eval(fns);
function edit(){const target=$('cv_name'); target.value='Введено вручную'; $('genCoverBody').oninput({target})}
function state(){return {project:P,owner:window._cover?.project,value:$('cv_name')?.value??null,dirty:!!window._cover?.dirty,notes:[...notes],errors:[...errors],saved:calls.filter(([k,b])=>k==='gen_cover'&&b.action==='save')}}
(async()=>{
 const result={};let release;
 init();await loadCover();edit();$('prj').value='Бета';await switchProject();result.dirtySwitch=state();
 init();await loadCover();job=new Promise(r=>release=r);const importer=importProject({name:'Бета.zip'});edit();
 result.importBefore=state();release(resp({project:'Бета'}));await importer;result.importAfter=state();job=null;
 init();bad=true;await refreshHeader();bad=false;await loadCover();edit();result.refreshBefore=state();await refreshHeader();result.refreshAfter=state();
 init();pendingLoad=new Promise(r=>release=r);const readOld=loadCover();pendingLoad=null;$('prj').value='Бета';await switchProject();await loadCover();release(resp(rec('Альфа')));await readOld;result.lateLoad=state();
 $('coverUse').checked=true;await genStart();result.flight={body:calls.find(([k])=>k==='gen')?.[1],checked:$('coverUse').checked};
 init();await loadCover();edit();pendingSave=new Promise(r=>release=r);const save=$('coverSave').onclick();$('prj').value='Бета';await switchProject();result.saving=state();release(resp({error:'Версия изменилась'}));await save;result.rejected=state();
 console.log(JSON.stringify(result,null,2))
})().catch(err=>{console.error(err);process.exitCode=1})
""", encoding="utf-8")
    out = subprocess.check_output(["node", str(script), str(Path(__file__).parents[1])], timeout=15)
    result = json.loads(out.decode("utf-8"))
    for stage in ("dirtySwitch", "importAfter", "refreshAfter", "saving", "rejected"):
        state = result[stage]
        assert state["project"] == state["owner"] == "Альфа"
        assert state["dirty"] and state["value"] == "Введено вручную"
    assert result["lateLoad"]["value"] == "Объект Бета"
    assert result["flight"]["body"]["cover_revision"] == "Штамп Бета"
    assert not result["flight"]["checked"]
