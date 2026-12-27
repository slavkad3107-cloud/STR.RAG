"""Страницу «было» определяет полная фраза вместе с числами и реальными границами частей."""
import pytest

from pmoos.pipeline.block1_answers import _locate_in_hits, _volume_quote_hits, _with_was_page
from pmoos.pipeline.volumes import verify_was


HEADER = ("Результаты расчёта шумового воздействия на площадке строительства "
          "в период проведения наблюдений приведены в таблице измерений. Значение составляет ")


def hit(page, text, file="Том 6.2.pdf"):
    return dict(text=text, payload=dict(file=file, loc=f"стр. {page}", page_number=page, section="OOS"))


def joined(first, second, separator="\n…\n"):
    merged = first + separator + second
    h = hit(9, merged)
    h.update(id="a", expanded_from=["a", "b"], parts=[
        dict(start=0, end=len(first), id="a", page=9, loc="стр. 9", chunk_index=11),
        dict(start=len(first + separator), end=len(merged), id="b", page=10, loc="стр. 10", chunk_index=12)])
    return h


@pytest.mark.parametrize("positions", [(165, 168), (207, 275), (276, 317)])
def test_shared_prefix_and_a_different_number_after_char_80(positions):
    a, b = positions
    phrase = HEADER + "47,2 дБА."
    pool = [hit(a, HEADER + "42,7 дБА."), hit(b, phrase)]
    checked = verify_was(phrase, pool)
    assert checked["verified"] and checked["loc"] == f"стр. {b}"
    ref = _locate_in_hits(checked["quote"], pool)
    assert ref["page_ok"] and ref["loc"] == checked["loc"] and "47,2" in ref["snippet"]
    assert _locate_in_hits(phrase, pool[:1]) is None


def test_whole_pool_including_exact_match_or_ambiguity_after_eighth():
    phrase = "Высота трубы с учётом экрана 49 метров."
    pool = [hit(1, phrase.replace("49", "39"))] + [hit(i, "Текст раздела.") for i in range(2, 9)]
    pool.append(hit(9, phrase))
    assert _locate_in_hits(phrase, pool, limit=1)["loc"] == "стр. 9"
    assert _locate_in_hits(phrase, [pool[-1], *pool])["loc"] == "стр. 9"
    assert _locate_in_hits(phrase, pool + [hit(10, phrase)]) is None
    assert _locate_in_hits(phrase, pool + [hit(9, phrase, "Том 6.3.pdf")]) is None


@pytest.mark.parametrize("separator", ["\n…\n", "\n", " "])
def test_actual_separator_and_short_quote_across_two_pages(separator):
    left = "  Расчёт \n выполнен для площадки"
    right = "со сроком 24 месяца. Выводы."
    item = joined(left, right, separator)
    assert _locate_in_hits("со сроком 24 месяца.", [item])["loc"] == "стр. 10"
    ref = _locate_in_hits("для площадки со сроком 24 месяца.", [item])
    assert ref["loc"] == "стр. 9–10" and ref["page_ok"]
    assert _locate_in_hits("для площадки со сроком 42 месяца.", [item]) is None
    item["parts"][1]["chunk_index"] += 1
    assert _locate_in_hits("для площадки со сроком 24 месяца.", [item]) is None


def test_repeated_quote_on_two_pages_inside_one_hit_is_ambiguous():
    phrase = "Контрольные точки расположены в створе дороги."
    assert _locate_in_hits(phrase, [joined(phrase, phrase)]) is None


def test_common_start_cannot_choose_between_different_endings():
    common = "Шумовое воздействие на участке составляет"
    first, second = common + " 42,7 дБА.", common + " 47,2 дБА."
    for pool in ([hit(9, first), hit(10, second)], [hit(10, second), hit(9, first)], [hit(9, first + " " + second)]):
        assert not verify_was(common, pool)["verified"]
        assert verify_was(second, pool)["verified"]


@pytest.mark.parametrize("spelling", ["Расчетное", "Расчётное"])
def test_common_start_is_ambiguous_also_on_one_page_or_in_word(spelling):
    from pmoos.pipeline.volumes import _sliced
    common = "Расчётное значение для участка составляет"
    requested = common.replace("Расчётное", spelling)
    first, second = common + " 42,7 дБА.", common + " 47,2 дБА."
    for pool in ([hit(9, first), hit(9, second)], [hit(9, first), hit(10, second)],
                 [hit(9, first + " " + second)], _sliced(first + " " + second), _sliced(second + " " + first)):
        assert not verify_was(requested, pool)["verified"]
    # При перекрытии окон один фрагмент не становится неоднозначным.
    text = "Сведения. " * 20 + first + " Продолжение текста." * 10
    assert verify_was(requested, _sliced(text, size=270, step=150))["verified"]


def test_generated_address_has_only_one_verified_page_annotation():
    old = "Том 6.1 («было»: стр. 60)"
    assert _with_was_page(old, {}) == "Том 6.1"
    corrected = {"file": "Том 6.1.pdf", "loc": "стр. 61", "page_ok": True}
    assert _with_was_page(old, corrected) == "Том 6.1 («было»: стр. 61)"
    table = "Том 6.1, таблица 3.35 (стр. 610)"
    assert _with_was_page(table, corrected) == table + " («было»: стр. 61)"


def test_legacy_location_remains_a_hint_only():
    phrase = "Контрольные точки расположены в створе дороги."
    row = joined("Первый фрагмент", phrase)
    del row["parts"]
    found = _locate_in_hits(phrase, [row])
    assert found["loc"] == "стр. 9" and not found.get("page_ok")


@pytest.mark.parametrize(("actual", "fragment"), [
    ("Высота источника 123 м", "Высота источника 12"),
    ("Высота источника 12,3 м", "Высота источника 12"),
    ("Высота площадки 12 345 м", "Высота площадки 12"),
    ("Отметка −12 метров на площадке", "12 метров на площадке"),
    ("Температура 48,9 градуса по расчёту", "9 градуса по расчёту"),
])
def test_partial_number_does_not_confirm_a_page(actual, fragment):
    assert _locate_in_hits(fragment, [hit(1, actual)]) is None


def test_a_partial_number_does_not_hide_a_second_valid_occurrence():
    phrase = "Высота источника 12"
    bad = hit(1, phrase + "3 м.")
    good = hit(2, phrase + ",7 м. " + phrase + " м.")
    assert _locate_in_hits(phrase, [bad, good])["loc"] == "стр. 2"


@pytest.mark.parametrize(("short", "full"), [
    ("0.", "0.000794"), ("8,733E", "8,733E-04"), ("12", "123"), ("12", "12,7"),
    ("42,7", "−42,7"), ("8,733E-03", "8,733E-04"), ("49", "39"),
])
def test_changed_or_incomplete_number_only_suggests_a_fragment(short, full):
    phrase = HEADER + short
    pool = [hit(17, HEADER + full)]
    checked = verify_was(phrase, pool)
    assert not checked["verified"] and not checked["quote"]
    assert _locate_in_hits(phrase, pool) is None
    good = verify_was(HEADER + full, pool)
    assert good["verified"] and full in good["quote"]


def test_full_match_after_all_ngrams_in_the_wrong_order():
    sentence = "Для объекта рассчитана высота трубы с учётом экрана 49 метров."
    # Даже полное покрытие слов не подтверждает знак температуры.
    phrase = sentence + " Температура воздуха составила −15 градусов."
    pool = [hit(1, phrase.replace("−", "")), hit(2, phrase)]
    assert not verify_was(phrase, pool[:1])["verified"]
    result = verify_was(phrase, pool)
    assert result["verified"] and result["score"] == 1 and result["loc"] == "стр. 2"
    assert "−15" in result["quote"]


def test_multiple_candidates_in_the_same_text_prefer_the_correct_sign():
    phrase = "Расчётное значение температуры воздуха составило −15 градусов."
    result = verify_was(phrase, [hit(8, phrase.replace("−", "") + " " + phrase)])
    assert result["verified"] and result["quote"] == phrase


def test_non_numeric_ocr_difference_keeps_a_verbatim_window():
    original = "Значения показателей для пло-\nщадки строительства учитывают условия отвода воды и сырья."
    request = original.replace("пло-\nщадки", "площадки")
    result = verify_was(request, [hit(3, original)])
    assert result["verified"] and result["quote"] == original


def test_no_cross_volume_fallback():
    wrong = hit(9, HEADER + "49 метров.", "6.1.pdf")
    right = hit(9, HEADER + "39 метров.", "6.2.pdf")
    files = {"6.1": "6.1.pdf", "6.2": "6.2.pdf"}
    by_volume = {"6.1": [wrong]}
    assert _volume_quote_hits("6.2", by_volume, files, [wrong]) == []
    assert _volume_quote_hits("6.2", by_volume, files, [wrong, right]) == [right]
    assert _volume_quote_hits("6.2", {"6.2": [wrong]}, files, []) == []


def test_long_quote_keeps_the_fourth_sentence_including_its_number():
    phrase = ("Показатели на участке проверены. Учтена реконструкция. Точка расположена на границе. "
              "Расчёт приведён в приложении 3.")
    got = verify_was(phrase, [hit(2, phrase)])
    assert got["verified"] and got["quote"] == phrase


@pytest.mark.parametrize(("asked", "actual"), [
    ("допустимое воздействие на объект", "Недопустимое воздействие на объект"),
    ("12 градусов в среднем.", "Температура − 12 градусов в среднем."),
    ("превышает норматив.", "Не превышает норматив."),
    (HEADER + "42,7 кг.", HEADER + "42,7 т."),
    (HEADER + "42,7 т/год.", HEADER + "42,7 т/сут."),
    (HEADER + "42,7 МВт.", HEADER + "42,7 мВт."),
    (HEADER + "42,7 т", HEADER + "42,7 т/год."),
    (HEADER + "превышает норматив.", HEADER + "не превышает норматив."),
    (HEADER + "не превышает норматив.", HEADER + "превышает норматив."),
])
def test_truncated_word_sign_and_semantic_conflicts(asked, actual):
    pool = [hit(1, actual)]
    assert not verify_was(asked, pool)["verified"]
    assert _locate_in_hits(asked, pool) is None


def test_grid_removed_header_cannot_join_unrelated_values():
    original = "Продолжение таблицы 7.5\nКод | Плата\n6 | 6493,14 руб."
    altered = "Продолжение таблицы 7.5\n6 | 6493,14 руб."
    row = joined("Вид работ | Плата", altered, "\n")
    row["payload"].update(is_table=True, table_src="grid")
    row["parts"][1]["original_text"] = original
    phrase = "таблицы 7.5 6 | 6493,14 руб."
    assert _locate_in_hits(phrase, [row]) is None
    assert not verify_was(phrase, [row])["verified"]
    assert _locate_in_hits("6 | 6493,14 руб.", [row])["loc"] == "стр. 10"
    row["source_conflict"] = True
    assert _locate_in_hits("6 | 6493,14 руб.", [row]) is None
    assert not verify_was("6 | 6493,14 руб.", [row])["verified"]


def test_two_unrelated_tables_are_not_a_continuous_phrase():
    row = joined("Таблица 3.32. Шум в точке А", "47,2 дБА в точке Б ночью. Таблица 3.33.")
    row["payload"]["is_table"] = True
    phrase = "Шум в точке А 47,2 дБА"
    assert _locate_in_hits(phrase, [row]) is None
    assert not verify_was(phrase, [row])["verified"]


def test_two_different_pages_or_explicitly_named_wrong_volume_do_not_give_a_location(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from pmoos.pipeline import block1_answers as block
    from pmoos.projects import create_project
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    project = "Сверка адресов"
    create_project(project)
    target = {"6.1": "Том 6.1.pdf", "6.2": "Том 6.2.pdf"}
    phrase = "Шумовое воздействие определяется по материалам расчёта."
    pool = {"6.1": [hit(61, phrase, target["6.1"])], "6.2": [hit(62, "Иной фрагмент.", target["6.2"])]}
    proposal = dict(answer="Данные уточнены.", edit_was=phrase, edit_location="Том 6.2",
                    edit_shall="Проект предусматривает дополнительные расчёты.", used_sources=[])
    ctx = dict(hits_per=[[]], tv_by_idx={0: list(target)}, vol_hits_by_idx={0: pool},
               oos_map=target, oos_files=set(target.values()), oos_by_num={}, passport="")
    monkeypatch.setattr(block, "collect_context_hits", lambda *a, **k: ctx)
    monkeypatch.setattr(block, "batch_chat", lambda *a, **k: [dict(ok=True, result=dict(proposal))])

    def run():
        row = SimpleNamespace(number="1", text="Уточнить проектные данные.", category="Правка по источникам")
        return block._answer_pack(project, {"memory.enabled": False}, "линейный", [row], ["POS"])[0]

    wrong = run()
    assert not wrong["was_verified"] and not wrong["edit_was_src"] and "стр. 61" not in wrong["edit_location"]
    proposal["edit_location"] = "Том 6.1"
    correct = run()
    assert correct["was_verified"] and correct["edit_was_src"]["page_ok"]
    assert "стр. 61" in correct["edit_location"]
    pool["6.1"].append(hit(63, phrase, target["6.1"]))
    ambiguous = run()
    assert not ambiguous["was_verified"] and not ambiguous["edit_was_src"]
    assert "стр." not in ambiguous["edit_location"]
    pool["6.1"].pop()
    proposal.update(edit_location="Том 6.2", edit_was="Иной фрагмент.", edit_shall="",
                    volume_edits={"6.1": dict(edit_location="Том 6.1", edit_was=phrase, edit_shall="Первый том."),
                                  "6.2": dict(edit_location="Том 6.2", edit_was="Иной фрагмент.",
                                              edit_shall="Второй том.")})
    two = run()
    assert two["was_verified"] and two["edit_shall"] == "Второй том."
    assert two["edit_was_src"] == two["volume_edits"]["6.2"]["edit_was_src"]


def test_wrong_waste_code_is_suggested_but_not_automatically_replaced(tmp_path, monkeypatch):
    from docx import Document
    from app.gui import server
    from pmoos.pipeline import block1_answers as answers
    from pmoos.projects import create_project
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    project = "Сверка кода"
    create_project(project)
    actual = "Отходы синтетические тестовые первой строки 4 06 110 01 31 3"
    wrong = actual[:-1] + "2"
    doc = Document()
    doc.add_heading("1. Общие сведения", 1)
    doc.add_paragraph(actual)
    doc.save(server._corr_dir(project) / "Том 6.1.docx")
    row = dict(number="7", status="accepted", answer="Ответ для сверки.", target_volumes=["6.1"],
               edit_location="Том 6.1, раздел 1.", edit_shall="Изменённый перечень по уточнённым данным.",
               edit_was="", edit_was_unverified=wrong, was_verified=False)
    answers._save(project, dict(answers=[row]))
    preview = server.api_corr_preview({}, dict(project=project))
    assert not preview["stats"]["replace"]
    current = answers.load_answers(project)["answers"][0]
    assert not current["was_verified"] and current["edit_was_unverified"] == wrong
    assert "edit_was_candidates" not in current
    assert any(actual in c["quote"] for c in preview["preview_checks"]["7"]["candidates"])
    result = server.api_corr_write({}, dict(project=project))
    assert any(actual in c["quote"] for c in answers.load_answers(project)["answers"][0]["edit_was_candidates"])
    assert result["outputs"] and actual in [p.text for p in Document(result["outputs"][0]).paragraphs]
