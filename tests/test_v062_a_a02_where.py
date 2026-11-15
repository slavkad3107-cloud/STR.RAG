# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки), A-02: «Куда» строки тома.

№73 на Опочке (ответ «Том 6.1, 6.2, 6.3, п. 4.4 (стр. 70)», «было» начинается с пункта перечня «2. Работы должны
выполняться…»): в томах 6.2 и 6.3 строка получала «Том 6.2, п. 2 — место найдено в этом томе по цитате «было» (в ответе
указан том 6.1: …)» — и пункт неверный (п. 2 вместо п. 4.4), и про том неправда (ответ называет все три тома)."""

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "


def _doc(pars):
    from docx import Document
    d = Document()
    for t in pars:
        d.add_paragraph(t)
    return d


def test_a02_volume_chain_is_not_another_volume():
    """Перечень томов в «где править» — это и есть тома ответа: ни «в ответе указан том 6.1», ни «Том 6.2 (в ответе…)»."""
    from pmoos.output import docx_writer as DW
    for loc in ("Том 6.1, 6.2, 6.3, п. 4.4 (стр. 70)", "Тома 6.1–6.3, п. 2.1.4", "Тома 6.1 и 6.2, п. 5.1",
                "в томах 6.1, 6.2 п. 4.4", "для томов 6.1 и 6.2, п. 3.1"):
        w = DW.where_for_volume({"location": loc, "vol": "6.2", "mode": "manual", "vol_section": "п. 4.4"})
        assert "в ответе указан том" not in w, (loc, w)
        assert not w.startswith("Том 6.2 (в ответе"), (loc, w)
        assert DW.loc_for_volume(loc, "6.2") == loc, loc
    # том действительно не назван — прежнее поведение
    w = DW.where_for_volume({"location": "Том 6.1, п. 6.6, п. 6.7", "vol": "6.2", "mode": "manual", "vol_section": "п. 6.7"})
    assert w.startswith("Том 6.2, п. 6.7 — место найдено в этом томе") and "в ответе указан том 6.1" in w
    assert DW.loc_for_volume("Том 6.1, п. 6.6", "6.2") == "Том 6.2 (в ответе: Том 6.1, п. 6.6)"


def test_a02_per_volume_parts_and_common_tail_kept():
    """Прежние случаи не ломаются: части через «;» — своя часть тома; «Том 6.1, Том 6.2, Том 6.3, <общий хвост>» (№71)
    остаётся целым для каждого тома."""
    from pmoos.output import docx_writer as DW
    loc = "Том 6.1, п. 2.1.4; Том 6.2, п. 2.1.4; Том 6.3, п. 2.1.4 (стр. 20)"
    assert DW.loc_for_volume(loc, "6.1") == "Том 6.1, п. 2.1.4"
    assert DW.loc_for_volume(loc, "6.3") == "Том 6.3, п. 2.1.4 (стр. 20)"
    loc71 = "Том 6.1, Том 6.2, Том 6.3, п. 2.1.4, Таблица 2.3"
    for tok in ("6.1", "6.2", "6.3"):
        assert DW.loc_for_volume(loc71, tok) == loc71
    assert DW._volume_tokens("в томах 6.1, 6.2 и 6.3") == {"6.1", "6.2", "6.3"}
    assert DW._volume_tokens("томов 6.1–6.3") == {"6.1", "6.2", "6.3"}
    assert DW._volume_tokens("Том 6.1, п. 3.3.2, 6.5.1, Таблица 3.1") == {"6.1"}


def _doc_list_in_section():
    pars = ["4.3. Воздействие проектируемого объекта на состояние поверхностных вод", LONG, LONG, LONG,
            "4.4. Мероприятия, технические решения и сооружения, обеспечивающие охрану водных объектов", LONG, LONG,
            "В целях охраны водных биологических ресурсов предусмотрены следующие мероприятия по согласованию работ:",
            "1. Все работы и сроки их выполнения должны быть согласованы с территориальным управлением Росрыболовства;",
            "2. Работы должны выполняться в строгом соответствии с Проектом, с соблюдением запланированных сроков;",
            "3. Для охраны запасов весенненерестующих рыб следует соблюдать запрет на проведение работ в водоохранной зоне;",
            "4. При выполнении работ необходимо проведение мероприятий, предотвращающих загрязнение водного объекта;",
            LONG, LONG,
            "5. ВОЗДЕЙСТВИЕ ОБРАЗУЮЩИХСЯ НА ОБЪЕКТЕ ОТХОДОВ НА ОКРУЖАЮЩУЮ СРЕДУ", LONG, LONG, LONG]
    return _doc(pars)


def test_a02_list_item_is_not_a_section():
    """Строка перечня «2. Работы должны выполняться…» — не заголовок раздела: пункт тома — «п. 4.4»."""
    from pmoos.output import docx_writer as DW
    ix = DW._Index(_doc_list_in_section())
    i = next(k for k, t in enumerate(ix.text) if t.startswith("2. Работы должны"))
    assert DW._section_of(ix, i) == "п. 4.4"
    i3 = next(k for k, t in enumerate(ix.text) if t.startswith("3. Для охраны"))
    assert DW._section_of(ix, i3) == "п. 4.4"
    # заголовок главы ЗАГЛАВНЫМИ с одноуровневым номером остаётся заголовком
    i5 = next(k for k, t in enumerate(ix.text) if t.startswith("5. ВОЗДЕЙСТВИЕ"))
    assert DW._section_of(ix, i5 + 1) == "п. 5"
    # составной номер — как раньше
    i43 = next(k for k, t in enumerate(ix.text) if t.startswith("4.3."))
    assert DW._section_of(ix, i43 + 1) == "п. 4.3"


def test_a02_single_numbered_heading_without_neighbours_stays():
    """Одноуровневый заголовок не ЗАГЛАВНЫМИ без соседних «N±1.» рядом — по-прежнему раздел."""
    from pmoos.output import docx_writer as DW
    pars = ["1. Общие сведения об объекте проектирования"] + [LONG] * 20 + \
           ["2. Характеристика района размещения объекта"] + [LONG] * 20
    ix = DW._Index(_doc(pars))
    i = next(k for k, t in enumerate(ix.text) if t.startswith("2. Характеристика"))
    assert DW._section_of(ix, i + 3) == "п. 2"
