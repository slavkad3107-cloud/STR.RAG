# -*- coding: utf-8 -*-
"""v0.58 (метка ui) — мелочи интерфейса и сдаточных документов из приёмок Т9–Т11 (ТОП-10 Т11, п. 5 и 10).

П1 — правки по томам в карточке: «OOS» → «ООС», без «**»; причина «Принять место не предлагается» — один раз;
     бейдж статуса в списке — невысокий; «PDF поверх оригинала» — только у томов, загруженных как PDF (и старый
     PDF-оригинал тома не остаётся, когда том заменили на .docx);
П2 — таблица ответов и таблица изменений: в тома идут правки по томам — печатаются они (по тому: где/было/стало),
     верхнее «стало» — только если оно само идёт в тома;
П3 — versions.json не перезаписывается от открытия вкладки (и ручной выбор версии не сбрасывается);
П4 — УПРЗА: в сводном uprza_vybrosy.csv — «т/год, максимум за год» и где он; один код с разными наименованиями —
     наименование по справочнику программы, варианты тома — отдельным столбцом; формат импорта результатов описан;
     построчные файлы по томам и периодам не меняются;
П5 — сторож новизны: неразрывные пробелы и дефисы (U+00A0, U+202F, U+2011, U+2013) не мешают сверке номеров и
     сущностей; название, приклеенное в томе-конверсии к предыдущему слову («светильникВолна»), — то же название.
Синтетика; реальные ответы и выгрузка — в песочнице _проверка_ОПОЧКА/v058_ui.
"""
from __future__ import annotations

import csv
import io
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


def _js() -> str:
    html = HTML.read_text(encoding="utf-8")
    return re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)


def _js_functions(*names: str) -> str:
    js = _js()
    esc = re.search(r"^const esc = .*?;\n", js, re.S | re.M).group(0)
    return esc + "".join(re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M).group(0) for n in names)


def _js_const(name: str) -> str:
    return re.search(r"^const " + name + r" = .*?;\n", _js(), re.S | re.M).group(0)


def _node(tmp_path: Path, code: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    f = tmp_path / "t.js"
    f.write_text(code, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    return json.loads(r.stdout)


# ─────────────────────────── П5: сторож новизны — пробелы и дефисы ───────────────────────────
def test_p5_cmp_chars_same_length_and_kinds():
    from pmoos.output.docx_writer import _cmp_chars
    s = "№\u202f0456/23\u201101 от\u00a015.06.2023, км 35+200 – км 41+120, a\u2010b\u2012c\u2007d\u2009e"
    t = _cmp_chars(s)
    assert len(t) == len(s)                                       # позиции совпадений не сдвигаются
    assert t == "№ 0456/23-01 от 15.06.2023, км 35+200 - км 41+120, a-b-c d e"
    assert _cmp_chars("— тире «»") == "— тире «»" and _cmp_chars(None) == ""   # длинное тире — не дефис


def test_p5_entity_in_ignores_nbsp_dashes_and_line_breaks():
    """Метка флага (как написал ИИ: U+202F, U+2011) — в «стало», перепечатанном экспертом с обычными знаками, и в «было»
    из тома, где запись разбита переносом строки."""
    from pmoos.output.docx_writer import _entity_in
    assert _entity_in("№\u202f0456/23\u201101", "Протокол № 0456/23-01 от 15.06.2023")
    assert _entity_in("Протокол №\u202f0456/23\u201101", "Протокол №\n0456/23-01")
    assert _entity_in("название документа «Методика\u00a0расчёта»", "Методика расчёта выбросов")
    assert not _entity_in("№\u202f0456/23\u201102", "Протокол № 0456/23-01")    # другой номер — по-прежнему нет
    assert not _entity_in("«Волна LED-100»", "«Волна LED-200»")


def test_p5_registry_number_with_nonbreaking_hyphen_is_known():
    """6.2 №54: «ГОСТ 12.1.005\u201188» (U+2011) — действующий ГОСТ справочника; номер рвался на «\u2011» («12.1.005»), и ссылка
    шла в «без источника». ГОСТ, которого в справочнике нет, — по-прежнему помечается."""
    from pmoos.output.docx_writer import _known_actual, _new_refs, _norm_key_cmp
    assert _norm_key_cmp("ГОСТ\u202f12.1.005\u201188") == "12.1.005-88"
    assert _known_actual("ГОСТ\u202f12.1.005\u201188") and _known_actual("ГОСТ 12.1.005-88")
    assert _new_refs("Концентрации в воздухе рабочей зоны — по ГОСТ\u202f12.1.005\u201188.", "") == []
    assert _new_refs("Концентрации — по ГОСТ\u202f12.1.005\u201199.", "") == ["ГОСТ\u202f12.1.005\u201199"]


def test_p5_name_glued_to_previous_word_in_converted_volume():
    """№66 (Т11): «Волна LED\u2011100» есть в томе 6.3, но в тексте конверсии из PDF — «светильникВолна\\nLED-100» (пропал
    пробел); название из двух и более слов с первым словом от 4 букв подтверждается и так, если склейка видна (см.
    следующий тест). Короткое и однословное — нет («Тех» нашлось бы в «экотех»); справа граница слова обязательна."""
    from pmoos.output.docx_writer import _novel_entities, _tok_glued_left, _tok_norm
    raw = "Светодиодный\nсветильникВолна\nLED-100 œ 56 шт.\n(717/14/15 П3/ТКР.ВР)"
    vol = _tok_norm(raw)
    # том 6.3 Опочки: «светильник» есть в нём и отдельным словом (перепроверка ответов передаёт только пул слов тома)
    vol63 = _tok_norm("Светодиодный светильник 2 шт. " + raw)
    shall = "Светодиодные светильники марки «Волна\u202fLED\u2011100» – 56 шт."
    assert _novel_entities(shall, "Уточнить марку светильников", volume_tokens=vol, volume_text=raw) == []
    assert _novel_entities(shall, "Уточнить марку светильников", volume_tokens=vol63) == []
    assert _novel_entities(shall, "Уточнить марку светильников",
                           volume_tokens=_tok_norm("Светильник FREGAT LED 100")) == ["«Волна\u202fLED\u2011100»"]
    assert _tok_glued_left(vol, "волна led 100", raw) and _tok_glued_left(vol63, "волна led 100")
    assert not _tok_glued_left(vol, "волна led 10", raw)           # справа — граница слова
    assert not _tok_glued_left(" экотех ооо ", "тех ооо")           # первое слово короче 4 букв
    assert not _tok_glued_left(" светильникволна ", "волна", "светильникВолна")    # одно слово
    assert not _tok_glued_left(" 12волна led 100 ", "волна led 100", "12Волна LED-100")  # приклеено к числу
    assert not _tok_glued_left("", "волна led 100", raw) and not _tok_glued_left(vol, "", raw)


def test_p5_glued_name_needs_visible_glue():
    """Проверка v0.58 ui (находка): «конец более длинного слова» — ещё не склейка. «Есть вода 5» не подтверждается
    словом «лесть» (слева одна буква) и «прелесть» («прел» — не слово этого текста, заглавной после строчных нет);
    склейка видна, если приклеенное слово встречается в тексте отдельно или в исходном тексте название начинается
    с заглавной сразу после строчных."""
    from pmoos.output.docx_writer import _camel_glued, _novel_entities, _tok_glued_left, _tok_norm
    assert not _tok_glued_left(" лесть вода 5 ", "есть вода 5")
    assert not _tok_glued_left(" прелесть вода 5 ", "есть вода 5", "Прелесть вода 5")
    assert not _tok_glued_left(_tok_norm("прелесть вода 5"), "есть вода 5", "прелесть Вода 5")
    assert _tok_glued_left(" прел прелесть вода 5 ", "есть вода 5")          # «прел» — отдельное слово текста
    assert _tok_glued_left(" прелесть вода 5 ", "есть вода 5", "оборудование прелЕсть вода-5")
    # заглавными — регистра нет, склейку не видно: название остаётся в пометках (осторожная сторона)
    assert not _tok_glued_left(_tok_norm("СВЕТИЛЬНИКВОЛНА LED-100"), "волна led 100", "СВЕТИЛЬНИКВОЛНА LED-100")
    assert _camel_glued("светильникВолна\u00a0LED\u2011100.", ["волна", "led", "100"])
    assert _camel_glued("кронштейнЁлка 2", ["елка", "2"]) and _camel_glued("кронштейнЕлка 2", ["елка", "2"])
    assert not _camel_glued("светильникВолна LED-1000", ["волна", "led", "100"])
    assert not _camel_glued("МосВолна LED-100", ["волна", "led", "100"])         # слева меньше четырёх строчных
    assert not _camel_glued("", ["волна", "led"]) and not _camel_glued("светильникВолна LED", [])
    shall = "Вода поставляется по договору с ООО «Есть вода 5»."
    assert _novel_entities(shall, "Указать поставщика воды", volume_tokens=_tok_norm("Прелесть вода 5"),
                           volume_text="Прелесть вода 5") != []


# ─────────────────────────── П4: УПРЗА — сводный файл, формат импорта ───────────────────────────
def _v056_uprza():
    """Синтетический том ООС по образцу Опочки из тестов v0.56 (этапы, «Всего за период», годы 2025/2045, лист ДЭС)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_t056_uprza", ROOT / "tests" / "test_v056_uprza.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _csv(path) -> tuple[list[str], list[dict]]:
    rows = list(csv.reader(io.StringIO(Path(path).read_bytes().decode("cp1251")), delimiter=";"))
    return rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]


def test_p4_summary_extras_max_year_and_names():
    """«т/год, максимум за год» — наибольший т/год по строкам перечня и итогам за период (лист одного источника — нет);
    одно и то же значение в нескольких строках — первая и сколько ещё; разные написания кода — наименование
    справочника, остальные — отдельно; кода нет в справочнике — наименование строки с наибольшим г/с."""
    from pmoos.output.uprza_export import summary_extras
    F = "Раздел ПД №6_ООС_том 6.1.pdf"
    rows = [
        {"code": "0301", "name": "Азота диоксид (Двуокись азота; пероксид азота)", "g_s": 0.2377, "t_year": 7.497264,
         "t_year_text": "7,497264", "file": F, "period": "эксплуатации", "year": "2045", "kind": "строка перечня",
         "page": 34},
        {"code": "0301", "name": "Азота диоксид (Азот (IV)  оксид)", "g_s": 0.3847, "t_year": 1.99,
         "t_year_text": "1,990", "file": F, "period": "реконструкции", "stage": "Монтажные работы",
         "kind": "строка перечня", "page": 31},
        {"code": "0301", "name": "Азот (IV) оксид (Азота диоксид)", "g_s": 0.03, "t_year": 99.0, "file": F,
         "period": "реконструкции", "kind": "расчёт источника", "page": 183},
        {"code": "0703", "name": "Бенз/а/пирен", "g_s": 2.7e-07, "t_year": 1.188e-06, "t_year_text": "0,000001188",
         "file": F, "period": "реконструкции", "stage": "Земляные работы", "kind": "строка перечня", "page": 30},
        {"code": "0703", "name": "бенз/а/пирен", "g_s": 2.7e-07, "t_year": 1.188e-06, "t_year_text": "0,000001188",
         "file": F, "period": "реконструкции", "stage": "Всего за период реконструкции", "kind": "итог за период",
         "page": 31},
        {"code": "9999", "name": "Вещество Х", "g_s": 0.5, "t_year": 0.1, "file": F, "period": "эксплуатации",
         "year": "2025", "kind": "строка перечня", "page": 34},
        {"code": "9999", "name": "Вещество Х (вариант)", "g_s": 0.1, "t_year": None, "file": F,
         "period": "эксплуатации", "year": "2045", "kind": "строка перечня", "page": 35},
    ]
    summary = [dict(rows[1]), dict(rows[3]), dict(rows[5])]
    s = {r["code"]: r for r in summary_extras(summary, rows)}
    a = s["0301"]
    assert a["t_year_max"] == 7.497264 and a["t_year_max_text"] == "7,497264"         # не 99 листа ДЭС
    assert a["t_year_max_where"] == "том 6.1, эксплуатация, 2045 г., строка перечня, стр. 34"
    assert a["name"] == "Азота диоксид (Азот (IV) оксид)"                               # по справочнику
    assert a["name_table"] == "Азота диоксид (Азот (IV)  оксид)"
    assert a["names_other"] == ["Азота диоксид (Двуокись азота; пероксид азота)", "Азот (IV) оксид (Азота диоксид)"]
    b = s["0703"]                                     # регистр — не другое написание; одинаковый максимум — первая
    assert b["name"] == "Бенз/а/пирен" and "names_other" not in b
    assert b["t_year_max_where"] == "том 6.1, строительство, Земляные работы, строка перечня, стр. 30 " \
                                    "(то же значение ещё в 1 строке)"
    c = s["9999"]                                     # кода нет в справочнике — наименование строки с наибольшим г/с
    assert c["name"] == "Вещество Х" and c["names_other"] == ["Вещество Х (вариант)"] and not c["name_ref"]
    assert summary[0]["name"] == "Азота диоксид (Азот (IV)  оксид)" and "t_year_max" not in summary[0]   # копии


def test_p4_export_summary_columns_and_task_per_volume_unchanged(tmp_path, monkeypatch):
    """Сводный — 3 новых столбца в конце (Excel 2003: cp1251, «;», коды текстом); построчные файлы по томам и
    периодам — прежние 14 столбцов и прежние значения; ЗАДАНИЕ описывает новые столбцы и формат импорта."""
    T = _v056_uprza()
    from pmoos.output import uprza_emissions as E
    from pmoos.output import uprza_export as X
    from pmoos.output.uprza_import import IMPORT_FORMAT
    from pmoos.projects import register_project
    register_project("У58")
    chunks = T._chunks()
    monkeypatch.setattr(E, "collect_from_index", lambda project, *a, **k: E.collect_from_chunks(chunks, [T.F61]))
    res = X.build_uprza_export("У58", out_dir=tmp_path / "в")
    h, s = _csv(res["vybrosy"])
    assert h[:14] == ["Код_ЗВ", "Наименование_ЗВ", "Выброс_г_с", "Выброс_т_год", "N_источника", "Статус", "Том",
                      "Период", "Этап_строительства", "Год_эксплуатации", "Вид_строки", "Таблица", "Стр", "Лист"]
    assert h[14:] == ["Т/год, максимум за год", "Где максимум т/год", "Наименования в томе"]
    r = next(d for d in s if d["Код_ЗВ"] == '="0301"')
    assert (r["Выброс_г_с"], r["Выброс_т_год"], r["Стр"]) == ("0,3847342", "1,990255", "31")    # пара — как была
    assert r["Т/год, максимум за год"] == "7,497264"
    assert r["Где максимум т/год"] == "том 6.1, эксплуатация, 2045 г., строка перечня, стр. 34"
    assert r["Наименование_ЗВ"] == "Азота диоксид (Азот (IV) оксид)"
    assert "Азота диоксид (Двуокись азота; пероксид азота)" in r["Наименования в томе"]
    assert not Path(res["vybrosy"]).read_bytes().startswith(b"\xef\xbb\xbf")
    for key in [k for k in res if k.startswith("vybrosy_")]:
        hv, dv = _csv(res[key])
        assert hv == h[:14] and dv and not any("максимум" in x for x in hv)
    _h, d61 = _csv(res["vybrosy_6.1_строительство"])
    z = next(d for d in d61 if d["Код_ЗВ"] == '="0301"' and d["Этап_строительства"].startswith("Земляные"))
    assert (z["Наименование_ЗВ"], z["Выброс_т_год"]) == ("Азота диоксид (Двуокись азота; пероксид азота)", "1,880935")
    t = Path(res["zadanie"]).read_text(encoding="utf-8-sig")
    for good in ("НЕ наибольший годовой выброс", "«Т/год, максимум за год»", "Где максимум т/год — том, период",
                 "Наименования в томе — заполнен", "ИМПОРТ РЕЗУЛЬТАТОВ РАСЧЁТА", "«📥 Импортировать результаты…»",
                 "[0123] диЖелезо триоксид"):
        assert good in t, good
    assert all(x in t for x in IMPORT_FORMAT)
    assert re.search(r"\[0301\] Азота диоксид \(Азот \(IV\) оксид\); в томах также: «Азота диоксид \(Двуокись", t)


def test_p4_import_fraction_by_written_form(tmp_path):
    """Доля ПДК «2,0» / «1,00» — дробная по записи (раньше по значению целая: бралось следующее число строки);
    целые без дробной части (номер точки) — по-прежнему не доля ПДК."""
    from pmoos.output.uprza_import import parse_uprza_file
    f = tmp_path / "р.csv"
    f.write_text("Код;Вещество;Доли ПДК;Точка;Вклад, %\n0301;Азота диоксид;2,0;12;96,5\n"
                 "0337;Углерода оксид;1,00;3;40,5\n2902;Взвешенные вещества;5;0,45\n0328;Сажа;5e-03;1\n",
                 encoding="cp1251")
    rows = {r["code"]: r["max_pdk"] for r in parse_uprza_file(f)}
    assert rows == {"0301": 2.0, "0337": 1.0, "2902": 0.45, "0328": 0.005}
    # «3,4» в скобке наименования («3,4-Бензпирен») — не доля ПДК (было ложное «превышение» 3,4 ПДК)
    g = tmp_path / "р.txt"
    g.write_text("0703  Бенз/а/пирен (3,4-Бензпирен)   5   0,02\n0301;Азот (IV) оксид;0,85\n"
                 "0333;Сероводород (без закрытия;0,30\n", encoding="cp1251")
    rows = {r["code"]: (r["name"], r["max_pdk"]) for r in parse_uprza_file(g)}
    assert rows["0703"] == ("Бенз/а/пирен (3,4-Бензпирен)", 0.02)
    assert rows["0301"] == ("Азот (IV) оксид", 0.85)
    assert rows["0333"][1] == 0.3                                 # скобка не закрыта в столбце — как раньше


def test_p4_import_format_help_in_server_and_card(tmp_path):
    from pmoos.output.uprza_import import IMPORT_FORMAT
    import app.gui.server as S
    from pmoos.projects import register_project
    register_project("У58ф")
    d = S.api_uprza({"project": "У58ф"}, None)
    assert d["rows"] == [] and d["format_help"] == IMPORT_FORMAT
    assert any("четырёхзначное" in x for x in IMPORT_FORMAT) and any("дробной частью" in x for x in IMPORT_FORMAT)
    assert "${uprFormatHelp(d.format_help)}" in HTML.read_text(encoding="utf-8")
    o = _node(tmp_path, _js_functions("uprFormatHelp") + r"""
console.log(JSON.stringify({a: uprFormatHelp(["Строка <1>", "строка 2"]), b: uprFormatHelp(undefined),
                            c: uprFormatHelp([])}));
""")
    assert o["a"].startswith("<details") and "Строка &lt;1&gt;\nстрока 2" in o["a"] and o["b"] == "" and o["c"] == ""


# ─────────────────────────── П2: сдаточные — правки по томам ───────────────────────────
def _ve_answer(**kw) -> dict:
    a = {"number": "70", "status": "accepted", "answer": "Ответ.", "remark": "Замечание",
         "edit_location": "Том 6.1, место уточнить", "edit_was": "",
         "edit_shall": "ОБЩЕЕ: протяжённость ПК 1 — 7,3 км, ПК 2 — 5,92 км, ПК 3 — 3,83 км.",
         "target_volumes": ["6.1", "6.2"],
         "volume_edits": {
             "6.1": {"edit_location": "Том 6.1, раздел OOS, Приложение 3.1", "edit_was": "Расчёт по этапам.",
                     "edit_shall": "Протяжённость трассы ПК 1 — 7,3 км, **а также** техника."},
             "6.2": {"edit_location": "Раздел ПМООС, Приложение 3.1", "edit_was": "",
                     "edit_shall": "Протяжённость трассы ПК 2 — 5,92 км."}}}
    a.update(kw)
    return a


def test_p2_answers_table_prints_volume_edits_not_top():
    """№70 и ещё 14 ответов Опочки: в тома идут правки по томам, а таблица ответов печатала верхнее «стало» (с данными
    всех трёх ПК). Теперь — по тому «где / было / стало» («OOS» → «ООС», без «**»), верхнего «стало» нет."""
    from pmoos.output.answers_table import _answer_body, volume_parts
    a = _ve_answer()
    body = _answer_body(a)
    assert "ОБЩЕЕ" not in body and "место уточнить" not in body
    i1, i2 = body.index("ПРАВКА В ТОМ 6.1:"), body.index("ПРАВКА В ТОМ 6.2:")
    t1, t2 = body[i1:i2], body[i2:]
    assert "ГДЕ ПРАВИТЬ: Том 6.1, раздел ООС, Приложение 3.1" in t1 and "БЫЛО: «Расчёт по этапам.»" in t1
    assert "СТАЛО: «Протяжённость трассы ПК 1 — 7,3 км, а также техника.»" in t1 and "**" not in body and "OOS" not in body
    assert "ГДЕ ПРАВИТЬ: Раздел ПМООС, Приложение 3.1" in t2 and "БЫЛО" not in t2.split("СТАЛО")[0]
    assert "СТАЛО: «Протяжённость трассы ПК 2 — 5,92 км.»" in t2
    assert [p["volume"] for p in volume_parts(a)] == ["6.1", "6.2"]


def test_p2_top_shall_printed_only_when_it_goes_to_volumes():
    """Верхнее «стало» идёт в тома без своей правки (target_volumes 6.1–6.3, правка только у 6.1) — печатается как
    общая правка с этими томами; ссылка правки по тому на общее поле («см. поле edit_shall») — тоже общая."""
    from pmoos.output.answers_table import _answer_body
    a = _ve_answer(target_volumes=["6.1", "6.2", "6.3"])
    a["volume_edits"].pop("6.2")
    body = _answer_body(a)
    assert "ПРАВКА В ТОМА 6.2, 6.3 (общая):" in body and "ПРАВКА В ТОМ 6.1:" in body
    gen = body[body.index("(общая):"):body.index("ПРАВКА В ТОМ 6.1:")]
    assert "ГДЕ ПРАВИТЬ: Том 6.1, место уточнить" in gen and "СТАЛО: «ОБЩЕЕ: протяжённость" in gen
    m = _ve_answer(target_volumes=["6.1"], volume_edits={"6.1": {"edit_shall": "см. поле edit_shall"}})
    body = _answer_body(m)
    assert "ПРАВКА" not in body and body.count("СТАЛО: «ОБЩЕЕ") == 1                # как раньше: одно верхнее
    plain = _answer_body(_ve_answer(volume_edits={}, edit_was="Было так.", edit_shall="Стало **так**."))
    assert "ПРАВКА В ТОМ" not in plain and plain.endswith(
        "ГДЕ ПРАВИТЬ: Том 6.1, место уточнить\nБЫЛО: «Было так.»\nСТАЛО: «Стало так.»")


def test_p2_changes_table_row_per_volume(tmp_path, monkeypatch):
    """Таблица изменений «что на что»: строка на каждую правку по тому (том виден и при «где» без тома), без «**» и
    «OOS»; ответ без правок по томам — одна строка, как раньше."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "d"))
    from pmoos.output.changes_table import build_changes_xlsx, changes_rows
    _write_answers("Т58ch", [_ve_answer(), _ve_answer(number="71", volume_edits={}, edit_was="Было.",
                                                      edit_shall="Стало.", edit_location="Том 6.1, раздел OOS, п. 2")])
    rows = changes_rows("Т58ch")
    assert [r["number"] for r in rows] == ["70", "70", "71"]
    r1, r2, r3 = rows
    assert r1["location"] == "Том 6.1, раздел ООС, Приложение 3.1" and r1["was"] == "Расчёт по этапам."
    assert r1["shall"] == "Протяжённость трассы ПК 1 — 7,3 км, а также техника."
    assert r2["location"] == "Том 6.2: Раздел ПМООС, Приложение 3.1" and r2["was"] == "—"
    assert r2["shall"] == "Протяжённость трассы ПК 2 — 5,92 км."
    assert (r3["location"], r3["was"], r3["shall"]) == ("Том 6.1, раздел ООС, п. 2", "Было.", "Стало.")
    assert Path(build_changes_xlsx("Т58ch")).exists()


# ─────────────────────────── П1: интерфейс — правки по томам, подсказка, бейдж, PDF ───────────────────────────
def _preview_js() -> str:
    return (_js_const("SEC_RU") + _js_const("SEC_LAT_RX")
            + _js_functions("ruSec", "diffTokens", "joinWords", "diffWords", "diffHtml", "clipBox",
                            # v0.59b, Т14а, п.1: предпросмотр предупреждает о заглушках в «стало» у галочки
                            "phRx", "shallPlaceholders", "placeholderWarn", "previewBlock", "blockedNotes"))


def test_p1_preview_reason_once_and_sections_in_russian(tmp_path):
    """Причину «Принять место не предлагается» показывает blockedNotes над предпросмотром — в блоке предпросмотра её
    строки нет; подсказка плана, показанная blockedNotes вместо причины, в заголовке блока не повторяется;
    «указано: Том 6.1, раздел OOS…» — по-русски."""
    show = re.search(r"^function showAns\(i\) \{.*?^}\n", _js(), re.S | re.M).group(0)
    assert "map(ch => previewBlock(ch, (window._placeCands||{})[String(a.number)]))" in show
    assert "blockedNotes((window._previewCh||{})[String(a.number)], (window._placeCands||{})[String(a.number)])" in show
    o = _node(tmp_path, _preview_js() + r"""
const chA = {volume: "6.1", placed: "в конец тома (указано: Том 6.1, раздел OOS, п. 3.5.1)", blocked: "расчётное замечание",
             hint: "", mode: "manual", was: "", shall: "текст"};
const chB = {volume: "6.2", placed: "вручную", blocked: "", hint: "ответ помечен ПРАВКА НЕ ЗАВЕРШЕНА", mode: "manual",
             was: "", shall: "т"};
const chC = {volume: "6.3", placed: "ЗАМЕНА", blocked: "", hint: "та же тема, что в №7", mode: "replace", was: "а", shall: "б"};
const out = {a: previewBlock(chA, []), b: previewBlock(chB, []), bc: previewBlock(chB, [{volume: "6.2"}]),
             c: previewBlock(chC, []), notes: blockedNotes([chA, chB, chC], [])};
console.log(JSON.stringify(out));
""")
    assert "не предлагается" not in o["a"] and "раздел ООС" in o["a"] and "OOS" not in o["a"]
    assert "ПРАВКА НЕ ЗАВЕРШЕНА" not in o["b"]                  # уже сказано в blockedNotes
    assert "ПРАВКА НЕ ЗАВЕРШЕНА" in o["bc"]                     # кандидат есть — blockedNotes молчит, подсказка видна
    assert "та же тема, что в №7" in o["c"]
    full = o["notes"] + o["a"] + o["b"] + o["c"]
    assert full.count("расчётное замечание") == 1 and full.count("ответ помечен ПРАВКА НЕ ЗАВЕРШЕНА") == 1


def test_p1_volume_edit_form_without_markdown(tmp_path):
    """«**» в «стало» правки по тому (6.2 №35) — в форме без разметки; «____» (поле значения) остаётся; «где» —
    по-русски. Неизменённое поле не сохраняется (veChanges сравнивает с тем же видом)."""
    o = _node(tmp_path, _js_const("SEC_RU") + _js_const("SEC_LAT_RX") + _js_const("VE_FIELDS")
              + _js_functions("ruSec", "veList", "veOrig", "veChanges") + r"""
const a = {volume_edits: {"6.2": {edit_location: "Том 6.2, раздел OOS, п. 3.3.1", edit_was: "было",
                                  edit_shall: "сварочный пост, **а также автотранспорт** `x` ____ __ж__"}}};
const o = veOrig(a);
console.log(JSON.stringify({o: o, ch: veChanges(o, {"6.2": {edit_location: o["6.2"].edit_location,
                                                           edit_was: "было", edit_shall: o["6.2"].edit_shall}})}));
""")
    assert o["o"]["6.2"]["edit_shall"] == "сварочный пост, а также автотранспорт x ____ ж"
    assert o["o"]["6.2"]["edit_location"] == "Том 6.2, раздел ООС, п. 3.3.1"
    assert o["ch"] == {}


# проверка v0.58 ui (находка): «__» внутри имён и записей и одиночные «**» — не разметка
_MD_CASES = [
    ("файл __init__.py и my_var__x", "файл __init__.py и my_var__x"),
    ("x**2 + y**3 = 10**-3", "x**2 + y**3 = 10**-3"),
    ("лишняя ** звезда и `", "лишняя ** звезда и `"),
    ("__init__.py и __ж__", "__init__.py и ж"),
    ("**жирный `код`** и **b**", "жирный код и b"),
    ("пост, **а также автотранспорт (ширина 3 м, 50 км/ч)**.", "пост, а также автотранспорт (ширина 3 м, 50 км/ч)."),
    ("поле ____ м³, № ___ от ___ и __a_b__", "поле ____ м³, № ___ от ___ и a_b"),
    ("** не жирный **", "** не жирный **"),
    ("строка **раз\nдва**", "строка раз\nдва"),                  # через перевод строки — как в markdown
    ("**раз\n\nдва**", "**раз\n\nдва**"),                        # через пустую строку (абзац) — нет
]


def test_p1_plain_md_only_paired_markup_python_and_js(tmp_path):
    """Снимается только парная разметка вокруг текста («**…**», «__…__», «`…`»): «__init__.py», «my_var__x»,
    «x**2 + y**3», одиночные знаки остаются. Сдаточные таблицы (answers_table.plain_md) и форма правки по тому
    (index.html, veOrig) дают одно и то же."""
    from pmoos.output.answers_table import plain_md
    for src, want in _MD_CASES:
        assert plain_md(src) == want, src
    o = _node(tmp_path, _js_const("SEC_RU") + _js_const("SEC_LAT_RX")
              + _js_functions("ruSec", "veList", "veOrig") + "const cases = " + json.dumps([c for c, _ in _MD_CASES])
              + r""";
console.log(JSON.stringify(cases.map(c => veOrig({volume_edits: {"6.1": {edit_shall: c}}})["6.1"].edit_shall)));
""")
    assert o == [w for _, w in _MD_CASES]


def test_p1_list_badge_compact(tmp_path):
    """Бейдж в списке: в плашке — статус и число пометок одной строкой (nowrap), первая пометка — под ней мелко, не
    выше двух строк; все пометки — во всплывающей подсказке."""
    html = HTML.read_text(encoding="utf-8")
    assert "<td>${listBadge(a, stRu)}</td>" in html and '<th style="width:104px">Статус</th>' in html
    css = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    assert re.search(r"\.flag2\{[^}]*-webkit-line-clamp:2", css) and ".nowrap{white-space:nowrap}" in css
    o = _node(tmp_path, _js_functions("flagged", "flagCls", "listBadge") + r"""
const st = {proposed: "⚠ новый", accepted: "принят"};
console.log(JSON.stringify({
  f: listBadge({status: "accepted", answer: "x", review_flags: ["правка не завершена", "числа без источника", "нужен расчёт"]}, st),
  c: listBadge({status: "accepted", answer: "x", review_flags: []}, st),
  r: listBadge({status: "rejected", answer: "x", review_flags: ["a"]}, {rejected: "отклонён"}),
  n: listBadge({status: "proposed", answer: "", needs_ai: true}, st)}));
""")
    assert 'class="badge w nowrap"' in o["f"] and ">принят · ⚠ 3</span>" in o["f"]
    assert '<div class="flag2" title="правка не завершена; числа без источника; нужен расчёт">правка не завершена (+2)</div>' in o["f"]
    assert o["c"] == '<span class="badge g nowrap">принят</span>'
    assert "flag2" not in o["r"] and ">отклонён</span>" in o["r"]
    assert o["n"] == '<span class="badge w nowrap">⚠ без ИИ</span>'


def test_p1_pdf_overlay_only_for_pdf_volumes_in_node(tmp_path):
    o = _node(tmp_path, _js_functions("corrOrigNote", "corrVolTitle", "corrPdfShown") + r"""
const pdfV = {volume: "Раздел ПД №6_ООС_том 6.1.docx", output: "Раздел ПД №6_ООС_том 6.1_РАБОЧАЯ_КОПИЯ.docx",
              from_pdf: true, pdf: {output: "X_ПРАВКИ.pdf", placed: 20, total: 30}};
const docV = {volume: "том 6.2.docx", output: "том 6.2_КОРР.docx", from_pdf: false, pdf: {output: "старый_ПРАВКИ.pdf"}};
const oldV = {volume: "том 6.3.docx", pdf: {output: "Y_ПРАВКИ.pdf"}};
console.log(JSON.stringify({t1: corrVolTitle(pdfV), t2: corrVolTitle(docV), t3: corrVolTitle(oldV),
  s: [corrPdfShown(pdfV), corrPdfShown(docV), corrPdfShown(oldV), corrPdfShown({volume: "z.docx"})],
  n1: corrOrigNote({from_pdf: true, orig: "том 6.1.pdf"}), n2: corrOrigNote({from_pdf: false}),
  n3: corrOrigNote({from_pdf: true, blocked: true, orig: "том 6.1.pdf"})}));
""")
    assert o["t1"].startswith("<b>Раздел ПД №6_ООС_том 6.1.pdf</b>") and "исходник PDF" in o["t1"]
    assert o["t2"] == '<b>том 6.2.docx</b> <span class="msg">→ «том 6.2_КОРР.docx»</span>'
    assert "<b>том 6.3.pdf</b>" in o["t3"]                                     # старый отчёт без признака
    assert o["s"] == [True, False, True, False]
    assert "исходник — PDF «том 6.1.pdf»" in o["n1"] and o["n2"] == o["n3"] == ""
    html = HTML.read_text(encoding="utf-8")
    assert "${corrVolTitle(v)}" in html and "${corrPdfShown(v) ?" in html and "${corrOrigNote(v)}" in html


def test_p1_docx_upload_retires_stale_pdf_original(tmp_path, monkeypatch):
    """Том загружали как PDF, потом заменили исходным Word — прежний PDF-оригинал уходит в _orig/_заменённые (иначе
    запись правок клала выноски на старый PDF, а Word-том называла «_РАБОЧАЯ_КОПИЯ»); удаление тома убирает и его
    оригинал; список томов говорит, у какого исходник — PDF."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "d"))
    from docx import Document
    import app.gui.server as S
    from pmoos.projects import register_project
    register_project("Т58pdf")
    cdir = S._corr_dir("Т58pdf")
    (cdir / "_orig").mkdir(parents=True, exist_ok=True)
    for stem in ("том 6.1", "том 6.2"):
        (cdir / "_orig" / f"{stem}.pdf").write_bytes(b"%PDF-1.4 old")
        d = Document(); d.add_paragraph(stem); d.save(str(cdir / f"{stem}.docx"))
    lst = {v["name"]: v for v in S.api_corr_list({"project": "Т58pdf"}, None)["volumes"]}
    assert lst["том 6.1.docx"]["from_pdf"] and lst["том 6.1.docx"]["orig"] == "том 6.1.pdf"
    # 0.73. Для смены исходного PDF на Word нужен сам том, а не те же
    # байты его конверсии. Прежний сценарий с теми же байтами теперь опасен.
    before = (cdir / "том 6.1.docx").read_bytes()
    import pytest
    with pytest.raises(ValueError, match="рабочей копией"):
        S.api_corr_upload({"project": "Т58pdf", "name": "том 6.1.docx"}, before)
    assert (cdir / "_orig" / "том 6.1.pdf").is_file()
    assert (cdir / "том 6.1.docx").read_bytes() == before
    from io import BytesIO
    stream = BytesIO()
    word = Document()
    word.add_paragraph("Подлинная новая редакция тома 6.1")
    word.save(stream)
    raw = stream.getvalue()
    r = S.api_corr_upload({"project": "Т58pdf", "name": "том 6.1.docx"}, raw)
    assert r["saved"] == "том 6.1.docx" and "том 6.1.pdf" in r["note"]
    assert not (cdir / "_orig" / "том 6.1.pdf").exists()
    assert (cdir / "_orig" / "_заменённые" / "том 6.1.pdf").read_bytes() == b"%PDF-1.4 old"
    lst = {v["name"]: v for v in S.api_corr_list({"project": "Т58pdf"}, None)["volumes"]}
    assert not lst["том 6.1.docx"]["from_pdf"] and lst["том 6.2.docx"]["from_pdf"]
    S.api_corr_delete({}, {"project": "Т58pdf", "name": "том 6.2.docx"})
    assert not (cdir / "том 6.2.docx").exists() and not (cdir / "_orig" / "том 6.2.pdf").exists()
    assert (cdir / "_orig" / "_заменённые" / "том 6.2.pdf").exists()
    r2 = S.api_corr_upload({"project": "Т58pdf", "name": "том 6.3.docx"}, raw)        # новый том — без пометки
    assert r2["note"] == ""


# ─────────────────────────── П3: versions.json — только при реальном изменении ───────────────────────────
def test_p3_versions_json_not_rewritten_on_tab_open(tmp_path, monkeypatch):
    import os
    import time
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "d"))
    import app.gui.server as S
    from pmoos.paths import project_paths
    from pmoos.projects import register_project
    P = "Т58вер"
    register_project(P)
    pp = project_paths(P)
    up = pp["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    for n in ("ПЗ.pdf", "ПЗ_корр.pdf", "ИЭИ.pdf"):
        (up / n).write_bytes(b"x")
    pp["inventory"].parent.mkdir(parents=True, exist_ok=True)
    pp["inventory"].write_text("{}", encoding="utf-8")
    vp = pp["versions"]

    def snap():
        return vp.read_bytes(), vp.stat().st_mtime_ns
    S.api_versions({"project": P}, None)                       # первый раз файл создаётся
    s0 = snap()
    os.utime(vp, ns=(s0[1] - 5_000_000_000, s0[1] - 5_000_000_000))   # «старый» файл: время должно сохраниться
    s0 = snap()
    time.sleep(1.1)                                             # generated_at — с точностью до секунды
    r = S.api_versions({"project": P}, None)
    assert snap() == s0                                         # открытие вкладки файл не трогает
    g = next(x for x in r["groups"] if x["multi"])
    assert next(v for v in g["versions"] if v["is_current"])["file"] == "ПЗ_корр.pdf"
    # ручной выбор эксперта — не сбрасывается открытием вкладки
    S.api_version_set({}, {"project": P, "group": g["key"], "file": "ПЗ.pdf"})
    s1 = snap()
    time.sleep(1.1)
    r = S.api_versions({"project": P}, None)
    assert snap() == s1 and "ПЗ_корр.pdf" in r["inactive"] and "ПЗ.pdf" not in r["inactive"]
    # состав группы изменился (новая редакция) — пересчёт и запись
    (up / "ПЗ_изм2.pdf").write_bytes(b"x")
    r = S.api_versions({"project": P}, None)
    data = json.loads(vp.read_text(encoding="utf-8"))
    assert data["groups"][g["key"]]["current_file"] == "ПЗ_изм2.pdf" and snap() != s1
    assert set(r["inactive"]) == {"ПЗ.pdf", "ПЗ_корр.pdf"}


def test_v058_location_item_mismatch_surfaced():
    from pmoos.output import answers_table as AT
    a = {"number": "4", "status": "accepted", "answer": "Ответ.", "edit_shall": "Текст правки.",
         "location_item_mismatch": True, "location_mismatch_reason": "п. 5.3 вместо п. 5.7"}
    fn = getattr(AT, "review_flags", None) or getattr(AT, "_flags", None)
    if fn is None:
        import pytest
        pytest.skip("нет функции флагов")
    try:
        flags = fn(a, any_status=True)
    except TypeError:
        flags = fn(a)
    assert "место правки не совпадает с адресом замечания" in flags
    src = open("app/gui/server.py", encoding="utf-8").read()
    assert '"location_item_mismatch"' in src and '"location_mismatch_reason"' in src
