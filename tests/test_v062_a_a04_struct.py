# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки), A-04: «где править» сверяется с самим томом.

На Опочке адрес правки сверялся только с адресом замечания: №71 «Том 6.1, Том 6.2, Том 6.3, п. 2.1.4, Таблица 2.3»
(дословно пример из подсказки ИИ; таблицы 2.3 нет ни в одном томе), №70 — таблицы 4.2 нет, №6 — п. 4.1.1 нет,
№11 «п. 3.3.1, Таблица 3.8 (стр. 29)» — таблица 3.8 в п. 3.3.2 на стр. 35, №36 — «было» вне п. 7.4.1. Теперь указатель
адресов тома (оглавление, заголовки, подписи таблиц, приложения) и причина «адрес правки не сходится с томом» во всех
документах; страница цитаты — «(«было»: стр. N)»; образец адреса в подсказке ИИ — не адрес."""
import pytest

F61 = "Раздел ПД №6_ООС_том 6.1.pdf"
LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "

TOC = "\n".join([
    "СОДЕРЖАНИЕ",
    "1. ОБЩИЕ СВЕДЕНИЯ ОБ ОБЪЕКТЕ ПРОЕКТИРОВАНИЯ ..................................... 3",
    "2. ОХРАНА ЗЕМЕЛЬНЫХ РЕСУРСОВ ..................................................... 4",
    "2.1. Характеристика земель района .............................................. 4",
    "2.1.4. Характер землепользования района .......................................... 4",
    "3. ВОЗДЕЙСТВИЕ НА АТМОСФЕРНЫЙ ВОЗДУХ ............................................ 5",
    "3.3. Воздействие на атмосферный воздух ........................................... 5",
    "3.3.1. Воздействие в период реконструкции ........................................ 5",
    "3.3.2. Воздействие в период эксплуатации ......................................... 6",
    "4. ВОДНЫЕ ОБЪЕКТЫ ............................................................... 7",
    "4.1. Водопотребление и водоотведение на период реконструкции ...................... 7",
    "4.4. Мероприятия по охране водных объектов ....................................... 7",
])
PAGES = {
    2: TOC,
    3: "1. ОБЩИЕ СВЕДЕНИЯ ОБ ОБЪЕКТЕ ПРОЕКТИРОВАНИЯ\n" + LONG,
    4: "2. ОХРАНА ЗЕМЕЛЬНЫХ РЕСУРСОВ\n2.1. Характеристика земель района\n" + LONG +
       "\n2.1.4. Характер землепользования района\nТаблица 2.1. Категории земель\n" + LONG,
    5: "3. ВОЗДЕЙСТВИЕ НА АТМОСФЕРНЫЙ ВОЗДУХ\n3.3. Воздействие на атмосферный воздух\n3.3.1. Воздействие в период "
       "реконструкции\nРасчет рассеивания загрязняющих веществ проводился на высоте 2 м по программе УПРЗА Эколог.\n" + LONG,
    6: "3.3.2. Воздействие в период эксплуатации\nТаблица 3.8. Описание расчетной точки\n" + LONG,
    7: "4. ВОДНЫЕ ОБЪЕКТЫ\n4.1. Водопотребление и водоотведение на период реконструкции\n" + LONG +
       "\n4.4. Мероприятия по охране водных объектов\nПредусмотрены следующие мероприятия:\n"
       "1. Все работы согласовать с управлением Росрыболовства;\n2. Работы должны выполняться в строгом соответствии "
       "с Проектом;\n3. Соблюдать запрет на работы в период нереста.\n" + LONG,
    9: "Приложение 4.2. Параметры источников выбросов\n" + LONG,
}


@pytest.fixture
def vol(monkeypatch):
    from pmoos.pipeline import volumes as V
    pages = {(F61, p): [t] for p, t in PAGES.items()}
    rec = {"pages": pages, "key": "", "tokens": "", "text": ""}
    monkeypatch.setattr(V, "_project_corpus", lambda project: rec if project == "СИНТ" else {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.1": F61})
    monkeypatch.setattr(V, "volume_appendix_ranges", lambda project: {"6.1": {"4.2": (9, 9)}})
    return rec


def _a(loc, **kw):
    a = {"number": "1", "status": "accepted", "target_volumes": ["6.1"], "remark": "Уточнить. Том 6.1, п.3.3.",
         "edit_location": loc, "edit_was": "", "edit_shall": "Новый текст."}
    a.update(kw)
    return a


def test_a04_index_of_volume(vol):
    from pmoos.pipeline import volumes as V
    idx = V.volume_address_index("СИНТ")["6.1"]
    assert idx["ok"]
    assert idx["items"]["3.3.1"] == (5, 6) and idx["items"]["4.4"] == (7, 7)   # тело тома — до приложений (стр. 9)
    assert idx["tables"]["3.8"] == [6] and "2.3" not in idx["table_nums"]
    assert "2" in idx["item_nums"] and idx["items"]["2"][0] == 4      # «2. Работы…» — не глава 2 (оглавление)
    assert "4.2" in idx["app_nums"]


def test_a04_missing_items_tables_and_prompt_example(vol):
    from pmoos.pipeline import volumes as V
    st = V.location_struct_check("СИНТ", _a("Том 6.1, п. 2.1.4, Таблица 2.3"))
    assert "в томе 6.1 нет таблицы 2.3" in st["6.1"] and V.LOC_EXAMPLE_NOTE in st["6.1"]
    st = V.location_struct_check("СИНТ", _a("Том 6.1, п. 4.1.1 (стр. 7)"))
    assert st["6.1"].endswith("в томе 6.1 нет п. 4.1.1 (есть п. 4.1)")
    # номер из самого замечания — с пометкой «так в замечании»
    st = V.location_struct_check("СИНТ", _a("Том 6.1, п. 6.5.1", remark="Обосновать. Том 6.1, п.6.5.1."))
    assert "нет п. 6.5.1 (так в замечании)" in st["6.1"]
    # всё на месте — причины нет; адрес эксперта не сверяется
    assert V.location_struct_check("СИНТ", _a("Том 6.1, п. 3.3.2, Таблица 3.8")) == {}
    assert V.location_struct_check("СИНТ", _a("Том 6.1, п. 2.1.4, Таблица 2.3", expert_fields=["edit_location"])) == {}
    # нет кэша страниц — сверять нечем
    assert V.location_struct_check("НЕТ", _a("Том 6.1, п. 2.1.4, Таблица 2.3")) == {}


def test_a04_table_and_was_outside_named_item(vol):
    from pmoos.pipeline import volumes as V
    st = V.location_struct_check("СИНТ", _a("Том 6.1, п. 3.3.1, Таблица 3.8 («было»: стр. 5)"))
    assert "таблица 3.8 в томе 6.1 стоит на стр. 6 — это не п. 3.3.1 (стр. 5–6)" not in st.get("6.1", "")   # п. 3.3.1 до стр. 6
    st = V.location_struct_check("СИНТ", _a("Том 6.1, п. 4.1, Таблица 3.8"))
    assert "таблица 3.8 в томе 6.1 стоит на стр. 6 — это не п. 4.1 (стр. 7–7)" in st["6.1"]
    was = "Расчет рассеивания загрязняющих веществ проводился на высоте 2 м по программе УПРЗА Эколог."
    st = V.location_struct_check("СИНТ", _a("Том 6.1, п. 4.4 (стр. 5)", edit_was=was))
    assert "цитата «было» в томе 6.1 стоит на стр. 5 — это не п. 4.4" in st["6.1"]
    assert V.location_struct_check("СИНТ", _a("Том 6.1, п. 3.3.1 (стр. 5)", edit_was=was)) == {}


def test_a04_chain_of_volumes_and_per_volume_text(vol):
    from pmoos.pipeline import volumes as V
    a = _a("Том 6.1, 6.2, п. 2.1.4, Таблица 2.3", target_volumes=["6.1", "6.2"])
    st = V.location_struct_check("СИНТ", a)
    assert set(st) == {"6.1"}                                          # для 6.2 указателя нет — не сверяется
    a["location_struct"] = st
    assert V.location_struct_text(a, "6.1") == st["6.1"] and V.location_struct_text(a, "6.2") == ""
    assert V.location_struct_text({}, "6.1") == ""                     # ответ прежней версии


def test_a04_new_page_bracket_parses_like_old():
    """«(«было»: стр. N)» разбирается так же, как прежнее «(стр. N)»: проверка адреса замечания и страница места."""
    from pmoos.pipeline import volumes as V
    rng = {"6.1": {"4.2": (195, 246)}}
    for loc in ("Том 6.1, Приложение 4.2 (стр. 29)", "Том 6.1, Приложение 4.2 («было»: стр. 29)"):
        a = {"remark": "Том 6.1, приложение 4.2.", "edit_location": loc, "target_volumes": ["6.1"]}
        assert "вне приложения 4.2" in V.location_check(a, rng), loc
        assert V._FILL_PAGE_RX.search(loc).group(1) == "29"
    from pmoos.pipeline.block1_answers import was_page_note, _LOC_TEMPLATE_RX
    assert was_page_note("Том 6.1, п. 3.3.1", {"loc": "стр. 29"}) == "(«было»: стр. 29)"
    assert _LOC_TEMPLATE_RX.search("Том <номер>, п. <номер>, Таблица <номер>")
    assert not _LOC_TEMPLATE_RX.search("Том 6.1, п. 2.1.4")


def test_a04_pdf_location_ignores_bylo_quote():
    """«было» в кавычках скобки страницы — не название места для выноски PDF."""
    from pmoos.output import pdf_patch as PP

    class _Doc:
        page_count = 3
    lines = [[("Было установлено, что работы выполняются", (1, 1, 2, 2))], [("Прочий текст тома", (1, 1, 2, 2))],
             [("Ещё текст", (5, 5, 6, 6))]]
    got = PP.find_location(_Doc(), "Том 6.1 («было»: стр. 3)", lines)
    assert got[0] == 2 and got[2] == "стр. 3"


def _doc(pars):
    from docx import Document
    d = Document()
    for t in pars:
        d.add_paragraph(t)
    return d


def test_a04_plan_reason_everywhere_and_no_auto_replace(monkeypatch):
    """Причина — в строке плана (перечень, ручной файл, PDF, ТАБЛИЦА берут hint); автозамена с ней не идёт."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    was = "Климатические характеристики района приняты по данным справки Псковского ЦГМС от 2019 года."
    shall = "Климатические характеристики района приняты по данным справки Псковского ЦГМС от 2024 года."
    pars = ["3.1. Климатические характеристики района"] + [LONG] * 3 + [was] + [LONG] * 3
    base = {"number": "8", "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [],
            "remark": "Уточнить климатические характеристики по справке ЦГМС. Том 6.1, п.3.1.",
            "edit_location": "Том 6.1, п. 3.1", "target_volumes": ["6.1"], "unsupported_entities_shall": []}
    plan, _ix = DW.plan_corrections(_doc(pars), [dict(base)], "6.1")
    assert plan[0]["mode"] == "replace"                               # без причины — как раньше
    why = "адрес правки не сходится с томом: в томе 6.1 нет таблицы 2.3"
    plan, _ix = DW.plan_corrections(_doc(pars), [dict(base, location_struct={"6.1": why})], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0]["hint"].startswith(why)
    assert "в том автоматически не вносится" in plan[0]["hint"]
    # другой том — своей причины нет
    plan, _ix = DW.plan_corrections(_doc(pars), [dict(base, location_struct={"6.2": why})], "6.1")
    assert plan[0]["mode"] == "replace"


def test_a04_answers_table_flag_and_line():
    from pmoos.output import answers_table as AT
    why = "адрес правки не сходится с томом: в томе 6.1 нет таблицы 2.3"
    a = {"number": "71", "status": "accepted", "edit_location": "Том 6.1, п. 2.1.4, Таблица 2.3",
         "edit_shall": "Текст.", "target_volumes": ["6.1"], "location_struct": {"6.1": why}}
    assert "адрес правки не сходится с томом" in AT.review_flags(a)
    assert f"⚠ АДРЕС: {why}" in AT._edit_block(a)
    b = dict(a)
    b.pop("location_struct")
    assert "адрес правки не сходится с томом" not in AT.review_flags(b) and "⚠ АДРЕС" not in AT._edit_block(b)
