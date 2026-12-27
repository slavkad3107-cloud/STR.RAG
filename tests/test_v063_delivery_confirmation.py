"""Подтверждённый текст ответа и факт переноса правки в том — разные решения."""
from __future__ import annotations

import json

import pytest
from docx import Document
from openpyxl import load_workbook

from pmoos.output import answers_table as answers
from pmoos.output import changes_table as changes
from pmoos.output import docx_writer as writer
from pmoos.paths import project_paths


PROJECT = "Испытание ответов"
FLAG = "ВНЕСЕНИЕ ПРАВКИ НЕ ПОДТВЕРЖДЕНО"
STATUS = "внесение правки в тома не подтверждено"


def _row(number="17", **kw):
    row = dict(number=number, status="accepted", answer="В разделе уточнены сведения об отходах.",
               remark="Уточнить порядок учёта отходов.", edit_location="Том 6.1, п. 2",
               edit_was="Отходы учитывают отдельно.", edit_shall="Учёт отходов ведут по видам.",
               target_volumes=["6.1"], was_verified=True, attachments=[], sources=[])
    return {**row, **kw}


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    paths = project_paths(PROJECT)
    paths["out"].mkdir(exist_ok=True, parents=True)
    return paths


def _save(paths, rows):
    paths["answers"].write_text(json.dumps({"project": PROJECT, "answers": rows}, ensure_ascii=False),
                                encoding="utf-8")


def _report(paths, rows, states):
    report = paths["out"] / (writer._REPORT_NAME + ".json")
    keys = {a["number"]: writer._answers_key([a])[1] for a in rows}
    volumes = []
    files = {}
    for token, (mode, status) in states.items():
        file = paths["out"] / f"Том {token}_КОРР.docx"
        doc = Document()
        for a in rows:
            doc.add_paragraph(a["edit_shall"])
        doc.save(file)
        files[file.name] = writer._file_key(file)
        # Успешная запись в новом перечне требует отдельного результата сверки DOCX.
        verified = mode in ("replace", "insert") and "не во всех" not in status
        entries = [dict(number=n, mode=mode, status=status, answer_key=h, verified=verified)
                   for n, h in keys.items()]
        volumes.append(dict(volume=f"Том {token}.docx", output=file.name, rows=entries))
    data = dict(at="2026-01-15T10:22:23", volumes=volumes, placement_check=1, answers_key=writer._answers_key(rows)[1],
                accepted_keys=keys, output_keys=files)
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def _exports(paths):
    before = paths["answers"].read_bytes()
    word = Document(answers.build_answers_table_docx(PROJECT))
    excel = load_workbook(answers.build_answers_table_xlsx(PROJECT)).active
    change = load_workbook(changes.build_changes_xlsx(PROJECT)).active
    assert before == paths["answers"].read_bytes()
    for cells in list(word.tables[0].rows)[1:]:
        values = [c.text for c in cells.cells]
        n = values[0].split()[0]
        row = next(r for r in excel.values if str(r[0]).split()[0] == n)
        assert row[4] == values[4] and row[6] == values[6]
        statuses = [r[5] for r in change.values if str(r[0]) == n]
        yield n, values, statuses


@pytest.mark.parametrize("reason", ["missing", "corrupt", "answer", "output", "skip", "partial"])
def test_unconfirmed_claim_exports_are_explicit(paths, reason):
    row = _row(status="edited", user_answer="Категория отходов уточнена в проектной документации.",
               expert_fields=["answer", "edit_shall"], force_apply={"6.1": True})
    states = {"6.1": ("replace", "✓ заменено")}
    if reason == "skip":
        states["6.1"] = ("skip", "пропуск")
    if reason == "partial":
        row["target_volumes"].append("6.2")
        states["6.2"] = ("manual", "вручную")
    _save(paths, [row])
    if reason != "missing":
        report = _report(paths, [row], states)
        if reason == "corrupt":
            report.write_bytes(b"corrupt")
        if reason == "answer":
            row["user_answer"] = "Внесены изменения в порядок учёта отходов."
            _save(paths, [row])
        if reason == "output":
            (paths["out"] / "Том 6.1_КОРР.docx").write_bytes(b"changed")
    (_, values, change_statuses), = _exports(paths)
    assert values[4].startswith("⚠ " + FLAG)
    assert row["user_answer"] in values[4]
    assert "отредактировано" in values[6] and STATUS in values[6]
    assert change_statuses and all(STATUS in s for s in change_statuses)
    if reason in ("answer", "output"):
        assert "устарел" in values[4].lower()
    if reason == "partial":
        assert "6.2" in values[4].split("Черновик ответа")[0]


@pytest.mark.parametrize("flag", [None, False])
def test_legacy_or_failed_verification_never_confirms_from_label_alone(paths, flag):
    rows = [_row()]
    _save(paths, rows)
    path = _report(paths, rows, {"6.1": ("replace", "✓ заменено")})
    rep = json.loads(path.read_text(encoding="utf-8"))
    row = rep["volumes"][0]["rows"][0]
    if flag is None:
        row.pop("verified")
    else:
        row["verified"] = flag
    path.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    (_, values, change_statuses), = _exports(paths)
    assert FLAG in values[4] and STATUS in values[6]
    assert change_statuses and all(STATUS in text and "✓ заменено" not in text for text in change_statuses)


def test_unaffected_confirmation_is_kept(paths):
    rows = [_row(), _row("18")]
    _save(paths, rows)
    _report(paths, rows, {"6.1": ("replace", "✓ заменено")})
    rows[0]["edit_shall"] = "Другая редакция правки."
    _save(paths, rows)
    first, second = _exports(paths)
    assert FLAG in first[1][4] and STATUS in first[1][6]
    assert FLAG not in second[1][4] and STATUS not in second[1][6]
    assert all(STATUS not in text for text in second[2])


@pytest.mark.parametrize("text", [
    "Уточнение будет внесено после дополнительной проверки.",
    "Изменения не внесены.",
    "Сведения приведены в источнике. Дополнительная правка не требуется.",
    "Сведения будут уточнены.",
])
def test_non_claim_or_negative_user_text_unchanged(paths, text):
    row = _row(status="edited", user_answer=text)
    _save(paths, [row])
    (_, values, _), = _exports(paths)
    assert text in values[4] and FLAG not in values[4] and STATUS not in values[6]


@pytest.mark.parametrize("second", [None, "⚠ внесено не во всех местах",
                                    "✓ вставлено (старый текст не тронут)",
                                    "⚠ вставлено по месту, принятому экспертом — проверить текст"])
def test_expert_approval_counts_only_after_successful_write_in_each_volume(paths, second):
    row = _row(target_volumes=["6.1", "6.2"], force_apply={"6.1": True},
               status="edited", user_answer="Соответствующие изменения внесены в оба тома.")
    _save(paths, [row])
    states = {"6.1": ("replace", "⚠ внесено по решению эксперта — проверить ссылки")}
    if second:
        states["6.2"] = ("insert", second)
    _report(paths, [row], states)
    (_, values, statuses), = _exports(paths)
    unconfirmed = not second or "не во всех" in second
    assert row["user_answer"] in values[4]
    assert (FLAG in values[4]) == unconfirmed
    assert (STATUS in values[6]) == unconfirmed
    assert statuses and all((STATUS in text) == unconfirmed for text in statuses)


def test_claim_only_in_correction_is_marked(paths):
    row = _row(answer="Ответ подготовлен.", correction="Замечание устранено.")
    _save(paths, [row])
    (_, values, statuses), = _exports(paths)
    assert row["answer"] in values[4] and FLAG in values[4]
    assert STATUS in values[6] and all(STATUS in text for text in statuses)
