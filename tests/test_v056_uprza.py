# -*- coding: utf-8 -*-
"""v0.56 «Приёмка»: выгрузка для УПРЗА — находки проверки Т7 на ОПОЧКЕ (06.11.2026).

По тесту на находку (1–13). Данные — синтетический том ООС по образцу ОПОЧКИ (таблица 3.4 с этапами
и блоком «Всего за период», таблица 3.7 по годам с переходом на следующую страницу, лист ДЭС,
таблица «Параметры источников выбросов», номера писем). Страницы режутся НАСТОЯЩИМ chunk_text
с перекрытием и перемешиваются — как фрагменты, которые отдаёт база.
"""
from __future__ import annotations

import csv
import io
import random
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from pmoos.output import uprza_emissions as E

F61 = "Раздел ПД №6_ООС_том 6.1.pdf"

HEAD34 = ["Вещество", "Использ.", "критерий", "Значение", "критерия,", "мг/м3", "Класс", "опас-", "ности", "Выброс",
          "загрязняющего", "вещества", "Код", "Наименование", "г/с", "т/год"]
HEAD37 = ["Вещество", "Использ. Кри-", "терий", "Значение", "критерия,", "мг/м3", "Класс", "опас-", "ности", "Выброс",
          "Загрязняющего вещества", "Код", "Наименование", "г/сек.", "т/год"]


def _stamp(n: int, garbled: bool = False) -> list[str]:
    if garbled:
        return ["717/14/15-ɉ-1/ɈɈɋ", "Ʌɢɫɬ", "", str(n), "ɂɡɦ", "Ʉɨɥ.ɭɱ Ʌɢɫɬ ʋ ɞɨɤ.", "ɉɨɞɩ.", "Ⱦɚɬɚ", "",
                str(n), ".", ".", ".", "."]
    return ["717/14/15-П-1/ООС", "Лист", "", "", str(n), "Изм", "Кол.уч Лист № док.", "Подп.", "Дата", "",
            ".", ".", ".", ".", str(n)]


def _row(lines, gs, ty, raw=None):
    """Строка таблицы: строки названия/критерия/класса + значения (как в тексте тома)."""
    vals = raw if raw is not None else ([gs] if gs else []) + [ty]
    return {"lines": list(lines) + list(vals), "gs": gs, "ty": ty}


def _d(s):
    return Decimal(s.replace(",", "."))


def _total(rows, bad: bool = False) -> list[str]:
    n = len(rows)
    if any(r["gs"] in ("-", "") for r in rows):
        gs = "-"
    else:
        s = sum((_d(r["gs"]) for r in rows), Decimal(0)) + (Decimal("0.001") if bad else 0)
        gs = format(s, "f").replace(".", ",")
    ty = format(sum((_d(r["ty"]) for r in rows), Decimal(0)), "f").replace(".", ",")
    return [f"Всего веществ        :      {n}", "", "", "", gs, ty,
            "в том числе твердых  :    1", "", "0,1", "0,1", f"жидких/газообразных  :      {n - 1}", "", "0,2", "0,2"]


R1 = [_row(["0123 диЖелезо триоксид (железа оксид)", "(в пересчете на железо)", "ПДК с/с 0,04000", "3"],
           "0,0055722", "0,0008020"),
      _row(["0203 Хром (в пересчете на хрома (VI)", "оксид)", "ПДК с/с 0,00150", "1"], "0,0001889", "0,0000270"),
      _row(["0301 Азота диоксид (Двуокись азота;", "пероксид азота)", "ПДК м/р 0,20000", "3"], "0,3677651", "1,880935"),
      _row(["0703 Бенз/а/пирен", "ПДК с/с 0,000001", "1"], "0,00000027", "0,000001188")]
R2a = [_row(["0123 диЖелезо триоксид (Железа ок-", "сид) (в пересчете на железо)", "ПДК с/с 0,04000", "3"],
            "0,0156972", "0,00226"),
       _row(["0203 Хром (в пересчете на хрома (VI)", "оксид)", "ПДК с/с 0,00150", "1"], "0,0001889", "0,0000270")]
R2b = [_row(["0301 Азота диоксид (Азот (IV) оксид)", "ПДК м/р 0,20000", "3"], "0,3847342", "1,990255"),
       _row(["0703 Бенз/а/пирен (3,4-Бензпирен)", "ПДК с/с 0,00000", "1"], "0,00000027", "0,000001188")]
R3 = [_row(["0301 Азота диоксид (Азот (IV) оксид)", "ПДК м/р 0,20000", "3"], "0,3329793", "1,755963"),
      _row(["0703 Бенз/а/пирен (3,4-Бензпирен)", "ПДК с/с 0,00000", "1"], "0,00000027", "0,000001188")]
RT = [_row(["0123 диЖелезо триоксид (Железа ок-", "сид) (в пересчете на железо)", "ПДК с/с 0,04000", "3"],
           "-", "0,00226"),
      _row(["0203 Хром (Хром шестивалентный)", "ПДК с/с 0,00150", "1"], "", "0,000027"),
      _row(["0703 Бенз/а/пирен (3,4-Бензпирен)", "ПДК с/с 0,00000", "1"], "-", "0,000001188")]
E25 = [_row(["0301 Азота диоксид (Двуокись", "азота; пероксид азота)", "ПДК м/р", "0,20000", "3"],
            "0,1380998", "4,355115"),
       _row(["0703 Бенз/а/пирен", "ПДК с/с", "0,000001", "1"], "1,5856000E-08", "5,000400E-07",
            raw=["1,5856000E-08 5,000400E-07"]),
       _row(["2902 Взвешенные вещества"], "0,0057342", "0,180834")]
E45a = [_row(["0301 Азота диоксид (Двуокись", "азота; пероксид азота)", "ПДК м/р", "0,20000", "3"],
             "0,2377367", "7,497264"),
        _row(["0703 Бенз/а/пирен", "ПДК с/с", "0,000001", "1"], "7,3787000E-09", "2,326900E-07",
             raw=["7,3787000E-", "09", "2,326900E-07"]),
        _row(["1325 Формальдегид (Муравьи-", "ный альдегид, оксометан,", "ПДК м/р", "0,05000", "2"],
             "0,0002693", "0,008492")]
E45b = [_row(["2704 Бензин (нефтяной, малосер-", "нистый) (в пересчете на уг-", "лерод)", "ПДК м/р", "5,00000", "4"],
             "0,0188482", "0,594397"),
        _row(["2902 Взвешенные вещества"], "0,0097701", "0,308110")]


def _lines(rows):
    return [ln for r in rows for ln in r["lines"]]


def _pages(bad_block: str = "") -> dict[int, str]:
    p = {
        15: ["Письмо Минрегионразвития России от 7 ноября 2012 г № 1613-СГ/005/ГС.",
             "- согласно ответу Администрации Себежского района Псковской области № 1868 от",
             "26.07.2016 г отсутствуют скотомогильники; СанПиН (Минздравом СССР 01.02. 85 г. № 3209-85)."],
        16: ["Жилая застройка на расстоянии от источника 1500 м от границы; источник 2000 мг/м3 по пыли;",
             "ДЭС с источником 1200 кВт. Источник выбросов 3209-85 по СанПиН; источник 2016 г постройки;",
             "от источника 1500,5 м до школы."],
        28: ["Неорганизованный источник выбросов № 6501 œ работа строительной техники.",
             "Организованный источник выбросов № 5501-5510 œ работа дизель-генераторов.",
             "Расчет рассеивания выполнен для этапа ведения работ (источники выбросов №№ 6502 + 6504 +6505 + 5501-5507)."],
        30: _stamp(29) + [
            "Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции автомобильной дороги,",
            "представлен в таблице 3.4.", "", "Таблица 3.4.",
            "Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции автомо-",
            "бильной дороги Опочка œ Дубровка", ""] + HEAD34
            + ["Земляные работы+ проезд строительной техники + асфальтобетон-", "ные работы"] + _lines(R1)
            + _total(R1) + ["Монтажные работы + перевозка грузов+ ДЭС"] + _lines(R2a),
        31: _stamp(30) + HEAD34 + _lines(R2b) + _total(R2a + R2b)
            + ["Благоустройство+ перевозка грузов + ДЭС"] + _lines(R3) + _total(R3)
            + ["Всего за период реконструкции"] + _lines(RT) + _total(RT),
        34: _stamp(33) + [
            "От работы двигателей автотранспорта на 2045 год (неорганизованный источник выбросов",
            "6001) в атмосферу выделяются следующие загрязняющие вещества.",
            "Перечень загрязняющих веществ, поступающих в атмосферный воздух в период эксплуатации",
            "автомобильной дороги представлен в таблице 3.7.", "Таблица 3.7.",
            "Перечень загрязняющих веществ, поступающих в атмосферный воздух в период экс-",
            "плуатации автомобильной дороги Опочка œ Дубровка"] + HEAD37
            + ["2025 год"] + _lines(E25) + _total(E25, bad=bad_block == "2025")
            + ["2045 год"] + _lines(E45a),
        35: _stamp(34) + HEAD37 + ["метиленоксид)"] + _lines(E45b) + _total(E45a + E45b) + [
            "Расчет приземных концентраций вредных веществ.", "Таблица 3.8.",
            "Описание расчетной точки по фактору химического загрязнения атмосферного воздуха при",
            "реконструкции автомобильной дороги", "№ Координаты точки", "1", "64,50", "148,30", "2,00"],
        123: _stamp(122) + ["Приложение 3.1. Расчет максимально-разовых и валовых выбросов загрязняющих веществ в",
                            "атмосферу на период реконструкции."],
        183: _stamp(182, garbled=True) + [
            "Расчёт по программе «Дизель» (Версия 2.0)", "Источник выбросов:", "Площадка: 1", "Цех: 0",
            "Источник: 5501-5510", "Вариант: 0", "Название: ДЭС", "Результаты расчётов:", "Код", "Название веще-",
            "ства", "г/сек", "т/год", "%", "г/сек", "т/год",
            "0337 Углерод оксид", "0.0293000", "0.126450", "0.0", "0.0293000", "0.126450",
            "0703 Бенз/а/пирен", "(3,4-Бензпирен)", "0.000000030 0.000000132", "0.0 0.000000030 0.000000132"],
        198: _stamp(197) + [
            "Параметры источников выбросов", "№ пл.: 1, № цеха: 0", "+", "5501", "ДЭС", "1", "1", "5", "0,17", "0,25",
            "11,01", "1,29", "400,00", "0,00", "-", "-", "1", "99,30", "121,50", "0,00", "0,00", "Код в-ва",
            "Наименование вещества", "Выброс,", "(г/с)", "Выброс, (т/г)", "0301",
            "Азота диоксид (Двуокись азота; пероксид азота)", "0,0268258", "0,115997", "1", "0,03", "+", "6507",
            "Сварочные работы", "1", "3", "5", "0,00", "1,29", "0,00", "10,00", "-", "-", "1", "95,90", "100,60",
            "145,00", "371,50", "Код в-ва", "Наименование вещества", "0123", "Железа оксид", "0,0055722", "0,000802"],
        205: _stamp(204) + ["6204", "Группа неполной суммации с", "коэффициентом \"1,6\": Азота",
                            "диоксид, серы диоксид", "Посты измерения фоновых концентраций", "№ поста", "1", "0,00",
                            "Код в-ва", "Наименование вещества"],
    }
    return {k: "\n".join(f"{ln} " if ln else " " for ln in v) for k, v in p.items()}


def _chunks(bad_block: str = "", seed: int = 7) -> list[dict]:
    from pmoos.ingest.chunking import chunk_text
    out, idx = [], 0
    for pg, text in sorted(_pages(bad_block).items()):
        for piece in chunk_text(text, size=300, overlap=80):
            out.append({"file": F61, "loc": f"стр. {pg}", "page_number": pg, "chunk_index": idx,
                        "is_table": False, "text": piece})
            idx += 1
    random.Random(seed).shuffle(out)       # база отдаёт фрагменты не по порядку
    return out


def _collect(bad_block: str = ""):
    return E.collect_from_chunks(_chunks(bad_block), [F61])


# ───────────────────────────── 1) период ─────────────────────────────
def test_t7_1_period_by_caption_above_and_year_stage_columns():
    _m, info = _collect()
    rows = info["rows"]
    expl = [r for r in rows if E.period_key(r["period"]) == "эксплуатация"]
    assert {r["year"] for r in expl} == {"2025", "2045"}
    y45 = [r for r in expl if r["year"] == "2045"]
    assert [r["code"] for r in y45] == ["0301", "0703", "1325", "2704", "2902"]
    assert all(r["table"].startswith("Таблица 3.7.") and r["kind"] == E.KIND_LIST for r in y45)
    # продолжение таблицы 3.7 на стр. 35 стоит НАД подписью таблицы 3.8 «… при реконструкции …»
    p35 = [r for r in rows if r["page"] == 35]
    assert [r["code"] for r in p35] == ["2704", "2902"]
    assert all(E.period_key(r["period"]) == "эксплуатация" and r["year"] == "2045" for r in p35)
    g = E.split_rows(rows)
    assert set(g) == {("6.1", "строительство"), ("6.1", "эксплуатация")}
    assert not any(r["page"] == 35 for r in g[("6.1", "строительство")])
    assert len({r["code"] for r in g[("6.1", "эксплуатация")] if r["year"] == "2045"}) == 5
    stages = [r["stage"] for r in g[("6.1", "строительство")] if r["kind"] == E.KIND_LIST]
    assert stages[0] == "Земляные работы+ проезд строительной техники + асфальтобетонные работы"
    assert set(stages) == {"Земляные работы+ проезд строительной техники + асфальтобетонные работы",
                           "Монтажные работы + перевозка грузов+ ДЭС", "Благоустройство+ перевозка грузов + ДЭС"}
    assert all(r["year"] == "" for r in g[("6.1", "строительство")])
    # имя, разорванное страницей: «…оксометан,» ⏎ шапка ⏎ «метиленоксид)»
    assert next(r for r in y45 if r["code"] == "1325")["name"] == \
        "Формальдегид (Муравьиный альдегид, оксометан, метиленоксид)"
    # номер листа по штампу (печатный номер на 1 меньше страницы PDF)
    assert {r["page"]: r["sheet"] for r in rows}[30] == "29"


# ───────────────────────────── 2) 0123 со строчной ─────────────────────────────
def test_t7_2_lowercase_name_only_for_reference_code():
    from pmoos.entities import pollutants
    assert "0123" in {p["code"] for p in pollutants()}
    rows = E.parse_emission_rows(
        "Таблица 3.4. Перечень загрязняющих веществ при реконструкции\n\n"
        "0123 диЖелезо триоксид (железа оксид)\n(в пересчете на железо)\nПДК с/с 0,04000\n3\n0,0055722\n0,0008020\n"
        "2045 год\n0,1380998\n4,355115\n"
        "9999 неизвестное вещество\nПДК м/р 0,1\n3\n0,5000\n0,6000\n")
    assert [r["code"] for r in rows] == ["0123"]
    assert rows[0]["name"] == "диЖелезо триоксид (железа оксид) (в пересчете на железо)"
    assert (rows[0]["g_s_text"], rows[0]["t_year_text"]) == ("0,0055722", "0,0008020")
    _m, info = _collect()
    r0123 = [r for r in info["rows"] if r["code"] == "0123"]
    assert [(r["kind"], r["g_s_text"], r["t_year_text"]) for r in r0123] == [
        (E.KIND_LIST, "0,0055722", "0,0008020"), (E.KIND_LIST, "0,0156972", "0,00226"), (E.KIND_TOTAL, "", "0,00226")]


# ───────────────────────────── 3) 0703: научная запись ─────────────────────────────
def test_t7_3_scientific_two_numbers_in_line_and_broken_exponent():
    rows = E.parse_emission_rows(
        "0703 Бенз/а/пирен\nПДК с/с\n0,000001\n1\n1,5856000E-08 5,000400E-07\n"
        "0703 Бенз/а/пирен\nПДК с/с\n0,000001\n1\n7,3787000E-\n09\n2,326900E-07\n"
        "0703 Бенз/а/пирен\n(3,4-Бензпирен)\n0.000000030 0.000000132\n0.0 0.000000030 0.000000132\n")
    assert [(r["g_s_text"], r["t_year_text"]) for r in rows] == [
        ("1,5856000E-08", "5,000400E-07"), ("7,3787000E-09", "2,326900E-07"), ("0,000000030", "0,000000132")]
    assert rows[0]["g_s"] == 1.5856e-08 and rows[1]["g_s"] == 7.3787e-09 and rows[1]["t_year"] == 2.3269e-07
    assert rows[0]["criterion"] == "ПДК с/с" and rows[0]["criterion_value"] == 0.000001 and rows[0]["class"] == "1"
    assert rows[2]["name"] == "Бенз/а/пирен (3,4-Бензпирен)"
    _m, info = _collect()
    e = [(r["year"], r["g_s_text"]) for r in info["rows"] if r["code"] == "0703" and r["year"]]
    assert e == [("2025", "1,5856000E-08"), ("2045", "7,3787000E-09")]


# ───────────────────────────── 4) точность ─────────────────────────────
def test_t7_4_values_without_loss_of_digits(tmp_path):
    from pmoos.output.uprza_export import _fmt_float, _val, _write_pollutants_csv
    assert _val({"g_s": 2.7e-07, "g_s_text": "0,00000027"}, "g_s") == "0,00000027"     # было 0.0000003 (+11 %)
    assert _val({"g_s": 0.5, "g_s_text": "0,3677651"}, "g_s") == "0,5"                 # текст устарел — из числа
    assert _fmt_float(1.5856e-08) == "1,5856E-08" and _fmt_float(0.00000027) == "2,7E-07"
    assert _fmt_float(0.0009240) == "0,000924"
    p = tmp_path / "v.csv"
    _write_pollutants_csv(p, [{"code": "0703", "name": "Бенз/а/пирен", "g_s": 1.5856e-08, "t_year": 5.0004e-07,
                               "g_s_text": "1,5856000E-08", "t_year_text": "5,000400E-07"},
                              {"code": "0703", "name": "Бенз/а/пирен", "g_s": 2.7e-07, "t_year": 1.188e-06}])
    rows = list(csv.reader(io.StringIO(p.read_bytes().decode("cp1251")), delimiter=";"))
    assert rows[1][2:4] == ["1,5856000E-08", "5,000400E-07"] and rows[2][2:4] == ["2,7E-07", "1,188E-06"]


# ───────────────────────────── 5) дубли ─────────────────────────────
def test_t7_5_equal_rows_of_different_stages_kept_overlap_repeat_removed():
    _m, info = _collect()
    rows = info["rows"]
    r0703 = [r for r in rows if r["code"] == "0703" and r["kind"] == E.KIND_LIST and not r["year"]]
    assert len(r0703) == 3 and len({r["stage"] for r in r0703}) == 3
    assert sum(1 for r in r0703 if r["page"] == 31) == 2                   # этапы 2 и 3: та же стр., те же числа
    r0203 = [r for r in rows if r["code"] == "0203" and r["kind"] == E.KIND_LIST]
    assert [r["page"] for r in r0203] == [30, 30] and r0203[0]["g_s"] == r0203[1]["g_s"]
    # каждая строка тома ровно один раз, хотя фрагменты перекрываются и пришли вперемешку
    sig = [(r["code"], r["page"], r["stage"], r["year"], r["kind"]) for r in rows]
    assert len(sig) == len(set(sig))
    assert len([r for r in rows if r["kind"] in (E.KIND_LIST, E.KIND_TOTAL)]) == 4 + 4 + 2 + 3 + 3 + 5
    # повтор ОДНОЙ строки (та же строка, тот же блок) убирается; строки других этапов — нет
    assert len(E.dedup_rows(rows + [dict(rows[0])])) == len(rows)
    g = E.split_rows(rows + [dict(rows[0])])
    assert sum(len(v) for v in g.values()) == len(rows)


# ───────────────────────────── 6) «Всего за период» ─────────────────────────────
def test_t7_6_total_for_period_block_exported_with_empty_gs():
    _m, info = _collect()
    tot = [r for r in info["rows"] if r["kind"] == E.KIND_TOTAL]
    assert [(r["code"], r["g_s"], r["g_s_text"], r["t_year_text"]) for r in tot] == [
        ("0123", None, "", "0,00226"), ("0203", None, "", "0,000027"), ("0703", None, "", "0,000001188")]
    assert all(r["stage"] == "Всего за период реконструкции" and E.period_key(r["period"]) == "строительство"
               for r in tot)
    assert all(r["status"].startswith("сверено") and "прочерк" in r["status"] for r in tot)


# ───────────────────────────── 7) № ИЗА ─────────────────────────────
def test_t7_7_iza_only_in_context_ranges_expanded_params_table():
    _m, info = _collect()
    iza = {z["iza"]: z for z in info["iza"]}
    assert not {"1613", "1868", "3209", "2012", "2016", "2045", "0301", "0123", "6204"} & set(iza)
    # ревью: после «источника» — расстояние, концентрация, мощность, № СанПиН, год, дробь (стр. 16) — не ИЗА
    assert not {"1500", "2000", "1200"} & set(iza)
    assert {"6501", "6502", "6504", "6505", "6001", "6507"} <= set(iza)
    assert {str(n) for n in range(5501, 5511)} <= set(iza)          # «№ 5501-5510» развёрнут
    assert iza["5501"]["pages_params"] == [198] and iza["5501"]["name"] == "ДЭС"
    assert iza["6507"]["name"] == "Сварочные работы" and iza["6501"]["name"] == "работа строительной техники"
    assert iza["6001"]["pages_text"] == [34]
    # N_источника — только у строк, где номер известен (лист расчёта источника)
    des = [r for r in info["rows"] if r["kind"] == E.KIND_SHEET]
    assert [r["code"] for r in des] == ["0337", "0703"] and all(r["iza"] == "5501-5510" for r in des)
    assert all(r["iza"] == "" for r in info["rows"] if r["kind"] != E.KIND_SHEET)


# ───────────────────────────── 8) сводный: пара из одной строки ─────────────────────────────
def test_t7_8_summary_pair_from_one_row():
    a = {"code": "0301", "name": "Азота диоксид", "g_s": 0.3847342, "t_year": 1.990255, "file": F61, "page": 31}
    b = {"code": "0301", "name": "Азота диоксид", "g_s": 0.2377367, "t_year": 7.497264, "file": F61, "page": 34}
    m = E.merge_rows([b, a])
    assert len(m) == 1 and (m[0]["g_s"], m[0]["t_year"], m[0]["page"]) == (0.3847342, 1.990255, 31)
    assert m[0]["sources"] == 2
    assert E.merge_rows([{"code": "0123", "name": "x", "g_s": None, "t_year": 0.00226}])[0]["t_year"] == 0.00226
    merged, info = _collect()
    s = {r["code"]: r for r in merged}
    assert (s["0301"]["g_s_text"], s["0301"]["t_year_text"], s["0301"]["page"], s["0301"]["stage"]) == \
        ("0,3847342", "1,990255", 31, "Монтажные работы + перевозка грузов+ ДЭС")
    for code, r in s.items():   # пара — из одной настоящей строки тома
        assert any(x["code"] == code and x["g_s"] == r["g_s"] and x["t_year"] == r["t_year"]
                   and x["page"] == r["page"] for x in info["rows"])


# ───────────────────────────── 9) статусы ─────────────────────────────
def test_t7_9_statuses_honest():
    _m, info = _collect()
    assert not any(r["status"].startswith("проверить") for r in info["rows"])
    des = [r for r in info["rows"] if r["kind"] == E.KIND_SHEET]
    assert all(r["status"].startswith("справочно: расчёт одного источника") for r in des)
    # период листа ДЭС — по заголовку «Приложение 3.1 … на период реконструкции» (не «период не указан»)
    assert all(E.period_key(r["period"]) == "строительство" for r in des)
    rows = E.parse_emission_rows(
        "Таблица 3.4. Перечень загрязняющих веществ при реконструкции\n\nЭтап 1\n"
        "0301 Азота диоксид\nПДК м/р 0,2\n3\n0,1000\n0,2000\nВсего веществ : 2\n0,3000\n0,4000\n")
    assert rows[0]["stage"] == "Этап 1"
    assert rows[0]["status"].startswith("проверить:") and "1 из 2" in rows[0]["status"]
    rows = E.parse_emission_rows("0301 Азота диоксид\nПДК м/р 0,2\n3\n0,1000\n0,2000\n")
    assert rows[0]["status"].startswith("не сверялось:") and "подпись" in rows[0]["status"]


# ───────────────────────────── 10) контроль по СВОЕЙ сводной ─────────────────────────────
def test_t7_10_each_block_checked_against_its_own_total():
    _m, info = _collect()
    blocks = {}
    for r in info["rows"]:
        if r["kind"] in (E.KIND_LIST, E.KIND_TOTAL):
            blocks.setdefault(r["stage"] or r["year"], set()).add(r["status"])
    assert len(blocks) == 6 and all(len(v) == 1 and next(iter(v)).startswith("сверено") for v in blocks.values())
    s45 = next(iter(blocks["2045"]))
    assert s45.startswith("сверено с итогом блока тома") and "веществ 5" in s45
    assert "Σг/с" in s45 and "Σт/год" in s45 and "округлен" not in s45     # сошлось точно
    _m, info = _collect(bad_block="2025")           # итог одного блока не сходится → флаг только у него
    bad = {r["year"] or r["stage"] for r in info["rows"] if r["status"].startswith("проверить")}
    assert bad == {"2025"}
    st = next(r["status"] for r in info["rows"] if r["year"] == "2025")
    assert st.startswith("проверить:") and "0,1438340" in st and "0,1448340" in st


# ───────────────────────────── выгрузка целиком (11–13) ─────────────────────────────
@pytest.fixture
def export(tmp_path, monkeypatch):
    from pmoos.projects import register_project
    from pmoos.output import uprza_export as X
    register_project("У56")
    chunks = _chunks()
    monkeypatch.setattr(E, "collect_from_index", lambda project, *a, **k: E.collect_from_chunks(chunks, [F61]))
    out = tmp_path / "выгрузка"
    return (lambda: X.build_uprza_export("У56", out_dir=out)), out


def _csv(path: Path) -> tuple[list[str], list[dict]]:
    rows = list(csv.reader(io.StringIO(Path(path).read_bytes().decode("cp1251")), delimiter=";"))
    return rows[0], [dict(zip(rows[0], r)) for r in rows[1:]]


def test_t7_11_task_text_honest(export):
    run, out = export
    res = run()
    assert Path(res["zadanie"]).parent == out and res["istochniki"].parent == out
    t = Path(res["zadanie"]).read_text(encoding="utf-8-sig")
    # неверные утверждения находки 11 и ревью («без искажений» — сверка сумм этого не доказывает)
    for bad in ("ВСЕ распознанные строки", "ок — ", "вещества по источникам", "НЕ ПОПАДЁТ", "UTF-8-BOM",
                "без искажений"):
        assert bad not in t, bad
    # «на 1 меньше» — по штампам этого тома (в синтетике лист = стр. − 1), а не для всех объектов подряд
    for good in ("ВЫГРУЗКА СПРАВОЧНАЯ", "Стр — страница PDF (печатный номер листа на 1 меньше",
                 "№ ИЗА не указывается", "«Параметры источников выбросов»", "Windows-1251", "десятичная запятая",
                 "«том 6.1»", "выборочно", "НЕ СКЛАДЫВАЙТЕ", "«Вид_строки»", "_архив_выгрузок", "Примечание"):
        assert good in t, good
    import re as _re
    assert _re.search(r"ИТОГ КОНТРОЛЯ: строк \d+; .*проверить — 0;", t)
    assert _re.search(r"2025 г\. — 3; 2045 г\. — 5", t)
    assert "[0123] диЖелезо триоксид" in t


def test_t7_12_csv_for_excel_2003(export):
    run, out = export
    res = run()
    raw = Path(res["vybrosy_6.1_строительство"]).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    with pytest.raises(UnicodeDecodeError):
        raw.decode("utf-8")
    h, data = _csv(res["vybrosy_6.1_строительство"])
    assert h[:6] == ["Код_ЗВ", "Наименование_ЗВ", "Выброс_г_с", "Выброс_т_год", "N_источника", "Статус"]
    assert {"Том", "Период", "Этап_строительства", "Год_эксплуатации", "Вид_строки", "Стр", "Лист"} <= set(h)
    r = next(d for d in data if d["Код_ЗВ"] == '="0301"' and d["Этап_строительства"].startswith("Земляные"))
    assert (r["Выброс_г_с"], r["Выброс_т_год"], r["Том"], r["Стр"], r["Лист"]) == \
        ("0,3677651", "1,880935", "том 6.1", "30", "29")
    assert not any("." in d["Выброс_г_с"] + d["Выброс_т_год"] for d in data)
    assert "сумма г/с" in r["Статус"]                     # «Σ» вне 1251 → «сумма»
    des = [d for d in data if d["Вид_строки"] == "расчёт источника"]
    assert des and all(d["N_источника"] == "5501-5510" for d in des) and des[0]["Выброс_г_с"] == "0,0293000"
    from pmoos.output.uprza_export import _cp1251
    assert _cp1251("мг/м³ Опочка œ Дубровка, SO₂") == "мг/м3 Опочка – Дубровка, SO2"
    # сводный: пара г/с + т/год из одной строки (максимум г/с), с томом, этапом и страницей
    _h, s = _csv(res["vybrosy"])
    s0301 = next(d for d in s if d["Код_ЗВ"] == '="0301"')
    assert (s0301["Выброс_г_с"], s0301["Выброс_т_год"], s0301["Том"], s0301["Стр"]) == \
        ("0,3847342", "1,990255", "том 6.1", "31")
    assert s0301["Статус"].startswith("формат кода верен; строка тома — сверено")
    hi, src = _csv(res["istochniki"])
    assert hi[0] == "N_источника" and hi[-1] == "Примечание"
    assert {d["N_источника"] for d in src} >= {"5501", "6507", "6001"}
    assert not {"1613", "1868", "3209", "1500", "2000", "1200"} & {d["N_источника"] for d in src}


def test_t7_13_busy_file_written_under_new_name(export, monkeypatch):
    run, out = export
    run()
    real_open, real_replace = Path.open, Path.replace

    def fake_open(self, mode="r", *a, **k):           # как Excel: файл открыт — запись запрещена
        if self.name == "uprza_istochniki.csv" and "w" in mode:
            raise PermissionError(13, "Permission denied", str(self))
        return real_open(self, mode, *a, **k)

    def fake_replace(self, target):                   # … и переименование тоже
        if self.name == "uprza_istochniki.csv":
            raise PermissionError(32, "Процесс не может получить доступ к файлу", str(self))
        return real_replace(self, target)

    monkeypatch.setattr(Path, "open", fake_open)
    monkeypatch.setattr(Path, "replace", fake_replace)
    res = run()
    assert res["busy"] == ["uprza_istochniki.csv"]
    assert res["istochniki"].name == "uprza_istochniki (2).csv" and res["istochniki"].exists()
    assert res["vybrosy"].name == "uprza_vybrosy.csv" and res["vybrosy"].exists()
    assert any(b.startswith("_архив_выгрузок/uprza_vybrosy.до-") for b in res["backups"])
    assert all((out / b).exists() for b in res["backups"])
    assert "uprza_istochniki (2).csv" in Path(res["zadanie"]).read_text(encoding="utf-8-sig")


@pytest.mark.skipif(sys.platform != "win32", reason="блокировка файла как у Excel — только Windows")
def test_t7_13_real_windows_lock(export):
    import ctypes
    import ctypes.wintypes as wt
    run, out = export
    p = run()["istochniki"]
    before = p.read_bytes()
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = wt.HANDLE
    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    h = k32.CreateFileW(str(p), 0x80000000, 0x1, None, 3, 0, None)   # чтение, другим — только чтение
    assert h not in (None, wt.HANDLE(-1).value)
    try:
        res = run()
    finally:
        k32.CloseHandle(wt.HANDLE(h))
    assert res["busy"] == ["uprza_istochniki.csv"] and p.read_bytes() == before
    assert Path(res["istochniki"]).name == "uprza_istochniki (2).csv"


def test_stale_files_of_previous_export_moved_to_backup(export):
    run, out = export
    out.mkdir(parents=True, exist_ok=True)
    old = out / "uprza_vybrosy_том-6.1_период_не_указан.csv"
    old.write_text("старое", encoding="utf-8")
    res = run()
    assert "uprza_vybrosy_том-6.1_период_не_указан.csv" in res["stale"] and not old.exists()
    assert any(b.startswith("_архив_выгрузок/uprza_vybrosy_том-6.1_период_не_указан.до-") for b in res["backups"])
    assert list(res)[0] == "istochniki"            # GUI открывает первый путь результата


# ───────────────────────────── замечания ревью (06.11) ─────────────────────────────
def _iza(text: str) -> list[str]:
    return [x[0] for x in E._iza_mentions([(1, ln) for ln in text.splitlines()])]


def test_review_iza_not_taken_from_units_years_and_document_numbers():
    """Р2-1: «источник» + 4 цифры — не всегда № ИЗА (на других объектах вернулись бы ложные ИЗА)."""
    for t in ("на расстоянии от источника 1500 м от границы", "источник 2000 мг/м3", "источником 1200 кВт",
              "Источник выбросов 3209-85 по СанПиН", "источник 2016 г", "от источника 1500,5 м",
              "источник 2018 года", "источники 2018–2020 гг.", "ИЗА 6001 г. Опочка", "источника 0,5 км"):
        assert _iza(t) == [], t
    assert _iza("источники выбросов №№ 6502, 6504 и 6505") == ["6502", "6504", "6505"]
    assert _iza("Источник №5501-5503 (ДЭС)") == ["5501", "5502", "5503"]
    assert _iza("источник выбросов № 6001 œ автодорога") == ["6001"]
    assert _iza("источник 6501 мощностью 10 кВт") == ["6501"]           # единица — не сразу после номера
    assert _iza("ИЗА 0001") == ["0001"]


def test_review_range_only_iza_marked_not_in_params_appendix(export):
    """Р1-1: номера, которые в томе есть только внутри диапазона («№ 5501-5510»), в «Параметрах источников»
    отдельно не указаны — выгрузка так и пишет (а не «заполняет расчётчик по приложению тома»)."""
    _m, info = _collect()
    iza = {z["iza"]: z for z in info["iza"]}
    assert iza["5501"]["only_range"] is False and iza["5501"]["pages_params"] == [198]
    assert iza["5501"]["note"].startswith("параметры — в приложении тома")
    z = iza["5505"]
    assert z["only_range"] is True and z["ranges"] == ["5501-5507", "5501-5510"] and z["pages_params"] == []
    assert "отдельно не указан" in z["note"] and "там: 5501)" in z["note"] and "5501-5510" in z["note"]
    assert z["name"] == "работа дизель-генераторов"           # подсказка диапазона — для всех его номеров
    assert iza["5508"]["ranges"] == ["5501-5510"]
    assert iza["6001"]["note"].startswith("в приложении «Параметры источников выбросов» не найден")
    run, out = export
    res = run()
    _h, src = _csv(res["istochniki"])
    r = next(d for d in src if d["N_источника"] == "5505")
    assert "отдельно не указан" in r["Примечание"] and r["Наименование"] == "работа дизель-генераторов"
    assert not any("заполняет расчётчик" in d["Наименование"] for d in src)
    assert next(d for d in src if d["N_источника"] == "5501")["Примечание"].startswith("параметры — в приложении")


def test_review_rounding_tolerance_of_block_sum():
    """Р2-2: строки тома округлены по отдельности — расхождение суммы в пределах округления не «проверить»."""
    codes = ["0301", "0304", "0328", "0330", "0337", "0342", "0344", "0616", "0703", "1325", "2704", "2732", "2908"]

    def block(total_gs: str) -> list[dict]:
        txt = "Таблица 3.4. Перечень загрязняющих веществ при реконструкции\n\nЭтап 1\n"
        for c in codes:
            txt += f"{c} Вещество\nПДК м/р 0,2\n3\n0,0000001\n0,0000001\n"
        return E.parse_emission_rows(txt + f"Всего веществ : 13\n{total_gs}\n0,0000013\n")

    st = block("0,0000007")[0]["status"]          # 13 × 0,0000001 = 0,0000013; допуск 13×½ + ½ = 7 ед.
    assert st.startswith("сверено с итогом блока тома") and "с точностью до округления" in st
    assert "0,0000006" in st and "Σт/год" in st
    assert block("0,0000013")[0]["status"] == "сверено с итогом блока тома: веществ 13, Σг/с, Σт/год"
    st = block("0,0000030")[0]["status"]          # 17 ед. — больше, чем даёт округление
    assert st.startswith("проверить:") and "0,0000013" in st and "0,0000030" in st


def test_review_repeat_inside_block_removed_before_check():
    """Р2-5: перекрытие фрагментов не склеилось (кусок текста страницы попал дважды) — повтор строки
    убирается ДО сверки с итогом, блок не получает ложное «распознано веществ 3 из 2»."""
    head = "Таблица 3.4. Перечень загрязняющих веществ при реконструкции\n\nЭтап 1\n"
    row1 = "0301 Азота диоксид\nПДК м/р 0,2\n3\n0,1000\n0,2000\n"
    row2 = "0304 Азот (II) оксид\nПДК м/р 0,4\n3\n0,0500\n0,0600\n"
    tail = "Всего веществ : 2\n0,1500\n0,2600\n"
    chunks = [{"file": F61, "loc": "стр. 30", "page_number": 30, "chunk_index": 0, "is_table": False,
               "text": head + row1 + row2},
              # продолжение начинается с того же куска, но с другими пробелами — стык не находится
              {"file": F61, "loc": "стр. 30", "page_number": 30, "chunk_index": 1, "is_table": False,
               "text": row2.replace("\n", " \n") + tail}]
    _m, info = E.collect_from_chunks(chunks, [F61])
    assert [r["code"] for r in info["rows"]] == ["0301", "0304"]
    assert all(r["status"].startswith("сверено с итогом блока тома: веществ 2") for r in info["rows"])


def test_review_standalone_docx_tables():
    """Р2-3: таблица-единица пропускается, только если повторяет текст своей страницы PDF; отдельные
    таблицы DOCX/XLSX вида «Перечень» разбираются, прочие таблицы с кодами — не разбираются, но учтены."""
    fd = "Раздел ПД №8_ООС_том 8.1.docx"
    t1 = "\n".join([
        "Вещество | Вещество | Использ. критерий | Значение критерия, мг/м3 | Класс опасности | Выброс вещества | "
        "Выброс вещества",
        "код | наименование |  |  |  | г/с | т/год",
        "1 | 2 | 3 | 4 | 5 | 6 | 7",
        " | ".join(["Земляные работы"] * 7),
        "0301 | Азота диоксид (Двуокись азота; пероксид азота) | ПДК м/р | 0,20000 | 3 | 0,3677651 | 1,880935",
        "0703 | Бенз/а/пирен | ПДК с/с | 0,000001 | 1 | 0,00000027 | 0,000001188",
        "Всего веществ : 2 | Всего веществ : 2 |  |  |  | 0,36776537 | 1,880936188",
        " | ".join(["Монтажные работы"] * 7),
        "0301 | Азота диоксид (Двуокись азота; пероксид азота) | ПДК м/р | 0,20000 | 3 | 0,1000000 | 0,200000",
        "Всего веществ : 1 | Всего веществ : 1 |  |  |  | 0,1000000 | 0,200000"])
    t3 = "\n".join([
        " | ".join(["Перечень загрязняющих веществ, выбрасываемых в атмосферу в период эксплуатации"] * 7),
        "Вещество | Вещество | Использ. критерий | Значение критерия, мг/м3 | Класс опасности | Выброс вещества | "
        "Выброс вещества",
        " | ".join(["2025 год"] * 7),
        "0301 | Азота диоксид | ПДК м/р | 0,20000 | 3 | 0,1380998 | 4,355115",
        "Всего веществ : 1 | Всего веществ : 1 |  |  |  | 0,1380998 | 4,355115"])
    pdk = "Код | Наименование | ПДК м/р | ПДК с/с\n0301 | Азота диоксид | 0,2 | 0,04\n0330 | Сера диоксид | 0,5 | 0,05"
    chunks = [
        {"file": fd, "loc": "абз. ~12", "page_number": 12, "chunk_index": 0, "is_table": False,
         "text": "Таблица 3.4 – Перечень загрязняющих веществ в период строительства приведён ниже."},
        {"file": fd, "loc": "таблица 1", "page_number": 1, "chunk_index": 5, "is_table": True, "text": t1},
        {"file": fd, "loc": "таблица 2", "page_number": 2, "chunk_index": 6, "is_table": True, "text": pdk},
        {"file": fd, "loc": "таблица 3", "page_number": 3, "chunk_index": 7, "is_table": True, "text": t3},
    ]
    _m, info = E.collect_from_chunks(chunks, [fd])
    rows = info["rows"]
    assert [(r["code"], r["stage"], r["year"]) for r in rows] == [
        ("0301", "Земляные работы", ""), ("0703", "Земляные работы", ""), ("0301", "Монтажные работы", ""),
        ("0301", "", "2025")]
    assert all(r["page"] is None for r in rows)                       # у DOCX нет страниц PDF
    assert [(r["g_s_text"], r["t_year_text"]) for r in rows[:2]] == [("0,3677651", "1,880935"),
                                                                     ("0,00000027", "0,000001188")]
    assert all(r["kind"] == E.KIND_LIST and r["status"].startswith("сверено") for r in rows)
    assert {E.period_key(r["period"]) for r in rows[:3]} == {"период не указан"}   # подпись — в абзацах
    assert E.period_key(rows[3]["period"]) == "эксплуатация"                      # название внутри таблицы
    assert rows[0]["table"].startswith("таблица 1")
    tabs = {t["loc"]: t for t in info["tables"]}
    assert tabs["таблица 1"]["parsed"] and tabs["таблица 1"]["rows"] == 3
    assert not tabs["таблица 2"]["parsed"] and tabs["таблица 2"]["code_rows"] == 2      # ПДК — не «Перечень»
    # PDF: таблица-единица той же страницы повторяет текст — строки не задваиваются
    pdf = [{"file": F61, "loc": "стр. 30", "page_number": 30, "chunk_index": 0, "is_table": False,
            "text": "Таблица 3.4. Перечень загрязняющих веществ при реконструкции\n\nЭтап 1\n"
                    "0301 Азота диоксид\nПДК м/р 0,2\n3\n0,1000\n0,2000\nВсего веществ : 1\n0,1000\n0,2000\n"},
           {"file": F61, "loc": "стр. 30 (таблица)", "page_number": 30, "chunk_index": 9, "is_table": True,
            "text": "Код | Наименование | Класс | г/с | т/год\n0301 | Азота диоксид | 3 | 0,1000 | 0,2000"}]
    _m, info = E.collect_from_chunks(pdf, [F61])
    assert [r["code"] for r in info["rows"]] == ["0301"] and info["tables"] == []
    from pmoos.output.uprza_export import _standalone_tables_text
    txt = "\n".join(_standalone_tables_text([dict(t, file=fd) for t in tabs.values()]))
    assert "таблица 1: разобрана" in txt and "таблица 2 (строк с кодами 2)" in txt


def test_review_page_column_text_from_stamps():
    """Р2-4: «печатный номер листа на 1 меньше» — только если так по штампам выгрузки."""
    from pmoos.output.uprza_export import _page_col_text, _sheet_offset
    assert _sheet_offset([{"page": 30, "sheet": "29"}, {"page": 31, "sheet": "30"}, {"page": 5, "sheet": ""}]) == 1
    assert _sheet_offset([{"page": 30, "sheet": "29"}, {"page": 40, "sheet": "38"}]) == "разная"
    assert _sheet_offset([{"page": None, "sheet": ""}]) is None
    assert _page_col_text(1).startswith("Стр — страница PDF (печатный номер листа на 1 меньше")
    assert _page_col_text(0) == "Стр — страница PDF (совпадает с печатным номером листа);"
    assert "меньше" not in _page_col_text("разная") and "«Лист»" in _page_col_text("разная")
    assert _page_col_text(None) == "Стр — страница PDF;"


def test_review_backups_in_archive_folder_and_summing_warning(export):
    """Р1-4, Р1-2: бэкапы (и старые «….до-ДАТА.csv» прежних версий) — в «_архив_выгрузок», рядом с рабочими
    файлами их нет; в ЗАДАНИИ — предупреждение не складывать строки разных видов и этапов."""
    run, out = export
    out.mkdir(parents=True, exist_ok=True)
    (out / "uprza_vybrosy.до-20260926-235718.csv").write_text("старый бэкап", encoding="utf-8")
    run()
    res = run()
    assert res["backups"] and all(b.startswith("_архив_выгрузок/") and (out / b).exists() for b in res["backups"])
    assert not [p.name for p in out.iterdir() if ".до-" in p.name]
    assert (out / "_архив_выгрузок" / "uprza_vybrosy.до-20260926-235718.csv").read_text(encoding="utf-8") \
        == "старый бэкап"
    t = Path(res["zadanie"]).read_text(encoding="utf-8-sig")
    i = t.find("НЕ СКЛАДЫВАЙТЕ")
    assert i > 0 and "итог за период" in t[i:i + 600] and "расчёт источника" in t[i:i + 600]
