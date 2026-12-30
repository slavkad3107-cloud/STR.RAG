"""Проверка действий специалиста с одной ссылкой в карточке."""
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.output import source_review
from pmoos.pipeline import block1_answers as answers


case = runpy.run_path(str(Path(__file__).with_name("test_v067_issue_sources.py")))["case"]


def start(case, *, location="стр. 2", **kw):
    case.source.update(loc=location)
    row = case.answers[0]
    row.update(status="accepted", remark="Сверьте высоту", answer="Высота 12,5 м.")
    row.update(kw)
    answers._save(case.project, dict(answers=[row]))
    return args(case)


def args(case):
    q = dict(project=case.project)
    card = server.api_answers(q, None)["answers"][0]
    return dict(q, number="7", revision=card["revision"], ordinal=0)


def inspect(body):
    return server.api_source_review({}, dict(body, action="inspect"))


def choice(body):
    view = inspect(body)
    assert not view["verified"] and len(view["options"]) == 1
    return dict(body, action="apply", stamp=view["stamp"], choice=view["options"][0]["key"],
                note="Сверено по заголовку страницы.")


def saved(case):
    return answers.load_answers(case.project)["answers"][0]


def test_apply_changes_only_reference_reopens_and_keeps_history(case):
    body = start(case, user_answer="Собственная редакция.", confirmed_requisites=["номер"],
                 placements={"_orig_was":"Общее", "_orig_verified":True, "6.1":{"was":"Свой том"}},
                 edit_was="Свой том", was_verified=True, force_apply=True,
                 volume_edits={"6.1":{"edit_was":"Свой том","was_verified":True}})
    before = saved(case)
    change = choice(body)
    assert saved(case) == before
    server.api_source_review({}, change)
    now = saved(case)
    assert now["status"] == "draft" and now["flags_stale"]
    assert now["user_answer"] == before["user_answer"] and now["sources"][1] == before["sources"][1]
    assert now["sources"][0]["loc"] == "стр. 1" and now["sources"][0]["chunk_index"] == 0
    assert now["edit_was"] == "Общее" and not now["was_verified"]
    assert not now["volume_edits"]["6.1"]["was_verified"]
    assert not {"confirmed_requisites","force_apply","placements"}.intersection(now)
    assert now["source_history"][0]["previous"] == before["sources"][0]
    view = inspect(args(case))
    assert view["verified"] and view["history"][0]["note"] == change["note"]
    with pytest.raises(ValueError):
        server.api_source_review({}, change)
    assert saved(case) == now


@pytest.mark.parametrize("difference", [dict(choice="x"),dict(note=" "),dict(stamp="x"),dict(revision=""),
                                        dict(number="8"),dict(ordinal=False),dict(ordinal=-1),dict(ordinal=1)])
def test_wrong_card_cannot_write(case, difference):
    change = choice(start(case))
    before = saved(case)
    with pytest.raises((ValueError, KeyError)):
        server.api_source_review({},dict(change, **difference))
    assert saved(case) == before


@pytest.mark.parametrize("denied", [dict(doc_sha="b"*64),dict(raw_sha="a"*64),dict(verified=False),
                                     dict(error="сбой"),dict(version="не та"),dict(section="POS")])
def test_bad_provenance_never_offers_a_correction(case, denied):
    case.source.update(denied)
    view = inspect(start(case))
    assert not view["verified"] and not any(o["key"] for o in view["options"])


def test_disappearing_corpus_cannot_save_previous_choice(case):
    change = choice(start(case))
    before = saved(case)
    case.cache.write_bytes(b"bad")
    with pytest.raises(ValueError):
        server.api_source_review({}, change)
    assert saved(case) == before


def test_retrieved_material_is_read_only(case):
    row = case.answers[0]
    row["retrieved_sources"] = row.pop("sources")
    view = inspect(start(case))
    assert view["fallback"] and not view["options"][0]["key"]


def test_old_extraction_has_no_page_access(case, monkeypatch):
    from pmoos.output import source_page
    monkeypatch.setattr(source_page, "read_page", lambda *a, **k: pytest.fail("Запрос другой редакции"))
    case.source["doc_sha"] = "b"*64
    with pytest.raises(ValueError,match="извлечённого"):
        server.api_source_page(dict(start(case),page=1), b"")


def test_changed_draft_survives_slow_recheck(case,monkeypatch):
    from pmoos.pipeline import volumes
    change=choice(start(case,flags_stale=True,status="draft"))
    monkeypatch.setattr(volumes,"volume_texts",lambda p:{"6.1":"Учебные данные"})
    monkeypatch.setattr(volumes,"_reflag",lambda *a: server.api_source_review({},change))
    assert answers.recheck_stale_flags(case.project)["rechecked"]==0
    assert saved(case)["source_history"][0]["note"]==change["note"]


def test_number_can_only_be_replaced_with_complete_context(case):
    case.source["snippet"]="Высота источника 12"
    view=inspect(start(case))
    # Короткая неподтверждённая цитата не даёт разрешения менять цифры вручную.
    assert not view["verified"]
    assert not any(row["key"] for row in view["options"])
    assert source_review._whole("высота 12,5 м","высота 12")=="высота 12,5"
    assert not source_review._whole("12,5 и 12,6", "12")


def test_match_context_and_choice_can_be_reconsidered(case):
    from pmoos.ingest.chunking import deterministic_id
    for i, page in enumerate(("стр. 1","стр. 2")):
        text = "начало " * 100 + "расход топлива 42,7"
        case.corpus.texts[i] = case.corpus.payloads[i]["text"] = text
        case.corpus.ids[i] = deterministic_id(case.file, page, str(i), text)
    case.save()
    body = start(case,sources=[dict(case.source,loc="стр. 10",snippet="…расход\nтоплива 42,7")])
    view = inspect(body)
    assert len(view["options"]) == 2
    for opt in view["options"]:
        assert "расход топлива 42,7" in opt["context"] and opt["key"]
    for loc in ("стр. 1", "стр. 2"):
        body = args(case)
        view = inspect(body)
        chosen = next(opt for opt in view["options"] if opt["loc"]==loc)
        server.api_source_review({},dict(body,action="apply",choice=chosen["key"],note="Проверено",stamp=view["stamp"]))
        assert saved(case)["sources"][0]["loc"]==loc and saved(case)["status"]=="draft"
    assert len(inspect(args(case))["history"])==2


def test_tab_visibility_does_not_hide_source_candidates():
    html = Path(server.__file__).with_name("index.html").read_text(encoding="utf-8")
    assert '<section class="issueSource">' in html
    assert "#main>section{display:none}" in html
    assert "\nsection{display:none}" not in html


def test_review_controls_and_late_page(tmp_path):
    run=runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result=run(tmp_path, r"""
    P="Порт";window._ansFor=P;window._ansSel=0;
    const a={number:"7",revision:"r",sources:[{file:"Том.pdf",loc:"стр. 2",snippet:"<img>"}]};
    window._ans=[a];let dialog,release;
    document.body={appendChild:d=>dialog=d};
    window.addEventListener=window.removeEventListener=()=>{};
    const make=document.createElement;
    document.createElement=tag=>tag==="dialog"?{showModal(){this.open=true},close(){this.open=false},remove(){},setAttribute(){},
      querySelector:id=>_el(id.slice(1))}:tag==="div"?{style:{},appendChild(img){this.firstChild=img}}:make(tag);
    const image=_el("sourceImage");
    image.replaceChildren=target=>image.shown=target;
    const signs=_el("sourceSigns");
    let cleared=0;
    signs.replaceChildren=()=>{cleared++; signs.button=null;};
    signs.appendChild=button=>signs.button=button;
    window.innerWidth=1200;
    _replies.source_review={page:2,history:[],verified:false,options:[{loc:"стр. 1",page:1,context:"<img>",key:"k"}]};
    const pdf={file:"Том.pdf",sha256:"a".repeat(64),pages:2};
    _replies.source_page=(url)=>url.includes("page=2")?new Promise(r=>release=r):{...pdf,image:"data:image/png;base64,AB",page:1,
      signs:{width:200,height:300,partial:false,marks:[{char:"±",box:[20,40,38,42]}]}};
    await inspectSource(a,0);
    out.escape=dialog.innerHTML.includes("&lt;img&gt;") && _el("sourceOptions").innerHTML.includes("&lt;img&gt;");
    await _el("viewPlace0").onclick();
    if(cleared!==2)throw new Error("Прежние метки надо снять при каждом переходе");
    Object.assign(image.shown.firstChild,{naturalWidth:200,naturalHeight:300});
    image.shown.firstChild.onload();
    const active=signs.button;
    if(!active?.textContent.includes("(1)"))throw new Error("Нет кнопки сверки на первой странице");
    release({...pdf,image:"data:image/png;base64,BAD",page:2});
    await new Promise(r=>setTimeout(r,5));
    if(active!==signs.button)throw new Error("Опоздавшая страница изменила метки");
    out.page=image.shown.firstChild.src;
    _el("place0").onchange();out.disabled=_el("sourceApply").disabled;
    _el("sourceNote").value="Сверено";_el("sourceNote").oninput();out.enabled=!_el("sourceApply").disabled;
    _el("sourceClose").onclick();
    """)
    assert result==dict(escape=True,page="data:image/png;base64,AB",disabled=True,enabled=True)
