# -*- coding: utf-8 -*-
"""Т8 (ревизия кода, критерии Б5/Б6): пометки в сдаточных документах, «Принять все», предпросмотр правки,
текст ЗАДАНИЯ_УПРЗА. Синтетика; реальные ответы проверяются отдельно (песочница Т8fix_C).

C1 — выдумки помечаются независимо от статуса (и у «правки» эксперта), убранная экспертом — без пометки;
C2 — неподтверждённые и расчётные числа помечаются после числа с единицей, не внутри дат/ФККО/номеров;
C3 — пометки от флагов, а не от «принято»; «Принять все» берёт только ответы без пометок (и на сервере);
C4 — ВЕДОМОСТЬ: «не хватает данных» помечается по спискам ответа; C5 — ТАБЛИЦА изменений так же;
C6 — предпросмотр: «станет» целиком, подсветка отличий по словам (LCS на JS); C7 — ЗАДАНИЕ_УПРЗА;
C8 — все сдаточные одной командой (build_deliverables), answers.json не меняется."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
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


# ─────────────────────────── C1: выдумки независимо от статуса ───────────────────────────
def test_c1_edited_text_marked_not_erased_and_removed_entity_unmarked():
    from pmoos.output.answers_table import _mark_unconfirmed, MARK_ENT
    a = {"status": "edited", "unsupported_entities": ["ООО «ЭкоТех»", "лицензия № 12345-2023"]}
    # эксперт поправил только «где» — выдумки в тексте остались: помечены, но не стёрты
    out = _mark_unconfirmed("Вывоз ООО «ЭкоТех» по лицензия № 12345-2023.", a)
    assert out == f"Вывоз ООО «ЭкоТех» {MARK_ENT} по лицензия № 12345-2023 {MARK_ENT}."
    # эксперт убрал выдумку из текста — пометки нет
    assert _mark_unconfirmed("Вывоз специализированной организацией по договору.", a) == \
        "Вывоз специализированной организацией по договору."
    # у ответа ИИ (принят/предложен) — как раньше: заглушка
    for st in ("accepted", "proposed"):
        o2 = _mark_unconfirmed("Вывоз ООО «ЭкоТех».", dict(a, status=st))
        assert "ЭкоТех" not in o2 and "____ (уточнить)" in o2


def test_c1_word_boundaries_and_short_forms():
    from pmoos.output.answers_table import _mark_unconfirmed, MARK_ENT
    # «Том 1» — не часть «Том 1.2»; «№ 12» — не часть «№ 1234» (ревью Т8: «____ (уточнить)34»)
    a = {"status": "edited", "unsupported_entities": ["Том 1", "№ 12"]}
    assert _mark_unconfirmed("см. Том 1.2 и приказ № 1234", a) == "см. Том 1.2 и приказ № 1234"
    assert _mark_unconfirmed("см. Том 1, п. 5", a) == f"см. Том 1 {MARK_ENT}, п. 5"
    # «№ 0456/23-01 от 15.06.2023» (узкие пробелы, неразрывный дефис) в другом поле стоит без даты и с обычным пробелом
    b = {"status": "accepted", "unsupported_entities": ["№\u202f0456/23\u201101 от\u202f15.06.2023"]}
    o = _mark_unconfirmed("необходимо предоставить данные из Протокола № 0456/23-01 и отчёта", b)
    assert "0456" not in o and "Протокола ____ (уточнить) и отчёта" in o
    # «ООО «ЭкоТех»» в «приложить» записано без формы собственности
    c = {"status": "accepted", "unsupported_entities_att": ["ООО «ЭкоТех»"]}
    assert "ЭкоТех" not in _mark_unconfirmed("Договор с «ЭкоТех» на вывоз", c)


def test_c1_answers_table_edited_answer_keeps_marks(data_dir):
    from pmoos.output.answers_table import build_answers_table_docx, MARK_ENT
    from docx import Document
    _write_answers("Т8C1", [{"number": "41", "status": "edited", "answer": "Отходы передаются ООО «ЭкоТех».",
                             "user_answer": "Отходы передаются ООО «ЭкоТех».", "edit_location": "Том 6.1, п. 5.7",
                             "edit_shall": "Отходы IV класса передаются ООО «ЭкоТех».",
                             "unsupported_entities": ["ООО «ЭкоТех»"]}])
    p = build_answers_table_docx("Т8C1", out_path=data_dir / "о.docx")
    cell = Document(str(p)).tables[0].rows[1].cells[4].text
    assert cell.count(MARK_ENT) == 2                     # и в ответе, и в «СТАЛО»


# ─────────────────────────── C2: числа ───────────────────────────
def test_c2_unconfirmed_and_calc_numbers_marked_after_unit():
    from pmoos.output.answers_table import mark_text, MARK_NUM, MARK_CALC
    a = {"status": "accepted", "unsupported_numbers": ["0,2 м", "41 чел", "0,667", "2.5 (расчётное значение без расчёта)"],
         "calc_numbers": ["2.5"], "unsupported_numbers_side": {"calc_task": ["30 л/с"]}}
    t = mark_text("Высота 0,2 м, рост 2,5 %/год; рабочие — 41 чел., T (0,667 года); 0,2 т.", a)
    assert f"0,2 м {MARK_NUM}," in t
    assert f"2,5 %/год {MARK_CALC};" in t                 # пометка после всей единицы «%/год»
    assert f"41 чел. {MARK_NUM}," in t                    # точка сокращения остаётся при единице
    assert f"(0,667 {MARK_NUM} года)" in t
    assert "0,2 т." in t and t.count(MARK_NUM) == 3       # то же число с другой единицей — не помечается
    # задание расчётчику: число из unsupported_numbers_side
    assert mark_text("Расход ЛОС № 1 — 30 л/с, № 2 — 25 л/с.", a) == f"Расход ЛОС № 1 — 30 л/с {MARK_NUM}, № 2 — 25 л/с."


def test_c2_not_inside_dates_fkko_document_numbers_and_codes():
    from pmoos.output.answers_table import mark_text, MARK_NUM
    a = {"status": "accepted", "unsupported_numbers": ["30", "00023", "100", "15", "52"],
         "calc_numbers": ["2023"]}
    s = ("Протокол № 30 от 15.06.2023; сертификат РОСС RU.CG04.H00023; светильник «Волна LED-100»; "
         "ФККО 4 71 101 01 52 1; ГОСТ 12.1.005-88; табл. 5.16; 2023 г.")
    # контроль: то же число как значение помечается — внутри даты/ФККО/номера/кода/норматива нет
    assert mark_text(s + "; итого 30; ", a) == s + f"; итого 30 {MARK_NUM}; "
    # номер источника выбросов — идентификатор (реальный №14: ИЗА 6001 есть в томах), расстояние — значение
    b = {"status": "accepted", "unsupported_numbers_side": {"calc_task": ["6001", "19 м"]}}
    assert mark_text("рассеивание от источники выбросов 6001 и ИЗА 6001, 6002; до точки 19 м", b) == \
        f"рассеивание от источники выбросов 6001 и ИЗА 6001, 6002; до точки 19 м {MARK_NUM}"


def test_c2_calc_number_copied_from_was_not_marked_and_idempotent():
    from pmoos.output.answers_table import mark_text, MARK_CALC
    a = {"status": "accepted", "calc_numbers": ["2", "435"], "edit_was": "проводился на высоте 2 м",
         "unsupported_numbers": ["2 (расчётное значение без расчёта)", "435 (расчётное значение без расчёта)"]}
    t = mark_text("проводился на высоте 2 м; площадка 445х435 м, шаг 25х25 м", a)
    assert "высоте 2 м;" in t and f"445х435 м {MARK_CALC}," in t and "25х25 м" in t
    assert mark_text(t, a) == t                            # повторная пометка не ставится
    # расчётные доли ПДК (calc_numbers «0,5 ПДК»)
    p = {"status": "accepted", "calc_numbers": ["0,5 ПДК"]}
    assert mark_text("на границе 0,5 ПДК по NO2", p) == f"на границе 0,5 ПДК {MARK_CALC} по NO2"


def test_c2_answers_table_body_marks_fields_but_not_was():
    from pmoos.output.answers_table import _answer_body, MARK_NUM
    a = {"status": "accepted", "answer": "Высота трубы 12 м.", "edit_was": "Высота трубы 10 м",
         "edit_shall": "Высота трубы 12 м", "unsupported_numbers": ["12 м"], "edit_location": "Том 6.1, п. 3"}
    body = _answer_body(a)
    assert body.count(MARK_NUM) == 2                      # ответ и «СТАЛО»
    assert "БЫЛО: «Высота трубы 10 м»" in body            # цитата тома — дословно


# ─────────────────────────── C3: пометки от флагов, «Принять все» ───────────────────────────
def test_c3_flags_not_status_drive_marks():
    from pmoos.output.answers_table import review_flags, edit_incomplete, _status_ru, _number_mark, _corr_label
    base = {"status": "accepted", "edit_shall": "Высота источника ____ м", "correction": "уточнена высота"}
    assert edit_incomplete(base) and "правка не завершена" in review_flags(base)       # поле «____»
    su = {"status": "accepted", "edit_shall": "СЗЗ 300 м", "shall_unverified": True, "unsupported_numbers": ["300 м"]}
    assert edit_incomplete(su) and not su.get("answer_overclaims")                    # не только answer_overclaims
    assert _status_ru(su) == "принято · правка не завершена · числа без источника"
    assert _number_mark(su) == " ⚠ПРОВЕРИТЬ" and "НЕ ЗАВЕРШЕНА" in _corr_label(su)
    ok = {"status": "accepted", "edit_was": "земли отсутствуют", "edit_shall": "земли присутствуют"}
    assert review_flags(ok) == [] and _number_mark(ok) == "" and not edit_incomplete(ok)
    assert _number_mark(dict(ok, status="proposed")) == " ⚠НЕ ПРОВЕРЕН"
    assert review_flags(dict(su, status="rejected")) == []
    calc = {"status": "accepted", "calc_task": "Пересчитать рассеивание", "foreign_pk_values": ["82 чел. — ПК 1"]}
    # расчётное замечание без «стало» эксперта — правка не завершена (Т8, доработка 13.11: №2, 13, 21, 58)
    assert set(review_flags(calc)) == {"правка не завершена", "нужен расчёт", "показатель другого ПК"}
    # эксперт убрал выдумку из текста — пометки «ссылки без источника» нет, хотя список не пересчитан
    gone = {"status": "edited", "edit_shall": "Вывоз по договору", "unsupported_entities": ["ООО «ЭкоТех»"]}
    assert review_flags(gone) == []


def test_c3_server_bulk_accept_only_without_flags(data_dir):
    import app.gui.server as S
    from pmoos.pipeline.block1_answers import load_answers
    _write_answers("Т8C3", [
        {"number": "1", "status": "proposed", "answer": "Ответ без пометок", "edit_shall": "земли присутствуют",
         "edit_was": "земли отсутствуют"},
        {"number": "2", "status": "proposed", "answer": "ПРАВКА НЕ ЗАВЕРШЕНА — требуется …", "answer_overclaims": True},
        {"number": "3", "status": "proposed", "answer": "Выдумка", "edit_shall": "Вывоз ООО «ЭкоТех»",
         "unsupported_entities": ["ООО «ЭкоТех»"]},
        {"number": "4", "status": "proposed", "answer": "", "needs_ai": True},
    ])
    r = S.api_decide({}, {"project": "Т8C3", "numbers": ["1", "2", "3", "4"], "status": "accepted", "bulk": True})
    assert r["count"] == 1 and r["kept"] == ["2", "3"] and r["skipped"] == ["4"]
    assert r["message"].startswith("принято 1, оставлено на проверку 2 (есть пометки)")
    st = {a["number"]: a["status"] for a in load_answers("Т8C3")["answers"]}
    assert st == {"1": "accepted", "2": "proposed", "3": "proposed", "4": "proposed"}
    # несколько номеров без bulk — то же правило; один номер (эксперт посмотрел ответ) — принимается
    assert S.api_decide({}, {"project": "Т8C3", "numbers": ["2", "3"], "status": "accepted"})["count"] == 0
    assert S.api_decide({}, {"project": "Т8C3", "numbers": ["3"], "status": "accepted"})["count"] == 1
    assert S.api_decide({}, {"project": "Т8C3", "numbers": [], "status": "accepted"})["count"] == 0
    # интерфейс получает пометки и поля, которые карточка ответа уже показывала
    rows = {a["number"]: a for a in S.api_answers({"project": "Т8C3"}, None)["answers"]}
    assert rows["2"]["review_flags"] == ["правка не завершена"] and rows["1"]["review_flags"] == []
    assert "unsupported_entities_att" in rows["1"] and "unsupported_numbers_side" in rows["1"]
    # принятый ответ с пометкой — в таблице «⚠ПРОВЕРИТЬ» и пометки в «Статусе» (не «просто принято»)
    from pmoos.output.answers_table import _number_mark, _status_ru
    a3 = next(a for a in load_answers("Т8C3")["answers"] if a["number"] == "3")
    assert a3["status"] == "accepted" and _number_mark(a3) == " ⚠ПРОВЕРИТЬ"
    assert _status_ru(a3) == "принято · ссылки/реквизиты без источника"


def test_c3_index_html_badges_and_decide_all_use_flags():
    html = HTML.read_text(encoding="utf-8")
    m = re.search(r"async function decideAll\(status\) \{.*?\n\}", html, re.S)
    assert m and "review_flags" in m.group(0) and "bulk: true" in m.group(0)
    assert "numbers: clean.map(" in m.group(0) and "оставлено на проверку" in m.group(0)   # с пометками — не шлются
    sel = re.search(r"async function decideSel\(status\) \{.*?\n\}", html, re.S).group(0)
    # подтверждение — по пометкам с сервера, и у отклонённого ответа (перекрёстная проверка Т8)
    assert '(a.review_flags||[]).length && !confirm(' in sel
    # бейджи — от пометок проверки, а не от «принят» (раньше — только answer_overclaims)
    assert "flagCls(a)" in html and 'a.answer_overclaims && a.status!=="rejected" ? "w"' not in html
    assert "Принять все без пометок" in html


# ─────────────────────────── C4: ВЕДОМОСТЬ ───────────────────────────
def test_c4_gaps_missing_data_marked(data_dir):
    from pmoos.output.gaps import collect_gaps, build_gaps_xlsx
    _write_answers("Т8C4", [
        {"number": "10", "status": "accepted", "remark": "Обосновать интенсивность",
         "missing_data": "Нет данных из Протокола № 0456/23-01 и письма ООО «ДорМониторинг»",
         "attachments": ["Протокол № 0456/23\u201101 от 15.06.2023"],
         "unsupported_entities": ["№\u202f0456/23\u201101 от\u202f15.06.2023"],
         "unsupported_entities_att": ["ООО «ДорМониторинг»"]},
        {"number": "11", "status": "edited", "remark": "р", "missing_data": "Справка ООО «ЭкоТех» о вывозе",
         "unsupported_entities": ["ООО «ЭкоТех»"]},
    ])
    g = collect_gaps("Т8C4")
    needs = {r["number"]: [] for r in g["rows"]}
    for r in g["rows"]:
        needs[r["number"]].append(r["need"])
    joined = " | ".join(needs["10"])
    assert "0456" not in joined and "ДорМониторинг" not in joined and joined.count("____ (уточнить)") >= 3
    assert needs["11"] == ["Справка ООО «ЭкоТех» [⚠ нет в источниках] о вывозе"]
    assert build_gaps_xlsx("Т8C4", out_path=data_dir / "в.xlsx").exists()


# ─────────────────────────── C5: ТАБЛИЦА изменений ───────────────────────────
def test_c5_changes_table_consistent_with_answers_table(data_dir):
    from openpyxl import load_workbook
    from pmoos.output.changes_table import changes_rows, build_changes_xlsx
    from pmoos.output.answers_table import MARK_NUM, MARK_ENT
    _write_answers("Т8C5", [
        {"number": "6", "status": "accepted", "edit_location": "Том 6.1, п. 4.1.1", "edit_was": "Численность 70 чел.",
         "edit_shall": "Численность 67 чел. по ГОСТ 12.3.001-84", "shall_unverified": True,
         "unsupported_numbers": ["67 чел"], "unsupported_entities": ["ГОСТ 12.3.001-84"]},
        {"number": "7", "status": "edited", "edit_was": "а", "edit_shall": "Вывоз ООО «ЭкоТех»",
         "unsupported_entities": ["ООО «ЭкоТех»"]},
        {"number": "8", "status": "accepted", "edit_was": "земли отсутствуют", "edit_shall": "земли присутствуют"},
        {"number": "9", "status": "accepted", "edit_was": "Высота 5 м", "edit_shall": "Высота ____ м",
         "calc_task": "Пересчитать для расхода 30 л/с", "unsupported_numbers_side": {"calc_task": ["30 л/с"]}},
    ])
    rows = {r["number"]: r for r in changes_rows("Т8C5")}
    # задание расчётчику — отдельной колонкой, числа без источника помечены (C2)
    assert rows["9"]["calc_task"] == f"Пересчитать для расхода 30 л/с {MARK_NUM}"
    assert rows["9"]["shall"] == "[ПРАВКА НЕ ЗАВЕРШЕНА] Высота ____ м"
    r6 = rows["6"]
    assert r6["shall"].startswith("[ПРАВКА НЕ ЗАВЕРШЕНА] ")                    # без answer_overclaims
    assert f"67 чел. {MARK_NUM}" in r6["shall"] and f"ГОСТ 12.3.001-84 {MARK_ENT}" in r6["shall"]
    assert r6["was"] == "Численность 70 чел."
    assert rows["7"]["shall"] == f"Вывоз ООО «ЭкоТех» {MARK_ENT}"                # «правка» эксперта — помечена
    assert rows["8"]["shall"] == "земли присутствуют" and rows["8"]["flags"] == []
    ws = load_workbook(build_changes_xlsx("Т8C5", out_path=data_dir / "т.xlsx")).active
    st = {str(r[0].value): r[5].value for r in ws.iter_rows(min_row=2)}
    assert st["6"] == "принят · правка не завершена · ссылки/реквизиты без источника · числа без источника"
    assert st["8"] == "принят"
    assert ws.cell(row=1, column=7).value == "Задание расчётчику"
    assert {str(r[0].value): r[6].value for r in ws.iter_rows(min_row=2)}["9"].endswith(MARK_NUM)


# ─────────────────────────── C6: предпросмотр, подсветка отличий ───────────────────────────
def _js_functions(*names: str) -> str:
    html = HTML.read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
    esc = re.search(r"^const esc = .*?;\n", js, re.S | re.M).group(0)
    return esc + "".join(re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M).group(0) for n in names)


def test_c6_word_diff_lcs_in_node(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка подсветки на JS пропущена")
    f = tmp_path / "diff.js"
    f.write_text(_js_functions("diffTokens", "joinWords", "diffWords", "diffHtml") + r"""
const out = {};
out.a = diffHtml("земли лесного фонда отсутствуют", "земли лесного фонда присутствуют: кварталы 178");
out.b = diffHtml("a b c d e f", "a x c d y f");
out.c = diffHtml("", "новый текст");
out.d = diffWords("пред-\nставлены в Приложении 3.2", "представлены в Приложении 3.2");
out.e = diffHtml("<b>&", "<b>& x");
out.units = diffHtml("5 мг и 3 мВ", "5 Мг и 3 МВ");
out.hyphen = diffHtml("Обход северо-\nзападной части", "Обход северозападной части");
const big = Array.from({length: 3000}, (_, i) => "w" + i).join(" ");
out.f = diffWords(big, big.replace("w1500 ", "")).filter(o => o.t !== "=");
console.log(JSON.stringify(out));
""", encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:400]
    o = json.loads(r.stdout)
    assert o["a"]["was"] == 'земли лесного фонда <span class="dd">отсутствуют</span>'
    assert o["a"]["shall"] == 'земли лесного фонда <span class="di">присутствуют: кварталы 178</span>'
    assert o["b"]["was"] == 'a <span class="dd">b</span> c d <span class="dd">e</span> f'
    assert o["b"]["shall"] == 'a <span class="di">x</span> c d <span class="di">y</span> f'
    assert o["c"] == {"was": "", "shall": '<span class="di">новый текст</span>'}
    assert '<span class="dd">мг</span>' in o["units"]["was"]
    assert '<span class="di">МВ</span>' in o["units"]["shall"]
    assert "северо-\nзападной" in o["hyphen"]["was"]
    assert [x["t"] for x in o["d"]] == ["="]                      # перенос слова из PDF — не отличие
    assert o["e"]["shall"] == '&lt;b&gt;&amp; <span class="di">x</span>'   # текст экранируется
    assert o["f"] == [{"t": "-", "a": "w1500"}]


def test_c6_preview_shows_full_texts_and_candidates_whole():
    html = HTML.read_text(encoding="utf-8")
    assert "c.shall_full || c.correction" in html and "c.was_full || c.was" in html
    assert "c.text.slice(0, 500)" not in html and "(c.shall||\"\").slice(0, 600)" not in html
    assert "candBody(c)" in html and "previewBlock" in html and "toggleClip" in html
    assert ".dd{" in html and ".di{" in html and "line-through" in html
    node = shutil.which("node")
    if node:
        js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
        r = subprocess.run([node, "--check", "-"], input=js, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stderr[:400]


# ─────────────────────────── C7: ЗАДАНИЕ_УПРЗА ───────────────────────────
def test_c7_uprza_task_text(tmp_path):
    from pmoos.output.uprza_export import _write_task_txt
    p = _write_task_txt(tmp_path / "ЗАДАНИЕ_УПРЗА.txt", "П", [], {})
    t = Path(p).read_text(encoding="utf-8-sig")
    assert "«имя (2).csv»" in t and "Открывайте файл с «(2)»" in t
    assert "НЕ наибольший годовой выброс" in t
    assert "ДИАПАЗОН ТЕКСТОМ" in t and "разверните диапазон вручную" in t
    for bad in ("ВСЕ распознанные строки", "ок — ", "вещества по источникам", "НЕ ПОПАДЁТ", "UTF-8-BOM",
                "без искажений"):
        assert bad not in t, bad


# ─────────────────────────── C8: перевыпуск сдаточных одной командой ───────────────────────────
def test_c8_build_deliverables_reads_only(data_dir):
    from docx import Document
    from pmoos.output.answers_table import build_deliverables, LEGEND
    p = _write_answers("Т8C8", [
        {"number": "1", "status": "accepted", "remark": "р", "answer": "Высота 12 м.", "edit_location": "Том 6.1",
         "edit_was": "Высота 10 м", "edit_shall": "Высота 12 м", "unsupported_numbers": ["12 м"],
         "missing_data": "Справка ЦГМС", "attachments": ["Справка ЦГМС"]},
    ])
    before = p.read_bytes()
    out = build_deliverables("Т8C8", data_dir / "сдача")
    assert set(out) == {"answers_docx", "answers_xlsx", "changes", "gaps"}
    assert all(Path(v).exists() and Path(v).parent == data_dir / "сдача" for v in out.values())
    assert p.read_bytes() == before                                  # ответы не перезаписаны
    d = Document(str(out["answers_docx"]))
    assert LEGEND in "\n".join(x.text for x in d.paragraphs)
    assert d.tables[0].rows[1].cells[0].text == "1 ⚠ПРОВЕРИТЬ"
    # то же из интерфейса: «📋 Все сдаточные документы заново» (папка out проекта)
    import app.gui.server as S
    from pmoos.paths import project_paths
    paths = S.api_export({}, {"project": "Т8C8", "kind": "deliverables"})["paths"]
    assert len(paths) == 4 and all(Path(v).parent == project_paths("Т8C8")["out"] and Path(v).exists()
                                   for v in paths.values())
    assert p.read_bytes() == before


# ───────────── ДОРАБОТКА по перекрёстной проверке Т8 (находки проверяющих) ─────────────
def test_r1_server_bulk_skips_decided_answers_rejected_with_flags_stays(data_dir):
    """Подтверждено проверкой: отклонённый ответ с answer_overclaims проходил пакетное принятие (у отклонённого
    review_flags пуст). Пакет берёт только «предложен»; принятые/исправленные/отклонённые не трогает."""
    import app.gui.server as S
    from pmoos.pipeline.block1_answers import load_answers
    from pmoos.output.answers_table import review_flags
    _write_answers("Т8R1", [
        {"number": "1", "status": "proposed", "answer": "Ответ без пометок"},
        {"number": "5", "status": "rejected", "answer": "ПРАВКА НЕ ЗАВЕРШЕНА", "answer_overclaims": True},
        {"number": "6", "status": "rejected", "answer": "Чистый, но отклонён экспертом"},
        {"number": "7", "status": "edited", "answer": "ИИ", "user_answer": "Текст эксперта"},
    ])
    r = S.api_decide({}, {"project": "Т8R1", "numbers": ["1", "5", "6", "7", "9"], "status": "accepted", "bulk": True})
    assert r["count"] == 1 and r["decided"] == ["5", "6", "7"] and r["kept"] == []
    assert "уже решены экспертом (не тронуты) — 3" in r["message"]
    st = {a["number"]: a["status"] for a in load_answers("Т8R1")["answers"]}
    assert st == {"1": "accepted", "5": "rejected", "6": "rejected", "7": "edited"}
    assert next(a for a in load_answers("Т8R1")["answers"] if a["number"] == "7")["user_answer"] == "Текст эксперта"
    # пометки отклонённого: в документах их нет, а сервер отдаёт их интерфейсу (подтверждение при принятии)
    a5 = next(a for a in load_answers("Т8R1")["answers"] if a["number"] == "5")
    assert review_flags(a5) == [] and review_flags(a5, any_status=True) == ["правка не завершена"]
    rows = {a["number"]: a for a in S.api_answers({"project": "Т8R1"}, None)["answers"]}
    assert rows["5"]["review_flags"] == ["правка не завершена"] and rows["6"]["review_flags"] == []
    # v0.80. Пустую служебную пометку нельзя сделать ответом даже по одному номеру.
    with pytest.raises(ValueError, match="До согласования"):
        S.api_decide({}, {"project": "Т8R1", "numbers": ["5"], "status": "accepted"})
    assert next(a for a in load_answers("Т8R1")["answers"] if a["number"] == "5") == a5
    # Индивидуальный возврат отклонённого полноценного ответа по-прежнему работает.
    assert S.api_decide({}, {"project": "Т8R1", "numbers": ["6"], "status": "accepted"})["count"] == 1


def test_r2_every_occurrence_marked_in_both_modes():
    """Подтверждено проверкой: помечалось только первое вхождение сущности."""
    from pmoos.output.answers_table import mark_text, MARK_ENT
    norm = {"status": "proposed", "unsupported_entities": ["СанПиН 2.1.3684-21"]}
    assert mark_text("СанПиН 2.1.3684-21 первый. И ещё СанПиН 2.1.3684-21 второй.", norm) == \
        f"СанПиН 2.1.3684-21 {MARK_ENT} первый. И ещё СанПиН 2.1.3684-21 {MARK_ENT} второй."
    ed = {"status": "edited", "unsupported_entities": ["ООО «ЭкоТех»"]}
    assert mark_text(f"ООО «ЭкоТех» {MARK_ENT} и снова ООО «ЭкоТех»", ed) == \
        f"ООО «ЭкоТех» {MARK_ENT} и снова ООО «ЭкоТех» {MARK_ENT}"
    # короткая форма в другом месте того же текста — тоже; вложенная в полную — один раз
    assert mark_text("ООО «ЭкоТех» вывозит; договор с «ЭкоТех» на 2025", ed) == \
        f"ООО «ЭкоТех» {MARK_ENT} вывозит; договор с «ЭкоТех» {MARK_ENT} на 2025"
    # заглушка у ответа ИИ — во всех местах; название документа — у каждого
    acc = {"status": "accepted", "unsupported_entities": ["ООО «ЭкоТех»", "название документа «Расчёт выбросов»"]}
    assert mark_text("ООО «ЭкоТех» и ООО «ЭкоТех» по Методике «Расчёт выбросов», см. «Расчёт выбросов»", acc) == \
        f"____ (уточнить) и ____ (уточнить) по Методике «Расчёт выбросов» {MARK_ENT}, см. «Расчёт выбросов» {MARK_ENT}"


def test_r3_number_at_sentence_end_marked_before_dot():
    """Мелочь проверки: «значение 0,5.» оставалось без пометки; пометка — перед точкой конца предложения,
    единица и «ПДК» следующего предложения к числу не цепляются, номер пункта списка — не значение."""
    from pmoos.output.answers_table import mark_text, MARK_NUM
    a = {"status": "accepted", "unsupported_numbers": ["0,5", "15", "5 ч"], "calc_numbers": ["0,7"]}
    assert mark_text("значение 0,5.", a) == f"значение 0,5 {MARK_NUM}."
    assert mark_text("значение 0,5. Далее", a) == f"значение 0,5 {MARK_NUM}. Далее"
    assert mark_text("значение 0,5.5", a) == "значение 0,5.5"
    s = "15. Общие положения\nвсего 15. Часть работ 5. Часы; итого 0,7. ПДК"
    assert mark_text(s, a) == f"15. Общие положения\nвсего 15 {MARK_NUM}. Часть работ 5. Часы; итого 0,7. ПДК"


def test_r4_requisite_with_title_case_and_compound_designation():
    """Мелочь проверки: «Протокол № 12 от …» не находился в «протокол № 12 от …» и в короткой форме; «ФЗ № 7»
    помечался внутри «ФЗ № 7-ФЗ»; дата закона — пометка после номера закона, а не между ними."""
    from pmoos.output.answers_table import mark_text, MARK_ENT, _variants
    assert _variants("Протокол № 12 от 01.02.2023") == ["Протокол № 12 от 01.02.2023", "№ 12 от 01.02.2023",
                                                        "Протокол № 12"]
    ed = {"status": "edited", "unsupported_entities": ["ООО «ЭкоТех»", "Протокол № 12 от 01.02.2023"]}
    assert mark_text("Вывоз ООО «ЭкоТех», протокол № 12 от 01.02.2023, №123; по № 12 от 01.02.2023", ed) == \
        (f"Вывоз ООО «ЭкоТех» {MARK_ENT}, протокол № 12 от 01.02.2023 {MARK_ENT}, №123; "
         f"по № 12 от 01.02.2023 {MARK_ENT}")
    # у ответа ИИ — заглушка и в тексте с другим регистром
    assert mark_text("согласно протокол № 12 от 01.02.2023", dict(ed, status="accepted")) == "согласно ____ (уточнить)"
    fz = {"status": "edited", "unsupported_entities": ["ФЗ № 7"]}
    assert mark_text("ФЗ № 7-ФЗ и ФЗ № 7.", fz) == f"ФЗ № 7-ФЗ {MARK_ENT} и ФЗ № 7 {MARK_ENT}."
    # у ответа ИИ составное обозначение не режется заглушкой («____ (уточнить)-ФЗ»), а помечается целиком
    out = mark_text("по ФЗ № 7-ФЗ.", dict(fz, status="accepted"))
    assert out == f"по ФЗ № 7-ФЗ {MARK_ENT}." and "(уточнить)" not in out
    law = {"status": "accepted", "unsupported_entities": ["дата закона 10.01.2002"]}
    assert mark_text("Закон от 10.01.2002 № 7-ФЗ; ещё от 10.01.2002 г. и 10.01.2002", law) == \
        f"Закон от 10.01.2002 № 7-ФЗ {MARK_ENT}; ещё от 10.01.2002 г. {MARK_ENT} и 10.01.2002 {MARK_ENT}"


def test_r5_compound_unit_same_base_as_detector():
    """Мелочь проверки: при метке «2,5 т» число «2,5 т/год» оставалось без пометки. Сравнение — по основе
    семейства единицы, как у детектора: «т/год» ~ «т», а «м/с» ≠ «м»."""
    from pmoos.output.answers_table import mark_text, MARK_NUM
    assert mark_text("Масса 2,5 т, 2,5 т/год", {"status": "accepted", "unsupported_numbers": ["2,5 т"]}) == \
        f"Масса 2,5 т {MARK_NUM}, 2,5 т/год {MARK_NUM}"
    assert mark_text("Масса 2,5 т/год. И 2,5 т.", {"status": "accepted", "unsupported_numbers": ["2,5 т/год"]}) == \
        f"Масса 2,5 т/год {MARK_NUM}. И 2,5 т {MARK_NUM}."
    assert mark_text("Скорость 5 м/с и 5 м", {"status": "accepted", "unsupported_numbers": ["5 м"]}) == \
        f"Скорость 5 м/с и 5 м {MARK_NUM}"


def test_r7_unit_mark_before_sentence_end_dot_abbreviation_kept():
    """Мелочь проверки (реальные №19/64/34): «500 м. [⚠ …] Удаленность» — пометка читалась как относящаяся к
    следующему предложению. Перед точкой конца предложения; точка сокращения «чел.» внутри — при единице."""
    from pmoos.output.answers_table import mark_text, MARK_NUM
    a = {"status": "accepted", "unsupported_numbers": ["500 м", "41 чел"]}
    assert mark_text("восточнее д. Новоселье, 500 м. Удаленность", a) == \
        f"восточнее д. Новоселье, 500 м {MARK_NUM}. Удаленность"
    assert mark_text("до 500 м.", a) == f"до 500 м {MARK_NUM}."
    assert mark_text("рабочие — 41 чел., из них", a) == f"рабочие — 41 чел. {MARK_NUM}, из них"
    assert mark_text("рабочие — 41 чел. в смену", a) == f"рабочие — 41 чел. {MARK_NUM} в смену"
    assert mark_text("рабочие — 41 чел. Далее", a) == f"рабочие — 41 чел {MARK_NUM}. Далее"
    # реальные №6/13/…: «— 54 чел. (мужчины — 100%)» — точка сокращения перед скобкой, не конец предложения
    assert mark_text("смену — 41 чел. (мужчины)", a) == f"смену — 41 чел. {MARK_NUM} (мужчины)"
    assert mark_text("до 500 м.\nДалее", a) == f"до 500 м {MARK_NUM}.\nДалее"


def test_r8_number_flags_follow_marks():
    """«Числа без источника» в «Статусе» и бейдже — ровно когда в текстах стоит пометка числа (было: по числу
    без единицы — «0,2 т» давало флаг при метке «0,2 м», хотя пометки нет; «0,5.» — пометка без флага)."""
    from pmoos.output.answers_table import review_flags
    assert review_flags({"status": "accepted", "edit_shall": "значение 0,2 т", "unsupported_numbers": ["0,2 м"]}) == []
    assert review_flags({"status": "accepted", "edit_shall": "значение 0,5.", "unsupported_numbers": ["0,5"]}) == \
        ["числа без источника"]


def test_r6_diff_keeps_line_breaks_in_node(tmp_path):
    """Мелочь проверки: в подсветке отличий терялись переносы строк — таблица «| 1 | a |\\n| 2 | b |» и абзацы
    показывались одной строкой."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка подсветки на JS пропущена")
    f = tmp_path / "diff_nl.js"
    f.write_text(_js_functions("diffTokens", "joinWords", "diffWords", "diffHtml") + r"""
const out = {};
out.t = diffHtml("| 1 | a |\n| 2 | b |", "| 1 | a |\n| 2 | c |");
out.p = diffHtml("Абзац один.\n\nАбзац два.", "Абзац один.\n\nАбзац два изменён.");
out.n = diffHtml("строка", "строка\nновая строка");
out.w = diffWords("a\nb", "a\nb");
console.log(JSON.stringify(out));
""", encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:400]
    o = json.loads(r.stdout)
    assert o["t"]["was"] == '| 1 | a |\n| 2 | <span class="dd">b</span> |'
    assert o["t"]["shall"] == '| 1 | a |\n| 2 | <span class="di">c</span> |'
    assert o["p"]["shall"] == 'Абзац один.\n\nАбзац два <span class="di">изменён.</span>'
    assert o["p"]["was"] == 'Абзац один.\n\nАбзац два.'          # «два.» = «два»: точка по краю не отличие
    assert o["n"]["shall"] == 'строка<span class="di">\nновая строка</span>'
    assert o["w"] == [{"t": "=", "a": "a\nb", "b": "a\nb"}]


# ─────────────────────────── Доработка 13.11: остаток приёмки Т8 (интерфейс) ───────────────────────────
def _js_const(name: str) -> str:
    html = HTML.read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
    return re.search(r"^const " + name + r" = .*?;\n", js, re.S | re.M).group(0)


def test_t8_n19_card_fields_all_delivered_by_server(data_dir):
    """Н19: предупреждения «⚠ В „что приложить“…» и «⚠ Числа без источника в задании расчётчику» не появлялись ни в
    одной карточке — сервер отдавал поля по закрытому списку. Каждое поле ответа, которое читает карточка (showAns и
    её помощники), сервер отдаёт, со значением из answers.json."""
    import app.gui.server as S
    _write_answers("Т8Н19", [
        {"number": "10", "status": "accepted", "answer": "Ответ", "attachments": ["Справка ООО «ДорМониторинг»"],
         "unsupported_entities_att": ["ООО «ДорМониторинг»"], "calc_task": "Пересчитать для расхода 30 л/с",
         "unsupported_numbers_side": {"calc_task": ["30 л/с"], "correction": ["2,0 м"]}}])
    row = S.api_answers({"project": "Т8Н19"}, None)["answers"][0]
    assert row["unsupported_entities_att"] == ["ООО «ДорМониторинг»"]
    assert row["unsupported_numbers_side"] == {"calc_task": ["30 л/с"], "correction": ["2,0 м"]}
    html = HTML.read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
    card = "".join(re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M).group(0)
                   for n in ("showAns", "flagged", "flagCls", "flagShort", "answerUnconfirmed", "candAnswerWarn",
                             "calcTaskEditor", "bindCalcTask"))
    used = set(re.findall(r"\ba\.([a-z_]+)\b", card)) - {"number"}
    assert {"unsupported_entities_att", "unsupported_numbers_side", "calc_task", "calc_history",
            "calc_problem", "calc_manual", "calc_sources"} <= used
    assert row["calc_task"] == "Пересчитать для расхода 30 л/с"
    assert used <= set(row), sorted(used - set(row))
    assert "a.unsupported_entities_att" in card and "a.unsupported_numbers_side.calc_task" in card


def test_t8_b3_candidate_buttons_show_score_and_unconfirmed_in_node(tmp_path):
    """Б-Т8-3 (Н21): у кнопок «Принять место» / «Вставить после заголовка» — сходство (ниже 0,80 — «сверьте
    место») и неподтверждённые числа/ссылки ответа; то же — в подтверждении при нажатии."""
    html = HTML.read_text(encoding="utf-8")
    assert "candScoreWarn(c)}${candBody(c)}" in html and "candAnswerWarn(a) +" in html
    m = re.search(r'querySelectorAll\("\[data-placecand\]"\)\.forEach\(b => b\.onclick = async \(\) => \{.*?\n  \}\);',
                  html, re.S)
    assert m and "candLow(c)" in m.group(0) and "answerUnconfirmed(a)" in m.group(0) and "confirm(" in m.group(0)
    assert 'note: c.candidate.note || ""' in html                    # пояснение кандидата доходит до кнопки
    assert 'warn: c.candidate.warn || []' in html                    # и предупреждения сервера (docx_writer._candidate)
    assert "candServerWarn(c)" in m.group(0)
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка кнопок на JS пропущена")
    f = tmp_path / "cand.js"
    f.write_text(_js_const("CAND_MIN_SCORE") + _js_functions("candPct", "candLow", "candServerWarn", "candScoreWarn",
                                                             "answerUnconfirmed", "candAnswerWarn") + r"""
const out = {};
out.low = candScoreWarn({score: 0.58, mode: "replace", note: "похожее предложение в п. 3.2"});
out.high = candScoreWarn({score: 0.93, mode: "replace"});
out.edge = [candLow({score: 0.8}), candLow({score: 0.79}), candLow({}), candLow({mode: "insert", score: 1})];
out.ins = candScoreWarn({score: 1, mode: "insert", heading: "3.1"});
out.srv = candScoreWarn({score: 0.66, mode: "replace", note: "п. 3.1",
                         warn: ["сходство 66 % — ниже 80 %: сверить место", "числа без подтверждения: 50 чел"]});
out.u = answerUnconfirmed({unsupported_numbers: ["50 м", "2"], unsupported_numbers_side: {correction: ["2", "7 м"]},
                           calc_numbers: ["0,2"], unsupported_entities: ["ООО «Х»"], unsupported_requisites: ["№ 12"],
                           foreign_pk_values: ["82 чел. — ПК 1"]});
out.clean = candAnswerWarn({});
out.w = candAnswerWarn({unsupported_numbers: ["2 <м>"]});
console.log(JSON.stringify(out));
""", encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:400]
    o = json.loads(r.stdout)
    assert "⚠ сходство 58 % — сверьте место (похожее предложение в п. 3.2)" in o["low"] and 'class="warn"' in o["low"]
    assert o["high"] == ""
    assert o["edge"] == [False, True, True, False]
    assert "%" not in o["ins"] and "сходство с томом не проверяется" in o["ins"]
    # сервер сам предупредил о сходстве — своё «сверьте место» не дублируется, пояснение и числа видны
    assert o["srv"].count("сходство") == 1 and "⚠ сходство 66 % — ниже 80 %: сверить место" in o["srv"]
    assert "⚠ числа без подтверждения: 50 чел" in o["srv"] and "п. 3.1" in o["srv"]
    assert o["u"] == ["числа без источника: 50 м; 2; 7 м", "расчётные числа без расчёта: 0,2",
                      "ссылки/реквизиты без источника: ООО «Х»; № 12", "показатели другого ПК: 82 чел. — ПК 1"]
    assert o["clean"] == "" and "2 &lt;м&gt;" in o["w"] and "сверьте по источникам" in o["w"]


def test_t8_calc_answer_edit_incomplete_until_expert_shall(data_dir):
    """Приёмка Т8: у расчётных №2, 13, 21, 58 бейдж был без «не завершена» — в «стало» ИИ описание («результаты
    расчёта представлены…»), а расчёт не выполнен. Правка расчётного ответа не завершена, пока «стало» не внёс
    эксперт (как block1_answers.not_ready_reason); в сдаточных — так же."""
    from pmoos.output.answers_table import edit_incomplete, review_flags, _corr_label
    from pmoos.output.changes_table import changes_rows
    calc = {"number": "13", "status": "accepted", "calc_task": "Выполнить расчёт рассеивания с проездом по полосе",
            "edit_shall": "В таблице 3.6 представлены результаты расчёта приземных концентраций",
            "correction": "В расчёт включены выбросы от проезда"}
    assert edit_incomplete(calc) and review_flags(calc)[0] == "правка не завершена"
    assert "нужен расчёт" in review_flags(calc) and "НЕ ЗАВЕРШЕНА" in _corr_label(calc)
    assert edit_incomplete(dict(calc, edit_shall="", correction=""))           # «стало» ещё нет — тем более
    # эксперт внёс «стало» с результатами расчёта — правка завершена (пометка «нужен расчёт» остаётся)
    done = dict(calc, status="edited", expert_fields=["answer", "edit_shall"], edit_shall="См = 0,12 ПДК")
    assert not edit_incomplete(done) and "правка не завершена" not in review_flags(done)
    # правленный до v0.56 (история неизвестна) — экспертным считается только текст ответа
    assert edit_incomplete(dict(calc, status="edited"))
    assert not edit_incomplete(dict(calc, status="rejected"))                 # отклонённому пометки не нужны
    _write_answers("Т8calc", [calc, dict(done, number="58")])
    rows = {r["number"]: r for r in changes_rows("Т8calc")}
    assert rows["13"]["shall"].startswith("[ПРАВКА НЕ ЗАВЕРШЕНА] ") and not rows["58"]["shall"].startswith("[ПРАВКА")


def test_t8_sections_shown_in_russian(data_dir, tmp_path):
    """Приёмка Т8: «OOS» латиницей в поле «где» у №10, 30, 35, 36 — показывается по-русски, и в интерфейсе
    (ruSec), и в сдаточных (ru_sections); марки и коды не трогаются."""
    from pmoos.output.answers_table import ru_sections
    from pmoos.output.changes_table import changes_rows
    assert ru_sections("Том 6.2, раздел OOS, п. 3.3.1") == "Том 6.2, раздел ООС, п. 3.3.1"
    assert ru_sections("разделы OOS/POS, (TKR)") == "разделы ООС/ПОС, (ТКР)"
    assert ru_sections("KDE45SS3, IOS-1, OOSX, ГОСТ, AR, PMOOS") == "KDE45SS3, IOS-1, OOSX, ГОСТ, AR, ПМООС"
    _write_answers("Т8sec", [{"number": "35", "status": "accepted", "edit_location": "Том 6.2, раздел OOS, п. 3.3.1",
                              "edit_was": "а", "edit_shall": "б"}])
    assert changes_rows("Т8sec")[0]["location"] == "Том 6.2, раздел ООС, п. 3.3.1"
    # колонка ИСТОЧНИК таблицы ответов: «раздел: OOS» (139 раз на реальных ответах) → «раздел: ООС», файл — как есть
    from pmoos.output.answers_table import _sources_ru
    s = _sources_ru({"sources": [{"file": "OOS.pdf", "loc": "стр. 22", "section": "OOS"},
                                 {"file": "Раздел ПД №6_ООС_том 6.2.pdf", "loc": "стр. 3", "section": "AR"},
                                 {"file": "x.pdf", "section": "OTHER"}]})
    assert s == ("раздел: ООС; файл: OOS.pdf; стр./место: стр. 22\nраздел: АР; файл: Раздел ПД №6_ООС_том 6.2.pdf; "
                 "стр./место: стр. 3\nраздел: прочее; файл: x.pdf; стр./место: —")
    assert _sources_ru({}) == "—"
    # Проверяем результат настоящей отрисовки обеих подписей и полей, независимо
    # от того, вызывается экранирование в шаблоне или внутри функции поля.
    import runpy
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    html = run(tmp_path, r"""
      P = "Тест";
      const address="Том 6.2, раздел OOS\n<пункт> & OOSX";
      _replies.answers={project:P, answers:[{number:"35", answer:"Текст", remark:"Вопрос", status:"draft",
        edit_location:address,volume_edits:{"6.2":{edit_location:address}}}]};
      await renderAnswers("35");
      out.form=_el("ansDetail").innerHTML;
    """)["form"]
    expected = "Том 6.2, раздел ООС\n&lt;пункт&gt; &amp; OOSX"
    assert "где: " + expected in html
    for field in ("edLoc", "veLoc0"):
        match = re.search(fr'<textarea id="{field}"[^>]*>(.*?)</textarea>', html, re.S)
        assert match and match[1].removeprefix("\n") == expected
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    f = tmp_path / "sec.js"
    f.write_text(_js_const("SEC_RU") + _js_const("SEC_LAT_RX") + _js_functions("ruSec") + r"""
console.log(JSON.stringify([ruSec("Том 6.2, раздел OOS, п. 3.3.1"), ruSec("разделы OOS/POS, (TKR)"),
  ruSec("KDE45SS3, IOS-1, OOSX, ГОСТ, AR, PMOOS"), ruSec(null), ruSec("OOS")]));
""", encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:400]
    assert json.loads(r.stdout) == ["Том 6.2, раздел ООС, п. 3.3.1", "разделы ООС/ПОС, (ТКР)",
                                    "KDE45SS3, IOS-1, OOSX, ГОСТ, AR, ПМООС", "", "ООС"]


def test_t8_answers_list_header_not_over_first_row():
    """Приёмка Т8 (вёрстка): шапка списка ответов налезала на первую строку — th прилипал на 46px ниже верха
    рамки прокрутки (отступ под меню страницы). В рамке прокрутки — к самому верху, поверх бейджей строк."""
    html = HTML.read_text(encoding="utf-8")
    css = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    assert re.search(r"\.tscroll th\{top:0;z-index:\d\}", css)
    assert '<div class="l card tscroll" style="max-height:78vh;overflow:auto;' in html
    # Номер теперь с галочкой выбора. Бейдж «Требуется» остаётся справа в той же неразрывной ячейке.
    assert re.search(r'<td class="nowrap"><label><input type="checkbox" data-repeat=[^\n]*'
                     r'№\$\{esc\(it\.number\)\}</label>\$\{it\.requires.*Требуется.*</td>', html)
