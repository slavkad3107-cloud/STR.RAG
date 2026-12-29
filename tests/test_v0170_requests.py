"""Регрессии по вкладке загрузок и короткому запросу по шуму. Только учебные данные."""
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.ingest import uploads
from pmoos.output import noise_request as nr
from pmoos.paths import project_paths
from pmoos.projects import register_project


BOOK = "Раздел/ООС_Том 4.2.pdf"
SUBJECT = "Уточнить шум при совместной работе техники и нумерацию таблиц. "
ADDRESS = "Том 4.2, п.1 (лист 17; табл.2.7, табл.2.8)."
REMARK = SUBJECT + ADDRESS
ui = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    register_project("Учебный")
    target = project_paths("Учебный")["uploads"]
    target.mkdir(exist_ok=True)
    (target/"Первый.txt").write_bytes(b"x" * 2048)
    return target


def test_status_is_opt_in_and_does_not_rescan(folder, monkeypatch):
    q = dict(project="Учебный")
    assert "uploads" not in server.api_index_state(q, {})
    first = server.api_index_state(dict(q, uploads="-"), {})
    assert first["uploads"] == [dict(name="Первый.txt", kb=2)]
    monkeypatch.setattr(uploads, "list_uploads", lambda project: pytest.fail("Повторный обход"))
    assert "uploads" not in server.api_index_state(dict(q, uploads=first["upload_revision"]), {})


def test_cleanup_after_indexing(folder):
    project = "Учебный"
    first = server._upload_rows(project, "", dict(status="running"))
    before = folder.stat()
    (folder/"Первый.txt").unlink()
    # Завершение индексации требует перечитать даже при неизменной метке папки.
    import os
    os.utime(folder, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = server._upload_rows(project, first["upload_revision"], dict(status="done"))
    assert after["uploads"] == [] and after["upload_revision"] != first["upload_revision"]


@pytest.mark.parametrize("reason", ["folder", "io", "during"])
def test_failed_listing_cannot_cache_success(folder, monkeypatch, reason):
    if reason == "folder":
        folder.rename(folder.with_name("other"))
        folder.write_bytes(b"")
    else:
        def update(project):
            if reason == "io":
                raise OSError()
            folder.rename(folder.with_name("other"))
            folder.mkdir()
            return [dict(name="old", kb=2)]
        monkeypatch.setattr(uploads, "list_uploads", update)
    result = server._upload_rows("Учебный", "-", {})
    assert result["upload_warning"] and "uploads" not in result and "upload_revision" not in result


def test_older_poll_is_ignored_and_names_escaped(tmp_path):
    result = ui["_run"](tmp_path, r"""
    P="Учебный"; $("tab0").classList.contains=()=>true;
    let finish;
    _replies.index_state=()=>new Promise(resolve=>{finish=resolve;});
    const old=pollStates();
    while(!finish)await new Promise(r=>setTimeout(r,5));
    _replies.index_state={status:"done",uploads:[{name:"<Новый>",kb:3}],upload_revision:"fresh"};
    await pollStates();
    finish({status:"running",uploads:[{name:"Старый",kb:4}],upload_revision:"late"});
    await old;
    out.name=$("uploadRows").innerHTML;
    out.tag=$("uploadRows").dataset.revision;
    """)
    assert "Старый" not in result["name"] and "&lt;Новый&gt;" in result["name"]
    assert result["tag"] == "fresh"


def test_address_requires_noise_or_joint_result_labels():
    assert nr._address(REMARK, BOOK) == ("4.2", "1", "17", {"2.7", "2.8"})
    assert nr._address("Совместная работа машин, нумерация таблиц результатов. " + ADDRESS, BOOK)
    assert not nr._address(REMARK, "Том 4.3.pdf")


def test_immediate_return_after_saving_never_shows_old_requests(tmp_path):
    result = ui["_run"](tmp_path, r"""
    P="Учебный";
    const box=$("missBox"),versions=$("verBox"),pending=[];
    box.textContent="Старый запрос";versions.textContent="Старый том";
    api=async name=>new Promise(resolve=>pending.push(resolve));
    const first=loadMissingDocs(),second=loadMissingDocs(),older=loadVersions(),latest=loadVersions();
    out.before=[box.textContent,versions.textContent];
    pending[1]({items:[],warnings:["Уже исправлено"]});pending[3]({groups:[]});
    await Promise.all([second,latest]);
    pending[0]({items:[],warnings:["Старый запрос"]});pending[2]({groups:[{multi:true}]});
    await Promise.all([first,older]);
    out.after=box.textContent;
    out.choices=versions.innerHTML;
    """)
    assert all(value.startswith("Обновляю") for value in result["before"])
    assert "Уже исправлено" in result["after"] and "Старый запрос" not in result["after"]
    assert "data-vgroup" not in result["choices"]


@pytest.mark.parametrize("remark", [
    ADDRESS, "Совместная работа техники. " + ADDRESS, "Проверка шума. " + ADDRESS,
    SUBJECT + "Не " + ADDRESS, REMARK + " Том 5.2.", REMARK + " См. также табл. 4.",
    REMARK + " П.2 (лист 20, табл.2.7).", REMARK + " Пересчитать выбросы.",
    "Для I ПК. " + REMARK, "ПК-2. " + REMARK, "Пусковой комплекс 7. " + REMARK,
    "Для I и III ПК. " + REMARK, "Для РТ2. " + REMARK, "В расчётной точке 1. " + REMARK,
    REMARK + " Расчёт шума не нужен.", "ПК 4+20. " + REMARK,
])
def test_conflicting_context_requires_manual_review(remark):
    assert not nr._address(remark, BOOK)


def table(number="2.7", start=19, end=20):
    return dict(number=number, start=start, end=end, issues=[], status="match", warnings=[],
                caption="Таблица уровней шума при совместной работе")


def draft(tables, hits=None, page=19):
    hints = [dict(number=t["number"], page=t["start"], repeated=False) for t in tables]
    return nr._draft(nr._address(REMARK, BOOK), "IV", REMARK, page, dict(pages=30, tables=tables),
                     dict(tables=hints if hits is None else hits))


def test_continuation_does_not_pull_other_numbers():
    text = draft([table("2.8"), table("2.9")], page=20)
    for word in ("Том 4.2", "IV ПК", "лист 17", "PDF 19–20", "2.8", "каждого вида", "график",
                 "расчётную точку", "продолжительность", "до округления"):
        assert word in text
    assert "2.7" not in text and "2.9" not in text and len(text.splitlines()) == 1
    assert not draft([table("2.9")])
    assert not draft([table(), table()])


@pytest.mark.parametrize("change", [
    dict(status="unavailable"), dict(status="uncertain"), dict(issues=["Ошибка"]),
    dict(warnings=["Номер повторяется на стыке"]), dict(start=10), dict(end=31),
    dict(caption="Расчёт расхода топлива"), dict(start=20, end=20),
])
def test_no_ambiguous_request(change):
    assert not draft([dict(table(), **change)])


@pytest.mark.parametrize("pages", [[], [20], [19, 20], [19, 19]])
def test_require_unique_caption_at_start(pages):
    hits = [dict(number="2.7", page=p, repeated=len(pages) > 1) for p in pages]
    assert not draft([table()], hits)


@pytest.mark.parametrize("possible", [False, True])
def test_only_printed_levels_in_same_table(monkeypatch, possible):
    from pmoos.output import noise_individual
    monkeypatch.setattr(noise_individual, "consistent", lambda item: True)
    row = dict(ordinal="3", printed="26,1", relation="possible" if possible else "name",
               source=dict(value="33,6"))
    t = dict(table(), status="mismatch", individual=dict(rows=[row], point="РТ5", extra="41,8"))
    text = draft([t])
    assert ("26,1" in text) == ("41,8" in text) == possible
    assert "33,6" not in text and "РТ5" not in text
    t["individual"]["point"] = ""
    assert "26,1" not in draft([t])


def test_guard_keeps_report_on_error(monkeypatch):
    monkeypatch.setattr(nr, "_busy", lambda project: True)
    report = dict(tables=[table()])
    for q in ({}, dict(project="Учебный", shown_sha="x")):
        result = nr.guard(q, dict(remark=REMARK, target_volumes=["4.2"]), BOOK, "x")(report, b"")
        assert result is report and "noise_request" not in result
