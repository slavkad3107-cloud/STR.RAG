"""При возврате УПРЗА отделяем задание, справочные результаты и исправляемый каркас."""

import json
from pathlib import Path

import pytest
from docx import Document

from app.gui import server
from pmoos.output import calculation_guard, docx_writer, section_draft
from pmoos.output import uprza_emissions, uprza_import
from pmoos.paths import project_paths
from pmoos.projects import register_project


P = "Учебная трасса"
Q = dict(project=P, name="Расчёт.csv")


def result(number="1,000001", name="Азота диоксид", code="0301"):
    return f"Код;Вещество;Макс. доля ПДК\n{code};{name};{number}\n".encode()


def view():
    return server.api_uprza(Q, {})


def draft():
    doc = Document(section_draft.build_section_draft(P))
    paragraphs = "\n".join(p.text for p in doc.paragraphs)
    tables = [t for t in doc.tables if t.cell(0, 0).text == "Код ЗВ"]
    return paragraphs, [row.cells[-1].text for t in tables for row in t.rows[1:]]


@pytest.fixture()
def issue(monkeypatch):
    register_project(P)

    def create(value="0,1000"):
        def read(*a, **kw):
            title = (
                "Таблица 3.4. Перечень загрязняющих веществ при реконструкции\nЭтап 1\nКод\nНаименование\n"
            )
            text = (
                title
                + "г/с\nт/год\n0301 Азота диоксид\nПДК м/р 0,2\n3\n"
                + value
                + "\n0,2000\nВсего веществ : 1\n"
                + value
                + "\n0,2000\nИЗА № 7614, 7615\n"
            )
            name = "Том 6.1.pdf"
            return uprza_emissions.collect_from_chunks(
                [dict(file=name, loc="стр. 1", page_number=1, text=text, chunk_index=0)], [name]
            )

        monkeypatch.setattr(uprza_emissions, "collect_from_index", read)
        return server.api_export({}, dict(project=P, kind="uprza_out"))["revision"]

    return create


@pytest.mark.parametrize("value", ["1,000001", "1,004", "1,0000001", "1,234567891"])
def test_precision_and_reissue(issue, value):
    version = issue()
    server.api_uprza_import(dict(Q, export_revision=version, previous_revision="empty"), result(value))
    status = view()
    assert status["return_status"] == "linked" and len(status["exceedances"]) == 1
    text, numbers = draft()
    assert numbers == [value.replace(",", ".")] and numbers[0] + " ПДК" in text
    new = issue("0,1900")
    assert version != new and view()["return_status"] == "stale"
    assert draft()[1] == [] and view()["rows"] == status["rows"]
    with pytest.raises(RuntimeError, match="Выгрузка"):
        server.api_uprza_import(dict(Q, export_revision=version), result("0,4"))
    assert view()["rows"] == status["rows"]
    server.api_uprza_import(
        dict(Q, export_revision=new, previous_revision=status["import_revision"]), result("0,4")
    )
    assert view()["return_status"] == "linked" and draft()[1] == ["0.4"]


@pytest.mark.parametrize("change", ["answers", "versions", "index", "assignment", "result", "repeated"])
def test_changed_input_removes_current_values(issue, change):
    version = issue()
    server.api_uprza_import(dict(Q, export_revision=version), result())
    record = view()
    paths = project_paths(P)
    if change == "assignment":
        Path(record["last_export"]["paths"]["zadanie"]).write_text("Иное задание", "utf8")
    elif change == "result":
        (paths["out"] / record["file"]).write_bytes(result("0,1"))
    elif change == "repeated":
        assert issue() != version
    else:
        file = {"answers": "answers.json", "versions": "versions.json", "index": "index_state.json"}[change]
        (paths["root"] / file).write_text('{"answers":[]}', "utf8")
    assert view()["return_status"] == "stale"
    text, numbers = draft()
    assert "актуальные результаты УПРЗА" in text and not numbers


@pytest.mark.parametrize(
    "data",
    [
        result(name="Другое вещество"),
        result(code="0302"),
        result(name=""),
        result(number="1e-9999"),
        result(number="1,00000000000000001"),
        result() + "0301;Иное;0,2\n".encode(),
    ],
)
def test_bad_row_keeps_previous(issue, data):
    version = issue()
    server.api_uprza_import(Q, result())
    saved = view()
    assert saved["return_status"] == "reference"
    with pytest.raises(RuntimeError):
        server.api_uprza_import(dict(Q, export_revision=version), data)
    assert view()["rows"] == saved["rows"]
    assert view()["import_revision"] == saved["import_revision"]


def test_manual_and_legacy_returns(issue):
    server.api_uprza_import(Q, result("0,4"))
    saved = uprza_import.load_uprza_results(P)
    assert saved["rows"][0]["max_pdk"] == 0.4
    for _ in range(2):
        assert view()["return_status"] == "reference"
        text, numbers = draft()
        assert "Справочный импорт" in text and numbers == ["0.4"]
        saved.pop("binding", None)
        saved.pop("checksum", None)
        uprza_import.results_path(P).write_text(json.dumps(saved), "utf8")


def test_wrong_revision_and_second_point(issue):
    version = issue()
    data = result("0,800") + "0301;Азота диоксид (точка 2);1,6\n".encode()
    server.api_uprza_import(dict(Q, export_revision=version), data)
    assert view()["rows"][0]["max_pdk"] == 1.6
    with pytest.raises(RuntimeError, match="изменились"):
        server.api_uprza_import(dict(Q, previous_revision="empty"), result("0,2"))


def test_concurrent_change(issue, monkeypatch):
    server.api_uprza_import(Q, result("1,1"))
    revision = view()["import_revision"]
    parse = uprza_import.parse_uprza_file

    def changed(*args, **kw):
        items = parse(*args, **kw)
        (project_paths(P)["root"] / "answers.json").write_text('{"answers":[]}', "utf8")
        return items

    monkeypatch.setattr(uprza_import, "parse_uprza_file", changed)
    with pytest.raises(RuntimeError, match="изменились"):
        server.api_uprza_import(Q, result("0,2"))
    assert view()["import_revision"] == revision


@pytest.mark.parametrize(
    "before,after",
    [
        ("т", "т/год"),
        ("т", "т/сут"),
        ("г/с", "мг/с"),
        ("кг", "т"),
        ("м³", "м²"),
        ("мг/м³", "мг/л"),
        ("руб.", "руб./т"),
        ("м²", "га"),
    ],
)
def test_formula_unit_blocks_even_forced_word(before, after):
    expr = "Расчёт при строительстве для одного участка: 0,004 × 168 = 0,672 "
    old, new = expr + before + ".", expr + after + "."
    assert calculation_guard.loss(old, new)
    doc = Document()
    doc.add_paragraph(old)
    a = dict(
        number="61",
        status="accepted",
        remark="Уточнить показатель.",
        target_volumes=["6.3"],
        answer="Проверено.",
        was_verified=True,
        edit_was=old,
        edit_shall=new,
        edit_location="Том 6.3",
        force_apply={"6.3": True},
    )
    plan, ix = docx_writer.plan_corrections(doc, [a], "6.3")
    assert plan[0]["mode"] == "manual"
    assert docx_writer._apply_plan(doc, plan, ix, aux_doc=Document())["replace"] == 0
    assert doc.paragraphs[0].text == old


@pytest.mark.parametrize(
    "unit", ["мг/с (гр. 3.1)", "мг/с 3.1", "г/с²", "мг·с⁻¹", "кг в год", "тыс. т/год", "т/год × 10³"]
)
def test_explicit_incompatible_header(unit):
    lines = [(1, "Код"), (1, "Наименование"), (1, unit), (1, "0301 Азота диоксид")]
    assert uprza_emissions._unit_conflict(lines, 0, 3)


def test_tampered_measurement_not_confirmed(issue):
    server.api_uprza_import(dict(Q, export_revision=issue()), result("0,4"))
    data = uprza_import.load_uprza_results(P)
    data["rows"][0]["max_pdk"] = 0.6
    uprza_import.results_path(P).write_text(json.dumps(data), "utf8")
    assert view()["return_status"] == "stale"
    assert draft()[1] == []


def test_changed_during_collection_leaves_previous_files(issue, monkeypatch):
    issue()
    before = {f: Path(f).read_bytes() for f in view()["last_export"]["paths"].values() if isinstance(f, str)}
    original = uprza_emissions.collect_from_index

    def changed(*args, **kw):
        data = original(*args, **kw)
        (project_paths(P)["root"] / "answers.json").write_text('{"answers":[]}', "utf8")
        return data

    monkeypatch.setattr(uprza_emissions, "collect_from_index", changed)
    from pmoos.output.uprza_index import ExportSourceError

    with pytest.raises(ExportSourceError, match="изменились"):
        server.api_export({}, dict(project=P, kind="uprza_out"))
    assert all(Path(path).read_bytes() == old for path, old in before.items())


def test_ui_revision_and_explicit_choice(tmp_path):
    from test_v063_d_ui import _run

    out = _run(
        tmp_path,
        r"""
    P = "Трасса";
    showUprFiles=()=>{};
    _replies.uprza={rows:[{code:"0301",name:"Азот",max_pdk:1.000001}],
      exceedances:[{code:"0301",name:"Азот",max_pdk:1.000001}],
      import_revision:"prev",return_notice:"проверить редакцию",return_status:"stale",
      last_export:{revision:"version1",at:"12:00"}};
    await renderUprza();
    out.html=_el("tab5").innerHTML;
    const input=_el("uprInp");
    input.dataset={project:P,revision:"prev"};
    const link=_el("uprBind"); link.value="version1";
    _replies.uprza_import={rows:1,exceedances:[]};
    link.checked=false;
    await upUprza({name:"файл.csv"}, input);
    link.checked=true;
    await upUprza({name:"файл.csv"}, input);
    P="Другой";
    await upUprza({name:"файл.csv"}, input);
    out.log=_fetchLog.filter(x=>x.startsWith("/api/uprza_import?"));
    """,
    )
    assert "проверить редакцию" in out["html"] and out["html"].count("1.000001") == 2
    assert "В прежнем расчёте" in out["html"] and "uprBind" in out["html"]
    assert len(out["log"]) == 2
    assert all("previous_revision=prev" in row for row in out["log"])
    assert "export_revision" not in out["log"][0] and "export_revision=version1" in out["log"][1]
