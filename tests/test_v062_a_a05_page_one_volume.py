# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки), A-05: страница одного тома в адресе на несколько томов.

№73 на Опочке: «Том 6.1, 6.2, 6.3, п. 4.4 (стр. 70)» — стр. 70 верна только для тома 6.1 (в томе 6.2 место на стр. 67,
в 6.3 — на стр. 68), а «(стр. 70)» повторялась в строках томов 6.2 и 6.3. Теперь — «(«было»: том 6.1, стр. 70)», и в
строках других томов скобка не показывается."""

F61 = "Раздел ПД №6_ООС_том 6.1.pdf"


def test_a05_note_names_volume_only_for_multi_volume_address():
    from pmoos.pipeline.block1_answers import was_page_note
    src = {"file": F61, "loc": "стр. 70"}
    assert was_page_note("Том 6.1, 6.2, 6.3, п. 4.4", src) == "(«было»: том 6.1, стр. 70)"
    assert was_page_note("Том 6.1, п. 2.1.4; Том 6.2, п. 2.1.4", src) == "(«было»: том 6.1, стр. 70)"
    assert was_page_note("Том 6.1, п. 4.4", src) == "(«было»: стр. 70)"


def test_a05_bracket_only_in_own_volume_row():
    from pmoos.output import docx_writer as DW
    loc = "Том 6.1, 6.2, 6.3, п. 4.4 («было»: том 6.1, стр. 70)"
    assert DW.loc_for_volume(loc, "6.1") == loc
    assert DW.loc_for_volume(loc, "6.2") == "Том 6.1, 6.2, 6.3, п. 4.4"
    assert DW.where_for_volume({"location": loc, "vol": "6.3", "mode": "manual", "vol_section": "п. 4.4"}) == \
        "Том 6.1, 6.2, 6.3, п. 4.4"
    loc1 = "Том 6.1, п. 2.1.4; Том 6.2, п. 2.1.4; Том 6.3, п. 2.1.4 («было»: том 6.3, стр. 20)"
    assert DW.loc_for_volume(loc1, "6.1") == "Том 6.1, п. 2.1.4"
    assert DW.loc_for_volume(loc1, "6.3") == "Том 6.3, п. 2.1.4 («было»: том 6.3, стр. 20)"
    # том не назван вовсе — как раньше
    assert DW.loc_for_volume("Том 6.1, п. 6.6 («было»: том 6.1, стр. 101)", "6.2").startswith("Том 6.2 (в ответе:")


def test_a05_saved_answer_upgraded_on_reverify():
    """Сохранённый ответ: «(стр. 70)» в конце адреса на несколько томов = страница edit_was_src → с номером тома."""
    from pmoos.pipeline import volumes as V
    a = {"number": "73", "edit_location": "Том 6.1, 6.2, 6.3, п. 4.4 (стр. 70)",
         "edit_was_src": {"file": F61, "loc": "стр. 70"}}
    assert V._was_note_volume(a) is True
    assert a["edit_location"] == "Том 6.1, 6.2, 6.3, п. 4.4 («было»: том 6.1, стр. 70)"
    assert V._was_note_volume(a) is False                              # повтор ничего не меняет
    one = {"edit_location": "Том 6.1, п. 4.4 (стр. 70)", "edit_was_src": {"file": F61, "loc": "стр. 70"}}
    assert V._was_note_volume(one) is False                            # один том — прежний вид остаётся
    exp = dict(a, edit_location="Том 6.1, 6.2, 6.3, п. 4.4 (стр. 70)", expert_fields=["edit_location"])
    assert V._was_note_volume(exp) is False                            # адрес эксперта не трогаем
    other = {"edit_location": "Том 6.1, 6.2, п. 4.4 (стр. 71)", "edit_was_src": {"file": F61, "loc": "стр. 70"}}
    assert V._was_note_volume(other) is False                          # скобка не программы


def test_a05_bracket_volume_is_not_an_address_segment():
    """Том в скобке «было» не становится вторым адресом тома при сверке."""
    from pmoos.pipeline import volumes as V
    segs = V.volume_segments("Том 6.1, 6.2, 6.3, п. 4.4 («было»: том 6.1, стр. 70)")
    assert [t for t, _s in segs] == ["6.1"]
