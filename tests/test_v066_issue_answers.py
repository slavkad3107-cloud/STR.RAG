"""Пакет выдачи по сверенным решениям. Используются только временные проекты."""
from copy import deepcopy
import json

from docx import Document
from openpyxl import load_workbook
import pytest

from pmoos.output import answers_table as at
from pmoos.output import changes_table as ct
from pmoos.paths import project_paths

PROJECT = "Порт"
NOTICE = "Внесение правки не подтверждено"


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    pp = project_paths(PROJECT)
    pp["answers"].write_text(json.dumps({"answers": [answer(777, missing_data="Не брать с диска")]}), "utf-8")
    pp["out"].mkdir()
    (pp["out"] / "ТАБЛИЦА_изменений.xlsx").write_bytes(b"untouched")
    return pp


def answer(number=1, **fields):
    row = dict(number=str(number), status="accepted", remark="Уточнить сведения", answer="Изменения внесены.",
               edit_location="Том 6.1, раздел 4", edit_was="Исходный проект", edit_shall="Проектная формулировка",
               target_volumes=["6.1"],
               sources=[dict(file="Отчёт.pdf", section="OOS", loc="17, таблица 4", snippet="Подтверждение")])
    return dict(row, **fields)


def evidence(kind="manual", **fields):
    return dict(dict(kind=kind, place="Таблица 4, строка 2", filename="Рабочий том 6.1.docx",
                     before="До редактирования", after="После сверки", reason="Причина проверки"), **fields)


def decision(*, complete=True, **volumes):
    return {"1": dict(complete=complete, volumes=volumes, reason="" if complete else "Нет решения специалиста")}


def build(tmp_path, a, d, suffix="issue"):
    copy = deepcopy((a, d))
    result = at.build_issue_documents(PROJECT, tmp_path / suffix, d, answers=a)
    assert (a, d) == copy
    assert set(result) == {"answers_docx", "answers_xlsx", "changes", "gaps"}
    assert all(p.parent == tmp_path / suffix and p.is_file() for p in result.values())
    return result


def sheet(path):
    book = load_workbook(path)
    try:
        assert all(cell.data_type != "f" for row in book.active for cell in row)
        return [[cell.value or "" for cell in row] for row in book.active]
    finally:
        book.close()


def answers(path):
    return [[c.text for c in row.cells] for row in Document(path).tables[0].rows]


def tree(path):
    return {f.relative_to(path): (f.read_bytes(), f.stat().st_mtime_ns) for f in path.rglob("*") if f.is_file()}


def test_manual_complete_and_old_reason_preserved(project, tmp_path):
    from pmoos.output.docx_writer import _REPORT_NAME
    report = {"volumes": [{"volume": "Том 6.1.docx", "rows": [
        {"mode": "manual", "status": "вручную", "number": "1", "note":
         "в разделе ручного размещения; Сверить основание расчёта — внести вручную"}]}]}
    (project["out"] / (_REPORT_NAME + ".json")).write_text(json.dumps(report), "utf8")
    old = tree(project["root"])
    result = build(tmp_path, [answer()], decision(**{"6.1": evidence()}))
    assert old == tree(project["root"])
    for row in (answers(result["answers_docx"])[1], sheet(result["answers_xlsx"])[1], sheet(result["changes"])[1]):
        text = "\n".join(row)
        assert "Ручная правка подтверждена после сверки" in text
        for expected in ("Рабочий том 6.1.docx", "Таблица 4, строка 2", "До редактирования", "После сверки",
                         "Отчёт.pdf", "17, таблица 4", "Сверить основание расчёта", "Проектная формулировка"):
            assert expected in text
        assert NOTICE not in text and "оставлен для ручного размещения" not in text
        assert "внести вручную" not in text and "в разделе ручного размещения" not in text
    changes = sheet(result["changes"])[1]
    assert changes[2:4] == ["До редактирования", "После сверки"]
    assert changes[8:10] == ["Исходный проект", "Проектная формулировка"]


def test_partial_is_not_complete_and_snapshot_is_shared(project, tmp_path):
    a = answer(target_volumes=["6.1", "6.2"], volume_edits={"6.2": {"edit_shall": "Только второму тому"}},
               missing_data="Не хватает справки", flags_stale=True)
    old = tree(project["root"])
    d = decision(complete=False, **{"6.1": evidence(), "6.2": dict(kind="open", reason="Сверить с изысканиями")})
    result = build(tmp_path, [a], d)
    assert old == tree(project["root"])
    for row in (answers(result["answers_docx"])[1], sheet(result["answers_xlsx"])[1]):
        text = "\n".join(row)
        assert NOTICE in text and "Черновик ответа" in text and "Требуют сверки тома 6.2" in text
        assert "Сверить с изысканиями" in text and "пометки не перепроверены" in text
    changes = sheet(result["changes"])
    assert len(changes) == 3 and all(NOTICE in r[5] for r in changes[1:])
    assert changes[1][3] == "После сверки" and changes[2][3] == ""
    assert changes[2][9] == "Только второму тому" and "Сверить с изысканиями" in changes[2][7]
    gaps = sheet(result["gaps"])
    assert len(gaps) == 2 and gaps[1][2] == "Не хватает справки" and NOTICE in gaps[1][6]


def test_two_confirmed_fragments_need_explicit_decision(project, tmp_path):
    a = answer(target_volumes=["6.1", "6.2"])
    volumes = {"6.1": evidence(), "6.2": evidence("auto", before="", filename="Дополнение 6.2.docx", after="=1+1")}
    for completed in (False, True):
        result = build(tmp_path, [a], decision(complete=completed, **volumes), str(completed))
        text = sheet(result["answers_xlsx"])[1][4]
        assert ("Специалист подтвердил исполнение" in text) is completed
        assert (NOTICE in text) is not completed
        assert "Автоматическая запись подтверждена" in text
        assert ("Нет решения специалиста" in text) is not completed
        assert sheet(result["changes"])[2][3] == "=1+1"


@pytest.mark.parametrize("d", [
    {}, {"1": {}}, {"1": {"complete": True, "volumes": {}}},
    decision(**{"6.2": evidence()}), decision(**{"6.1": evidence(filename="")}),
    decision(**{"6.1": evidence(place=" ")}), decision(**{"6.1": evidence(after="До редактирования")}),
    decision(**{"6.1": evidence(before="")}), decision(**{"6.1": evidence("estimate")}),
    decision(complete="true", **{"6.1": evidence()}),
])
def test_bad_proof_never_closes(project, tmp_path, d):
    if d.get("1", {}).get("complete") is True:
        with pytest.raises(ValueError, match="№1"):
            build(tmp_path, [answer()], d)
        assert not (tmp_path / "issue").exists()
        d = {"1": dict(d["1"], complete=False)}
    result = build(tmp_path, [answer()], d)
    assert NOTICE in sheet(result["answers_xlsx"])[1][4]
    assert NOTICE in answers(result["answers_docx"])[1][6]
    assert NOTICE in sheet(result["changes"])[1][5]


def test_explanations_and_unsubstantiated_claims(project, tmp_path):
    texts = ["Изменения не требуются.", "Внесение изменений не требуется.", "Правки внесены.",
             "Расчёты скорректировали.", "Мы изменили проект.", "Выполнили корректировку.",
             "Мы дополнили раздел.", "Замечание устранено.", "Таблица приведена в соответствие.",
             "Изменения внесены проектировщиком.", "Я исправил формулировку.", "Правки не требуются."]
    a = [answer(i, answer=t, target_volumes=[], edit_location="", edit_was="", edit_shall="")
         for i, t in enumerate(texts, 1)]
    a[-1]["no_change"] = True  # Признак совпадения «было» и «стало» исходного ответа.
    for x in a[2:]:
        assert not at._explanation(x)
        with pytest.raises(ValueError, match="№" + x["number"]):
            build(tmp_path, [x], {x["number"]: dict(complete=True, volumes={}, no_change=True)})
    d = {x["number"]: dict(complete=i < 2, volumes={}, no_change=True) for i, x in enumerate(a)}
    result = build(tmp_path, a, d)
    for table in (answers(result["answers_docx"]), sheet(result["answers_xlsx"])):
        assert all("Правка томов не требуется" in row[4] and NOTICE not in row[4] for row in table[1:3])
        assert all(NOTICE in row[4] and NOTICE in row[6] for row in table[3:])
    assert len(sheet(result["changes"])) == len(texts) - 1  # Заголовок и все, кроме разъяснений.


def test_disk_fallback_does_not_change_ordinary_export(project, tmp_path):
    old = tree(project["root"])
    ordinary = ct.changes_rows(PROJECT)
    result = at.build_issue_documents(PROJECT, tmp_path / "packet", {})
    assert "777" in sheet(result["answers_xlsx"])[1][0]
    assert sheet(result["gaps"])[1][2] == "Не брать с диска"
    assert tree(project["root"]) == old and ordinary == ct.changes_rows(PROJECT)
    assert not any("issue_status" in r for r in ordinary)


def test_conflicting_decision_rejected_before_render(project, tmp_path):
    a = answer(12, target_volumes=["6.1", "6.2"])
    d = {"12": dict(complete=True, volumes={"6.1": evidence(), "6.2": evidence("open")})}
    with pytest.raises(ValueError, match="№12.*6.2"):
        build(tmp_path, [answer(), a], d)
    with pytest.raises(ValueError, match="№12"):
        build(tmp_path, [a, a], {})
    assert not (tmp_path / "issue").exists()


def test_sources_and_excel_user_text(project, tmp_path):
    sources = [dict(file=f"Источник {n}.pdf", section="OOS", loc="123", snippet="Цитата") for n in range(5)]
    a = answer(remark="=1+2", edit_was="@Место", edit_shall="+Исправление", missing_data="=2+3",
               sources=sources)
    d = decision(complete=False, **{"6.1": evidence(before="-Текст", after="=3+4")})
    result = build(tmp_path, [a], d)
    assert "Источник 4.pdf" in answers(result["answers_docx"])[1][5]
    assert "Источник 4.pdf" in sheet(result["answers_xlsx"])[1][5]
    assert "Источник 4.pdf" in sheet(result["changes"])[1][10]
    for key, expected in (("answers_xlsx", {"=1+2"}), ("changes", {"-Текст", "=3+4", "@Место", "+Исправление"}),
                          ("gaps", {"=2+3", "=1+2"})):
        book = load_workbook(result[key])
        try:
            cells = [c for ws in book.worksheets for row in ws for c in row]
            assert all(c.data_type != "f" for c in cells)
            assert expected <= {c.value for c in cells if c.quotePrefix and c.data_type == "s"}
        finally:
            book.close()


def test_pending_explanation_not_a_change(project, tmp_path):
    a = answer(answer="Данное значение указано в разделе 2.", target_volumes=[], edit_location="",
               edit_was="", edit_shall="")
    d = {"1": dict(complete=False, no_change=True, volumes={}, reason="Нужно решение специалиста")}
    result = build(tmp_path, [a], d)
    for table in (answers(result["answers_docx"]), sheet(result["answers_xlsx"])):
        assert "Разъяснение пока не подтверждено" in table[1][4] and NOTICE not in table[1][4]
    assert len(sheet(result["changes"])) == 1


def test_refuse_overwrite_before_render(project, tmp_path):
    prior = tree(project["root"])
    for folder in (project["out"], project["root"]):
        with pytest.raises(ValueError, match="отдельная папка"):
            at.build_issue_documents(PROJECT, folder, {}, answers=[answer()])
    assert prior == tree(project["root"])
    dest = tmp_path / "packet"
    dest.mkdir()
    (dest / "ВЕДОМОСТЬ_недостающих_данных.xlsx").write_bytes(b"untouched")
    prior = tree(dest)
    with pytest.raises(FileExistsError, match="уже существует"):
        at.build_issue_documents(PROJECT, dest, {}, answers=[answer()])
    assert prior == tree(dest)


def test_empty_snapshot_does_not_read_disk(project, tmp_path):
    result = build(tmp_path, [], {})
    assert len(answers(result["answers_docx"])) == 1
    assert all(len(sheet(result[key])) == 1 for key in ("answers_xlsx", "changes", "gaps"))


@pytest.mark.parametrize("text", [
    "Внесём изменения в раздел.", "Исправим замечание.", "Ошибку устраню.",
    "Замечания будут устранены.", "Обязуемся исправить неточность.",
    "Проектировщик внесёт изменения.", "В следующем выпуске уточним раздел.",
    "Планируется дополнить приложение.", "Ошибки будут исправлены.",
])
def test_direct_promises_are_not_explanations(text):
    assert not at._explanation(dict(number="8", status="accepted", answer=text))
