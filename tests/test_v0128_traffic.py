"""Два искусственных приложения с полными расчётами и сводками."""
from pathlib import Path
import runpy

import pytest

from pmoos.output import uprza_traffic as tr

f = runpy.run_path(str(Path(__file__).with_name("test_v0125_reconcile.py")))
stamp, units = f["stamp"], f["units"]
COVER = ("«Реконструкция автомобильной дороги Лес – Луг – Ручей»\n"
         "ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ\nIII пусковой комплекс\nТЕСТ-3/ООС\nТом 7.3")
CALC = """Расчёт выбросов транспортного потока
Расчет произведен c помощью «Методики определения выбросов автотранспорта для проведения сводных расчетов загрязнения атмосферы городов». Санкт-Петербург, 2010 г.
Источник выбросов 6123
Город: Пример 2033
3 Магистраль: 3.2
III пусковой комплекс реконструкции автодороги Лес-Луг
3.2.1 Данные о перегоне Координаты X Y Z (ср. ширина) (начало)
0
0
3
(конец)
1
1
Длина участка, м
345
Данные о транспортном потоке (левое и правое направление) Тип автомашин,
шт/20мин (Gk)
Правое напр. Левое напр. Скорость, км/ч Коэф. влияния скорости (rv)
""" + "".join(car + "\n2\n4\n20\n1\n" for car in tr._CARS) + (
    "Данные о выбросах на участке Название вещества Код Выброс, г/с Выброс, т/г\n")
APP3 = "Приложение 3.2. Расчет максимально-разовых и валовых выбросов загрязняющих веществ в атмосферу на период эксплуатации."
APP4 = "Приложение 4.3. Расчет рассеивания загрязняющих веществ в атмосфере на период эксплуатации объекта."
ORG = "Реконструкция дороги Лес-Луг 3 этап"


def demo():
    pages = {1: COVER, 2: COVER, 3: stamp(3)+"\n"+APP3, 7: "УПРЗА ВИД: повреждено", 8: stamp(8)+"\n"+APP4}
    for idx, (year, base) in enumerate([(2033, 10), (2053, 30)]):
        title = f["TITLE"].replace("Дорога 5 этап", ORG).replace("2033", str(year)).replace(
            "2, Эксплуатация", f"{2+idx}, Эксплуатация")
        pages[base] = stamp(base)+title+f["WARM"]
        pages[base+5] = stamp(base+5)+title+f["YEAR"]
        head = f["SUMMARY"].split("Вещество:")[0]
        warm, annual = stamp(base+2)+head, stamp(base+6)+head
        params = f["HEADER"]+f["SOURCE"].replace("Дорога", "Автодорога")
        calc = stamp(4+idx)+"\n"+CALC
        if idx:
            calc = calc.replace("III пусковой", "I пусковой")
        for i, (name, aliases) in enumerate(tr._LABELS.items()):
            num = str(5000+i)
            rate = f"{i+1},0E-0{8+idx}"
            mass = f"0,0{1+idx}"
            label = num+"\n"+aliases[-1]+"\n"
            calc += name+"\n"+("7777" if name == "Метан" else num)+"\n"+rate.replace("E-", "E-\n")+"\n"+mass+"\n"
            params += label+rate+"\n"+mass+f["END"]+"\n"
            row = "Вещество: "+label
            total = "\nИтого:\n"+rate+"\n"+mass+"\n0\n"
            warm += row+tr.rc._SUMMER+"\n0\n0\n6123\n3\n"+rate+f["END"]+total
            annual += row+tr.rc._TOTAL+"\n0\n0\n6123\n3\n1\n"+rate+"\n"+mass+"\n0,0000"+total
        pages[base+1] = params
        pages[base+2] = warm+"Расчет проводился по веществам"
        pages[base+6] = annual+"Расчет проводился по веществам"
        pages[4+idx] = calc
    return pages


def test_separate_printed_year_code_and_package():
    result = tr.check_document(units(demo()))
    assert result["checked"] == 20, result
    assert len(result["issues"]) == 2
    first, second = tr.groups({"Том 7.3.pdf": result})
    assert first["flow"] == [["2", "4"]]*8 and first["matches"] == 10
    assert second["period"] == "2053" and second["year"] == "2033"
    assert second["pk"] == "I" and second["book_pk"] == "III"
    assert second["alternatives"] == {"2033": 0} and second["same_codes"] == 9
    assert second["company"] == ORG and second["rows"][0]["rate"] == "1,0E-09"
    assert second["rows"][0]["annual_page"] == 36
    task = "\n".join(tr.notices({"Пример": result}))
    for token in ("Год в подписи 2033", "7777", "5005", "PDF 32", "PDF 36", "18", "I ПК", "III ПК", ORG):
        assert token in task


@pytest.mark.parametrize("old,new", [
    ("Лес-Луг 3 этап", "Море-Парк 3 этап"), ("3 этап", "2 этап"),
    ("автодороги Лес-Луг", "автодороги Море-Парк"), ("Лес – Луг", "Лес – Луга"),
    ("т/г\nОксид", "г/ч\nОксид"), ("Автодорога", "Площадка"),
    ("6123", "6144"), ("Вещество: 5003", "Вещество: 5001"),
    ("8,0E-\n08", "8,0E-\n09"), ("7777", "5003"), ("(конец)", ""),
    ("Правое напр.", "Левое напр."), ("не учитывается.", "нечитаемо"),
    ("шт/20мин", "шт/час"), ("Город: Пример 2033", "Город: Пример 20XX"),
    ("3, Эксплуатация", "2, Эксплуатация"), ("1,0E-09", "1,0E-08"),
    ("Приложение 3.2.", "Приложение 2.3."), ("Взвешенные вещества", "Вода"),
])
def test_mixed_or_unknown_form(old, new):
    pages = demo()
    if old == "6123":
        # Другой источник только на листах расчёта.
        old, new = "Источник выбросов "+old, "Источник выбросов "+new
    changed = {n: t.replace(old, new) for n, t in pages.items()}
    assert changed != pages
    result = tr.check_document(units(changed))
    assert not result["checked"] and result["reasons"] and not result["compared"]
    assert "Сверка не выполнена." in "\n".join(tr.notices({"Том": result}))


@pytest.mark.parametrize("n", sorted(set(demo())-{7}))
def test_missing_or_repeated(n):
    rows = units(demo())
    for bad in ([r for r in rows if r[0] != n], rows+units({n: demo()[n]})):
        r = tr.check_document(bad)
        assert not r["checked"] and r["reasons"]


def test_repeated_values_cannot_select_period():
    same = {p: text.replace("E-09", "E-08").replace("E-\n09", "E-\n08").replace("0,02", "0,01")
            for p, text in demo().items()}
    result = tr.check_document(units(same))
    assert not result["compared"] and "10/10" in result["reasons"][0]


def test_empty_index():
    assert "не выполнена" in tr.notices({})[0] and not tr.groups(None)
