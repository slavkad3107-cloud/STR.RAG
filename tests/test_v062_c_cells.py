# -*- coding: utf-8 -*-
"""v0.62, аудит «потерянные и испорченные таблицы» (линза C), C-07 — значения ячеек сдаточных таблиц и CSV.

* текст, начинающийся с «=», «+», «-», «@», — строка, а не формула (xlsx: тип «строка» + признак «текст»; CSV для
  Excel — с апострофом впереди); числа и прочерк — как есть;
* управляющие символы (в корпусе Опочки их больше тысячи — \\x0e, \\x01, \\x0f, \\x15…) вычищаются: раньше один такой
  знак в ответе срывал выпуск «Ответов» (docx и xlsx), «ТАБЛИЦЫ изменений» и запись томов;
* текст длиннее предела ячейки Excel (32 767) — с пометкой, где полный текст (раньше openpyxl обрезал молча);
* строки остаются в общей таблице строк (sharedStrings) — Excel 2003 с пакетом совместимости."""
from __future__ import annotations

import csv
import json
import zipfile

import pytest

P = "C07"


def _answers(**over):
    a = {"number": "50", "status": "accepted", "remark": "Обосновать расчёт смета с территории.",
         "edit_location": "Том 6.3, п. 5.7", "edit_was": "= 10191,18*0,005 = 50,96 т/год",
         "edit_shall": "Мсм = 10191,18 * 0,005 = 50,96 т/год (с учётом обочин).",
         "missing_data": "=расчёт по ведомости объёмов работ", "attachments": ["@справка ГИБДД"],
         "target_volumes": ["6.3"], "answer": "+ ответ: расчёт приведён", "category": "-отходы"}
    a.update(over)
    return [a]


@pytest.fixture
def proj(monkeypatch, tmp_path):
    from pmoos.paths import project_paths
    pp = project_paths(P)

    def put(answers):
        pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp, put


def _cells(path):
    import openpyxl
    wb = openpyxl.load_workbook(str(path))
    return [(ws.title, c.coordinate, c.value, c.data_type, c.quotePrefix)
            for ws in wb.worksheets for row in ws.iter_rows() for c in row if c.value is not None]


def _build_all(pp, tmp_path):
    from pmoos.output import answers_table as AT
    return AT.build_deliverables(P, out_dir=tmp_path)


def test_c07_formula_like_text_is_string_in_all_xlsx(proj, tmp_path):
    pp, put = proj
    put(_answers())
    out = _build_all(pp, tmp_path)
    for k in ("answers_xlsx", "changes", "gaps"):
        cells = _cells(out[k])
        assert not [c for c in cells if c[3] == "f"], (k, [c for c in cells if c[3] == "f"])
        with zipfile.ZipFile(out[k]) as z:
            names = z.namelist()
            assert "xl/sharedStrings.xml" in names, k
            sheets = "".join(z.read(n).decode("utf-8") for n in names if n.startswith("xl/worksheets/"))
            assert "<f>" not in sheets and "<f " not in sheets and 't="inlineStr"' not in sheets, k
    ch = {c[2]: c for c in _cells(out["changes"])}
    c = ch["= 10191,18*0,005 = 50,96 т/год"]
    assert c[3] == "s" and c[4], "«было» с «=» — строка с признаком «текст»"
    gp = {c[2]: c for c in _cells(out["gaps"])}
    assert gp["=расчёт по ведомости объёмов работ"][3] == "s"
    assert any(v == "@справка ГИБДД" and q for _t, _c, v, _d, q in _cells(out["gaps"]))


def test_c07_xl_helpers_keep_numbers_and_plain_text():
    from openpyxl import Workbook
    from pmoos.output import answers_table as AT
    wb = Workbook()
    ws = wb.active
    for v in ("-5", "+7,25", "-0.5e-3", "текст", "— прочерк", "=СУММ(A1)", "-лом", "+ ответ", "@x", 12, None):
        ws.append([v])
    n = AT.xl_strings_not_formulas(wb)
    got = {c.value: (c.data_type, bool(c.quotePrefix)) for c in ws["A"] if c.value is not None}
    assert n == 4
    assert got["=СУММ(A1)"] == ("s", True) and got["-лом"][1] and got["+ ответ"][1] and got["@x"][1]
    assert not got["-5"][1] and not got["+7,25"][1] and not got["-0.5e-3"][1] and not got["текст"][1]
    assert got[12][0] == "n"


def test_c07_control_chars_do_not_break_deliverables(proj, tmp_path):
    # \x0c — конец страницы OCR, \x0e/\x01/\x15 — из текстового слоя PDF. На main: IllegalCharacterError / ValueError
    pp, put = proj
    put(_answers(edit_was="Расчет объемов\x0c образования\x0e отходов", remark="Уточнить\x01 расчёт",
                 edit_shall="Новый\x15 текст правки", missing_data="нет\x0f данных",
                 sources=[{"file": "116-25С-ИГДИ.pdf", "loc": "стр. 5", "snippet": "фрагмент\x0e источника"}]))
    out = _build_all(pp, tmp_path)
    from docx import Document
    dtext = "\n".join(c.text for t in Document(str(out["answers_docx"])).tables for r in t.rows for c in r.cells)
    assert "Расчет объемов" in dtext and "Уточнить расчёт" in dtext
    for k in ("answers_xlsx", "changes", "gaps"):
        vals = [str(c[2]) for c in _cells(out[k])]
        assert not any(ch in v for v in vals for ch in "\x0c\x0e\x01\x15\x0f"), k
    assert any("Расчет объемов\n образования отходов" in v for v in (str(c[2]) for c in _cells(out["changes"])))
    from pmoos.output.common import clean_ctrl
    assert clean_ctrl("a\x00b\tc\nd\x0be\x1ff") == "ab\tc\nd\nef" and clean_ctrl(None) is None and clean_ctrl(5) == 5


def test_c07_control_chars_do_not_break_volume_writing(proj, tmp_path):
    # на main: write_corrected_volumes падал целиком (ValueError) — ни тома, ни ручного файла, ни перечня
    from docx import Document
    from pmoos.output import docx_writer as DW
    pp, put = proj
    src = pp["root"] / "Раздел ПД №6_ООС_том 6.1.docx"
    d = Document()
    for t in ["1. Общие сведения", "Текст раздела достаточно длинный для тела тома, абзац первый.", "5.1. Отходы"]:
        d.add_paragraph(t)
    d.save(str(src))
    put(_answers(number="21", edit_location="Том 6.1, п. 5.1", target_volumes=["6.1"], edit_was="Расчет объемов\x0c отходов",
                 edit_shall="Новый\x0e текст правки о расчёте отходов", attachments=["Справка\x01 о вывозе"],
                 calc_task="Пересчитать\x15 таблицу", remark="Уточнить\x0e расчёт отходов",
                 sources=[{"file": "x.pdf", "loc": "стр. 5\x0f", "snippet": "фрагмент"}]))
    outs, failed = DW.write_corrected_volumes(P, [str(src)])
    assert outs and not failed
    aux = pp["out"] / "Раздел ПД №6_ООС_том 6.1_РУЧНЫЕ_ПРАВКИ.docx"
    txt = "\n".join(p.text for p in Document(str(aux)).paragraphs)
    assert "Новый текст правки" in txt and "Пересчитать таблицу" in txt
    assert (pp["out"] / "КОРР_финал-проверка.docx").exists()


def test_c07_too_long_text_marked_not_silently_cut(proj, tmp_path):
    pp, put = proj
    long = "Текст правки по таблице отходов. " * 1300 + "КОНЕЦ"
    assert len(long) > 40000
    put(_answers(edit_shall=long))
    out = _build_all(pp, tmp_path)
    from pmoos.output.answers_table import XL_CELL_MAX
    for k in ("answers_xlsx", "changes"):
        big = [str(c[2]) for c in _cells(out[k]) if len(str(c[2])) > 30000]
        assert big, k
        for v in big:
            assert len(v) <= XL_CELL_MAX and "[обрезано: в ячейке Excel не больше 32767 знаков" in v, (k, v[-160:])
            assert "полный текст — в «Ответы на замечания» (docx)]" in v
    from docx import Document
    dtext = "\n".join(c.text for t in Document(str(out["answers_docx"])).tables for r in t.rows for c in r.cells)
    assert "КОНЕЦ" in dtext, "в docx — полный текст (на него ссылается пометка)"


def test_c07_uprza_csv_text_fields(tmp_path):
    from pmoos.output import uprza_export as UE
    rows = [{"code": "0301", "name": "=Азота диоксид", "g_s": -0.5, "g_s_text": "-0,5", "t_year": 1.2, "t_year_text": "1,2",
             "status": "+проверить", "volume": "6.1", "period_key": "строительство", "stage": "-этап\x0e 1",
             "year": "", "kind": "строка перечня", "table": "@Таблица 3.4", "page": 30, "sheet": 29},
            {"code": "0304", "name": "Азот (II) оксид", "g_s": None, "g_s_text": "", "t_year": 0.3, "t_year_text": "0,3",
             "status": "-", "volume": "6.1", "period_key": "строительство", "stage": "Земляные работы",
             "year": "", "kind": "строка перечня", "table": "Таблица 3.4", "page": 30, "sheet": 29}]
    p = UE._write_pollutants_csv(tmp_path / "v.csv", rows, extended=True)
    with open(p, encoding=UE.CSV_ENCODING, newline="") as f:
        got = list(csv.reader(f, delimiter=";"))
    h = got[0]
    r1, r2 = dict(zip(h, got[1])), dict(zip(h, got[2]))
    assert r1["Наименование_ЗВ"] == "'=Азота диоксид" and r1["Статус"] == "'+проверить"
    assert r1["Этап_строительства"] == "'-этап 1" and r1["Таблица"] == "'@Таблица 3.4"
    assert r1["Выброс_г_с"] == "-0,5", "число — как есть"
    assert r2["Статус"] == "-" and r2["Наименование_ЗВ"] == "Азот (II) оксид"
    assert UE._csv_text_safe("-12,5") == "-12,5" and UE._csv_text_safe("") == ""
