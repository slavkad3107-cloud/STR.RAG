"""Проверки печатной таблицы и возобновления главы без вызова модели."""
import copy
import json

import pytest

import pmoos
from pmoos.pipeline import fee_review, section_gen, volume_tables as vt


FILE = "Учебный том 6.1.pdf"
CAP = ("Таблица 7.5.\nРасчет платы за негативное воздействие от размещения отходов "
       "на период реконструкции (I пусковой комплекс, ПК 2+00 — ПК 72 + 33,33).\n")
HEAD = ("№ п.п.\nНаименование отходов\nКласс опасности\nКоличество, т/период\n"
        "Ставка платы, руб./т на 2018 г.\nДоп. коэф-\nфициент 2022 г.\n"
        "Платежи за размещение, руб./период\n")
GROUP = "Период реконструкции. Отходы за исключением ТКО\n"
FIRST = "1\nБой кирпича\n5\n2\n100\n1,2\n240\n"
SECOND = "2\nЛом стекла\n5\n3\n100\n1,2\n360\n"
END = "ИТОГО за период реконструкции:\n600"
DOC = CAP + HEAD + GROUP + FIRST + "\f" + SECOND + END


def volumes(text=DOC, *, index=9):
    chunks = [dict(file=FILE, page_number=n, loc=f"стр. {n}", is_table=False, text=s)
              for n, s in zip((8, index), text.split("\f"))]
    return vt.collect("учебный", {"1": FILE}, chunks=chunks)


def table(text=DOC, **kw):
    return volumes(text, **kw).tables("fee", "1", vt.PER_C)[0]


def check_blocked(t):
    assert not t["ok"] and t["fee_parse_issue"]
    md = vt.fee_md(t, "10.2.1")
    assert "ПРОВЕРИТЬ" in md and "Графы не перенесены" in md
    assert "| 240 |" not in md and "Ставка платы, руб./т" not in md


@pytest.mark.parametrize("pk", [
    "II пусковой комплекс", "пусковой комплекс № 2", "Ⅱ ПК", "II-го пускового комплекса",
    "ПК2", "ПК-2", "ПК 2", "ПК II", "второй пусковой комплекс", "ПК 1–2", "ПК I и II",
    "I, II пусковые комплексы", "ПК 1, ПК 2", "1-я очередь, 2 пусковой комплекс",
])
def test_other_complex_or_ambiguous(pk):
    t = table(DOC.replace("I пусковой комплекс", pk))
    check_blocked(t)
    assert t["fee_review"]["checked"] == 0


@pytest.mark.parametrize("pk", ["ПК № 1", "ПК I", "первый пусковой комплекс", "I ПК, II этап"])
def test_chainages_and_stages_are_not_complexes(pk):
    t = table(DOC.replace("I пусковой комплекс", pk))
    assert t["ok"] and t["pages"] == [8, 9]


@pytest.mark.parametrize("old,new", [
    ("т/период", "м³/период"), ("т/период", "т/год"), ("руб./т", "руб./кг"),
    ("руб./период", "тыс. руб./период"), ("Класс опасности", "Номер отхода"),
    ("на 2018 г.", "2018/2022 гг."), ("2022 г.", "2022 г., %"),
])
def test_units_or_layout_changed(old, new):
    check_blocked(table(DOC.replace(old, new)))


@pytest.mark.parametrize("repeated", [
    HEAD, HEAD.upper(), HEAD.replace("№", "N"), HEAD.replace("руб./т", "руб. / т"),
    HEAD.replace("Платежи", "Плате-\nжи"), HEAD.replace("г.", "год"),
    HEAD.replace("коэф-\nфициент", "коэффициент").replace("\n", " ") + "\n",
])
def test_repeated_header_after_integer(repeated):
    t = table(DOC.replace("\f", "\f" + repeated))
    assert t["ok"] and t["fee_review"]["checked"] == 2
    assert t["fee_source"]["caption"].endswith("33,33).")


@pytest.mark.parametrize("old,new", [
    ("2018", "2019"), ("2022", "2023"), ("руб./т", "руб./кг"), ("т/период", "кг/год"),
])
def test_contradiction_on_next_page_one_line(old, new):
    repeated = HEAD.replace("коэф-\nфициент", "коэффициент").replace("\n", " ")
    check_blocked(table(DOC.replace("\f", "\f" + repeated.replace(old, new) + "\n")))


@pytest.mark.parametrize("extra", ["−", "+", "40", "Ставка платы руб./кг"])
def test_unexplained_cell(extra):
    check_blocked(table(DOC.replace("\f", "\f" + extra + "\n")))


def test_periods_and_missing_page():
    check_blocked(table(index=10))
    check_blocked(table(DOC.replace("за период реконструкции", "за период эксплуатации")))
    check_blocked(table(DOC + "\nПериод эксплуатации. Отходы за исключением ТКО"))
    check_blocked(table(DOC.replace("на период реконструкции", "на период эксплуатации")))
    check_blocked(table(DOC.replace("2\nЛом", "3\nЛом")))
    check_blocked(table(DOC + "\n" + END))


def test_short_word_head_requires_all_units():
    word = DOC.replace("Количество,", "Количество образующихся отходов,").replace("Доп. коэф-\nфициент", "Коэффициент")
    assert table(word)["ok"]
    check_blocked(table(word.replace("т/период", "м³/период")))


def test_tko_cannot_inherit_other_period_total():
    tko = "Период реконструкции. Твердые коммунальные отходы\n1\nМусор\n4\n0,1\n-\n-\n-\nИтого ТКО\n-\n"
    check_blocked(table(CAP + HEAD + tko + END))


def test_two_periods_have_separate_totals():
    text = DOC.replace("на период реконструкции", "на периоды реконструкции и эксплуатации")
    text += ("\nПериод эксплуатации. Отходы за исключением ТКО\n3\nБой кирпича\n5\n3\n200\n1,5\n900\n"
             "ИТОГО за период эксплуатации:\n900")
    v = volumes(text)
    for period, count in ((vt.PER_C, 2), (vt.PER_O, 1)):
        t = v.tables("fee", "1", period)[0]
        assert t["ok"] and t["fee_review"]["checked"] == count


def test_years_are_not_selected_automatically():
    t = table()
    assert t["ok"]
    md = vt.fee_md(t, "10.2.1")
    assert "2018 год" in md and "2022 год" in md and "требует проверки" in md
    no_years = table(DOC.replace(" на 2018 г.", "").replace(" 2022 г.", ""))
    assert no_years["ok"] and vt.fee_md(no_years, "10.2.1").count("год не указан") == 2
    unusual = table(DOC.replace("2018", "2999"))
    assert not unusual["ok"] and "2999" in unusual["status"]


@pytest.mark.parametrize("second", [("5", "110", "1,2", "396"), ("4", "100", "1,3", "390")])
def test_varying_rates_or_factors_point_at_second_row(second):
    klass, rate, factor, pay = second
    t = table(DOC.replace(SECOND, f"2\nЛом стекла\n{klass}\n3\n{rate}\n{factor}\n{pay}\n")
              .replace("600", str(240 + int(pay))))
    issue, = t["fee_review"]["issues"]
    assert not t["ok"] and (issue["kind"], issue["page"], issue["row"]) == ("variation", 9, "2")


@pytest.mark.parametrize("text", [
    "Таблица 5.5.\nПеречень отходов\nОбщий вес, т\nИТОГО за период реконструкции, т:\n600",
    DOC.replace("Ставка платы", "Размер платы").replace("руб./период", "тыс. руб./период"),
    DOC.replace("Ставка платы", "Размер платы").replace("I пусковой", "II пусковой"),
    DOC.replace("Ставка платы", "Размер платы").replace("600", "601"),
])
def test_no_fallback_amount_from_unknown_or_wrong_source(text):
    v = volumes(text)
    assert not v.fee_tot
    assert "итог тома не найден" in section_gen._fee_note(v, ["1"])


def saved(v, prior):
    t = v.tables("fee", "1", vt.PER_C)[0]
    meta = dict(kind="fee", file=FILE, pages=t["pages"], num="10.2.1", src_table="7.5", pk="1",
                period=vt.PER_C, ok=True, status=t["status"], fee_review=t["fee_review"])
    if not prior:
        meta["fee_source"] = t["fee_source"]
    return dict(vtables=[meta], text="Пояснение специалиста.\n\n" + vt.fee_md(t, meta["num"], source_details=not prior))


def test_old_text_migrates_once_and_conflicts_are_detected():
    v = volumes()
    old = saved(v, True)
    copy_old = copy.deepcopy(old)
    refreshed = fee_review.refresh_saved(old, v)
    assert old == copy_old and refreshed == saved(v, False)
    assert fee_review.refresh_saved(refreshed, v) == refreshed
    for changed in ("2018", "2022", "33,33"):
        assert not fee_review.refresh_saved(refreshed, volumes(DOC.replace(changed, "2024")))
    for item in (old, refreshed):
        duplicate = dict(item, text="По шапке таблицы 7.5 · ставка — 2011.\n" + item["text"])
        assert not fee_review.refresh_saved(duplicate, v)
    del refreshed["vtables"][0]["fee_source"]
    assert not fee_review.refresh_saved(refreshed, v)


@pytest.mark.parametrize("edited", [False, True])
def test_pause_from_130_keeps_unaffected_chapters(tmp_path, monkeypatch, edited):
    v = volumes()
    units = [dict(n="1", title="Введение"), dict(n="10.2", title="Плата за отходы")]
    args = ("OOS", "данные", units)
    opts = dict(indicators_t="", object_type="линейный", source_sig="версия тома")
    path = tmp_path / "section_gen_partial.json"
    monkeypatch.setattr(section_gen, "_partial_path", lambda project: path)
    monkeypatch.setattr(pmoos, "__version__", "0.130.0")
    previous = section_gen._partial_sig(*args, project="тест", **opts)
    chapter = dict(saved(v, True), n="10.2")
    if edited:
        chapter["text"] = chapter["text"].replace("| 240 |", "| 241 |")
    path.write_text(json.dumps(dict(sig=previous, units={"1": dict(n="1", text="Введение"), "10.2": chapter})),
                    encoding="utf-8")
    before = path.read_bytes()
    monkeypatch.setattr(pmoos, "__version__", "0.131.0")
    new = section_gen._partial_sig(*args, project="тест", **opts)
    result = section_gen._resume_units("тест", new, *args, volumes=v, **opts)
    assert result["1"]["text"] == "Введение"
    assert ("10.2" in result) != edited
    if not edited:
        assert result["10.2"] == dict(saved(v, False), n="10.2")
    assert path.read_bytes() == before
    assert [b.read_bytes() for b in tmp_path.glob("*.before-fees-*.json")] == [before]
