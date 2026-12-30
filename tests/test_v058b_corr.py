# -*- coding: utf-8 -*-
"""v0.58b, Т13 (приёмка корректировки прогона 17: из 10 автозамен чистых 0) — автозамена только безопасная.

п.1 чужой ПК в «стало»; п.2 противоречащие замены одного тома; п.3 не по адресу замечания / старое значение осталось
в других местах тома; п.4 порча структуры (заголовок пункта внутри «стало», повтор текста тома); п.5 заглушка вместо
значения из тома; п.6 косметика вместо обоснования и ложное «ниже остался старый текст»; п.7 согласованность ⚠
(перечень → примечание Word, PDF, ТАБЛИЦА изменений по строке на том); проверка — замена с неподтверждённой ссылкой."""
import json
from pathlib import Path

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
LONG_EN = "General text of the volume section describing design decisions and measures, long enough for body. "


def _doc(pars):
    from docx import Document
    d = Document()
    for t in pars:
        d.add_paragraph(t)
    return d


def _ans(n, was, shall, **kw):
    a = {"number": n, "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [],
         "remark": "х", "edit_location": "Том 6.1", "unsupported_entities_shall": []}
    a.update(kw)
    return a


def _project(tmp_path, monkeypatch, name, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths(name)
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


def _no_project(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


# ───────────── п.1: чужой пусковой комплекс ─────────────
PK_LIST = ("Проектная документация разработана с выделением пусковых комплексов: I пусковой комплекс – ПК 0+00 – "
           "ПК 73+00; II пусковой комплекс - ПК73+00 – ПК 136+50; III пусковой комплекс – ПК 136+50 – ПК170+47,06.")
REC2 = ("Сразу после окончания реконструкции автомобильной дороги (II пусковой комплекс - ПК73+00 – ПК 136+50) проектом "
        "предусмотрен комплекс рекультивационных мероприятий по восстановлению нарушенных земель.")
REC1 = REC2.replace("II пусковой комплекс - ПК73+00 – ПК 136+50", "I пусковой комплекс – ПК 0+00 – ПК 73+00")


def _doc_pk(rec):
    return _doc(["1. Общие сведения", LONG, PK_LIST, LONG, LONG, "6.7. Мероприятия по охране растительного мира",
                 LONG, rec, LONG, LONG, LONG])


def test_p1_pk_labels_pickets_and_ranges(opochka_title_pks):
    from pmoos.output import docx_writer as DW
    lab = DW._pk_labels("II пусковой комплекс - ПК73+00 – ПК 136+50; второго пускового комплекса; "
                        "пусковой комплекс № 3; ПК 1")
    assert set(lab) == {"2", "3", "1"} and lab["2"].startswith("II пусковой комплекс")
    assert DW._pk_labels("ПК 73+00 – ПК 136+50, во 2 пусковых комплексах, «2,3 км»") == {}
    assert [v for v, _ in DW._pickets("ПК 0+00 – ПК170+47,06")] == [0.0, 17047.06]
    _d, ix = DW.plan_corrections(_doc_pk(REC2), [], "6.2")
    assert DW.pk_ranges(ix) == {"1": (0.0, 7300.0), "2": (7300.0, 13650.0), "3": (13650.0, 17047.06)}
    assert DW._own_pk("6.2") == "2" and DW._own_pk("6") == ""


def test_p1_foreign_pk_in_shall_is_not_replaced(monkeypatch, opochka_title_pks):
    DW = _no_project(monkeypatch)
    shall = REC1.replace("нарушенных земель.", "нарушенных земель и биологическую рекультивацию откосов.")
    # том ПК 2: «было» ответа — текст тома 6.1 (найден со сходством ≥ 0,8), «стало» — с I ПК
    plan, _ = DW.plan_corrections(_doc_pk(REC2), [_ans("5", REC1, shall)], "6.2")
    assert plan[0]["mode"] == "manual", plan[0]
    assert "данные ПК 1" in plan[0]["hint"] and "том — ПК 2" in plan[0]["hint"]
    # пикетаж чужого ПК без явной метки
    sh2 = REC2.replace("(II пусковой комплекс - ПК73+00 – ПК 136+50)", "(ПК 10+00 – ПК 20+00)")
    plan, _ = DW.plan_corrections(_doc_pk(REC2), [_ans("5", REC2, sh2)], "6.2")
    assert plan[0]["mode"] == "manual" and "ПК 1" in plan[0]["hint"] and "«ПК 10+00»" in plan[0]["hint"]
    # свой ПК — замена идёт; без номера тома — проверки ПК нет
    plan, _ = DW.plan_corrections(_doc_pk(REC1), [_ans("5", REC1, shall)], "6.1")
    assert plan[0]["mode"] == "replace", plan[0].get("hint")
    plan, _ = DW.plan_corrections(_doc_pk(REC2), [_ans("5", REC1, shall)], "")
    # И без номера тома в «Было» должны быть именно эти пикеты.
    assert plan[0]["mode"] == "manual" and "73" in plan[0]["hint"]
    plan, _ = DW.plan_corrections(_doc_pk(REC1), [_ans("5", REC1, shall)], "")
    assert plan[0]["mode"] == "replace", plan[0].get("hint")


def test_p1_one_top_shall_for_volumes_of_different_pk(tmp_path, monkeypatch, opochka_title_pks):
    from pmoos.output import docx_writer as DW
    s1, s2 = tmp_path / "Том 6.1.docx", tmp_path / "Том 6.2.docx"
    _doc_pk(REC1).save(str(s1))
    _doc_pk(REC2).save(str(s2))
    land = "Категория земель участка – земли населенных пунктов, вид разрешенного использования – сооружения транспорта."
    pk_ans = _ans("5", REC1, REC1.replace("нарушенных земель.", "нарушенных земель, а также биологическая "
                                                                "рекультивация откосов насыпи и посев многолетних трав."),
                  target_volumes=["6.1", "6.2"], edit_location="Том 6.1, п. 6.7")
    srcs = [s1, s2]
    mine = DW._volume_answers([pk_ans], srcs, 1, s2)
    assert mine[0]["_shared_top"] == ["6.1", "6.2"]
    # своя правка по тому — не общее «стало»
    ve = dict(pk_ans, volume_edits={"6.1": {"edit_shall": "А"}, "6.2": {"edit_shall": "Б"}})
    assert "_shared_top" not in DW._volume_answers([ve], srcs, 1, s2)[0]
    _project(tmp_path, monkeypatch, "PK", [pk_ans, _ans("1", "", land, target_volumes=["6.1", "6.2"])])
    res = DW.preview_corrections("PK", [str(s1), str(s2)])
    for v in res["volumes"]:
        ch = {c["number"]: c for c in v["changes"]}
        assert ch["5"]["mode"] == "manual" and "одно «стало» на тома разных пусковых комплексов (6.1, 6.2)" in \
            ch["5"]["hint"] and "«ПК 0+00»" in ch["5"]["hint"], (v["volume"], ch["5"])
    assert DW._pk_dependent(land) == [] and DW._pk_dependent("численность работающих 82 чел.") == ["«82 чел»"]


# ───────────── п.2: противоречащие замены одного тома ─────────────
W7 = ("Категория земель размещения трассы реконструкции – земли населенных пунктов, вид разрешенного использования – "
      "сооружения транспорта, связи, инженерной инфраструктуры.")
S7 = ("Категория земель размещения трассы реконструкции – земли промышленности, энергетики, транспорта, связи; вид "
      "разрешенного использования – под полосу отвода автомобильных дорог.")
W1 = ("Трасса объекта проектирования не затрагивает земель сельскохозяйственного назначения, лесного, водного фондов "
      "и особо охраняемых природных территорий.")
S1 = (W1 + " Земельные участки, отводимые под реконструкцию, относятся к категории земель населенных пунктов, вид "
      "разрешенного использования — сооружения транспорта, связи, инженерной инфраструктуры.")
REM_LAND = "Уточнить категорию и вид разрешенного использования земель размещения трассы реконструкции"


def _doc_land():
    return _doc(["1. Общие сведения", LONG, LONG, W7, LONG, LONG, "2.1.4. Характер землепользования района", LONG,
                 LONG, W1, LONG, LONG, LONG])


def test_p2_two_applied_edits_of_one_topic_both_go_manual(monkeypatch):
    DW = _no_project(monkeypatch)
    plan, _ = DW.plan_corrections(_doc_land(), [_ans("1", W1, S1, remark=REM_LAND), _ans("7", W7, S7, remark=REM_LAND)])
    by = {e["number"]: e for e in plan}
    for n, other in (("1", "7"), ("7", "1")):
        assert by[n]["mode"] == "manual", by[n]
        assert by[n]["hint"].startswith(f"противоречит правке №{other} того же тома") and \
            "согласуйте и внесите вручную" in by[n]["hint"]
        assert by[n]["conflict_with"] == [other] and by[n]["candidate_blocked"] == by[n]["hint"]
    # то же содержание — не противоречие
    assert DW._same_content({"shall": S1}, {"shall": S1}) and not DW._same_content({"shall": S1}, {"shall": S7})



def test_p2_applied_and_manual_edit_of_one_topic_in_other_place(monkeypatch):
    # доработка (проверяющий, прогон 6: 6.1 №7 вносилась заменой, хотя №1 о той же категории земель ушла вручную по
    # СВОЕЙ причине): ручную человек внесёт в её место тома — другой абзац → в томе два разных утверждения → обе вручную
    DW = _no_project(monkeypatch)
    plan, _ = DW.plan_corrections(_doc_land(), [_ans("1", W1, S1, remark=REM_LAND, answer_overclaims=True),
                                                _ans("7", W7, S7, remark=REM_LAND)])
    by = {e["number"]: e for e in plan}
    assert by["7"]["mode"] == "manual" and not by["7"].get("related"), by["7"]
    assert by["7"]["hint"].startswith("противоречит правке №1 того же тома (та же тема:") and \
        by["7"]["hint"].endswith("согласуйте и внесите вручную") and by["7"]["conflict_with"] == ["1"]
    # у ручной — своя причина первой, противоречие следом; «Принять место» не предлагается
    h1 = by["1"]["hint"]
    assert by["1"]["mode"] == "manual" and "противоречит правке №7 того же тома" in h1 and \
        not h1.startswith("противоречит") and by["1"]["conflict_with"] == ["7"], h1
    assert not by["1"].get("candidate") and by["1"]["candidate_blocked"].startswith("противоречит правке №7")
    assert not by["1"].get("related_note")
    # то же содержание у ручной — не противоречие: замена остаётся
    plan, _ = DW.plan_corrections(_doc_land(), [_ans("1", W1, S7, remark=REM_LAND, answer_overclaims=True),
                                                _ans("7", W7, S7, remark=REM_LAND)])
    assert {e["number"]: e for e in plan}["7"]["mode"] == "replace"


def test_p2_manual_edit_of_the_same_place_keeps_warning(monkeypatch):
    # ручная правка на ТО ЖЕ место (её «было» заменила внесённая: приёмка Т13 1в — 6.3 №1 и №4 дописывают один абзац;
    # v0.47 «вторая замена не затирает первую») — в томе одна версия, у неё «⚠ та же тема … согласуйте формулировки»
    DW = _no_project(monkeypatch)
    s4 = W1 + " Протяжённость трассы III пускового комплекса составляет 3,827 км."
    plan, _ = DW.plan_corrections(_doc_land(), [_ans("1", W1, S1, remark=REM_LAND), _ans("4", W1, s4, remark="х")])
    by = {e["number"]: e for e in plan}
    assert by["1"]["mode"] == "replace" and [r["number"] for r in by["1"]["related"]] == ["4"], by["1"]
    assert by["1"]["related"][0]["why"] == "тот же абзац тома"
    assert by["4"]["mode"] == "manual" and "согласуйте формулировки" in by["4"]["related_note"]
    assert "противоречит" not in by["4"]["hint"] and "conflict_with" not in by["4"]


# ───────────── п.3: не по адресу замечания; старое значение осталось в томе ─────────────
W66 = ("Водоснабжение строителей привозной водой; численность работников, занятых на реконструкции в наиболее "
       "многочисленную смену - 66 человек.")
P1_66 = ("Максимальная численность работников, занятых на реконструкции в наиболее многочисленную смену - 66 человек, "
         "из них 57 - рабочих.")
P5_66 = ("Для расчёта отходов принята численность работников, занятых на реконструкции в наиболее многочисленную "
         "смену - 66 человек (по ПОС).")


def _doc_66(p1=P1_66, p5=P5_66):
    return _doc(["1. Общие сведения", LONG, p1, LONG, LONG, "4.1. Водопотребление и водоотведение", LONG, W66, LONG,
                 LONG, "5.1. Отходы производства и потребления", LONG, p5, LONG, LONG])


def test_p3_location_mismatch_is_not_applied(monkeypatch):
    DW = _no_project(monkeypatch)
    why = "место правки (п. 4.1) не совпадает с адресом замечания (п. 1; п. 5.1) в томе 6.1"
    shall = W66.replace("привозной водой", "привозной бутилированной водой")
    kw = dict(location_item_mismatch=True, location_mismatch_reason=why, edit_location="Том 6.1, п. 4.1")
    plan, _ = DW.plan_corrections(_doc_66(), [_ans("6", W66, shall, **kw)])
    e = plan[0]
    assert e["mode"] == "manual" and e["hint"].startswith(why) and "в том автоматически не вносится" in e["hint"]
    assert "«было» найдено в томе: п. 4.1" in e["hint"] and e["candidate_blocked"].startswith(why)
    # место принято экспертом — его решение: замена идёт
    plan, _ = DW.plan_corrections(_doc_66(), [_ans("6", W66, shall, _place_accepted=True, **kw)])
    assert plan[0]["mode"] == "replace", plan[0].get("hint")
    # ручная строка по другой причине — причина места тоже видна (перечень, PDF, «_РУЧНЫЕ_ПРАВКИ»)
    plan, _ = DW.plan_corrections(_doc_66(), [_ans("6", W66, shall, answer_overclaims=True, **kw)])
    assert plan[0]["hint"].startswith("ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»") and why in plan[0]["hint"]
    # чужой том
    plan, _ = DW.plan_corrections(_doc_66(), [_ans("6", W66, shall, location_mismatch=True,
                                                    location_mismatch_reason="место правки в томе 6.2, а не 6.1")])
    assert plan[0]["mode"] == "manual" and "в том автоматически не вносится" in plan[0]["hint"]


def test_p3_old_value_left_elsewhere(monkeypatch):
    DW = _no_project(monkeypatch)
    rem = "Уточнить численность работников по данным ПОС"
    shall = W66.replace("66 человек", "82 человека")
    plan, _ = DW.plan_corrections(_doc_66(), [_ans("6", W66, shall, remark=rem)])
    e = plan[0]
    assert e["mode"] == "manual", e
    assert e["hint"].startswith("старое значение «66 человек» есть ещё в п. 1, п. 5.1 — исправьте во всех местах")
    # то же число с другим смыслом (население) — не мешает
    pop1 = "Численность населения деревни составляет 66 человек по данным администрации поселения."
    plan, _ = DW.plan_corrections(_doc_66(pop1, LONG), [_ans("6", W66, shall, remark=rem)])
    assert plan[0]["mode"] == "replace", plan[0].get("hint")
    # «та же фраза» во всех местах — меняется во всех местах сама
    plan, _ = DW.plan_corrections(_doc_66(W66, LONG), [_ans("6", W66, shall, remark=rem)])
    assert plan[0]["mode"] == "replace" and len(plan[0]["extra"]) == 1, plan[0].get("hint")


# ───────────── п.4: структура — заголовок пункта внутри «стало», повтор текста тома ─────────────
FAR = ("Водные объекты в зоне воздействия проекта отсутствуют, ближайший водоток расположен на расстоянии более двух "
       "километров от границы работ.")
REC = ("Сразу после окончания реконструкции проектом предусмотрен комплекс рекультивационных мероприятий по "
       "восстановлению нарушенных земель.")
NXT = ("В целях предотвращения деградации и гибели объектов животного и растительного мира предлагается комплекс "
       "основных мероприятий:")
H67 = "6.7. Мероприятия по охране объектов растительного и животного мира"


def _doc_67():
    return _doc(["6.6. Оценка ущерба водным биоресурсам", LONG, FAR, LONG, LONG, H67, REC, NXT,
                 "- ведение работ строго в границах отводимой территории;", "- запрещение выжигания растительности;",
                 LONG, LONG])


def test_p4_heading_inside_shall_and_duplicates(monkeypatch):
    DW = _no_project(monkeypatch)
    was = "Мероприятия по охране объектов растительного и животного мира\n" + REC
    new = "Ручьи б/н № 7 и № 8 в зоне работ не являются водными объектами рыбохозяйственного значения."
    # 6.1 №5 (прогон 17): новый текст п. 6.6 + заголовок 6.7 + абзац 6.7 + первая фраза следующего абзаца
    plan, _ = DW.plan_corrections(_doc_67(), [_ans("5", was, f"{new}\n\n{H67}\n\n{REC}\n{NXT}")])
    assert plan[0]["mode"] == "manual" and "повторяется текст" in plan[0]["hint"], plan[0]
    plan, _ = DW.plan_corrections(_doc_67(), [_ans("5", was, f"{new}\n\n{H67}\n\n{REC}")])
    assert plan[0]["mode"] == "manual" and "заголовок пункта «6.7. Мероприятия" in plan[0]["hint"], plan[0]
    assert DW._shall_heading("3.3.1. Воздействие на воздух В период работ…", "3.3.1. Воздействие на воздух") == ""
    # «стало» повторяет абзац, который стоит ниже окна
    plan, _ = DW.plan_corrections(_doc_67(), [_ans("5", REC, REC + " Дополнительно засеваются травы.\n" + NXT)])
    assert plan[0]["mode"] == "manual" and "повторяется текст" in plan[0]["hint"], plan[0]
    # … и абзац из другого пункта тома (п. 6.6)
    plan, _ = DW.plan_corrections(_doc_67(), [_ans("5", REC, REC + " Дополнительно засеваются травы.\n" + FAR)])
    assert plan[0]["mode"] == "manual" and "п. 6.6" in plan[0]["hint"] and "дважды" in plan[0]["hint"], plan[0]
    # обычное уточнение абзаца — замена
    plan, _ = DW.plan_corrections(_doc_67(), [_ans("5", REC, REC.replace("земель.", "земель и посев трав."))])
    assert plan[0]["mode"] == "replace", plan[0].get("hint")


# ───────────── п.5: заглушка вместо значения из тома ─────────────
def test_p5_placeholder_wipes_value_of_volume(monkeypatch):
    from pmoos.output import docx_writer as DW
    cert_w = ("комплексу УПРЗА «Эколог» (сертификат в системе Госстандарта РФ № РОСС RU.CG04.H00023), реализующему "
              "приложения МРР-2017, версия 4.70")
    assert DW.placeholder_wipes(cert_w, cert_w.replace("РОСС RU.CG04.H00023", "<номер сертификата>")) == \
        ["«РОСС RU.CG04.H00023» → «<номер сертификата>»"]
    pp_w = "В соответствии с постановлением Правительства РФ от 28.02.2019 № 206 «Об утверждении Положения»"
    assert DW.placeholder_wipes(pp_w, pp_w.replace("28.02.2019", "<дата>").replace("206", "<номер>")) == \
        ["«28.02.2019» → «<дата>»", "«206» → «<номер>»"]
    assert DW.placeholder_wipes(cert_w, cert_w.replace("«Эколог»", "[Название программы…]")) == \
        ["««Эколог»» → «[Название программы…]»"]
    assert DW.placeholder_wipes(pp_w, pp_w.replace("206", "____")) == ["«206» → «____»"]
    # заглушка сторожа новизны «____ (уточнить)» и заглушка на месте обычных слов — не «значение тома»
    assert DW.placeholder_wipes("договор № 15 заключён", "договор ____ (уточнить) заключён") == []
    assert DW.placeholder_wipes("в металлический контейнер на площадке", "в <тип контейнера> на площадке") == []
    _no_project(monkeypatch)
    d = _doc(["3.3. Расчёт рассеивания", LONG, cert_w + ".", LONG, LONG])
    plan, _ = DW.plan_corrections(d, [_ans("11", cert_w, cert_w.replace("РОСС RU.CG04.H00023", "<номер сертификата>"))])
    assert plan[0]["mode"] == "manual" and plan[0]["hint"].startswith("заглушка вместо значения из тома: «РОСС")
    assert "расчёт" not in plan[0]["hint"]
    plan, _ = DW.plan_corrections(d, [_ans("11", cert_w, cert_w.replace("4.70", "____"), calc_task="Пересчитать выбросы")])
    assert plan[0]["hint"].startswith("заглушка вместо значения из тома: «4.70» → «____»") and \
        "Задание расчётчику" in plan[0]["hint"]


# ───────────── п.6: косметика вместо обоснования; ложное «ниже остался старый текст» ─────────────
W16 = ("Количество отходов черных металлов рассчитано на основании ведомостей объемов работ, удельным нормам потерь, "
       "а также согласно справочным данным.")
S16 = ("Количество отходов черных металлов рассчитано на основании проектных объемов работ, удельных норм потерь, "
       "а также согласно справочным данным.")


def test_p6_cosmetic_edit_and_false_old_text_below(monkeypatch):
    DW = _no_project(monkeypatch)
    d = _doc(["5.1. Виды и количество отходов", LONG, W16, LONG, LONG])
    rem = "Обосновать расчетные значения количества отходов черных металлов в тоннах"
    plan, _ = DW.plan_corrections(d, [_ans("16", W16, S16, remark=rem)])
    assert plan[0]["mode"] == "manual" and plan[0]["hint"].startswith(
        "правка не отвечает на замечание по существу: «стало» отличается от «было» только словами "
        "(«ведомостей» → «проектных»)") and "требует обоснования" in plan[0]["hint"]
    # замечание «уточнить формулировку» — то же изменение допустимо
    plan, _ = DW.plan_corrections(d, [_ans("16", W16, S16, remark="Уточнить формулировку о количестве отходов черных "
                                                                 "металлов")])
    assert plan[0]["mode"] == "replace", plan[0].get("hint")
    # с новыми числами — не косметика
    assert DW._cosmetic_only(W16, S16.replace("справочным данным", "справочным данным (2,5 %)"), rem) == ""
    # 6.1 №16: подпись таблицы ниже повторяет название отхода из «стало» — это не «старый текст»
    mark = "[изм. по замечанию №16]"
    shall = "Лом и отходы, содержащие незагрязненные черные металлы в виде изделий, кусков, несортированные. " + S16
    texts = [mark + " " + shall, "Таблица 5.4. Лом и отходы, содержащие незагрязненные черные металлы в виде изделий, "
             "кусков, несортированные", "Наименование", "Масса, т"]
    assert DW._old_text_below(texts, mark, shall) == ""
    texts2 = [mark + " " + shall, "Лом и отходы, содержащие незагрязненные черные металлы в виде изделий, кусков, "
              "несортированные.", W16]
    assert DW._old_text_below(texts2, mark, shall)


# ───────────── проверка: замена с неподтверждённой ссылкой ─────────────
def test_unconfirmed_reference_goes_manual(monkeypatch):
    DW = _no_project(monkeypatch)
    d = _doc(["2.1.4. Характер землепользования района", LONG, W7, LONG, LONG])
    plan, _ = DW.plan_corrections(d, [_ans("52", W7, W7.replace("пунктов,", "пунктов (согласно ст. 87 Земельного "
                                                                          "кодекса РФ),"), remark=REM_LAND)])
    assert plan[0]["mode"] == "manual" and "ст. 87" in plan[0]["hint"] and "проверить и внести вручную" in plan[0]["hint"]


# ───────────── п.7: один источник истины — статус строки перечня ─────────────
SENT = "Construction waste is taken to the landfill under the contract with the regional operator number 5."
SH_EN = "Construction waste is taken to the licensed landfill under the contract with the regional operator number 5."


def _vol_en(path):
    import fitz
    # Оба проверяемых тома должны содержать указанный в адресе п. 5.
    d = _doc(["5. Waste disposal", LONG_EN, LONG_EN, LONG_EN, SENT, LONG_EN, LONG_EN])
    (path.parent / "_orig").mkdir(exist_ok=True)
    d.save(str(path))
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((40, 55), "5. Waste disposal", fontsize=8)
    page.insert_text((40, 80), SENT, fontsize=8)
    pdf.save(str(path.parent / "_orig" / (path.stem + ".pdf")))
    pdf.close()


def test_p7_status_is_one_source_of_truth(tmp_path, monkeypatch):
    import fitz
    from docx import Document
    from pmoos.output import docx_writer as DW
    from pmoos.output.changes_table import changes_rows
    s1, s2 = tmp_path / "Том 6.1.docx", tmp_path / "Том 6.2.docx"
    _vol_en(s1)
    _vol_en(s2)
    kw = dict(remark="Specify construction waste landfill contract regional operator", target_volumes=["6.1", "6.2"],
              edit_location="Том 6.1, п. 5; Том 6.2, п. 5")
    # №1 — одна верхняя правка на два тома (без данных ПК); №2 — ручная («ПРАВКА НЕ ЗАВЕРШЕНА») в том же абзаце тома 6.2:
    # у №1 в томе 6.2 — «⚠ та же тема …», в томе 6.1 — «✓ заменено»
    _project(tmp_path, monkeypatch, "P7", [
        _ans("1", SENT, SH_EN, **kw),
        _ans("2", SENT, "Waste goes to the operator.", answer_overclaims=True, remark=kw["remark"],
             target_volumes=["6.2"], edit_location="Том 6.2, п. 5")])
    outs, failed = DW.write_corrected_volumes("P7", [str(s1), str(s2)])
    assert not failed
    st = DW.volume_statuses("P7")
    assert st["1"]["6.1"]["status"] == "✓ заменено" and st["1"]["6.2"]["status"].startswith("⚠ заменено — та же тема")
    assert st["1"]["6.2"]["found"].startswith("Construction waste")
    out_dir = DW.project_paths("P7")["out"]
    # примечание Word: у «⚠» — та же строка перечня, у «✓» — без неё
    c1 = [c.text for c in Document(str(out_dir / "Том 6.1_КОРР.docx" if (out_dir / "Том 6.1_КОРР.docx").exists()
                                       else out_dir / "Том 6.1_РАБОЧАЯ_КОПИЯ.docx")).comments]
    c2 = [c.text for c in Document(str(out_dir / "Том 6.2_РАБОЧАЯ_КОПИЯ.docx")).comments]
    assert len(c1) == 1 and "⚠" not in c1[0]
    assert len(c2) == 1 and c2[0].startswith("изм. по замечанию №1") and "⚠ ПРОВЕРИТЬ: заменено — та же тема" in c2[0]
    # PDF тома 6.2 — та же ⚠
    d2 = fitz.open(str(out_dir / "Том 6.2_ПРАВКИ.pdf"))
    notes = [a.info.get("content", "") for pg in d2 for a in pg.annots() if a.type[1] == "Text"]
    d2.close()
    n1 = [t for t in notes if t.startswith("ПРАВКА ПО ЗАМЕЧАНИЮ №1")]
    assert n1 and "⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ: заменено — та же тема" in n1[0]
    # ТАБЛИЦА изменений: верхняя правка в двух томах — по строке на том, статус — из перечня тома
    rows = [r for r in changes_rows("P7") if r["number"] == "1"]
    assert [r["volume"] for r in rows] == ["6.1", "6.2"]
    # У обоих томов есть парные PDF в _orig. Проверяем те же статусы именно в копиях.
    prefix = "В рабочей копии Word из PDF — "
    assert rows[0]["location"] == "Том 6.1, п. 5" and rows[0]["vol_status"] == prefix + "✓ заменено\nИсходный PDF не исправлен."
    assert rows[1]["location"] == "Том 6.2, п. 5" and rows[1]["vol_status"].startswith(prefix + "⚠ заменено — та же тема")
    r2 = [r for r in changes_rows("P7") if r["number"] == "2"]
    assert len(r2) == 1 and r2[0]["vol_status"].startswith(prefix + "вручную — ответ помечен")
    assert all(r["vol_status"].endswith("Исходный PDF не исправлен.") for r in rows + r2)
    # ответы изменены после корректировки — статусы перечня устарели и не берутся
    import os
    import time
    pa = DW.project_paths("P7")["answers"]
    # ревью v0.59b (F21): изменённость — по отпечатку ответа в строке перечня, не по времени файла: меняем сами ответы
    data = json.loads(pa.read_text(encoding="utf-8"))
    for a in data["answers"]:
        a["edit_shall"] = (a.get("edit_shall") or "") + " Дополнено."
    pa.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.utime(pa, (time.time() + 5, time.time() + 5))
    # v0.59b, Т14а, п.6: статусы устаревшего перечня показываются с пометкой «по записи томов от …», а не прячутся
    vs = DW.volume_statuses("P7")
    assert vs and all("по записи томов" in d.get("stale", "") for per in vs.values() for d in per.values())
    assert all("(по записи томов" in r["vol_status"] for r in changes_rows("P7") if r.get("vol_status"))
    # строки по томам — как при свежем перечне (раньше при устаревшем верхняя правка схлопывалась в одну строку)
    assert [r["volume"] for r in changes_rows("P7") if r["number"] == "1"] == ["6.1", "6.2"]


def test_p7_pdf_finds_replaced_text_of_volume(tmp_path):
    """6.2/6.3 №5 (прогон 17): «было» ответа — текст другого тома, в PDF его нет, а docx заменён — PDF писал «место не
    подтверждено». Теперь место ищется по тексту, который в томе действительно заменён."""
    import fitz
    from pmoos.output.pdf_patch import annotate_pdf
    pdf = fitz.open()
    pdf.new_page().insert_text((40, 80), SENT, fontsize=8)
    src = tmp_path / "v.pdf"
    pdf.save(str(src))
    pdf.close()
    other = SENT.replace("number 5", "number 7")
    it = {"number": "5", "edit_was": other, "edit_shall": SH_EN, "edit_location": "Том 6.2", "applied": True,
          "found_texts": [SENT]}
    earlier = annotate_pdf(src, [it], tmp_path / "conflict.pdf")
    assert earlier["rows"][0]["status"] != "аннотация" and "7" in earlier["rows"][0]["reason"]
    it["edit_was"] = SENT.replace("regional operator", "municipal operator")
    rep = annotate_pdf(src, [it], tmp_path / "o.pdf")
    assert rep["rows"][0]["status"] == "аннотация", rep["rows"]
    # без found_texts и не найдено — у внесённой правки не «НЕ ПОДТВЕРЖДЕНА ПРОГРАММОЙ»
    it2 = dict(it, found_texts=[], edit_location="стр. 1")
    rep2 = annotate_pdf(src, [it2], tmp_path / "o2.pdf")
    d = fitz.open(str(tmp_path / "o2.pdf"))
    notes = [a.info.get("content", "") for pg in d for a in pg.annots() if a.type[1] == "Text"]
    d.close()
    assert rep2["rows"][0]["status"] in ("выноска у пункта", "сводка на стр. 1", "выноска у похожего текста")
    assert notes and "НЕ ПОДТВЕРЖДЕНА ПРОГРАММОЙ" not in notes[0] and "в PDF не найдено дословно" in notes[0]


def test_p7_pdf_keeps_conflict_reason_of_long_hint(tmp_path):
    """Доработка п.2: у ручной строки причина из частей («своя причина; противоречит правке №7 …») — в выноске PDF она
    обрезалась на 300 знаков посреди слова («— сог»): главная часть терялась."""
    import fitz
    from pmoos.output.pdf_patch import annotate_pdf, _clip_phrases
    own = ("замена стёрла бы сведения из «было»: водный фонд; найденное место: «" + "Трасса объекта " * 12 + "»")
    conflict = "противоречит правке №7 того же тома (та же тема: категория, земель…) — согласуйте и внесите вручную"
    warn = own + "; " + conflict
    assert len(warn) > 300 and _clip_phrases(warn) == warn
    long_ = "; ".join(f"часть {i} " + "х" * 60 for i in range(12))
    cut = _clip_phrases(long_)
    assert len(cut) <= 602 and cut.endswith(" …") and cut[:-2] in long_ and long_[len(cut) - 2:].startswith("; ")
    pdf = fitz.open()
    pdf.new_page().insert_text((40, 80), SENT, fontsize=8)
    src = tmp_path / "v.pdf"
    pdf.save(str(src))
    pdf.close()
    it = {"number": "1", "edit_was": SENT, "edit_shall": SH_EN, "edit_location": "Том 6.1", "warn": "⚠ " + warn}
    annotate_pdf(src, [it], tmp_path / "o.pdf")
    d = fitz.open(str(tmp_path / "o.pdf"))
    notes = [a.info.get("content", "") for pg in d for a in pg.annots() if a.type[1] == "Text"]
    d.close()
    assert notes and conflict in notes[0], notes
    # ТАБЛИЦА изменений: статус «в томе: вручную — причина» — тоже целиком (было: 220 знаков, «…правке №7 того ж»)
    from pmoos.output.changes_table import _vol_status
    vs = _vol_status({"status": "вручную", "note": "в разделе ручного размещения; " + warn})
    assert vs == "в томе: вручную — " + warn, vs


def test_p2_manual_edit_contradicting_two_applied_edits(monkeypatch):
    # ручная правка о двух темах сразу противоречит двум разным внесённым — вручную уходят ОБЕ внесённые (не только
    # первая найденная)
    DW = _no_project(monkeypatch)
    wn = ("Эквивалентный уровень шума на границе ближайшей жилой застройки в дневное время составляет 45 дБА, "
          "максимальный уровень звука не превышает нормативов.")
    doc = _doc(["1. Общие сведения", LONG, LONG, W7, LONG, LONG, "2.1.4. Характер землепользования района", LONG,
                LONG, W1, LONG, LONG, "3.1. Шумовое воздействие", LONG, wn, LONG, LONG])
    s1 = S1 + " " + wn.replace("45 дБА", "43 дБА")
    plan, _ = DW.plan_corrections(doc, [_ans("1", W1, s1, remark=REM_LAND, answer_overclaims=True),
                                        _ans("7", W7, S7, remark=REM_LAND),
                                        _ans("9", wn, wn.replace("45 дБА", "44 дБА"), remark="уровень шума")])
    by = {e["number"]: e for e in plan}
    assert by["7"]["mode"] == "manual" and by["9"]["mode"] == "manual", (by["7"].get("hint"), by["9"].get("hint"))
    assert by["7"]["conflict_with"] == ["1"] and by["9"]["conflict_with"] == ["1"]
    assert by["1"]["conflict_with"] == ["7", "9"] and "противоречит правке №7, №9 того же тома" in by["1"]["hint"]
