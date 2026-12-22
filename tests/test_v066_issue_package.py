"""Полный цикл отдельного комплекта без доступа к объектам пользователя."""
from io import BytesIO
import hashlib
import json
from pathlib import Path
import zipfile

from docx import Document
from openpyxl import load_workbook
import pytest

from app.gui import server
from pmoos.output import docx_writer as writer, issue_package as pack
from pmoos.paths import project_paths
from pmoos.projects import create_project


class Object:
    def __init__(self, names=("6.1",), **kwargs):
        self.name = "Сверка комплектов"
        create_project(self.name)
        self.paths = project_paths(self.name)
        self.out = self.paths["out"]
        self.out.mkdir(exist_ok=True)
        self.root = self.paths["root"] / "Комплекты"
        self.report = self.out / (writer._REPORT_NAME + ".json")
        self.before = "Данные предварительные."
        self.after = "Данные согласованы."
        self.sources = [dict(file="Условия.docx", loc="стр. 1", snippet=self.after)]
        self.seed_index()
        self.a = dict(number="7", remark="Уточните статус данных.", answer="Статус данных уточнён.",
                      status="accepted", sources=self.sources, edit_shall=self.after, edit_was=self.before, was_verified=True,
                      edit_location=", ".join(f"том {n}" for n in names), target_volumes=list(names))
        self.a.update(kwargs)
        self.data = dict(answers=[self.a], count=1)
        self.rep = dict(at="2026-01-01", release_id="sample", volumes=[], output_keys={}, source_keys={})
        for i, t in enumerate(names):
            f = self.out / f"Том {t}_КОРР_{i}.docx"
            doc = Document()
            doc.add_heading("Условия", 1)
            doc.add_paragraph(self.before)
            doc.add_paragraph("Сведения по створу.")
            doc.save(f)
            self.rep["output_keys"][f.name] = writer._file_key(f)
            row = dict(number="7", mode="manual", was=self.before, shall=self.after,
                       location="Том " + t, remark=self.a["remark"])
            self.rep["volumes"].append(dict(volume=f"Том {t}.docx", output=f.name, rows=[row]))
        self.save()

    def seed_index(self):
        """Для выпуска 0.67 одной ссылки недостаточно. Записываем реальный минимальный корпус."""
        from pmoos.ingest.chunking import deterministic_id
        from pmoos.retrieval.hybrid import HybridRetriever, _Corpus

        src = self.sources[0]
        name, loc, text = src["file"], src["loc"], src["snippet"]
        doc = Document()
        doc.add_paragraph(text)
        buf = BytesIO()
        doc.save(buf)
        self.original = buf.getvalue()
        sha = hashlib.sha256(text.encode()).hexdigest()
        payload = dict(project=self.name, file=name, file_name=name, section="OOS", loc=loc, page_number=1,
                       doc_sha=sha, chunk_index=0, text=text)
        corpus = _Corpus(ids=[deterministic_id(name, loc, "0", text)], texts=[text],
                         payloads=[payload], tokens=[text.lower().split()])
        HybridRetriever._write_corpus(self.paths["root"] / "bm25_corpus.pkl", corpus)
        self.info = dict(status="done", section="OOS", version="", chunks=1, doc_sha=sha,
                         raw_sha=hashlib.sha256(self.original).hexdigest())
        index = dict(status="done", files={name: self.info}, done_chunks=1)
        self.paths["index_state"].write_text(json.dumps(index), "utf-8")
        (self.paths["root"] / "content_sigs.json").write_text(json.dumps({name: {"doc_sha": sha}}), "utf-8")

    def save(self):
        self.paths["answers"].write_text(json.dumps(self.data), "utf-8")
        accepted = [a for a in self.data["answers"] if a["status"] in ("accepted", "edited")]
        keys = {a["number"]: writer._answers_key([a])[1] for a in accepted}
        self.rep.update(accepted_keys=keys, answers_key=writer._answers_key(accepted)[1])
        for v in self.rep["volumes"]:
            for row in v["rows"]:
                row["answer_key"] = keys.get(row["number"])
        self.report.write_text(json.dumps(self.rep), "utf-8")

    def call(self, action="inspect", view=None, **kw):
        args = dict(project=self.name, action=action, revision=(view or {}).get("revision"))
        return server.api_corr_issue({}, dict(args, **kw))

    def change(self, vi=0, revoke=False):
        rep = server.api_corr_report({"project": self.name}, None)
        v = rep["volumes"][vi]
        args = dict(project=self.name, release=rep["review_release"], volume_index=vi, volume=v["volume"],
                    revision=v["returned"]["revision"], row_index=0, number="7", comment="Сверил в Word.")
        if not v["returned"]["name"]:
            doc = Document(self.out / v["output"])
            doc.paragraphs[1].text = self.after
            buf = BytesIO()
            doc.save(buf)
            reply = server.api_corr_compare(dict(args, name="Сверка.docx"), buf.getvalue())
            args["revision"] = reply["report"]["volumes"][vi]["returned"]["revision"]
        server.api_corr_return({}, dict(args, action="revoke" if revoke else "accept",
                                       decision_revision=v["rows"][0].get("comparison", {}).get("decision_revision", 0)))

    def approve(self):
        initial = self.call()
        assert initial["answers"][0]["eligible"], initial
        return self.call("approve", initial, number="7", comment="=A1")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


def test_working_then_complete_and_previous_edition():
    f = Object()
    original = {p: p.read_bytes() for p in (f.paths["answers"], *f.out.iterdir())}
    view = f.call()
    assert not view["blocked"] and not view["ready"] and not view["answers"][0]["eligible"]
    first = f.call("build", view)
    work = Path(f.call("open", first, id=first["created"])["path"])
    assert "РАБОЧИЙ" in work.name and not list(work.rglob("*.zip"))
    f.change()
    with pytest.raises(ValueError, match="изменились"):
        f.call("build", first)
    approved = f.approve()
    assert approved["ready"] and approved["answers"][0]["complete"]
    saved = f.call("build", approved)
    folder = Path(f.call("open", saved, id=saved["created"])["path"])
    assert "СВЕРЕННЫЙ" in folder.name
    doc = folder / pack.DOCS / saved["volumes"][0]["filename"]
    assert Document(doc).paragraphs[1].text == f.after
    with zipfile.ZipFile(folder / pack.ARCHIVE) as z:
        assert len(z.namelist()) == 5 and z.read(doc.name) == doc.read_bytes()
        assert pack.RECORD not in z.namelist() and pack.CONTROL not in z.namelist()
    wb = load_workbook(folder / pack.CONTROL)
    assert wb.active["N3"].value == "=A1" and wb.active["N3"].data_type == "s"
    assert wb.active["J3"].value == f.after
    wb.close()
    back = f.call("restore", saved, id=first["created"])
    assert back["ready"] and back["history"][1]["active"] and back["history"][1]["warning"]
    revoked = f.call("revoke", back, number="7", comment="Нужна ещё одна сверка")
    assert not revoked["ready"] and not revoked["answers"][0]["complete"]
    assert folder.exists() and work.exists() and all(p.read_bytes() == b for p, b in original.items())


def test_each_address_must_be_accounted_for():
    f = Object(("6.1", "6.2"))
    f.change()
    v = f.call()
    assert [p["kind"] for p in v["answers"][0]["parts"]] == ["manual", "open"]
    with pytest.raises(ValueError):
        f.call("approve", v, number="7", comment="Согласовано")
    f.change(1)
    assert f.approve()["ready"]
    f.change(1, revoke=True)
    assert not f.call()["answers"][0]["complete"]
    f.change(1)
    assert f.call()["answers"][0]["eligible"] and not f.call()["ready"]


@pytest.mark.parametrize("extra", [{"force_apply": {"6.2": True}}, {"placements": {"6.2": {}}},
                                   {"target_volumes": ["6.1", "6.2"]},
                                   {"volume_edits": {"6.2": {"edit_shall": "Новое."}}}])
def test_unloaded_volumes_are_open(extra):
    f = Object(**extra)
    f.change()
    a = f.call()["answers"][0]
    assert not a["eligible"] and a["parts"][1]["token"] == "6.2" and a["parts"][1]["kind"] == "open"


def test_reject_stale_decisions_and_empty_comments():
    f = Object()
    f.change()
    prev = f.call()
    for c in ("   ", "a"*4001, "\x00"):
        with pytest.raises(ValueError):
            f.call("approve", prev, number="7", comment=c)
    current = f.approve()
    with pytest.raises(ValueError, match="изменились"):
        f.call("approve", prev, number="7", comment="Поздняя вкладка.")
    f.paths["versions"].write_text('{"groups": {}}', "utf-8")
    assert not f.call()["ready"]
    with pytest.raises(ValueError, match="изменились"):
        f.call("build", current)



@pytest.mark.parametrize("damage", ["deleted", "extra", "modified"])
def test_damage_blocks_restore_and_open_but_keeps_history(damage):
    f = Object()
    view = f.call("build", f.call())
    folder = f.root / view["history"][0]["label"]
    if damage == "deleted":
        (folder / pack.RECORD).unlink()
    else:
        (folder / (pack.CONTROL if damage == "modified" else "new.txt")).write_bytes(b"edited")
    v = f.call()
    assert not v["history"][0]["available"]
    for cmd in ("restore", "open"):
        with pytest.raises(ValueError):
            f.call(cmd, v, id=view["created"])


def test_open_older_when_live_report_is_stale():
    f = Object()
    first = f.call("build", f.call())
    f.report.write_text("{", "utf-8")
    stale = f.call()
    assert stale["blocked"] and not stale["ready"] and stale["history"][0]["available"]
    assert Path(f.call("open", stale, id=first["created"])["path"]).is_dir()
    with pytest.raises(ValueError):
        f.call("build", stale)


def test_state_failure_does_not_publish_partial_folder(monkeypatch):
    f = Object()
    first = f.call("build", f.call())

    def fail(*args):
        raise OSError("нет места")

    monkeypatch.setattr(pack, "_atomic_save", fail)
    with pytest.raises(OSError):
        f.call("build", first)
    assert f.call() == {k: v for k, v in first.items() if k != "created"}
    assert len(list(f.root.iterdir())) == 2 and not list(f.paths["root"].glob(".issue-*"))


def test_recheck_answers_before_publish(monkeypatch):
    f = Object()
    f.change()
    v = f.approve()
    build = pack.build_issue_documents

    def change(*args, **kw):
        built = build(*args, **kw)
        f.a.update(user_answer="Другое решение.")
        f.paths["answers"].write_text(json.dumps(f.data), "utf-8")
        return built

    monkeypatch.setattr(pack, "build_issue_documents", change)
    with pytest.raises(ValueError, match="изменились"):
        f.call("build", v)
    assert not f.call()["history"] and not list(f.paths["root"].glob(".issue-*"))


def test_partial_and_pdf_cannot_be_issued_as_complete():
    f = Object()
    f.data["partial"] = True
    f.rep["volumes"][0]["from_pdf"] = True
    f.save()
    f.change()
    view = f.call()
    card = view["answers"][0]
    assert card["parts"][0]["kind"] == "manual" and not card["eligible"]
    assert any("PDF" in flag for flag in card["flags"])
    assert not view["ready"] and len(view["warnings"]) >= 2


def test_auto_still_requires_specialist_and_explanation():
    f = Object()
    f.data["answers"].append(dict(number="8", remark="Требуется разъяснение.",
                                  answer="Работы предусмотрены в лесной зоне.", status="edited", sources=f.sources))
    f.data["count"] = 2
    v = f.rep["volumes"][0]
    file = f.out / v["output"]
    doc = Document(file)
    doc.paragraphs[1].text = f.after
    doc.save(file)
    f.rep["output_keys"][file.name] = writer._file_key(file)
    v["rows"][0].update(mode="replace", verified=True)
    f.save()
    partial = f.approve()
    assert not partial["ready"] and partial["answers"][0]["parts"][0]["kind"] == "auto"
    assert partial["answers"][1]["no_change"] and partial["answers"][1]["eligible"]
    approved = f.call("approve", partial, number="8", comment="Сверено.")
    assert approved["ready"] and f.call("build", approved)["history"][0]["ready"]


@pytest.mark.parametrize("text", ["Учтено.", "Внесены изменения в текст.", "Внесём изменения в раздел."])
def test_claim_without_evidence_is_never_an_explanation(text):
    f = Object()
    f.data["answers"].append(dict(number="8", remark="Требуется правка.", answer=text, status="accepted",
                                  sources=f.sources))
    f.data["count"] = 2
    f.save()
    assert not f.call()["answers"][1]["eligible"]


def test_bad_event_log_is_preserved():
    f = Object()
    f.change()
    f.approve()
    file = f.root / "state.json"
    tampered = file.read_text("utf-8").replace("=A1", "Другое решение")
    file.write_text(tampered, "utf-8")
    with pytest.raises(ValueError, match="журнал"):
        f.call()
    assert file.read_text("utf-8") == tampered



@pytest.mark.parametrize("extra", [{"attachments": ["Протокол измерений.docx"]},
                                   {"sources": []}, {"sources": [{"file": "Том", "snippet": "Цитата"}]},
                                   {"target_volumes": [], "edit_location": "Том 6.1 и том 6.2"}])
def test_unresolved_support_does_not_allow_approval(extra):
    f = Object(**extra)
    f.change()
    assert not f.call()["answers"][0]["eligible"]


def test_recover_after_process_stopped_at_rename(monkeypatch):
    f = Object()
    rename = Path.rename

    def stop_after_move(src, dst):
        moved = rename(src, dst)
        if src.name.startswith(".issue-"):
            raise InterruptedError("Имитация обрыва")
        return moved

    monkeypatch.setattr(Path, "rename", stop_after_move)
    with pytest.raises(InterruptedError):
        f.call("build", f.call())
    recovered = f.call()
    assert len(recovered["history"]) == 1
    assert recovered["history"][0]["available"] and recovered["history"][0]["active"]
    assert f.call() == recovered


def test_live_inputs_unavailable_keep_access_to_history(monkeypatch):
    f = Object()
    built = f.call("build", f.call())

    def unavailable(*a):
        raise PermissionError("Том занят")

    monkeypatch.setattr(pack, "_inputs", unavailable)
    view = f.call()
    assert view["blocked"] and view["history"][0]["available"]
    assert Path(f.call("open", view, id=built["created"])["path"]).is_dir()
    assert f.call("restore", view, id=built["created"])["blocked"]


def test_changed_requirement_with_same_number_preserves_old_decision_separately():
    from pmoos.ingest.remarks import Remark
    from pmoos.pipeline.block1_answers import _save_merged
    from pmoos.config import load_config
    f = Object()

    def upload(text):
        doc = Document()
        table = doc.add_table(rows=2, cols=2)
        for cell, value in zip(table._cells, ["№", "Замечание", "7", text]):
            cell.text = value
        buf = BytesIO()
        doc.save(buf)
        server.api_remarks_upload(dict(project=f.name, name="Замечания.docx"), buf.getvalue())

    upload(f.a["remark"])
    f.change()
    ready = f.approve()
    assert ready["ready"]
    other = "Представьте расчёт водопотребления."
    upload(other)
    assert f.call()["blocked"]
    with pytest.raises(ValueError):
        f.call("build", ready)
    new = dict(number="7", remark=other, status="proposed", answer="Требуется расчёт.")
    data = _save_merged(f.name, [Remark("7", other)], {"7": new}, load_config(), "линейный", partial=False)
    assert data["answers"] == [new] and data["superseded_answers"] == [f.a]
    assert not f.call()["ready"]


def test_new_source_file_identified_even_without_parsing(tmp_path):
    f = Object()
    directory = f.paths["remarks_dir"]
    directory.mkdir(exist_ok=True)
    file = directory / "Список.txt"
    file.write_text("Первый список", encoding="utf-8")
    f.data["remarks_file"] = {"name": file.name, "sha256": writer._file_key(file)}
    f.save()
    f.change()
    assert f.approve()["ready"]
    file.write_text("Другой список", encoding="utf-8")
    assert f.call()["blocked"]


@pytest.mark.parametrize("status", ["error", "empty", "skipped"])
def test_source_index_failure_requires_new_check(status):
    f = Object()
    f.change()
    assert f.approve()["ready"]
    f.paths["index_state"].write_text(json.dumps({"files": {"условия.docx": {"status": status}}}), "utf-8")
    v = f.call()
    assert not v["ready"] and not v["answers"][0]["eligible"]
    assert "Условия.docx" in v["answers"][0]["reason"]
    with pytest.raises(ValueError):
        f.call("approve", v, number="7", comment="Согласовано")
