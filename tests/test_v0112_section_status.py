"""Запуск, написанные подразделы и замечания к документу — разные показатели."""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from docx import Document

from app.gui import server
from pmoos.ingest.sections import target_name
from pmoos.paths import project_paths
from pmoos.pipeline import section_gen as gen, section_status as status
from test_v062_E_gen import GOOD, _env


@pytest.fixture
def pair(tmp_path, monkeypatch):
    project = "Проверка"
    retrieve = _env(tmp_path, monkeypatch, project)
    units = gen.form_units("OOS")[1:3]
    monkeypatch.setattr(gen, "form_units", lambda target: units)
    out = project_paths(project)["out"]
    out.mkdir(exist_ok=True)
    return project, retrieve, out


def run(pair, search=None, reply=GOOD):
    return gen.run_section_gen(pair[0], "OOS", retrieve=search or pair[1], chat=lambda *a, **k: reply,
                               object_type="линейный")


def view(pair):
    return server.api_gen_state({"project": pair[0]}, None)


def params(pair, data):
    return dict(project=pair[0], target="OOS", path=data["output"], expected_gen=data["document_sha256"])


@pytest.mark.parametrize("reply", ["empty", "no", "ok"])
def test_repeat_preserves_every_previous_document(pair, reply):
    project, search, folder = pair
    full = folder / f"ГЕНЕРАЦИЯ_OOS_{project}.docx"
    full.write_bytes(b"manual")
    for step in (1, 2):
        out = run(pair, (lambda q: []) if reply == "empty" else search,
                  "СТАТУС: НЕДОСТАТОЧНО — нужно: высотные отметки" if reply == "no" else GOOD)
        assert full.read_bytes() == b"manual" and out != full
        if step == 1:
            previous = out
            out.write_bytes(b"edit")
        else:
            assert out != previous and previous.read_bytes() == b"edit"
    state = view(pair)
    r = state["report"]
    assert state["output"] == str(out) and not state["legacy"]
    assert "Готово" not in gen.read_state(project)["message"]
    assert r["formed"] == (2 if reply == "ok" else 0)
    assert r["empty"] + r["formed"] == r["processed"] == 2 and r["failed"] == r["pending"] == 0
    assert sum(row["kind"] == "attachment" for row in r["rows"]) == 16
    assert any(row["label"] == "Список литературы" and row["kind"] == "gap" for row in r["rows"])
    if reply != "ok":
        assert "ЧЕРНОВИК_0-из-2" in out.name
        kind = "search" if reply == "empty" else "insufficient"
        entries = [row for row in r["rows"] if row["kind"] == kind]
        assert len(entries) == 2
        if reply == "no":
            assert "ИЭИ.pdf" in entries[0]["details"] and "38" in entries[0]["details"]
    text = "\n".join(p.text for p in Document(out).paragraphs)
    assert "Каждое утверждение снабжено" not in text and "Ведомость: что добавить" not in text


@pytest.mark.parametrize("stopped", [False, True])
def test_placeholder_survives_retry_without_erasing_original(pair, stopped):
    project, retrieve, folder = pair
    full = folder / f"ГЕНЕРАЦИЯ_OOS_{project}.docx"
    full.write_bytes(b"first")
    calls = []

    def interrupted(q):
        calls.append(q)
        if len(calls) == 1 and stopped:
            gen.stop_generation(project)
        if len(calls) == 2:
            interrupted.last_error = "Поиск временно недоступен"
        return []
    run(pair, interrupted)
    st = view(pair)
    assert st["status"] == ("paused" if stopped else "partial")
    r = st["report"]
    assert (r["formed"], r["empty"], r["pending"], r["failed"]) == (0, 1, int(stopped), int(not stopped))
    calls.clear()
    out = run(pair, lambda q: calls.append(q) or retrieve(q))
    assert len(calls) == 1 and out != full and full.read_bytes() == b"first"
    r = view(pair)["report"]
    assert (r["formed"], r["empty"], r["failed"], r["pending"]) == (1, 1, 0, 0)


def legacy(pair, wrong=False):
    project, _, folder = pair
    out = folder / f"ГЕНЕРАЦИЯ_OOS_{project}.docx"
    d = Document()
    d.add_heading(f"{target_name('OOS')} — проект раздела, сформированный ИИ ({'Другой' if wrong else project})", 0)
    a, b = gen.form_units("OOS")
    d.add_paragraph(f"{a['n']}. {a['title']}")
    d.add_paragraph("◈ ПОДРАЗДЕЛ НЕ СФОРМИРОВАН: ИИ счёл фрагменты недостаточными.")
    d.add_paragraph("Уже найдено в базе: Том.pdf стр. 128.")
    d.add_paragraph(f"{b['n']}. {b['title']}")
    d.add_paragraph("Подраздел сформирован ЧАСТИЧНО, пропуски помечены «◈ ВНЕСТИ».")
    row = d.add_table(rows=1, cols=2).rows[0]
    row.cells[0].text = "Ветер"
    row.cells[1].text = "◈ ВНЕСТИ: скорость"
    d.add_paragraph("Список литературы")
    d.add_paragraph("◈ ВНЕСТИ: перечень")
    d.add_paragraph("Приложения")
    d.add_paragraph("Приложение 1. Карта — ЗАРЕЗЕРВИРОВАНО.")
    d.save(out)
    gen.write_state(project, dict(target="OOS", done=2, total=2, status="done", message="Готово: 2 глав",
                                  output=str(Path("D:/старый/projects") / project / "out" / out.name)))
    return out


def test_relocated_legacy_report_from_docx_without_writes(pair, monkeypatch):
    out = legacy(pair)
    snapshot = [(p, p.stat().st_mtime_ns, p.read_bytes()) for p in (out, gen._state_path(pair[0]))]
    data = view(pair)
    assert data["legacy"] and data["output"] == str(out) and not data["message"]
    r = data["report"]
    assert (r["formed"], r["empty"]) == (1, 1)
    assert "Том.pdf стр. 128" in r["rows"][0]["details"]
    gaps = [row["details"] for row in r["rows"] if row["kind"] == "gap"]
    assert len(gaps) == 2 and "скорость" in gaps[0] and "перечень" in gaps[1]
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    assert server.api_open({}, params(pair, data)) == {"ok": True} and opened == [out.resolve()]
    assert all(p.stat().st_mtime_ns == stamp and p.read_bytes() == content for p, stamp, content in snapshot)


@pytest.mark.parametrize("bad", ["other", "missing", "corrupt", "foreign", "parent", "extension", "target", "mismatch"])
def test_invalid_word_is_not_available(pair, bad):
    out = legacy(pair, wrong=bad == "other")
    st = gen.read_state(pair[0])
    if bad == "missing":
        out.rename(out.with_suffix(".bak"))
    elif bad == "corrupt":
        out.write_bytes(b"invalid")
    elif bad == "foreign":
        st["output"] = str(out.parents[2] / "Другой" / "out" / out.name)
    elif bad == "parent":
        st["output"] = str(out.parent / ".." / pair[0] / "out" / out.name)
    elif bad == "extension":
        st["output"] += ".txt"
    elif bad == "target":
        st["target"] = "IEI"
    elif bad == "mismatch":
        st["done"] = 1
    gen.write_state(pair[0], st)
    data = view(pair)
    assert not data["output"] and data["warning"] and "report" not in data and not data["message"]


@pytest.mark.parametrize("change", ["document", "target", "state", "hash", "project", "path", "new", "report"])
def test_click_rechecks_file_and_state(pair, monkeypatch, change):
    out = run(pair)
    args = params(pair, view(pair))
    assert args["expected_gen"] == hashlib.sha256(out.read_bytes()).hexdigest()
    if change == "document":
        # Даже при совпадении размера и времени модификации на диске.
        info = out.stat()
        out.write_bytes(b"_" * info.st_size)
        os.utime(out, ns=(info.st_atime_ns, info.st_mtime_ns))
    elif change == "state":
        gen._progress(pair[0], 2, 0, "поиск")
        assert "report" not in gen.read_state(pair[0]) and not view(pair)["output"]
    elif change == "new":
        run(pair)
    elif change == "report":
        st = gen.read_state(pair[0])
        st["report"]["empty"] = 2
        gen.write_state(pair[0], st)
    else:
        args[{"hash": "expected_gen"}.get(change, change)] = "Другой"
    monkeypatch.setattr(os, "startfile", lambda *_: pytest.fail("устаревший Word"), raising=False)
    with pytest.raises(ValueError):
        server.api_open({}, args)


def test_interface_survives_late_response_and_switch(tmp_path):
    if not shutil.which("node"):
        pytest.skip("нужен Node")
    html = (Path(__file__).parents[1] / "app/gui/index.html").read_text(encoding="utf-8")
    code = html[html.index("async function genStart()"):html.index("/* ── УПРЗА")]
    f = tmp_path / "run.js"
    f.write_text(r"""
let P="Первый", next, calls=[], els;
function mount() {
 els={genStart:{},genStop:{},genBox:{},tgt:{value:"OOS"},genOpen:{}};
}
const $=id=>els[id], esc=x=>String(x).replaceAll("<","&lt;"), err=e=>{throw e};
const api=async(n,b)=>n==="gen_state"?next:calls.push(b);
const data=p=>({status:"done",target:"OOS",output:p+".docx",document_sha256:p,
 report:{processed:31,total:31,formed:6,empty:25,failed:0,rows:[{kind:"gap",label:"Таблица",details:"<b>строка"}]}});
""" + code + r"""
(async()=>{
 mount();
 let finish;
 next=new Promise(resolve=>{finish=resolve});
 const pending=pollGen();
 P="Второй";mount();next=data(P);await pollGen();finish(data("Первый"));await pending;
 const click=$("genOpen").onclick, html=$("genBox").innerHTML;
 await click();
 $("tgt").value="IEI";await click();await pollGen();await click();
 $("tgt").value="OOS";next=new Promise(resolve=>{finish=resolve});
 const late=pollGen();next={status:"running",target:"OOS",total:31,done:7};await pollGen();
 finish(data(P));await late;await click();
 console.log(JSON.stringify({calls,html,start:$("genStart").disabled,end:$("genBox").innerHTML}));
})();
""", encoding="utf-8")
    res = subprocess.run(["node", str(f)], capture_output=True, timeout=30, check=True)
    out = json.loads(res.stdout.decode("utf-8"))
    assert out["calls"] == [dict(project="Второй", path="Второй.docx", expected_gen="Второй", target="OOS")]
    assert "С текстом 6" in out["html"] and "25" in out["html"] and "&lt;b>строка" in out["html"]
    assert out["start"] and "7/31" in out["end"] and "genOpen" not in out["end"]


@pytest.mark.parametrize("line", ["◈  ПОДРАЗДЕЛ НЕ СФОРМИРОВАН", "подраздел НЕ сформирован", ""])
def test_old_mark_format_and_missing_summary(pair, line):
    out = legacy(pair)
    d = Document(out)
    d.paragraphs[0].text = "ООС — проект раздела, сформированный ИИ (Проверка)"
    d.paragraphs[2].text = line
    d.save(out)
    st = view(pair)
    if line:
        assert st["report"]["empty"] == 1
    else:
        assert st["warning"] and not st["output"]


@pytest.mark.parametrize("body", [
    "◈ ВНЕСТИ: отметки подошвы насыпи, тип грунтов основания, подземные воды и состояние растительного покрова.",
    "ПОДРАЗДЕЛ НЕ СФОРМИРОВАН. Сведения о высотных отметках и рельефе территории отсутствуют.",
    "◈ ПОДРАЗДЕЛ НЕ СФОРМИРОВАН: найденных фрагментов недостаточно.\nНужные сведения: ведомость отметок."
])
def test_model_status_cannot_turn_placeholder_into_text(pair, body):
    run(pair, reply="СТАТУС: ДОСТАТОЧНО\n" + body)
    r = view(pair)["report"]
    assert r["empty"] == 2 and r["formed"] == 0


def test_partial_declared_in_initial_reply(pair):
    out = run(pair, reply="СТАТУС: ЧАСТИЧНО — нужно: отметки подошвы насыпи.\n" + GOOD.split("\n")[1])
    doc = "\n".join(p.text for p in Document(out).paragraphs)
    assert "отметки подошвы насыпи" in doc and "сформирован ЧАСТИЧНО" in doc
    report = view(pair)["report"]
    assert report["formed"] == 2 and report["empty"] == 0
    assert any("отметки подошвы насыпи" in r["details"] for r in report["rows"] if r["kind"] == "gap")


def test_six_different_cells_and_two_different_complexes(pair):
    d = Document()
    for i in range(3):
        t = d.add_table(2, 3)
        for j, v in enumerate(("Вещество", "Ставка платы", "Платежи")):
            t.cell(0, j).text = v
            t.cell(1, j).text = "Метан" if not j else "◈ ВНЕСТИ"
    text = "\n".join(f"Пусковой комплекс {i} (том 5.1.{i}). Площадка. ◈ ВНЕСТИ: площадь отвода." for i in (1, 3))
    r = status.report([dict(n="10.2", chapter="Плата", text=text, _tables=d.tables)], 1, [])
    assert [row["kind"] for row in r["rows"]] == ["gap"]
    gap = r["rows"][0]["details"]
    assert gap.count("◈ ВНЕСТИ") == 8
    for i in (1, 3):
        assert f"Пусковой комплекс {i}" in gap
    for i in range(1, 4):
        for j, label in ((2, "Ставка платы"), (3, "Платежи")):
            assert f"Таблица {i} в подразделе, строка 2, графа {j} «{label}»" in gap
    assert not gen._checks_of(dict(n="11.2", text="| Ветер | ◈ ВНЕСТИ: периодичность |"))


def test_nested_gap_preserves_both_parts():
    line = "Глубина промерзания почвы составляет ◈ ВНЕСТИ: показатель [◈ ВНЕСТИ: источник]."
    assert gen._gaps_of(dict(n="2.2", text=line)) == ["Подраздел 2.2: " + line]


def test_neighbor_complex_labels_do_not_merge():
    text = "\n".join(f"Для пускового комплекса {i} (протяжённость трассы {i} км):\n— ◈ ВНЕСТИ: мероприятия."
                     for i in (2, 3))
    r = status.report([dict(n="9.2", chapter="Отходы", text=text)], 1, [])
    details = r["rows"][0]["details"]
    assert details.count("◈ ВНЕСТИ") == 2
    for i in (2, 3):
        assert f"Для пускового комплекса {i}" in details


@pytest.mark.parametrize("skip", [False, True])
def test_first_form_was_eleven_complete_chapters(pair, skip):
    from pmoos.output.section_draft import CHAPTERS
    name = pair[0]
    out = pair[2] / f"ГЕНЕРАЦИЯ_OOS_{name}.docx"
    doc = Document()
    doc.add_heading(f"{target_name('OOS')} — проект раздела, сформированный ИИ ({name})", 0)
    for i, title in enumerate(CHAPTERS["OOS"], 1):
        if i == 7 and skip:
            continue
        doc.add_paragraph().add_run(f"{i}. {title}").bold = True
        if i in (4, 5, 6):
            doc.add_paragraph("1. Введение")
        doc.add_paragraph(f"Текст главы {i}. ◈ ВНЕСТИ: сведения.")
    doc.add_paragraph("Показатели проекта, использованные при генерации")
    doc.add_paragraph("Ведомость недостающих данных (◈ ВНЕСТИ)")
    doc.save(out)
    gen.write_state(name, dict(target="OOS", done=11, total=11, status="done", output=str(out)))
    state = view(pair)
    if skip:
        assert not state["output"] and state["warning"]
    else:
        assert state["report"]["formed"] == 11 and len(state["report"]["rows"]) == 11
