"""v0.62, проверяющий D («тихие падения»), корректировка томов: D-01 (незагруженный том), D-03 (перечень через
временный файл, битый перечень), D-04 (файл открыт в Word/Excel), D-02/D-05 (пометки не перепроверены).
Синтетика: маленькие тома через python-docx, ответы словарями — без моделей и сети."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
WAS = "Контроль за состоянием атмосферного воздуха, подземных и поверхностных вод нецелесообразен."


def _volume(path: Path, extra: str = "") -> Path:
    from docx import Document
    d = Document()
    d.add_paragraph("1. Общие положения")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph(WAS)
    if extra:
        d.add_paragraph(extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(path))
    return path


def _project(name, answers):
    from pmoos.paths import project_paths
    pp = project_paths(name)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


def _ans(num, tv, **kw):
    a = {"number": str(num), "status": "accepted", "remark": f"Том {tv[0] if tv else ''}. Уточнить формулировку.",
         "answer": "Формулировка уточнена.", "target_volumes": tv, "edit_location": f"Том {tv[0]}" if tv else "",
         "edit_was": WAS, "edit_shall": WAS[:-1] + ", с учётом требований законодательства.", "was_verified": True,
         "confidence": "high", "sources": []}
    a.update(kw)
    return a


def _vols(pp, toks, base=("6.1", "6.2", "6.3")):
    """Исходные тома во ВЫГРУЗКЕ + тома объекта в базе (index_state, как после индексации)."""
    st = pp["root"] / "index_state.json"
    if base and not st.exists():
        st.write_text(json.dumps({"status": "done", "files": {
            f"Раздел ООС_том {t}.pdf": {"section": "OOS", "status": "done", "chunks": 1} for t in base}},
            ensure_ascii=False), encoding="utf-8")
    cdir = pp["root"] / "corr_sources"
    return [_volume(cdir / f"Раздел ООС_том {t}.docx") for t in toks]


# ─────────────────────────── D-01: правка тома, которого нет среди загруженных ───────────────────────────
def test_d01_unloaded_volume_not_written_into_other_volume():
    from pmoos.output import docx_writer as DW
    pp = _project("Д01", [_ans(900, ["6.3"]), _ans(1, ["6.1"])])
    srcs = _vols(pp, ["6.1", "6.2"])                            # тома 6.3 нет
    pv = DW.preview_corrections("Д01", [str(s) for s in srcs])
    nums = {v["volume"]: [str(c["number"]) for c in v["changes"]] for v in pv["volumes"]}
    assert "900" not in nums["Раздел ООС_том 6.1.docx"]       # раньше: ЗАМЕНА в том 6.1
    assert nums["Раздел ООС_том 6.1.docx"] == ["1"]
    MISS = ("✗ том 6.3 не загружен — правка №900 не внесена, загрузите том; если том загружен под другим именем — "
            "переименуйте файл, чтобы в имени было «том 6.3»")
    assert pv["warnings"] == [MISS]
    outs, failed = DW.write_corrected_volumes("Д01", [str(s) for s in srcs])
    assert MISS in failed
    from docx import Document
    txt = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    assert "с учётом требований законодательства" in txt and txt.count("с учётом требований") == 1   # только №1
    rep = DW.last_report("Д01")
    assert rep["missing_volumes"][0]["volume"] == "6.3" and rep["missing_volumes"][0]["numbers"] == ["900"]
    rdoc = "\n".join(p.text for p in Document(rep["report_docx"]).paragraphs)
    assert "✗ том 6.3 не загружен" in rdoc
    from pmoos.output.changes_table import statuses_warning           # и строкой в ТАБЛИЦЕ изменений
    assert "✗ том 6.3 не загружен" in statuses_warning("Д01")


def test_d01_single_volume_and_no_target_as_before():
    from pmoos.output import docx_writer as DW
    pp = _project("Д01б", [_ans(900, ["6.3"]), _ans(2, [], edit_location="")])
    srcs = _vols(pp, ["6.1"])                                    # один том: раньше брал ВСЕ ответы
    pv = DW.preview_corrections("Д01б", [str(s) for s in srcs])
    nums = [str(c["number"]) for c in pv["volumes"][0]["changes"]]
    assert nums == ["2"]                                         # без тома-адресата — как раньше; №900 — нет
    assert pv["missing_volumes"][0]["numbers"] == ["900"]
    # Без номера в имени файла допустим только прежний ответ без адреса.
    from docx import Document
    d = Document(); d.add_paragraph(LONG); d.add_paragraph(WAS)
    plain = pp["root"] / "corr_sources2" / "ООС.docx"; plain.parent.mkdir(); d.save(str(plain))
    pv2 = DW.preview_corrections("Д01б", [str(plain)])
    assert [str(c["number"]) for c in pv2["volumes"][0]["changes"]] == ["2"]
    missing, = pv2["missing_volumes"]
    assert missing["numbers"] == ["900"] and missing["volume"] == "6.3" and missing["reason"] == "unrecognized"
    assert missing["text"] in pv2["warnings"] and "не внесен" in missing["text"]
    assert any("номер тома по имени файла «ООС.docx» не определён" in w for w in pv2["warnings"])


def test_d01_nums_short():
    from pmoos.output.docx_writer import _nums_short
    assert _nums_short(["4"] + [str(n) for n in range(50, 70)]) == "4, 50–69"
    assert _nums_short(["1", "2", "37.2", "5"]) == "1, 2, 37.2, 5"


# ─────────────────────────── D-03: перечень через временный файл; битый перечень ───────────────────────────
def test_d03_report_write_failure_reported_and_old_report_intact(monkeypatch):
    from pmoos.output import docx_writer as DW
    pp = _project("Д03", [_ans(1, ["6.1"])])
    srcs = _vols(pp, ["6.1"])
    DW.write_corrected_volumes("Д03", [str(s) for s in srcs])
    j = pp["out"] / "КОРР_финал-проверка.json"
    good = j.read_text(encoding="utf-8")
    assert json.loads(good).get("report_docx")                   # D-17: путь docx — в JSON (кнопка «Открыть отчёт»)
    real = Path.write_text

    def disk_full(self, data, *a, **k):
        if self.name.startswith("КОРР_финал-проверка") and self.suffix == ".json":
            with open(self, "w", encoding="utf-8") as f:
                f.write(data[: len(data) // 3])
            raise OSError(28, "No space left on device")
        return real(self, data, *a, **k)
    monkeypatch.setattr(Path, "write_text", disk_full)
    outs, failed = DW.write_corrected_volumes("Д03", [str(s) for s in srcs])
    monkeypatch.undo()
    assert any(f.startswith("⚠ перечень изменений не записан") and "No space left" in f for f in failed)
    assert j.read_text(encoding="utf-8") == good                 # прежний перечень цел (временный файл)
    assert not list(pp["out"].glob("*.tmp*"))
    assert DW.last_written_report("Д03").get("report_error")


def test_d03_broken_report_warns_in_deliverables():
    from pmoos.output import docx_writer as DW
    from pmoos.output.changes_table import statuses_warning
    from pmoos.output.answers_table import build_answers_table_docx
    pp = _project("Д03б", [_ans(1, ["6.1"])])
    srcs = _vols(pp, ["6.1"])
    DW.write_corrected_volumes("Д03б", [str(s) for s in srcs])
    j = pp["out"] / "КОРР_финал-проверка.json"
    j.write_text(j.read_text(encoding="utf-8")[:500], encoding="utf-8")   # обрыв посреди записи
    assert DW.last_report("Д03б").get("broken") is True
    assert "повреждён" in statuses_warning("Д03б")
    from docx import Document
    txt = "\n".join(p.text for p in Document(str(build_answers_table_docx("Д03б"))).paragraphs)
    assert "повреждён" in txt


# ─────────────────────────── D-04: файл открыт в Word ───────────────────────────
def _hold(path: Path):
    """Открыть файл так, как его держит Word: чтение-запись, другим — только чтение."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    h = k.CreateFileW(str(path), 0xC0000000, 1, None, 4, 0x80, None)
    assert h and h != wintypes.HANDLE(-1).value
    return lambda: k.CloseHandle(h)


@pytest.mark.skipif(os.name != "nt", reason="блокировка файла как в Word — только Windows")
def test_d04_locked_volume_skipped_others_and_report_written():
    from pmoos.output import docx_writer as DW
    pp = _project("Д04", [_ans(1, ["6.1"]), _ans(2, ["6.2"])])
    srcs = _vols(pp, ["6.1", "6.2"])
    DW.write_corrected_volumes("Д04", [str(s) for s in srcs])
    v2 = pp["out"] / "Раздел ООС_том 6.2_КОРР.docx"
    old2 = v2.stat().st_mtime_ns
    old_json = (pp["out"] / "КОРР_финал-проверка.json").stat().st_mtime_ns
    release = _hold(v2)
    try:
        outs, failed = DW.write_corrected_volumes("Д04", [str(s) for s in srcs])   # раньше: PermissionError на всё
    finally:
        release()
    assert [o.name for o in outs] == ["Раздел ООС_том 6.1_КОРР.docx"]
    assert any("Раздел ООС_том 6.2.docx" in f and "открыт в другой программе" in f for f in failed)
    assert v2.stat().st_mtime_ns == old2                          # том 6.2 цел, не смесь
    rep = DW.last_report("Д04")
    assert (pp["out"] / "КОРР_финал-проверка.json").stat().st_mtime_ns != old_json   # перечень записан
    assert [v.get("error", "")[:4] for v in rep["volumes"]][1] == "файл"
    from pmoos.output.changes_table import statuses_warning
    assert "Раздел ООС_том 6.2.docx не записан при последней корректировке" in statuses_warning("Д04")


@pytest.mark.skipif(os.name != "nt", reason="блокировка файла как в Excel — только Windows")
def test_d04_deliverables_each_file_separately():
    from pmoos.output.answers_table import build_deliverables
    pp = _project("Д04б", [_ans(1, ["6.1"])])
    build_deliverables("Д04б")
    t = pp["out"] / "ТАБЛИЦА_изменений.xlsx"
    g = pp["out"] / "ВЕДОМОСТЬ_недостающих_данных.xlsx"
    old_g = g.stat().st_mtime_ns
    release = _hold(t)
    try:
        errs: list = []
        out = build_deliverables("Д04б", errors=errs)
        with pytest.raises(RuntimeError, match="не обновлены"):
            build_deliverables("Д04б")
    finally:
        release()
    assert set(out) == {"answers_docx", "answers_xlsx", "gaps"}    # ВЕДОМОСТЬ после ТАБЛИЦЫ — всё равно записана
    assert g.stat().st_mtime_ns != old_g
    assert len(errs) == 1 and "ТАБЛИЦА_изменений.xlsx" in errs[0] and "открыт в другой программе" in errs[0]


@pytest.mark.skipif(os.name != "nt", reason="блокировка файла как в Word — только Windows")
def test_d04_locked_report_docx_reported():
    from pmoos.output import docx_writer as DW
    pp = _project("Д04в", [_ans(1, ["6.1"])])
    srcs = _vols(pp, ["6.1"])
    DW.write_corrected_volumes("Д04в", [str(s) for s in srcs])
    release = _hold(pp["out"] / "КОРР_финал-проверка.docx")
    try:
        outs, failed = DW.write_corrected_volumes("Д04в", [str(s) for s in srcs])
    finally:
        release()
    assert outs and any("перечень изменений не записан" in f and "КОРР_финал-проверка.docx" in f for f in failed)
    rep = DW.last_report("Д04в")                                  # JSON записан, без ссылки на неписаный docx
    assert "report_docx" not in rep and "открыт в другой программе" in rep["report_error"]


# ─────────────────────────── D-02/D-05: пометки не перепроверены ───────────────────────────
FAKE = " Согласно письму Минприроды России от 01.02.2031 № 99-99/9999 площадь составляет 123,45 га."


def test_d02_edit_without_volumes_warns_and_marks():
    from pmoos.pipeline.block1_answers import edit_answer, load_answers
    from pmoos.output.answers_table import review_flags, _answer_body
    _project("Д02", [_ans(1, ["6.1"], sources=[{"file": "ПЗ.pdf", "loc": "стр. 1", "snippet": "площадь участка"}])])
    a = edit_answer("Д02", "1", {"edit_shall": WAS[:-1] + "." + FAKE})
    assert any("не загружены" in w for w in a["warnings"])
    cur = load_answers("Д02")["answers"][0]
    assert cur.get("flags_stale") is True
    fl = review_flags(cur, any_status=True)
    assert "пометки не перепроверены" in fl
    assert "ссылки/реквизиты без источника" in fl                # сверка с источниками ответа выполнена
    assert "[⚠ нет в источниках]" in _answer_body(cur)


def test_d02_recheck_failure_visible(monkeypatch):
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline.block1_answers import edit_answer, load_answers
    from pmoos.output.answers_table import review_flags
    pp = _project("Д02б", [_ans(1, ["6.1"])])
    _vols(pp, ["6.1"])
    monkeypatch.setattr(V, "_reflag", lambda *a, **k: (_ for _ in ()).throw(IndexError("list index out of range")))
    a = edit_answer("Д02б", "1", {"edit_shall": WAS[:-1] + "." + FAKE})
    assert any("не перепроверены" in w and "list index" in w for w in a["warnings"])
    cur = load_answers("Д02б")["answers"][0]
    assert "пометки не перепроверены" in review_flags(cur, any_status=True)
    import app.gui.server as S
    row = S.api_answers({"project": "Д02б"}, None)["answers"][0]
    assert row["flags_stale"] is True and "пометки не перепроверены" in row["review_flags"]


def test_d02_deliverables_recheck_stale_and_reverify_clears():
    from pmoos.pipeline.block1_answers import edit_answer, load_answers, reverify_answers_locked
    from pmoos.output.answers_table import build_deliverables, review_flags
    pp = _project("Д02в", [_ans(1, ["6.1"]), _ans(2, ["6.1"])])
    edit_answer("Д02в", "1", {"edit_shall": WAS[:-1] + "." + FAKE})        # томов ещё нет
    assert load_answers("Д02в")["answers"][0].get("flags_stale")
    _vols(pp, ["6.1"])                                                     # тома загрузили
    build_deliverables("Д02в")                                             # перед сборкой — перепроверка
    cur = load_answers("Д02в")["answers"][0]
    assert not cur.get("flags_stale") and cur.get("flags_rechecked_at")
    assert "пометки не перепроверены" not in review_flags(cur, any_status=True)
    edit_answer("Д02в", "2", {"edit_shall": "Новый текст."})
    pa = load_answers("Д02в")
    pa["answers"][1]["flags_stale"] = True
    pp["answers"].write_text(json.dumps(pa, ensure_ascii=False), encoding="utf-8")
    reverify_answers_locked("Д02в")                                        # «Проверить размещение» снимает отметку
    assert not load_answers("Д02в")["answers"][1].get("flags_stale")


def test_d05_server_reports_reverify_error(monkeypatch):
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    pp = _project("Д05", [_ans(1, ["6.1"])])
    _vols(pp, ["6.1"])
    monkeypatch.setattr(B, "reverify_answers_locked", lambda p: (_ for _ in ()).throw(RuntimeError("том не читается")))
    monkeypatch.setattr("pmoos.pipeline.volumes.reverify_answers",
                        lambda p, rows: (_ for _ in ()).throw(RuntimeError("том не читается")))
    r = S.api_corr_write({}, {"project": "Д05"})
    assert r["reverify_error"] == "том не читается"
    pv = S.api_corr_preview({}, {"project": "Д05"})
    assert pv["reverify"]["error"] == "том не читается"
    assert not pv["volumes"] and "Д05" not in S._placement_previews
    html = (Path(S.__file__).with_name("index.html")).read_text(encoding="utf-8")
    assert "r.reverify && r.reverify.error" in html and "r.reverify_error" in html
