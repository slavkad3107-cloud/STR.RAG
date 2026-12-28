"""Проверки на искусственной форме, шифр, номера и смещение произвольны."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import uprza_reconcile as rc, uprza_emissions as ue

demo = runpy.run_path(str(Path(__file__).with_name("test_v0123_emissions.py")))
HEADER = demo["HEADER"].replace("Типы источников:", "При отсутствии отметок источник не учитывается.\nТипы источников:")
TITLE = ("\nУПРЗА\nПредприятие: 18, Дорога 5 этап\nГород: 10, Область\nРайон: 0, Без района\n"
         "Адрес предприятия:\nВИД: 2, Эксплуатация 2033\nВР: 3, Вариант\nРасчетные константы: 1\nРасчет: «")
WARM = "Расчет рассеивания с учетом застройки по МРР-2017» (лето)"
YEAR = "Упрощенный расчет среднегодовых концентраций по МРР-2017»"
SOURCE = demo["ROW"] + "\n" + rc._PARAMS + "\n"
NAME = "0703\nБенз/а/пирен\n"
END = "\n1\n0,00\n57,00\n0,50\n0,00\n0,00\n0,00"
SUB = NAME + "2,0000E-\n08\n5,6E-07" + END
ALT = SOURCE.replace("+", " ").replace("6123", "6111").replace("Дорога", "Подъезд")
SUB2 = NAME + "3,0000E-08\n8,6E-07" + END
SUMMARY = "\nВыбросы источников по веществам\nТипы источников:\n12 - Передвижной.\nВещество: " + NAME
SROW = "0\n0\n6123\n3\n3,0000E-08" + END
AROW = "0\n0\n6123\n3\n1\n0.000000030\n8,6E-07\n0,0000000"
TOTAL = "\nИтого:\n3,0000E-08\n8,6E-07\n0\nРасчет проводился по веществам"


def stamp(n):
    return f"ТЕСТ-3/ООС\nЛист\n{n+8}\nИзм\nКол.уч Лист № док.\nПодп.\nДата\n{n+8}\n.\n.\n.\n."


PAGES = {1: stamp(1)+TITLE+WARM, 2: "10\n"+HEADER+SOURCE.rstrip(), 3: SUB+"\n"+ALT+SUB2,
         4: stamp(4)+SUMMARY+rc._SUMMER, 5: stamp(5)+"\n"+SROW+TOTAL,
         11: stamp(11)+TITLE+YEAR, 12: stamp(12)+SUMMARY+rc._TOTAL+"\n"+AROW+TOTAL}


def units(pages):
    return [(n, v, False, f"стр. {n}") for n, v in pages.items()]


def check(**changes):
    return rc.check_document(units({**PAGES, **{int(n): t for n, t in changes.items()}}))


def test_addresses_across_sheets_and_other_source():
    result = check()
    assert result["checked"] == 1 and not result["reasons"]
    r, = result["issues"]
    assert r["period"] == "2033"
    assert (r["source_page"], r["parameter_page"], r["summer_page"], r["annual_page"]) == (2, 3, 5, 12)
    assert (r["rate"], r["annual_rate"], r["annual_mass"]) == ("2,0000E-08", "0.000000030", "8,6E-07")
    assert r["other_source"] == "6111"
    assert result["excluded"][0]["sign"] == ""
    notices = "\n".join(rc.notices({"Пример.pdf": result}))
    for token in ("№6123", "№6111", "0703", "PDF 2", "PDF 3", "PDF 5", "PDF 12", "8,6E-07"):
        assert token in notices
    assert rc.conflicts({"Пример.pdf": result})[0]["document"] == "Пример.pdf"


@pytest.mark.parametrize("sign", ["%", "+"])
@pytest.mark.parametrize("number", ["3.0000E-08", "0,0000000300000", "3,00E-\n08"])
def test_same_value(sign, number):
    r = check(**{"2": PAGES[2].replace("+ ", sign+" "),
                 "3": PAGES[3].replace("2,0000E-\n08\n5,6E-07", number+"\n8,6E-07")})
    assert r["checked"] == 1 and not r["issues"] and not r["reasons"]
    assert r["compared"][0]["sign"] == sign


@pytest.mark.parametrize("page,old,new", [
    (1, "ВИД:", "См. ВИД:"), (1, "2033", "2032"), (1, "2, Эксплуатация", "3, Эксплуатация"),
    (1, "5 этап", "4 этап"), (11, "Город: 10", "Город: 11"), (1, "ВР: 3", "ВР: 1"),
    (11, "Район: 0", "Район: 1"), (1, "рассеивания", "рассеивания зимой"), (11, YEAR, WARM),
    (2, "10\nПараметры", "30\nПараметры"), (2, "ГВС", "-----"), (2, "не учитывается", "есть"),
    (2, "+ \n", "* \n"), (2, "5 \n0,00", "5"), (2, "Код в-ва", "Дата"), (3, "08\n5,6", "5,6"),
    (3, "E-\n08", "E-\n"), (3, "E-\n08", "E-\n0808"), (3, "5,6E-07\n", ""),
    (4, "Бенз/а/пирен", "Кислород"), (4, "0703", "0704"), (4, "Выброс (г/с)", "Макс. м/с"),
    (5, SROW, SROW+"\n"+SROW), (5, "6123", "6124"), (5, SROW, SROW[:-5]),
    (5, "Итого:", "Итоги"), (5, "6123\n3", "6123\n1"), (11, "ТЕСТ-3", "ТЕСТ-4"),
    (12, "0,0000000\n", ""), (12, "Макс.", "Мин."), (12, "т/г", "т/с"), (12, "6123", "6111"),
    (12, "8,6E-07", "-8,6E-07"), (12, "8,6E-07", "0"), (12, "0\n0\n6123", "1\n0\n6123"),
    (12, AROW, AROW+"\n"+AROW), (12, "0.000000030\n", ""), (12, "0.000000030", "3,0 E -8"),
])
def test_bad_structure_or_ambiguous_link(page, old, new):
    assert old in PAGES[page]
    r = check(**{str(page): PAGES[page].replace(old, new)})
    assert r["reasons"] and r["checked"] == 0 and not r["issues"]


@pytest.mark.parametrize("n", list(PAGES))
def test_lost_or_duplicate_page(n):
    rows = units(PAGES)
    for partial in ([r for r in rows if r[0] != n], rows + units({n: PAGES[n]})):
        r = rc.check_document(partial)
        assert not r["checked"] and r["reasons"]


@pytest.mark.parametrize("n", [1, 4, 5, 11, 12])
def test_pages_from_different_year_same_stamp(n):
    r = check(**{str(n): PAGES[n].replace(stamp(n), stamp(n+40))})
    assert not r["checked"] and r["reasons"]


def test_both_titles_missing():
    r = rc.check_document([x for x in units(PAGES) if x[0] not in (1, 11)])
    assert r["reasons"] and not r["checked"]
    assert all(any(f"PDF {n}" in s for s in r["reasons"]) for n in (2, 4, 12))


def test_sign_alone_on_preceding_page():
    a, b = PAGES[2].split("6123")
    result = check(**{"2": a.rstrip(), "3": "6123"+b+"\n"+PAGES[3]})
    assert result["reasons"] and not result["checked"]


@pytest.mark.parametrize("sign", ["-", " "])
def test_exclusion_and_reverse_check(sign):
    result = check(**{"2": PAGES[2].replace("+ \n", sign+" \n")})
    assert not result["checked"] and "отметку" in result["reasons"][0]
    assert len(result["excluded"]) == 1


def test_no_other_source_on_tie_or_conflicting_reports():
    tied = check(**{"3": PAGES[3]+"\n"+ALT.replace("6111", "6112")+SUB2})
    conflict = check(**{"5": PAGES[5].replace("3,0000E-08", "6,0000E-08")})
    for r in (tied, conflict):
        assert len(r["issues"]) == 1 and r["issues"][0]["other_source"] is None


def test_missing_document_and_mixed_revisions():
    chunks = [dict(file="ООС.pdf", text=t, page_number=n, loc=loc, doc_sha=str(n))
              for n, t, _, loc in units(PAGES)]
    before = deepcopy(chunks)
    info = ue.collect_from_chunks(chunks, ["ООС.pdf", "Ещё.pdf"])[1]
    result = info["reconciliation"]
    assert "редакции" in result["ООС.pdf"]["reasons"][0]
    assert "нет фрагментов" in result["Ещё.pdf"]["reasons"][0]
    assert before == chunks



def test_years_are_independent_even_when_numbers_and_source_match():
    second = {}
    for n, text in PAGES.items():
        text = text.replace(stamp(n), stamp(n+41)).replace("2033", "2053")
        if n == 2:
            text = text.replace("10\nПараметры", "51\nПараметры")
        if n == 3:
            text = text.replace("2,0000E-\n08\n5,6E-07", "3,0E-08\n8,6E-07")
        second[n+41] = text
    pages = {**PAGES, **second}
    report = rc.check_document(units(pages))
    assert report["checked"] == 2 and not report["reasons"]
    assert [r["period"] for r in report["issues"]] == ["2033"]
    for n in (2, 3, 4, 5, 12):
        pages[n] = second[n+41]
    report = rc.check_document(units(pages))
    assert report["checked"] == 1 and report["reasons"]
    assert report["compared"][0]["period"] == "2053"


def test_title_year_repeated_twice_is_ambiguous():
    r = rc.check_document(units(PAGES) + units({22: PAGES[1].replace(stamp(1), stamp(22))}))
    assert r["reasons"] and not r["checked"]


@pytest.mark.parametrize("old,new,issue", [
    ("0,0000000", "7,20000", False), ("0.000000030", "0.000000012", True),
    ("8,6E-07", "4,6E-07", True)])
def test_average_column_is_not_the_maximum_or_annual_mass(old, new, issue):
    r = check(**{"3": PAGES[3].replace("2,0000E-\n08\n5,6E-07", "3,0E-08\n8,6E-07"),
                 "12": PAGES[12].replace(old, new)})
    assert r["checked"] == 1 and bool(r["issues"]) == issue


def test_summer_only_difference_and_no_false_suggestion():
    r = check(**{"3": PAGES[3].replace("2,0000E-\n08\n5,6E-07", "3,0E-08\n8,6E-07"),
                 "5": PAGES[5].replace("3,0000E-08", "5,0000E-08")})
    assert r["checked"] == 1 and r["issues"][0]["other_source"] is None
