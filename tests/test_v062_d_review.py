"""v0.62, доработка ветки D по независимой проверке R_D: R-D-01/02 (номер тома по имени файла — только из томов объекта;
неопознанные имена — предупреждение; ответ опознанного тома в чужой опознанный том не идёт; адрес из «где править»),
R-D-03 (ТАБЛИЦА изменений при частичной записи), R-D-04 (правка без томов — пометки только у добавленного),
R-D-05 (answers.json.bak через временный файл), R-D-06 (предупреждения размещения не переходят в другой объект)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
WAS = "Контроль за состоянием атмосферного воздуха, подземных и поверхностных вод нецелесообразен."
BASE = ("6.1", "6.2", "6.3")


def _volume(path: Path) -> Path:
    from docx import Document
    d = Document()
    d.add_paragraph("1. Общие положения")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph(WAS)
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(path))
    return path


def _project(name, answers, base=BASE):
    from pmoos.paths import project_paths
    pp = project_paths(name)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    (pp["root"] / "index_state.json").write_text(json.dumps({"status": "done", "files": {
        f"Раздел ООС_том {t}.pdf": {"section": "OOS", "status": "done", "chunks": 1} for t in base}},
        ensure_ascii=False), encoding="utf-8")
    return pp


def _ans(num, tv, **kw):
    a = {"number": str(num), "status": "accepted", "remark": "Уточнить формулировку.", "answer": "Уточнено.",
         "target_volumes": tv, "edit_location": f"Том {tv[0]}" if tv else "", "edit_was": WAS,
         "edit_shall": WAS[:-1] + ", с учётом требований законодательства.", "was_verified": True,
         "confidence": "high", "sources": []}
    a.update(kw)
    return a


def _plan(pp, project, names):
    from pmoos.output import docx_writer as DW
    srcs = [_volume(pp["root"] / "corr_sources" / n) for n in names]
    pv = DW.preview_corrections(project, [str(s) for s in srcs])
    return {v["volume"]: sorted(str(c["number"]) for c in v["changes"]) for v in pv["volumes"]}, pv


# ─────────────────────────── R-D-01: лишнее число в имени файла ───────────────────────────
@pytest.mark.parametrize("name", ["ООС_корр_от_15.11.2026.docx", "ООС (ред. 2.1).docx", "717-23-ООС1.1.docx"])
def test_rd01_single_file_odd_number_not_worse_than_main(name):
    pp = _project("РД01", [_ans(1, ["6.1"]), _ans(2, ["6.2"]), _ans(3, ["6.3"])])
    got, pv = _plan(pp, "РД01", [name])
    assert got[name] == []
    assert [(m["volume"], m["numbers"]) for m in pv["missing_volumes"]] == [
        ("6.1", ["1"]), ("6.2", ["2"]), ("6.3", ["3"])]
    assert all(m["reason"] == "unrecognized" and m["text"] in pv["warnings"] for m in pv["missing_volumes"])
    assert any(f"номер тома по имени файла «{name}» не определён" in w for w in pv["warnings"])


def test_rd01_missing_text_says_how_to_rename():
    pp = _project("РД01б", [_ans(1, ["6.1"]), _ans(3, ["6.3"])])
    _got, pv = _plan(pp, "РД01б", ["Раздел ООС_том 6.1.docx", "Раздел ООС_том 6.2.docx"])
    assert pv["warnings"] == ["✗ том 6.3 не загружен — правка №3 не внесена, загрузите том; если том загружен под "
                              "другим именем — переименуйте файл, чтобы в имени было «том 6.3»"]


# ─────────────────────────── R-D-02: часть имён не опознана; адрес из «где править» ───────────────────────────
def test_rd02_mixed_names_no_foreign_recognized_volume_and_warning():
    pp = _project("РД02", [_ans(1, ["6.1"]), _ans(2, ["6.2"]), _ans(3, ["6.3"]), _ans(4, [], edit_location="")])
    got, pv = _plan(pp, "РД02", ["Том 6.1 ООС.docx", "ООС-2.docx"])
    assert got["Том 6.1 ООС.docx"] == ["1", "4"]                # без адреса — в первый файл, как раньше
    assert got["ООС-2.docx"] == []
    assert [(m["volume"], m["numbers"]) for m in pv["missing_volumes"]] == [("6.2", ["2"]), ("6.3", ["3"])]
    assert all(m["reason"] == "unrecognized" and m["text"] in pv["warnings"] for m in pv["missing_volumes"])
    assert any("номер тома не определён по имени файла «ООС-2.docx»" in w for w in pv["warnings"])


def test_rd02_address_from_edit_location_when_no_target_volumes():
    pp = _project("РД02б", [_ans(9001, [], edit_location="Том 6.3, п. 2.1.4"), _ans(1, ["6.1"])])
    got, pv = _plan(pp, "РД02б", ["Раздел ООС_том 6.1.docx", "Раздел ООС_том 6.2.docx"])
    assert "9001" not in got["Раздел ООС_том 6.1.docx"] and got["Раздел ООС_том 6.1.docx"] == ["1"]
    assert pv["missing_volumes"][0]["volume"] == "6.3" and pv["missing_volumes"][0]["numbers"] == ["9001"]


def test_rd02_write_reports_unrecognized_as_warning_not_failure():
    from pmoos.output import docx_writer as DW
    pp = _project("РД02в", [_ans(1, ["6.1"])])
    src = _volume(pp["root"] / "corr_sources" / "ООС (ред. 2.1).docx")
    outs, failed = DW.write_corrected_volumes("РД02в", [str(src)])
    from docx import Document
    out, = outs
    texts = [p.text for p in Document(out).paragraphs]
    assert WAS in texts and _ans(1, ["6.1"])["edit_shall"] not in texts
    rep = DW.last_report("РД02в")
    missing, = rep["missing_volumes"]
    assert missing["volume"] == "6.1" and missing["numbers"] == ["1"] and missing["reason"] == "unrecognized"
    assert failed == [missing["text"]] and "не внесен" in failed[0]
    assert len(rep["warnings"]) == 1 and "не определён" in rep["warnings"][0]
    from pmoos.output.changes_table import statuses_warning
    assert "не определён" in statuses_warning("РД02в")


# ─────────────────────────── R-D-03: ТАБЛИЦА изменений при частичной записи ───────────────────────────
def test_rd03_partial_write_rows_per_volume_with_reason():
    from pmoos.output import docx_writer as DW
    from pmoos.output.changes_table import changes_rows
    multi = _ans(1, ["6.1", "6.2", "6.3"], edit_location="Том 6.1, 6.2, 6.3, п. 4.4")
    pp = _project("РД03", [multi, _ans(2, ["6.2"])])
    srcs = [_volume(pp["root"] / "corr_sources" / "Раздел ООС_том 6.1.docx")]      # 6.2 и 6.3 не загружены
    DW.write_corrected_volumes("РД03", [str(s) for s in srcs])
    rows = [r for r in changes_rows("РД03") if r["number"] in ("1", "2")]
    by = {(r["number"], r["volume"]): r["vol_status"] for r in rows}
    assert set(by) == {("1", "6.1"), ("1", "6.2"), ("1", "6.3"), ("2", "6.2")}   # раньше: №1 одной строкой «6.1…»
    assert by[("1", "6.1")].startswith("в томе:") and "не загружен" not in by[("1", "6.1")]
    assert by[("1", "6.2")] == "в томе: ✗ том 6.2 не загружен — правка не внесена"
    assert by[("2", "6.2")] == "в томе: ✗ том 6.2 не загружен — правка не внесена"


@pytest.mark.skipif(os.name != "nt", reason="блокировка файла как в Word — только Windows")
def test_rd03_busy_volume_status_and_report_not_no_edits():
    import ctypes
    from ctypes import wintypes
    from pmoos.output import docx_writer as DW
    from pmoos.output.changes_table import changes_rows
    pp = _project("РД03б", [_ans(1, ["6.1", "6.2"], edit_location="Том 6.1, 6.2"), _ans(2, ["6.2"])], base=("6.1", "6.2"))
    srcs = [_volume(pp["root"] / "corr_sources" / f"Раздел ООС_том {t}.docx") for t in ("6.1", "6.2")]
    DW.write_corrected_volumes("РД03б", [str(s) for s in srcs])
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    h = k.CreateFileW(str(pp["out"] / "Раздел ООС_том 6.2_КОРР.docx"), 0xC0000000, 1, None, 4, 0x80, None)
    try:
        DW.write_corrected_volumes("РД03б", [str(s) for s in srcs])
    finally:
        k.CloseHandle(h)
    by = {(r["number"], r["volume"]): r["vol_status"] for r in changes_rows("РД03б") if r["number"] in ("1", "2")}
    assert by[("1", "6.2")].startswith("в томе: ✗ том не записан — файл «Раздел ООС_том 6.2_КОРР.docx» открыт")
    assert by[("2", "6.2")].startswith("в томе: ✗ том не записан")
    from docx import Document
    txt = "\n".join(p.text for p in Document(str(pp["out"] / "КОРР_финал-проверка.docx")).paragraphs)
    assert "⚠ Том не записан: файл «Раздел ООС_том 6.2_КОРР.docx» открыт" in txt
    html = (Path(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    panel = html.split("function renderCorrReport(", 1)[1].split("function inspectChange(", 1)[0]
    assert 'esc(v.error)' in panel and "правок нет" not in panel.lower()


# ─────────────────────────── R-D-04: правка без томов — только добавленное ───────────────────────────
def test_rd04_edit_without_volumes_flags_only_added_text():
    from pmoos.pipeline.block1_answers import edit_answer, load_answers
    old_shall = ("Расчёт выполнен по программе «АТП-Эколог» (версия 3.10.20), объём стока 27 м3, "
                 "Министерство жилищно-коммунального хозяйства РСФСР.")
    a0 = _ans(13, ["6.1"], edit_shall=old_shall, already_in_volume=True, no_change=False,
              sources=[{"file": "ПЗ.pdf", "loc": "стр. 1", "snippet": "площадь участка"}])
    _project("РД04", [a0], base=())
    edit_answer("РД04", "13", {"answer": "Уточнено, см. правку."})                    # текст ответа, «стало» прежнее
    cur = load_answers("РД04")["answers"][0]
    assert not cur.get("unsupported_numbers") and not cur.get("unsupported_entities")    # прежний текст — без пометок
    assert not cur.get("unsupported_entities_shall") and cur.get("already_in_volume") is True   # «уже есть» не снята
    edit_answer("РД04", "13", {"edit_shall": old_shall + " Площадь изъятия составляет 123,45 га."})
    cur = load_answers("РД04")["answers"][0]
    assert [x for x in cur.get("unsupported_numbers") or [] if "123" in str(x)]            # новое число — с пометкой
    assert not [x for x in cur.get("unsupported_numbers") or [] if str(x).startswith("27")]
    assert cur.get("already_in_volume") is True


# ─────────────────────────── R-D-05: answers.json.bak через временный файл ───────────────────────────
def test_rd05_backup_atomic(monkeypatch):
    import shutil
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import project_paths
    B._save("РД05", {"answers": [{"number": "1", "answer": "первый"}]})
    B._save("РД05", {"answers": [{"number": "1", "answer": "второй"}]})
    bak = project_paths("РД05")["answers"].with_name("answers.json.bak")
    good = bak.read_bytes()

    def half_copy(src, dst, *a, **k):                       # место кончилось посреди копии
        Path(dst).write_bytes(Path(src).read_bytes()[:20])
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(shutil, "copy2", half_copy)
    B._save("РД05", {"answers": [{"number": "1", "answer": "третий"}]})
    assert bak.read_bytes() == good                          # прежняя целая копия не испорчена
    assert not list(bak.parent.glob("answers.json.bak.*.tmp"))


# ─────────────────────────── R-D-06: предупреждения размещения — по объекту ───────────────────────────
def test_rd06_place_warn_reset_on_project_switch_and_volume_change():
    html = (Path(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)

    def body(fn):
        i = js.index(f"async function {fn}(")
        return js[i:js.index("\n}\n", i)]
    for fn in ("switchProject", "reloadProjects", "corrUpload"):
        assert 'window._placeWarn = ""' in body(fn), fn
    after_delete = body("renderExport").split('await api("corr_delete"', 1)[1]
    assert 'window._placeWarn = ""' in after_delete and 'window._placeMissing = {}' in after_delete


# ─────────────────────────── повторная проверка R_D: R-D-07, R-D-08 ───────────────────────────
def test_rd07_explicit_tom_counts_without_base():
    """Явный «том N.N» в имени — всегда, без сверки с базой: базы нет, принятые ответы только к 6.2 — в том 6.1 ни одной
    чужой правки, «✗ том 6.2 не загружен» (после первой доработки — «номер не определён» и 24 чужие правки)."""
    pp = _project("РД07", [_ans(3, ["6.2"]), _ans(27, ["6.2"])], base=())
    got, pv = _plan(pp, "РД07", ["Раздел ПД №6_ООС_том 6.1.docx"])
    assert got["Раздел ПД №6_ООС_том 6.1.docx"] == []
    assert len(pv["warnings"]) == 1 and pv["warnings"][0].startswith("✗ том 6.2 не загружен — правки №3, 27 не внесены")


def test_rd07_explicit_tom_taken_as_given():
    """«Том 6.1.1 ООС» — явный номер 6.1.1 (может быть книга тома): правки томов 6.1–6.3 не вносятся в него молча,
    а сообщение говорит, как назвать файл."""
    pp = _project("РД07б", [_ans(1, ["6.1"])])
    got, pv = _plan(pp, "РД07б", ["Том 6.1.1 ООС.docx"])
    assert got["Том 6.1.1 ООС.docx"] == []
    assert pv["warnings"] == ["✗ том 6.1 не загружен — правка №1 не внесена, загрузите том; если том загружен под "
                              "другим именем — переименуйте файл, чтобы в имени было «том 6.1»"]


def test_rd07_target_section_from_settings_iei():
    """Объект ИЭИ: тома целевого раздела в базе — раздел из настроек (target_section), а не «OOS»."""
    from pmoos.config import load_config
    cfg = load_config()
    cfg.set("target_section", "IEI")
    cfg.save()
    from pmoos.paths import project_paths
    pp = project_paths("РД07в")
    pp["answers"].write_text(json.dumps({"answers": [_ans(5, ["3.2"])]}, ensure_ascii=False), encoding="utf-8")
    (pp["root"] / "index_state.json").write_text(json.dumps({"status": "done", "files": {
        f"Раздел ПД №3_ИЭИ_том {t}.pdf": {"section": "IEI", "status": "done", "chunks": 1} for t in ("3.1", "3.2")}},
        ensure_ascii=False), encoding="utf-8")
    got, pv = _plan(pp, "РД07в", ["Том 3.1 ИЭИ.docx"])
    assert got["Том 3.1 ИЭИ.docx"] == []                        # правка тома 3.2 в том 3.1 не идёт
    assert pv["warnings"][0].startswith("✗ том 3.2 не загружен — правка №5 не внесена")
    # номер без слова «том»: опознаётся по томам ЦЕЛЕВОГО раздела в базе (IEI: 3.1, 3.2), а не по «OOS» (там пусто —
    # раньше «номер не определён», и правка тома 3.2 шла в файл тома 3.1)
    got2, pv2 = _plan(pp, "РД07в", ["ИЭИ-3.1.docx"])
    assert got2 == {"ИЭИ-3.1.docx": []} and pv2["warnings"][0].startswith("✗ том 3.2 не загружен")


def test_rd07_known_from_all_answers_not_only_accepted():
    """Номер без слова «том» опознаётся и по томам-адресатам НЕпринятых ответов (база ещё не собрана)."""
    pp = _project("РД07г", [_ans(1, ["6.1"]), _ans(2, ["6.2"], status="proposed")], base=())
    got, pv = _plan(pp, "РД07г", ["ООС_6.1.docx", "ООС_6.2.docx"])
    assert got == {"ООС_6.1.docx": ["1"], "ООС_6.2.docx": []} and pv["warnings"] == []


def test_rd08_number_with_unit_compared_with_unit():
    from pmoos.pipeline.block1_answers import _novol_in_old, _novol_norm
    old = _novol_norm("Том 6.1, п. 2.1.4; ширина 20 м; объём 27 м3 (стр. 2)")
    assert not _novol_in_old("2 м", old) and not _novol_in_old("2 га", old)     # «2» в старом тексте — не «2 м»
    assert _novol_in_old("27 м3", old) and _novol_in_old("20 м", old)
    assert _novol_in_old("2", old)                                                # число без единицы — как раньше
