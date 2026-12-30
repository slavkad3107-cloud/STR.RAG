"""v0.56 (Т8, исправление дефектов приёмки корректировки томов): docx_writer + pdf_patch.

Синтетика: маленькие тома через python-docx в tmp_path и словари ответов — без моделей и сети.
Номера A1…A14 — пункты отчёта Т8 (ревизия кода и проверка корректировки прогона 14)."""
from __future__ import annotations

import json

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "


def _paras(path):
    from docx import Document
    return [p.text for p in Document(str(path)).paragraphs]


def _comments(path) -> list[str]:
    from docx import Document
    return [c.text for c in Document(str(path)).comments]


def _project(tmp_path, monkeypatch, name, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths(name)
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


# ───────────── A1(а): заявление о сделанной работе / служебный текст в «стало» ─────────────
def test_a1_claim_detector_real_cases_and_volume_text():
    from pmoos.output import docx_writer as DW
    claims = [
        ("В разделе ПМООС (Том 6.2, п.5.7; п.5.8) добавлено описание обращения с отходами ЛОС.", False),   # 6.2 №45
        ("В расчете количества отходов (том 6.1, п.5.7, п.5.8) уточняются марка и количество светильников.", True),  # 6.1 №21
        ("В разделе ПМООС уточнено максимальное количество работающих на строительной площадке.", False),   # 6.3 №51
        ("В соответствии с постановлением № 206 проведена оценка ущерба водным биоресурсам. "
         "Расчет размера вреда выполнен согласно Методике.", False),                                    # 6.2 №46
        ("Расчёт выполнен с использованием программы «АТП-Эколог» (версия 3.10.20).", True),            # 6.1 №13, 6.3 №58
        ("В проектную документацию внесены актуальные письма и справки.", False),
        ("Перечень отходов будет представлен в таблице 5.10 после получения ведомостей.", True),
        ("Изменения внесены в соответствии с замечанием экспертизы.", False),
    ]
    for text, calc in claims:
        assert DW._claim_text(text, calc), text
    volume_text = [
        ("Расчёт рассеивания выполнен по программе УПРЗА «Эколог» (версия 4.70).", False),   # обычный текст тома
        ("Расчёт рассеивания выполнен по программе УПРЗА «Эколог». Максимальная концентрация составляет 0,3 ПДК.", True),
        ("В таблице 3.2 учтены фоновые концентрации загрязняющих веществ.", False),
        ("В приложении 3.1 приведены расчёты выбросов.", False),
        ("Сведения о зонах с особым режимом приведены в томе 1.2 (ИРД).", False),
        ("Проведена оценка воздействия: концентрации не превышают 0,1 ПДК.", False),
        ("Отчёт о производственном контроле будет представлен в Росприроднадзор ежегодно.", False),
        ("Исходные данные приняты с учётом проектных решений раздела 717/14/15-П-2/ПОС1.", False),
        ("Согласно данным раздела ПОС (Том 5.1.3, стр. 100), численность составляет 48 человек.", False),
        # ссылка внутрь текста (приложение/таблица) — описание содержания тома (доработка 13.11; 6.3 №60 уходит
        # вручную по «ПРАВКА НЕ ЗАВЕРШЕНА»)
        ("В приложение 6 включены актуальные письма/справки о зонах с особым режимом природопользования.", False),
    ]
    for text, calc in volume_text:
        assert DW._claim_text(text, calc) == "", text
    # расчётное замечание: «расчёт выполнен» без результата — заявление (различаем по замечанию)
    assert DW._claim_text("Расчёт рассеивания выполнен по программе УПРЗА «Эколог» (версия 4.70).", True)
    assert DW._calc_real("Пересчитать выбросы") and not DW._calc_real("Нет расчётных задач; требуется уточнение")
    assert not DW._calc_real("") and not DW._calc_real("Расчёт не требуется")


def test_a1_stamp_detector():
    from pmoos.output import docx_writer as DW
    assert DW._stamp_text("717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата . . . . 11 Приложение А")
    assert DW._stamp_text("Изм. Кол.уч. Лист № док. Подп. Дата")
    for t in ("см. Лист 3, 4 графической части", "Дата отбора проб 12.03.2025",
              "по решениям раздела 717/14/15-П-2/ПОС1 Лист 5 таблица"):
        assert DW._stamp_text(t) == "", t
    for t in ("стр. 81", "717/14/15-П-2/ООС", "Лист", "Кол.уч Лист № док.", "Подп.", "Дата", ".", ". . ."):
        assert DW._stamp_line(t), t
    assert not DW._stamp_line("Временное накопление отходов") and not DW._stamp_line("80")
    assert DW._page_num_line("80") and not DW._page_num_line("80 м")


def _doc_57():
    from docx import Document
    d = Document()
    d.add_paragraph("5.6. Отходы строительства")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph("5.7. Виды и количество отходов проектируемого объекта в период эксплуатации")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph("Отходы от уборки полосы отвода передаются специализированной организации по договору.")
    for _ in range(2):
        d.add_paragraph(LONG)
    return d


def _ans(num, shall, **kw):
    a = {"number": num, "status": "accepted", "remark": "Уточнить сведения об отходах эксплуатации",
         "edit_location": "Том 6.1, п. 5.7", "edit_was": "", "edit_shall": shall, "attachments": []}
    a.update(kw)
    return a


def test_a1_claims_go_manual_and_candidates_blocked(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    clean = "Светильники наружного освещения после замены сдаются на демеркуризацию в лицензированную организацию."
    answers = [
        _ans("45", "В разделе ПМООС (Том 6.2, п.5.7; п.5.8) добавлено описание обращения с отходами очистных сооружений."),
        _ans("1", clean),                                                   # чистое добавление — кандидат есть
        _ans("2", clean, answer_overclaims=True),
        _ans("3", clean, requires_docs=True),
        _ans("4", clean.replace("организацию", "организацию в 27 км от объекта"), unsupported_numbers=["27 км"]),
        _ans("5", clean, calc_task="Пересчитать количество отходов"),
        _ans("6", clean, unsupported_entities_shall=["лицензированную"]),
    ]
    plan, ix = DW.plan_corrections(_doc_57(), answers)
    by = {str(e["number"]): e for e in plan}
    assert by["45"]["mode"] == "manual" and "заявление о сделанной работе" in by["45"]["hint"]
    assert not by["45"].get("candidate")
    assert (by["1"].get("candidate") or {}).get("mode") == "insert"
    for n in ("2", "3", "4", "5", "6"):
        assert by[n]["mode"] == "manual" and not by[n].get("candidate"), (n, by[n].get("candidate"))
    assert "ПРАВКА НЕ ЗАВЕРШЕНА" in by["2"]["hint"]
    assert "расчётное замечание" in by["5"]["hint"]
    assert "документы" in by["3"].get("candidate_blocked", "") and "27 км" in by["4"].get("candidate_blocked", "")
    # место, принятое экспертом раньше, при неготовом содержании в том не идёт
    plan2, _ = DW.plan_corrections(_doc_57(), [dict(answers[3], _insert_after="5.7")])
    assert plan2[0]["mode"] == "manual" and "принято экспертом" in plan2[0]["hint"]
    plan3, _ = DW.plan_corrections(_doc_57(), [dict(answers[1], _insert_after="5.7")])
    assert plan3[0]["mode"] == "insert"


def test_a1_near_match_candidate_blocked_by_flags(monkeypatch):
    # ветка «Принять место» (похожее «было», 0,50–0,80): кандидат не предлагается при флагах ответа
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    was = "Отходы от уборки полосы отвода передаются специализированной организации на основании заключённого договора."
    shall = "Отходы от уборки полосы отвода передаются лицензированной организации по договору на обращение с отходами."
    base = _ans("7", shall, edit_was=was)
    plan, _ = DW.plan_corrections(_doc_57(), [base])
    assert plan[0]["mode"] == "manual" and plan[0].get("candidate"), plan[0].get("hint")
    plan, _ = DW.plan_corrections(_doc_57(), [dict(base, requires_docs=True)])
    assert not plan[0].get("candidate") and plan[0].get("candidate_blocked")


def test_a1_calc_remark_never_auto_and_stamp_shall(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    was = "Отходы от уборки полосы отвода передаются специализированной организации по договору."
    shall = "Отходы от уборки полосы отвода передаются специализированной организации по договору на вывоз."
    plan, _ = DW.plan_corrections(_doc_57(), [_ans("8", shall, edit_was=was)])
    assert plan[0]["mode"] == "replace"
    plan, _ = DW.plan_corrections(_doc_57(), [_ans("8", shall, edit_was=was, calc_task="Пересчитать количество отходов")])
    assert plan[0]["mode"] == "manual" and plan[0]["hint"].startswith("расчётное замечание: «стало» внести после расчёта")
    # «Нет расчётных задач…» в поле задания — не расчётное замечание (6.3 №66)
    plan, _ = DW.plan_corrections(_doc_57(), [_ans("8", shall, edit_was=was, calc_task="Нет расчётных задач; уточнить марку")])
    assert plan[0]["mode"] == "replace"
    stamp = "717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата . . . . 11 Приложение А Список сокращений"
    plan, _ = DW.plan_corrections(_doc_57(), [_ans("71", stamp, edit_was=was)])
    assert plan[0]["mode"] == "manual" and "штамп" in plan[0]["hint"] and not plan[0].get("candidate")


# ───────────── A2: номер норматива после даты акта ─────────────
def test_a2_normative_number_after_act_date_not_defused():
    from pmoos.output import docx_writer as DW
    for text, ent in (
            ("Ставки приведены в приложениях к Постановлению Правительства РФ от 31.05.2023 № 1043.", "№ 1043"),
            ("Класс опасности принят по приказу Минприроды России от 08.12.2020 № 1028.", "№ 1028"),
            ("Класс опасности принят по приказу Минприроды России от 08.12.2020 г. № 1028.", "№ 1028"),
            ("Ставки по Постановлению Правительства РФ № 1043 от 31.05.2023 применяются.", "№ 1043 от 31.05.2023")):
        t, defused, remaining = DW._defuse_requisites(text, [ent])
        assert remaining == [ent] and defused == [] and t == text, text
    # реквизит документа проекта (письмо) с датой перед номером — по-прежнему заглушка
    t, defused, remaining = DW._defuse_requisites("Фон принят по письму ЦГМС от 12.03.2025 № 4521.", ["№ 4521"])
    assert defused == ["№ 4521"] and "4521" not in t
    # «указанному…» — не «указ»: реквизит письма обезвреживается
    t, defused, _ = DW._defuse_requisites("согласно указанному письму от 12.03.2025 № 4521", ["№ 4521"])
    assert defused == ["№ 4521"]


# ───────────── A3: длинный номер в конце предложения ─────────────
def test_a3_long_number_before_sentence_end():
    from pmoos.output import docx_writer as DW
    assert "9876543210" in DW._novel_entities("Полигон включён в ГРРО под номером 9876543210.", "замечание о полигоне")
    assert "1234567" in DW._novel_entities("Лицензия 1234567, выдана Росприроднадзором.", "замечание")
    assert DW._LONGNUM_RX.search("лицензия 123456,78 руб.") is None      # десятичная дробь — не номер
    assert DW._LONGNUM_RX.search("реестр 1234567.8") is None


# ───────────── A4: заглушка только по границам ─────────────
def test_a4_defuse_by_boundaries():
    from pmoos.output import docx_writer as DW
    text = "Отходы размещаются на полигоне № 1234 и на площадке № 125."
    t, defused, remaining = DW._defuse_requisites(text, ["№ 12"])
    assert t == text and defused == [] and remaining == ["№ 12"]
    t, defused, _ = DW._defuse_requisites("полигон № 12, а не № 1234 и не № 125", ["№ 12"])
    assert t == "полигон ____ (уточнить), а не № 1234 и не № 125" and defused == ["№ 12"]
    # вложенная сущность снимается вместе с длинной (как раньше)
    t, defused, remaining = DW._defuse_requisites("Договор № Д‑001 от 20.04.2024 заключён",
                                                  ["№ Д‑001 от 20.04.2024", "Д‑001", "20.04.2024"])
    assert remaining == [] and "Д‑001" not in t


# ───────────── A5: «____ (уточнить)» — не поле расчётного шаблона ─────────────
def test_a5_placeholder_is_not_calc_field(monkeypatch):
    from pmoos.output import docx_writer as DW
    assert DW._CALC_FIELD_RX.search("Высота источника ____ м") is not None
    assert DW._CALC_FIELD_RX.search("программы ____ (уточнить) для расчёта") is None
    assert DW._CALC_FIELD_RX.search("программы ______ (уточнить)") is None
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    a = _ans("70", "Расчёт выполнен с использованием программного обеспечения «ЭкоСофт-Вент» по исходным данным ПОС.",
             calc_task="Пересчитать валовые выбросы", unsupported_entities_shall=["«ЭкоСофт-Вент»"],
             edit_was="Отходы от уборки полосы отвода передаются специализированной организации по договору.")
    plan, _ = DW.plan_corrections(_doc_57(), [a])
    assert plan[0]["mode"] == "manual" and "шаблон с полями" not in plan[0]["hint"]


# ───────────── A6: неподтверждённые числа в заменённом «стало» ─────────────
def test_a6_replacement_with_unsupported_numbers_is_warned(tmp_path, monkeypatch):
    from docx import Document
    from pmoos.output import docx_writer as DW
    d = Document()
    d.add_paragraph("5.11. Временное накопление отходов")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph("Строительные отходы вывозятся на полигон ТБО Себежского района по договору с оператором.")
    for _ in range(2):
        d.add_paragraph(LONG)
    src = tmp_path / "Том 6.2.docx"
    d.save(str(src))
    _project(tmp_path, monkeypatch, "A6", [
        {"number": "42", "status": "accepted", "remark": "Указать полигон ТБО для размещения отходов",
         "edit_location": "Том 6.2, п. 5.11",
         "edit_was": "Строительные отходы вывозятся на полигон ТБО Себежского района по договору с оператором.",
         "edit_shall": "Строительные отходы вывозятся на полигон ТБО Себежского района, расположенный восточнее "
                       "д. Новоселье, 500 м; удалённость от объекта 27 км.",
         "unsupported_numbers": ["500 м", "27 км", "99 т"], "attachments": []}])
    outs, failed = DW.write_corrected_volumes("A6", [str(src)])
    assert outs and not failed
    rows = {r["number"]: r for r in DW.last_report("A6")["volumes"][0]["rows"]}
    st = rows["42"]["status"]
    assert st.startswith("⚠ заменено — проверить числа") and "500 м" in st and "27 км" in st and "99 т" not in st
    assert "удалённость от объекта 27 км" in "\n".join(_paras(outs[0]))      # замена не заблокирована
    # предупреждение уходит и в PDF (второй проход annotate_pdf берёт «⚠»-статусы)
    plan, ix = DW.plan_corrections(Document(str(src)), [
        {"number": "42", "remark": "Указать полигон", "edit_location": "Том 6.2, п. 5.11",
         "edit_was": "Строительные отходы вывозятся на полигон ТБО Себежского района по договору с оператором.",
         "edit_shall": "Строительные отходы вывозятся на полигон ТБО Себежского района, 27 км.",
         "unsupported_numbers": ["27 км"]}])
    items = DW._pdf_items(plan, ix, {"42": rows["42"]["status"]})
    assert items[0]["warn"].startswith("⚠ заменено — проверить числа")


# ───────────── A7: разные числа — не «то же самое» ─────────────
def test_a7_same_text_respects_numbers():
    from pmoos.output import docx_writer as DW
    a = "Продолжительность строительства составляет 10 месяцев с учётом подготовительного периода работ на объекте."
    assert not DW._same_text(a, a.replace("10 месяцев", "8 месяцев"))
    b = "Ставки платы приняты по постановлению Правительства РФ № 913 с учётом коэффициентов индексации на текущий год."
    assert not DW._same_text(b, b.replace("№ 913", "№ 1043"))
    assert not DW._same_text("Глубина 1,5 м.", "Глубина 15 м.")
    assert DW._same_text("Категория земель — земли населённых пунктов.", "Категория земель – земли населенных пунктов")
    # номер листа отдельной строкой в цитате из PDF — не содержание
    assert DW._same_text("80 \nВременное накопление отходов организовано на площадке с твёрдым покрытием.",
                         "Временное накопление отходов организовано на площадке с твёрдым покрытием.")


# ───────────── A8: указание исполнителю в ручной записи ─────────────
def test_a8_instruction_kept_when_row_goes_manual(tmp_path, monkeypatch):
    from docx import Document
    from pmoos.output import docx_writer as DW
    d = _doc_57()
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    _project(tmp_path, monkeypatch, "A8", [
        {"number": "48", "status": "accepted", "remark": "Уточнить учёт отходов", "edit_location": "Том 6.1, п. 5.7",
         "edit_was": "Отходы от уборки полосы отвода передаются специализированной организации по договору.",
         "edit_shall": "Отходы передаются специализированной организации согласно СП 999.1325800.2099. "
                       "Пересчитать плату за размещение отходов; результат указать в таблице 7.5.",
         "attachments": []}])
    outs, _ = DW.write_corrected_volumes("A8", [str(src)])
    aux = outs[0].with_name("Том 6.1_РУЧНЫЕ_ПРАВКИ.docx")
    txt = "\n".join(_paras(aux))
    assert "УКАЗАНИЕ ИСПОЛНИТЕЛЮ" in txt and "Пересчитать плату" in txt
    row = DW.last_report("A8")["volumes"][0]["rows"][0]
    assert row["status"] == "вручную" and "указание исполнителю" in row["note"] and "Пересчитать" in row["note"]


# ───────────── A9: служебный документ на A4 ─────────────
def test_a9_manual_doc_is_a4(tmp_path, monkeypatch):
    from docx import Document
    from docx.shared import Mm
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc_57().save(str(src))                     # у тома по умолчанию Letter, поля 25,4 мм
    _project(tmp_path, monkeypatch, "A9", [_ans("1", "Отходы вывозятся.", edit_was="такого текста в томе нет вообще совсем")])
    outs, _ = DW.write_corrected_volumes("A9", [str(src)])
    sec = Document(str(outs[0].with_name("Том 6.1_РУЧНЫЕ_ПРАВКИ.docx"))).sections[0]
    assert abs(sec.page_width - Mm(210)) < Mm(1) and abs(sec.page_height - Mm(297)) < Mm(1)
    vs = Document(str(src)).sections[0]                      # у тома — Letter
    assert abs(vs.page_width - Mm(210)) > Mm(3)
    assert sec.left_margin == vs.left_margin and sec.top_margin == vs.top_margin   # поля — как у первой секции тома
    aux = Document()
    vol = Document()
    vol.sections[0].left_margin = Mm(0)                      # невменяемые поля тома → 20/10/20/30
    DW._a4_like_volume(aux, vol)
    s0 = aux.sections[0]
    assert abs(s0.left_margin - Mm(30)) < Mm(1) and abs(s0.right_margin - Mm(10)) < Mm(1)
    assert abs(s0.top_margin - Mm(20)) < Mm(1)


# ───────────── A10: пустые абзацы и номер листа ─────────────
def _doc_page_break_42():
    from docx import Document
    d = Document()
    d.add_paragraph("5.11. Характеристика мест временного накопления отходов")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph("ванном предприятии.")
    for t in ("стр. 81", "717/14/15-П-2/ООС", "Лист", "80", "Изм", "Кол.уч Лист № док.", "Подп.", "Дата",
              ".", ".", ".", ".", "80",
              "Временное накопление и места временного накопления отходов организованы в соответ-",
              "ствии с СанПиН 2.1.3684-21 «Санитарно-эпидемиологические требования к содержанию террито-",
              "рий городских и сельских поселений».",
              "Характеристика мест временного накопления отходов (МВНО) приведена в таблице 5.11.",
              "стр. 82", "81", "Таблица 5.11."):
        d.add_paragraph(t)
    for _ in range(3):
        d.add_paragraph(LONG)
    return d


def test_a10_replace_drops_emptied_lines_and_keeps_sheet_number(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.2.docx"
    _doc_page_break_42().save(str(src))
    was = ("80 \nВременное накопление и места временного накопления отходов организованы в соответ-\nствии с СанПиН "
           "2.1.3684-21 «Санитарно-эпидемиологические требования к содержанию террито-\nрий городских и сельских "
           "поселений».\nХарактеристика мест временного накопления отходов (МВНО) приведена в таблице 5.11.")
    shall = ("Временное накопление и места временного накопления отходов организованы в соответствии с СанПиН 2.1.3684-21 "
             "«Санитарно-эпидемиологические требования к содержанию территорий городских и сельских поселений». "
             "Характеристика мест временного накопления отходов (МВНО) и нормативы их накопления приведены в таблице 5.11.")
    _project(tmp_path, monkeypatch, "A10", [
        {"number": "42", "status": "accepted", "remark": "Обосновать места временного накопления отходов",
         "edit_location": "Том 6.2, п. 5.11", "edit_was": was, "edit_shall": shall, "attachments": []}])
    from docx import Document
    plan, ix = DW.plan_corrections(Document(str(src)), json.loads(
        (tmp_path / "projects" / "A10" / "answers.json").read_text(encoding="utf-8"))["answers"])
    e = plan[0]
    assert e["mode"] == "replace", e.get("hint")
    assert ix.text[e["idx"]].startswith("Временное накопление"), "номер листа «80» не входит в окно"
    outs, failed = DW.write_corrected_volumes("A10", [str(src)])
    paras = _paras(outs[0])
    i = next(j for j, t in enumerate(paras) if "нормативы их накопления" in t)
    assert paras[i - 1] == "80" and paras[i + 1] == "стр. 82", paras[i - 2: i + 3]
    assert "" not in paras[i - 13: i + 3], "пустые абзацы на месте перенесённых строк"
    assert len(paras) == 1 + 3 + 1 + 13 + 1 + 3 + 3, len(paras)       # 4 строки «было» → 1 абзац
    rows = DW.last_report("A10")["volumes"][0]["rows"]
    assert rows[0]["status"] == "✓ заменено"


def test_a10_drop_only_plain_body_paragraphs():
    from docx import Document
    from pmoos.output import docx_writer as DW
    d = Document()
    p1 = d.add_paragraph("")
    cell_p = d.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
    p2 = d.add_paragraph("")
    from docx.oxml.ns import qn
    bm = p2._p.makeelement(qn("w:bookmarkStart"), {qn("w:id"): "1", qn("w:name"): "якорь"})
    p2._p.append(bm)
    p3 = d.add_paragraph("")
    p3.add_run().add_break(__import__("docx.enum.text", fromlist=["WD_BREAK"]).WD_BREAK.PAGE)
    assert DW._drop_if_empty(p1) is True
    assert DW._drop_if_empty(cell_p) is False and DW._drop_if_empty(p2) is False and DW._drop_if_empty(p3) is False
    assert DW._drop_if_empty(d.add_paragraph("текст")) is False


# ───────────── A11: одна фраза «было» в томе дважды ─────────────
def _doc_twice(second_tail: str = "В основном прилегающая территория свободна от застройки и представляет равнину.",
               second_end: str = ".", first_end: str = ".", first_tail: str = ""):
    from docx import Document
    d = Document()
    d.add_paragraph("1. Общие сведения")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph("Категория земель размещения трассы реконструкции – земли населенных пунктов, вид раз-")
    d.add_paragraph("решенного использования – сооружения транспорта, связи, инженерной инфраструктуры" + first_end)
    if first_tail:
        d.add_paragraph(first_tail)
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph("2.1.4. Характер землепользования района проектирования")
    d.add_paragraph("Категория земель размещения трассы реконструкции – земли населенных пунктов, вид раз-")
    d.add_paragraph("решенного использования – сооружения транспорта, связи, инженерной инфраструктуры" + second_end)
    d.add_paragraph(second_tail)
    for _ in range(3):
        d.add_paragraph(LONG)
    return d


_A11 = {"number": "7", "status": "accepted", "remark": "Уточнить категорию земель и вид разрешенного использования",
        "edit_location": "Том 6.1, п. 1, п. 2.1.4",
        "edit_was": "Категория земель размещения трассы реконструкции – земли населенных пунктов, вид разрешенного "
                    "использования – сооружения транспорта, связи, инженерной инфраструктуры.",
        "edit_shall": "Категория земель размещения трассы реконструкции – земли населенных пунктов и земли промышленности, "
                      "энергетики, транспорта, связи; вид разрешенного использования – сооружения транспорта, связи, "
                      "инженерной инфраструктуры.", "attachments": []}


def test_a11_all_occurrences_replaced(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc_twice().save(str(src))
    _project(tmp_path, monkeypatch, "A11", [dict(_A11)])
    outs, failed = DW.write_corrected_volumes("A11", [str(src)])
    paras = _paras(outs[0])
    joined = "\n".join(paras)
    assert joined.count("земли промышленности") == 2 and "решенного использования – сооружения транспорта, связи, " \
        "инженерной инфраструктуры." not in [p for p in paras]
    # Т9: вторым абзацем примечания — «было: …»; первая строка — метка правки
    assert [c.splitlines()[0] for c in _comments(outs[0])].count("изм. по замечанию №7") == 2 \
        and "[изм. по замечанию" not in joined
    assert paras.index("2.1.4. Характер землепользования района проектирования") > 0
    row = DW.last_report("A11")["volumes"][0]["rows"][0]
    assert row["status"] == "✓ заменено" and "во всех 2 местах" in row["note"]
    prev = DW.preview_corrections("A11", [str(src)])
    ch = prev["volumes"][0]["changes"][0]
    assert ch["places"] == 2 and "ещё 1 мест" in ch["placed"]


def test_a11_any_unsafe_occurrence_sends_whole_edit_manual(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    # в другом месте (п. 1) цитата обрывается внутри списка — хвост списка остался бы старым
    plan, _ = DW.plan_corrections(_doc_twice(first_end=";", first_tail="- земли иного специального назначения по данным ЕГРН."),
                                  [dict(_A11)])
    e = plan[0]
    assert e["mode"] == "manual" and "встречается в томе 2 раз" in e["hint"] and e.get("occurrences") == 2


def test_a11_pdf_annotates_each_replaced_place(tmp_path):
    import fitz
    from pmoos.output import pdf_patch as PP
    src = tmp_path / "tom.pdf"
    d = fitz.open()
    for i in range(3):
        p = d.new_page()
        p.insert_text((72, 80), f"Section {i + 1} general information about the road", fontsize=11)
        p.insert_text((72, 100), f"Context words for page number {i + 1} alpha beta" if i else "Intro words gamma delta", fontsize=11)
        if i in (0, 2):
            p.insert_text((72, 120), "Land category of the route is settlement land and transport use", fontsize=11)
    d.save(str(src))
    d.close()
    item = {"number": "7", "edit_was": "Land category of the route is settlement land and transport use",
            "edit_shall": "Land category is settlement and industry land", "edit_location": ""}
    rep = PP.annotate_pdf(src, [dict(item, occurrences=2)], tmp_path / "o1.pdf")
    assert rep["rows"][0]["pages"] == [1, 3]
    d2 = fitz.open(str(tmp_path / "o1.pdf"))
    assert [len([a for a in d2[i].annots() if a.type[1] == "Highlight"]) for i in range(3)] == [1, 0, 1]
    d2.close()
    # одно место в томе, два в PDF — выноска у того, чей контекст совпадает (а не у первого)
    ctx = [{"before": "Context words for page number 3 alpha beta", "after": ""}]
    rep = PP.annotate_pdf(src, [dict(item, contexts=ctx)], tmp_path / "o2.pdf")
    assert rep["rows"][0]["page"] == 3


# ───────────── A12: место «не по теме» и правка у похожего текста ─────────────
def test_a12_unreliable_place_goes_to_summary_and_similar_text_anchor(tmp_path):
    import fitz
    from pmoos.output import pdf_patch as PP
    src = tmp_path / "tom.pdf"
    d = fitz.open()
    p1 = d.new_page()
    p1.insert_text((72, 80), "Title page", fontsize=11)
    p2 = d.new_page()
    p2.insert_text((72, 80), "3.1 Climate of the region and weather conditions", fontsize=11)
    p2.insert_text((72, 100), "Climate text for the region with winter and summer data", fontsize=11)
    p3 = d.new_page()
    p3.insert_text((72, 80), "Dispersion calculation was performed at a height of 2 m by the approved software", fontsize=11)
    p4 = d.new_page()          # тот же текст в разделе эксплуатации — выноска у обоих мест, выбирает эксперт
    p4.insert_text((72, 80), "Operation period", fontsize=11)
    p4.insert_text((72, 100), "Dispersion calculation was performed at a height of 2 m by the approved software", fontsize=11)
    d.save(str(src))
    d.close()
    rep = PP.annotate_pdf(src, [
        {"number": "71", "edit_was": "", "edit_shall": "Appendix letters", "edit_location": "Том 6.1, стр. 2",
         "place_unreliable": True, "warn": "место не по теме замечания"},
        {"number": "36", "edit_was": "", "edit_location": "Том 6.2, п. 3.1",
         "edit_shall": "Dispersion calculation was performed at a height of 2 m by section 2.2.2 of the manual."},
        {"number": "9", "edit_was": "", "edit_location": "Том 6.2, п. 3.1", "edit_shall": "Add winter data."},
    ], tmp_path / "out.pdf")
    st = {r["number"]: (r["status"], r.get("page")) for r in rep["rows"]}
    assert st["71"] == ("сводка на стр. 1", 1)
    assert st["36"] == ("выноска у похожего текста", 3)
    assert [r for r in rep["rows"] if r["number"] == "36"][0]["pages"] == [3, 4]
    assert st["9"] == ("выноска у пункта", 2)
    assert rep["loose"] == 1 and rep["at_heading"] == 2


def test_a12_plan_marks_off_topic_place_unreliable(monkeypatch):
    from docx import Document
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    plan = [{"number": "71", "mode": "manual", "was": "x", "shall": "y", "location": "Том 6.1, стр. 13",
             "hint": "цитата «было» найдена, но место не по теме замечания; найденное место: «ЗВ - …»", "remark": "р"},
            {"number": "72", "mode": "manual", "was": "", "shall": "y", "location": "Том 6.1",
             "hint": "в «стало» штамп/колонтитул листа («Изм Кол.уч Лист») — это не текст тома", "remark": "р"},
            {"number": "73", "mode": "manual", "was": "", "shall": "y", "location": "Том 6.1, п. 3.1",
             "hint": "добавление в п. 3.1 — внести вручную", "remark": "р"}]
    items = DW._pdf_items(plan, DW._Index(Document()))
    assert [it["place_unreliable"] for it in items] == [True, True, False]


# ───────────── A13: сторож новизны ─────────────
def test_a13_alnum_number_needs_its_own_record():
    from pmoos.output import docx_writer as DW
    T = DW._tok_norm
    base = T("на высоте 2 м 123 2 13")
    assert "№ М‑123" in DW._novel_entities("Согласно Приказу Минприроды от 30.12.2023 № М‑123 отходы учитываются.",
                                          "замечание", extra_tokens=base)
    assert DW._novel_entities("Согласно Приказу Минприроды № М-123", "замечание", extra_tokens=T("xx"),
                              extra_text="… приказ Минприроды России № М-123 …") == []
    assert DW._novel_entities("Согласно Приказу Минприроды № М‑123", "в базе: приказ № М 123 Минприроды") == []


def test_a13_four_digit_requisite_needs_context():
    from pmoos.output import docx_writer as DW
    T = DW._tok_norm
    shall = "Фон принят по письму Росприроднадзора № 4521 от 12.03.2025."
    assert any("4521" in x for x in DW._novel_entities(shall, "замечание", extra_tokens=T("всего 4521 шт. щебня")))
    assert not any("4521" in x for x in DW._novel_entities(shall, "замечание", extra_tokens=T("x"),
                                                           extra_text="письмо Росприроднадзора № 4521 о фоне"))
    assert not any("4521" in x for x in DW._novel_entities(shall, "замечание", volume_tokens=T("письмо от 12.03.2025 4521 фон")))
    # скан ИЭИ: номер и дата порознь, тип далеко — номер подтверждён, дата — нет (v0.62, аудит B-03: дата должна стоять
    # с номером одной записью; в ИЭИ Опочки 04.12.2025 — дата запроса из соседней графы)
    vol = T("справка … многолетним данным 7794 угмс … от 04.12.2025")
    assert DW._novel_entities("по данным справки ЦГМС № 7794 от 04.12.2025", "замечание", volume_tokens=vol) == \
        ["№ 7794 от 04.12.2025 (дата не подтверждена)"]
    # пятизначный — как раньше, по самому числу
    assert DW._novel_entities("по лицензии № 77123", "замечание", volume_tokens=T("реестр 77123")) == []


def test_a13_orgs_without_quotes_and_landfill_number():
    from pmoos.output import docx_writer as DW
    T = DW._tok_norm
    ents = DW._novel_entities("Отходы передаются на Псковский завод переработки асфальтобетонной крошки, предприятию "
                              "ЭкоТех и в лабораторию Эко‑Контроль; остатки размещаются на полигоне № 12.",
                              "замечание", extra_tokens=T("полигон ТБО расположен в 12 км от объекта"))
    for x in ("Псковский завод переработки асфальтобетонной крошки", "ЭкоТех", "Эко‑Контроль", "№ 12"):
        assert x in ents, (x, ents)
    ok = DW._novel_entities("Отходы передаются на Псковский завод переработки асфальтобетонной крошки и размещаются "
                            "на полигоне № 12.", "замечание",
                            extra_tokens=T("Псковский завод переработки асфальтобетонной крошки; полигон № 12 ТБО"))
    assert ok == []
    # обычные слова после «предприятие/центр» — не названия
    assert DW._novel_entities("Отходы передаются специализированному предприятию по договору; центр Себежа.",
                              "замечание") == []
    # обезвреживание названия без кавычек
    t, defused, _ = DW._defuse_requisites("Отходы передаются предприятию ЭкоТех по договору.", ["ЭкоТех"])
    assert t == "Отходы передаются предприятию ____ (уточнить) по договору." and defused == ["ЭкоТех"]


# ───────────── A14: предпросмотр — тексты целиком ─────────────
def test_a14_preview_has_full_texts(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc_twice().save(str(src))
    long_shall = _A11["edit_shall"] + " " + ("Дополнительные сведения о землепользовании приведены по данным ЕГРН. " * 6)
    _project(tmp_path, monkeypatch, "A14", [dict(_A11, edit_shall=long_shall)])
    ch = DW.preview_corrections("A14", [str(src)])["volumes"][0]["changes"][0]
    assert len(long_shall) > 300 and ch["shall_full"] == long_shall.strip() and len(ch["correction"]) == 300
    assert ch["was_full"].startswith("Категория земель") and "раз-" in ch["was_full"]


# ───────────── детерминизм окна (Т8: 6.2 №42 то заменой, то вручную) ─────────────
def test_window_never_starts_on_dot_line():
    from pmoos.output import docx_writer as DW
    ix = DW._Index(_doc_page_break_42())
    was = ("Временное накопление и места временного накопления отходов организованы в соответствии с СанПиН "
           "2.1.3684-21 «Санитарно-эпидемиологические требования к содержанию территорий городских и сельских поселений».")
    i, k, s = ix.find(was, set())
    assert s >= 0.8 and ix.text[i].strip() not in (".", "80", "")


# ───────────── A15: метка правки — примечание Word, а не текст в теле тома ─────────────
def test_a15_mark_is_word_comment_and_final_check_reads_it(tmp_path, monkeypatch):
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    from docx.oxml.ns import qn
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc_57().save(str(src))
    was = "Отходы от уборки полосы отвода передаются специализированной организации по договору."
    _project(tmp_path, monkeypatch, "A15", [_ans("3", was.replace("по договору", "по договору на вывоз и размещение"),
                                                   edit_was=was)])
    outs, failed = DW.write_corrected_volumes("A15", [str(src)])
    od = Document(str(outs[0]))
    assert not any("изм. по замечанию" in p.text for p in od.paragraphs), "служебная метка в тексте тома"
    cm = list(od.comments)
    # Т9: вторым абзацем примечания — «было: …» (прежний текст места)
    assert [c.text.splitlines()[0] for c in cm] == ["изм. по замечанию №3"] and cm[0].author == "STR.RAG"
    assert cm[0].text.splitlines()[1].startswith("было: Отходы от уборки полосы отвода")
    marked = [p for p in od.paragraphs if p._p.find(".//" + qn("w:commentRangeStart")) is not None]
    assert len(marked) == 1 and "на вывоз и размещение" in marked[0].text
    assert any(r.font.highlight_color == WD_COLOR_INDEX.YELLOW for r in marked[0].runs)
    assert DW.last_report("A15")["volumes"][0]["rows"][0]["status"] == "✓ заменено"
    # тома прежних версий с видимой меткой финал-проверка тоже понимает
    d = Document()
    d.add_paragraph("Текст правки [изм. по замечанию №12]")
    assert DW._mark_positions(d) == {"12": [0]}


# ═════════════ Доработка после перекрёстной проверки Т8 (находки F1–F3, R1–R3, R5, R7) ═════════════
def test_rework_f1_r1_claim_detector_spares_volume_text():
    from pmoos.output import docx_writer as DW
    # обычные фразы тома — не заявления о сделанной работе (F1, R1)
    for text in ("Мероприятия по ООС включены в сметную документацию.",
                 "Согласно проектной документации, в состав объекта включены очистные сооружения.",
                 "Оценка шумового воздействия выполнена в соответствии с СП 51.13330.2011.",
                 "Результаты расчёта выбросов включены в таблицу 3.2.",
                 "Площадь занимаемых земель уточнена в проектной документации и составляет 2,5 га.",
                 "Санитарно-защитная зона уточнена в п. 3.1 и составляет 100 м.",
                 "Для оценки существующего уровня загрязнения почв было произведено почвенно-экологическое обследование.",
                 "Мероприятия ПМООС включены в сводный сметный расчёт."):
        assert DW._claim_text(text, False) == "", text
    # метод назван, но замечание расчётное или ссылка «в разделе ПМООС» — заявление, как «расчёт выполнен по программе»
    assert DW._claim_text("Оценка шумового воздействия выполнена в соответствии с СП 51.13330.2011.", True)
    assert DW._claim_text("В разделе ПМООС оценка шумового воздействия выполнена в соответствии с СП 51.13330.2011.", False)
    # «проведена оценка» без результата и без метода после — по-прежнему заявление (6.2 №46)
    assert DW._claim_text("В соответствии с постановлением № 206 проведена оценка ущерба водным биоресурсам.", False)
    # год документа — не результат расчёта (6.x №11/№14: «… НИИ Атмосфера, 2012 г.» прятал заявление)
    assert DW._claim_text("Расчет рассеивания выполнен по программе УПРЗА «Эколог» (НИИ Атмосфера, 2012 г.).", True)
    assert DW._claim_text("Расчет рассеивания выполнен по программе УПРЗА «Эколог»: 0,3 ПДК на границе СЗЗ.", True) == ""


def test_rework_f2_nearest_document_type_decides():
    from pmoos.output import docx_writer as DW
    for text in ("Согласно приказу Минприроды России получено письмо от 12.03.2021 № 77 об отходах.",
                 "На основании закона субъекта выдана справка от 12.03.2021 № 77.",
                 "Согласно приказу Минприроды России получено письмо № 77 об отходах."):
        t, defused, remaining = DW._defuse_requisites(text, ["№ 77"])
        assert defused == ["№ 77"] and remaining == [] and "№ 77" not in t, text
    # ближайший тип — норматив (протокол утверждён приказом): номер приказа заглушкой не заменяется
    t, defused, remaining = DW._defuse_requisites("Протокол № 5 утверждён приказом от 12.03.2021 № 77.", ["№ 77"])
    assert defused == [] and remaining == ["№ 77"]
    t, defused, remaining = DW._defuse_requisites("Класс опасности принят по приказу Минприроды России от 08.12.2020 № 1028.",
                                                  ["№ 1028"])
    assert defused == [] and remaining == ["№ 1028"]


def test_rework_f3_date_fused_with_year_mark():
    from pmoos.output import docx_writer as DW
    ent = "№ 4521 от 01.02.2023"
    assert ent in DW._novel_entities("Письмо № 4521 от 01.02.2023г. подтверждает", "замечание")
    fused = DW._defuse_requisites("Письмо № 4521 от 01.02.2023г. подтверждает фон.", [ent])
    spaced = DW._defuse_requisites("Письмо № 4521 от 01.02.2023 г. подтверждает фон.", [ent])
    assert fused == spaced == ("Письмо ____ (уточнить) г. подтверждает фон.", [ent], [])
    assert DW._defuse_requisites("Письмо № 4521 от 01.02.2023года.", [ent])[0] == "Письмо ____ (уточнить) года."
    # обычная граница не ослаблена: «№ 4521 от 01.02.20231» — другой реквизит
    assert DW._defuse_requisites("Письмо № 4521 от 01.02.20231", [ent])[1] == []


def test_rework_r2_code_with_sheet_in_sentence_is_not_stamp():
    from pmoos.output import docx_writer as DW
    for t in ("Объёмы приведены в проекте 717/14/15-П-2/ПОС1 Лист 5.",
              "Объёмы приведены в проекте 717/14/15-П-2/ПОС1 Лист 5",
              "по решениям раздела 717/14/15-П-2/ПОС1 Лист 5 таблица 3"):
        assert DW._stamp_text(t) == "", t
    assert DW._stamp_text("717/14/15-П-2/ООС Лист 80") == "717/14/15-П-2/ООС Лист 80"            # строка листа целиком
    assert DW._stamp_text("Текст.\n717/14/15-П-2/ООС Лист 80\nДалее текст.") == "717/14/15-П-2/ООС Лист 80"
    assert DW._stamp_line("717/14/15-П-2/ООС Лист 80") and not DW._stamp_line("Объёмы приведены в 717/14/15-П-2/ПОС1 Лист 5.")


def test_rework_r3_stamp_row_reason_and_text_without_stamp(tmp_path, monkeypatch):
    import fitz
    from pmoos.output import docx_writer as DW
    from pmoos.output import pdf_patch as PP
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    stamp = ("717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата . . . . 11 Приложение А Список сокращений "
             "ЗВ - загрязняющее вещество ПДК - предельно допустимая концентрация")
    plan, ix = DW.plan_corrections(_doc_57(), [_ans("71", stamp, edit_location="Том 6.1, стр. 13")])
    e = plan[0]
    assert e["mode"] == "manual" and e["hint"].startswith("в «стало» штамп") and "штамп убран" in e["hint"]
    assert e["shall"].startswith("Приложение А Список сокращений") and "Изм" not in e["shall"]
    it = DW._pdf_items(plan, ix)[0]
    assert it["place_unreliable"] and it["warn"] == "" and "не по теме" not in it["place_why"]
    assert "штамп" in it["place_why"] and it["edit_shall"].startswith("Приложение А")
    # в сводке PDF — причина про штамп (без «не по теме») и текст правки без штампа
    src = tmp_path / "tom.pdf"
    d = fitz.open()
    d.new_page().insert_text((72, 80), "Title page", fontsize=11)
    d.save(str(src))
    d.close()
    rep = PP.annotate_pdf(src, [it], tmp_path / "out.pdf")
    assert rep["rows"][0]["status"] == "сводка на стр. 1" and "не по теме" not in rep["rows"][0]["note"]
    d2 = fitz.open(str(tmp_path / "out.pdf"))
    texts = [a.info.get("content", "") for a in d2[0].annots()]
    d2.close()
    assert len(texts) == 1 and "штамп" in texts[0] and "не по теме" not in texts[0]
    assert "СТАЛО / ДОБАВИТЬ: Приложение А Список сокращений" in texts[0]
    # «стало» только из штампа — текст правки составить вручную, «стало» не подменяется пустым
    plan2, _ = DW.plan_corrections(_doc_57(), [_ans("72", "717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата")])
    assert plan2[0]["mode"] == "manual" and "составить" in plan2[0]["hint"] and plan2[0]["shall"]


def test_rework_r5_record_inside_project_code_does_not_confirm():
    from pmoos.output import docx_writer as DW
    rx = DW._alnum_record_rx("П-1")
    assert not rx.search("Раздел 717/14/15-П-1/ООС том 6.1") and rx.search("приказ № П-1 от 01.02.2020")
    assert DW._alnum_record_rx("пр-05-6256").search("Минприроды № пр-05-6256 от 12.12.2025")
    assert DW._alnum_record_rx("15-50/51-ог").search("России № 15-50/51-ог от 13.01.2026")
    ents = DW._novel_entities("Отходы учитываются по Приказу № П-1 от 01.02.2020.", "замечание",
                              extra_tokens=DW._tok_norm("Раздел 717/14/15-П-1/ООС"), extra_text="Раздел 717/14/15-П-1/ООС")
    assert any("П-1" in x for x in ents), ents
    # короткая запись — только с «№» перед ней: «п. 1», «Стадия П Лист 1» её не подтверждают (база Опочки)
    noise = "Согласно п. 1 ст. 6 регламента. Стадия Лист Листов П 1 2. ПУЭ п.1.7.61"
    assert any("П-1" in x for x in DW._novel_entities("Приказ № П-1 от 01.02.2020", "замечание",
                                                      extra_tokens=DW._tok_norm(noise), extra_text=noise))
    assert DW._novel_entities("Приказ № П-1 от 01.02.2020", "замечание", extra_tokens=DW._tok_norm("x"),
                              extra_text="утверждён приказом № П‑1 от 01.02.2020") == []


def test_rework_r7_no_double_warning_sign_in_pdf(tmp_path):
    import fitz
    from pmoos.output import pdf_patch as PP
    src = tmp_path / "tom.pdf"
    d = fitz.open()
    d.new_page().insert_text((72, 80), "Construction waste is taken to the landfill under the contract", fontsize=11)
    d.save(str(src))
    d.close()
    rep = PP.annotate_pdf(src, [{"number": "42", "edit_was": "Construction waste is taken to the landfill under the contract",
                                 "edit_shall": "Construction waste is taken to the landfill 27 km away",
                                 "edit_location": "", "warn": "⚠ заменено — проверить числа: 27 км; заменён фрагмент"}],
                          tmp_path / "out.pdf")
    assert rep["rows"][0]["status"] == "аннотация"
    d2 = fitz.open(str(tmp_path / "out.pdf"))
    texts = [a.info.get("content", "") for a in d2[0].annots() if a.type[1] == "Text"]
    d2.close()
    assert texts and "ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ: заменено — проверить числа: 27 км" in texts[0]
    assert texts[0].count("⚠") == 1


# ═════════════ Доработка 13.11 (мелочи проверки волны 1, Б-Т8-3, Б-Т8-5) ═════════════
def test_d13_claim_is_reference_to_document_itself_not_to_table():
    from pmoos.output import docx_writer as DW
    # ссылка на таблицу/пункт/приложение внутри текста + «включены/внесены/уточнена/дополнены» — обычный текст тома
    for text in ("В таблицу 5.3 включены все источники выбросов.",
                 "В таблице 3.2 дополнены значения фоновых концентраций.",
                 "В приложение 6 включены письма уполномоченных органов от 12.03.2025 г.",
                 "В п. 5.7 внесены сведения о порядке обращения с отходами.",
                 "Площадь уточнена в п. 3.1."):
        assert DW._claim_text(text, False) == "", text
    # ссылка на САМ раздел/том/ПМООС, на проектную документацию как место правки, «по замечанию» — заявление
    for text in ("В разделе ПМООС в таблицу 5.3 включены все источники выбросов.",
                 "В томе 6.2 таблица 3.2 дополнена значениями фоновых концентраций.",
                 "В проектную документацию внесены актуальные письма и справки.",
                 "Таблица 5.3 дополнена по замечанию экспертизы."):
        assert DW._claim_text(text, False), text
    # обещание «будет представлен в таблице …» — по-прежнему заявление
    assert DW._claim_text("Перечень отходов будет представлен в таблице 5.10 после получения ведомостей.", True)


def test_d13_mark_falls_back_to_visible_label_without_comments_api(tmp_path, monkeypatch):
    """python-docx 1.1 (requirements: >=1.1) не умеет примечания: правка помечается видимой меткой, как в прежних
    версиях, а финал-проверка понимает и её (requirements.txt не меняется — install.bat не нужен)."""
    import docx.document
    from docx import Document
    from pmoos.output import docx_writer as DW
    monkeypatch.delattr(docx.document.Document, "add_comment", raising=False)
    monkeypatch.delattr(docx.document.Document, "comments", raising=False)
    src = tmp_path / "Том 6.1.docx"
    _doc_57().save(str(src))
    was = "Отходы от уборки полосы отвода передаются специализированной организации по договору."
    _project(tmp_path, monkeypatch, "A15B", [_ans("3", was.replace("по договору", "по договору на вывоз и размещение"),
                                                    edit_was=was)])
    outs, failed = DW.write_corrected_volumes("A15B", [str(src)])
    texts = [p.text for p in Document(str(outs[0])).paragraphs]
    marked = [t for t in texts if "[изм. по замечанию №3]" in t]
    assert len(marked) == 1 and "на вывоз и размещение" in marked[0]
    assert DW.last_report("A15B")["volumes"][0]["rows"][0]["status"] == "✓ заменено"
    assert DW._mark_positions(Document(str(outs[0]))) == {"3": [texts.index(marked[0])]}


def _doc_climate():
    from docx import Document
    d = Document()
    d.add_paragraph("3.1. Климатические характеристики района")
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph("Климатические характеристики района приняты по данным справки Псковского ЦГМС от 2019 года.")
    d.add_paragraph("Таблица 3.2 – Фоновые концентрации загрязняющих веществ")
    d.add_paragraph("Значения фоновых концентраций приняты по письму ЦГМС и действуют до конца года.")
    for _ in range(3):
        d.add_paragraph(LONG)
    return d


def test_d13_candidate_threshold_and_no_captions_in_window(monkeypatch):
    """Б-Т8-3: кандидат места — не ниже 0,60 и не через подпись таблицы/заголовок (6.2 №30: 58 %, подпись табл. 3.2);
    сходство и предупреждение — в кандидате (preview → кнопка интерфейса)."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    shall = "Климатические характеристики района приняты по многолетним наблюдениям ближайшей метеостанции."
    kw = dict(remark="Уточнить климатические характеристики района по актуальной справке ЦГМС",
              edit_location="Том 6.1, п. 3.1")
    cases = {
        "1": "Климатические характеристики района приняты по данным письма ЦГМС за 2020 год и справки.",   # ~0,66
        "2": "Климатические характеристики приняты по письму ЦГМС за 2020 год.",                          # ~0,55
        "3": "Климатические характеристики района приняты по данным письма ЦГМС за 2020 год. "
             "Таблица 3.2 – Фоновые концентрации",                                                        # ~0,75 + подпись
    }
    for n, was in cases.items():
        ix = DW._Index(_doc_climate())
        s_ = ix.find(was, set())[2]
        assert (0.60 <= s_ < 0.80) if n != "2" else (0.50 <= s_ < 0.60), (n, s_)
    plan, ix = DW.plan_corrections(_doc_climate(), [_ans(n, shall, edit_was=w, **kw) for n, w in cases.items()])
    by = {str(e["number"]): e for e in plan}
    assert all(e["mode"] == "manual" for e in plan)
    # Упоминание 2020 г. не позволяет принять справку за 2019 г. одной кнопкой.
    assert not by["1"].get("candidate") and "2019" in by["1"]["candidate_blocked"]
    same = cases["1"].replace("за 2020", "от 2019")
    matching, _ = DW.plan_corrections(_doc_climate(), [_ans("1", shall, edit_was=same, **kw)])
    c1 = matching[0].get("candidate")
    assert c1 and 0.60 <= c1["score"] < 0.80 and any("ниже 80 %" in w for w in c1.get("warn", []))
    assert not by["2"].get("candidate") and "не дословно" in by["2"]["hint"]          # ниже 0,60 — кнопки нет
    assert not by["3"].get("candidate") and "подпись таблицы" in by["3"].get("candidate_blocked", "")
    # preview отдаёт сходство кандидата интерфейсу
    assert DW._window_service(ix, 4, 2, "") .startswith("подпись таблицы")
    assert DW._window_service(ix, 4, 2, "Климатические … Таблица 3.2 – Фоновые концентрации загрязняющих веществ") == ""


def test_d13_replace_never_eats_table_caption(monkeypatch):
    """Б-Т8-3: замена (и по принятому месту) не стирает подпись таблицы/заголовок, которых нет в «стало»."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    was = ("Климатические характеристики района приняты по данным справки ЦГМС от 2020 года. "
           "Таблица 3.2 – Фоновые концентрации веществ")
    ix0 = DW._Index(_doc_climate())
    assert ix0.find(was, set())[2] >= DW.REPLACE_MIN_SCORE
    kw = dict(remark="Уточнить климатические характеристики района по справке ЦГМС", edit_location="Том 6.1, п. 3.1")
    shall = "Климатические характеристики района приняты по многолетним наблюдениям ближайшей метеостанции."
    plan, _ = DW.plan_corrections(_doc_climate(), [_ans("30", shall, edit_was=was, **kw)])
    assert plan[0]["mode"] == "manual" and "подпись таблицы" in plan[0]["hint"], plan[0]
    # Одного сохранения подписи недостаточно при подмене года справки.
    plan2, _ = DW.plan_corrections(_doc_climate(), [_ans("31", shall + "\nТаблица 3.2 – Фоновые концентрации загрязняющих "
                                                            "веществ", edit_was=was, **kw)])
    assert plan2[0]["mode"] == "manual" and "2019" in plan2[0]["hint"]
    plan2, _ = DW.plan_corrections(_doc_climate(), [_ans("31", shall + "\nТаблица 3.2 – Фоновые концентрации загрязняющих "
                                                            "веществ", edit_was=was.replace("2020", "2019"), **kw)])
    assert plan2[0]["mode"] == "replace", plan2[0].get("hint")


def test_d13_accepted_place_keeps_warning_in_report_and_pdf(tmp_path, monkeypatch):
    """Б-Т8-3: «Принять место» / «Вставить после заголовка» — решение о месте, а не проверка текста: статус
    «⚠ … по месту, принятому экспертом — проверить текст», в PDF «⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ»."""
    import fitz
    from docx import Document
    from pmoos.output import docx_writer as DW
    sent = "Construction waste is taken to the landfill under the contract with the regional operator."
    shall = "Construction waste is taken to the licensed landfill under the contract with the regional operator."
    d = Document()
    for _ in range(3):
        d.add_paragraph(LONG)
    d.add_paragraph(sent)
    for _ in range(2):
        d.add_paragraph(LONG)
    (tmp_path / "_orig").mkdir()
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pdf = fitz.open()
    pdf.new_page().insert_text((40, 80), sent, fontsize=9)
    pdf.save(str(tmp_path / "_orig" / "Том 6.1.pdf"))
    pdf.close()
    kw = dict(remark="Specify construction waste landfill contract regional operator", edit_location="Том 6.1")
    from pmoos.output.placement_source import binding, edition
    place = {"was": sent}
    place["edition"] = binding(edition(src), "6.1", place)
    _project(tmp_path, monkeypatch, "B3", [
        _ans("1", shall, edit_was="Waste goes somewhere.", placements={"6.1": place}, **kw),     # место принято
        _ans("2", shall, edit_was=sent, **kw)])                                                          # контроль
    outs, failed = DW.write_corrected_volumes("B3", [str(src)])
    assert not failed
    rows = {r["number"]: r for r in DW.last_report("B3")["volumes"][0]["rows"]}
    # Т9: контроль №2 правит тот же абзац — к статусу добавляется «та же тема в правке №2 … согласуйте формулировки»
    assert rows["1"]["status"].startswith("⚠ заменено по месту, принятому экспертом — проверить текст"), rows["1"]
    assert "правке №2" in rows["1"]["status"] and "согласуйте" in rows["1"]["status"]
    assert "место принято экспертом" in rows["1"]["note"]
    p = DW.project_paths("B3")["out"] / "Том 6.1_ПРАВКИ.pdf"
    d2 = fitz.open(str(p))
    notes = [a.info.get("content", "") for pg in d2 for a in pg.annots() if a.type[1] == "Text"]
    d2.close()
    n1 = [t for t in notes if t.startswith("ПРАВКА ПО ЗАМЕЧАНИЮ №1")]
    assert n1 and "⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ: заменено по месту, принятому экспертом" in n1[0]


def test_d13_accepted_insert_after_heading_is_warned(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc_57().save(str(src))
    clean = "Светильники наружного освещения после замены сдаются на демеркуризацию в лицензированную организацию."
    from pmoos.output.placement_source import binding, edition
    place = {"insert_after": "5.7"}
    place["edition"] = binding(edition(src), "6.1", place)
    _project(tmp_path, monkeypatch, "B3I", [_ans("1", clean, placements={"6.1": place})])
    outs, failed = DW.write_corrected_volumes("B3I", [str(src)])
    row = DW.last_report("B3I")["volumes"][0]["rows"][0]
    assert row["mode"] == "insert" and row["status"] == "⚠ вставлено по месту, принятому экспертом — проверить текст"
    # место без решения эксперта и без авто-вставки — по-прежнему вручную с кандидатом «Вставить после заголовка»
    plan, _ = DW.plan_corrections(_doc_57(), [_ans("2", clean)])
    assert plan[0]["mode"] == "manual" and plan[0]["candidate"]["mode"] == "insert"


def test_d13_novelty_method_code_registry_conflict_km_and_department():
    """Б-Т8-5: №70 «методика МРОПР-2006 (утв. Минприроды России 17.08.2003 № 87)» — код методики не из справочника
    и реквизиты, расходящиеся со справочником (№ 87 там — ПП РФ от 16.02.2008 и приказ Минприроды от 13.04.2009);
    №27 «км 35+200 – км 41+120»; 6.1 №10 «отделом дорожного мониторинга»."""
    from pmoos.output import docx_writer as DW
    t70 = "Расчёт выполнен по методике МРОПР-2006 (утв. Минприроды России 17.08.2003 № 87) с использованием программы."
    ents = DW._novel_entities(t70, "замечание")
    assert "МРОПР-2006" in ents and "Минприроды России 17.08.2003 № 87" in ents, ents
    # справочные коды и реквизиты, совпадающие со справочником, — не выдумки
    for ok in ("Расчёт рассеивания выполнен по МРР-2017.", "ОНД-86 отменена.",
               "Состав разделов — по постановлению Правительства РФ от 16.02.2008 № 87.",
               "Вред водным объектам — по приказу Минприроды России от 13.04.2009 № 87.",
               "Источник ИЗА-6001 и ПК-2020 не коды методик.",
               # номер и дата — как у приказа Росрыболовства в справочнике, расходится только имя ведомства (том 6.2 №46)
               "Методика утверждена Приказом Минсельхоза РФ от 06.05.2020 № 238."):
        assert DW._novel_entities(ok, "замечание") == [], ok
    # МПР России — прежнее имя Минприроды: не «реквизиты расходятся» (заменённый приказ № 536 без источника — как раньше)
    assert DW._novel_entities("Класс опасности — по приказу МПР России № 536.", "замечание") == ["№ 536"]
    # реквизиты норматива, повторённые в источниках (номер с той же датой), — подтверждены
    assert DW._novel_entities(t70, "утверждена Минприроды 17.08.2003 № 87; МРОПР-2006") == []
    # (в) протокол и приказ Минтранса не подтверждаются — как и раньше, сущности «№ … от …»
    assert DW._novel_entities("(Протокол № 0456/23‑01 от 15.06.2023)", "замечание") == ["№ 0456/23‑01 от 15.06.2023"]
    assert DW._novel_entities("(Приказ Минтранса РФ № 123 от 12.03.2022)", "замечание") == ["№ 123 от 12.03.2022"]
    # километраж: начало дороги реально, конец выдуман — весь участок одной сущностью
    base = "на участке км 35+200 – км 52+000 в Себежском районе"
    kw = dict(extra_tokens=DW._tok_norm(base), extra_text=base)
    assert DW._novel_entities("участок км 35+200 – км 41+120", "замечание", **kw) == ["км 35+200 – км 41+120"]
    assert DW._novel_entities("на участке км 35+200 – 52+000", "замечание", **kw) == []
    # отдел ведомства без кавычек
    assert "отделом дорожного мониторинга" in DW._novel_entities("выдан отделом дорожного мониторинга Псковской "
                                                                  "области", "замечание")
    # заглушкой не заменяются — остаются причиной ручного внесения
    t, defused, remaining = DW._defuse_requisites(t70 + " Участок км 35+200 – км 41+120.",
                                                  ["МРОПР-2006", "Минприроды России 17.08.2003 № 87", "км 35+200 – км 41+120"])
    assert defused == [] and len(remaining) == 3 and "____" not in t
    assert "расходятся со справочником" in DW._ent_note("Минприроды России 17.08.2003 № 87")


def test_d13_marks_in_manual_file_report_and_pdf(tmp_path, monkeypatch):
    """Б-Т8-5: пометка у самого значения — в «_РУЧНЫЕ_ПРАВКИ» (СТАЛО, задание расчётчику, заготовки приложений), в
    перечне финал-проверки и в тексте выноски PDF."""
    import re
    import fitz
    from docx import Document
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc_57().save(str(src))
    (tmp_path / "_orig").mkdir()
    pdf = fitz.open()
    pdf.new_page().insert_text((40, 80), "Title page", fontsize=9)
    pdf.save(str(tmp_path / "_orig" / "Том 6.1.pdf"))
    pdf.close()
    ents70 = ["МРОПР-2006", "Минприроды России 17.08.2003 № 87"]
    shall70 = ("Расчёт выбросов выполнен по методике МРОПР-2006 (утв. Минприроды России 17.08.2003 № 87). "
               "Численность работающих — 50 чел., в смену — 2 чел.")
    att = "Методика прогнозирования интенсивности движения (Приказ Минтранса РФ № 123 от 12.03.2022)"
    _project(tmp_path, monkeypatch, "B5", [
        _ans("70", shall70, calc_task="Пересчитать выбросы по методике МРОПР-2006 для каждого ПК",
             unsupported_entities=ents70, unsupported_entities_shall=ents70, unsupported_numbers=["50 чел"]),
        _ans("10", "Светильники наружного освещения после замены сдаются на демеркуризацию в лицензированную организацию.",
             attachments=[att], unsupported_entities_att=["№ 123 от 12.03.2022"])])
    outs, failed = DW.write_corrected_volumes("B5", [str(src)])
    out = DW.project_paths("B5")["out"]
    aux = "\n".join(p.text for p in Document(str(out / "Том 6.1_РУЧНЫЕ_ПРАВКИ.docx")).paragraphs)
    MARK_ENT, MARK_NUM = "[⚠ нет в источниках]", "[⚠ число не подтверждено]"
    assert f"МРОПР-2006 {MARK_ENT}" in aux and f"17.08.2003 № 87 {MARK_ENT}" in aux, aux
    assert re.search(r"50 чел\.? " + re.escape(MARK_NUM), aux) and "2 чел. [⚠" not in aux    # 2 чел. — не в флагах
    assert re.search(r"ЗАДАНИЕ РАСЧЁТЧИКУ: [^\n]*МРОПР-2006 " + re.escape(MARK_ENT), aux)
    assert f"№ 123 от 12.03.2022 {MARK_ENT}" in aux                         # заготовка приложения
    rows = {r["number"]: r for r in DW.last_report("B5")["volumes"][0]["rows"]}
    assert f"МРОПР-2006 {MARK_ENT}" in rows["70"]["shall"] and MARK_ENT in rows["70"]["calc_task"]
    assert any(MARK_ENT in x for x in rows["10"]["attachments"])
    d2 = fitz.open(str(out / "Том 6.1_ПРАВКИ.pdf"))
    notes = [a.info.get("content", "") for pg in d2 for a in pg.annots() if a.type[1] == "Text"]
    d2.close()
    n70 = [t for t in notes if t.startswith("ПРАВКА ПО ЗАМЕЧАНИЮ №70")]
    assert n70 and f"МРОПР-2006 {MARK_ENT}" in n70[0] and MARK_NUM in n70[0]
    # в сам том пометки не попадают
    vol = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    assert "[⚠" not in vol


def test_d13_stamp_reason_same_in_list_and_pdf(monkeypatch):
    """Проверка волны 1 (R3): причина №71 в перечне/ручном файле и в сводке PDF — одна и та же строка."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    stamp = ("717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата . . . . 11 Приложение А Список сокращений "
             "ЗВ - загрязняющее вещество ПДК - предельно допустимая концентрация")
    plan, ix = DW.plan_corrections(_doc_57(), [_ans("71", stamp, edit_location="Том 6.1, стр. 13")])
    it = DW._pdf_items(plan, ix)[0]
    assert it["place_why"] == plan[0]["hint"] and it["place_why"].startswith("в «стало» штамп")
