"""Проверки на искусственном листе ДЭС. Без данных объекта и запуска моделей."""
from copy import deepcopy
from decimal import Decimal
import hashlib

import pytest

from pmoos.output import diesel_review as dr

QUESTION = ("Уточнить принятый в расчёте рассеивания загрязняющих веществ в приземном слое атмосферы "
            "на период реконструкции объекта объём газовоздушной смеси для ДЭС (ИЗА № 5200, № 5201) "
            "согласно данным расчёта источников выбросов в атмосферу (приложение 3.1). "
            "Том 8.2, приложение 4.2. Том 8.2, приложение 3.1.")
ANSWER = dict(number="7", remark=QUESTION, target_volumes=["8.2"], oos_volume="ООС том 8.2.pdf")
SOURCE = ["Расчёт по программе «Дизель» (Версия 2.0)", "ГОСТ Р 11111-2010 «Учебный пример»",
          "Площадка: 7", "Цех: 0", "Источник: 5200", "Вариант: 0", "Название: ДЭС",
          "Источник выделений: [1] Пример", "Эксплуатационная мощность стационарной дизельной установки Pэ=30 [кВт]"]
FLOW = ["Объёмный расход отработавших газов (Qог):",
        "Удельный расход топлива на эксплуатационном (или номинальном) режиме работы",
        "двигателя bэ=200 [г/кВт*ч]", "Высота источника выбросов H=0 [м]",
        "Температура отработавших газов Tог=600 [К]",
        "Qог=8.72*0.000001*bэ*Рэ/(1.31/(1+Тог/273))=0.127717 [м3/с]"]
REPORT = ["УПРЗА «ЭКОЛОГ» 4.70", "Предприятие: 4, Дорога 2 этап", "ВИД: 1, строительство",
          "ВР: 3, Вариант расчета", "Расчет: «Расчет рассеивания по МРР-2017» (лето)"]
HEADER = ["Параметры источников выбросов", "Учет", "при", "расч.", "№", "ист.", "Наименование источника",
          "Вар. Тип", "Высота", "ист.", "(м)", "Диаметр", "устья", "(м)", "Объем", "ГВС", "(куб.м/с)",
          "Скорость", "ГВС", "(м/с)", "Плот-", "ность", "ГВС,", "(кг/куб.м)", "Темп.", "ГВС", "(°С)"]
ROW = ["+", "5200", "ДЭС", "1", "1", "4", "0,15", "0,21", "11,88", "1,23", "380,0"]


def box(x, y):
    return [x-3, y, x+3, y+7]


def sample():
    hits = []
    for n, role, lines in [(6, "source", SOURCE), (7, "flow", FLOW), (10, "report", REPORT)]:
        hits.append(dict(role=role, lines=lines[:], page=n, size=[540, 760],
                         boxes=[box(40, 30+i*14) for i in range(len(lines))]))
    boxes = [box(370, 24)]+[box(x, 100+i*9) for x, k in zip(
        (32, 60, 110, 150, 195, 240, 278, 320, 365, 407), (3, 2, 1, 1, 3, 3, 3, 3, 4, 3)) for i in range(k)]
    hits.append(dict(page=11, role="header", size=[760, 540], lines=HEADER[:], boxes=boxes))
    xs = (32, 60, 110, 138, 162, 195, 240, 278, 320, 365, 407)
    hits.append(dict(page=12, role="rows", size=[760, 540], lines=[
        "№ пл.: 7, № цеха: 0", *ROW, "%", "5201", *ROW[2:]],
        boxes=[box(370, 24)]+[box(x, y) for y in (50, 210) for x in xs]))
    return dict(pages=80, title=dict(token="8.2", code="УЧ-1/ООС", pk="2", count=2),
                digest=hashlib.sha256(b"test").hexdigest(), hits=hits)


def test_select_exact_question():
    assert dr.requested(ANSWER) == {"sources": ["5200", "5201"], "volume": "8.2"}
    assert dr.requested(dict(ANSWER, target_volumes=["8.3"])) is None
    assert dr.requested(dict(ANSWER, target_volumes=["8.2", "8.3"])) is None


@pytest.mark.parametrize("old,new", [
    ("ИЗА", "пункт"), ("5201", "5200"), ("5201", "52010"), ("атмосферы", "воздуха"),
    ("объём", "высоту"), ("ДЭС", "котла"), ("8.2, приложение 3.1", "8.3, приложение 3.1"),
    ("4.2", "4.3"), ("смеси", "воды"), ("Уточнить", "Не уточнять"),
    ("3.1).", "3.2)."), ("№ 5200", "№ 5100–5200"), ("реконструкции", "эксплуатации"),
])
def test_unrelated_task(old, new):
    assert old in QUESTION
    assert not dr.requested(dict(ANSWER, remark=QUESTION.replace(old, new)))


@pytest.mark.parametrize("source,mapping", [
    ("5200", ["single", "none"]), ("5201", ["none", "single"]),
    ("5200–5201", ["range", "range"]), ("5199-5200", ["range", "none"]),
    ("5198", ["none", "none"])])
def test_diameter_is_not_flow(source, mapping):
    sample_data = sample()
    sample_data["hits"][0]["lines"][4] = "Источник: " + source
    before = deepcopy(sample_data)
    result = dr.validate(sample_data, b"test")
    assert before == sample_data
    notes = dr._compare(result, dr.requested(ANSWER), dict(ANSWER, calc_task="По ГОСТ Р 11111-2021"))
    assert any("11111-2010" in s and "11111-2021" in s for s in notes)
    assert [r["coverage"] for r in result["rows"]] == mapping
    for r in result["rows"]:
        assert (r["height"], r["diameter"], r["flow"], r["speed"], r["density"], r["temperature"]) == (
            "4", "0,15", "0,21", "11,88", "1,23", "380,0")
        assert r["different"] == (None if r["coverage"] == "none" else True)
    expected = Decimal("8.72e-6")*200*30*(1+Decimal(600)/273)/Decimal("1.31")
    assert result["calc"]["computed"] == str(expected.quantize(Decimal("0.000001")))
    assert result["calc"]["matches"] and result["calc"]["computed"] == result["calc"]["flow"]


def test_printed_flow_conflicts_with_formula():
    data = sample()
    data["hits"][1]["lines"][-1] = FLOW[-1].replace("0.127717", "0.127718")
    result = dr.validate(data, b"test")
    assert result["calc"]["matches"] is False
    notes = dr._compare(result, dr.requested(ANSWER), ANSWER)
    assert any("расходится с результатом формулы" in note for note in notes)


@pytest.mark.parametrize("role", ["source", "flow"])
@pytest.mark.parametrize("extra", ["Источник: 5201, другая ДЭС", "источник : 5502", "Источник：5200", "Источник:"])
def test_competing_source_on_either_page(role, extra):
    rows = [(t,) for t in (SOURCE if role == "source" else FLOW)]
    rows.append(("Источник выбросов: условный",))
    dr._source_field(rows, role)
    with pytest.raises(ValueError):
        dr._source_field(rows+[(extra,)], role)


def test_different_plant_and_accounting_mark():
    result = dr.validate(sample(), b"test")
    result["rows"][0].update(sign="-", site="8")
    notes = dr._compare(result, dr.requested(ANSWER), ANSWER)
    assert result["rows"][0]["coverage"] == "none" and any("не учитывается" in n for n in notes)


@pytest.mark.parametrize("i,j,value", [
    (0, 0, "Дизель"), (0, 2, "Цех: 7"), (0, 4, "Источник: 5201-5200"), (0, 4, "Источник: 5200-5200"),
    (0, 6, "Название: насос"), (0, -1, SOURCE[-1].replace("кВт", "Вт")),
    (1, 2, FLOW[2].replace("200", "-200")), (1, 3, FLOW[3].replace("[м]", "[мм]")),
    (1, 4, FLOW[4].replace("[К]", "[°С]")), (1, 5, FLOW[5].replace("1.31", "1.29")),
    (1, 5, FLOW[5].replace("273", "273.15")), (1, 5, FLOW[5].replace("м3/с", "м/с")),
    (2, 2, "ВИД: 1, эксплуатация"), (2, 4, REPORT[4].replace("лето", "зима")),
    (3, 14, "Скорость"), (3, 16, "(м/с)"), (3, 23, "(кг/м)"), (3, 25, "Объем"),
    (4, 1, "x"), (4, 3, "АЗС"), (4, 5, "3"), (4, 7, "0,00"), (4, 8, "0,2 1"),
    (4, 9, "1.1.1"), (4, 10, "0"), (4, 11, "NaN"), (4, 13, "5200")])
def test_false_labels_and_units(i, j, value):
    data = sample()
    data["hits"][i]["lines"][j] = value
    with pytest.raises(ValueError):
        dr.validate(data, b"test")


@pytest.mark.parametrize("i,j", [(3, 8), (3, 15), (3, 19), (4, 2), (4, 6), (4, 7), (4, 8), (4, 19)])
def test_bad_column_position(i, j):
    data = sample()
    b = data["hits"][i]["boxes"][j]
    data["hits"][i]["boxes"][j] = [b[0]+15, b[1], b[2]+15, b[3]]
    with pytest.raises(ValueError):
        dr.validate(data, b"test")


@pytest.mark.parametrize("raw,field,value", [
    (b"other", "pages", 80), (b"test", "pages", 5), (b"test", "pages", True),
    (b"test", "title", None), (b"test", "hits", []), (b"test", "digest", "wrong")])
def test_invalid_response(raw, field, value):
    data = sample()
    data[field] = value
    with pytest.raises(ValueError):
        dr.validate(data, raw)


@pytest.mark.parametrize("raw,decoded", [("\x14\x0f\x15\x1c", "1,29"), ("\x0e", "+"), ("0,17", "0,17")])
def test_original_column_as_read_by_pdfium(raw, decoded):
    assert dr._cell(raw) == decoded
