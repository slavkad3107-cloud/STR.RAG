"""Поставка УПРЗА. Сохранность ручного ввода, единицы и сверка чисел."""
from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import Mock

import pytest

from pmoos.output import uprza_delivery as delivery, uprza_emissions as em, uprza_index as ix
from pmoos.output.uprza_export import build_uprza_export as export
from pmoos.projects import register_project
from test_v067_issue_sources import case  # noqa: F401

SAMPLE = "Учебный расчёт"
NUM = "0301 Азота диоксид\nПДК м/р 0,2\n3\n0,1000\n0,2000"
TAB = "Таблица 3.4. Перечень загрязняющих веществ при реконструкции\nЭтап 1\nКод\nНаименование\n"
BODY = TAB+"г/с\nт/год\n"+NUM+"\nВсего веществ : 1\n0,1000\n0,2000\n"
ITEM = dict(code="0301", g_s_text="0,1000", t_year_text="0,2000", criterion_value_text="0,2",
            page=1, **{"class": "3"})


def conflict(units, prior="", continued=False):
    lines = [(1, s) for s in (prior+"Код\nНаименование\n"+units).splitlines()]
    return em._unit_conflict(lines+[(2 if continued else 1, NUM)], 0, len(lines))


@pytest.mark.parametrize("continued", [False, True])
@pytest.mark.parametrize("units", ["г/с\nт/год", "г/сек.\nт/год", "г / с | т/г", "г/с т/год",
                                   "г/с\nт / год", "г/сек\nт/год"])
def test_correct_units(units,continued):
    assert not conflict(units,continued=continued)


@pytest.mark.parametrize("continued", [False, True])
@pytest.mark.parametrize("units", ["мг/с\nкг/год","мг / с\nт/год","г/с\nкг / год","т/год\nг/с",
                                   "кг/ч | т/год", "мг/\nс\nкг/\nгод","мг\n/\nс\nкг\n/\nгод",
                                   "Графа 3.1 мг/с\nГрафа 3.2 кг/год","мкг/с","mg/s t/year",
                                   "г/год","т/сутки","т/ч","г/с\nг/с\nкг/год"])
def test_conflicting_columns(units,continued):
    assert conflict(units,continued=continued)


@pytest.mark.parametrize("intro", ["Масса отходов в кг/год", "См. отдельный расход газа, кг/ч",
                                   "Сведения о другом участке\nмг/с\nкг/год"])
def test_previous_page_outside_caption(intro):
    rows = em.scan_document([(1,intro,False),(2,BODY,False)])["rows"]
    assert len(rows)==1 and not rows[0].get("unit_conflict")


@pytest.mark.parametrize("format",["LF","CRLF","space","nbsp"])
def test_pdf_order_and_count(format):
    separator={"LF":"\n","CRLF":"\r\n","space":" ","nbsp":"\xa0"}[format]
    text=ix._page_text(BODY.replace("\n",separator))
    assert ix._matches_page(text,[ITEM])
    assert not ix._matches_page(text,[ITEM,ITEM])
    assert ix._matches_page(text+"\n"+text,[ITEM,ITEM])


@pytest.mark.parametrize("change", ["0,1200\n0,2900","−0,1000\n0,2000","-0,1000\n0,2000",
                                    "− 0,1000\n0,2000","0,1000\n-0,2000","0,1000\n0,2001",
                                    "0,1000\n3\n0,2000","0,2000\n0,1000","0,10001\n0,2000",
                                    "0,1000\nИтого\n0,2000","0,1000\n0304 Азот\n0,2000",
                                    "0,1000E-08\n0,2000E-08","0,1000E\xad08\n0,2000E\xad08"])
def test_wrong_values_not_matched_against_totals(change):
    altered=NUM.replace("0,1000\n0,2000",change)
    assert not ix._matches_page(ix._page_text(altered+"\nВсего веществ : 1\n0,1000\n0,2000"),[ITEM])


@pytest.mark.parametrize("sign",["-", "\xad", "−"])
def test_pdf_exponent(sign):
    text=NUM.replace("0,1000\n0,2000", f"1,0E{sign}08\n2,0E{sign}08")
    assert ix._matches_page(ix._page_text(text),[dict(ITEM,g_s_text="1,0E-08",t_year_text="2,0E-08")])


def test_pdf_units_and_criterion():
    assert not ix._matches_page(ix._page_text(BODY.replace("г/с\nт/год","мг/с\nкг/год")),[ITEM])
    assert not ix._matches_page(ix._page_text(NUM.replace("0,2\n3\n0,1000\n0,2000","0,1000\n3\n0,2000\n0,2310")),[ITEM])


def test_pdf_annual_summary():
    row=dict(ITEM,g_s_text=None)
    for symbol in ["-", "—", ""]:
        assert ix._matches_page(ix._page_text(NUM.replace("0,1000",symbol)),[row])
    assert not ix._matches_page(ix._page_text(NUM),[row])


@pytest.mark.parametrize("fault", ["bad_upload","double","wrong_file","running","error","bad_cache",
                                   "short","tampered","foreign","wrong_page","different","no_source","incomplete"])
def test_broken_revision_never_writes_or_switches_index(case,monkeypatch,fault):
    case.upload.parent.mkdir(exist_ok=True,parents=True)
    case.upload.write_bytes(case.raw)
    c=case.corpus
    if fault=="bad_upload":case.upload.write_bytes(b"other")
    if fault=="double":c.payloads[1]["chunk_index"]=0
    if fault=="wrong_file":c.payloads[0]["file"]="other.pdf"
    if fault=="running":case.index["status"]="running"
    if fault=="error":case.info["error"]="incomplete"
    if fault=="short":case.info["chunks"]+=1
    if fault=="tampered":c.texts[0]+="!"
    if fault=="foreign":c.payloads[0]["project"]="Other"
    if fault=="wrong_page":c.payloads[0]["page_number"]=41
    if fault=="different":c.payloads[0]["doc_sha"]="a"*64
    if fault=="no_source":case.upload.rename(case.upload.with_suffix(".old"))
    if fault=="incomplete":case.index["total_chunks"]=999
    case.save()
    if fault=="bad_cache":case.cache.write_bytes(b"Not an index")
    vector=Mock(side_effect=AssertionError)
    monkeypatch.setattr(ix,"_vectors", vector)
    out=case.root/"out"
    out.mkdir(exist_ok=True)
    previous=out/"uprza_istochniki.csv"
    previous.write_bytes(b"previous")
    with pytest.raises(ix.ExportSourceError):
        export(case.project)
    assert previous.read_bytes()==b"previous" and not (out/"_архив_выгрузок").exists()
    vector.assert_not_called()


def test_original_text_preserved(case,monkeypatch):
    case.upload.parent.mkdir(exist_ok=True,parents=True)
    case.upload.write_bytes(case.raw)
    for r in case.corpus.payloads:r.pop("text",None)
    case.save()
    monkeypatch.setattr(ix,"_vectors",Mock(side_effect=AssertionError))
    def parse(chunks,names):
        assert [c["text"] for c in chunks] == case.corpus.texts
        assert names==[case.file]
        return [],{}
    _,data=ix.read(case.project,None,"OOS",None,parse)
    assert data["origin"]=="text"


def test_mid_read_change(case):
    case.upload.parent.mkdir(exist_ok=True,parents=True)
    case.upload.write_bytes(case.raw)
    def parse(chunks,names):
        case.upload.write_bytes(b"a different document")
        return [],{}
    with pytest.raises(ix.ExportSourceError, match="изменились"):
        ix.read(case.project,None,"OOS",None,parse)


def test_only_selected_volume():
    idx={"первый/Том 6.1.pdf":{"section":"OOS"},"второй/Том 6.1.pdf":{"section":"OOS"},
         "ООС Том 7.pdf":{"section":"POS"}}
    with pytest.raises(ix.ExportSourceError):ix._select(idx,set(),"OOS",None)
    assert ix._select(idx,{"первый/том 6.1.pdf"},"OOS",None)==["второй/Том 6.1.pdf"]
    assert ix._select(idx,set(),"OOS",["первый/Том 6.1.pdf"])==["первый/Том 6.1.pdf"]



@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    register_project(SAMPLE)
    def install(text=BODY+"\nИЗА № 7614, 7615\n"):
        def read(*a, **kw):
            name="Том 6.1.pdf"
            return em.collect_from_chunks([dict(file=name,loc="стр. 1",page_number=1,
                                                text=text,chunk_index=0)], [name])
        monkeypatch.setattr(em, "collect_from_index", read)
    install()
    return install


def test_api_keeps_export_separate_from_import(saved,monkeypatch):
    from app.gui import server
    query={"project": SAMPLE}
    assert not server.api_uprza(query,{})["last_export"]
    res=server.api_export({},dict(query,kind="uprza_out"))
    assert res["report"]["listed"]==1 and res["report"]["sources"]==2
    assert res["report"]["confirmed_pdf"]==0 and len(res["report"]["groups"])==1
    assert "report" not in res["paths"] and "revision" not in res["paths"]
    data=server.api_uprza(query,{})
    assert data["rows"]==[] and data["last_export"]["report"]==res["report"]
    for key, path in res["paths"].items():
        if isinstance(path,str):
            assert data["last_export"]["paths"][key]==path
            delivery.check_open(SAMPLE,path,res["revision"])
    with pytest.raises(ValueError):
        server.api_open({},dict(query,path=res["paths"]["zadanie"],expected_uprza="old"))


@pytest.mark.parametrize("target",["istochniki","vybrosy","zadanie","vybrosy_6.1_строительство"])
@pytest.mark.parametrize("mode",["delete","edit","lock"])
def test_handwritten_file(saved,monkeypatch,target,mode):
    first=export(SAMPLE)
    file=first[target]
    if mode=="delete":
        file.unlink()
    else:
        file.write_bytes(b"manual input")
    assert delivery.previous(SAMPLE)["unavailable"]
    with pytest.raises(ValueError):
        delivery.check_open(SAMPLE,first["zadanie"],first["revision"])
    if mode=="lock":
        replace=Path.replace
        def guarded(self, dst):
            if self==file:
                raise PermissionError
            return replace(self,dst)
        monkeypatch.setattr(Path,"replace",guarded)
    new=export(SAMPLE)
    delivery.check_open(SAMPLE,new[target],new["revision"])
    if mode=="lock":
        assert file.read_bytes()==b"manual input"
        assert new["busy"]==[file.name] and new[target].stem.endswith(" (2)")
        assert new[target]!=file
        if target!="zadanie":
            assert new[target].name in new["zadanie"].read_text("utf8")
        with pytest.raises(ValueError):
            delivery.check_open(SAMPLE,file,new["revision"])
    elif mode=="edit":
        assert any((file.parent/name).read_bytes()==b"manual input" for name in new["backups"])
    assert new[target].read_bytes()!=b"manual input"


@pytest.mark.parametrize("change",["answers.json","versions.json","index_state.json","uprza_export.json"])
def test_mark_stale_on_change(saved,change):
    result=export(SAMPLE)
    (result["zadanie"].parent.parent/change).write_text("{}","utf8")
    assert delivery.previous(SAMPLE)["unavailable"]
    with pytest.raises(ValueError):
        delivery.check_open(SAMPLE,result["zadanie"],result["revision"])


@pytest.mark.parametrize("text",["", "ИЗА № 7614, 7615"])
def test_cannot_replace_tables_by_empty_export(saved,text):
    first=export(SAMPLE)
    originals={p:p.read_bytes() for p in first.values() if isinstance(p,Path)}
    saved(text)
    with pytest.raises(ix.ExportSourceError, match="сохранена"):
        export(SAMPLE)
    assert all(p.read_bytes()==b for p,b in originals.items())
    delivery.check_open(SAMPLE,first["zadanie"],first["revision"])


@pytest.mark.parametrize("text",["", "ИЗА № 7614, 7615"])
def test_template_without_emissions(saved,text):
    saved(text)
    result=export(SAMPLE)
    report=result["report"]
    assert not report["groups"] and not report["rows"] and report["warning"]
    assert report["sources"]==(2 if text else 0)
    assert ("7614" in result["istochniki"].read_text("cp1251"))==bool(text)
    assert report["warning"] in result["zadanie"].read_text("utf8")


def test_outside_delivery_not_reused(saved,tmp_path):
    result=export(SAMPLE,tmp_path/"external")
    assert "revision" not in result and not delivery.previous(SAMPLE)


@pytest.mark.parametrize("field,value",[("key","../bad"),("name","answers.json"),("sha","no")])
def test_receipt_wrong_entry(saved,field,value):
    import json
    result=export(SAMPLE)
    path=result["zadanie"].parent.parent/"uprza_export.json"
    rec=json.loads(path.read_bytes())
    rec["entries"][0][field]=value
    path.write_text(json.dumps(rec),"utf8")
    assert delivery.previous(SAMPLE)["unavailable"]
