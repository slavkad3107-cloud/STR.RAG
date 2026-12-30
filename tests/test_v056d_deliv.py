# -*- coding: utf-8 -*-
"""Т9 (по приёмке Т9-А): сдаточные документы, сервер и карточка ответа. Синтетика; реальные ответы — в песочнице
Т9fix_Y2 (перевыпуск в Т9fix_Y2out).

П1 — правки по томам (volume_edits) редактируются в карточке; сервер передаёт их в edit_answer, отдаёт warnings;
     правка верхнего «стало» при правках по томам — заметное предупреждение;
П2 — одна подпись «правка не завершена»: ready_info → block1_answers.ready_state, расчётность — calc_task_real;
     «см. ответ» — только при приставке в самом ответе, иначе причина; сервер отдаёт причину, карточка её показывает;
П3 — мелочи: «нужны данные» (№3), «⚠ПРОВЕРИТЬ» в xlsx, код ФККО не номер документа (№66), xlsx — sharedStrings
     (Excel 2003), число с подписью «служащих — 2» и пикет помечаются у самого значения;
П4 — причина, почему нет кнопки «Принять место» (candidate_blocked), — в карточке."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "app" / "gui" / "index.html"


def _write_answers(project: str, answers: list[dict]) -> Path:
    from pmoos.paths import project_paths
    p = project_paths(project)["answers"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return p


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "pmdata"))
    return tmp_path


def _js() -> str:
    html = HTML.read_text(encoding="utf-8")
    return re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)


def _js_functions(*names: str) -> str:
    js = _js()
    esc = re.search(r"^const esc = .*?;\n", js, re.S | re.M).group(0)
    return esc + "".join(re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M).group(0) for n in names)


def _js_const(name: str) -> str:
    return re.search(r"^const " + name + r" = .*?;\n", _js(), re.S | re.M).group(0)


def _node(tmp_path: Path, code: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    f = tmp_path / "t.js"
    f.write_text(code, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    return json.loads(r.stdout)


# ─────────────────────────── П1: правки по томам редактируются ───────────────────────────
def _ve_answer(**kw) -> dict:
    a = {"number": "34", "status": "accepted", "answer": "Ответ", "target_volumes": ["6.1", "6.2"],
         "edit_location": "Том 6.1, п. 3", "edit_was": "Высота 5 м", "edit_shall": "Высота 7 м",
         "volume_edits": {"6.2": {"edit_location": "Том 6.2, раздел OOS, п. 3", "edit_was": "Высота 5 м",
                                  "edit_shall": "Расчет рассеивания выполнен", "was_verified": True}}}
    a.update(kw)
    return a


def test_p1_server_passes_volume_edits_and_returns_warnings(data_dir):
    import app.gui.server as S
    from pmoos.pipeline.block1_answers import load_answers
    _write_answers("Т9П1", [_ve_answer()])
    rows = S.api_answers({"project": "Т9П1"}, None)["answers"]
    assert rows[0]["ve_override"] == ["6.2"]                     # в том 6.2 идёт правка по тому
    # карточка шлёт только изменённое поле тома; лишние ключи не проходят
    r = S.api_answer_edit({}, {"project": "Т9П1", "number": "34", "fields": {
        "edit_shall": "Высота 7 м",
        "volume_edits": {"6.2": {"edit_shall": "Высота источника 2 м", "was_verified": False, "junk": 1}}}})
    # v0.62, D-02: томов во ВЫГРУЗКЕ нет — единственное предупреждение: пометки сверены только с источниками
    assert r["ok"] and r["status"] == "edited" and [w for w in r["warnings"] if "не загружены" not in w] == []
    a = load_answers("Т9П1")["answers"][0]
    assert a["volume_edits"]["6.2"]["edit_shall"] == "Высота источника 2 м"
    assert a["volume_edits"]["6.2"]["edit_was"] == "Высота 5 м"          # не присланное не тронуто
    assert a["volume_edits"]["6.2"].get("was_verified") is True and "junk" not in a["volume_edits"]["6.2"]
    # эксперт правит только верхнее «стало» — в ответе предупреждение (в тома идут правки по томам)
    r2 = S.api_answer_edit({}, {"project": "Т9П1", "number": "34", "fields": {"edit_shall": "Высота 9 м"}})
    assert r2["warnings"] and any("6.2" in w and "по томам" in w for w in r2["warnings"])
    # warnings не сохраняются в answers.json
    assert "warnings" not in load_answers("Т9П1")["answers"][0]


def test_p1_server_reports_lost_volume_edit_with_old_edit_answer(data_dir, monkeypatch):
    """edit_answer, который правки по томам не принимает (старая версия), — правка эксперта не теряется молча."""
    import app.gui.server as S
    import pmoos.pipeline.block1_answers as B
    _write_answers("Т9П1б", [_ve_answer()])

    def old_edit(project, number, fields):
        a = dict(B.load_answers(project)["answers"][0])
        a["edit_shall"] = fields.get("edit_shall", a.get("edit_shall"))
        return a                                        # без volume_edits и без warnings
    monkeypatch.setattr(B, "edit_answer", old_edit)
    r = S.api_answer_edit({}, {"project": "Т9П1б", "number": "34", "fields": {
        "edit_shall": "Высота 8 м", "volume_edits": {"6.2": {"edit_shall": "Новое"}}}})
    assert any("правка по тому 6.2 не сохранена («стало»)" in w for w in r["warnings"])
    r = S.api_answer_edit({}, {"project": "Т9П1б", "number": "34", "fields": {"edit_shall": "Высота 8 м"}})
    assert any("верхнее «стало» изменено, но в том 6.2" in w for w in r["warnings"])
    assert S._clean_volume_edits({"6.1": {"edit_was": None, "x": "y"}, "": {"edit_shall": "z"}, "6.2": "bad"}) == \
        {"6.1": {"edit_was": ""}}


def test_p1_card_volume_edits_editable_in_node(tmp_path):
    html = HTML.read_text(encoding="utf-8")
    sav = re.search(r"async function saveAnsEdit\(\) \{.*?\n\}", html, re.S).group(0)
    assert "veChanges(veOrig(a), veRead(a))" in sav and "fields.volume_edits = ve" in sav
    assert "r.warnings" in sav and "_saveWarn" in sav
    show = re.search(r"^function showAns\(i\) \{.*?^}\n", _js(), re.S | re.M).group(0)
    assert "veEditor(a)" in show and 'id="veTopWarn"' in show and "veTopWarn(a, $(\"edShall\").value)" in show
    assert "saveWarnHtml(" in show and "notReadyWarn(a)" in show
    assert '<div class="warn">⚠ ИИ написал «внесено»' not in html   # устаревший текст предупреждения убран
    o = _node(tmp_path, _js_const("SEC_RU") + _js_const("SEC_LAT_RX") + _js_const("VE_FIELDS") +
              _js_functions("ruSec", "veList", "veOrig", "quoteLocationPanel", "veEditor", "veChanges", "veTopWarn", "saveWarnHtml") + r"""
const a = {edit_shall: "Высота 7 м", ve_override: ["6.2"],
           volume_edits: {"6.2": {edit_location: "Том 6.2, раздел OOS", edit_was: "", edit_was_unverified: "пересказ",
                                  edit_shall: "Расчёт <выполнен>"}, "6.3": {edit_location: "Том 6.3", edit_was: "x", edit_shall: "y"}}};
const orig = veOrig(a);
const out = {orig};
out.ed = veEditor(a);
out.none = veChanges(orig, {"6.2": {edit_location: "Том 6.2, раздел ООС ", edit_was: "", edit_shall: "Расчёт <выполнен>"}});
out.ch = veChanges(orig, {"6.2": {edit_location: "Том 6.2, раздел ООС", edit_was: "", edit_shall: "Высота 2 м"},
                          "6.3": {edit_was: "x2"}});
out.warnSame = veTopWarn(a, " Высота 7 м ");
out.warnChanged = veTopWarn(a, "Высота 9 м");
out.warnNoVe = veTopWarn({edit_shall: "a", ve_override: []}, "b");
out.saveW = saveWarnHtml(["правка по тому 6.2 не сохранена", "<b>"]);
out.saveNone = saveWarnHtml([]);
console.log(JSON.stringify(out));
""")
    # «где» — по-русски, «было» — только найденное в томе (пересказ ИИ не становится цитатой)
    assert o["orig"]["6.2"] == {"edit_location": "Том 6.2, раздел ООС", "edit_was": "", "edit_shall": "Расчёт <выполнен>"}
    for i in (0, 1):
        assert f'id="veLoc{i}"' in o["ed"] and f'id="veWas{i}"' in o["ed"] and f'id="veShall{i}"' in o["ed"]
    assert "Расчёт &lt;выполнен&gt;" in o["ed"] and "ИИ предложил «было», которого в томе нет" in o["ed"]
    assert "\n" not in o["ed"]                                  # #ansDetail — pre-wrap: без пустых строк
    assert o["none"] == {}                                     # ничего не меняли — ничего не шлём
    assert o["ch"] == {"6.2": {"edit_shall": "Высота 2 м"}, "6.3": {"edit_was": "x2"}}
    assert o["warnSame"] == "" and o["warnNoVe"] == ""
    assert "В том 6.2 идут правки по томам ниже" in o["warnChanged"] and 'class="warn"' in o["warnChanged"]
    assert "правка по тому 6.2 не сохранена" in o["saveW"] and "&lt;b&gt;" in o["saveW"] and o["saveNone"] == ""


# ─────────────────────────── П2: одно правило «правка не завершена» ───────────────────────────
def test_p2_one_rule_from_ready_state(monkeypatch):
    """Таблицы и сервер берут block1_answers.ready_state (не свой расчёт)."""
    import pmoos.pipeline.block1_answers as B
    from pmoos.output import answers_table as AT
    a = {"status": "accepted", "answer": "Ответ", "edit_shall": "Текст тома", "correction": "Уточнено"}
    monkeypatch.setattr(B, "ready_state", lambda x: {"incomplete": True, "reason": "сверить с ПОС", "prefix": False},
                        raising=False)
    assert AT.edit_incomplete(a) and AT.ready_info(a) == (True, "сверить с ПОС")
    assert AT._corr_label(a) == "Правка в ПМООС (НЕ ЗАВЕРШЕНА — требуется: сверить с ПОС)"
    assert AT.review_flags(a)[0] == "правка не завершена"
    monkeypatch.setattr(B, "ready_state", lambda x: {"incomplete": False, "reason": "", "prefix": False})
    assert not AT.edit_incomplete(a) and AT._corr_label(a) == "Правка в ПМООС"
    # другие формы результата правила тоже понимаются; сломанное правило — запасной расчёт, документ выходит
    assert AT._norm_ready((False, "нет данных")) == (True, "нет данных")
    assert AT._norm_ready("заполнить поля") == (True, "заполнить поля") and AT._norm_ready("") == (False, "")
    monkeypatch.setattr(B, "ready_state", lambda x: 1 / 0)
    assert AT.ready_info(dict(a, edit_shall="Высота ____ м"))[0] is True


def test_p2_see_answer_only_with_prefix_and_no_calc_for_no_task():
    from pmoos.output import answers_table as AT
    # 11 ответов Т9-А (№12, 22, 25…): расчётное, ответ «Требуется…» без приставки — причина в подписи
    calc = {"status": "accepted", "answer": "Требуется пересчёт платы за размещение отходов.",
            "correction": "Актуализация расчёта платы", "edit_shall": "Ставки платы приведены в приложениях",
            "calc_task": "Пересчитать плату за размещение отходов"}
    lab = AT._corr_label(calc)
    assert lab.startswith("Правка в ПМООС (НЕ ЗАВЕРШЕНА — требуется: ") and "см. ответ" not in lab
    assert "расчёт" in lab
    body = AT._answer_body(calc)
    assert "НЕ ЗАВЕРШЕНА — требуется:" in body
    # ответ с приставкой программы — «см. ответ», как раньше
    pre = dict(calc, answer="ПРАВКА НЕ ЗАВЕРШЕНА — требуется: выполнить расчёт.\nЧерновик ответа: Требуется пересчёт.",
               answer_overclaims=True, overclaim_reason="выполнить расчёт")
    assert AT._corr_label(pre) == "Правка в ПМООС (НЕ ЗАВЕРШЕНА — см. ответ)"
    # без описания правки — причина отдельной строкой в колонке ОТВЕТ (подписи «Правка в ПМООС» нет)
    nocorr = dict(calc, correction="")
    assert "\n\nПРАВКА НЕ ЗАВЕРШЕНА — требуется: " in AT._answer_body(nocorr)
    assert AT._answer_body(dict(pre, correction="")).count("ПРАВКА НЕ ЗАВЕРШЕНА") == 1
    # №66: «Нет расчётных задач…» — не задание: ни «нужен расчёт», ни незавершённости по расчёту
    no_task = {"status": "accepted", "answer": "Указаны марки светильников", "edit_was": "лампы",
               "edit_shall": "Светильники марки «Волна» — 56 шт.",
               "calc_task": "Нет расчётных задач; требуется лишь уточнение исходных данных"}
    assert not AT.calc_real(no_task) and "нужен расчёт" not in AT.review_flags(no_task)
    assert not AT.edit_incomplete(no_task)
    assert AT.calc_real({"calc_task": "Пересчитать рассеивание"}) and not AT.calc_real({"calc_task": " "})


def test_p2_server_reason_and_changes_table_column(data_dir):
    import app.gui.server as S
    from openpyxl import load_workbook
    from pmoos.output.changes_table import build_changes_xlsx, changes_rows
    from pmoos.output.answers_table import ready_info
    calc = {"number": "25", "status": "accepted", "answer": "Требуется пересчёт платы.", "edit_was": "а",
            "edit_shall": "Ставки платы приведены", "calc_task": "Пересчитать плату"}
    ok = {"number": "8", "status": "accepted", "answer": "Ответ", "edit_was": "земли отсутствуют",
          "edit_shall": "земли присутствуют"}
    _write_answers("Т9П2", [calc, ok])
    rows = {r["number"]: r for r in S.api_answers({"project": "Т9П2"}, None)["answers"]}
    assert rows["25"]["not_ready"] is True and rows["25"]["not_ready_reason"] == ready_info(calc)[1]
    assert rows["25"]["not_ready_reason"] and rows["8"]["not_ready"] is False and rows["8"]["not_ready_reason"] == ""
    ch = {r["number"]: r for r in changes_rows("Т9П2")}
    assert ch["25"]["shall"].startswith("[ПРАВКА НЕ ЗАВЕРШЕНА] ") and "расчёт" in ch["25"]["reason"]
    assert ch["8"]["reason"] == ""
    ws = load_workbook(build_changes_xlsx("Т9П2", out_path=data_dir / "т.xlsx")).active
    assert ws.cell(row=1, column=8).value == "Что сделать (правка не завершена)"
    got = {str(r[0].value): r[7].value for r in ws.iter_rows(min_row=2)}
    assert got["25"] == ch["25"]["reason"] and got["8"] is None


def test_p2_card_shows_reason_in_node(tmp_path):
    o = _node(tmp_path, _js_functions("notReadyWarn") + r"""
console.log(JSON.stringify({
  r: notReadyWarn({not_ready: true, not_ready_reason: "выполнить расчёт <по заданию>", answer: "Требуется пересчёт", status: "accepted"}),
  p: notReadyWarn({not_ready: true, not_ready_reason: "x", answer: "ПРАВКА НЕ ЗАВЕРШЕНА — требуется: x", status: "edited"}),
  no: notReadyWarn({not_ready: false, answer_overclaims: true}),
  rej: notReadyWarn({not_ready: true, not_ready_reason: "x", status: "rejected"})}));
""")
    assert "Правка не завершена — требуется: выполнить расчёт &lt;по заданию&gt;" in o["r"]
    assert "В начале ответа — «ПРАВКА НЕ ЗАВЕРШЕНА»" in o["p"] and "В начале ответа" not in o["r"]
    assert o["no"] == "" and o["rej"] == ""


# ─────────────────────────── П3: мелочи Т9-А ───────────────────────────
def test_p3_needs_data_when_no_edit():
    """№3: «Требуется: санэпидзаключение…», «не хватает данных» заполнено, «стало» пустое — было «принято» без
    пометок и «Правка в ПМООС» без «НЕ ЗАВЕРШЕНА»."""
    from pmoos.output import answers_table as AT
    a3 = {"status": "accepted", "answer": "Требуется: 1) Санитарно-эпидемиологическое заключение.",
          "correction": "Добавление санитарно-эпидемиологического заключения",
          "missing_data": "Санитарно-эпидемиологическое заключение"}
    assert AT.review_flags(a3)[:2] == ["правка не завершена", "нужны данные"]
    assert AT._status_ru(a3).startswith("принято · правка не завершена · нужны данные")
    assert "НЕ ЗАВЕРШЕНА — требуется: получить недостающие данные: Санитарно" in AT._corr_label(a3)
    # ответ сам говорит, что данных не хватает
    assert AT.needs_data({"answer": "Для правки не хватает исходных данных по ЛОС."})
    # правка есть («стало» по тому) или «не хватает данных» — «нет» — пометки нет
    assert not AT.needs_data(dict(a3, volume_edits={"6.1": {"edit_shall": "Текст"}}))
    assert not AT.needs_data({"answer": "Правка не требуется.", "missing_data": "нет"})
    assert AT.review_flags({"status": "accepted", "answer": "Пояснение", "missing_data": "—"}) == []


def test_p3_xlsx_number_marks_and_legend(data_dir):
    from openpyxl import load_workbook
    from pmoos.output.answers_table import build_answers_table_xlsx, LEGEND
    _write_answers("Т9П3", [
        {"number": "5", "status": "accepted", "answer": "Ответ", "edit_was": "а", "edit_shall": "Высота ____ м"},
        {"number": "6", "status": "accepted", "answer": "Ответ", "edit_was": "а", "edit_shall": "б"},
        {"number": "7", "status": "proposed", "answer": "Ответ"},
        {"number": "8", "status": "rejected", "answer": "Ответ", "low_support": True},
    ])
    wb = load_workbook(build_answers_table_xlsx("Т9П3", out_path=data_dir / "о.xlsx"))
    nums = [r[0].value for r in wb["Ответы на замечания"].iter_rows(min_row=2)]
    assert nums == ["5 ⚠ПРОВЕРИТЬ", "6", "7 ⚠НЕ ПРОВЕРЕН", "8 ✗ОТКЛОНЁН ⚠БЕЗ ОПОРЫ"]
    leg = "\n".join(str(r[0].value) for r in wb["Пометки"].iter_rows())
    for mark in ("⚠ПРОВЕРИТЬ", "⚠НЕ ПРОВЕРЕН", "✗ОТКЛОНЁН", "⚠БЕЗ ОПОРЫ"):
        assert mark in leg and mark in LEGEND                     # всё, что стоит у номера, описано


def test_p3_fkko_code_not_document_number(data_dir):
    """№66: «Справка о классификации отходов (ФККО) – документ № 4 82 415 01 52 4» — код ФККО не реквизит."""
    from pmoos.output.answers_table import fkko_not_number, mark_text, _answer_body
    from pmoos.output.gaps import collect_gaps
    s = "Справка о классификации отходов (ФККО) – документ №\u202f4\u202f82\u202f415\u202f01\u202f52\u202f4"
    assert fkko_not_number(s) == "Справка о классификации отходов (ФККО) – код 4\u202f82\u202f415\u202f01\u202f52\u202f4"
    assert fkko_not_number("Паспорт отхода № 4 82 415 01 52 4") == "Паспорт отхода код ФККО 4 82 415 01 52 4"
    assert fkko_not_number("отход по ФККО № 48241501524") == "отход по ФККО код 48241501524"
    for keep in ("договор № 12345678901", "приказ № 1043 от 01.02.2020", "Протокол № 0456/23-01",
                 "документ № 4 82 415 01 52 4-1"):
        assert fkko_not_number(keep) == keep
    a = {"number": "66", "status": "accepted", "answer": "Ответ", "attachments": [s], "missing_data": "",
         "unsupported_numbers": ["56 (расчётное значение без расчёта)"], "calc_numbers": ["56"]}
    assert "документ №" not in mark_text(s, a) and "ПРИЛОЖИТЬ: Справка о классификации отходов (ФККО) – код 4 82" in \
        _answer_body(a).replace("\u202f", " ")
    _write_answers("Т9ФККО", [a])
    needs = [r["need"] for r in collect_gaps("Т9ФККО")["rows"]]
    assert needs and all("документ №" not in n and "код 4" in n for n in needs)


def test_p3_xlsx_shared_strings_for_excel2003(data_dir):
    """Т9-А: все три xlsx были inlineStr без xl/sharedStrings.xml — переведены на общую таблицу строк."""
    from openpyxl import load_workbook
    from pmoos.output.answers_table import build_deliverables, shared_strings
    _write_answers("Т9XLS", [
        {"number": "1", "status": "accepted", "remark": " Замечание <1> & «кавычки»", "answer": "Ответ",
         "edit_location": "Том 6.1", "edit_was": "Высота 10 м", "edit_shall": "Высота 12 м\nвторая строка",
         "unsupported_numbers": ["12 м"], "missing_data": "Справка ЦГМС", "attachments": ["Справка ЦГМС"]},
        {"number": "2", "status": "proposed", "remark": "Замечание <1> & «кавычки»", "answer": ""}])
    out = build_deliverables("Т9XLS", data_dir / "сдача")
    for k in ("answers_xlsx", "changes", "gaps"):
        p = Path(out[k])
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            sheets = "".join(z.read(n).decode("utf-8") for n in names if n.startswith("xl/worksheets/"))
            assert "xl/sharedStrings.xml" in names, k
            assert 'inlineStr' not in sheets and 't="s"' in sheets, k
            assert "sharedStrings+xml" in z.read("[Content_Types].xml").decode("utf-8")
            assert 'Target="sharedStrings.xml"' in z.read("xl/_rels/workbook.xml.rels").decode("utf-8")
            assert z.testzip() is None
        wb = load_workbook(p)
        vals = [c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None]
        assert vals and all(isinstance(v, (str, int, float)) for v in vals)
    ws = load_workbook(out["answers_xlsx"]).active
    row = [c.value for c in ws[2]]
    assert row[3] == " Замечание <1> & «кавычки»"                  # ведущий пробел сохранён (xml:space)
    assert "Высота 12 м [⚠ число не подтверждено]\nвторая строка" in row[4]
    # повторный перевод — без изменений (уже sharedStrings)
    before = Path(out["gaps"]).read_bytes()
    shared_strings(out["gaps"])
    assert Path(out["gaps"]).read_bytes() == before


def test_p3_captioned_single_digit_and_picket_marked_at_value():
    """Т9-А (ревизия кода): «2 (служащих — 2)» помечало «в 2 смены», а «служащих — 2,» оставалось без пометки."""
    from pmoos.output.answers_table import mark_text, review_flags, MARK_NUM
    t = "Работы ведутся в 2 смены по ПК 2, служащих — 2, табл. 2, п. 2 и 2 раза в сутки; МОП: 2."
    a = {"status": "accepted", "unsupported_numbers": ["2 (служащих — 2)", "2 (МОП — 2)"]}
    assert mark_text(t, a) == (f"Работы ведутся в 2 смены по ПК 2, служащих — 2 {MARK_NUM}, табл. 2, п. 2 и 2 раза в "
                               f"сутки; МОП: 2 {MARK_NUM}.")
    # с единицей — пометка после единицы; «2 служащих» — у числа перед подписью
    b = {"unsupported_numbers": ["2 (служащие — 2)"]}
    assert mark_text("служащие — 2 чел., всего 2 смены", b) == f"служащие — 2 чел. {MARK_NUM}, всего 2 смены"
    assert mark_text("2 служащих и 2 смены", b) == f"2 {MARK_NUM} служащих и 2 смены"
    # подписи в тексте нет — числа «2» не помечаются вовсе (значение убрано)
    assert mark_text("в 2 смены, табл. 2", a) == "в 2 смены, табл. 2"
    # пикет — у всего пикета, а не у любого «120»
    p = {"status": "accepted", "edit_shall": "участок км 35+200 – км 41+120", "edit_was": "x",
         "unsupported_numbers": ["120 (пикетаж км 41+120)"]}
    assert mark_text("участок км 35+200 – км 41+120, длина 120 м, 120 шт", p) == \
        f"участок км 35+200 – км 41+120 {MARK_NUM}, длина 120 м, 120 шт"
    assert "числа без источника" in review_flags(p)
    assert "числа без источника" not in review_flags(dict(p, edit_shall="участок км 35+200"))


def test_p3_program_reason_numbers_not_marked():
    """№27: причина приставки программы — перечень «что проверить»; числа в ней не помечаются (было «120 [⚠ …]
    (пикетаж км 41+120 [⚠ …])»), а в черновике ответа и «стало» — помечаются."""
    from pmoos.output.answers_table import _answer_body, MARK_NUM
    a = {"status": "accepted", "edit_was": "x", "edit_shall": "участок км 35+200 – км 41+120",
         "answer": ("ПРАВКА НЕ ЗАВЕРШЕНА — требуется: подтвердить числа в «стало» по источникам: 120 (пикетаж км "
                    "41+120). После получения данных правка вносится в: Том 6.2.\nЧерновик ответа: Участок км 35+200 – "
                    "км 41+120 уточнён."),
         "answer_overclaims": True, "overclaim_reason": "подтвердить числа", "unsupported_numbers": ["120 (пикетаж км 41+120)"]}
    body = _answer_body(a)
    head, rest = body.split("Черновик ответа: ", 1)
    assert MARK_NUM not in head and "120 (пикетаж км 41+120)" in head
    assert f"км 41+120 {MARK_NUM} уточнён" in rest and f"км 41+120 {MARK_NUM}»" in rest


# ─────────────────────────── П4: почему нет кнопки «Принять место» ───────────────────────────
def test_p4_candidate_blocked_shown_in_card_in_node(tmp_path):
    html = HTML.read_text(encoding="utf-8")
    assert 'blocked: c.candidate_blocked || "", mode: c.mode || ""' in html
    show = re.search(r"^function showAns\(i\) \{.*?^}\n", _js(), re.S | re.M).group(0)
    assert "blockedNotes((window._previewCh||{})[String(a.number)], (window._placeCands||{})[String(a.number)])" in show
    o = _node(tmp_path, _js_functions("blockedNotes") + r"""
console.log(JSON.stringify({
  b: blockedNotes([{volume: "6.1", blocked: "расчётное замечание — «стало» до расчёта", mode: "manual"},
                   {volume: "6.2", blocked: "", mode: "manual", hint: "ответ помечен <ПРАВКА НЕ ЗАВЕРШЕНА>"},
                   {volume: "6.3", blocked: "", mode: "replace", hint: ""}], []),
  cand: blockedNotes([{volume: "6.1", blocked: "x", mode: "manual"}], [{volume: "6.1"}]),
  none: blockedNotes(undefined, undefined)}));
""")
    assert "Том 6.1: кнопка «Принять место» не предлагается — расчётное замечание" in o["b"]
    assert "Том 6.2: кнопка «Принять место» не предлагается — ответ помечен &lt;ПРАВКА" in o["b"]
    assert "6.3" not in o["b"] and o["cand"] == "" and o["none"] == ""


def test_index_html_script_compiles():
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    r = subprocess.run([node, "--check", "-"], input=_js(), capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:400]


def test_fix_caption_number_bound_by_strength():
    """Т9fix, проверка Y2: «Из 2 служащих 2 в смену» с меткой «2 (служащих — 2)» — пометка у «2 служащих», а не у
    «2 в смену»; у подписи одно число: «—»/«:»/«|» после неё, иначе вплотную перед, иначе вплотную после;
    через запятую число к подписи не привязывается («МОП — 2, служащих»: двойка — МОП)."""
    from pmoos.output.answers_table import mark_text, MARK_NUM
    a = {"status": "accepted", "unsupported_numbers": ["2 (служащих — 2)"]}
    assert mark_text("Из 2 служащих 2 в смену", a) == f"Из 2 {MARK_NUM} служащих 2 в смену"
    assert mark_text("в 2 смены, служащих — 2,", a) == f"в 2 смены, служащих — 2 {MARK_NUM},"
    assert mark_text("служащих: 2.", a) == f"служащих: 2 {MARK_NUM}."
    assert mark_text("| служащих | 2 |", a) == f"| служащих | 2 {MARK_NUM} |"
    assert mark_text("«служащих» — 2", a) == f"«служащих» — 2 {MARK_NUM}"
    assert mark_text("2 служащих: 2 в смену", a) == f"2 служащих: 2 {MARK_NUM} в смену"   # форма детектора — первой
    assert mark_text("МОП — 2, служащих нет", a) == "МОП — 2, служащих нет"
    assert mark_text("для служащих, 2 раза в смену", a) == "для служащих, 2 раза в смену"
    # каждая подпись со своим числом — своя пометка (как у прочих неподтверждённых чисел)
    assert mark_text("2 служащих, служащих — 2", a) == f"2 {MARK_NUM} служащих, служащих — 2 {MARK_NUM}"


def test_fix_fkko_grouped_document_number_kept():
    """Т9fix, проверка Y2: «приказ № 8 12 345 67 89 1 от …» превращалось в «приказ код ФККО …». Группы 1-2-3-2-2-1
    без слова «ФККО» — код только при «отход…» перед ними и без признаков реквизита (вид документа перед «№» в той же
    части фразы, «от <дата>» после кода)."""
    from pmoos.output.answers_table import fkko_not_number
    for keep in ("приказ № 8 12 345 67 89 1 от", "приказ № 8 12 345 67 89 1 от 01.02.2020",
                 "отходы: приказ № 8 12 345 67 89 1 от", "приказ о классификации отходов № 8 12 345 67 89 1",
                 "договор № 8 12 345 67 89 1", "№ 4 82 415 01 52 4", "Лицензия на отходы № 8 12 345 67 89 1",
                 "отход по ФККО № 4 82 415 01 52 4 от 01.02.2020"):
        assert fkko_not_number(keep) == keep, keep
    assert fkko_not_number("отходы: лом (№ 4 82 415 01 52 4)") == "отходы: лом (код ФККО 4 82 415 01 52 4)"
    assert fkko_not_number("Паспорт отхода № 4 82 415 01 52 4, протокол № 12 от 01.01.2020") == \
        "Паспорт отхода код ФККО 4 82 415 01 52 4, протокол № 12 от 01.01.2020"
    assert fkko_not_number("актуальный перечень отходов № 4 82 415 01 52 4") == \
        "актуальный перечень отходов код ФККО 4 82 415 01 52 4"           # «акт» — только словом, не «актуальный»
    assert fkko_not_number("№ 4 82 415 01 52 4 по ФККО") == "код 4 82 415 01 52 4 по ФККО"


def test_t9_pdk_regex_linear_and_uprza_archive_no_duplicates(tmp_path):
    import time
    from pmoos.output import answers_table as AT
    from pmoos.output.uprza_export import _Writer
    t = time.time()
    assert AT._PDK_AFTER_RX.match(" " * 20000 + "x") is None
    assert time.time() - t < 0.5
    assert AT._PDK_AFTER_RX.match(" доли ПДК") and AT._PDK_AFTER_RX.match("ПДК") and AT._PDK_AFTER_RX.match("  долей  ПДК")
    f = tmp_path / "uprza_vybrosy.csv"
    for k in range(3):                       # три одинаковые выгрузки подряд
        w = _Writer(tmp_path)
        w.stamp = f"20261113-19000{k}"
        cand, fh = w.open(f, encoding="cp1251", backup=True)
        fh.write("код;г/с\n0301;1,5\n")
        fh.close()
    assert len(list((tmp_path / "_архив_выгрузок").glob("uprza_vybrosy.до-*.csv"))) == 1
    w = _Writer(tmp_path)
    w.stamp = "20261113-190009"
    cand, fh = w.open(f, encoding="cp1251", backup=True)   # содержимое прежнее — в архив не идёт
    fh.write("код;г/с\n0301;2,0\n")
    fh.close()
    w = _Writer(tmp_path)
    w.stamp = "20261113-190010"
    cand, fh = w.open(f, encoding="cp1251", backup=True)   # изменённое — уходит в архив
    fh.write("код;г/с\n0301;2,0\n")
    fh.close()
    assert len(list((tmp_path / "_архив_выгрузок").glob("uprza_vybrosy.до-*.csv"))) == 2
