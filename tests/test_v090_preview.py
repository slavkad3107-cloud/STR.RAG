"""Предпросмотр на копии. Настоящие DOCX и отдельный проект в каждом тесте."""
from io import BytesIO
from pathlib import Path
import runpy

import pytest
from docx import Document

from app.gui import server
from pmoos.output import docx_writer
from pmoos.paths import data_root, project_paths
from pmoos.pipeline import block1_answers as block, volumes

P = "Размещение"
Q = dict(project=P)
OLD = "На территории строительной площадки предусмотрен раздельный сбор отходов в закрытые контейнеры."
NEAR = "На территории строительной площадки предусмотрен раздельный сбор отходов в специальные емкости."
NEW = "На территории строительной площадки предусмотрен раздельный сбор отходов в маркированные закрытые контейнеры."
SIDE = "Работы проводятся в границах площадки по технологической карте в соответствии с проектной документацией."


def snapshot(root):
    return {f.relative_to(root): (f.read_bytes(), f.stat().st_mtime_ns) if f.is_file() else None
            for f in root.rglob("*")}


@pytest.fixture
def book(monkeypatch):
    monkeypatch.setattr(server, "_placement_previews", {})
    monkeypatch.setattr(volumes, "_PK_CACHE", {})
    root = project_paths(P)["root"]
    row = dict(number="31", remark="Уточнить раздельный сбор отходов на строительной площадке.",
               answer="Для раздельного сбора отходов на территории строительной площадки предусмотрены маркированные контейнеры.",
               target_volumes=["6.2"], status="accepted", edit_was=NEAR, edit_shall=NEW,
               edit_location="Том 6.2, п. 3.5.2", sources=[])
    block._save(P, dict(target="OOS", answers=[row]))
    doc = Document()
    doc.add_heading("Мероприятия по охране окружающей среды", 0)
    for _ in range(3):
        doc.add_paragraph(SIDE)
    doc.add_heading("3.5.2 Обращение с отходами строительства", 2)
    doc.add_paragraph(OLD)
    for _ in range(4):
        doc.add_paragraph(SIDE)
    buf = BytesIO()
    doc.save(buf)
    server.api_corr_upload(dict(Q, name="ООС том 6.2.docx"), buf.getvalue())
    return root


def request_for(plan):
    change = plan["volumes"][0]["changes"][0]
    assert not change.get("candidate_blocked")
    c = change["candidate"]
    return dict(Q, number="31", volume="6.2", revision=plan["answer_revisions"]["31"],
                mode=c.get("mode") or "replace", heading=c.get("heading") or "",
                text=c["text"], preview_id=plan["preview_id"])


def test_repeat_and_accept_only_last_view(book):
    before = snapshot(book)
    first, second = [server.api_corr_preview({}, Q) for _ in range(2)]
    assert first["volumes"] == second["volumes"]
    assert first["preview_checks"] == second["preview_checks"]
    one, two = request_for(first), request_for(second)
    assert one["text"] == two["text"] == OLD and one["preview_id"] != two["preview_id"]
    assert server.api_answers(Q, {})["answers"][0]["revision"] == two["revision"]
    for bad in (one, dict(two, preview_id=""), dict(two, text="Заменили абзац")):
        with pytest.raises(ValueError):
            server.api_corr_accept({}, bad)
    assert snapshot(book) == before
    server.api_corr_accept({}, two)
    assert block.load_answers(P)["answers"][0]["placements"]["6.2"]["was"] == OLD
    assert P not in server._placement_previews


@pytest.mark.parametrize("name", ["registry.json", "pk_scheme.json", "answers.json"])
def test_accept_rechecks_whole_basis(book, name):
    request = request_for(server.api_corr_preview({}, Q))
    if name == "answers.json":
        data = block.load_answers(P)
        data["answers"].append(dict(number="41", status="accepted", answer="Соседняя правка."))
        block._save(P, data)
    else:
        (book / name).write_text("{}", encoding="utf-8")
    before = snapshot(book)
    with pytest.raises(ValueError):
        server.api_corr_accept({}, request)
    assert snapshot(book) == before


def test_checked_copy_is_planned_without_overwriting_user_or_backup(book, monkeypatch):
    data = block.load_answers(P)
    data["answers"][0].update(user_answer="Мой текст", flags_stale=True,
                              volume_edits={"6.2": {"edit_shall": NEW}}, force_apply={"6.2": True})
    block._save(P, data)
    (book / "decisions.jsonl").write_text("{}\n", encoding="utf-8")
    before = snapshot(book)

    def verify(project, rows):
        rows[0].update(user_answer="Проверено", edit_was=OLD, was_verified=True, flags_stale=False)
        rows[0]["volume_edits"]["6.2"]["edit_shall"] = "Другой текст"
        rows[0]["force_apply"].clear()
        return dict(verified=1)

    def plan(project, sources, *, checked_data):
        a = checked_data["answers"][0]
        assert a["user_answer"] == "Проверено" and not a["flags_stale"]
        assert a["volume_edits"]["6.2"]["edit_shall"] == "Другой текст"
        return dict(volumes=[])

    monkeypatch.setattr(volumes, "reverify_answers", verify)
    monkeypatch.setattr(docx_writer, "preview_corrections", plan)
    result = server.api_corr_preview({}, Q)
    notes = result["preview_checks"]["31"]
    assert notes["was_verified"] and notes["suggestions"] == {
        "edit_was": OLD, "user_answer": "Проверено", "Том 6.2 · Стало": "Другой текст"}
    assert snapshot(book) == before
    assert block.load_answers(P) == data


def test_refresh_requires_exact_check_and_preserves_neighbour(book):
    data = block.load_answers(P)
    data["answers"][0].update(status="draft", flags_stale=True)
    other = dict(number="32", status="draft", flags_stale=True, answer="Соседняя карточка")
    data["answers"].append(other)
    block._save(P, data)
    before = snapshot(book)
    plan = server.api_corr_preview({}, Q)
    request = dict(Q, number="31", revision=plan["answer_revisions"]["31"], preview_id=plan["preview_id"],
                   check_token=plan["check_tokens"]["31"])
    for bad in (dict(request, preview_id=""), dict(request, check_token="подмена"),
                dict(request, number="32", revision=plan["answer_revisions"]["32"])):
        with pytest.raises(ValueError):
            server.api_save_check({}, bad)
        assert snapshot(book) == before
    server.api_save_check({}, request)
    first, second = block.load_answers(P)["answers"]
    assert not first.get("flags_stale") and first["status"] == "draft"
    assert second == other and not (book / "decisions.jsonl").exists()
    with pytest.raises(ValueError):
        server.api_save_check({}, request)


def test_failed_retry_forgets_manual_place(book, monkeypatch):
    request = request_for(server.api_corr_preview({}, Q))
    before = snapshot(book)

    def fail(project, rows):
        rows[0]["answer"] = "Ошибка после изменения копии"
        raise RuntimeError("Ошибка проверки цитат")

    monkeypatch.setattr(volumes, "reverify_answers", fail)
    plan = server.api_corr_preview({}, Q)
    assert plan["reverify"]["error"] == "Ошибка проверки цитат" and not plan["volumes"]
    with pytest.raises(ValueError):
        server.api_corr_accept({}, request)
    assert snapshot(book) == before


def test_pk_cache_does_not_hide_later_save(book, monkeypatch):
    def detected(project):
        return {"checked": True, "volumes": {"6.2": "1"}, "files": {}, "conflicts": []}
    monkeypatch.setattr(volumes, "detect_pk_scheme", detected)
    fp = book / volumes.PK_SCHEME_FILE
    before = snapshot(book)
    assert not fp.exists()
    assert server.api_corr_preview({}, Q)["volumes"]
    assert snapshot(book) == before
    assert P not in volumes._PK_CACHE
    assert volumes.pk_scheme(P)["volumes"]["6.2"] == "1"
    assert fp.exists()


def test_no_project_no_creation():
    with pytest.raises(FileNotFoundError):
        server.api_corr_preview({}, Q)
    assert not (data_root() / "projects" / P).exists()
    root = project_paths(P)["root"]
    with pytest.raises(FileNotFoundError):
        server.api_corr_preview({}, Q)
    assert not (root / "corr_sources").exists()


def test_pending_index_is_left_alone(book):
    fp = data_root() / "qdrant" / ".reindex-pending.json"
    fp.parent.mkdir(exist_ok=True)
    fp.write_bytes(b"{}")
    before = snapshot(book)
    with pytest.raises(RuntimeError, match="индекс"):
        server.api_corr_preview({}, Q)
    assert fp.read_bytes() == b"{}" and snapshot(book) == before


def test_duplicate_number_is_ambiguous(book):
    data = block.load_answers(P)
    data["answers"].append(dict(data["answers"][0], number=" 31 "))
    block._save(P, data)
    with pytest.raises(ValueError, match="повторяются"):
        server.api_corr_preview({}, Q)


def test_preview_shows_differences_without_replacing_editor(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result = run(tmp_path, """
      P="П";
      const base={number:"31",remark:"Р",status:"accepted",answer:"Мой текст",revision:"R",flags_stale:true};
      _replies.answers={project:P,answers:[base,{...base,number:"32",revision:"S"}]};
      await renderAnswers("31");
      _replies.corr_preview={preview_id:"A",check_tokens:{"31":"T"},answer_revisions:{"31":"R","32":"S"},stats:{manual:1},
        preview_checks:{"31":{suggestions:{user_answer:"<i>Иной текст</i>"},added:["Нет подтверждения"],
          cleared:["Старая пометка"],changes:["подтверждение цитаты"],was_verified:true,candidates:[]}},
        volumes:[{volume:"6.2",changes:[{number:"31",mode:"manual",placed:"вручную",
          candidate:{text:"Проверенный абзац"},candidate_blocked:"Не совпадает пункт"}]}]};
      await checkPlacement();
      out.html=_el("ansDetail").innerHTML;
      out.notes=window._placeWarn;
      out.saved=window._ans[0].answer;
      _el("ansFilter").value="preview"; filterAnswers();
      out.rows=[_el("ansRow0").hidden,_el("ansRow1").hidden];
      delete _replies.corr_preview.volumes[0].changes[0].candidate_blocked;
      await checkPlacement();
      out.live=window._previewId==="A" && !!window._placeCands["31"];
      _fail.corr_preview="Не читается том";
      await checkPlacement();
      out.stale=!!(window._placeCands["31"]||window._previewId||previewCheck(base));
    """)
    assert result["rows"] == [False, True] and result["saved"] == "Мой текст"
    assert "Нет подтверждения" in result["html"] and "Старая пометка" in result["html"]
    assert "Сохранить проверку этой карточки" in result["html"]
    assert "&lt;i&gt;Иной текст" in result["html"] and "<i>Иной текст" not in result["html"]
    assert "Не совпадает пункт" in result["html"] and "data-placecand" not in result["html"]
    assert "Отличия при проверке" in result["notes"]
    assert result["live"] and not result["stale"]
