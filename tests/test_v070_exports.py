"""Сохранение решений и явное отделение черновиков от проверенного вывода."""
from pathlib import Path
import runpy

from docx import Document
import pytest

from pmoos.output import answers_table, common, docx_writer, training_export
from pmoos.pipeline import block1_answers


@pytest.fixture
def rows(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    answers = []
    monkeypatch.setattr(block1_answers, "load_answers", lambda project: {"answers": answers})
    return answers


def answer(number, status, **updates):
    row = dict(number=str(number), status=status, remark=f"Вопрос {number}",
               answer=f"Ответ {number}", sources=[dict(file=f"Том {number}.pdf", snippet=f"Фрагмент {number}")])
    return {**row, **updates}


def cli(monkeypatch, name):
    folder = Path(__file__).resolve().parents[1] / "modules"
    monkeypatch.syspath_prepend(str(folder))
    return runpy.run_path(str(folder / (name + ".py")))["main"]


@pytest.mark.parametrize("status", ["draft", "rejected", "proposed", "imported", ""])
def test_no_fallback_to_unapproved(rows, tmp_path, status):
    rows.append(answer(1, status))
    assert common.accepted_answers({"answers": rows}) == ([], False)
    assert not training_export.build_triples("Проект")
    target = tmp_path / "решения.docx"
    target.write_bytes(b"old")
    with pytest.raises(ValueError, match="Нет принятых"):
        docx_writer.build_corrected_oos_docx("Проект", cfg={"object_type": "линейный"}, out_path=target)
    assert target.read_bytes() == b"old"
    assert answers_table.unreviewed_stats("Проект")["не проверено всего"] == (status != "rejected")


def test_only_agreed_changes_and_current_volume_text(rows, tmp_path):
    rows.extend([answer(1, "accepted"), answer(2, "draft"), answer(3, "rejected"),
                 answer(4, "edited", user_answer="Ответ специалиста", edit_shall="Общий вариант",
                        target_volumes=["6.1", "6.2"],
                        volume_edits={"6.1": {"edit_shall": "Изменение только первого тома"}})])
    target = tmp_path / "решения.docx"
    out = docx_writer.build_corrected_oos_docx("Проект", cfg={"object_type": "линейный"}, out_path=target)
    text = "\n".join(p.text for p in Document(out).paragraphs)
    assert "РАБОЧИЙ ПЕРЕЧЕНЬ" in text and "2 из 4" in text
    assert "Ответ 1" in text and text.count("Ответ специалиста") == 1
    assert "Ответ 2" not in text and "Ответ 3" not in text
    assert "6.1. Изменение только первого тома" in text and "6.2. Общий вариант" in text
    assert answers_table.unreviewed_stats("Проект")["черновиков"] == 1
    triples = training_export.build_triples("Проект")
    assert [t["remark_number"] for t in triples] == ["1", "4"]
    assert triples[0]["negative"] == "Фрагмент 4"


@pytest.mark.parametrize("change", [dict(flags_stale=True), dict(needs_ai=True), dict(answer="   "),
                                    dict(checks_failed=["геометрия"]), dict(source_history=[]),
                                    dict(error="Ошибка при формировании")])
def test_failed_check_stops_legacy_export_and_training(rows, tmp_path, change):
    rows.append(answer(1, "accepted", **change))
    target = tmp_path / "result.docx"
    with pytest.raises(ValueError, match="№1"):
        docx_writer.build_corrected_oos_docx("Проект", cfg={"object_type": "линейный"}, out_path=target)
    assert not target.exists()
    with pytest.raises(ValueError, match="№1"):
        training_export.export_triples("Проект")
    from pmoos.memory import record_accepted
    with pytest.raises(ValueError, match="№1"):
        record_accepted("Проект")


def test_unapproved_samples_never_enter_common_training(rows):
    rows.append(answer(1, "draft"))
    result = training_export.export_triples("Проект", accepted_only=False)
    assert result["count"] == 1 and "global" not in result
    assert "preview" in result["path"].name
    assert not (training_export.data_root() / "training" / "triples_all.jsonl").exists()


def test_cli_explains_missing_consent(rows, monkeypatch, capsys):
    rows.append(answer(7, "rejected"))
    assert cli(monkeypatch, "module5_export")(["--project", "Проект", "--what", "corrected"]) == 2
    log = capsys.readouterr().out
    assert "Нет принятых" in log and "Готово." not in log


def test_cli_reports_failure_and_rejects_empty_text(rows, monkeypatch, capsys):
    calls = []

    def reject(*args, **kwargs):
        calls.append(kwargs)
        raise ValueError("Исходник изменился")

    monkeypatch.setattr(block1_answers, "set_decision", reject)
    main = cli(monkeypatch, "module4_answers")
    assert main(["--project", "Проект", "--edit", "25", "--text", "  "]) == 2
    assert main(["--project", "Проект", "--accept", "25"]) == 2
    assert calls == [{"status": "accepted"}]
    log = capsys.readouterr().out
    assert "Исходник изменился" in log and "Принято" not in log


def test_cli_rejects_conflicting_actions_and_unchanged_edit(rows, monkeypatch, capsys):
    rows.append(answer(7, "proposed"))
    main = cli(monkeypatch, "module4_answers")
    assert main(["--project", "Проект", "--accept", "7", "--learn"]) == 2
    assert main(["--project", "Проект", "--edit", "7", "--text", "Ответ 7"]) == 2
    assert "Отредактировано" not in capsys.readouterr().out


def test_training_rechecks_after_build(rows, monkeypatch):
    rows.append(answer(7, "accepted"))
    build = training_export.build_triples
    def interrupted(*args, **kwargs):
        examples = build(*args, **kwargs)
        rows[0]["status"] = "rejected"
        return examples
    monkeypatch.setattr(training_export, "build_triples", interrupted)
    with pytest.raises(ValueError, match="изменились"):
        training_export.export_triples("Проект")
    assert not list(training_export.data_root().rglob("*.jsonl"))


def test_issue_screen_separates_assignments_and_blocks_draft_force(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    data = run(tmp_path, r"""
    const answers=[
      {number:"7",status:"accepted",parts:[{token:"6.1",listed:true},{token:"6.2",listed:true}]},
      {number:"12",status:"draft",parts:[{token:"6.1",kind:"open",reason:"Черновик",listed:false}]},
      {number:"25",status:"rejected",parts:[]}
    ];
    out.counts=issueAssignments(answers,2);
    out.unlisted=issueRows(answers,"unlisted","№12").map(a=>a.number);
    out.pending=issueRows(answers,"undecided","").map(a=>a.number);
    out.card=issuePart(answers[1].parts[0],[{token:"6.1",filename:"wrong.docx"}]);
    out.draft=answerStatusName("draft");
    out.cannotForce=forceBox({status:"draft",edit_shall:"Новый текст",target_volumes:["6.1"]}).includes(" disabled");
    """)
    assert "Назначений в тома · 3" in data["counts"] and "Строк в перечне · 2" in data["counts"]
    assert data["unlisted"] == ["12"] and data["pending"] == ["12", "25"]
    assert data["draft"] == "черновик" and data["cannotForce"]
    assert "Черновик" in data["card"] and "wrong.docx" not in data["card"]
