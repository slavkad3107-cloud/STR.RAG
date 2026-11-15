# -*- coding: utf-8 -*-
"""Т8 (приёмка v0.56, ответы прогона 6): флаги ответа считаются заново, «ПРАВКА НЕ ЗАВЕРШЕНА» по одному
правилу при генерации и перепроверке, классификатор расчётных замечаний, детектор чисел, чужой ПК.
Синтетика: словари ответов и тексты томов строками (без ИИ и без базы)."""
import json

import pytest
pytestmark = pytest.mark.usefixtures("opochka_title_pks")   # v0.62 (A-10): ПК томов — по титулам Опочки


# ─────────────── B1: флаги не только ставятся, но и снимаются ───────────────
def _calc_answer(**kw):
    a = {"number": "14", "target_volumes": ["6.1"], "remark": "Высоту источника принять по методике",
         "edit_was": "", "edit_shall": "Высота источника 6001 принята 0,2 м.", "calc_numbers": ["0.2"],
         "unsupported_numbers": ["0.2 (расчётное значение без расчёта)"], "shall_unverified": True,
         "requires_docs": True, "answer": "Требуется пересчёт рассеивания.", "correction": "",
         "calc_task": "Пересчитать рассеивание", "status": "accepted", "sources": [], "retrieved_sources": []}
    a.update(kw)
    return a


def test_b1_calc_numbers_only_while_in_shall_and_not_expert_numbers():
    from pmoos.pipeline import volumes as V
    texts = {"6.1": "Таблица параметров источников. Высота источника 6001 составляет 5 м. Прочий текст тома."}
    a = _calc_answer()
    V._reflag("Т8b1", [a], texts)
    # число ИИ стоит в «стало» — запрет внесения остаётся (ревью кода Т7, дефект 4)
    assert a["calc_numbers"] == ["0.2"] and a["shall_unverified"] is True
    assert any("расчётное значение" in x for x in a["unsupported_numbers"])
    # эксперт заменил «0,2 м» на «7 м» — старое число ИИ больше не держит правку, «7 м» — не догадка ИИ
    b = _calc_answer(edit_shall="Высота источника 6001 принята 7 м.", status="edited", expert_fields=["edit_shall"])
    V._reflag("Т8b1", [b], texts)
    assert b["calc_numbers"] == [] and not any("расчётное" in x for x in b["unsupported_numbers"])
    assert b["shall_unverified"] is False                 # числа эксперта правку не запрещают
    assert "0,2" not in json.dumps(b["unsupported_numbers"], ensure_ascii=False)
    # число ИИ убрано из «стало» (заглушка вместо него) — метка снимается и без правки экспертом
    c = _calc_answer(edit_shall="Высота источника 6001 принята ____ м.")
    V._reflag("Т8b1", [c], texts)
    assert c["calc_numbers"] == [] and c["shall_unverified"] is False
    # а в правке по тому число ИИ осталось — запрет остаётся (её форма эксперта не правит)
    d = _calc_answer(edit_shall="Высота источника 6001 принята 7 м.", status="edited", expert_fields=["edit_shall"],
                     volume_edits={"6.1": {"edit_shall": "Высота источника 6001 — 0,2 м.", "edit_was": ""}})
    V._reflag("Т8b1", [d], texts)
    assert d["calc_numbers"] == ["0.2"] and d["shall_unverified"] is True


def test_b1_no_change_and_already_in_volume_recomputed():
    from pmoos.pipeline import volumes as V
    was = "Отходы вывозятся специализированной организацией по договору по мере накопления в контейнерах."
    texts = {"6.1": "Раздел 5. " + was + " Прочий текст раздела."}
    a = {"number": "29", "target_volumes": ["6.1"], "remark": "Уточнить порядок вывоза отходов", "edit_was": was,
         "edit_shall": was, "answer": "Уточнён порядок вывоза отходов.", "correction": "", "status": "accepted",
         "sources": [], "retrieved_sources": []}
    V._reflag("Т8b1nc", [a], texts)
    assert a["no_change"] is True and a["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА") and a["answer_overclaims"]
    # «стало» стало другим — no_change и already_in_volume снимаются, приставка ИИ тоже (без повтора)
    a["edit_shall"] = "Отходы вывозятся ООО по договору ежедневно, накопление — в закрытых контейнерах на площадке."
    a["already_in_volume"] = True
    V._reflag("Т8b1nc", [a], texts)
    assert a["no_change"] is False and a["already_in_volume"] is False
    assert a["answer"] == "Уточнён порядок вывоза отходов." and a["answer_overclaims"] is False


def test_b1_overclaims_expert_answer():
    from pmoos.pipeline.block1_answers import recheck_overclaim
    base = {"number": "8", "edit_shall": "", "edit_was": "", "correction": "", "status": "edited",
            "expert_fields": ["answer"]}
    # эксперт убрал приставку — флаг снят, новая приставка в его текст не ставится
    a = dict(base, answer="Справки ЦГМС заменены, значения внесены.", user_answer="Справки ЦГМС заменены, значения внесены.",
             answer_overclaims=True)
    recheck_overclaim(a)
    assert a["answer_overclaims"] is False and not a["answer"].startswith("ПРАВКА")
    # эксперт оставил приставку программы — флаг остаётся, причина пересчитана по текущему состоянию
    # (доработка 13.11: «стало» пустое — так и написано), черновик эксперта сохранён, копия идёт вслед
    t = "ПРАВКА НЕ ЗАВЕРШЕНА — требуется: значения.\nЧерновик ответа: Справки заменены."
    b = dict(base, answer=t, user_answer=t, answer_overclaims=False)
    recheck_overclaim(b)
    assert b["answer_overclaims"] is True and b["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА")
    assert "«стало» пустое" in b["answer"] and b["answer"].endswith("Черновик ответа: Справки заменены.")
    assert b["user_answer"] == b["answer"]
    # приставку эксперт написал сам (не формат программы) — флаг по тексту, текст не трогаем
    own = "ПРАВКА НЕ ЗАВЕРШЕНА: жду справку ЦГМС."
    c = dict(base, answer=own, user_answer=own, answer_overclaims=False)
    recheck_overclaim(c)
    assert c["answer_overclaims"] is True and c["answer"] == own


def test_b1_edit_answer_records_expert_fields_and_rechecks(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.pipeline.block1_answers import edit_answer
    pp = project_paths("Т8ред")
    (pp["root"] / "corr_sources").mkdir(parents=True, exist_ok=True)
    d = Document()
    d.add_paragraph("Таблица параметров источников. Высота источника 6001 составляет 5 м.")
    d.save(str(pp["root"] / "corr_sources" / "Раздел ПД №6_ООС_том 6.1.docx"))
    a = _calc_answer(answer="ПРАВКА НЕ ЗАВЕРШЕНА — требуется: расчёт.\nЧерновик ответа: Высота уточнена.",
                     answer_overclaims=True)
    pp["answers"].write_text(json.dumps({"answers": [a]}, ensure_ascii=False), encoding="utf-8")
    # форма присылает ВСЕ поля; изменены только «стало» и ответ (приставка убрана)
    r = edit_answer("Т8ред", "14", {"answer": "Высота источника 6001 принята 7 м по паспорту.",
                                    "edit_shall": "Высота источника 6001 принята 7 м.", "edit_was": "",
                                    "edit_location": "", "missing_data": "", "attachments": ""})
    assert set(r["expert_fields"]) == {"answer", "edit_shall"}
    assert r["calc_numbers"] == [] and r["shall_unverified"] is False and r["answer_overclaims"] is False
    assert not r["answer"].startswith("ПРАВКА")


# ─────────────── B2: «уже в томе» — только вне места самого «было» ───────────────
def test_b2_already_in_volume_outside_was():
    from pmoos.pipeline import volumes as V
    was = ("Образующиеся отходы по мере накопления откачиваются и вывозятся специализированным лицензированным "
           "предприятием по договору в обязательном порядке не реже одного раза в сутки.")
    shall = "Образующиеся отходы по мере накопления откачиваются и вывозятся специализированным лицензированным предприятием по договору."
    texts = {"6.1": "МВНО № 2 — емкость биотуалета. " + was + " Прочий текст тома."}
    # «стало» входит в само «было» — это правка (удаление конца предложения), а не «уже есть в томе»
    assert V._already_in_volume(shall, {"6.1": was}, ["6.1"], texts) is False
    a = {"number": "B2", "target_volumes": ["6.1"], "remark": "Уточнить обращение с отходами", "edit_was": was,
         "was_verified": True, "edit_shall": shall, "answer": "В п. 5.5 уточнено обращение с отходами.",
         "correction": "", "status": "accepted", "sources": [], "retrieved_sources": []}
    V._reflag("Т8b2", [a], texts)
    assert not a.get("already_in_volume") and not a.get("no_change") and not a["answer_overclaims"]
    # тот же текст есть в томе ЕЩЁ раз (вне «было») — правка действительно уже в томе
    texts2 = {"6.1": texts["6.1"] + " Раздел 5.6. " + shall}
    assert V._already_in_volume(shall, {"6.1": was}, ["6.1"], texts2) is True
    # «было» пустое — поиск по всему тому, как раньше
    assert V._already_in_volume(shall, {"6.1": ""}, ["6.1"], texts) is True


# ─────────────── B3: одно правило «ПРАВКА НЕ ЗАВЕРШЕНА» ───────────────
@pytest.mark.parametrize("shall", [
    "В разделе ПМООС уточнено максимальное количество работающих: 48 человек.",            # №51
    "В разделе 6.5 тома 6.1 ПМООС обновлены данные о зонах; в приложение 6 добавлены копии писем.",  # №15
    "Расчёт выполнен в соответствии с п. 40 а) ПП № 87 с использованием программы «АТП-Эколог».",  # №58
    "Высота источников выбросов № 6509, № 6510 принята в соответствии с разделом 2.2.2 Методического пособия.",  # №56
    "Перечень отходов будет представлен в таблице 5.10 с учетом уточненных ВОР.",          # №75
    "717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата 11 Приложение А Список сокращений",  # №71
    "Все работы согласованы с СЗ управлением Росрыболовства (письмо № ___ от ___).",       # №73
])
def test_b3_service_shall_is_not_a_volume_text(shall):
    from pmoos.pipeline.block1_answers import overclaim_reason
    a = {"answer": "Требуется пересчёт.", "correction": "", "edit_shall": shall, "edit_was": "", "was_verified": False}
    # заявление в самом «стало» — уже заявление о сделанном, даже при честном «Требуется…» в ответе
    assert overclaim_reason(a)


def test_b3_real_edit_and_honest_answers_get_no_prefix():
    from pmoos.pipeline.block1_answers import overclaim_reason
    # замена по подтверждённому «было» настоящим текстом тома (№7)
    a = {"answer": "Уточнена категория земель.", "edit_was": "Категория земель — земли населённых пунктов.",
         "was_verified": True, "edit_shall": "Категория земель — земли населённых пунктов и земли транспорта."}
    assert overclaim_reason(a) == ""
    # добавление настоящего текста без заглушек и чисел без источника — нормальный ответ
    b = {"answer": "В п.5.7 добавлен абзац о раздельном сборе отходов.", "edit_was": "", "was_verified": False,
         "edit_shall": "Отходы собираются раздельно в герметичных контейнерах и вывозятся по договору."}
    assert overclaim_reason(b) == ""
    # расчёт с результатом — текст тома, а не заявление
    c = {"answer": "Расчёт выполнен.", "edit_was": "", "was_verified": True,
         "edit_shall": "Расчёт рассеивания выполнен по УПРЗА «Эколог». Максимальная концентрация — 0,45 ПДК."}
    assert overclaim_reason(c) == ""
    # честное «Требуется…» с шаблоном — без заявления приставка не нужна
    d = {"answer": "Требуется пересчёт; в томе не указаны марка и количество светильников.", "edit_was": "",
         "edit_shall": "Марка светильников: ____, количество: ____ шт.", "calc_task": "Пересчитать"}
    assert overclaim_reason(d) == ""


def test_b3_claims_without_ready_edit():
    from pmoos.pipeline.block1_answers import overclaim_reason
    base = {"edit_was": "Средняя температура −10,8 °C.", "was_verified": True}
    # заявлены обновлённые значения, в «стало» только ссылка на таблицу/справку (№8, 30, 53)
    a = dict(base, answer="Уточнены фоновые концентрации и климатические характеристики.",
             edit_shall="Фоновые концентрации представлены в таблице 3.2 (справка № 7795 от 04.12.2025).")
    assert "значения" in overclaim_reason(a)
    assert overclaim_reason(dict(a, edit_shall="Фоновая концентрация диоксида азота — 0,055 мг/м3 (справка № 7795).")) == ""
    # расчётное замечание: программа не считает — «пересчитано» ложно (№21)
    b = dict(base, answer="Уточнены исходные данные, внесены марка и количество светильников.",
             edit_shall="Марка и количество принимаются по данным тома 3.4.2.", calc_task="Пересчитать отходы ламп")
    assert "расчёт" in overclaim_reason(b)
    # пустое «стало» при «внесено»; будущее время — только при пустом/служебном «стало»
    assert overclaim_reason({"answer": "Сведения внесены в том.", "edit_shall": ""})
    assert overclaim_reason({"answer": "Данные будут внесены после получения справки.", "edit_shall": ""})
    assert overclaim_reason({"answer": "Требуется пересчёт; результаты будут внесены в таблицу 3.6.",
                             "edit_shall": "Высота источника ____ м."}) == ""
    assert overclaim_reason({"answer": "Значения должны быть уточнены по ПОС.", "edit_shall": "Высота ____ м."}) == ""
    # добавление с числами без источника (№28) — не готово; замена по «было» с тем же — готова
    c = {"answer": "Уточнено количество строителей.", "edit_was": "", "was_verified": False,
         "edit_shall": "Работающих 75 человек: служащие — 2 чел., МОП — 2 чел.", "unsupported_numbers": ["2 чел"]}
    assert "числа" in overclaim_reason(c)
    assert overclaim_reason(dict(c, was_verified=True, edit_was="Работающих 66 человек.")) == ""
    # ссылка без источника в «стало» (№52 «ст. 87»), но не названная в самом замечании («Том 1.2»)
    d = dict(base, answer="Уточнена категория земель.", edit_shall="Категория — земли транспорта (ст. 87 ЗК РФ).",
             unsupported_entities_shall=["ст. 87"], remark="Уточнить категорию земель")
    assert "ст. 87" in overclaim_reason(d)
    assert overclaim_reason(dict(d, remark="Уточнить категорию земель по ст. 87 ЗК РФ")) == ""


def test_b3_prefix_once_rebuilt_and_removed():
    from pmoos.pipeline.block1_answers import overclaim_text, recheck_overclaim
    a = {"number": "15", "answer": "Письма актуализированы.", "correction": "", "status": "accepted",
         "edit_shall": "В приложение 6 добавлены обновлённые копии писем.", "edit_was": "", "edit_location": "Том 6.1, п. 6.5"}
    assert recheck_overclaim(a) and a["answer_overclaims"] is True
    assert a["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА — требуется:") and a["answer"].endswith("Черновик ответа: Письма актуализированы.")
    once = a["answer"]
    recheck_overclaim(a)
    assert a["answer"] == once and a["answer"].count("ПРАВКА НЕ ЗАВЕРШЕНА") == 1        # не дублируется
    # причины больше нет (настоящий текст тома) — приставка ИИ снимается, черновик возвращается
    a["edit_shall"] = "Ответы уполномоченных органов о зонах с особыми условиями приведены в приложении 6."
    assert recheck_overclaim(a) and a["answer"] == "Письма актуализированы." and a["answer_overclaims"] is False
    t = overclaim_text({"answer": "ПРАВКА НЕ ЗАВЕРШЕНА — старое.\nЧерновик ответа: Ответ.", "missing_data": "справка ЦГМС"},
                       "заполнить поля")
    assert t.count("ПРАВКА НЕ ЗАВЕРШЕНА") == 1 and "не хватает данных: справка ЦГМС" in t and t.endswith("Ответ.")


def test_b3_honest_future_answer_keeps_existing_prefix_gets_no_new_one():
    from pmoos.pipeline.block1_answers import recheck_overclaim
    draft = "Требуется пересчёт. Результаты будут внесены в таблицу 5.11."
    a = {"number": "17", "answer": draft, "status": "accepted", "edit_was": "Вырубка 226 шт.", "was_verified": True,
         "edit_shall": "Вырубке подлежит <количество деревьев> шт."}
    recheck_overclaim(a)
    assert a["answer_overclaims"] is False and a["answer"] == draft          # обещание — не заявление о сделанном
    # приставку, поставленную раньше, перепроверка не снимает, пока правка не готова (№17, 32, 41, 44, 55)
    b = dict(a, answer="ПРАВКА НЕ ЗАВЕРШЕНА — требуется: данные.\nЧерновик ответа: " + draft, answer_overclaims=True)
    recheck_overclaim(b)
    assert b["answer_overclaims"] is True and b["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА — требуется: заполнить поля")
    assert b["answer"].endswith(draft)


def test_b3_old_wrapper_still_marks_no_change():
    from pmoos.pipeline import volumes as V
    c = {"number": "3", "no_change": True, "answer": "Уточнены категория и ВРИ земель.", "correction": "",
         "answer_overclaims": False}
    assert V._claims_done_without_edit(c) and c["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА")


# ─────────────── B4: классификатор расчётных замечаний ───────────────
@pytest.mark.parametrize("text,calc", [
    # обосновать ПРИНЯТЫЕ значения — пояснение по данным проекта, не пересчёт (№10/32/55, №16/38)
    ("Обосновать принятую для источников выбросов в атмосферу и уровня шумового воздействия на период "
     "эксплуатации интенсивность движения автотранспортного потока. Том 6.1. п.3.3.2.", False),
    ("Обосновать расчетные значения количества образования лома и отходов, содержащих незагрязненные черные "
     "металлы (в тоннах). Том 6.1, п.5.1 (табл.5.4). Постановление Правительства РФ № 87.", False),
    ("Пояснить принятые значения фоновых концентраций.", False),
    # требование изменить или посчитать — расчётное, даже рядом с «обосновать» (№70)
    ("Уточнить или обосновать принятые для расчетов источников выбросов расходы асфальтобетона, битума.", True),
    ("Обосновать принятую интенсивность движения и пересчитать уровни шума.", True),
    # «обосновать возможность очистки … до норматива» — расчёт эффективности; документ — в другом предложении (№3)
    ("Обосновать возможность очистки взвешенных веществ в поверхностном стоке до норматива, учитывая исходную "
     "концентрацию 1620 мг/л. Представить санитарно-эпидемиологическое заключение о результатах очистки.", True),
    # документ в том же предложении, что и расчётные слова, — документы; «представить расчёт» — расчёт
    ("Представить паспорта отходов и сведения о количестве образования отходов.", False),
    ("Представить расчёт количества образования отходов от вырубки деревьев.", True),
    ("Выполнить перерасчёт рассеивания", True),
    ("Уточнить количество образования отходов от вырубки деревьев. Том 6.1, п.5.1.", True),
])
def test_b4_classifier_formulations(text, calc):
    from pmoos.pipeline.block1_answers import _classify_remark
    assert (_classify_remark(text) == "Перерасчёт") is calc, _classify_remark(text)


def test_b4_justification_category():
    from pmoos.pipeline.block1_answers import _classify_remark
    assert _classify_remark("Обосновать принятые значения интенсивности движения.") == "Правка по источникам"
    assert _classify_remark("Обосновать принятые значения и представить справку ЦГМС.") == "Доп. документы"


# ─────────────── B5: детектор чисел ───────────────
def test_b5_single_digit_numbers_with_unit():
    from pmoos.pipeline import volumes as V
    assert V.unsupported_numbers("скорость ветра 5 м/с, режим работы 8 ч", "") == ["5 м/с", "8 ч"]
    assert V.unsupported_numbers("скорость ветра 5 м/с", "Скорость ветра 5 м/с (СНиП)") == []
    assert V.unsupported_numbers("контроль 1 раз в год, в 2 смены; п. 5", "") == []    # без единицы — не значения
    assert V.unsupported_numbers("высота 2 м", "высота 2 м") == []


def test_b5_table_row_numbers_need_row_label_nearby():
    from pmoos.pipeline import volumes as V
    tbl = "| Параметр | ИЗА 6001 |\n|---|---|\n| Высота источника | 0,2 |\n| Диаметр устья | 0,5 |"
    # «0,2» есть только в «слой 0,1-0,2 м» — не та строка
    got = V.unsupported_numbers(tbl, "Снимается плодородный слой 0,1-0,2 м. Диаметр устья трубы 0,5 по паспорту.")
    assert got == ["0,2"]
    assert V.unsupported_numbers(tbl, "Высота источника 6001 — 0,2; диаметр устья 0,5 по паспорту.") == []
    # не таблица — как раньше: любое вхождение подтверждает число без единицы
    assert V.unsupported_numbers("коэффициент 0,2", "слой 0,1-0,2 м") == []
    # перепроверка по тому: строка таблицы подтверждается только рядом с подписью
    a = {"number": "36", "target_volumes": ["6.1"], "remark": "Высоту источника принять по методике",
         "edit_was": "", "edit_shall": tbl, "answer": "Требуется пересчёт.", "status": "accepted",
         "sources": [], "retrieved_sources": []}
    V._reflag("Т8b5", [a], {"6.1": "Снимается плодородный слой 0,1-0,2 м. Диаметр устья 0,5 м указан в паспорте."})
    assert "0,2" in a["unsupported_numbers"] and "0,5" not in a["unsupported_numbers"]
    b = dict(a, number="36b", unsupported_numbers=[])
    V._reflag("Т8b5", [b], {"6.1": "Таблица 4.2. Высота источника 6001 — 0,2; диаметр устья 0,5 по паспорту."})
    assert b["unsupported_numbers"] == []


def test_b5_project_base_confirms_short_numbers_of_own_pk(monkeypatch):
    from pmoos.pipeline import volumes as V
    pos2 = "Максимальное количество работающих 75 чел. Рабочие 84,5% 63 чел. ИТР 11% 8 чел. Служащие 3,2% 3 чел."
    pos1 = "Максимальное количество работающих 82 чел. Рабочие 84,5% 69 чел. ИТР 11% 9 чел. Служащие 3,2% 3 чел."
    text = pos1 + " " + pos2
    rec = {"text": text, "starts": [0, len(pos1) + 1], "pks": ["1", "2"]}
    monkeypatch.setattr(V, "_project_corpus", lambda project: rec)
    shall = "Максимальное количество работающих 75 человек, в том числе: рабочие — 63 чел., ИТР — 8 чел., служащие — 3 чел."
    assert V._project_context_confirms("П", "8", "chel", "8", shall, "2")              # ПОС своего ПК 2
    shall9 = shall.replace("ИТР — 8 чел.", "ИТР — 9 чел.")
    assert not V._project_context_confirms("П", "9", "chel", "9", shall9, "2")         # 9 — это ПК 1
    assert V._project_context_confirms("П", "9", "chel", "9", shall9, "1")
    assert not V._project_context_confirms("П", "8", "chel", "8", "Расстояние 8 чел.", "2")   # другое окружение


# ─────────────── B6: показатели чужого ПК ───────────────
PP = {"1": {"length_route": {"value": "7.3", "unit": "км"}, "workers": {"value": "82", "unit": "чел."},
            "duration": {"value": "10", "unit": "мес."}},
      "2": {"length_route": {"value": "5.92", "unit": "км", "alts": [{"value": "6.35"}]},
            "workers": {"value": "75", "unit": "чел."}, "duration": {"value": "9.5", "unit": "мес."}},
      "3": {"length_route": {"value": "3.82705", "unit": "км", "alts": [{"value": "3.397"}]},
            "workers": {"value": "48", "unit": "чел."}, "duration": {"value": "8", "unit": "мес."}}}


def test_b6_meaning_and_own_alternates():
    from pmoos.pipeline import volumes as V
    # №73: длина ручья и расстояния — не показатель ПК
    t = ("В соответствии с п. 4 ст. 65 водоохранная зона ручья без названия протяженностью менее 10 км "
         "устанавливается в размере 50 м. Полигон расположен в 10 км от д. Новоселье.")
    assert V.foreign_pk_values(t, "2", PP) == []
    # №4: 3,397 км по ПОС — собственное (расхождение) значение ПК 3, не чужое
    assert V.foreign_pk_values("Протяжённость трассы составляет 3,82705 км (по ПОС — 3,397 км).", "3", PP) == []
    assert V.foreign_pk_values("Протяжённость участка 3,397 км.", "3", PP) == []
    # явный смысл + значение другого ПК — флаг
    got = V.foreign_pk_values("Продолжительность строительства 10 мес., численность работающих 82 чел.", "3", PP)
    assert any("ПК 1" in x and "10" in x for x in got) and any("82" in x for x in got)
    # «82 чел.» без смысла численности работающих (население) — не флаг
    assert V.foreign_pk_values("Население д. Новоселье 82 чел.", "3", PP) == []


def test_b6_summary_shall_goes_to_volumes_without_own_edit():
    from pmoos.pipeline import volumes as V
    summ = ("Исходные данные: протяжённость трассы ПК 1 — 7,3 км, ПК 2 — 5,92 км; численность работающих "
            "ПК 1 — 82 чел., ПК 2 — 75 чел.")
    a = {"target_volumes": ["6.1", "6.2"], "edit_shall": summ, "volume_edits": {
        "6.1": {"edit_shall": "Протяжённость трассы — 7,3 км; численность работающих — 82 чел."},
        "6.2": {"edit_shall": "Протяжённость трассы — 5,92 км; численность работающих — 75 чел."}}}
    # №70: правки по томам есть — сводное поле в тома не идёт, флаг не нужен
    assert V.foreign_pk_flags(a, PP) == []
    # правки по тому 6.2 нет — сводное уйдёт в него: показатели ПК 1 в томе ПК 2
    b = dict(a, volume_edits={"6.1": a["volume_edits"]["6.1"]})
    got = V.foreign_pk_flags(b, PP)
    assert got and all(x.startswith("том 6.2:") for x in got) and any("7.3" in x for x in got)
    # правка по тому ссылается на общее поле — тоже уходит сводное
    c = dict(a, volume_edits={"6.1": a["volume_edits"]["6.1"], "6.2": {"edit_shall": "см. поле edit_shall"}})
    assert any(x.startswith("том 6.2:") for x in V.foreign_pk_flags(c, PP))
    # одно-томовый ответ — как раньше
    assert V.foreign_pk_flags({"target_volumes": ["6.2"], "edit_shall": "Численность работающих 82 чел."}, PP)


# ─────────────── доработка после перекрёстной проверки Т8 (F1, F3, F4, F5, R2, R3, R4, R5) ───────────────
def test_f1_expert_edits_only_shall_prefix_recomputed():
    from pmoos.pipeline.block1_answers import recheck_overclaim
    a = {"number": "5", "answer": "Уточнено: указаны показатели.", "correction": "", "edit_was": "", "edit_shall": "",
         "status": "accepted"}
    assert recheck_overclaim(a) and a["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА")
    # эксперт заполнил только «стало» (edit_answer: user_answer = копия ответа, в списке — только «стало»):
    # ответ остаётся ответом ИИ — приставка с устаревшей причиной снимается, копия идёт вслед за ответом
    a.update(status="edited", user_answer=a["answer"], expert_fields=["edit_shall"],
             edit_shall="Выбросы от автотранспорта учтены в расчёте рассеивания и приведены в таблице 3 тома.")
    assert recheck_overclaim(a)
    assert a["answer_overclaims"] is False and a["answer"] == "Уточнено: указаны показатели."
    assert a["user_answer"] == a["answer"]
    # свой текст решения эксперта (user_answer ≠ answer) программа не переписывает
    b = {"number": "6", "answer": "Сведения внесены.", "user_answer": "Мой ответ: сведения внесены в п. 2.", "edit_shall": "",
         "status": "accepted"}
    recheck_overclaim(b)
    assert b["answer"] == "Сведения внесены." and b["user_answer"].startswith("Мой ответ") and b["answer_overclaims"] is False


def test_f1_expert_shall_numbers_and_calc_task_do_not_hold_prefix():
    from pmoos.pipeline.block1_answers import overclaim_reason
    a = {"answer": "Высота уточнена.", "edit_was": "", "was_verified": False, "calc_task": "Пересчитать рассеивание",
         "edit_shall": "Высота источника 6001 принята 7 м по паспорту оборудования.", "unsupported_numbers": ["7 м"]}
    assert overclaim_reason(a)                                     # «стало» ИИ: расчёт и число без источника
    e = dict(a, status="edited", expert_fields=["edit_shall"])
    assert overclaim_reason(e) == ""                               # «стало» эксперта — его решение
    # но заглушки в «стало» эксперта — по-прежнему незавершённая правка
    assert "заполнить" in overclaim_reason(dict(e, edit_shall="Высота источника 6001 — ____ м."))


@pytest.mark.parametrize("answer,extra", [
    ("Замечание учтено ранее: в п. 3.1 тома 6.1 сведения уже приведены, правка не требуется.", {}),
    ("Расчёт выполнен в томе 6.2 (табл. 4), дополнительных изменений не требуется.", {}),
    ("Пояснение: площадка находится вне водоохранной зоны, что указано в п. 2.4.", {}),
])
def test_f3_explanation_without_edit_gets_no_prefix(answer, extra):
    from pmoos.pipeline.block1_answers import overclaim_reason, recheck_overclaim
    a = dict({"number": "1", "answer": answer, "correction": "", "edit_was": "", "edit_shall": "", "status": "accepted"},
             **extra)
    assert overclaim_reason(a) == ""
    # приставка, поставленная раньше прежним правилом, снимается
    b = dict(a, answer="ПРАВКА НЕ ЗАВЕРШЕНА — требуется: составить текст правки — «стало» пустое. После получения "
                       "данных правка вносится в: место уточнить.\nЧерновик ответа: " + answer, answer_overclaims=True)
    recheck_overclaim(b)
    assert b["answer"] == answer and b["answer_overclaims"] is False


def test_f3_claims_and_promises_still_get_prefix():
    from pmoos.pipeline.block1_answers import overclaim_reason
    # «внесены» + «дополнительных изменений не требуется» при пустом «стало» — заявление о внесённой правке
    assert overclaim_reason({"answer": "В п. 5.7 внесены сведения о вывозе, дополнительных изменений не требуется.",
                             "edit_shall": ""})
    assert overclaim_reason({"answer": "Данные будут внесены после получения справки.", "edit_shall": ""})
    # расчётное замечание пояснением не закрывается
    assert overclaim_reason({"answer": "Расчёт выполнен, изменений не требуется.", "edit_shall": "",
                             "calc_task": "Пересчитать"})
    # есть место и описание правки — правка планировалась, а «стало» пустое
    assert overclaim_reason({"answer": "Расстояние указано в п. 2.4.", "edit_shall": "", "edit_location": "Том 6.1, п. 2.4",
                             "correction": "Указание расстояния до водоохранной зоны"})
    # «стало» = текст тома, но ответ прямо говорит, что правка не нужна, — пояснение
    assert overclaim_reason({"answer": "Сведения уже приведены в п. 2.1.4, изменения не требуются.", "edit_shall": "т",
                             "no_change": True}) == ""
    assert overclaim_reason({"answer": "Уточнена категория земель.", "edit_shall": "т", "no_change": True})


def test_f4_r4_units():
    from pmoos.pipeline import volumes as V
    assert V.unsupported_numbers("Расстояние 5 т.е. по оси, т.д.", "") == []         # «т.е.» — не тонны
    assert V.unsupported_numbers("Масса отходов 5 т.", "") == ["5 т"]
    assert V.unsupported_numbers("Около 12 т. е. по оси", "") == ["12"]               # число без единицы «т»
    # «дней» — те же сутки: проверяется и подтверждается «сутками»
    assert V.unsupported_numbers("Срок накопления 5 дней.", "") == ["5 дней"]
    assert V.unsupported_numbers("Срок накопления 5 дней.", "накопление не более 5 суток") == []
    assert V.unsupported_numbers("контроль 4 раза в год", "") == []                  # «раз» — не единица (осознанно)


def test_f5_pk_labels_and_duration():
    from pmoos.pipeline import volumes as V
    pp = {"1": {"length_route": {"value": "4.5", "unit": "км"}, "workers": {"value": "82", "unit": "чел."},
                "duration": {"value": "12", "unit": "мес."}},
          "2": {"length_route": {"value": "3.2", "unit": "км"}, "workers": {"value": "60", "unit": "чел."},
                "duration": {"value": "10", "unit": "мес."}}}
    # явные метки ПК: своё значение и обоснованное упоминание чужого
    assert V.foreign_pk_values("Всего работающих 82 чел. (ПК 1) и 60 чел. (ПК 2).", "2", pp) == []
    assert V.foreign_pk_values("Численность работающих: ПК 1 — 82 чел., ПК 2 — 60 чел.", "2", pp) == []
    assert V.foreign_pk_values("Протяжённость участка 4,5 км (ПК 1).", "2", pp) == []
    # метка своего ПК у чужого значения — подмена
    assert V.foreign_pk_values("Численность работающих 82 чел. (II пусковой комплекс).", "2", pp)
    # без метки — как раньше
    assert V.foreign_pk_values("Максимальная численность работающих составляет 82 чел.", "2", pp)
    # «в течение» — срок, только если сказано, чего; накопление отходов — не срок строительства
    assert V.foreign_pk_values("Строительство ведётся в течение 12 месяцев.", "2", pp)
    assert V.foreign_pk_values("Хранение в течение 12 месяцев.", "2", pp) == []
    assert V.foreign_pk_values("Накопление отходов осуществляется на срок не более 12 месяцев.", "2", pp) == []
    # сводное «стало» (в несколько томов): метки не оправдывают показатели других ПК
    assert V.foreign_pk_values("Работающих 82 чел. (ПК 1) и 60 чел. (ПК 2).", "2", pp, own_ok=False)


def test_r2_claimed_references_must_be_in_shall():
    from pmoos.pipeline.block1_answers import overclaim_reason
    base = {"edit_was": "Таблица 3.33. Результаты расчетов уровня шума.", "was_verified": True,
            "edit_shall": "Таблица 3.33. Результаты расчетов уровня шума одновременной работы техники: La сумм 53 дБА."}
    # №9: заявлены ссылки на технологические карты и ведомости — в «стало» их нет
    a = dict(base, answer="Указанные таблицы дополнены ссылками на технологические карты и ведомости объемов работ.")
    assert "ссылки" in overclaim_reason(a) and "технологические карты" in overclaim_reason(a)
    # ссылка в «стало» есть — правка готова
    b = dict(a, edit_shall=base["edit_shall"] + " Исходные данные — ведомости объемов работ ВР1-ВР3 (Том 5.1.1.1).")
    assert overclaim_reason(b) == ""
    # общие названия («проектную документацию и нормативы», №73) не проверяются; обещание — не заявление
    assert overclaim_reason(dict(base, answer="Внесены ссылки на проектную документацию и нормативы.")) == ""
    assert overclaim_reason(dict(base, answer="Уточнены таблицы; ссылки на технологические карты не внесены.")) == ""


def test_r3_legacy_edit_keeps_number_protection(tmp_path, monkeypatch):
    from pmoos.pipeline import volumes as V
    texts = {"6.1": "Таблица параметров источников. Высота источника 6001 составляет 5 м. Прочий текст тома."}
    # правлен до v0.56 (status «edited», списка полей нет): чей «стало» — неизвестно, защита как раньше
    a = _calc_answer(status="edited", user_answer="Требуется пересчёт рассеивания.")
    assert V._expert_field(a, "answer") and not V._expert_field(a, "edit_shall")
    V._reflag("Т8r3", [a], texts)
    assert a["calc_numbers"] == ["0.2"] and a["shall_unverified"] is True
    # повторное сохранение такого ответа в форме: экспертным становится ответ и то, что эксперт изменил сейчас
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.pipeline.block1_answers import edit_answer
    pp = project_paths("Т8r3")
    pp["answers"].write_text(json.dumps({"answers": [_calc_answer(status="edited")]}, ensure_ascii=False),
                             encoding="utf-8")
    r = edit_answer("Т8r3", "14", {"answer": "Требуется пересчёт рассеивания.",
                                   "edit_shall": "Высота источника 6001 принята 0,2 м."})
    assert r["expert_fields"] == ["answer"]


@pytest.mark.parametrize("text,calc", [
    ("Подтвердить расчётом размер санитарно-защитной зоны.", True),
    ("Обосновать расчетом принятые значения выбросов от ДЭС.", True),
    ("Подтвердить расчет выбросов от стоянки техники.", True),
    ("Обосновать принятую в расчете рассеивания высоту источников.", False),     # обоснование принятого значения
])
def test_r5_confirm_by_calculation_is_calc(text, calc):
    from pmoos.pipeline.block1_answers import _classify_remark
    assert (_classify_remark(text) == "Перерасчёт") is calc, _classify_remark(text)


# ─────────────── доработка 13.11 (после перекрёстной проверки волны 1 и остаток приёмки Т8) ───────────────
_PFX = "ПРАВКА НЕ ЗАВЕРШЕНА"


def test_d13_program_prefix_in_expert_answer_follows_state():
    """Т8, доработка 13.11, п.1: приставку ставила программа («…\\nЧерновик ответа: …»); эксперт правил ответ и
    «стало», а приставку оставил — причины нет: программа снимает СВОЮ приставку (остаётся черновик эксперта)
    и флаг; причина есть — текст причины обновляется; эксперт переписал ответ без приставки — его текст."""
    from pmoos.pipeline.block1_answers import recheck_overclaim
    a = {"number": "5", "answer": "Уточнено значение высоты источника.", "correction": "", "edit_was": "",
         "edit_shall": "", "status": "accepted"}
    recheck_overclaim(a)
    assert a["answer"].startswith(_PFX) and "«стало» пустое" in a["answer"] and a["answer_overclaims"]
    # эксперт поправил черновик под приставкой и заполнил «стало» (в списке — ответ и «стало»)
    t = a["answer"].replace("источника.", "источника 6001.")
    e = dict(a, status="edited", expert_fields=["answer", "edit_shall"], answer=t, user_answer=t,
             edit_shall="Высота источника 6001 составляет 5 м (паспорт ДЭС, Том 5.1.2, стр. 40).")
    assert recheck_overclaim(e)
    assert e["answer"] == "Уточнено значение высоты источника 6001." and e["answer_overclaims"] is False
    assert e["user_answer"] == e["answer"] and "overclaim_reason" not in e
    # причина ещё действует, но другая (заглушка вместо пустого «стало») — текст причины обновлён
    f = dict(e, answer=t, user_answer=t, edit_shall="Высота источника 6001 составляет ____ м.")
    recheck_overclaim(f)
    assert f["answer_overclaims"] and "заполнить поля" in f["answer"] and "«стало» пустое" not in f["answer"]
    assert f["answer"].endswith("Черновик ответа: Уточнено значение высоты источника 6001.")
    assert "заполнить поля" in f["overclaim_reason"]
    # эксперт переписал ответ сам, без приставки, — текст не трогаем, флаг по тексту (снят)
    g = dict(e, answer="Высота уточнена по паспорту.", user_answer="Высота уточнена по паспорту.", edit_shall="",
             answer_overclaims=True)
    recheck_overclaim(g)
    assert g["answer"] == "Высота уточнена по паспорту." and g["answer_overclaims"] is False
    # свой текст решения эксперта (user_answer ≠ answer, CLI «--edit»): ведётся приставка в НЁМ, ответ ИИ не трогаем
    h = {"number": "8", "answer": "Справки заменены.", "status": "edited", "edit_shall": "", "edit_was": "",
         "user_answer": "ПРАВКА НЕ ЗАВЕРШЕНА — требуется: x.\nЧерновик ответа: Справки ЦГМС заменены."}
    recheck_overclaim(h)
    assert h["answer"] == "Справки заменены." and h["answer_overclaims"]
    assert "«стало» пустое" in h["user_answer"] and h["user_answer"].endswith("Справки ЦГМС заменены.")


def test_d13_generic_words_for_specific_demand():
    """п.2 (Б-Т8-1, №42): замечание требует КОНКРЕТНОЙ информации о местах, «стало» отвечает «направляются на
    специализированные предприятия» без названия/адреса, ответ заявляет «представлена информация» → приставка."""
    from pmoos.pipeline.block1_answers import overclaim_reason
    remark = ("Указать адресное положение полигона ТБО. Представить конкретную информацию о местах повторного "
              "использования, обезвреживания образующихся строительных отходов.")
    shall = ("Полигон ТБО расположен по адресу: Псковская область, Себежский район, восточнее д. Новоселье. "
             "Строительные отходы, содержащие компоненты, захоронение которых запрещается, направляются на "
             "специализированные предприятия для повторного использования и обезвреживания.")
    a = {"remark": remark, "edit_shall": shall, "edit_was": "Временное накопление отходов.", "was_verified": True,
         "answer": "Уточнено адресное положение полигона. Также представлена информация о местах повторного "
                   "использования и обезвреживания строительных отходов."}
    r = overclaim_reason(a)
    assert "конкретные места" in r and "специализированные предприятия" in r
    # названо предприятие — правка конкретная
    named = shall.replace("специализированные предприятия", "специализированное предприятие ООО «ЭкоТранс» (г. Псков)")
    assert overclaim_reason(dict(a, edit_shall=named)) == ""
    # замечание конкретики не требует — общие слова не причина (№6, 18, 40, 43 прогона 6)
    assert overclaim_reason(dict(a, remark="Указать адресное положение полигона ТБО.")) == ""
    # «стало» написал эксперт — его решение
    assert overclaim_reason(dict(a, status="edited", expert_fields=["edit_shall"])) == ""


def test_d13_pickets_are_values():
    """п.5 (Б-Т8-5, №27): пикетаж — одно значение; «км 41+120» нет ни в контексте, ни в томе, ни в базе — пометка
    (метка начинается с метров: пометка в сдаточных встаёт после всего пикета); «км 35+200» есть в томе."""
    from pmoos.pipeline import volumes as V
    shall = ("Согласно проектным решениям протяженность реконструируемого участка составляет 5,92 км "
             "(участок км 35+200 – км 41+120), ширина обочины – 1,5 м.")
    assert V.unsupported_numbers(shall, "участок км 35+200 – км 52+000; 5,92 км; 1,5 м") == ["120 (пикетаж км 41+120)"]
    # запись с нулями и без пробелов — тот же пикет; ПК-пикеты без приставки у второго
    assert V.unsupported_numbers("Участок ПК 136+50 – 170+47,06.", "ПК136+50,00 и ПК 170+47.06") == []
    assert V.unsupported_numbers("Участок ПК 136+50 – 170+47,06.", "ПК 136+50") == ["47,06 (пикетаж 170+47,06)"]
    # сумма в формуле — не пикет
    assert not any("пикетаж" in x for x in V.unsupported_numbers("Итого 2+3 машины, 10 + 20", ""))
    # перепроверка: том-адресат подтверждает «35+200», «41+120» остаётся с пометкой
    texts = {"6.2": "Реконструкция автомобильной дороги на участке км 35+200 – км 52+000. Протяженность 6350 м, "
                    "ширина обочины 1,5 м. Начало участка ПК 2 — км 42+264,5."}
    a = {"number": "27", "target_volumes": ["6.2"], "remark": "Уточнить протяженность участка.",
         "edit_was": "Протяженность 6350 м, ширина обочины 1,5 м.", "edit_shall": shall,
         "answer": "Уточнена протяженность участка.", "correction": "", "status": "accepted", "sources": [],
         "retrieved_sources": [], "requires_docs": True}
    V._reflag("Т8d13pk", [a], texts)
    assert [x for x in a["unsupported_numbers"] if "пикетаж" in x] == ["120 (пикетаж км 41+120)"]
    b = dict(a, edit_shall=shall.replace("км 41+120", "км 42+264,5"), unsupported_numbers=[])
    V._reflag("Т8d13pk", [b], texts)
    assert not any("пикетаж" in x for x in b["unsupported_numbers"])


def test_d13_single_digit_with_unit_or_label():
    """п.5 (Б-Т8-5, №28): «служащие — 2 чел., МОП — 2 чел., смена — 50 чел.» при ПОС «3 / 1, смена 52» —
    помечаются; подпись без единицы («служащих — 2», «МОП: 2.») — проверяется рядом с той же подписью; номера
    списка, классы, отрицательные значения таблиц — не подпись."""
    from pmoos.pipeline import volumes as V
    pos = "рабочие — 63 чел., ИТР — 8 чел., служащие — 3 чел., МОП — 1 чел.; в наиболее многочисленную смену — 52 чел."
    shall = ("Максимальное количество работающих 75 человек: рабочие — 63 чел., ИТР — 8 чел., служащие — 2 чел., "
             "МОП — 2 чел. Количество рабочих в наиболее многочисленную смену — 50 чел.")
    assert V.unsupported_numbers(shall, pos + " 75 человек") == ["2 чел", "50 чел"]
    assert V.unsupported_numbers("Служащих — 2, МОП: 2.", pos) == ["2 (Служащих — 2)", "2 (МОП — 2)"]
    assert V.unsupported_numbers("Служащих — 3, МОП: 1.", pos) == []
    # «2» в контексте есть, но не у подписи — не подтверждает
    assert V.unsupported_numbers("служащих — 2", "служащие — 3 чел.; таблица 2; ПК 2") == ["2 (служащих — 2)"]
    assert V.unsupported_numbers("Виды отходов:\n1. Отходы грунта; класс опасности — 4; категория: 3; "
                                 "dLсниж, дБА -2; ПК — 2", "") == []
    # номер пункта в «Задании расчётчику» (реальные №10, №41) — не значение; скобка вокруг подписи — значение
    assert V.unsupported_numbers("Для расчётов использовать: 1) Методика; требуется: 1. Определить объём", "") == []
    assert V.unsupported_numbers("Численность (служащих — 2).", "") == ["2 (служащих — 2)"]
    # перепроверка: том подтверждает число у той же подписи
    texts = {"6.2": "Численность: служащие — 2 чел. (по штатному расписанию)."}
    a = {"number": "28", "target_volumes": ["6.2"], "remark": "Уточнить количество строителей.", "edit_was": "",
         "edit_shall": "Служащих — 2, ИТР — 8.", "answer": "Уточнено.", "correction": "", "status": "accepted",
         "sources": [], "retrieved_sources": []}
    V._reflag("Т8d13lb", [a], texts)
    assert not any("Служащих" in x for x in a["unsupported_numbers"])
    b = dict(a, edit_shall="МОП — 4, служащих — 2.", unsupported_numbers=[])
    V._reflag("Т8d13lb", [b], texts)
    assert "4 (МОП — 4)" in b["unsupported_numbers"]


def test_d13_r3_cli_edit_without_list():
    """п.4 (R3): правка без списка полей — экспертным считается только то, что можно определить: свой текст
    решения (CLI «--edit»: user_answer ≠ answer) — ответ эксперта; «стало» — нет (защита от чисел ИИ остаётся)."""
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline.block1_answers import _expert_answer
    a = _calc_answer(status="edited", user_answer="Мой ответ: высота принята по паспорту.")
    assert _expert_answer(a) and not V._expert_field(a, "edit_shall")
    texts = {"6.1": "Таблица параметров источников. Высота источника 6001 составляет 5 м."}
    V._reflag("Т8d13r3", [a], texts)
    assert a["shall_unverified"] is True and a["user_answer"].startswith("Мой ответ")


def test_d13_edit_answer_shall_only_drops_stale_prefix(tmp_path, monkeypatch):
    """п.1 сквозной: форма присылает ВСЕ поля, эксперт изменил только «стало» (ответ с приставкой программы не
    трогал) → после edit_answer приставка с устаревшей причиной «стало» пустое» снята, флаг снят, копия ответа
    (user_answer, по ней печатаются сдаточные) — без приставки."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.pipeline.block1_answers import edit_answer, recheck_overclaim
    pp = project_paths("Т8d13ред")
    (pp["root"] / "corr_sources").mkdir(parents=True, exist_ok=True)
    d = Document()
    d.add_paragraph("Раздел 5. Отходы вывозятся по договору. Прочий текст тома.")
    d.save(str(pp["root"] / "corr_sources" / "Раздел ПД №6_ООС_том 6.1.docx"))
    a = {"number": "15", "target_volumes": ["6.1"], "remark": "Уточнить сведения о вывозе отходов.",
         "answer": "Уточнены сведения о вывозе отходов.", "correction": "", "edit_was": "", "edit_shall": "",
         "edit_location": "Том 6.1, п. 5", "missing_data": "", "attachments": [], "status": "accepted",
         "sources": [], "retrieved_sources": []}
    recheck_overclaim(a)
    assert a["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА") and "«стало» пустое" in a["answer"]
    pp["answers"].write_text(json.dumps({"answers": [a]}, ensure_ascii=False), encoding="utf-8")
    r = edit_answer("Т8d13ред", "15", {"answer": a["answer"], "edit_was": "", "edit_location": "Том 6.1, п. 5",
                                       "missing_data": "", "attachments": "",
                                       "edit_shall": "Отходы IV класса вывозятся ежедневно в закрытых контейнерах."})
    assert r["expert_fields"] == ["edit_shall"]
    assert r["answer"] == "Уточнены сведения о вывозе отходов." and r["answer_overclaims"] is False
    assert r["user_answer"] == r["answer"]
