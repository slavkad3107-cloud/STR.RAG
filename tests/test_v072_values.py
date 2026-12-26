"""Проверка измерений после выбора специалистом конкретных выдержек."""

import pytest

from pmoos.pipeline import source_context as sc


def problems(source, claim):
    return sc.check_values([dict(snippet=source)], claim, "", "", {})


@pytest.mark.parametrize("original,correct,wrong", [
    ("Ночью | 42,7 | дБА", "Ночью 42,7 дБА.", "Днём 42,7 дБА."),
    ("Ночью | дБА | 42,7", "Ночью 42,7 дБА.", "Ночью 42,7 дБ."),
    ("Днём, дБА | Ночью, дБА\n47,2 | 42,7", "Днём 47,2 дБА.", "Днём 42,7 дБА."),
    ("Пункт | День | Ночь\nШум, дБА | 47,2 | 42,7", "Ночью 42,7 дБА.", "Днём 42,7 дБА."),
    ("№ | Длина, м | Высота, м\n1 | 12 | 8\n2 | 13 | 9", "Длина 13 м.", "Длина 9 м."),
    ("Длина | 12, 34 | м", "Длина 12,34 м.", "Длина 34 м."),
    ("Шум | дБА | − 12, 34", "Шум −12,34 дБА.", "Шум 12,34 дБА."),
    ("Шум | − | 12 | дБА", "Шум −12 дБА.", "Шум 12 дБА."),
    ("Шум −\n12 дБА", "Шум −12 дБА.", "Шум 12 дБА."),
    ("Расход [м3/с] | 0.213467", "Расход 0,213467 м³/с.", "Количество 3."),
    ("Расход 8,733E-04 г/с.", "Расход 0,0008733 г/с.", "Расход 0,0008733 кг/с."),
    ("Интенсивность 255 ед./час.", "Интенсивность 255 ед./ч.", "Интенсивность 255 ед./сут."),
    ("Таблица 3.35 — 42,7 дБА.", "Шум 42,7 дБА.", "Таблица 3.35 — 40,7 дБА."),
    ("На 12.02.2025 источник №27. Высота 9 м.", "Высота 9 м.", "Высота 27 м."),
    ("717/14/15-П-2/ООС\nЛист\n332\nПодп.\nДата\n332\nВысота 9 м.", "Высота 9 м.", "Количество 332."),
])
def test_units_and_labels(original, correct, wrong):
    assert not problems(original, correct)
    assert problems(original, wrong)


@pytest.mark.parametrize("claim", ["Высота источника 27,8 м.", "Высота источника 27.8 м.",
                                   "Высота источника 27 м.", "Высота источника 127,5 м."])
def test_source_height_is_not_a_source_id(claim):
    assert problems("Высота источника 12,5 м.", claim)
    assert not problems(claim, claim.replace("источника", "источника составляет"))
    assert not problems("Высота источника составляет 12,5 м.", "Высота источника 12,5 м.")


def test_noise_rows_and_repeated_manual_selection():
    quote = ("Работа на строительной площадке поливочной машины, La, дБА \n42,7 \n3 \n"
             "Работа на строительной площадке асфальтоукладчика, La, дБА \n31,7 \n4 \n"
             "Работа на строительной площадке дорожной фрезы, La, дБА \n46,7 \n5 \n"
             "Работа на строительной площадке автогудронатора, La, дБА \n45,7 \n")
    source = dict(file="Том.pdf", snippet=quote, attribution="specialist")
    row = dict(source_selection_issues=[], sources=[source], source_target_files=["Том.pdf"],
               user_answer="Поливочной машины 42,7 дБА. Автогудронатора 45,7 дБА.")
    sc.refresh(row)
    assert row["low_support"] and "исправляемом томе" in " ".join(row["source_issues"])
    row["sources"].append(dict(source, file="Расчёт.pdf"))
    sc.refresh(row)
    assert not row["source_issues"]
    row["volume_edits"] = {"6.2": dict(edit_shall="Автогудронатора 42,7 дБА.")}
    sc.refresh(row)
    assert row["sources_unverified"] and "автогудронатора" in " ".join(row["source_issues"])
    assert source["snippet"] == quote


def test_two_different_calculations_cannot_be_mixed():
    sources = [dict(snippet=f"Принимаем дневную интенсивность œ {day} ед./час; ночную œ {night} ед./час.",
                    loc=f"стр. {page}", attribution="specialist")
               for day, night, page in [(255, 116, 333), (407, 209, 341)]]
    row = dict(source_selection_issues=[], sources=sources)
    for correct in ("Днём 407 ед./ч, ночью 209 ед./ч.", "Стр. 333. Ночью 116 ед./час."):
        row.update(user_answer=correct)
        sc.refresh(row)
        assert not row["source_issues"]
    for wrong in ("Днём 255 ед./ч, ночью 209 ед./ч.", "Стр. 333. Ночью 209 ед./час.",
                  "Ночью 255 ед./ч.", "Ночью 116 ед./сут."):
        row.update(user_answer=wrong)
        sc.refresh(row)
        assert row["source_issues"]


def test_multiple_tables_keep_their_own_numbers_and_columns():
    text = ("Таблица 3.33.\nДень, дБА | Ночь, дБА\n47,2 | 42,7\n"
            "Таблица 3.35.\nДень, дБА | Ночь, дБА\n42,7 | 35,1")
    assert not problems(text, "В таблице 3.33 ночью 42,7 дБА. В таблице 3.35 днём 42,7 дБА.")
    assert problems(text, "В таблице 3.33 днём 42,7 дБА.")
    assert problems(text, "В таблице 3.35 ночью 42,7 дБА.")
    assert problems(text, "В таблице 3.33 ночью 35,1 дБА.")


def test_ambiguous_units_and_separate_quotes_do_not_form_a_pair():
    assert problems("47,2 | дБА | 42,7", "Шум 42,7 дБА.")
    assert sc.check_values([dict(snippet="Шум, дБА"), dict(snippet="42,7")], "Шум 42,7 дБА.", "", "", {})
    assert problems("Длина 1/2 м.", "Длина 2 м.")
    assert problems("Длина 1 / 2 м.", "Значение 1.")
    assert not problems("Длина 1/2 м.", "Длина 1/2 м.")
