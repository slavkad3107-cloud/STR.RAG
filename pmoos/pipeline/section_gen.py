"""ГЕНЕРАЦИЯ РАЗДЕЛА ИИ по исходным данным ДРУГИХ разделов ПД (v0.48 → v0.56).

ТЗ: «по исходным данным из разделов проектной документации (без ООС/ИЭИ/
ОЦЕНКИ) осуществить генерацию этих разделов в автоматическом режиме».

Схема (честная, без выдумок):
  для каждой главы целевого раздела (структура — по эталонам пользователя,
  см. output/section_draft.CHAPTERS) → поиск по базе проекта фрагментов из
  разделов-источников (ТКР/ПОС/КР/ТХ/изыскания…) + показатели из ДАННЫХ →
  ИИ пишет текст главы ТОЛЬКО по этим фрагментам, каждое утверждение с
  пометкой источника [файл, стр.], а чего нет в данных — помечает
  «◈ ВНЕСТИ: …». Итог — docx с главами, источниками и ведомостью пробелов.

v0.56 (приёмка Т7, прогон 5): фрагменты — вокруг найденного чанка (а не начало
склейки соседей); «недостаточно» при найденных фрагментах → повторный запрос
«напиши подтверждённое»; показатели тома самого раздела (ООС) — только во втором
заходе и со смыслом из источника; сторожа: числа без опоры в источниках, значения
одного пускового комплекса, период значения из тома ООС, ссылки на файлы базы,
расшифровки ИЗА/ПСП, промилле; docx со стилями «Заголовок 1–3».

v0.56 (приёмка Т8, Б-Т8-4): сверка значений с источниками — со страницей своей ссылки, со своим пусковым
комплексом (заголовок, подпись перечня, строка и столбец «ПК N»), с единицей и ролью в источнике (т/год и г/с не
выдаются за мг/м³, итог «Всего веществ» — за вещество); кратности и доли ПДК ИИ не вычисляет; обрыв ответа ИИ —
повтор с бо́льшим max_tokens, продолжение с оборванной строки, иначе «◈ ОБРЫВ»; таблица во фрагменте — до конца
(до 3 500 знаков); оценка рыночной стоимости не идёт в природные условия.

Работает ФОНОВЫМ процессом (как ответы на замечания): состояние в
section_gen_state.json (прогресс/пульс/стоп), журнал в section_gen_log.txt.
"""
from __future__ import annotations

import bisect
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..paths import project_paths, APP_ROOT

_SYS = (
    "Ты — главный инженер проекта, пишешь ПОДРАЗДЕЛ раздела проектной документации "
    "«{target}» (Постановление Правительства РФ № 87, п. 25) по исходным данным "
    "других разделов проекта. Пиши официальным техническим языком, связным текстом "
    "с абзацами; таблицы — в markdown (| колонка | колонка |); внутренние заголовки подраздела — "
    "отдельной строкой «### Заголовок» БЕЗ номера (номера глав и подразделов задаёт форма раздела, "
    "свои «1.», «2.» не ставь), перечисления — списком «— …». "
    "СТРОГО: используй ТОЛЬКО факты из предоставленных фрагментов и показателей; "
    "после каждого факта ставь ссылку на источник в квадратных скобках вида "
    "[файл, место] — имя файла пиши точно как в заголовке фрагмента. Ничего не выдумывай и не пиши общих "
    "слов «в соответствии с требованиями» без конкретики. ПЕРВОЙ СТРОКОЙ ответа дай вердикт: "
    "«СТАТУС: ДОСТАТОЧНО» — если данных хватает написать подраздел по существу, "
    "или «СТАТУС: НЕДОСТАТОЧНО — нужно: …» (перечисли, какие документы/данные и "
    "из какого раздела нужны) — тогда текст подраздела НЕ пиши. Отдельные "
    "пробелы внутри достаточного текста помечай строкой «◈ ВНЕСТИ: …». "
    "Не повторяй текст замечаний экспертизы, не пиши вступлений и извинений. "
    "ВЫВОДЫ О СОСТОЯНИИ СРЕДЫ («не выявлено», «соответствует нормам», «без ограничений», «отсутствуют») "
    "пиши ТОЛЬКО если во фрагменте прямо приведён результат обследования/измерения именно этого объекта "
    "(почвы ≠ воды ≠ воздух); требования норм, таблицы ПДК, общие определения и перечни запретов "
    "результатом не являются; опасные процессы (эрозия, подтопление, карст) приписывай участку, только если "
    "в источнике прямо сказано, что они на участке выявлены. Вывод одного тома или раздела (например, о выносе кабеля связи) не "
    "распространяй на весь объект — пиши, к чему он относится. "
    "Не приводи фамилии и инициалы людей (исполнители, подписи из штампов). Не пиши общих ссылок вида "
    "«[соответствующие источники]» — только конкретный [файл, место]. Показатель одного пускового "
    "комплекса не выдавай за показатель всего объекта; в таблицах выбросов, шума и отходов подписывай "
    "период (строительство или эксплуатация) и пусковой комплекс, значения разных периодов и комплексов "
    "не смешивай. Не вычисляй итоги, суммы, средние и пересчёты, которых нет во фрагментах. "
    "Единицы пиши как в источнике: промилле (‰) не превращай в проценты, кубометры — в тонны. "
    "Сокращения расшифровывай только по источнику (ИЗА — источник загрязнения атмосферы, ПСП — "
    "плодородный слой почвы, ЗВ — загрязняющие вещества); нет расшифровки в источнике — не расшифровывай. "
    "Мероприятия, программы, графики и периодичность контроля приводи только те, что названы во "
    "фрагментах. Формулы пиши обычным текстом, без LaTeX."
)
_USER = (
    "РАЗДЕЛ: {target}\nПОДРАЗДЕЛ {n}: {chapter}\n"
    "ЧТО ДОЛЖЕН СОДЕРЖАТЬ (по форме раздела): {needs}\n\n"
    "ПОКАЗАТЕЛИ ПРОЕКТА ИЗ БАЗЫ (значение · источник):\n{indicators}\n\n"
    "ФРАГМЕНТЫ РАЗДЕЛОВ-ИСТОЧНИКОВ:\n{fragments}\n\n"
    "Сначала строка «СТАТУС: …», затем (если ДОСТАТОЧНО) текст подраздела "
    "«{chapter}» (300–1200 слов)."
)
# ПОВТОРНЫЙ ЗАПРОС (приёмка Т7, находка 4: у 13 из 15 пустых подразделов нужные сведения лежали на
# найденных страницах — частичный текст с «◈ ВНЕСТИ» лучше пустой заглушки)
_USER_PARTIAL = (
    "\n\nПОВТОРНЫЙ ЗАПРОС. Ты ответил, что данных недостаточно (нужно: {need}). Частичный текст лучше "
    "пустого подраздела: напиши подраздел ТОЛЬКО из того, что прямо подтверждено приведёнными фрагментами "
    "и показателями (со ссылками [файл, место]), а для каждого недостающего пункта — отдельную строку "
    "«◈ ВНЕСТИ: что именно и из какого раздела». Первой строкой дай «СТАТУС: ЧАСТИЧНО». Если во "
    "фрагментах нет НИЧЕГО по теме подраздела — ответь одной строкой «СТАТУС: НЕДОСТАТОЧНО — нужно: …»."
)

# ─────────────────── ФОРМА РАЗДЕЛА ООС ───────────────────
# По принятому эталону пользователя «Раздел ПД №8 АК-01-25-ООС» (ООО «ИНТЕГРА»,
# 337 стр., OneDrive\Формы\Разработка\ООС — оглавление тома) и п. 25 ПП РФ № 87
# (текстовая часть: результаты оценки воздействия; перечень мероприятий по
# предотвращению/снижению воздействия — воздух, воды, земли/почвы, отходы,
# растительный и животный мир, физические факторы; ПЭК; затраты; графическая
# часть). needs — что нужно для генерации подраздела, keys — слова-признаки
# исходных данных (подсказка ИИ и ведомости).
OOS_FORM: list[dict] = [
    {"n": "1", "title": "Введение", "subs": [
        {"n": "1", "title": "Введение (основание, цель, состав исходных данных)",
         "needs": "ПЗ: наименование и адрес объекта, заказчик, основание для "
                  "проектирования (ТЗ), перечень исходных данных (отчёты изысканий)"}]},
    {"n": "2", "title": "Характеристика природных условий района", "subs": [
        {"n": "2.1", "title": "Местоположение и рельеф",
         "needs": "ПЗ/ПЗУ (ППО): местоположение участка; ИГИ/ИЭИ: геоморфология, рельеф, отметки"},
        {"n": "2.2", "title": "Климатические характеристики",
         "needs": "ИЭИ/ИГМИ или справка ЦГМС о климате: температуры, осадки, ветер (роза), "
                  "коэффициент А, скорость ветра 5 %, глубина промерзания"},
        {"n": "2.3", "title": "Геолого-гидрогеологическая характеристика территории",
         "needs": "ИГИ: геологическое строение, грунты, уровень грунтовых вод, опасные процессы"},
        {"n": "2.4", "title": "Характеристика почвенного покрова",
         "needs": "ИЭИ: типы почв, мощность плодородного слоя, загрязнение почв (протоколы)"},
        {"n": "2.5", "title": "Современное состояние окружающей среды (воздух, почвы, "
                               "радиационная обстановка, физические факторы)",
         "needs": "ИЭИ: справка о фоновых концентрациях, протоколы измерений воздуха, почв, "
                  "радиационного обследования, шума"},
        {"n": "2.6", "title": "Характеристика растительного и животного мира",
         "needs": "ИЭИ: растительность, животный мир, редкие и охраняемые виды (Красные книги)"},
        {"n": "2.7", "title": "Состояние водных ресурсов",
         "needs": "ИГМИ/ИЭИ: водные объекты, водоохранные зоны, гидрологический режим, качество вод"},
        {"n": "2.8", "title": "Особо охраняемые природные территории и зоны с особыми "
                               "условиями использования территорий",
         "needs": "ИЭИ, письма уполномоченных органов: ООПТ, ЗОУИТ, ОКН, СЗЗ, ЗСО, водоохранные зоны"}]},
    {"n": "3", "title": "Проектные решения", "subs": [
        {"n": "3", "title": "Проектные решения (краткая характеристика объекта, технологии, "
                            "организация строительства)",
         "needs": "ПЗ, ПЗУ/ППО, АР/ТКР, ИОС, ПОС: состав объекта, технико-экономические "
                  "показатели, технологии, сроки и организация строительства, техника"}]},
    {"n": "4", "title": "Охрана земельных ресурсов", "subs": [
        {"n": "4.1", "title": "Оценка воздействия объекта на земельные ресурсы",
         "needs": "ПЗУ/ППО, ПОС: площади постоянного и временного отвода, категории земель, "
                  "снятие плодородного слоя, нарушение земель"},
        {"n": "4.2", "title": "Мероприятия по охране земельных ресурсов",
         "needs": "ПОС/ППО: рекультивация, хранение ПСП, защита от загрязнения и эрозии"}]},
    {"n": "5", "title": "Охрана атмосферного воздуха", "subs": [
        {"n": "5.1", "title": "Оценка воздействия на атмосферный воздух в период строительства",
         "needs": "расчёт выбросов на период строительства (ИЗА, вещества, г/с и т/год), "
                  "расчёт рассеивания, ПОС: техника и объёмы работ, справка о фоне"},
        {"n": "5.2", "title": "Оценка воздействия на атмосферный воздух в период эксплуатации",
         "needs": "расчёт выбросов на период эксплуатации (источники, вещества), расчёт "
                  "рассеивания, ИОС: котельная, вентиляция, стоянки"},
        {"n": "5.3", "title": "Мероприятия по охране атмосферного воздуха",
         "needs": "ПОС и ИОС: пылеподавление, режим работы техники, газоочистка; мероприятия при НМУ"},
        {"n": "5.4", "title": "Предложения по нормативам допустимых выбросов",
         "needs": "результаты расчёта рассеивания: перечень веществ и ИЗА с предлагаемыми "
                  "нормативами г/с и т/год"}]},
    {"n": "6", "title": "Мероприятия по охране и рациональному использованию водных ресурсов", "subs": [
        {"n": "6.1", "title": "Оценка воздействия на водные ресурсы в период строительства",
         "needs": "ПОС: водопотребление и водоотведение стройплощадки, поверхностный сток, "
                  "ИГМИ: водные объекты и водоохранные зоны"},
        {"n": "6.2", "title": "Оценка воздействия на водные ресурсы в период эксплуатации",
         "needs": "ИОС (ВК/НВК): балансы водопотребления и водоотведения, очистные "
                  "сооружения, качество стоков, договор на приём стоков"},
        {"n": "6.3", "title": "Мероприятия по охране поверхностных и подземных вод от истощения "
                               "и загрязнения",
         "needs": "ИОС/ПОС: очистка стоков, водоотвод, защита водных объектов"},
        {"n": "6.4", "title": "Мероприятия по предотвращению вторичного загрязнения воды систем "
                               "хозяйственно-питьевого водоснабжения",
         "needs": "ИОС (ВК): источник водоснабжения, ЗСО, материалы труб, обеззараживание"}]},
    {"n": "7", "title": "Охрана растительного и животного мира", "subs": [
        {"n": "7.1", "title": "Оценка воздействия и мероприятия по охране растительного и животного мира",
         "needs": "ИЭИ: растительность и животный мир участка, ПЗУ/ППО: вырубка, "
                  "компенсационное озеленение, ограждения, сроки работ"}]},
    {"n": "8", "title": "Акустическое воздействие объекта на прилегающую территорию", "subs": [
        {"n": "8.1", "title": "Оценка акустического воздействия строительных работ",
         "needs": "расчёт шума на период строительства, ПОС: техника, режим работ, "
                  "расстояния до жилой застройки"},
        {"n": "8.2", "title": "Оценка акустического воздействия при эксплуатации объекта",
         "needs": "расчёт шума на период эксплуатации, ИОС: источники шума (вентиляция, "
                  "трансформаторы, транспорт), протоколы замеров"}]},
    {"n": "9", "title": "Мероприятия по сбору, использованию, обезвреживанию, транспортировке "
                        "и размещению отходов", "subs": [
        {"n": "9.1", "title": "Перечень и характеристики отходов периода строительства",
         "needs": "ПОС/СМ: ведомость объёмов работ, материалы; расчёт образования отходов, "
                  "коды ФККО, классы опасности"},
        {"n": "9.2", "title": "Мероприятия по снижению воздействия строительных отходов",
         "needs": "ПОС: накопление, вывоз, договоры/КП на приём отходов"},
        {"n": "9.3", "title": "Перечень и характеристики отходов периода эксплуатации",
         "needs": "ТХ/ИОС: технологические процессы, численность персонала, нормативы образования"},
        {"n": "9.4", "title": "Мероприятия по снижению воздействия отходов в период эксплуатации",
         "needs": "ИОС/ПЗУ: площадки накопления, контейнеры, договоры на вывоз"}]},
    {"n": "10", "title": "Перечень затрат на реализацию природоохранных мероприятий и "
                         "компенсационных выплат", "subs": [
        {"n": "10.1", "title": "Оценка компенсационных выплат за выбросы в атмосферный воздух",
         "needs": "валовые выбросы т/год по веществам (строительство и эксплуатация), ставки платы"},
        {"n": "10.2", "title": "Оценка компенсационных выплат за размещение отходов",
         "needs": "количество отходов т/год по классам опасности, ставки платы"}]},
    {"n": "11", "title": "Программа производственного экологического контроля (мониторинга)", "subs": [
        {"n": "11.1", "title": "Программа ПЭК в период строительства",
         "needs": "результаты глав 5–9: контролируемые показатели, точки, периодичность"},
        {"n": "11.2", "title": "Программа ПЭК в период эксплуатации, план-график",
         "needs": "ИОС/ТХ: источники воздействия, точки контроля, периодичность, исполнители"}]},
]
OOS_APPENDICES_TEXT = [
    "Справка о климатических характеристиках", "Справка о фоновых концентрациях / "
    "протокол измерений атмосферного воздуха", "Письма уполномоченных органов (ООПТ, "
    "ЗОУИТ, ОКН)", "Ведомость основных объёмов работ", "Расчёт выбросов ЗВ на период "
    "строительства", "Расчёт рассеивания ЗВ на период строительства", "Расчёт выбросов ЗВ "
    "на период эксплуатации", "Расчёт рассеивания ЗВ на период эксплуатации", "Расчёт "
    "акустического воздействия на период строительства", "Расчёт акустического воздействия "
    "на период эксплуатации", "Протоколы замеров уровня шума", "Договор на приём стоков",
    "Договор / КП на приём отходов",
]
OOS_APPENDICES_GRAPHIC = [
    "Ситуационный план", "Карта-схема источников выбросов ЗВ, источников шума и расчётных "
    "точек на период строительства", "Карта-схема источников выбросов ЗВ, источников шума и "
    "расчётных точек на период эксплуатации",
]


def form_units(target: str) -> list[dict]:
    """Единицы генерации: для ООС — подразделы формы (с заголовками глав), для
    остальных разделов — главы CHAPTERS без подразделов."""
    from ..output.section_draft import CHAPTERS
    units: list[dict] = []
    if target == "OOS":
        for ch in OOS_FORM:
            single = len(ch["subs"]) == 1 and ch["subs"][0]["n"] == ch["n"]
            for i, s in enumerate(ch["subs"]):
                units.append({"n": s["n"], "title": s["title"], "needs": s["needs"],
                              "chapter": ch["title"] if (i == 0 and not single) else "",
                              "chapter_n": ch["n"], "level": 1 if single else 2})
        return units
    chapters = CHAPTERS.get(target) or CHAPTERS["OOS"]
    for i, c in enumerate(chapters, start=1):
        units.append({"n": str(i), "title": c, "needs": "исходные данные других разделов "
                      "проекта и изысканий по теме главы", "chapter": "", "chapter_n": str(i),
                      "level": 1})
    return units


_STATUS_RX = re.compile(r"^[\s*_#>]*СТАТУС\s*:\s*[*_]*\s*(ДОСТАТОЧНО|НЕДОСТАТОЧНО|ЧАСТИЧНО)[^\n]*", re.I | re.M)


def _parse_status(text: str) -> tuple[bool, str, str]:
    """(достаточно?, что нужно, текст без строки статуса). Модель может обернуть
    строку статуса в markdown («**СТАТУС: …**») и продолжить перечень «нужно»
    списком на следующих строках — забираем его целиком (16.09.2026).
    «СТАТУС: ЧАСТИЧНО» (ответ на повторный запрос) — текст есть."""
    m = _STATUS_RX.search(text or "")
    if not m:
        return True, "", (text or "").strip()
    ok = m.group(1).upper() in ("ДОСТАТОЧНО", "ЧАСТИЧНО")
    line = m.group(0)
    need = "" if ok else re.sub(
        r"^[\s*_#>]*СТАТУС\s*:\s*[*_]*\s*НЕДОСТАТОЧНО\s*[*_]*\s*[—\-–:]*\s*(нужно\s*:)?\s*", "",
        line, flags=re.I).strip(" *_:")
    end = m.end()
    if not ok:
        # перечень «нужно» на следующих строках (маркеры списка) — до пустой строки
        tail = text[end:]
        items = []
        for ln in tail.splitlines():
            s = ln.strip()
            if not s:
                if items:
                    break
                continue
            if re.match(r"^(?:[-•*]|\d+[.)])\s+", s):
                items.append(re.sub(r"^(?:[-•*]|\d+[.)])\s+", "", s).strip(" *_"))
                end += len(ln) + 1
            else:
                break
        if items:
            need = (need + "; " if need else "") + "; ".join(items)
    rest = (text[:m.start()] + text[end:]).strip()
    return ok, need, rest


def _tidy(s: str) -> str:
    """Фраза для заглушки/ведомости: один пробел, без «..», «:;» и хвостовой пунктуации."""
    s = re.sub(r"\s+", " ", _norm_chars(s or "")).strip()
    s = re.sub(r":\s*;", ":", s)
    s = re.sub(r"\.{2,}", ".", s)
    s = re.sub(r"(?<!\b[а-яё])\.\s*;", ";", s)          # «(с указанием статуса).; Данные…» → «…); Данные…»
    return s.strip(" .;,:")


def _join_need(*parts: str) -> str:
    items = [_tidy(p) for p in parts if _tidy(p)]
    return ". ".join(items) + ("." if items else "")


def _pages_by_file(sources: list[str] | None, limit: int = 12) -> str:
    """«ИЭИ.pdf стр. 38 (таблица)», «ИЭИ.pdf стр. 38», «ИЭИ.pdf стр. 64» → «ИЭИ.pdf — стр. 38, 64» (ревью: в заглушке
    одна страница повторялась как «стр. 38 (таблица); … стр. 38»)."""
    files: dict[str, list[str]] = {}
    for s in sources or []:
        m = re.match(r"^(.+?\.(?:pdf|docx?|xlsx?|rtf|txt|odt))\s*,?\s*(.*)$", (s or "").strip(), re.I)
        f, loc = (m.group(1), m.group(2)) if m else ((s or "").strip(), "")
        if not f:
            continue
        loc = re.sub(r"\s*\((?:таблица|табл\.?)\)\s*$", "", loc).strip()
        pages = files.setdefault(f, [])
        if loc and loc not in pages:
            pages.append(loc)
    out = []
    for f, pages in list(files.items())[:limit]:
        nums = [re.fullmatch(r"стр\.\s*(\d+)", p) for p in pages]
        if pages and all(nums):
            out.append(f"{f} — стр. " + ", ".join(x.group(1) for x in nums))
        else:
            out.append(f"{f} — " + ", ".join(pages) if pages else f)
    return "; ".join(out)


def placeholder_text(unit: dict, extra_need: str = "", hits: int = 0,
                     sources: list[str] | None = None, *, target_sources: list[str] | None = None,
                     retried: bool = False, retry_error: str = "", pass2_error: str = "") -> str:
    need = _tidy(unit.get("_needs") or unit.get("needs", ""))
    if hits == 0:
        return ("◈ ПОДРАЗДЕЛ НЕ СФОРМИРОВАН: в базе проекта не найдено фрагментов по теме подраздела.\n"
                f"Для генерации добавьте в базу проекта: {need}.")
    # ЧЕСТНАЯ ЗАГЛУШКА (приёмка Т7): фрагменты были — показываем, какие страницы просмотрены (все, а не 4)
    # и что ИИ счёл недостающим; второй заход по тому раздела — отдельной строкой. Это оценка ИИ, а не факт
    # отсутствия сведений (ревью: Т7 находил нужное на просмотренных страницах). Сбой связи — не «не дал текста»
    again = ", подраздел будет сформирован заново при следующем запуске генерации"
    if retry_error:
        tail = f"; повторный запрос не выполнен — ИИ был недоступен ({_clip(retry_error, 100)}){again}"
    elif retried:
        tail = "; повторный запрос «напишите только подтверждённое» тоже не дал текста"
    else:
        tail = ""
    if pass2_error:
        tail += f"; второй заход по тому раздела не выполнен — ИИ был недоступен ({_clip(pass2_error, 100)})" + \
            ("" if retry_error else again)
    lines = [f"◈ ПОДРАЗДЕЛ НЕ СФОРМИРОВАН: ИИ счёл найденные фрагменты ({hits}) недостаточными для текста "
             "подраздела (просмотренные страницы — ниже)" + tail + "."]
    extra = _tidy(extra_need)
    if extra:
        lines.append(f"Чего не хватает (по ответу ИИ): {extra}.")
    lines.append(f"По форме раздела нужно: {need}.")
    found = _pages_by_file(sources)
    if found:
        lines.append(f"Просмотренные страницы базы (проверьте — сведения могут быть там): {found}.")
    tfound = _pages_by_file(target_sources, 8)
    if tfound:
        lines.append(f"Существующий том раздела (второй заход): {tfound}.")
    lines.append("Если сведений действительно нет — дозагрузите документы и повторите генерацию.")
    return "\n".join(lines)


# ───────────────────── состояние фонового процесса ─────────────────────
def _state_path(project: str) -> Path:
    return project_paths(project)["root"] / "section_gen_state.json"


def log_path(project: str) -> Path:
    return project_paths(project)["root"] / "section_gen_log.txt"


def _stop_path(project: str) -> Path:
    return project_paths(project)["root"] / "section_gen_stop.flag"


def read_state(project: str) -> dict:
    p = _state_path(project)
    if not p.exists():
        return {"status": "idle", "total": 0, "done": 0, "message": "", "pid": 0}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"status": "idle", "total": 0, "done": 0, "message": "", "pid": 0}


import threading as _threading
_STATE_LOCK = _threading.Lock()


def write_state(project: str, st: dict) -> None:
    # ЗАМОК + tmp, уникальный для потока (18.09.2026: генерация дважды умирала на
    # 20-м подразделе — поток «пульса» и главный поток писали состояние через
    # один tmp-файл процесса, второй replace падал FileNotFoundError)
    with _STATE_LOCK:
        p = _state_path(project)
        p.parent.mkdir(parents=True, exist_ok=True)
        st["heartbeat"] = datetime.now().isoformat(timespec="seconds")
        tmp = p.with_suffix(f".{os.getpid()}.{_threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        for _ in range(6):
            try:
                tmp.replace(p)
                return
            except (PermissionError, FileNotFoundError):
                time.sleep(0.2)
                if not tmp.exists():
                    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            tmp.replace(p)
        except OSError:
            pass          # состояние вторично: сбой записи не должен убивать генерацию


def is_running(project: str) -> bool:
    st = read_state(project)
    if st.get("status") not in ("running", "starting"):
        return False
    try:
        age = (datetime.now() - datetime.fromisoformat(st.get("heartbeat") or "")).total_seconds()
    except (ValueError, TypeError):
        return False
    return age < 90


def stop_generation(project: str) -> bool:
    _stop_path(project).write_text("stop", encoding="utf-8")
    return True


def _progress(project: str, total: int, done: int, message: str, status: str = "running",
              **extra) -> None:
    st = read_state(project)
    st.update({"status": status, "total": total, "done": done, "message": message,
               "pid": os.getpid() if status == "running" else st.get("pid", 0)})
    st.update(extra)
    write_state(project, st)


# ───────────────────── символы и числа ─────────────────────
# неразрывный дефис U+2011 и узкие пробелы U+202F ИИ ставит в числа и ИМЕНА ФАЙЛОВ (приёмка Т7: 8 ссылок
# «717‑14‑15‑П‑1» вели на несуществующие файлы, 1153 узких пробела в тексте)
_CHARS = str.maketrans({"\u2011": "-", "\u2010": "-", "\u2012": "-", "\u00ad": None, "\u202f": " ",
                        "\u2009": " ", "\u00a0": " ", "\u2007": " ", "\u200b": None, "\ufeff": None,
                        "\u2060": None})


def _norm_chars(s: str) -> str:
    return (s or "").translate(_CHARS)


def _norm_fragment(s: str) -> str:
    """Текст фрагмента тома: «3„» — промилле, испорченное шрифтом PDF (ООС 6.1 стр. 69: «не менее 3„»
    ИИ прочёл как «3 %»), «œ» — тире."""
    s = _norm_chars(s)
    s = re.sub(r"(?<=\d)\s?„", "‰", s)
    return s.replace("œ", "–")


def _num_f(x) -> float | None:
    try:
        return float(re.sub(r"\s", "", str(x)).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _same_num(a, b) -> bool:
    fa, fb = _num_f(a), _num_f(b)
    if fa is None or fb is None:
        return str(a or "").strip() == str(b or "").strip()
    return abs(fa - fb) <= 1e-9 * max(1.0, abs(fa), abs(fb))


def _close(a, b) -> bool:
    """3,82705 и 3,82706 — одно значение (округление), не отдельный вариант."""
    fa, fb = _num_f(a), _num_f(b)
    if fa is None or fb is None:
        return False
    return abs(fa - fb) <= 0.0005 * max(abs(fa), abs(fb), 1e-9)


# ───────────────────── сбор данных для главы ─────────────────────
def _base_files(project: str) -> set[str]:
    """Имена файлов базы объекта (index_state.json) — с ними сверяются ссылки ИИ."""
    try:
        p = project_paths(project)["index_state"]
        if not p.exists():
            return set()
        files = json.loads(p.read_text(encoding="utf-8")).get("files") or {}
        return {Path(str(rel)).name for rel in files}
    except Exception:  # noqa: BLE001
        return set()


_CORPUS: dict[str, tuple[Any, dict]] = {}


def _page_key(loc) -> str:
    m = re.search(r"\d+", str(loc or ""))
    return m.group(0) if m else str(loc or "")


def _corpus_pages(project: str, corpus=None) -> dict:
    """{(файл, номер страницы): [тексты чанков]} — для смысла значения в источнике. Корпус берётся у
    открытого поиска (corpus — объект с texts/payloads) или из кэша поиска bm25_corpus.pkl (векторная
    база не открывается); нет ни того, ни другого — {}."""
    hit = _CORPUS.get(project)
    if corpus is None and hit and hit[0][0] == "corp":
        return hit[1]          # корпус открытого поиска (run_section_gen) — без второй загрузки кэша с диска
    if corpus is not None:
        key: Any = ("corp", id(corpus))
        texts, pls = getattr(corpus, "texts", None) or [], getattr(corpus, "payloads", None) or []
    else:
        try:
            fp = project_paths(project)["root"] / "bm25_corpus.pkl"
            key = ("pkl", fp.stat().st_mtime)
        except Exception:  # noqa: BLE001 — нет кэша поиска / объекта
            return {}
        texts = pls = None
    hit = _CORPUS.get(project)
    if hit and hit[0] == key:
        return hit[1]
    if texts is None:
        try:
            import pickle
            with fp.open("rb") as f:
                data = pickle.load(f)
            texts, pls = data.get("texts") or [], data.get("payloads") or []
            data = None
        except Exception:  # noqa: BLE001
            return {}
    pages: dict = {}
    for t, pl in zip(texts, pls):
        pl = pl or {}
        pages.setdefault((str(pl.get("file") or ""), _page_key(pl.get("loc"))), []).append(t or "")
    _CORPUS.clear()
    _CORPUS[project] = (key, pages)
    return pages


_PERIOD_RX = {"эксплуатации": re.compile(r"эксплуатац", re.I),
              "строительства": re.compile(r"строительств|строительн\w*\s+работ|реконструкци", re.I)}


_FKKO_RX = re.compile(r"\b\d\s?\d{2}\s?\d{3}\s?\d{2}\s?\d{2}\s?\d\b")
_NUMRUN_RX = re.compile(r"(?:(?<![\w.,])[-–]?\d+(?:[.,]\d+)?(?![\w.,])[\s;|]*){2,}")
# «…)*(7,3км-5км)+9мес», «Р= …=48 чел.» — число внутри формулы; «(48 чел.)» в тексте — не формула
_FORMULA_PRE_RX = re.compile(r"(?:[=*/^×+]|\d\s*-)\s*\(?\s*$")
_FORMULA_POST_RX = re.compile(r"\s*(?:[-+*/=]\s*[\d(]|\)\s*[-+*/=])")


def _row_name(head: str) -> str:
    """Название строки таблицы PDF перед числами: «… 2 Отходы (мусор) от уборки полосы отвода … (вид обращения –
    размещение) 7 39 911 01 72 4 4 81,54» → «Отходы (мусор) от уборки полосы отвода … (вид обращения – размещение)»
    (ревью: в цитату шли код ФККО и колонки чисел)."""
    parts = [p.strip(" –-:;,|") for p in _NUMRUN_RX.split(_FKKO_RX.sub(" 0 0 ", head))]
    parts = [p for p in parts if len(re.findall(r"[А-Яа-яЁё]{3,}", p)) >= 2]
    return parts[-1] if parts else ""


def _value_quote(project: str, file: str, loc, value, unit: str = "", label: str = "") -> tuple[str, str]:
    """Смысл значения в источнике: (фраза вокруг числа, период «эксплуатации»/«строительства»/«»).
    «50,96 т/год» (ООС 6.3 стр. 95, строка таблицы) → название строки «Отходы (мусор) от уборки полосы отвода…»,
    период эксплуатации (приёмка Т7: подавался как строительные отходы). Число ищется вместе с единицей; число внутри
    формулы («(7,3км-5км)+9мес», «=48 чел.») смыслом не считается — тогда цитаты нет (ревью: формулы в промпте)."""
    texts = _corpus_pages(project).get((str(file or ""), _page_key(loc))) or []
    if not texts or not str(value or "").strip():
        return "", ""
    rxs = ([_value_rx(str(value), unit)] if (unit or "") in _UNIT_ALIAS else []) + [_value_rx(str(value))]
    lw = {w[:5] for w in re.findall(r"[а-яё]{4,}", (label or "").lower().replace("ё", "е"))}
    best, best_score, period = "", -1, ""
    for rx in rxs:
        for t in texts:
            s = _norm_fragment(re.sub(r"\s+", " ", t or ""))
            s = re.sub(r"(?<=[а-яё])-\s+(?=[а-яё])", "", s)       # переносы строк таблиц PDF: «от- вода» → «отвода»
            for m in rx.finditer(s):
                if _FORMULA_PRE_RX.search(s[max(0, m.start() - 14):m.start()]) or \
                        _FORMULA_POST_RX.match(s[m.end():m.end() + 8]):
                    continue                                      # число внутри формулы — не смысл
                a = max(0, m.start() - 170)
                cut = max(s.rfind(". ", a, m.start()), s.rfind("; ", a, m.start()))
                a = cut + 2 if cut >= 0 else a
                head = s[a:m.start()]
                if re.search(r"\d\s*[|;]?\s*$", head):
                    frag = _row_name(head)                        # строка таблицы: смысл — её название
                else:
                    b = min(len(s), m.end() + 90)
                    cut2 = s.find(". ", m.end(), b)
                    b = cut2 + 1 if cut2 >= 0 else b
                    # начало без слов («2 415 01 52 4 4 0,050 …», «T T H H 0,8 …» — обрывки таблиц) — с первого слова
                    lead = re.search(r"[А-ЯЁ][а-яё]{2,}|[а-яё]{4,}", head)
                    if lead and lead.start() > 0 and not re.search(r"[А-Яа-яЁё]{3,}", head[:lead.start()]):
                        a += lead.start()
                    frag = s[a:b].strip()
                    if len(frag) > 240:                           # обрезаем начало, а не само число
                        frag = "…" + frag[len(frag) - 240:].split(" ", 1)[-1]
                if len(re.findall(r"[А-Яа-яЁё]{3,}", frag)) < 2:
                    continue
                words = {w[:5] for w in re.findall(r"[а-яё]{4,}", frag.lower().replace("ё", "е"))}
                score = len(re.findall(r"[А-Яа-яЁё]{3,}", frag)) + 5 * len(lw & words)
                if score > best_score:
                    best, best_score = frag, score
                    win = s[max(0, m.start() - 600): m.end() + 600]
                    cnt = {k: len(r.findall(win)) for k, r in _PERIOD_RX.items()}
                    period = max(cnt, key=lambda k: cnt[k]) if max(cnt.values()) else ""
                    if cnt["эксплуатации"] == cnt["строительства"]:
                        period = ""
        if best:
            break                                                 # нашли с единицей — без единицы не ищем
    return _clip(best, 240), period


def _clip(s: str, n: int) -> str:
    """Обрезка по границе слова с «…»."""
    s = (s or "").strip()
    if len(s) <= n:
        return s
    cut = s.rfind(" ", 0, n)
    return s[:cut if cut > n // 2 else n].rstrip(" ,;:–—-") + "…"


def _pk_from_token(tok: str, valid: set[str] | None = None) -> str | None:
    """Пусковой комплекс по номеру тома ППО/ТКР/ПОС/ООС: «2.3», «6.3» → 3; «3.1.3», «5.1.2» → 3 / 2;
    у 4-компонентных номеров ПК — третья цифра («5.1.1.2» — СВСУ ПК 1, а не ПК 2); «3.9» (ЖД) — без ПК;
    у «Раздел 10, том 10.2» вторая цифра — не пусковой комплекс, а у трёхкомпонентных томов раздела 10 (ИПИ 10.3.N,
    ОРС 10.4.N, ИЗУ 10.5.N) третья — пусковой комплекс (Т8, Н16: участок № 64 «837 м²» из ИПИ 10.3.3 — это ПК 3,
    а подавался как отвод ПК 1)."""
    comps = [c for c in str(tok or "").split(".") if c]
    if len(comps) >= 3 and comps[0] == "10":
        comps = ["5"] + comps[1:]               # «10.3.3» → ПК — третья цифра, как у «5.1.3»
    if len(comps) < 2 or comps[0] not in ("2", "3", "5", "6"):
        return None
    if len(comps) == 2:
        pk = comps[1] if comps[0] in ("2", "6") else None
    else:
        pk = comps[2]
    if not pk or not pk.isdigit():
        return None
    if valid:
        return pk if pk in valid else None
    return pk if 1 <= int(pk) <= 9 else None


def _valid_pks(project: str, target: str = "OOS") -> set[str]:
    try:
        from .volumes import oos_volumes
        return {t.split(".")[-1] for t in oos_volumes(project, target) if "." in t}
    except Exception:  # noqa: BLE001
        return set()


def _single_pk(files: list[str], valid: set[str] | None = None) -> tuple[str | None, str]:
    """(ПК, том), если ВСЕ источники значения — тома одного пускового комплекса; иначе (None, '')."""
    from .volumes import volume_token
    files = [f for f in files if f]
    if not files:
        return None, ""
    toks = [volume_token(f) for f in files]
    pks = [_pk_from_token(t, valid) for t in toks]
    if any(p is None for p in pks) or len(set(pks)) != 1:
        return None, ""
    return pks[0], toks[0]


def indicator_records(project: str, target: str = "OOS") -> list[dict]:
    """Показатели реестра: значение, источник, ПК (все источники значения — тома одного пускового комплекса),
    own — источник значения — том САМОГО генерируемого раздела, варианты с их ПК."""
    try:
        from ..data import registry as R
        inds = (R.load_registry(project).get("indicators") or {})
        defs = R.INDICATORS
    except Exception:  # noqa: BLE001
        return []
    try:
        from .volumes import oos_volumes
        own_files = set(oos_volumes(project, target).values())
    except Exception:  # noqa: BLE001
        own_files = set()
    valid = _valid_pks(project, target)

    def _pk(files):
        try:
            return _single_pk(files, valid)
        except Exception:  # noqa: BLE001
            return None, ""
    out: list[dict] = []
    for m in defs:
        rec = inds.get(m["key"]) or {}
        v = str(rec.get("value") or "").strip()
        if not v:
            continue
        prov = rec.get("provenance") or {}
        unit = rec.get("unit") or m.get("unit", "")
        main_files = [s.get("file", "") for x in rec.get("variants") or [] if _same_num(x.get("value"), v)
                      for s in (x.get("sources") or [])] or [prov.get("file", "")]
        pk, tok = _pk(main_files)
        file = str(prov.get("file") or "")
        own = str(prov.get("section") or "") == target or file in own_files
        variants: list[dict] = []
        for x in rec.get("variants") or []:
            xv = str(x.get("value") or "").strip()
            if not xv or _same_num(xv, v) or _close(xv, v) or any(_close(xv, y["value"]) for y in variants):
                continue
            srcs = [s for s in (x.get("sources") or []) if s.get("file")]
            s0 = next((s for s in srcs if s.get("file") not in own_files), srcs[0] if srcs else {})
            vpk, vtok = _pk([s.get("file", "") for s in srcs])
            variants.append({"value": xv, "unit": x.get("unit") or unit, "file": s0.get("file", ""),
                             "loc": s0.get("loc", ""), "pk": vpk, "tok": vtok,
                             "own": bool(srcs) and all(s.get("file") in own_files or s.get("section") == target
                                                       for s in srcs)})
        variants.sort(key=lambda d: (d["pk"] is None, d["pk"] or ""))
        out.append({"key": m["key"], "label": m["label"], "value": v, "unit": unit, "file": file,
                    "loc": str(prov.get("loc") or ""), "section": str(prov.get("section") or ""),
                    "pk": pk, "tok": tok, "own": own, "conflict": bool(rec.get("conflict")),
                    "source": rec.get("source"), "variants": variants})
    return out


def _passport_lines(project: str, *, target: str = "OOS", for_target: bool = False,
                    human: bool = False) -> list[str]:
    """Паспорт по пусковым комплексам (длина/численность/сроки/площадь каждого ПК). Источники из томов
    самого раздела — только во втором заходе."""
    try:
        from ..data import registry as R
        from .volumes import oos_volumes, passport, pk_of
        omap = oos_volumes(project, target)
        if len(omap) <= 1:
            return []
        own_files = set(omap.values())
        labels = {m["key"]: m["label"] for m in R.INDICATORS}
        pp = passport(project)
    except Exception:  # noqa: BLE001 — паспорт вторичен
        return []
    lines = []
    for pk, vals in pp.items():
        vol = next((t for t in omap if pk_of(t) == pk), "")
        head = (f"Пусковой комплекс {pk}" if human else f"ПК {pk}") + (f" (том {vol})" if vol else "")
        parts = []
        for k, d in vals.items():
            if d.get("file") in own_files and not for_target:
                continue
            s = f"{labels.get(k, k)}: {_fmt_val(d.get('value'))} {d.get('unit', '')}".rstrip()
            s += f" ({d.get('file')}, {d.get('loc')})" if human else f" [{d.get('file')}, {d.get('loc')}]"
            alts = [a for a in d.get("alts") or [] if for_target or a.get("file") not in own_files]
            if alts:
                if human:
                    s += "; в источниках есть и другое значение: " + "; ".join(
                        f"{_fmt_val(a.get('value'))} {a.get('unit', '')} ({a.get('file')})" for a in alts)
                else:
                    s += " (расхождение: " + "; ".join(
                        f"{_fmt_val(a.get('value'))} {a.get('unit', '')} по {a.get('file')}" for a in alts) + \
                        " — в тексте использовать основное значение)"
            parts.append(s)
        if parts:
            lines.append(f"- {head}: " + "; ".join(parts))
    return lines


def _indicators_text(project: str, *, for_target: bool = False, target: str = "OOS",
                     records: list[dict] | None = None) -> str:
    """Показатели проекта для промпта. Значения из томов САМОГО генерируемого раздела (ООС) в основной заход
    НЕ подаются (приёмка Т7: «50,96 т/год» — смёт с полосы отвода в ЭКСПЛУАТАЦИИ ПК 3 из ООС 6.3 стр. 95 —
    шёл в промпт всех подразделов и подавался как строительные отходы); во втором заходе по томам раздела —
    с пометкой «из существующего тома ООС, смысл: …». Значение одного пускового комплекса помечается ВСЕГДА
    (было — только при расхождении: «200 455 м²» полосы отвода ПК 3 выдавалась за площадь объекта)."""
    if records is None:
        try:
            records = indicator_records(project, target)
        except Exception:  # noqa: BLE001
            return "(показатели не собраны)"
    lines = []
    for r in records:
        if r["own"] and not for_target:
            continue
        line = f"- {r['label']}: {_fmt_val(r['value'])} {r['unit']} [{r['file'] or '—'}, {r['loc']}]"
        quote, period = _value_quote(project, r["file"], r["loc"], r["value"], r["unit"], r["label"]) \
            if r["file"] else ("", "")
        if r["own"]:
            line += (" — из существующего тома ООС" + (f" (том {r['tok']})" if r["tok"] else "")
                     + (f", период {period}" if period else "")
                     + f", смысл в источнике: «{quote or r['label']}» — использовать только в этом смысле")
        elif quote:
            line += f" — в источнике: «{quote}»"
        if r["pk"]:
            line += f" — только пусковой комплекс {r['pk']}" + (f" (том {r['tok']})" if r["tok"] else "") + \
                ", не объект в целом"
        vars_ = [x for x in r["variants"] if for_target or not x["own"]][:4]
        if vars_:
            line += " — другие значения в источниках: " + "; ".join(
                f"{_fmt_val(x['value'])} {x['unit']}" + (f" (ПК {x['pk']})" if x["pk"] else "")
                + f" [{x['file'] or '—'}, {x['loc']}]" for x in vars_)
            line += " (брать только значение, подтверждённое фрагментом по теме подраздела, иначе «◈ ВНЕСТИ»)"
        lines.append(line)
    pas = _passport_lines(project, target=target, for_target=for_target)
    if pas:
        lines.append("ПО ПУСКОВЫМ КОМПЛЕКСАМ (значения не смешивать; в тексте указывать, к какому комплексу "
                     "относится число):")
        lines += pas
    return "\n".join(lines) or "(показатели не собраны — соберите во вкладке ДАННЫЕ)"


def indicators_appendix(project: str, *, target: str = "OOS", records: list[dict] | None = None) -> list[str]:
    """Приложение «Показатели проекта, использованные при генерации» — человеческим языком, без указаний для ИИ
    (приёмка Т7: «ЗНАЧЕНИЕ ОТНОСИТСЯ ТОЛЬКО К…», «РАСХОЖДЕНИЕ В ИСТОЧНИКАХ» капсом)."""
    if records is None:
        try:
            records = indicator_records(project, target)
        except Exception:  # noqa: BLE001
            records = []
    out = []
    for r in records:
        s = f"{r['label']}: {_fmt_val(r['value'])} {r['unit']}".rstrip() + \
            (f" ({r['file']}, {r['loc']})" if r["file"] else "")
        if r["pk"]:
            s += f"; относится только к пусковому комплексу {r['pk']}" + (f" (том {r['tok']})" if r["tok"] else "")
        if r["own"]:
            s += "; взято из существующего тома раздела — в основной текст не подавалось, только для сверки во " \
                 "втором заходе"
        if r["variants"]:
            s += "; в источниках есть и другие значения: " + "; ".join(
                f"{_fmt_val(x['value'])} {x['unit']}".rstrip()
                + (f" (пусковой комплекс {x['pk']}, {x['file']}, {x['loc']})" if x["pk"]
                   else f" ({x['file']}, {x['loc']})") for x in r["variants"][:4])
        out.append(s + ".")
    pas = _passport_lines(project, target=target, for_target=True, human=True)
    if pas:
        out.append("По пусковым комплексам:")
        out += [p.lstrip("- ") for p in pas]
    return out


def _humanize_indicators(indicators: str) -> list[str]:
    """Запасной путь для приложения из текста промпта (без records)."""
    out = []
    for line in (indicators or "").splitlines():
        line = re.sub(r"\s*\((?:использовать только|значения не смешивать|брать только)[^)]*\)", "", line)
        line = re.sub(r"\s*—\s*(?:в тексте использовать основное значение|укажи расхождение в ответе)", "", line)
        line = line.replace("ЗНАЧЕНИЕ ОТНОСИТСЯ ТОЛЬКО К ПУСКОВОМУ КОМПЛЕКСУ", "относится только к пусковому комплексу")
        line = line.replace("РАСХОЖДЕНИЕ В ИСТОЧНИКАХ:", "в источниках есть и другие значения:")
        line = line.replace("РАСХОЖДЕНИЕ:", "другое значение в источниках:")
        line = line.replace("ПО ПУСКОВЫМ КОМПЛЕКСАМ", "По пусковым комплексам")
        if line.strip():
            out.append(line.lstrip("- "))
    return out


# слова, которые смысла значения не задают (общие для отходов/показателей и для любого линейного объекта)
_GENERIC_STEMS = {"отход", "колич", "объем", "образ", "соста", "класс", "опасн", "итого", "всего", "обращ",
                  "разме", "годов", "тонн", "масса", "норма", "показ", "значе", "данны", "котор", "также", "автом",
                  "дорог", "объек", "участ", "терри", "проек", "работ", "трасс", "пуско", "компл", "перио", "строи",
                  "экспл", "рекон", "приме", "прочи", "общий", "общая", "всех", "одног", "предп", "практ", "неопа",
                  "малоо", "плотн", "харак", "услов", "сведе"}
# синонимы смысла: «смёт» — так ИИ называет мусор от уборки полосы отвода (ФККО «смет с территории»)
_STEM_SYN = {"уборк": ("смет",)}


def _meaning_stems(quote: str) -> list[str]:
    """Основы слов, задающих смысл значения в источнике: «Отходы (мусор) от уборки полосы отвода…» →
    [мусор, уборк, полос, отвод, …] (до первой цифры; общие слова отброшены)."""
    head = re.split(r"\d", _norm_chars(quote or ""), maxsplit=1)[0].lower().replace("ё", "е")
    out: list[str] = []
    for w in re.findall(r"[а-я]{4,}", head):
        st = w[:5]
        if st in _GENERIC_STEMS or st in out:
            continue
        out.append(st)
        out += [s for s in _STEM_SYN.get(st, ()) if s not in out]
    return out[:10]


def _own_meanings(project: str, records: list[dict] | None) -> list[dict]:
    """Значения из томов ООС с известным периодом — для сторожа «период и смысл значения»."""
    out = []
    for r in records or []:
        vals = []
        if r.get("own"):
            vals.append((r["value"], r["unit"], r["file"], r["loc"], r.get("tok", "")))
        for x in r.get("variants") or []:
            if x.get("own"):
                vals.append((x["value"], x["unit"], x["file"], x["loc"], x.get("tok", "")))
        for v, u, f, loc, tok in vals:
            try:
                quote, period = _value_quote(project, f, loc, v, u, r.get("label", ""))
            except Exception:  # noqa: BLE001
                quote, period = "", ""
            if not period:
                continue
            out.append({"rx": _value_rx(v, u), "val": f"{_fmt_val(v)} {u}".strip(), "period": period,
                        "tok": tok, "loc": loc, "quote": quote, "stems": _meaning_stems(quote),
                        # в ячейке таблицы единица часто только в шапке колонки («Количество отходов, т/год»)
                        "bare": _value_rx(v), "unit": u, "specific": _sig_digits(v) >= 4})
    return out


# ОКНО ФРАГМЕНТОВ (Т8, Н7/Н8): таблицы обрезались после второй строки — 1 500 знаков на фрагмент (табл. 5.10 тома 6.1
# в 9.1, табл. 3.5 в 5.4), и ИИ брал недостающие строки из таблицы соседнего ПК. Фрагмент-таблица (хвост окна — строки
# с числами) теперь продолжается до конца таблицы, но не дальше 3 500 знаков; общий объём — 18 000 знаков вместо 15 000.
# Почему так: промпт = правила (~3,3 тыс. знаков) + показатели (~3–4 тыс.) + фрагменты (18 тыс.) ≈ 25 тыс. знаков ≈
# 8–10 тыс. токенов русского текста, плюс ответ 3 500 (повтор — 6 000) токенов; провайдеры генерации (прогон 6 —
# ollama_cloud gpt-oss:120b-cloud, запасной mistral; deepseek-v4, gemini, glm-4.x-flash, openrouter :free) держат
# от 32 до 128 тыс. токенов и больше. Узкое место — локальная Ollama с num_ctx 8192 (ai_providers): ей длинный промпт
# урезается уже при 15 000 знаков — генерацию раздела на ней не запускать. Значения меняются в config:
# gen.fragments_chars, gen.fragment_chars, gen.table_fragment_chars.
_FRAGS_LIMIT = 18000
_TABLE_FRAGMENT = 3500
_TBL_NUM_RX = re.compile(r"(?<![\w.,])[-–]?\d+(?:[.,]\d+)?(?!\w)")


def _tabular(s: str) -> bool:
    """Кусок текста — строки таблицы: столбцы «|» или густо чисел (PDF-таблица, вытянутая в строку: «7 33 100 01 72
    4 4 12,793 1,851 2 Осадок…»)."""
    s = s or ""
    if s.count("|") >= 6:
        return True
    return len(_TBL_NUM_RX.findall(s)) >= max(6, len(s) // 40)


def _hit_window(h: dict, per: int, per_table: int = 0) -> str:
    pl = h.get("payload") or {}
    merged = _norm_fragment(re.sub(r"\s+", " ", (h.get("text") or pl.get("text") or ""))).strip()
    own = _norm_fragment(re.sub(r"\s+", " ", (pl.get("text") or ""))).strip()
    if not merged:
        return ""
    start = 0
    if own and own != merged and len(merged) > per:
        pos = merged.find(own[:160])
        if pos > 0:
            start = max(0, pos - min(300, per // 5))
    end = start + per
    # таблица уходит за окно (хвост окна — строки таблицы): окно продолжается, пока идут строки с числами
    if per_table > per and end < len(merged) and _tabular(merged[max(start, end - 300):end]):
        cap = min(len(merged), start + per_table)
        while end < cap and _tabular(merged[end:end + 250]):
            end += 250
        end = min(end, cap)
    return merged[start:end]


def _fragments_text(hits: list[dict], limit_chars: int = _FRAGS_LIMIT, per_fragment: int = 1500,
                    per_table: int = _TABLE_FRAGMENT) -> str:
    """Фрагменты для промпта. Окно — вокруг САМОГО найденного чанка: поиск подклеивает соседей (expand_hits:
    чанк-1, чанк, чанк+1), а первые 900 знаков склейки были в основном ПРЕДЫДУЩИМ чанком (медиана чанка
    939 знаков; приёмка Т7: у 13 из 15 пустых подразделов нужное лежало на найденных страницах — «A = 160» на
    ИЭИ стр. 38 ИИ просто не видел). Таблица — до конца (не больше per_table знаков); фрагмент, не влезающий в
    общий объём, пропускается — следующие, покороче, ещё могут войти."""
    out, total = [], 0
    for h in hits:
        pl = h.get("payload") or {}
        txt = _hit_window(h, per_fragment, per_table)
        if not txt:
            continue
        piece = f"[{_norm_chars(str(pl.get('file', '?')))}, {pl.get('loc', '')}] {txt}"
        if total + len(piece) > limit_chars:
            continue
        out.append(piece)
        total += len(piece)
    return "\n\n".join(out) or "(фрагменты не найдены)"


# у линейного объекта (дороги) — свои исходные данные: без котельных, вентиляции, трансформаторов, стоянок,
# балансов водопотребления, материалов труб и обеззараживания (приёмка Т7: такие подсказки стояли в ведомости)
_NEEDS_LINEAR = {
    "3": "ПЗ, ППО, ТКР, ПОС: состав объекта и пусковые комплексы, технико-экономические показатели "
         "(протяжённость, категория дороги), технологии, сроки и организация строительства, техника",
    "4.1": "ППО, ПОС: площади постоянного и временного отвода, категории земель, снятие плодородного слоя, "
           "нарушение земель",
    "4.2": "ПОС/ППО: рекультивация, хранение плодородного слоя почвы, защита от загрязнения и эрозии",
    "5.2": "расчёт выбросов на период эксплуатации (автотранспорт на дороге), расчёт рассеивания, ТКР/ТСОДД: "
           "интенсивность и состав транспортного потока",
    "5.3": "ПОС и ТКР: пылеподавление, режим работы техники; мероприятия при НМУ",
    "6.2": "ТКР (водоотвод, наружные сети): поверхностный сток с проезжей части, водоотводные сооружения и "
           "очистные сооружения поверхностного стока, сброс (или его отсутствие) в водные объекты",
    "6.3": "ТКР/ПОС: очистка поверхностного стока, водоотвод, защита водных объектов",
    "6.4": "ТКР/ПОС: есть ли на объекте системы хозяйственно-питьевого водоснабжения (у автодороги обычно нет — "
           "тогда подраздел сводится к этому факту со ссылкой на источник), пересечение трассой зон санитарной "
           "охраны источников водоснабжения",
    "7.1": "ИЭИ: растительность и животный мир участка, ППО/ПОС: вырубка, компенсационные мероприятия, ограждения, "
           "сроки работ",
    "8.2": "расчёт шума на период эксплуатации (транспортный поток), ТКР/ТСОДД: интенсивность движения, "
           "шумозащитные мероприятия, расстояния до жилой застройки",
    "9.3": "ТКР/ПОС: отходы содержания дороги в эксплуатации — уборка полосы отвода (смёт), замена ламп освещения, "
           "нормативы образования",
    "9.4": "ТКР/ПОС: обращение с отходами содержания дороги — места накопления (или их отсутствие), вывоз "
           "специализированной организацией",
    "11.2": "ТКР/ИЭИ: транспортный поток, водоотвод, точки контроля у жилой застройки и водных объектов, "
            "периодичность, исполнители",
}


def _needs_for(unit: dict, object_type: str) -> str:
    """Подсказка «что нужно» под тип объекта: у линейного объекта нет котельных, вентиляции,
    трансформаторов и стоянок (приёмка: такие подсказки стояли у дороги)."""
    need = unit.get("needs", "")
    if (object_type or "").lower().startswith("лин"):
        if str(unit.get("n")) in _NEEDS_LINEAR:
            return _NEEDS_LINEAR[str(unit.get("n"))]
        need = re.sub(r",?\s*ИОС:\s*(?:котельная, вентиляция, стоянки|источники шума \(вентиляция,\s*"
                      r"трансформаторы, транспорт\))", ", ТКР/ИОС: транспортный поток, очистные сооружения, освещение", need)
        need = re.sub(r"\b(?:котельн\w*|вентиляци\w*|трансформатор\w*|стоянк\w*),?\s*", "", need)
    return re.sub(r"\s{2,}", " ", need).strip(" ,")


# НЕ ПО ТЕМЕ (Т8, Н18): в 2.1 «Местоположение и рельеф» ИИ написал 9 пунктов о ценообразующих факторах земельных
# участков из оценки рыночной стоимости (ОРС 10.4.1–10.4.3, «форма и рельеф участка»), а «Рельеф и геоморфология»
# ИЭИ в контекст не попал. Для подразделов природных условий (2.x) фрагменты ОРС отсеиваются — по шифру тома в имени
# файла или по словам оценщика; остальные подразделы не трогаются.
_ORS_FILE_RX = re.compile(r"(?:^|[_\s№])ОРС(?:[_\s.]|$)|оценк\w*\s+рыночн", re.I)
_ORS_TEXT_RX = re.compile(r"ценообразующ\w*|рыночн\w*\s+стоимост\w*|объект\w*[\s-]+аналог\w*|корректировк\w*\s+на\s+торг",
                          re.I)


def _off_topic(n: str, h: dict) -> bool:
    if not str(n).startswith("2."):
        return False
    pl = h.get("payload") or {}
    if _ORS_FILE_RX.search(_norm_chars(str(pl.get("file") or ""))):
        return True
    t = _norm_chars(str(pl.get("text") or h.get("text") or ""))
    found = _ORS_TEXT_RX.findall(t)
    return any(f.lower().startswith("ценообраз") for f in found) or len(found) >= 2


def default_retriever(cfg, project: str, object_type: str, target: str) -> Callable[[str], list[dict]]:
    """Поиск по базе проекта по разделам-источникам целевого раздела.
    Возвращает функцию query → hits и объект для close()."""
    from ..retrieval.hybrid import HybridRetriever
    retr = HybridRetriever(cfg)
    # ВСЯ база проекта, кроме самого генерируемого раздела (07.09.2026: не
    # только разделы с флагом is_source — ППО/ТКР/ОДИ/ПБ тоже исходные данные)
    exclude = [target] if target else None

    def run(query: str) -> list[dict]:
        try:
            return retr.batch_search(project, [query], sections=None,
                                     exclude_sections=exclude,
                                     top=int(cfg.get("gen.top_k", 12)))[0]
        except Exception as e:  # noqa: BLE001
            print(f"[gen] поиск: {e}", flush=True)
            return []
    def run_target(query: str) -> list[dict]:
        """Фрагменты САМОГО раздела (существующие тома ООС в базе) — для второго захода."""
        try:
            return retr.batch_search(project, [query], sections=[target], top=int(cfg.get("gen.top_k", 12)))[0]
        except Exception as e:  # noqa: BLE001
            print(f"[gen] поиск по томам раздела: {e}", flush=True)
            return []

    def corpus():
        """Корпус открытого поиска (тексты чанков) — смысл показателей без второй загрузки кэша."""
        return retr._load_corpus(project)
    run.close = retr.close  # type: ignore[attr-defined]
    run.target = run_target  # type: ignore[attr-defined]
    run.corpus = corpus  # type: ignore[attr-defined]
    return run


# ───────────────────── пост-обработка: ФИО, ПК ─────────────────────
# «Иванов И.И.», «И.И. Иванов» — подписи из штампов в текст раздела не выводим
_FIO_RX = re.compile(r"(?:,?\s*(?:инженер|ГИП|исполнител\w+|разработчик|проверил|директор)[\w ]{0,20})?"
                     r"\s*(?:[А-ЯЁ][а-яё]{2,}\s+[А-ЯЁ]\.\s?[А-ЯЁ]\.|[А-ЯЁ]\.\s?[А-ЯЁ]\.\s?[А-ЯЁ][а-яё]{2,})")


def pk_only_values(project: str) -> list[tuple[str, str, str, str]]:
    """[(значение, единица, ПК, том)] — показатели, взятые из тома ОДНОГО пускового комплекса
    (сам показатель и его варианты, у которых все источники из одного ПК): такие числа нельзя
    выдавать за показатель всего объекта (приёмка Т5/Т6: «50,96 т/год», «200 455 м²» ПК 3
    расходились по всем подразделам)."""
    try:
        from ..data import registry as R
        inds = (R.load_registry(project).get("indicators") or {})
    except Exception:  # noqa: BLE001
        return []
    valid = _valid_pks(project)
    out: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    for key, rec in inds.items():
        unit = str(rec.get("unit") or "")
        cands = []
        prov = rec.get("provenance") or {}
        if str(rec.get("value") or "").strip() and prov.get("file"):
            same = [s.get("file", "") for v in rec.get("variants") or [] if _same_num(v.get("value"), rec.get("value"))
                    for s in (v.get("sources") or [])]
            cands.append((str(rec["value"]), same or [prov.get("file", "")]))
        for v in rec.get("variants") or []:
            cands.append((str(v.get("value") or ""), [x.get("file", "") for x in (v.get("sources") or [])]))
        for val, files in cands:
            if not val or val in seen:
                continue
            try:
                pk, tok = _single_pk(files, valid)
            except Exception:  # noqa: BLE001
                pk, tok = None, ""
            if not pk:
                continue
            seen.add(val)
            out.append((val, unit, pk, tok))
    return out


_UNIT_ALIAS = {
    "м²": r"м[²2]|кв\.?\s*м", "м": r"м(?![²2³3а-яё/])", "км": r"км", "га": r"га\b",
    "т/год": r"т(?:/год|онн[а-яё]*)?(?![а-яё/])", "чел.": r"чел\w*|человек\w*|работ\w+", "мес.": r"мес\w*|месяц\w*",
    "шт.": r"шт\w*", "дБА": r"дБА?", "г/с": r"г/с", "м³/сут": r"м[³3]/сут\w*",
}


def _value_rx(val: str, unit: str = ""):
    r"""«200455»+«м²» → 200[ ]?455\s*м²; «50.96»+«т/год» → 50[.,]96\s*т(/год)?; «3.82705» → 3[.,]827\d*."""
    v = re.sub(r"\s", "", str(val)).replace(",", ".")

    def _int_rx(ip: str) -> str:              # \u00ab1413\u00bb \u2192 1[ ]?413 (\u0440\u0430\u0437\u0440\u044f\u0434\u044b \u0447\u0435\u0440\u0435\u0437 \u043f\u0440\u043e\u0431\u0435\u043b \u0438\u043b\u0438 \u0441\u043b\u0438\u0442\u043d\u043e)
        groups = []
        rest = ip
        while len(rest) > 3:
            groups.insert(0, rest[-3:])
            rest = rest[:-3]
        groups.insert(0, rest)
        return r"[\s\u00a0\u202f]?".join(re.escape(g) for g in groups)
    if "." in v:
        ip, dp = v.split(".", 1)
        dp = dp.rstrip("0")
        if not dp:
            return _value_rx(ip, unit)
        core = _int_rx(ip) + r"[.,]" + re.escape(dp[:3]) + (r"\d*" if len(dp) > 3 else "")
    else:
        core = _int_rx(v)
    ua = _UNIT_ALIAS.get(unit or "")
    if ua:
        return re.compile(r"(?<![\d.,:])" + core + r"\s*(?:" + ua + r")", re.I)
    return re.compile(r"(?<![\d.,:])" + core + r"(?![\d])")


def _fmt_val(v) -> str:
    v = str(v if v is not None else "").replace(".", ",")
    if "," not in v and len(v) > 3 and v.isdigit():
        return f"{int(v):,}".replace(",", " ")
    return v


_ABBR = ("стр", "п", "пп", "т", "г", "тыс", "руб", "ул", "д", "обл", "рис", "табл", "ст", "см", "гл", "разд", "прил", "им",
         "кв", "м", "км", "дер", "пос", "мес", "чел", "шт", "ед", "сут", "ч", "мин", "сек", "тел", "уч", "корп", "зд", "ок", "напр")


def _split_sentences(line: str) -> list[str]:
    """Границы предложений без разрыва на сокращениях («стр. 20», «п. 3.5», «т. ч.») и внутри кавычек «…»
    (цитата из тома в пометке: «…полосы отвода. Итого 81,59…» — одно целое, ревью: числа цитаты проверялись как
    текст ИИ)."""
    parts: list[str] = []
    start = 0
    quotes = [(q.start(), q.end()) for q in re.finditer(r"«[^«»\n]{0,600}»", line or "")]
    for m in re.finditer(r"[.!?]+\s+", line):
        if any(a < m.start() < b for a, b in quotes):
            continue
        end = m.end()
        before = line[start:m.start()]
        last = re.findall(r"[А-Яа-яЁёA-Za-z]+$", before)
        nxt = line[end:end + 1]
        if (last and last[-1].lower() in _ABBR) or not nxt or not (nxt.isupper() or nxt in "«—-•("):
            continue
        parts.append(line[start:end].rstrip())
        start = end
    if start < len(line):
        parts.append(line[start:])
    return parts or [line]


_PK_MENTION_RX = re.compile(r"ПК\s*\d|пусков\w*\s+комплекс|I{1,3}\s+пусков|\b(?:первого|второго|третьего)\s+(?:пусков|этап)", re.I)
_REF_STRIP_RX = re.compile(r"\[[^\[\]\n]{0,400}\]")


def _pk_scope(s: str) -> set[str] | None:
    """Какие пусковые комплексы названы: None — ни один; set() — «пусковой комплекс» без номера (каждый, все);
    {'1'} или {'1', '2', '3'} — конкретные («ПК 1‑3» — все три)."""
    s = _REF_STRIP_RX.sub(" ", _norm_chars(s or ""))
    found: set[str] = set()
    for m in re.finditer(r"ПК\s*(\d)(?:\s*[-–—]\s*(\d))?(?!\d)", s):
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        found |= {str(i) for i in range(min(a, b), max(a, b) + 1)}
    # «в Пусковом комплексе 3, – 50,96 т/год»: запятая после номера — не дробь (было: ПК не узнавался)
    for m in re.finditer(r"пусков\w*\s+комплекс\w*\s*(?:№\s*)?(\d)(?!\d|[.,]\d)", s, re.I):
        found.add(m.group(1))
    for m in re.finditer(r"(?<![\d.,])(\d)\s*-?\s*(?:го|й|ой|ом|ому|м)?\s+пусков", s, re.I):
        found.add(m.group(1))
    for m in re.finditer(r"\b(I{1,3})\s+пусков", s):
        found.add(str(len(m.group(1))))
    for w, d in (("перв", "1"), ("втор", "2"), ("трет", "3")):
        if re.search(rf"\b{w}\w*\s+(?:пусков|этап)", s, re.I):
            found.add(d)
    if found:
        return found
    return set() if _PK_MENTION_RX.search(s) else None


def _sig_digits(v: str) -> int:
    return len(re.sub(r"\D", "", str(v)).lstrip("0"))


# короткое значение одного ПК («8 мес.», «48 чел.», «7,3 км») совпадает случайно — судим только рядом с термином
# показателя (ревью: «Срок мониторинга 8 мес. после завершения работ» получал «только ПК 3»); нужны все группы
# (в таблице — в строке или шапке)
_PK_SHORT_TERMS = {
    "мес.": (r"продолжительн|срок|длительн", r"строительств|строительн|реконструкц"),
    "чел.": (r"численн|работающ|персонал|рабочих|рабочие",),
    "км": (r"протяж|длин|трасс|участ|дорог",),
    "т/год": (r"отход|см[её]т|мусор",),
    "м²": (r"площад|отвод|участ|территор",),
    "га": (r"площад|отвод|участ|территор",),
}


def _compile_pk_values(pk_values):
    """[(rx с единицей, значение, единица, ПК, том, rx без единицы | None, термины для короткого значения)].
    Площадь в м² от 1 га ловится и в гектарах («200 455 м²» = «20,05 га»)."""
    out = []
    for item in pk_values:
        v, u, pk, tok = item[:4]
        digits = re.sub(r"\D", "", str(v))
        if (u or "") not in _UNIT_ALIAS and len(digits) < 4:
            continue                      # короткое число без известной единицы — слишком шумно
        bare = _value_rx(v, "") if (_sig_digits(v) >= 4 or (u or "") in _UNIT_ALIAS) else None
        need = tuple(re.compile(t, re.I) for t in _PK_SHORT_TERMS.get(u or "", ())) if _sig_digits(v) < 4 else ()
        out.append((_value_rx(v, u), v, u, pk, tok, bare, need))
        f = _num_f(v)
        if u == "м²" and f is not None and f >= 10000:
            for form in dict.fromkeys((f"{f / 10000:.2f}", f"{f / 10000:.6f}".rstrip("0").rstrip("."))):
                if _sig_digits(form) >= 3:
                    out.append((_value_rx(form, "га"), form, "га", pk, tok, None, ()))
    return out


def _pk_need_ok(need, text: str) -> bool:
    return all(rx.search(text or "") for rx in need or ())


def _pk_marks(sent: str, compiled, default_scope: str | None = None) -> list[str]:
    sent = (sent or "").split("◈")[0]     # пометки других сторожей (с цитатами из томов) не судим
    scope = _pk_scope(sent)
    if scope is None and default_scope:   # ПК назван заголовком или подписью перечня (Т8)
        scope = {default_scope}
    if scope is not None and len(scope) != 1:
        return []                         # «каждый пусковой комплекс», «ПК 1‑3» — не судим
    core = _REF_STRIP_RX.sub(" ", sent)
    marks = []
    for rx, v, u, pk, tok, bare, need in compiled:
        if not rx.search(core) or not _pk_need_ok(need, core):
            continue
        val = f"{_fmt_val(v)} {u}".strip()
        if scope is None:
            marks.append(val + f" — показатель только пускового комплекса {pk}" + (f" (том {tok})" if tok else "")
                         + ", не всего объекта")
        elif pk not in scope:
            marks.append(val + f" — показатель пускового комплекса {pk}, а в предложении речь о ПК {next(iter(scope))}")
    return marks


_HDR_UNIT = [("т/год", r"т\s*/\s*год|тонн\w*\s*/\s*год"), ("м²", r"м[²2]|кв\.?\s*м"), ("км", r"\bкм\b"),
             ("га", r"\bга\b"), ("чел.", r"\bчел\w*|человек"), ("мес.", r"\bмес\w*"), ("шт.", r"\bшт\w*"),
             ("дБА", r"дБА?"), ("г/с", r"г/с"), ("м³/сут", r"м[³3]/сут"), ("м", r"(?<![а-яё])м(?![²2³3а-яё/])")]


def _header_units(cells: list[str]) -> dict[int, str]:
    out = {}
    for ci, c in enumerate(cells):
        for u, rx in _HDR_UNIT:
            if re.search(rx, c or "", re.I):
                out[ci] = u
                break
    return out


def _header_pks(cells: list[str]) -> dict[int, str]:
    out = {}
    for ci, c in enumerate(cells):
        sc = _pk_scope(c or "")
        if sc and len(sc) == 1:
            out[ci] = next(iter(sc))
    return out


def _is_sep_row(line: str) -> bool:
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and any(cells)


def _pk_mark_row(line: str, compiled, header: list[str], default_scope: str | None = None) -> str:
    """Строка таблицы: значение одного ПК в строке без ПК («Объект в целом … 200 455 (общая площадь)») —
    «(только ПК N)»; в строке/колонке другого ПК — «(показатель ПК N, не ПК M)». Число без единицы в ячейке
    сверяется по единице из шапки колонки (или если оно «характерное» — от 4 значащих цифр)."""
    cells = line.split("|")
    col_pk = _header_pks(header)
    col_unit = _header_units(header)
    scope = _pk_scope(" ".join(cells))
    if scope is None and default_scope:   # таблица под заголовком «Пусковой комплекс N» (Т8, Н7)
        scope = {default_scope}
    rowtext = " ".join(cells) + " " + " ".join(header or [])
    for ci, cell in enumerate(cells):
        if not cell.strip() or "(только ПК" in cell or "(показатель ПК" in cell or "◈ значение" in cell:
            continue                          # «◈ значение ПК M» — уже помечено сверкой со своим ПК (Т8)
        core = _REF_STRIP_RX.sub(" ", cell.split("◈")[0])
        for rx, v, u, pk, tok, bare, need in compiled:
            hit = rx.search(core) or (bare is not None and (col_unit.get(ci) == u or _sig_digits(v) >= 4)
                                      and bare.search(core))
            if not hit or not _pk_need_ok(need, rowtext):
                continue
            expected = col_pk.get(ci)
            if expected is None:
                cscope = _pk_scope(cell)
                sc = cscope if cscope is not None else scope
                if sc is None:
                    if not col_pk:
                        cells[ci] = f" {cell.strip()} (только ПК {pk}) "
                    break
                if len(sc) != 1:
                    break
                expected = next(iter(sc))
            if expected != pk:
                cells[ci] = f" {cell.strip()} (показатель ПК {pk}, не ПК {expected}) "
            break
    return "|".join(cells)


def mark_pk_only_values(text: str, pk_values: list[tuple[str, str, str, str]]) -> str:
    """Предложение с числом одного ПК (вместе с его единицей) без упоминания ПК получает пометку
    «◈ ПРОВЕРИТЬ…», с упоминанием ДРУГОГО ПК — тоже; в таблицах — ячейка «(только ПК N)» в строке без ПК
    (в т. ч. «Объект в целом» в таблице по ПК) и «(показатель ПК N, не ПК M)» в строке/колонке чужого ПК."""
    compiled = _compile_pk_values(pk_values)
    if not text or not compiled:
        return text
    out_lines: list[str] = []
    header: list[str] | None = None
    all_lines = text.split("\n")
    scopes = _line_scopes(all_lines)
    for li, line in enumerate(all_lines):
        is_row = line.count("|") >= 2
        if not is_row:
            header = None
        elif header is None:
            header = line.split("|")
            out_lines.append(line)
            continue
        if is_row:
            out_lines.append(line if _is_sep_row(line) else _pk_mark_row(line, compiled, header, scopes[li]))
            continue
        new_s = []
        for sent in _split_sentences(line):
            # уже помеченное сторожем ПК не помечаем повторно; пометки других сторожей не мешают
            marks = _pk_marks(sent, compiled, scopes[li]) if not _PK_MARKED_RX.search(sent) else []
            if marks:
                sent = sent.rstrip() + " ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(marks)) + "."
            new_s.append(sent)
        out_lines.append(" ".join(new_s))
    return "\n".join(out_lines)


_PK_MARKED_RX = re.compile(r"показатель (?:только )?пускового комплекса \d|значение (?:только )?ПК \d")


_P_CONSTR_RX = re.compile(r"строительн|строительств|реконструкц", re.I)
_P_OPER_RX = re.compile(r"эксплуатац", re.I)


def _text_period(s: str) -> str:
    """О каком периоде текст: «строительства» / «эксплуатации» / «оба» / «» (не назван)."""
    s = _REF_STRIP_RX.sub(" ", s or "")
    c, o = bool(_P_CONSTR_RX.search(s)), bool(_P_OPER_RX.search(s))
    return "оба" if c and o else "строительства" if c else "эксплуатации" if o else ""


_CH_PERIOD_RX = (("строительства", re.compile(r"(?:период\w*|при)\s+(?:строительств|реконструкц)|"
                                              r"строительн\w+\s+(?:отход|работ)", re.I)),
                 ("эксплуатации", re.compile(r"(?:период\w*|при)\s+эксплуатац", re.I)))


def _chapter_period(title: str) -> str:
    """Период, которому посвящён подраздел формы («…в период строительства», «…строительных отходов»,
    «…при эксплуатации объекта»); «Проектные решения (… организация строительства)» периода не задаёт."""
    found = [p for p, rx in _CH_PERIOD_RX if rx.search(title or "")]
    return found[0] if len(found) == 1 else ""


def _meaning_ok(period: str, text: str, mn: dict) -> bool:
    """Значение тома ООС употреблено в своём смысле: период текста (предложения, ячейки, колонки, заголовка, главы)
    совпадает с периодом значения в томе; период нигде не назван — в тексте названо, что это за значение (основы слов
    из источника: «уборк», «полос», «смет»…). Иначе — пометка (ревью: смёт эксплуатации ПК 3, поданный как ПСП, как
    строительные отходы и как «объём отходов ПК 3», помечался в 3 местах из ~10)."""
    if period == "оба":
        return True
    if period:
        return period == mn["period"]
    low = _REF_STRIP_RX.sub(" ", text or "").lower().replace("ё", "е")
    return any(re.search(r"(?<![а-я])" + st, low) for st in mn.get("stems") or ())


def _period_note(mn: dict) -> str:
    q = re.sub(r"[«»]", '"', mn.get("quote") or "")
    return (f"{mn['val']} в томе {mn['tok']} ({mn['loc']}) — значение периода {mn['period']}"
            + (f": «{_clip(q, 140)}»" if q else ""))


def _heading_period(line: str, base: str) -> str | None:
    """Внутренний заголовок ИИ задаёт период для следующих абзацев («### Отходы периода эксплуатации»); заголовок без
    периода возвращает период главы. Не заголовок — None."""
    if line.count("|") >= 2 or _heading_of(line) is None:
        return None
    p = _text_period(line)
    return p if p and p != "оба" else base


def mark_period_mismatch(text: str, meanings: list[dict] | None, chapter: str = "") -> str:
    """Значение из тома ООС с известным периодом в предложении (строке таблицы) про другой период или без
    указания, что это за значение, — пометка (приёмка Т7: «50,96 т/год» смёта при уборке дороги в эксплуатации
    подан как строительные отходы, как отходы ПСП и просуммирован в «255,71 т/год строительного периода»).
    Период берётся из предложения, затем из внутреннего заголовка ИИ, затем из названия подраздела (chapter)."""
    if not text or not meanings:
        return text
    base = _chapter_period(chapter)
    cur = base
    out = []
    header: list[str] | None = None
    for line in text.split("\n"):
        if line.count("|") >= 2:
            if header is None:                # первая строка — шапка (числа в ней тоже проверяем, без шапки)
                header = line.split("|")
                out.append("|".join(_period_mark_cells(header, meanings, cur, None)))
            elif _is_sep_row(line):
                out.append(line)
            else:
                out.append("|".join(_period_mark_cells(line.split("|"), meanings, cur, header)))
            continue
        header = None
        hp = _heading_period(line, base)
        if hp is not None:
            cur = hp
        new_s = []
        for sent in _split_sentences(line):
            notes = _period_notes(sent, meanings, cur) if "значение периода" not in sent else []
            if notes:
                sent = sent.rstrip() + " ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(notes)) + "."
            new_s.append(sent)
        out.append(" ".join(new_s))
    return "\n".join(out)


def _period_notes(sent: str, meanings: list[dict] | None, default: str = "") -> list[str]:
    """Пометки «значение периода эксплуатации/строительства» для предложения про другой период (или без указания
    периода и смысла значения)."""
    core = _REF_STRIP_RX.sub(" ", (sent or "").split("◈")[0])
    notes = []
    for mn in meanings or []:
        if mn["rx"].search(core) and not _meaning_ok(_text_period(core) or default, core, mn):
            notes.append(_period_note(mn))
    return notes


def _period_mark_cells(cells: list[str], meanings: list[dict] | None, default: str = "",
                       header: list[str] | None = None) -> list[str]:
    """Строка таблицы: ячейка со значением тома ООС другого периода (период — из ячейки, шапки её колонки, строки,
    внутреннего заголовка или подраздела, шапки таблицы) получает «(в томе N — период …)»."""
    cells = list(cells)
    row = " ".join(cells)
    hdr = " ".join(header or [])
    col_unit = _header_units(header or [])
    for mn in meanings or []:
        for ci, c in enumerate(cells):
            if "(в томе" in c:
                continue
            cc = _REF_STRIP_RX.sub(" ", c.split("◈")[0])
            bare = mn.get("bare")
            if not (mn["rx"].search(cc) or (bare is not None and (mn.get("specific") or col_unit.get(ci) == mn.get("unit"))
                                            and bare.search(cc))):
                continue
            colh = header[ci] if header and ci < len(header) else ""
            # ячейка → шапка её колонки → строка → заголовок/подраздел → шапка таблицы (другие колонки)
            period = next((p for p in (_text_period(c), _text_period(colh), _text_period(row)) if p), "") \
                or default or _text_period(hdr)
            if not _meaning_ok(period, row, mn):
                cells[ci] = f" {c.strip()} (в томе {mn['tok']} — период {mn['period']}) "
    return cells


_TAIL_HEADS = ("Список литературы", "Приложения (текстовая часть)", "Приложения (графическая часть)",
               "Показатели проекта, использованные", "Ведомость")


def _title_key(s: str) -> str:
    return re.sub(r"\s+", " ", _norm_chars(s or "")).strip().lower().replace("ё", "е")


def remark_generated_docx(path, project: str) -> int:
    """Постфактум: те же пометки в готовом docx — значение одного пускового комплекса без ПК и значение тома
    ООС не того периода или без указания смысла (абзацы и ячейки таблиц в порядке документа; период — из
    предложения/строки, внутреннего заголовка и названия подраздела; приложения и ведомости в конце документа
    не трогаются). → число пометок."""
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    compiled = _compile_pk_values(pk_only_values(project))
    try:
        meanings = _own_meanings(project, indicator_records(project))
    except Exception:  # noqa: BLE001 — смысл значений вторичен
        meanings = []
    if not compiled and not meanings:
        return 0
    titles = {_title_key(f"{u['n']}. {u['title']}"): u["title"] for u in form_units("OOS")}
    doc = Document(str(path))
    n = 0
    base = cur = ""
    for el in list(doc.element.body.iterchildren()):
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            par = Paragraph(el, doc)
            t = par.text or ""
            if any(t.startswith(h) for h in _TAIL_HEADS):
                break
            key = _title_key(t)
            if key in titles:
                base = cur = _chapter_period(titles[key])
                continue
            hp = _heading_period(t, base)
            if hp is not None:
                cur = hp
            if not t.strip() or "◈ ПРОВЕРИТЬ" in t or t.startswith(("Источники:", "◈")):
                continue
            marks: list[str] = []
            for sent in _split_sentences(t):
                marks += _pk_marks(sent, compiled) + _period_notes(sent, meanings, cur)
            if marks:
                r = par.add_run(" ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(marks)) + ".")
                r.font.highlight_color = WD_COLOR_INDEX.YELLOW
                n += 1
            continue
        if tag != "tbl":
            continue
        tb = Table(el, doc)
        if len(tb.rows) < 2:
            continue
        header = [""] + [c.text for c in tb.rows[0].cells] + [""]
        for row in tb.rows[1:]:
            cells_obj = list(row.cells)
            cells = [""] + [c.text for c in cells_obj] + [""]
            new = _pk_mark_row("|".join(cells), compiled, header).split("|") if compiled else list(cells)
            new = _period_mark_cells(new, meanings, cur, header)
            done: set[int] = set()
            for ci, cell in enumerate(cells_obj, start=1):
                if id(cell._tc) in done or ci >= len(new):
                    continue
                old = cells[ci].strip()
                cand = new[ci].strip()
                if cand != old and cand.startswith(old):
                    done.add(id(cell._tc))
                    r = cell.paragraphs[-1].add_run(" " + cand[len(old):].strip())
                    r.font.highlight_color = WD_COLOR_INDEX.YELLOW
                    n += 1
    if n:
        doc.save(str(path))
    return n


# ───────────────────── пост-обработка: оформление и служебные остатки ─────────────────────
_LATEX_CMD = {"times": "×", "cdot": "·", "approx": "≈", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "pm": "±",
              "div": "÷", "infty": "∞", "circ": "°", "degree": "°", "percent": "%", "rightarrow": "→", "to": "→",
              "Delta": "Δ", "sum": "Σ", "alpha": "α", "beta": "β", "gamma": "γ", "mu": "µ", "rho": "ρ",
              "sigma": "σ", "lambda": "λ"}
_SUP = str.maketrans("0123456789-+", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺")
_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


def _delatex(text: str) -> str:
    """Сырой LaTeX (приёмка Т7, 10.2: «\\[ Платёж = … \\text{т} \\times … \\]») → обычный текст."""
    if not re.search(r"\\(?:\[|\]|\(|\)|[A-Za-z]{2,})|\$\$", text or ""):
        return text
    t = re.sub(r"(?m)^[ \t]*(?:\\\[|\\\]|\$\$)[ \t]*$\n?", "", text)
    t = re.sub(r"\\\[|\\\]|\\\(|\\\)|\$\$", "", t)
    t = re.sub(r"\\(?:text|mathrm|textbf|mathbf|textit|operatorname|mbox)\s*\{([^{}]*)\}", r"\1", t)
    for _ in range(3):
        t = re.sub(r"\\frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"(\1)/(\2)", t)
    t = re.sub(r"\^\{([0-9+\-]{1,4})\}", lambda m: m.group(1).translate(_SUP), t)
    t = re.sub(r"_\{([0-9]{1,3})\}", lambda m: m.group(1).translate(_SUB), t)
    t = re.sub(r"\\(?:left|right|big|Big)\s*([()\[\]|.])", lambda m: "" if m.group(1) == "." else m.group(1), t)
    t = re.sub(r"\\[,;:!]|\\quad|\\qquad", " ", t)
    t = re.sub(r"\\([A-Za-z]{2,})", lambda m: _LATEX_CMD.get(m.group(1), m.group(1)), t)
    t = re.sub(r"[{}]", "", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r" ([.,;])", r"\1", t)
    return t


def _clean_service(text: str) -> str:
    """Служебные шаблоны промпта в ответе ИИ: «[раздел, место]», «[источник — …]», «[соответствующие
    источники]», указания «в тексте использовать основное значение» (приёмка Т7: 4 + 12 мест)."""
    t = text or ""
    t = re.sub(r"\s*[—–-]?\s*\[(?:раздел|файл|документ|источник)\s*,\s*(?:место|стр\.?|страница|лист)\]", "", t, flags=re.I)
    t = re.sub(r"\[\s*(?:источник|см\.?)\s*(?:[—–:-]|\s)\s*([^\[\]]{1,160}?)\s*\]", r"(источник: \1)", t, flags=re.I)
    t = re.sub(r"\s*\[(?:соответствующ\w+|указанн\w+|нужн\w+|необходим\w+)\s+(?:источник|документ|раздел|данн)\w*\]",
               "", t, flags=re.I)
    t = re.sub(r"\s*\((?:использовать только|значения не смешивать|брать только)[^)]*\)", "", t)
    t = re.sub(r"\s*—\s*(?:в тексте использовать основное значение|укажи расхождение в ответе)", "", t)
    # «[ИЗА]», «[IЗA]» — сокращение в квадратных скобках (как ссылка) → без скобок (ревью: «Чего не хватает»)
    t = re.sub(r"\[\s*([А-ЯЁA-Z]{2,6})\s*\]", r"\1", t)
    return t


_VAGUE_RX = re.compile(r"\b(?:в|из|по|согласно)\s+соответствующ\w+\s+(?:источник|документ|раздел|том|материал)\w*", re.I)


def _mark_vague_refs(text: str) -> str:
    out = []
    for line in (text or "").split("\n"):
        if line.count("|") < 2 and "◈" not in line and _VAGUE_RX.search(line):
            line = line.rstrip() + " ◈ ПРОВЕРИТЬ: источник не назван — укажите файл и страницу."
        out.append(line)
    return "\n".join(out)


_LAT_TWIN = "ABCEHKMOPTXaceopxy"
_CYR_TWIN = "АВСЕНКМОРТХасеорху"
_L2C = str.maketrans(_LAT_TWIN + "I", _CYR_TWIN + "И")
_C2L = str.maketrans(_CYR_TWIN, _LAT_TWIN)
_WORD_RX = re.compile(r"[A-Za-zА-Яа-яЁё]+")


def _fix_mixed_script(text: str) -> str:
    """Слова из латиницы вперемешку с кириллицей (приёмка Т7: «АERMOD», «[IЗA]») → один алфавит: в сторону
    букв, у которых нет двойника в другом алфавите."""
    def fix(m):
        w = m.group(0)
        if not (re.search(r"[A-Za-z]", w) and re.search(r"[А-Яа-яЁё]", w)):
            return w
        lat_only = re.sub(f"[{_LAT_TWIN}I]", "", re.sub(r"[^A-Za-z]", "", w))
        cyr_only = re.sub(f"[{_CYR_TWIN}]", "", re.sub(r"[^А-Яа-яЁё]", "", w))
        if lat_only and not cyr_only:
            return w.translate(_C2L)
        if cyr_only and not lat_only:
            return w.translate(_L2C)
        if not lat_only and not cyr_only:
            ncyr = len(re.findall(r"[А-Яа-яЁё]", w))
            return w.translate(_L2C) if ncyr * 2 >= len(w) else w.translate(_C2L)
        return w
    return _WORD_RX.sub(fix, text or "")


_ABBR_FIX = {
    "ИЗА": ("источник", {"nom_pl": "источники загрязнения атмосферы", "gen_pl": "источников загрязнения атмосферы",
                         "dat_pl": "источникам загрязнения атмосферы", "ins_pl": "источниками загрязнения атмосферы",
                         "nom": "источник загрязнения атмосферы", "gen": "источника загрязнения атмосферы"},
            "источник загрязнения атмосферы", True),
    "ПСП": ("плодород", {"nom_pl": "плодородный слой почвы", "gen_pl": "плодородного слоя почвы",
                         "dat_pl": "плодородному слою почвы", "ins_pl": "плодородным слоем почвы",
                         "nom": "плодородный слой почвы", "gen": "плодородного слоя почвы"},
            "плодородный слой почвы", True),
    # только явная неверная расшифровка «ЗОУИТ (зоны ограничений использования и территориального планирования)»
    # (ревью: в заглушке 2.8)
    "ЗОУИТ": ("особ", {}, "зоны с особыми условиями использования территорий", False),
}
_CASE_ENDS = (("ыми", "ins_pl"), ("ими", "ins_pl"), ("ых", "gen_pl"), ("их", "gen_pl"), ("ым", "dat_pl"),
              ("им", "dat_pl"), ("ые", "nom_pl"), ("ие", "nom_pl"), ("ого", "gen"), ("его", "gen"),
              ("ый", "nom"), ("ий", "nom"), ("ая", "nom"), ("яя", "nom"))


def _case_of(word: str) -> str | None:
    w = word.lower().split("-")[-1]
    for end, case in _CASE_ENDS:
        if w.endswith(end):
            return case
    return None


def _fix_abbr_segment(seg: str) -> tuple[str, list[str]]:
    notes: list[str] = []
    for abbr, (stem, forms, nom, full) in _ABBR_FIX.items():
        if abbr not in seg:
            continue

        def before(m, abbr=abbr, stem=stem, forms=forms, nom=nom):
            words = m.group(1).split()
            if any(stem in w.lower() for w in words):
                return m.group(0)
            span = None
            for k in range(1, min(5, len(words)) + 1):
                ini = "".join(p[0] for w in words[-k:] for p in w.split("-") if p)
                if ini.upper() == abbr:
                    span = k
                    break
            if span is None and len(words) >= len(abbr) and words[-len(abbr)][:1].upper() == abbr[0]:
                span = len(abbr)
            if span is None:
                notes.append(f"{abbr} — {nom}: проверьте, что сокращение употреблено в этом смысле")
                return m.group(0)
            wrong = " ".join(words[-span:])
            case = _case_of(words[-span])
            if case is None:
                notes.append(f"{abbr} — {nom}, а не «{wrong}»")
                return m.group(0)
            notes.append(f"{abbr} — {nom} (ИИ расшифровал «{wrong}», исправлено)")
            return " ".join(words[:-span] + [forms[case]]) + m.group(2)
        if full:
            seg = re.sub(r"((?:[А-Яа-яЁё][А-Яа-яЁё\-]*\s+){0,5}[А-Яа-яЁё][А-Яа-яЁё\-]*)(\s*\(" + abbr + r"\))",
                         before, seg)

        def after(m, abbr=abbr, stem=stem, nom=nom):
            # «ИЗА (индивидуальные зоны допуска)» — расшифровка: только слова, начальные буквы совпадают с
            # сокращением; «ПСП (уклон ≤ 3°, K = 0,6)», «ПСП (по проекту)» — пояснение, не трогаем
            inner = m.group(1).strip()
            if stem in inner.lower() or not re.fullmatch(r"[а-яё][а-яё\- ]{2,79}", inner):
                return m.group(0)
            parts = [p for p in re.split(r"[\s\-]+", inner) if len(p) > 2]
            if len(parts) < 2 or not "".join(p[0] for p in parts).upper().startswith(abbr[:2]):
                return m.group(0)
            notes.append(f"{abbr} — {nom} (ИИ расшифровал «{inner}», исправлено)")
            return f"{abbr} ({nom})"
        seg = re.sub(r"\b" + abbr + r"\s*\(([^()]{3,80})\)", after, seg)
    return seg, notes


def _fix_abbr(text: str, *, notes: bool = True) -> str:
    """Неверные расшифровки сокращений (приёмка Т7: «индивидуальные зоны допуска (ИЗА)», «почвенно-строительные
    породы (ПСП)»; ревью: «ЗОУИТ (зоны ограничений использования и территориального планирования)») — исправляются
    по источнику с пометкой; употребление «(ИЗА)» не к месту — пометка. notes=False — исправить без пометок
    (ответ ИИ «что нужно» в заглушке и ведомости)."""
    out = []
    for line in (text or "").split("\n"):
        if not any(a in line for a in _ABBR_FIX):
            out.append(line)
            continue
        if line.count("|") >= 2:
            cells = line.split("|")
            for ci, c in enumerate(cells):
                new, nn = _fix_abbr_segment(c)
                cells[ci] = new + (" ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(nn)) if nn and notes else "")
            out.append("|".join(cells))
            continue
        new, nn = _fix_abbr_segment(line)
        out.append(new.rstrip() + (" ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(nn)) + "." if nn and notes else ""))
    return "\n".join(out)


def _fix_permille(text: str, context: str) -> str:
    """Уклоны в промилле, записанные ИИ процентами (приёмка Т7, 6.1: «≥ 3 % и ≤ 50 %» при «3‰ … 50‰» в томе)."""
    if not text or not context:
        return text
    ctx = _norm_fragment(context)
    per = {_gcanon(m.group(1)) for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s?‰", ctx)}
    if not per:
        return text
    pct = {_gcanon(m.group(1)) for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s?%", ctx)}
    cand = per - pct
    if not cand:
        return text
    out = []
    for line in text.split("\n"):
        if "%" in line and re.search(r"уклон|продольн|поперечн", line, re.I):
            changed: list[str] = []

            def rep(m, allowed=cand):
                if _gcanon(m.group(1)) in allowed:
                    changed.append(m.group(1))
                    return m.group(1) + " ‰"
                return m.group(0)
            new = re.sub(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s?%", rep, line)
            if changed:
                # в той же строке об уклонах — и остальные значения, которые в источнике в промилле
                # («до 20 % – засев; от 20 % до 50 ‰»: 20 есть и как процент в другом месте тома)
                new = re.sub(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s?%", lambda m: rep(m, per), new)
            if changed and line.count("|") < 2:
                new = new.rstrip() + " ◈ ПРОВЕРИТЬ: в источнике уклоны в промилле (‰), ИИ записал их процентами — исправлено."
            line = new
        out.append(line)
    return "\n".join(out)


_EXT_RX = r"\.(?:pdf|docx?|xlsx?|rtf|txt|odt)"


def _file_key(name: str) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", _norm_chars(name).lower().replace("ё", "е"))


class _Files:
    """Сверка имён файлов из ссылок ИИ с базой объекта: точное → без пробелов/дефисов/регистра →
    единственный файл базы с тем же номером тома (удалённый дубль «Раздел ПД №5_ПОС1_том 5.1.1.1.pdf» →
    «Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf»)."""

    def __init__(self, files: set[str] | None):
        self.files = set(files or ())
        self.keys = {_file_key(f): f for f in self.files}
        self.toks: dict[str, list[str]] = {}
        try:
            from .volumes import volume_token
            for f in self.files:
                t = volume_token(f)
                if t:
                    self.toks.setdefault(t, []).append(f)
            self._vt = volume_token
        except Exception:  # noqa: BLE001
            self._vt = lambda s: ""

    def resolve(self, name: str) -> str | None:
        name = _norm_chars(name or "").strip()
        if not self.files or name in self.files:
            return name
        k = _file_key(name)
        if k in self.keys:
            return self.keys[k]
        tok = self._vt(name)
        cands = self.toks.get(tok) or []
        return cands[0] if tok and len(cands) == 1 else None


def _fix_refs(text: str, files: set[str] | None) -> str:
    """Ссылки «[файл, стр.]» — имена файлов приводятся к именам базы объекта; ссылки на файлы, которых в
    базе нет, заменяются пометкой (приёмка Т7: 9 из 543 ссылок вели на несуществующие файлы)."""
    if not text or not files:
        return text
    fs = _Files(files)

    def repl(m):
        inner = m.group(1)
        if not re.search(_EXT_RX, inner, re.I):
            return m.group(0)
        good, bad = [], []
        for part in inner.split(";"):
            mm = re.match(r"\s*(.+?" + _EXT_RX + r")(.*)$", part, re.I | re.S)
            if not mm:
                if part.strip():
                    good.append(part.strip())
                continue
            fixed = fs.resolve(mm.group(1))
            if fixed:
                good.append((fixed + mm.group(2)).strip())
            else:
                bad.append(re.sub(_EXT_RX + r"$", "", _norm_chars(mm.group(1)).strip(), flags=re.I))
        if not bad:
            return "[" + "; ".join(good) + "]"
        msg = "; ".join(f"«{b}»" for b in bad)
        return ("[" + "; ".join(good) + "] " if good else "") + f"[◈ ПРОВЕРИТЬ: источник {msg} не найден в базе объекта]"
    return re.sub(r"\[([^\[\]\n]{3,400})\]", repl, text)


def _sources_of(hits: list[dict], fs: "_Files | None" = None) -> list[str]:
    srcs: list[str] = []
    for h in hits:
        pl = h.get("payload") or {}
        f = _norm_chars(str(pl.get("file") or "")).strip()
        if fs is not None and f:
            f = fs.resolve(f) or ""
        s = f"{f} {pl.get('loc', '')}".strip() if f else ""
        if s and s not in srcs:
            srcs.append(s)
    return srcs


# ───────────── сторож чисел генерации ─────────────
_G_FAMILIES = [
    ("avtday", r"авт\w*\.?\s*/\s*сут\w*"), ("avth", r"авт\w*\.?\s*/\s*ч\w*"), ("tday", r"т/сут\w*"),
    ("m3year", r"м[³3]\s*/\s*год"), ("mgl", r"мг/л\b"), ("mgkg", r"мг/кг\b"), ("kw", r"[кМм]Вт\b"),
    ("t_m3", r"т/м[³3]"), ("kg_m3", r"кг/м[³3]"), ("mg_m3", r"мг/м[³3]"), ("mg_s", r"мг/с(?:ек\w*)?\b"),
    ("kg_year", r"кг\s*/\s*год"), ("g_s", r"г/с(?:ек\w*)?\b"), ("pdk", r"ПДК"),
    ("t_year", r"т\s*/\s*год|тонн\w*\s*/\s*год|т\s*/\s*период"),
    ("m3_s", r"м[³3]/с\b"), ("m3_h", r"м[³3]/ч\w*"), ("m3_day", r"м[³3]/сут\w*"), ("km_h", r"км/ч\w*"), ("l_s", r"л/с\b"),
    ("ms", r"м/с(?:ек\w*)?\b"), ("rub_t", r"руб\w*\.?\s*/\s*т\b"), ("trub", r"тыс\.?\s*руб\w*"),
    ("mlnrub", r"млн\.?\s*руб\w*"), ("mes", r"мес\w*"), ("mm", r"мм\b"), ("mg", r"мг\b"),
    ("m3", r"м[³3]|куб\w*\.?\s*м\w*"), ("m2", r"м[²2]|кв\.?\s*м\w*"), ("km", r"км\b|километр\w*"),
    ("ha", r"га\b|гектар\w*"), ("db", r"дба?\b"), ("kg", r"кг\b"), ("permil", r"‰|промилле"),
    ("pct", r"%|процент\w*"), ("chel", r"чел\w*|человек\w*"), ("sht", r"шт\w*|штук\w*"), ("rub", r"руб\w*"),
    # «ᵒС» (U+1D52) — так градусы записаны в справке ЦГМС ИЭИ (Т8, Н18: «13,8 °С; 23,2 °С не найдены» — ложно)
    ("deg", r"[°ᵒº˚]\s?[cсCС]?|град\w*"), ("t", r"т\b|тонн\w*"), ("m", r"м\b|метр\w*"), ("sut", r"сут\w*"),
    ("h", r"ч\b|час\w*"),
]
_GUNIT_RX = re.compile(r"^\s{0,2}(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _G_FAMILIES) + ")", re.I)
# ЕДИНИЦА НЕ ПОСЛЕ ЧИСЛА (Т8, Н16/Н18 — ложные «не найдено»): перед числом («…отвода, кв.м | 837») и в подписи
# строки, разорванной числом при вёрстке PDF («Средняя минимальная температура воздуха -13,8 наиболее холодного
# месяца, ᵒС»)
_GUNIT_END_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _G_FAMILIES)
                           + r")[\s|:=+\-–]*$", re.I)
_GUNIT_LBL_RX = re.compile(r"^[^\d|\[\]\n]{0,60}?,\s*(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _G_FAMILIES)
                           + r")(?![А-Яа-яЁёA-Za-z])", re.I)


def _unit_beside(s: str, start: int, end: int) -> str | None:
    """Семейство единицы, стоящей не сразу после числа: перед ним (до 16 знаков) или в конце подписи строки после
    числа («-13,8 наиболее холодного месяца, ᵒС») → ключ _G_FAMILIES или None."""
    m = _GUNIT_END_RX.search(s[max(0, start - 16):start])
    if m:
        return m.lastgroup
    m = _GUNIT_LBL_RX.match(s[end:end + 70])
    return m.lastgroup if m else None
_GNUM_T = re.compile(r"(?<![\d.,\w])(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?(?!\d|[.,]\d)")
_GNUM_C = re.compile(r"(?<![\d.,])(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?(?!\d|[.,]\d)")
_SUPD = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻−–", "0123456789---")
_SCI_RX = re.compile(r"(\d+(?:[.,]\d+)?)\s*[·×xх*]\s*10\s*\^?\s*\(?\s*([⁻\-−–]?\s*[⁰¹²³⁴⁵⁶⁷⁸⁹\d]{1,2})\s*\)?"
                     r"|(\d+(?:[.,]\d+)?)\s*[eEеЕ]\s*([+\-−–]?\s?\d{1,2})(?!\d)")   # «1,2721000E- 08» (PDF)
_G_MASKS = [
    re.compile(r"\[[^\[\]\n]{0,400}\]"),                                                        # ссылки [файл, стр.]
    re.compile(r"\b\d\s?\d{2}\s?\d{3}\s?\d{2}\s?\d{2}\s?\d\b"),                                  # коды ФККО
    re.compile(r"\b\d{1,2}\s+(?:январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
               r"\w*(?:\s+\d{4})?(?:\s*г(?:ода|\.)?)?", re.I),
    re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b"),                                                # даты
    re.compile(r"\b(?:ГОСТ(?:\s*Р)?|СП|СНиП|СанПиН|СН|РД|ОДМ|ВСН|МУ|МР|ГН|ФЗ|ПП(?:\s*РФ)?|ИТС|ОНД|ISO|ИСО|ПНД\s*Ф)"
               r"\s*№?\s*[\d][\d./\-–]*\d(?:\s*-\s*\d{2,4})?(?:-р|-ФЗ)?", re.I),
    re.compile(r"(?:№|N)\s*[\w./\-–]+", re.I),
    re.compile(r"\b\d+(?:[/\-–]\d+)+(?:[/\-–][А-ЯA-Zа-яa-z\d.]+)+"),                               # шифры 117-24/С
    # «стр. 32–33», «табл. 3, 5», «ПК 1‑3» — номера, не значения; продолжение перечня — только номер без
    # единицы и без разрядов после него («ПК 1 – 125 951,92 руб.»: 125 — начало суммы, а не номер ПК)
    # «км 35+200» — пикет; «7,3 км. 200455 м2» — конец предложения, а не номер километра
    re.compile(r"\b(?:ст|стать\w+|п|пп|пункт\w*|табл\w*|таблиц\w*|рис\w*|прил\w*|приложени\w*|раздел\w*|"
               r"подраздел\w*|глав\w*|том\w*|лист\w*|стр|страниц\w*|ИЗА|ИГЭ|источник\w*\s*№?|ПК|пикет\w*|км(?!\.)|"
               r"класс\w*|категори\w*)\.?\s*№?\s*\d+(?:[.,]\d+)*(?:\+\d+(?:[.,]\d+)?)?(?!\d|[.,]\d)(?!\s\d{3}(?!\d))"
               r"(?:(?:\s*,\s*|\s+и\s+|\s*[–—-](?=\s?№?\s?\d)\s?)"
               r"№?\s*\d+(?:[.,]\d+)*(?:\+\d+)?(?!\d|[.,]\d)(?!\s\d{3}(?!\d))(?!\s*[А-Яа-яЁёA-Za-z%‰°]))*", re.I),
    re.compile(r"\b\d+\+\d+(?:[.,]\d+)?"),                                                       # пикеты 35+200
    re.compile(r"\b(?:19|20)\d{2}\s*(?:г\.|год\w*|гг\.)"),                                       # годы
    re.compile(r"(?<=[А-Яа-яЁёA-Za-z)] )\(\s*\d{3,4}\s*\)"),                                      # коды веществ «Бенз(а)пирен (0703)»
    re.compile(r"\bкод\w*\s*(?:ЗВ|вещества|ФККО)?\s*:?\s*\d{3,4}\b", re.I),
]
_DERIVED_RX = re.compile(r"итог|сумм|всего|≈|около|ориентировочн|в среднем|в пересч[её]те|примерно|"
                         r"в общей сложности", re.I)
_NUMCOL_SKIP_RX = re.compile(r"^\s*(?:№|N\b|номер\w*|п/п|код\w*|шифр\w*)", re.I)
# ПЕРЕСЧЁТ ЕДИНИЦ — не выдумка (ревью: «3 827 м» при «3,82705 км», «82,4 мг/с» при «0,0824 г/с», «1,25 млн руб.»
# при «1 250 тыс. руб.», «25 000 м²» при «2,5 га» помечались «не найдено»): семейство → (величина, множитель)
_G_DIM = {"m": ("len", 1.0), "km": ("len", 1e3), "mm": ("len", 1e-3), "m2": ("area", 1.0), "ha": ("area", 1e4),
          "t": ("mass", 1.0), "kg": ("mass", 1e-3), "g_s": ("rate", 1.0), "mg_s": ("rate", 1e-3),
          "t_year": ("myear", 1.0), "kg_year": ("myear", 1e-3), "rub": ("money", 1.0), "trub": ("money", 1e3),
          "mlnrub": ("money", 1e6), "pdk": ("pdk", 1.0)}
_CELL_MARK = "◈ число не найдено в источниках"


def _gmask(s: str) -> str:
    for rx in _G_MASKS:
        s = rx.sub(lambda m: " " * len(m.group(0)), s)
    return s


def _gcanon(t: str) -> str:
    t = re.sub(r"\s", "", t).replace(",", ".")
    return t.rstrip("0").rstrip(".") if "." in t else t


def _specific(c: str) -> bool:
    """«Характерное» число (от 4 значащих цифр: 134,8; 3827,05; 200455) — случайно совпасть не может."""
    return _sig_digits(c) >= 4


def _sci_value(m) -> float | None:
    try:
        if m.group(1) is not None:
            mant, exp = m.group(1), m.group(2)
        else:
            mant, exp = m.group(3), m.group(4)
        exp = re.sub(r"\s", "", exp.translate(_SUPD))
        return float(mant.replace(",", ".")) * (10.0 ** int(exp))
    except (TypeError, ValueError, OverflowError):
        return None


class _Ctx:
    """Числа источников подраздела (фрагменты + показатели + паспорт ПК): канон, пары «число + единица»,
    значения для сверки округлений и записи «2,7 × 10⁻⁷»."""

    def __init__(self, context: str):
        s = _gmask(_norm_fragment(context or ""))
        self.nums: set[str] = set()
        self.pairs: set[tuple[str, str]] = set()
        self.bases: dict[str, set[str]] = {}
        fl: list[float] = []
        fl_base: dict[str, list[float]] = {}
        fl_dim: dict[str, list[float]] = {}
        for m in _SCI_RX.finditer(s):
            v = _sci_value(m)
            if v is not None:
                fl.append(v)
                um = _GUNIT_RX.match(s[m.end(): m.end() + 16])
                if um and um.lastgroup in _G_DIM:
                    dim, k = _G_DIM[um.lastgroup]
                    fl_dim.setdefault(dim, []).append(v * k)
        for m in _GNUM_C.finditer(s):
            raw = m.group(0)
            um = _GUNIT_RX.match(s[m.end(): m.end() + 16])
            fam = um.lastgroup if um else _unit_beside(s, m.start(), m.end())
            parts = raw.split(" ")
            cands = {_gcanon(raw)} | ({_gcanon(p) for p in parts} if len(parts) > 1 else set())
            self.nums |= cands
            with_unit = {_gcanon(raw)} | ({_gcanon(parts[-1])} if len(parts) > 1 else set())
            for c in cands:
                f = _num_f(c)
                if f is not None:
                    fl.append(f)
            if fam:
                base = fam.split("_")[0]
                for c in with_unit:
                    self.pairs.add((c, fam))
                    self.bases.setdefault(c, set()).add(base)
                    f = _num_f(c)
                    if f is not None:
                        fl_base.setdefault(base, []).append(f)
                if fam in _G_DIM:
                    dim, k = _G_DIM[fam]
                    for c in with_unit:
                        f = _num_f(c)
                        if f is not None:
                            fl_dim.setdefault(dim, []).append(f * k)
        self.floats = sorted(fl)
        self.floats_base = {k: sorted(v) for k, v in fl_base.items()}
        self.floats_dim = {k: sorted(v) for k, v in fl_dim.items()}

    @staticmethod
    def _near_in(arr: list[float], x: float, tol: float) -> bool:
        i = bisect.bisect_left(arr, x - tol)
        return i < len(arr) and arr[i] <= x + tol

    def converted(self, c: str, fam: str | None, *, scale: float = 1.0, dim: str | None = None) -> bool:
        """Пересчёт единиц того же рода: «3 827 м» = «3,82705 км» с точностью записи числа ИИ."""
        if dim is None:
            if fam not in _G_DIM:
                return False
            dim, k = _G_DIM[fam]
        else:
            k = 1.0
        x = _num_f(c)
        if x is None or dim not in self.floats_dim:
            return False
        dec = len(c.split(".")[1]) if "." in c else 0
        tol = 0.5 * 10 ** (-dec) * k * scale + 1e-12 * abs(x * k * scale)
        return self._near_in(self.floats_dim[dim], x * k * scale, tol)

    def _rounded(self, c: str, base: str | None) -> bool:
        """«3,827 км» — округление «3,82705 км» из источника; «16,9 км» при «16,8 км» — нет. Короткие числа (до 2
        значащих цифр) округлением не подтверждаются (Т8, Н7/Н8: «4,4» подтверждалось любым «4,4…» источников);
        кратности и доли ПДК округлением не подтверждаются вовсе — см. _value_checks (Т8, G4: «1,03» = «1,030472»
        т/год керосина)."""
        x = _num_f(c)
        if x is None or _sig_digits(c) < 3:
            return False
        dec = len(c.split(".")[1]) if "." in c else 0
        tol = 0.5 * 10 ** (-dec) + 1e-12
        arr = self.floats_base.get(base, []) if base else self.floats
        return self._near_in(arr, x, tol)

    def has_float(self, v: float) -> bool:
        tol = abs(v) * 0.005 + 1e-30
        return self._near_in(self.floats, v, tol)

    def ok(self, c: str, fam: str | None, *, table: bool) -> bool:
        if fam:
            base = fam.split("_")[0]
            if (c, fam) in self.pairs or base in self.bases.get(c, ()):
                return True
            if c in self.nums and (table or _specific(c)):
                return True
            return self._rounded(c, base) or self.converted(c, fam)
        return c in self.nums or (table and self._rounded(c, None))


def _unsupported(seg: str, ctx: _Ctx, *, table: bool) -> list[str]:
    s = _gmask(_norm_chars(seg))
    out: list[str] = []

    def sci(m):
        v = _sci_value(m)
        if v is not None and not ctx.has_float(v):
            lbl = re.sub(r"\s+", " ", m.group(0)).strip()
            if lbl not in out:
                out.append(lbl)
        return " " * len(m.group(0))
    s = _SCI_RX.sub(sci, s)
    for m in _GNUM_T.finditer(s):
        raw = m.group(0)
        c = _gcanon(raw)
        if _sig_digits(raw) < 2 or re.fullmatch(r"(?:19|20)\d{2}", c):
            continue
        um = _GUNIT_RX.match(s[m.end(): m.end() + 16])
        fam = um.lastgroup if um else None
        if not table and not fam and not _specific(c):
            continue
        if ctx.ok(c, fam, table=table):
            continue
        if fam == "pct" and re.match(r"\s*ПДК", s[m.end() + um.end(): m.end() + um.end() + 8]) and \
                ctx.converted(c, None, scale=0.01, dim="pdk"):
            continue                          # «35 % ПДК» = «0,35 ПДК»
        lbl = (raw + (" " + um.group(0).strip() if um else "")).strip()
        if lbl not in out:
            out.append(lbl)
    return out


def mark_unsupported_numbers(text: str, context: str) -> str:
    """СТОРОЖ ЧИСЕЛ (приёмка Т7, находка 1): число с единицей, которого нет ни во фрагментах подраздела, ни в
    показателях и паспорте по ПК, получает пометку «◈ ПРОВЕРИТЬ: число … не найдено в источниках»; в таблице —
    у ячейки (там проверяются все числа: единица обычно в шапке). Итоги, суммы и пересчёты ИИ («итого
    125 951,92 руб.», «≈ 16,9 км (сумма ПК)») за данные тома не выдаются."""
    if not text or not (context or "").strip():
        return text
    ctx = _Ctx(context)
    out: list[str] = []
    in_table = False
    header: list[str] = []
    for line in text.split("\n"):
        if line.count("|") >= 2:
            if not in_table:
                in_table = True
                header = line.split("|")
                out.append(line)              # шапка
                continue
            if _is_sep_row(line):
                out.append(line)
                continue
            cells = line.split("|")
            first = next((c.strip() for c in cells if c.strip()), "")
            for ci, cell in enumerate(cells):
                if not cell.strip() or "◈" in cell:
                    continue
                if ci < len(header) and _NUMCOL_SKIP_RX.search(header[ci] or ""):
                    continue                  # «№ п/п», «Код», «Шифр» — номера, а не значения
                if _unsupported(cell, ctx, table=True):
                    cells[ci] = (f" {cell.strip()} {_CELL_MARK}"
                                 + (" (похоже на итог ИИ)" if _DERIVED_RX.search(first) else "") + " ")
            out.append("|".join(cells))
            continue
        in_table = False
        if line.lstrip().startswith("◈"):
            out.append(line)
            continue
        sents = []
        for sent in _split_sentences(line):
            if "◈ ПРОВЕРИТЬ: числ" in sent:   # уже помечено (повторный проход)
                sents.append(sent)
                continue
            core = sent.split("◈")[0]
            bad = _unsupported(core, ctx, table=False)
            # число уже помечено сверкой со страницей/ПК (mark_value_sources) — второй пометки не нужно
            marked = sent[len(core):]

            def _in_marked(b: str) -> bool:
                mm = re.match(r"[\d\s.,]+", b)
                return bool(marked and mm and mm.group(0).strip() and re.search(
                    r"(?<![\d.,])(?<!\d\s)" + re.escape(mm.group(0).strip()) + r"(?!\d|[.,]\d|\s\d)", marked))
            bad = [b for b in bad if not _in_marked(b)]
            if bad:
                one = len(bad) == 1
                sent = (sent.rstrip() + f" ◈ ПРОВЕРИТЬ: {'число' if one else 'числа'} {'; '.join(bad[:5])} "
                        f"{'не найдено' if one else 'не найдены'} в источниках подраздела"
                        + (" — похоже на итог или пересчёт ИИ, в томах такого значения нет" if _DERIVED_RX.search(core)
                           else "") + ".")
            sents.append(sent)
        out.append(" ".join(sents))
    return "\n".join(out)


# ───────────── сверка значений с источниками: страница, пусковой комплекс, единица, расчёт ИИ (Т8, Б-Т8-4) ─────────────
# Сторож чисел сверял только НАЛИЧИЕ числа где-нибудь в контексте подраздела, поэтому (приёмка Т8): в 9.1.1 (ПК 1, подпись
# «[том 6.1, стр. 81]») 5 значений из 7 взяты из тома 6.2 стр. 79 и выглядели подтверждёнными; в 5.4.1 т/год «Всего за
# период» и г/с 2045 г. поданы как мг/м³, а «кратности превышения ПДК» ИИ вычислил сам (17,94 при 0,46 доли ПДК в томе);
# в 4.1 участок ИПИ ПК 3 подан как отвод ПК 1. Теперь у каждого значения проверяется:
#   G1 — есть ли оно на странице из своей ссылки (±1 страница; ссылка предложения, строки таблицы или подписи таблицы);
#   G2 — подтверждено ли источниками своего пускового комплекса (заголовок «Пусковой комплекс N», строка «ПК N»,
#        столбец «ПК N», упоминание ПК в предложении); общее для объекта (документ без ПК) не помечается;
#   G3 — та же ли в источнике единица (не т/год и г/с вместо мг/м³) и роль (не итог «Всего веществ» вместо вещества);
#   G4 — кратности, доли ПДК, превышения ИИ не вычисляет: значение должно стоять в источнике дословно.
_REF_RX = re.compile(r"\[([^\[\]\n]{3,400})\]")
_PAGE_MARK_RX = re.compile(r"(?<![А-Яа-яЁё])(?:стр|с|л|лист\w*)\.?\s*(\d[\d\s,–—-]*)", re.I)
# «ПК 1‑3» — диапазон (не один ПК), а «ПК 1 – 7,3 км» — ПК 1 и его значение
_PK_AT_RX = re.compile(r"(?:(?<![А-Яа-яЁёA-Za-z])ПК|пусков\w*\s+комплекс\w*)\s*(?:№\s*)?(\d)(?!\d|[.,+]\d)"
                       r"(?!\s*[-–—]\s*\d(?![\d.,]))"
                       r"|(?<![\d.,])(\d)\s*-?\s*(?:го|й|ой|ом|ому|м)?\s+пусков\w*|\b(I{1,3})\s+пусков\w*", re.I)
_COL_RATIO_RX = re.compile(r"кратн\w*|превышени\w*|дол\w*\s+ПДК|в\s+долях|отношени\w*|процент\w*\s+от|%\s*от", re.I)
_TOTAL_RX = re.compile(r"(?<![А-Яа-яЁё])(?:Всего|Итого|в\s+том\s+числе|жидких|газообразн\w*|тв[её]рд\w*\s*:)", re.I)
# единицы шапки PDF-таблицы, вытянутой в строку: «… Код Наименование г/с т/год», «Выброс, г/с Выброс, т/г», «м3 т»
_HU_RX = re.compile(r"(?<![\w/])(г/сек\.?|г/с|т/год|т/г(?![а-яё])|т/период|мг/м[3³]|м[3³](?![/\w])|т(?![\w/.])|кг(?![\w/]))", re.I)
_HU_FAM = {"г/с": "g_s", "г/сек": "g_s", "т/год": "t_year", "т/г": "t_year", "т/период": "t_year", "мг/м3": "mg_m3",
           "м3": "m3", "т": "t", "кг": "kg"}
_ROW_TOK_RX = re.compile(r"[\s|]*(-|–|—|\d+(?:[.,]\d+)?(?:\s?[EЕeе]\s?[-−–+]?\s?\d{1,2})?)(?=[\s|]|$)")
_FAM_GROUP = {"mg_m3": "conc", "mgl": "conc_w", "mgkg": "conc_s", "g_s": "rate", "mg_s": "rate", "t_year": "mass",
              "kg_year": "mass", "t": "mass", "kg": "mass", "m2": "area", "ha": "area", "m3": "vol", "m3year": "vol_y",
              "m3_day": "vol_d", "m3_h": "vol_h", "m3_s": "flow", "l_s": "flow", "avtday": "traffic", "avth": "traffic_h",
              "db": "noise", "pdk": "ratio", "ratio": "ratio", "pct": "pct", "permil": "permil", "deg": "deg",
              "km": "len", "m": "len", "mm": "len", "chel": "people", "sht": "pcs", "mes": "time", "rub": "money",
              "trub": "money", "mlnrub": "money", "ms": "speed", "km_h": "speed", "kw": "power"}
_FAM_LABEL = {"mg_m3": "мг/м³", "g_s": "г/с", "mg_s": "мг/с", "t_year": "т/год", "kg_year": "кг/год",
              "t": "т", "kg": "кг", "m2": "м²", "ha": "га", "m3": "м³", "avtday": "авт./сут", "db": "дБА", "l_s": "л/с",
              "pdk": "доли ПДК", "ratio": "доли ПДК", "pct": "%", "deg": "°С", "km": "км", "m": "м", "m3_day": "м³/сут"}


def _ref_pages(rest: str) -> list[int]:
    """«стр. 38, 445», «стр. 32–33 (таблица)», «с. 3» → [38, 445], [32, 33], [3]."""
    rest = re.sub(r"\([^()]*\)", " ", rest or "")
    m = _PAGE_MARK_RX.search(rest)
    body = m.group(1) if m else (rest if re.fullmatch(r"[\d\s,–—-]+", rest.strip() or "x") else "")
    out: list[int] = []
    for a, b in re.findall(r"(\d+)(?:\s*[–—-]\s*(\d+))?", body):
        x, y = int(a), int(b or a)
        out += list(range(x, y + 1)) if 0 <= y - x <= 5 else [x, y]
    return sorted(set(out))


def _parse_refs(inner: str) -> list[tuple[str, list[int]]]:
    """«A.pdf, стр. 54 (таблица); B.pdf, стр. 38, 445» → [(«A.pdf», [54]), («B.pdf», [38, 445])]."""
    out: list[tuple[str, list[int]]] = []
    for part in (inner or "").split(";"):
        mm = re.match(r"\s*(.+?" + _EXT_RX + r")\s*,?\s*(.*)$", part, re.I | re.S)
        if mm:
            out.append((_norm_chars(mm.group(1)).strip(), _ref_pages(mm.group(2))))
        elif out and _ref_pages(part):          # «[ПОС1.pdf, стр. 93; стр. 126]» — страница того же файла
            out[-1] = (out[-1][0], sorted(set(out[-1][1] + _ref_pages(part))))
    return out


def _line_refs(line: str) -> list[tuple[str, list[int]]]:
    return [x for m in _REF_RX.finditer(line or "") for x in _parse_refs(m.group(1))]


def _ref_only(line: str) -> bool:
    """Строка из одних ссылок «[файл, стр. N]» (подпись таблицы или абзаца над ней)."""
    return bool(_line_refs(line)) and not re.sub(r"[\s.;,:()]", "", _REF_RX.sub("", line or ""))


def _ctx_sources(context: str) -> list[tuple[str, int | None, str]]:
    """Что видел ИИ: [(файл, страница, текст)] — фрагменты «[файл, стр. N] текст» и в строках показателей — значение
    перед своей ссылкой («- Протяжённость трассы: 7,3 км [ТКР 3.1.1.pdf, стр. 24]; 5,92 км (ПК 2) [ПОС 5.1.2.pdf, …]»)."""
    out: list[tuple[str, int | None, str]] = []
    for line in _norm_fragment(context or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^\[([^\[\]\n]{3,400})\]\s?(.*)$", line)
        refs = _parse_refs(m.group(1)) if m else []
        if refs:
            f, pg = refs[0]
            out.append((f, pg[0] if pg else None, m.group(2)))
            continue
        pos = 0
        for r in _REF_RX.finditer(line):
            seg = re.split(r"[;—]|:\s", line[pos:r.start()])[-1]
            for f, pg in _parse_refs(r.group(1)):
                out.append((f, pg[0] if pg else None, seg))
            pos = r.end()
    return out


_EXACT: dict[str, Any] = {}


def _int_rx(ip: str) -> str:
    """«38483» → 38[ ]?483 (разряды через пробел, неразрывный пробел или слитно)."""
    groups, rest = [], ip
    while len(rest) > 3:
        groups.insert(0, rest[-3:])
        rest = rest[:-3]
    groups.insert(0, rest)
    return r"[\s\u00a0\u202f]?".join(re.escape(g) for g in groups)


def _exact_rx(c: str, strict: bool = False):
    """Значение дословно (канон _gcanon): «0.84» = «0,84» = «0,840», «38483.21» = «38 483,21»; «1.03» ≠ «1,030472».
    strict — без лишних нулей в конце («0,50» ≠ «0,50000»: это ПДК SO₂, а не кратность)."""
    key = ("s:" if strict else "") + c
    rx = _EXACT.get(key)
    if rx is None:
        ip, _, dp = c.partition(".")
        core = _int_rx(ip)
        if strict:
            core += (r"[.,]" + re.escape(dp)) if dp else ""
        else:
            core += (r"[.,]" + re.escape(dp) + r"0*") if dp else r"(?:[.,]0+)?"
        rx = re.compile(r"(?<![\d.,])" + core + r"(?!\d|[.,]\d)")
        if len(_EXACT) > 20000:
            _EXACT.clear()
        _EXACT[key] = rx
    return rx


_NUMIDX: dict[str, Any] = {}


def _corpus_num_index(pages: dict) -> dict[str, set]:
    """{канон числа: {(файл, страница)}} по всему корпусу — подтверждение значения документами своего ПК, которых
    ИИ не видел (шлам 0,84 т одинаков у всех ПК). Строится один раз на корпус."""
    key = (id(pages), len(pages))
    hit = _NUMIDX.get("idx")
    if hit and hit[0] == key:
        return hit[1]
    idx: dict[str, set] = {}
    memo: dict[str, set] = {}                 # одни и те же числа повторяются по корпусу: канон — один раз (≈ втрое быстрее)
    for (f, p), texts in pages.items():
        for t in texts:
            for m in _GNUM_C.finditer(_norm_chars(t or "")):
                raw = m.group(0)
                cs = memo.get(raw)
                if cs is None:
                    parts = raw.split(" ")
                    cs = memo[raw] = {_gcanon(raw)} | ({_gcanon(x) for x in parts} if len(parts) > 1 else set())
                for c in cs:
                    idx.setdefault(c, set()).add((f, p))
    _NUMIDX.clear()
    _NUMIDX["idx"] = (key, idx)
    return idx


def _header_cluster(s: str, pos: int) -> list[str] | None:
    """Последняя перед pos шапка единиц столбцов (≥ 2 единицы подряд через ≤ 25 знаков без цифр): «Наименование г/с
    т/год» → [g_s, t_year]; «Макс. выброс (г/с) Валовый выброс (т/г) Средний выброс (г/с)» → [g_s, t_year, g_s]."""
    toks = [(m.start(), m.end(), _HU_FAM.get(m.group(1).lower().rstrip(".").replace("³", "3"))) for m in
            _HU_RX.finditer(s, max(0, pos - 4000), pos)]
    best, cur = None, []
    for st, en, fam in toks:
        if cur and (st - cur[-1][1] > 25 or re.search(r"\d", s[cur[-1][1]:st])):
            if len(cur) >= 2:
                best = cur
            cur = []
        cur.append((st, en, fam))
    if len(cur) >= 2:
        best = cur
    return [f for _, _, f in best] if best and all(best_f for _, _, best_f in best) else None


def _tail_count(s: str, end: int) -> int:
    """Сколько чисел стоит в строке PDF-таблицы ПОСЛЕ значения (до кода следующего вещества «0304 Азот», номера
    следующей строки «2 Осадок» или слова)."""
    k, i = 0, end
    ex = re.match(r"\s?[EЕeе]\s?[-−–+]?\s?\d{1,2}", s[end:end + 8])     # «2,3779000E-08» — это одно число
    if ex:
        i += ex.end()
    while k < 8:
        m = _ROW_TOK_RX.match(s, i)
        if not m:
            break
        tok, nxt = m.group(1), s[m.end():m.end() + 3]
        if re.fullmatch(r"\d{4}", tok) and re.match(r"\s*[А-ЯЁа-яёA-Za-z(]", nxt):
            break
        if re.fullmatch(r"\d{1,3}", tok) and re.match(r"\s+[А-ЯЁ]", nxt):
            break
        k += 1
        i = m.end()
    return k


def _src_unit(s: str, start: int, end: int) -> str | None:
    """Единица значения в источнике: сразу после числа, перед ним или в подписи строки; в строке PDF-таблицы — по
    шапке единиц столбцов и месту числа в строке («ПДК м/р 0,20000 3 - 3,587382 0304 …» при шапке «г/с т/год» —
    последний столбец, т/год)."""
    um = _GUNIT_RX.match(s[end:end + 16])
    if um:
        return um.lastgroup
    fam = _unit_beside(s, start, end)
    if fam:
        return fam
    if re.search(r"(?:[-–]|\d)[\s|]*$", s[max(0, start - 8):start]) or re.match(r"[\s|]+[-–]?\d", s[end:end + 6]):
        hdr = _header_cluster(s, start)
        if hdr:
            k = _tail_count(s, end)
            if k < len(hdr):
                return hdr[len(hdr) - 1 - k]
    return None


def _num_run_start(t: str) -> int:
    """Начало хвоста t из чисел («11,17»), тире, двоеточий и разделителей (пробел, «|»); хвост начинается с числа,
    тире или двоеточия, не с пробела. Разбор справа налево за один проход (Т8, ревью: регэксп
    «(?:(?:[-–]|\\d+(?:[.,]\\d+)?|:)[\\s|]*)*$» с «\\d+» внутри «*» откатывался экспоненциально — 24 цифры подряд
    в таблице корпуса = 36 с, подраздел 5.4 прогона 6 = 109 с)."""
    i = len(t)
    while i > 0:
        ch = t[i - 1]
        if ch.isdecimal() or ch.isspace() or ch in "|:-–":
            i -= 1
        elif ch in ".," and i >= 2 and t[i - 2].isdecimal() and i < len(t) and t[i].isdecimal():
            i -= 1                                # «,» и «.» — только внутри числа
        else:
            break
    while i < len(t) and (t[i].isspace() or t[i] == "|"):
        i += 1
    return i


def _src_row_label(s: str, start: int) -> str:
    """Название строки таблицы источника перед числом: «… 1,01300 Всего веществ : 13 - 11,17437519» → «Всего
    веществ»."""
    a = max(0, start - 200)
    rs = a + _num_run_start(s[a:start])
    seg = s[max(0, rs - 80):rs]
    mm = re.search(r"\d[^\d]*$", seg)
    return (seg[mm.start() + 1:] if mm else seg).strip(" |:;,")


def _col_family(h: str) -> str | None:
    """Единица (величина) столбца по шапке: «Максимально разовая концентрация, мг/м³» → mg_m3; «Кратность превышения
    ПДК» → ratio; «Количество, т» → t; без единицы — None."""
    h = _norm_chars(h or "")
    if _COL_RATIO_RX.search(h):
        return "ratio"
    h = re.sub(r"(?<![А-Яа-яЁё])(?:м/р|с/с|ПДК)(?![А-Яа-яЁё])", " ", h)    # «ПДК м/р, мг/м³» — единица мг/м³, не «м"
    last, i = None, 0
    while i < len(h):
        um = None if (i and (h[i - 1].isalpha() or h[i - 1] == "/")) else _GUNIT_RX.match(h[i:i + 20])
        if um and not um.group(0)[:1].isspace():
            last = um.lastgroup
            i += len(um.group(0))             # «мг/м³» — не «мг/м³» и ещё «м³»
            continue
        i += 1
    return last


def _pk_ok(pk: str | None, valid: set[str] | None) -> bool:
    return bool(pk) and (pk in valid if valid else 1 <= int(pk) <= 9)


def _pk_mentions(s: str, valid: set[str] | None) -> list[tuple[int, str]]:
    s = _REF_RX.sub(lambda m: " " * len(m.group(0)), _norm_chars(s or ""))
    out = []
    for m in _PK_AT_RX.finditer(s):
        pk = m.group(1) or m.group(2) or (str(len(m.group(3))) if m.group(3) else None)
        if _pk_ok(pk, valid):
            out.append((m.start(), pk))
    return out


def _pk_near(core: str, start: int, end: int, valid: set[str] | None) -> str | None:
    """ПК числа в предложении: «5,92 км (ПК 2)» — после числа в скобках; иначе ближайшее упоминание ПК перед числом."""
    m = re.match(r"[^\d\[\]]{0,12}?\(\s*(?:ПК|пусков\w*\s+комплекс\w*)\s*(\d)\s*\)", core[end:end + 40], re.I)
    if m and _pk_ok(m.group(1), valid):
        return m.group(1)
    prev = [pk for pos, pk in _pk_mentions(core, valid) if pos < start]
    return prev[-1] if prev else None


def _heading_scope(line: str, cur: str | None, valid: set[str] | None) -> str | None:
    """ПК внутреннего заголовка ИИ («### Пусковой комплекс 1 (том 6.1)»); заголовок-период («Период реконструкции»)
    под заголовком ПК сохраняет его ПК; любой другой заголовок область ПК закрывает."""
    pks = {pk for _, pk in _pk_mentions(line, valid)}
    if len(pks) == 1:
        return next(iter(pks))
    if not pks and _pk_scope(line) is None and _text_period(line) and \
            len(re.findall(r"[А-Яа-яЁё]{3,}", line)) <= 4:
        return cur
    return None


def _line_scopes(lines: list[str], valid: set[str] | None = None) -> list[str | None]:
    """ПК, к которому относится каждая строка текста ИИ: по внутреннему заголовку («### Пусковой комплекс 1», «9.1.1.
    Пусковой комплекс 1») — до следующего заголовка; по строке-подписи перечня или таблицы («Пусковой комплекс 1:»,
    «В период строительства по пусковому комплексу 2 образуются следующие отходы:») — на пункты перечня и таблицу под
    ней (Т8: в 9.2 и 9.4 «Протяжённость трассы: 7,3 км» под «Пусковой комплекс 1:» получала «только ПК 1, не всего
    объекта» — десять ложных пометок)."""
    out: list[str | None] = []
    head: str | None = None
    lst: str | None = None
    for ln in lines:
        st = ln.strip()
        if not st or ln.count("|") >= 2 or st.startswith("◈") or _ref_only(st):
            out.append(lst or head)
            continue
        if not _REF_RX.search(ln) and _heading_of(ln) is not None:
            head, lst = _heading_scope(ln, head, valid), None
            out.append(head)
            continue
        pks = {pk for _, pk in _pk_mentions(st, valid)}
        if st.endswith(":") and len(pks) == 1 and len(re.findall(r"[А-Яа-яЁё]+", st)) <= 14:
            lst = next(iter(pks))
            out.append(lst)
            continue
        if lst and not re.match(r"^(?:[—–\-•*]|\d{1,2}[.)])\s", st):
            lst = None
        out.append(lst or head)
    return out


def _pg(p) -> str:
    return f", стр. {p}" if p is not None else ""


class _Src:
    """Источники подраздела для сверки значений: фрагменты, которые видел ИИ (с файлом и страницей), и страницы
    корпуса базы (_corpus_pages: страница целиком, а не 1 500 знаков фрагмента)."""

    def __init__(self, context: str, pages: dict | None = None, valid: set[str] | None = None):
        self.frags = _ctx_sources(context)
        self.pages = pages or {}
        self.valid = valid or None
        self.pk_on = valid is None or bool(valid)          # пустое множество — объект без ПК: G2 выключен
        names = {f for f, _ in self.pages} | {f for f, _, _ in self.frags}
        self._names = names
        self._keys = {_file_key(f): f for f in names}
        self._pk: dict = {}
        self._tok: dict = {}
        self._ptxt: dict = {}
        self._nctx: dict = {}
        self._fctx: dict = {}
        self._occ: dict = {}

    def resolve(self, f: str) -> str | None:
        f = _norm_chars(f or "").strip()
        return f if f in self._names else self._keys.get(_file_key(f))

    def tok(self, f: str) -> str:
        if f not in self._tok:
            try:
                from .volumes import volume_token
                self._tok[f] = volume_token(f)
            except Exception:  # noqa: BLE001
                self._tok[f] = ""
        return self._tok[f]

    def pk(self, f: str) -> str | None:
        if f not in self._pk:
            self._pk[f] = _pk_from_token(self.tok(f), self.valid)
        return self._pk[f]

    def label(self, f: str) -> str:
        t = self.tok(f)
        return f"том {t}" if t else Path(f).stem

    def page_text(self, f: str, p: int) -> str:
        key = (f, p)
        if key not in self._ptxt:
            parts = [_norm_fragment(re.sub(r"\s+", " ", t or "")) for t in self.pages.get((f, str(p))) or []]
            parts += [t for ff, pp, t in self.frags if ff == f and pp == p]
            self._ptxt[key] = " … ".join(x for x in parts if x)
        return self._ptxt[key]

    def near_text(self, f: str, p: int) -> str:
        return " … ".join(x for x in (self.page_text(f, q) for q in (p - 1, p, p + 1)) if x)

    def page_at(self, f: str, p: int | None, s: str, pos: int) -> int | None:
        """Страница, на которой стоит знак pos текста s = near_text(f, p), — для пометки: пользователь идёт на лист,
        где число действительно стоит, а не на страницу ссылки ±1 (ревью Т8fix: «т/год» 3,587382 стоит на стр. 31,
        пометка вела на стр. 32)."""
        if p is None or s != self.near_text(f, p):
            return p
        off = 0
        for q in (p - 1, p, p + 1):
            t = self.page_text(f, q)
            if not t:
                continue
            if pos < off + len(t):
                return q
            off += len(t) + len(" … ")
        return p

    def other_unit(self, f: str, p: int | None, c: str, col: str | None) -> str:
        """Значение стоит на странице ссылки (±1), но с другой единицей, чем у столбца таблицы ИИ: «в источнике это
        т/год, а не мг/м³ (том 6.1, стр. 31)» — точнее, чем «нет на указанной странице»."""
        g = _FAM_GROUP.get(col or "")
        if not g or g == "ratio" or p is None:
            return ""
        s = self.near_text(f, p)
        for m in _exact_rx(c).finditer(s):
            fam = _src_unit(s, m.start(), m.end())
            if _FAM_GROUP.get(fam or "") not in (None, g):
                return (f"в источнике это {_FAM_LABEL.get(fam, fam)}, а не {_FAM_LABEL.get(col, col)} "
                        f"({self.label(f)}{_pg(self.page_at(f, p, s, m.start()))})")
        return ""

    def exact_page(self, f: str, p: int | None, c: str) -> int | None:
        """Страница из p, p − 1, p + 1, где значение c стоит дословно (иначе p) — для текста пометки."""
        if p is None:
            return p
        rx = _exact_rx(c)
        return next((q for q in (p, p - 1, p + 1) if rx.search(self.page_text(f, q))), p)

    def near_ctx(self, f: str, p: int) -> "_Ctx | None":
        key = (f, p)
        if key not in self._nctx:
            t = self.near_text(f, p)
            self._nctx[key] = _Ctx(t) if t.strip() else None
        return self._nctx[key]

    def frag_ctx(self, i: int) -> "_Ctx":
        if i not in self._fctx:
            self._fctx[i] = _Ctx(self.frags[i][2])
        return self._fctx[i]

    @staticmethod
    def _unit_ok(text: str, ctx: "_Ctx", c: str, fam: str | None, table: bool, col: str | None) -> bool:
        """Значение есть в тексте (допуски сторожа чисел), а в таблице с единицей столбца — хоть раз не с другой
        единицей (Т8, Н7: «4,4» т в 9.1.2 «подтверждалось» строкой «Кирпичная кладка – 4,40 м3» той же страницы)."""
        if not ctx.ok(c, fam, table=table):
            return False
        g = _FAM_GROUP.get(col or fam or "")
        if not table or not g or g == "ratio" or (fam and (c, fam) in ctx.pairs):
            return True
        occ = list(_exact_rx(c).finditer(text))
        if not occ:
            return True                       # подтверждено округлением или пересчётом единиц
        for m in occ:
            u = _src_unit(text, m.start(), m.end())
            if u is None or _FAM_GROUP.get(u) in (g, None):
                return True
        return False

    def confirms(self, f: str, p: int, c: str, fam: str | None, table: bool, col: str | None = None) -> bool:
        ctx = self.near_ctx(f, p)
        return ctx is not None and self._unit_ok(self.near_text(f, p), ctx, c, fam, table, col)

    def where(self, c: str, fam: str | None, table: bool, col: str | None = None) -> list[tuple[str, int | None]]:
        """Фрагменты контекста, где значение есть (с теми же допусками, что у сторожа чисел)."""
        return list(dict.fromkeys((f, p) for i, (f, p, t) in enumerate(self.frags)
                                  if self._unit_ok(t, self.frag_ctx(i), c, fam, table, col)))

    def corpus_pk_has(self, c: str, pk: str) -> bool:
        if not self.pages:
            return False
        return any(self.pk(f) == pk for f, _p in _corpus_num_index(self.pages).get(c, ()))

    def verbatim(self, raw: str) -> bool:
        """Расчётная величина стоит в источнике дословно, как её написал ИИ: те же цифры («,» = «.»)."""
        rx = _exact_rx(re.sub(r"\s", "", raw).replace(",", "."), strict=True)
        return any(rx.search(t) for _f, _p, t in self.frags)

    def zero_ratio_ok(self, raw: str) -> bool:
        """Нулевая кратность/доля ПДК («0,00») стоит в источнике в роли доли ПДК: «0,00 ПДК» или в таблице/фразе
        с «доли ПДК», «кратность», «превышение» в пределах 400 знаков перед числом. «0,00» встречается в любом томе,
        поэтому дословного совпадения мало (ревью Т8fix: в 5.4.1 7 нулевых кратностей ИИ, у бенз(а)пирена ПК 1 —
        без строки вещества в источнике)."""
        rx = _exact_rx(re.sub(r"\s", "", raw).replace(",", "."), strict=True)
        for _f, _p, t in self.frags:
            for m in rx.finditer(t):
                if re.match(r"\s*(?:дол\w*\s+|в\s+долях\s+)?ПДК", t[m.end():m.end() + 24], re.I) or \
                        _COL_RATIO_RX.search(t, max(0, m.start() - 400), m.start()):
                    return True
        return False

    def ratio_rounded(self, c: str) -> bool:
        """Кратность/доля ПДК — округление значения источника допускается только от 3 значащих цифр и только если в
        источнике это тоже доли ПДК («0,4632 ПДК», «0,46 доли ПДК»), а не т/год с теми же первыми цифрами."""
        x = _num_f(c)
        if x is None or _sig_digits(c) < 3:
            return False
        dec = len(c.split(".")[1]) if "." in c else 0
        tol = 0.5 * 10 ** (-dec) + 1e-12
        for _f, _p, t in self.frags:
            s = _gmask(t)
            for m in _GNUM_C.finditer(s):
                v = _num_f(_gcanon(m.group(0)))
                if v is not None and abs(v - x) <= tol and \
                        re.match(r"\s*(?:дол\w*\s+|в\s+долях\s+)?ПДК", s[m.end():m.end() + 24], re.I):
                    return True
        return False

    def occ_texts(self, c: str) -> list[tuple[str, int | None, str]]:
        """Тексты, где значение стоит дословно: страница корпуса (с соседними — ради шапки таблицы) или фрагмент."""
        if c not in self._occ:
            rx, out, seen = _exact_rx(c), [], set()
            for f, p, t in self.frags:
                if not rx.search(t) or (f, p) in seen:
                    continue
                seen.add((f, p))
                big = self.near_text(f, p) if p is not None else ""
                out.append((f, p, big if rx.search(big) else t))
            self._occ[c] = out
        return self._occ[c]

    def role(self, c: str, col: str | None, row_label: str) -> str:
        """G3: единица и роль значения в источнике против столбца таблицы ИИ."""
        g = _FAM_GROUP.get(col or "")
        rx = _exact_rx(c)
        same, other, n_occ, first_total, all_total = False, None, 0, None, True
        for f, p, s in self.occ_texts(c):
            for m in rx.finditer(s):
                n_occ += 1
                lab = _src_row_label(s, m.start())
                if _TOTAL_RX.search(lab):
                    first_total = first_total or (lab, f, self.page_at(f, p, s, m.start()))
                else:
                    all_total = False
                if g and g != "ratio":
                    fam = _src_unit(s, m.start(), m.end())
                    gg = _FAM_GROUP.get(fam or "")
                    if gg == g:
                        same = True
                    elif gg and other is None:
                        other = (fam, f, self.page_at(f, p, s, m.start()))
        if g and g != "ratio" and not same and other:
            fam, f, p = other
            return (f"в источнике это {_FAM_LABEL.get(fam, fam)}, а не {_FAM_LABEL.get(col, col)} "
                    f"({self.label(f)}{_pg(p)})")
        if n_occ and all_total and first_total and row_label and not _TOTAL_RX.search(row_label):
            lab, f, p = first_total
            return f"в источнике это итоговая строка «{_clip(lab, 40)}» ({self.label(f)}{_pg(p)})"
        return ""


def _value_checks(raw: str, c: str, fam: str | None, refs: list[tuple[str, list[int]]], pk: str | None,
                  col: str | None, row_label: str, src: _Src, *, derived: bool, table: bool) -> str:
    """Пометка значения (без «◈») или «» — значение подтверждено. Порядок: G4 (расчёт ИИ) → G1 (страница ссылки) →
    G2 (свой ПК) → G3 (единица и роль)."""
    if derived:
        if not re.search(r"[1-9]", raw):              # «0,00»: дословно есть где угодно — нужна роль доли ПДК
            return "" if src.zero_ratio_ok(raw) else "вычислено ИИ — в источниках нет"
        return "" if src.verbatim(raw) or src.ratio_rounded(c) else "вычислено ИИ — в источниках нет"

    def at(f: str, p: int | None) -> str:            # «том 6.2, стр. 79» — лист, где значение стоит дословно
        return f"{src.label(f)}{_pg(src.exact_page(f, p, c))}"
    known: list[tuple[str, int]] = []
    for f0, pgs in refs or []:
        f = src.resolve(f0)
        if f:
            known += [(f, p) for p in pgs if src.near_ctx(f, p) is not None]
    known = list(dict.fromkeys(known))
    conf: list[tuple[str, int]] = []
    if known:
        conf = [(f, p) for f, p in known if src.confirms(f, p, c, fam, table, col)]
        if not conf and not table:
            # число на странице есть, но без единицы («24 трехстворчатых» при «24 шт.» у ИИ) — «нет на странице» было бы
            # неправдой; без пометки G1 (сторож чисел судит его по контексту, как раньше)
            conf = [(f, p) for f, p in known if c in src.near_ctx(f, p).nums]  # type: ignore[union-attr]
        if not conf:
            cited = {src.pk(f) for f, _ in known}
            want = pk or (next(iter(cited)) if len(cited) == 1 else None)
            where = [w for w in src.where(c, fam, table, col) if w not in known]
            other = [(f, p) for f, p in where if src.pk(f) and want and src.pk(f) != want]
            if other and not any(src.pk(f) in (None, want) for f, _ in where):
                f, p = other[0]
                return f"значение ПК {src.pk(f)} ({at(f, p)})"
            if where:
                f, p = where[0]
                return f"нет на указанной странице — есть: {at(f, p)}"
            if table and _sig_digits(c) >= 3:    # короткое «4,4» совпадает с «4,40 м3» соседней строки случайно
                for f, p in known:            # число на странице есть, но т/год вместо мг/м³ (Т8, Н8)
                    why = src.other_unit(f, p, c, col)
                    if why:
                        return why
            # по распознанному тексту базы: число в формуле-картинке PDF сторож не видит (ревью Т8fix: 85 дБА в 8.2)
            return "нет на указанной странице (по тексту базы)"
    if src.pk_on:
        if pk and _pk_ok(pk, src.valid):
            if conf:
                pks = {src.pk(f) for f, _ in conf}
                if None not in pks and pk not in pks:
                    f, p = conf[0]
                    return f"значение ПК {src.pk(f)} ({at(f, p)})"
            else:
                hits = src.where(c, fam, table, col)
                pks = {src.pk(f) for f, _ in hits}
                if hits and None not in pks and pk not in pks and not src.corpus_pk_has(c, pk):
                    f, p = hits[0]
                    return f"значение ПК {src.pk(f)} ({at(f, p)})"
        elif not pk and conf:
            # ПК в тексте не назван, а значение есть только в томе одного ПК: «ЛОС 15 / 25 / 30 / 50 л/с» из ПОС ПК 2 и
            # ТКР ПК 1 одним перечнем, окна и 10 469 авт./сут ПК 3 как данные объекта (Т8, Н17). Общее значение —
            # в документе без ПК (ИЭИ, ИГМИ) или в томах разных ПК — не помечается.
            cited = {src.pk(f) for f, _ in known} - {None}
            pks = {src.pk(f) for f, _ in conf}
            if None not in pks and len(pks) == 1:
                f, p = conf[0]
                if len(cited) >= 2:
                    return f"значение только ПК {src.pk(f)} ({at(f, p)}), а ссылки — на тома разных ПК"
                elsewhere = {src.pk(ff) for ff, _ in src.where(c, fam, table, col)}
                # то же число в документе без ПК или у другого ПК в базе — значение объекта (Т8, проверка на прогоне 6:
                # отметки 115,10–159,58 м и трасса 16990 м из ИССО ПК 1 есть и в ИГИ/ИЭИ — не помечаются)
                corp = {src.pk(ff) for ff, _ in _corpus_num_index(src.pages).get(c, ())} if src.pages else set()
                if len(src.valid or ()) >= 2 and elsewhere <= pks and corp <= pks and _sig_digits(c) >= 3:
                    return f"значение только ПК {src.pk(f)} ({at(f, p)}) — в тексте ПК не назван"
    if table and _sig_digits(c) >= 3:
        return src.role(c, col, row_label)
    return ""


def _vs_numbers(seg: str, *, table: bool, col: str | None = None):
    """Числа-значения сегмента: (начало, конец, сырое, канон, единица, расчёт ИИ?). Ссылки, коды, даты, номера масок
    сторожа чисел не трогаются; «305х340 м» — два числа."""
    s = re.sub(r"(?<![\d.,])\d{1,2}\.\d{1,2}\.(?:19|20)?\d{2}(?!\d)", lambda m: " " * len(m.group(0)),
               _norm_chars(seg))                  # дата «23.03.2016г.» (маска дат сторожа чисел её не берёт)
    s = _gmask(s)
    s = re.sub(r"(?<=\d)[хx](?=\s*\d)", "×", s)
    for m in _GNUM_T.finditer(s):
        raw = m.group(0)
        c = _gcanon(raw)
        if re.fullmatch(r"(?:19|20)\d{2}", c) and col != "ratio":
            continue
        if re.match(r"\s?(?:[EЕeе]\s?[-−–+]?\s?\d|[·×xх*]\s*10)", s[m.end():m.end() + 6]) or \
                re.search(r"[EЕeе][-−–+]?\s?$|10\s*\^?\s*\(?$", s[max(0, m.start() - 6):m.start()]):
            continue                                      # «2,3779000E-08», «2,1 × 10⁻⁷» — у сторожа чисел
        um = _GUNIT_RX.match(s[m.end(): m.end() + 16])
        fam = um.lastgroup if um else None
        derived = col == "ratio" or fam == "pdk" or bool(re.match(r"\s*раз(?:а)?\b", s[m.end():m.end() + 8])) or (
            not table and fam is None and
            bool(re.search(r"(?:кратност\w*|превышени\w*)[^.;\d]{0,40}$", s[max(0, m.start() - 60):m.start()], re.I)))
        # расчётная величина сверяется любая, и «0,00» тоже: нулевую кратность ИИ мог вычислить сам (ревью Т8fix)
        if not derived and (_sig_digits(raw) < 2 or (not table and not fam and not _specific(c))):
            continue
        yield m.start(), m.end(), raw, c, fam, derived


def _vs_row(line: str, header: list[str], cap_refs: list, scope: str | None, src: _Src) -> str:
    cells = line.split("|")
    col_pk = _header_pks(header)
    col_fam = {ci: _col_family(h) for ci, h in enumerate(header)}
    refs = _line_refs(line) or cap_refs
    row_pk, label = None, ""
    for c in cells:
        cs = _REF_RX.sub(" ", c).strip()
        mm = re.fullmatch(r"(?:ПК|пусков\w*\s+комплекс\w*)\s*(?:№\s*)?(\d)", cs, re.I)
        if mm and _pk_ok(mm.group(1), src.valid):
            row_pk = row_pk or mm.group(1)
        elif not label and len(re.findall(r"[А-Яа-яЁё]", cs)) >= 3:
            label = cs
    if row_pk is None:
        first = next((_REF_RX.sub(" ", c).strip() for c in cells if c.strip()), "")
        mm = re.match(r"(?:ПК|пусков\w*\s+комплекс\w*)\s*(?:№\s*)?(\d)(?!\d|[.,]\d)", first, re.I)
        if mm and _pk_ok(mm.group(1), src.valid):
            row_pk = mm.group(1)
    for ci, cell in enumerate(cells):
        if not cell.strip() or "◈" in cell:
            continue
        if ci < len(header) and _NUMCOL_SKIP_RX.search(header[ci] or ""):
            continue
        pk = col_pk.get(ci) or row_pk or scope
        col = col_fam.get(ci)
        nums = list(_vs_numbers(cell, table=True, col=col))
        msgs = []
        for _a, _b, raw, c, fam, derived in nums:
            msg = _value_checks(raw, c, fam or (col if col != "ratio" else None), refs, pk, col, label, src,
                                derived=derived, table=True)
            if msg:
                msgs.append(msg if len(nums) == 1 else f"{raw.strip()} — {msg}")
        if msgs:
            cells[ci] = f" {cell.strip()} ◈ {'; '.join(dict.fromkeys(msgs))} "
    return "|".join(cells)


def _vs_sentence(sent: str, scope: str | None, para_refs: list, src: _Src) -> str:
    core = _norm_chars(sent.split("◈")[0])
    groups = [(m.start(), m.end(), _parse_refs(m.group(1))) for m in _REF_RX.finditer(core)]
    groups = [g for g in groups if g[2]]
    msgs = []
    for a, b, raw, c, fam, derived in _vs_numbers(core, table=False):
        after = next((r for x, _y, r in groups if x >= b), None)
        before = next((r for _x, y, r in reversed(groups) if y <= a), None)
        refs = after or before or para_refs
        pk = _pk_near(core, a, b, src.valid) or scope
        msg = _value_checks(raw, c, fam, refs, pk, None, "", src, derived=derived, table=False)
        if msg:
            um = _GUNIT_RX.match(_norm_chars(core)[b:b + 16])
            msgs.append(f"{raw.strip()}{' ' + um.group(0).strip() if um else ''} — {msg}")
    if msgs:
        sent = sent.rstrip() + " ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(msgs)) + "."
    return sent


def mark_value_sources(text: str, context: str, *, pages: dict | None = None,
                       valid_pks: set[str] | None = None) -> str:
    """СВЕРКА ЗНАЧЕНИЙ С ИСТОЧНИКАМИ (Т8, Б-Т8-4): G1 страница ссылки, G2 свой пусковой комплекс, G3 единица и роль в
    таблице, G4 расчёт ИИ (кратности, доли ПДК). Пометка у ячейки таблицы — «◈ …» в ячейке; у предложения — «◈ ПРОВЕРИТЬ:
    число — что не так». pages — страницы корпуса (_corpus_pages); без них сверка идёт по фрагментам контекста.
    valid_pks — пусковые комплексы объекта (пустое множество — объект без ПК, сверка ПК выключена)."""
    if not text or not ((context or "").strip() or pages):
        return text
    src = _Src(context, pages, valid_pks)
    if not src.frags and not src.pages:
        return text
    lines = text.split("\n")
    out = list(lines)
    scopes = _line_scopes(lines, src.valid)
    i = 0
    while i < len(lines):
        line = lines[i]
        scope = scopes[i]
        if line.count("|") >= 2:
            j = i
            while j < len(lines) and lines[j].count("|") >= 2:
                j += 1
            nxt = next((x for x in lines[j:] if x.strip()), "")
            prv = next((x for x in reversed(lines[:i]) if x.strip()), "")
            cap = _line_refs(nxt) if _ref_only(nxt) else (
                _line_refs(prv) if (_ref_only(prv) or prv.rstrip().endswith(":")
                                    or re.match(r"^\s*#*\s*Таблица", prv)) else [])
            header = lines[i].split("|")
            for k in range(i + 1, j):
                if not _is_sep_row(lines[k]):
                    out[k] = _vs_row(lines[k], header, cap, scope, src)
            i = j
            continue
        st = line.strip()
        if not st or st.startswith("◈") or _ref_only(st):
            i += 1
            continue
        if not _REF_RX.search(line) and _heading_of(line) is not None:
            i += 1
            continue
        para_refs: list = []
        if not _REF_RX.search(line):
            nxt = next((x for x in lines[i + 1:] if x.strip()), "")
            if _ref_only(nxt):
                para_refs = _line_refs(nxt)
        out[i] = " ".join(_vs_sentence(s, scope, para_refs, src) for s in _split_sentences(line))
        i += 1
    return "\n".join(out)


def _hwords(s: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[а-яёa-z]{3,}", _norm_chars(s).lower().replace("ё", "е"))
            if w not in ("для", "при", "или", "его", "как", "что")}


def _strip_own_heading(text: str, n: str, chapter: str) -> str:
    """ИИ часто начинает текст строкой-заголовком подраздела — в docx он уже есть
    (тестировщик №5: заголовок продублирован в 11 подразделах; приёмка Т7: 2.3 с неразрывным
    дефисом и перефразы «Программа экологического контроля (ПЭК) в период…» в 11.1/11.2)."""
    lines = text.splitlines()
    b = _norm_chars(chapter).lower().replace("ё", "е")
    bw = _hwords(chapter)
    while lines:
        first = _norm_chars(re.sub(r"[#*_`]", "", lines[0])).strip()
        bare = re.sub(r"^(?:подраздел\s*)?\d+(?:\.\d+)*\.?\s*", "", first, flags=re.I).strip(" .:")
        a = bare.lower().replace("ё", "е")
        same = bool(a) and (a == b or a.startswith(b[:40]) or b.startswith(a[:40])) and len(a) >= min(12, len(b))
        if not same and len(a) >= 5 and b.startswith(a) and not b[len(a):len(a) + 1].isalnum():
            same = True                       # «Введение» при заголовке «Введение (основание, цель, …)»
        if not same and first and len(first) <= 160 and not first.endswith((".", ";", ",")) and "[" not in first:
            aw = _hwords(bare)
            inter = len(aw & bw)
            same = bool(aw) and bool(bw) and inter >= 2 and (inter / len(bw) >= 0.6 or inter / len(aw) >= 0.6)
        if first and len(first) < 200 and same:
            lines.pop(0)
            while lines and not lines[0].strip():
                lines.pop(0)
        else:
            break
    return "\n".join(lines).strip() or text


def finalize_unit_text(text: str, n: str, chapter: str, *, context: str = "",
                       pk_vals: list[tuple[str, str, str, str]] | None = None,
                       files: set[str] | None = None, meanings: list[dict] | None = None,
                       pages: dict | None = None, valid_pks: set[str] | None = None) -> str:
    """Вся пост-обработка текста подраздела от ИИ (до docx): символы, LaTeX, дубль заголовка, ФИО, служебные
    шаблоны, смешанные алфавиты, расшифровки сокращений, промилле, ссылки на файлы базы, сторожа ПК, периода и
    чисел. context — то, что видел ИИ (фрагменты + показатели): без него сторож чисел не работает. pages — страницы
    корпуса базы (_corpus_pages), valid_pks — пусковые комплексы объекта: для сверки значения со страницей ссылки и
    со своим ПК (Т8, Б-Т8-4; без pages сверка идёт по фрагментам контекста)."""
    # узкий пробел внутри дробной части («3,827 05 км» = 3,82705 км) — склеиваем до замены пробелов
    t = re.sub(r"(?<=[.,]\d{3})[   ](?=\d{1,3}(?!\d))", "", text or "")
    t = _norm_chars(t)
    t = _delatex(t)
    t = _strip_own_heading(t.strip(), str(n), chapter)
    t = _FIO_RX.sub("", t)
    t = _clean_service(t)
    t = _fix_mixed_script(t)
    t = _mark_vague_refs(t)
    t = _fix_abbr(t)
    t = _fix_permille(t, context)
    t = _fix_refs(t, files)
    # сверка значений со страницей ссылки, своим ПК, единицей столбца и расчёт ИИ (Т8) — первой: её пометка точнее
    # «не найдено»; сторож чисел — ДО сторожей ПК и периода: их пометки цитируют том, числа цитат — не текст ИИ (ревью)
    if (context or "").strip():
        t = mark_value_sources(t, context, pages=pages, valid_pks=valid_pks)
        t = mark_unsupported_numbers(t, context)
    t = mark_pk_only_values(t, pk_vals or [])
    t = mark_period_mismatch(t, meanings, chapter)
    return t


def _clean_need(need: str) -> str:
    return _tidy(_fix_abbr(_fix_mixed_script(_clean_service(_delatex(_norm_chars(need or "")))), notes=False))


def _substantial(text: str) -> bool:
    """Частичный текст засчитывается, если кроме строк «◈ ВНЕСТИ» есть хоть одно содержательное предложение
    со ссылкой на источник (≥ 60 букв) или связный текст (≥ 200 букв): «A = 160 [ИЭИ, стр. 38]» лучше пустого."""
    body = "\n".join(l for l in (text or "").splitlines() if "◈" not in l)
    letters = len(re.findall(r"[А-Яа-яЁё]", _REF_STRIP_RX.sub(" ", body)))
    return letters >= 200 or (letters >= 60 and bool(_REF_STRIP_RX.search(body)))


# ───────────── обрыв ответа ИИ (Т8, Н8: таблица 5.4.2 кончалась строкой «| ПК 3 | У |» при max_tokens = 3 500) ─────────────
_GEN_TOKENS = 3500               # длина ответа ИИ на подраздел (как было)
_GEN_TOKENS_RETRY = 6000         # повтор оборванного ответа — с запасом (свежие бесплатные модели дают 8k+ на ответ)
_TRUNC_MARK = "◈ ОБРЫВ: ответ ИИ оборван — подраздел не закончен"
# возможный обрыв (конец без точки): ответ, оборванный по длине, при max_tokens 6000 вместо 3500 выходит заметно длиннее
# (до 1,7 раза), а законченный ответ от вызова к вызову меняется по длине на 10–25 % — граница 1,3 раза (+300 знаков)
_TRUNC_LONGER = 1.3
_USER_CONT = (
    "Твой ответ оборвался — не хватило длины ответа. Продолжи подраздел с места обрыва: начни с последней, "
    "оборванной строки «{line}» — повтори её ЦЕЛИКОМ и допиши подраздел до конца. Не повторяй уже написанное выше, "
    "не пиши строку «СТАТУС» и вступлений; правила те же (только факты фрагментов, ссылки [файл, место])."
)


def _md_cells(line: str) -> list[str]:
    return line.strip().strip("|").split("|")


def detect_truncation(text: str, *, weak: bool = False) -> str:
    """ОБРЫВ ОТВЕТА ИИ: признак (строка) или «» — ответ закончен.
    ЯВНЫЙ обрыв (всегда): последняя строка таблицы короче шапки, не закрыта «|», кончается двумя и более пустыми
    ячейками или заполнена меньше чем наполовину («| ПК 3 | У |  |  |  |» при пяти столбцах), таблица из одной
    шапки; текст кончается заголовком, двоеточием, запятой или тире; незакрытые скобка или кавычка в последнем абзаце.
    ВОЗМОЖНЫЙ обрыв (только при weak=True): последнее предложение или пункт перечня без знака препинания, одна пустая
    последняя ячейка. Так кончаются и законченные ответы («Доля составляет 15 %», «Температура 13,8 °С», пустое
    «Примечание» — ревью Т8fix), поэтому run_section_gen проверяет его одним повтором с бо́льшим запасом длины и
    пометку «◈ ОБРЫВ» за него не ставит (ask_full). Хвостовые строки ИИ «◈ ВНЕСТИ: …» — законный конец ответа и не
    судятся."""
    lines = [ln.rstrip() for ln in (text or "").strip().splitlines()]
    while lines and (not lines[-1].strip() or lines[-1].lstrip().startswith("◈")):
        lines.pop()
    if not lines:
        return ""
    last = lines[-1].strip()
    if last.count("|") >= 2 or (last.startswith("|") and len(lines) > 1 and lines[-2].count("|") >= 2):
        i = len(lines) - 1
        while i > 0 and lines[i - 1].count("|") >= 2:
            i -= 1
        block = [b.strip() for b in lines[i:]]
        # «Расчёт по формуле |x| = 5 приведён в томе.» — не таблица: у таблицы строка-разделитель или «|» в начале
        if last.startswith("|") or any(_is_sep_row(b) for b in block):
            rows = [b for b in block[1:] if not _is_sep_row(b)]
            if not rows:
                return "таблица оборвана на шапке"
            hc, rc = _md_cells(block[0]), _md_cells(last)
            q = _clip(last, 60).replace("|", "¦")        # «|» в пометке сделал бы её строкой таблицы
            if len(rc) < len(hc):
                return f"последняя строка таблицы короче шапки: «{q}»"
            if block[0].endswith("|") and not last.endswith("|"):
                return f"последняя строка таблицы не закрыта: «{q}»"
            empty_tail, filled = 0, sum(1 for c in rc if c.strip())
            for c in reversed(rc):
                if c.strip():
                    break
                empty_tail += 1
            if filled and hc[-1].strip() and (empty_tail >= 2 or (empty_tail and filled * 2 < len(hc))):
                return f"последняя строка таблицы кончается пустыми ячейками: «{q}»"
            if weak and filled and empty_tail == 1 and hc[-1].strip():
                return f"последняя ячейка таблицы пустая (возможно, обрыв): «{q}»"
            return ""
    if last.startswith("#") or (last.startswith("|") and last.count("|") < 2):
        return f"ответ кончается заголовком или началом таблицы: «{_clip(last, 60).replace('|', '¦')}»"
    # последний абзац: незакрытые скобки и кавычки (ссылки «[…]» уже закрыты — их не считаем)
    para = _REF_STRIP_RX.sub(" ", last)
    if para.count("(") > para.count(")") or para.count("«") > para.count("»") or last.count("[") > last.count("]"):
        return f"незакрытая скобка или кавычка: «{_clip(last, 60)}»"
    if re.search(r"[.!?…»)\]\"”']\s*$", last):
        return ""
    if re.search(r"[:,—–\-]\s*$", last):
        return f"ответ кончается на «{last[-1]}»: «{_clip(last[-60:], 60)}»"
    if not weak or last.endswith(";"):
        return ""
    item = re.compile(r"^(?:[—–\-•*]|\d{1,2}[.)])\s+")
    if item.match(last):
        prev = []
        for ln in reversed(lines[:-1]):
            if not ln.strip():
                continue
            if not item.match(ln.strip()):
                break
            prev.append(ln.strip())
        # перечень без точек (стиль ИИ): последний пункт без знака — не обрыв; ";" — законный конец пункта
        if not prev or all(not re.search(r"[.;:!?]\s*$", p) for p in prev):
            return ""
        return f"последний пункт перечня без знака препинания (возможно, обрыв): «{_clip(last[-60:], 60)}»"
    return f"последнее предложение без знака препинания (возможно, обрыв): «{_clip(last[-60:], 60)}»"


def _glue_continuation(head_raw: str, cont_raw: str) -> str:
    """Склейка ответа и его продолжения: строка «СТАТУС» продолжения снимается, повтор хвоста ответа в начале
    продолжения (шапка таблицы, предыдущие строки) не дублируется."""
    ok, _need, cont = _parse_status(cont_raw or "")
    cont = cont if ok else (cont_raw or "")
    head_lines = (head_raw or "").rstrip().splitlines()
    cl = cont.strip("\n").splitlines()
    tail = {ln.strip() for ln in head_lines[-12:] if ln.strip()}
    while cl and (not cl[0].strip() or cl[0].strip() in tail):
        cl.pop(0)
    return "\n".join(head_lines + cl)


def _partial_path(project: str) -> Path:
    return _stop_path(project).parent / "section_gen_partial.json"


def context_path(project: str) -> Path:
    return _stop_path(project).parent / "section_gen_context.json"


def _save_context(project: str, results: list[dict], indicators: str, indicators_t: str) -> None:
    """Что видел ИИ в каждом подразделе (фрагменты того захода, чей текст вошёл в документ, и показатели) —
    для контрольной проверки сторожа чисел на настоящем контексте (ревью: прогон 5 сохранил только «Источники»[:12],
    второй заход восстановить было нельзя)."""
    try:
        units = {str(r.get("n")): {"mode": r.get("ctx_mode", ""), "placeholder": bool(r.get("placeholder")),
                                   "fragments": r.get("ctx_fragments", "")} for r in results}
        p = context_path(project)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"saved": datetime.now().isoformat(timespec="seconds"), "indicators": indicators,
                                   "indicators_target": indicators_t, "units": units},
                                  ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
    except Exception:  # noqa: BLE001 — вспомогательный файл
        pass


# ревизия пост-обработки: кэш прерванного запуска с другой обработкой текста (сторожа, форма) не переиспользуется
_GEN_REV = "0.56.0-r4"           # r3 — Т8: сверка значений со страницей/ПК/единицей, обрыв ответа, окно таблиц;
# r4 — ревью Т8fix: подпись строки источника без отката регэкспа, «возможный» обрыв без пометки


def _partial_sig(target: str, indicators: str, units: list[dict]) -> str:
    import hashlib
    from .. import __version__
    raw = "|".join([__version__, _GEN_REV, target, indicators, _SYS, _USER, _USER_PARTIAL]
                   + [f"{u['n']}:{u['title']}" for u in units])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _load_partial(project: str, sig: str) -> dict[str, dict]:
    try:
        d = json.loads(_partial_path(project).read_text(encoding="utf-8"))
        return dict(d.get("units") or {}) if d.get("sig") == sig else {}
    except Exception:  # noqa: BLE001 — нет файла/битый — начинаем заново
        return {}


def _save_partial(project: str, sig: str, units: dict[str, dict]) -> None:
    try:
        p = _partial_path(project)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"sig": sig, "units": units}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:  # noqa: BLE001 — кэш вторичен
        pass


def run_section_gen(project: str, target: str = "OOS", *, cfg=None,
                    object_type: str | None = None,
                    retrieve: Callable[[str], list[dict]] | None = None,
                    chat: Callable[..., str] | None = None) -> Path:
    from ..config import load_config
    from ..ingest.sections import target_name
    cfg = cfg or load_config()
    if object_type is None:
        try:
            from ..index.indexer import read_state as _rs
            object_type = _rs(project).get("object_type") or "площадной"
        except Exception:  # noqa: BLE001
            object_type = "площадной"
    if chat is None:
        from ..core.ai_providers import chat as _chat
        chat = _chat
    own_retr = retrieve is None
    if retrieve is None:
        retrieve = default_retriever(cfg, project, object_type, target)
    units = form_units(target)
    tname = target_name(target)
    if hasattr(retrieve, "corpus"):
        try:                                   # смысл показателей — из корпуса открытого поиска
            _corpus_pages(project, retrieve.corpus())  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    try:
        records = indicator_records(project, target)
    except Exception:  # noqa: BLE001
        records = []
    indicators = _indicators_text(project, target=target, records=records)
    indicators_t = _indicators_text(project, for_target=True, target=target, records=records)
    appendix = indicators_appendix(project, target=target, records=records)
    meanings = _own_meanings(project, records)
    files = _base_files(project)
    fs = _Files(files) if files else None
    per = int(cfg.get("gen.fragment_chars", 1500) or 1500)
    lim = int(cfg.get("gen.fragments_chars", _FRAGS_LIMIT) or _FRAGS_LIMIT)
    per_tab = int(cfg.get("gen.table_fragment_chars", _TABLE_FRAGMENT) or _TABLE_FRAGMENT)
    total = len(units)
    results: list[dict] = []
    stop = _stop_path(project)
    if stop.exists():
        stop.unlink()
    # ПРОДОЛЖЕНИЕ ПОСЛЕ ОБРЫВА (18.09: процесс умер на 21-м подразделе из 31 —
    # полчаса работы пропали): готовые подразделы пишутся в section_gen_partial.json
    # и при повторном запуске с теми же показателями берутся оттуда
    sig = _partial_sig(target, indicators, units)
    cached = _load_partial(project, sig)
    pk_vals = pk_only_values(project)
    # сверка значений со страницами базы (Т8, Б-Т8-4): корпус поиска и пусковые комплексы объекта
    try:
        pages = _corpus_pages(project)
    except Exception:  # noqa: BLE001
        pages = {}
    valid = _valid_pks(project, target)

    def ask(msgs: list[dict], max_tokens: int = _GEN_TOKENS) -> str:
        return chat(cfg, msgs, module="module4", max_tokens=max_tokens) or ""

    def ask_full(msgs: list[dict], n: str) -> tuple[str, str]:
        """Ответ ИИ и признак обрыва («» — закончен). ОБРЫВ (Т8, Н8: 5.4.2 кончалась «| ПК 3 | У |»): повтор с
        большим max_tokens, затем «продолжи с оборванной строки» со склейкой; не помогло — признак уходит в пометку
        «◈ ОБРЫВ» и журнал. Сбой связи на повторе не роняет подраздел — остаётся первый ответ с пометкой.
        ВОЗМОЖНЫЙ обрыв (последнее предложение без точки, одна пустая ячейка — ревью Т8fix: так кончаются и
        законченные ответы) проверяется одним повтором с большим max_tokens: повтор снова кончается так же и не
        заметно длиннее первого ответа — ответ закончен (2 обращения, без пометки); заметно длиннее — первый ответ
        был оборван, дальше как при явном обрыве."""
        raw = ask(msgs)
        ok_, _n, body = _parse_status(raw)
        if not ok_ or not body.strip():
            return raw, ""
        why = detect_truncation(body)
        maybe = "" if why else detect_truncation(body, weak=True)
        if not why and not maybe:
            return raw, ""
        print(f"[gen] подраздел {n}: ответ ИИ {'оборван' if why else 'возможно, оборван'} ({why or maybe}) — "
              f"повтор с max_tokens={_GEN_TOKENS_RETRY}", flush=True)
        try:
            raw2 = ask(msgs, _GEN_TOKENS_RETRY)
            ok2, _n2, body2 = _parse_status(raw2)
            if ok2 and body2.strip():
                why2 = detect_truncation(body2)
                maybe2 = "" if why2 else detect_truncation(body2, weak=True)
                if not why2 and (not maybe2 or len(body2) <= _TRUNC_LONGER * len(body) + 300):
                    if maybe2:              # с запасом длины ИИ кончил там же — так он и пишет, это не обрыв
                        print(f"[gen] подраздел {n}: конец без знака препинания и при max_tokens="
                              f"{_GEN_TOKENS_RETRY} — ответ закончен", flush=True)
                    return raw2, ""
                if len(body2) > len(body):
                    raw, body, why = raw2, body2, why2 or maybe2
            if not why:                       # возможный обрыв, а повтор длиннее не стал (или не удался) — закончен
                return raw, ""
            lines = raw.rstrip().splitlines()
            while len(lines) > 1 and (not lines[-1].strip() or lines[-1].lstrip().startswith("◈")):
                lines.pop()                   # хвостовые «◈ ВНЕСТИ» ИИ допишет заново после оборванной строки
            broken = lines.pop() if len(lines) > 1 else ""
            if broken.strip():
                head = "\n".join(lines)
                cont = ask(msgs + [{"role": "assistant", "content": head},
                                   {"role": "user", "content": _USER_CONT.format(line=_clip(broken.strip(), 300))}],
                           _GEN_TOKENS_RETRY)
                glued = _glue_continuation(head, cont)
                ok3, _n3, body3 = _parse_status(glued)
                if ok3 and body3.strip() and len(body3) >= len(_parse_status(head)[2]):
                    why3 = detect_truncation(body3)   # после продолжения судим только явный обрыв
                    raw, why = glued, why3
                    if not why3:
                        return raw, ""
        except Exception as e:  # noqa: BLE001 — повтор не удался: остаётся ответ с пометкой
            print(f"[gen] подраздел {n}: повтор оборванного ответа не удался ({str(e)[:160]})", flush=True)
            if not why:                       # был только возможный обрыв — первый ответ без пометки
                return raw, ""
        print(f"[gen] подраздел {n}: ответ ИИ оборван и после повтора ({why})", flush=True)
        return raw, why
    try:
        for k, u in enumerate(units, start=1):
            n, chapter = u["n"], u["title"]
            needs = _needs_for(u, object_type)
            u = dict(u, _needs=needs)
            if str(n) in cached:
                results.append(cached[str(n)])
                _progress(project, total, k, f"Подраздел {n} ({k}/{total}) — взят из прерванного запуска.")
                continue
            if stop.exists():
                _progress(project, total, k - 1, f"⏹ Остановлено на подразделе {n}.",
                          status="paused")
                break
            _progress(project, total, k - 1,
                      f"Подраздел {n} ({k}/{total}): поиск данных — «{chapter[:60]}»")
            query = f"{chapter}. {needs[:120]}"
            hits = retrieve(query)
            off = [h for h in hits if _off_topic(str(n), h)]
            if off:                                # Т8, Н18: ОРС («ценообразующие факторы») в 2.1 вместо рельефа
                hits = [h for h in hits if not _off_topic(str(n), h)]
                print(f"[gen] подраздел {n}: отсеяно фрагментов не по теме (ОРС): {len(off)}", flush=True)
            srcs = _sources_of(hits, fs)
            res = {"n": n, "chapter": chapter, "level": u["level"],
                   "chapter_title": u.get("chapter", ""), "chapter_n": u.get("chapter_n", ""),
                   "sources": srcs[:12], "hits": len(hits), "placeholder": False,
                   "needs": needs}
            if not hits:
                # ДАННЫХ НЕТ — ИИ не зовём, подраздел остаётся пустым с перечнем,
                # что добавить (ТЗ 08.09: «где информации не хватает — раздел
                # оставлять пустым и писать, что нужно добавить»)
                res.update(text=placeholder_text(u, hits=0), placeholder=True)
                results.append(res)
                cached[str(n)] = res
                _save_partial(project, sig, cached)
                _progress(project, total, k, f"Подраздел {n}: данных нет — оставлен пустым.")
                continue
            _progress(project, total, k - 1,
                      f"Подраздел {n} ({k}/{total}): ИИ пишет — «{chapter[:60]}»")
            sys_msg = {"role": "system", "content": _SYS.format(target=tname)}
            frag1 = _fragments_text(hits, lim, per, per_tab)
            user1 = _USER.format(target=tname, n=n, chapter=chapter, needs=needs,
                                 indicators=indicators, fragments=frag1)
            ai_failed = False
            trunc = ""
            try:
                raw, trunc = ask_full([sys_msg, {"role": "user", "content": user1}], str(n))
            except Exception as e:  # noqa: BLE001
                ai_failed = True
                raw = (f"СТАТУС: НЕДОСТАТОЧНО — нужно: повторить генерацию, ИИ недоступен "
                       f"({str(e)[:160]})")
            ok, need, text = _parse_status(raw)
            ctx = frag1 + "\n" + indicators
            frag_used, mode = frag1, "main"
            hits2: list[dict] = []
            tsrcs: list[str] = []
            pass2_error = retry_error = ""
            if (not ok or not text.strip()) and not ai_failed and hasattr(retrieve, "target"):
                # ВТОРОЙ ЗАХОД ПО СУЩЕСТВУЮЩИМ ТОМАМ РАЗДЕЛА (приёмка, рек. 13: расчётные главы
                # 5.x, 8.x, 9.x, 10.x оставались пустыми — расчёты лежат только в томах ООС);
                # показатели из томов раздела — только здесь и со смыслом из источника
                hits2 = retrieve.target(query) or []  # type: ignore[attr-defined]
                if hits2:
                    tsrcs = _sources_of(hits2, fs)
                    _progress(project, total, k - 1, f"Подраздел {n} ({k}/{total}): второй заход — по томам раздела")
                    frag2 = _fragments_text(hits2 + hits[:4], lim, per, per_tab)
                    user2 = _USER.format(target=tname, n=n, chapter=chapter, needs=needs,
                                         indicators=indicators_t, fragments=frag2)
                    try:
                        raw2, trunc2 = ask_full([sys_msg, {"role": "user", "content": user2}], str(n))
                        ok2, need2, text2 = _parse_status(raw2)
                        if ok2 and text2.strip():
                            ok, need, text, mode, trunc = True, need2, text2, "target", trunc2
                            ctx, frag_used = frag2 + "\n" + indicators_t, frag2
                    except Exception as e:  # noqa: BLE001 — сбой связи: подраздел не запоминаем (ревью)
                        pass2_error = str(e)[:160] or type(e).__name__
            if (not ok or not text.strip()) and not ai_failed:
                # ПОВТОРНЫЙ ЗАПРОС: «напиши то, что подтверждено фрагментами, недостающее — ◈ ВНЕСТИ»
                _progress(project, total, k - 1,
                          f"Подраздел {n} ({k}/{total}): повторный запрос — частичный текст по найденным фрагментам")
                if hits2:
                    frag3, ind3 = _fragments_text(hits[:6] + hits2, lim, per, per_tab), indicators_t
                else:
                    frag3, ind3 = frag1, indicators
                user3 = _USER.format(target=tname, n=n, chapter=chapter, needs=needs, indicators=ind3,
                                     fragments=frag3) + _USER_PARTIAL.format(need=_tidy(need) or "не указано")
                try:
                    raw3, trunc3 = ask_full([sys_msg, {"role": "user", "content": user3}], str(n))
                    ok3, need3, text3 = _parse_status(raw3)
                    res["retried"] = True
                    if ok3 and text3.strip() and _substantial(text3):   # «НЕДОСТАТОЧНО» + рассуждения — не текст
                        ok, text, mode, trunc = True, text3, "partial", trunc3
                        ctx, frag_used = frag3 + "\n" + ind3, frag3
                    elif need3 and not need:
                        need = need3
                except Exception as e:  # noqa: BLE001 — сбой связи (ECONNRESET): не «ИИ не дал текста», а «не выполнен»
                    retry_error = str(e)[:160] or type(e).__name__
            net_failed = ai_failed or bool(pass2_error or retry_error)
            res["ctx_fragments"], res["ctx_mode"] = frag_used, mode
            if not ok or not text.strip():
                need_c = _clean_need(need)
                res.update(text=placeholder_text(u, need_c, hits=len(hits), sources=srcs, target_sources=tsrcs,
                                                 retried=bool(res.get("retried")), retry_error=retry_error,
                                                 pass2_error=pass2_error),
                           placeholder=True, ai_need=need_c, target_sources=tsrcs[:12])
            else:
                text = finalize_unit_text(text, str(n), chapter, context=ctx, pk_vals=pk_vals, files=files,
                                          meanings=meanings, pages=pages, valid_pks=valid)
                if trunc:                     # Т8, G5: оборванный и после повтора ответ — пометка и журнал
                    res["truncated"] = trunc
                    text = text.rstrip() + f"\n{_TRUNC_MARK} (признак: {trunc})."
                    _progress(project, total, k - 1, f"Подраздел {n}: ◈ ответ ИИ оборван — {trunc}")
                if mode == "target":
                    res["from_target"] = True
                    text = ("◈ ПРОВЕРИТЬ: подраздел сформирован по СУЩЕСТВУЮЩЕМУ тому раздела (данных в других "
                            "разделах проекта не хватило) — сверьте расчёты и показатели с актуальными решениями.\n"
                            + text)
                elif mode == "partial":
                    res["partial"] = True
                    text = ("◈ ПРОВЕРИТЬ: подраздел сформирован ЧАСТИЧНО — только то, что подтверждено найденными "
                            "фрагментами" + (" (в том числе существующего тома раздела)" if hits2 else "")
                            + "; недостающее помечено «◈ ВНЕСТИ».\n" + text)
                if mode != "main" and tsrcs:
                    res["sources"] = list(dict.fromkeys(srcs + tsrcs))[:20]
                res.update(text=text)
            results.append(res)
            if not net_failed:                # отказ/сбой ИИ (в т. ч. во 2-м заходе и повторе) не запоминаем —
                cached[str(n)] = res          # подраздел сформируется заново при перезапуске (ревью)
                _save_partial(project, sig, cached)
            _progress(project, total, k, f"Подраздел {n} ({k}/{total}) готов"
                      + (" (пустой — данных не хватает)." if res["placeholder"] else "."))
    finally:
        if own_retr:
            try:
                retrieve.close()  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass
    out = _write_docx(project, target, tname, results, indicators, appendix=appendix)
    _save_context(project, results, indicators, indicators_t)
    done_all = len(results) == total
    if done_all:
        try:
            _partial_path(project).unlink()
        except OSError:
            pass
    _progress(project, total, len(results),
              (f"Готово: {len(results)} глав → {out.name}" if done_all
               else f"Остановлено: {len(results)}/{total} глав сохранено → {out.name}"),
              status="done" if done_all else "paused", output=str(out))
    return out


# ───────────────────── docx ─────────────────────
def _demd(text: str) -> str:
    """Текст без значков markdown-выделения (строки таблиц «| … |» не трогаем). «\\*» — знак сноски, не
    разметка; парное «*…*» снимается и длиной до 1500 знаков (приёмка Т7: 4 незакрытых «*…*» в 9.2, 11.2)."""
    text = (text or "").replace("\\*", "\x00").replace("\\_", "_").replace("\\#", "#")
    text = re.sub(r"\*\*|__|`", "", text)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"</?(?:sub|sup|b|i|u|em|strong)\s*>", "", text, flags=re.I)
    text = re.sub(r"(?<![*\w])\*(?=\S)([^*\n]{1,1500}?)(?<=\S)\*(?![*\w])", lambda m: m.group(1), text)
    text = re.sub(r";\s*;", ";", text)
    text = re.sub(r"(?<!\.)\.\.(?!\.)", ".", text)
    text = re.sub(r"(?m)^(?P<ind>[ \t]*)[*][ \t]+", lambda m: m.group("ind") + "— ", text)
    text = re.sub(r"(?m)^([ \t]*)\*(?=[А-ЯЁA-Z«(])", r"\1", text)
    return text.replace("\x00", "*")


def _setup_styles(doc) -> None:
    """Стили «Заголовок 1–3» (Heading 1–3) под оформление документа: по ним Word строит оглавление
    (приёмка Т7: все абзацы были Normal)."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor
    for lvl, size in {1: 14, 2: 12, 3: 11}.items():
        try:
            st = doc.styles[f"Heading {lvl}"]
        except KeyError:
            continue
        st.font.name = "Arial"
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.italic = False
        st.font.color.rgb = RGBColor(0x1F, 0x3B, 0x5B)
        rpr = st.element.get_or_add_rPr()
        rf = rpr.find(qn("w:rFonts"))
        if rf is None:
            rf = OxmlElement("w:rFonts")
            rpr.append(rf)
        for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            if rf.get(qn(a)) is not None:
                del rf.attrib[qn(a)]
        for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rf.set(qn(a), "Arial")
        pf = st.paragraph_format
        pf.space_before = Pt(10 if lvl == 1 else 6)
        pf.space_after = Pt(4)
        pf.keep_with_next = True


def _heading(doc, text: str, level: int):
    level = min(max(int(level or 1), 1), 3)
    try:
        return doc.add_paragraph(text, style=f"Heading {level}")
    except KeyError:
        from ..output.common import add_heading
        add_heading(doc, text, level=level)
        return None


def _add_toc(doc) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    p = doc.add_paragraph()
    p.add_run("Содержание").bold = True
    p2 = doc.add_paragraph()
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), 'TOC \\o "1-3" \\h \\z \\u')
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "Оглавление строится по заголовкам: щёлкните здесь правой кнопкой мыши → «Обновить поле» (F9)."
    r.append(t)
    fld.append(r)
    p2._p.append(fld)


def _add_marked(par, line: str) -> None:
    """Абзац с выделением пометок «◈ …» (от знака до конца предложения) жёлтым."""
    from docx.enum.text import WD_COLOR_INDEX
    for i, sent in enumerate(_split_sentences(line)):
        pre = " " if i else ""
        k = sent.find("◈")
        segs = [(pre + sent, False)] if k < 0 else [(pre + sent[:k], False), (sent[k:], True)]
        for txt, hl in segs:
            if not txt:
                continue
            r = par.add_run(txt)
            if hl:
                r.font.highlight_color = WD_COLOR_INDEX.YELLOW


_CELL_MARK_RX = re.compile(r"◈|\((?:только ПК|показатель ПК|в томе \d)")


def _set_cell(cell, text: str) -> None:
    from docx.enum.text import WD_COLOR_INDEX
    cell.text = ""
    par = cell.paragraphs[0]
    m = _CELL_MARK_RX.search(text or "")
    if not m:
        par.add_run(text or "")
        return
    if m.start():
        par.add_run(text[:m.start()])
    r = par.add_run(text[m.start():])
    r.font.highlight_color = WD_COLOR_INDEX.YELLOW


def _md_rows(lines: list[str]) -> list[list[str]]:
    rows = []
    for l in lines:
        if l.count("|") < 2:
            continue
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    return rows


def _add_table(doc, rows: list[list[str]]) -> None:
    ncols = max(len(r) for r in rows)
    tbl = doc.add_table(rows=len(rows), cols=ncols)
    try:
        tbl.style = "Table Grid"
    except Exception:  # noqa: BLE001
        pass
    for i, row in enumerate(rows):
        for j in range(ncols):
            _set_cell(tbl.cell(i, j), row[j] if j < len(row) else "")
    for c in tbl.rows[0].cells:
        for p in c.paragraphs:
            for r in p.runs:
                r.bold = True
    doc.add_paragraph()


def _heading_of(line: str) -> tuple[str, str] | None:
    """Внутренний заголовок ИИ: «### …» или короткая строка без конечной точки → (номер ИИ, текст)."""
    s = line.strip()
    md = re.match(r"^#{1,6}\s*(.+?)\s*#*$", s)
    explicit = bool(md)
    if md:
        s = md.group(1).strip(" *_")
    if not s:
        return None
    m = re.match(r"^(\d+(?:\.\d+)*)[.)]?\s+(\S.*)$", s)
    num, title = (m.group(1), m.group(2).strip()) if m else ("", s)
    if not explicit:
        # строка, оборванная на тире/двоеточии («3. Утилизация/переработка –»), — пункт перечня, не заголовок
        if not 3 <= len(s) <= 110 or re.search(r"[.;:,!?…\-–—]$", s):
            return None
        if any(ch in s for ch in "◈[]|=") or re.match(r"^[—\-–•*(«\"]", s):
            return None
        if not re.match(r"[А-ЯЁA-Z]", title) or len(title.split()) > 14:
            return None
        letters = len(re.findall(r"[А-Яа-яЁёA-Za-z]", title))
        # «Источники: …», «Примечание» — подписи, а не заголовки; «Источники выбросов» — заголовок
        if letters < 0.5 * len(title.replace(" ", "")) or \
                re.match(r"^(?:Источник\w*|Примечани\w*)\s*(?:[:.—–-]|$)", title):
            return None
    return num, title.rstrip(" .:")


def _write_body(doc, text: str, n: str, level: int) -> None:
    """Текст подраздела: таблицы markdown → таблицы Word; внутренние заголовки ИИ → стиль «Заголовок» на
    уровень ниже подраздела с номером n.1, n.2 … по порядку — свой счётчик, номер ИИ отбрасывается (приёмка Т7:
    «1.», «2.» ИИ пересекались с номерами глав формы; ревью: номера ИИ повторялись внутри подраздела, часть
    заголовков была без номера); нумерованные пункты «N.» → «N)»; короткая нумерованная строка, за которой идёт
    следующий пункт, — пункт перечня, а не заголовок."""
    lines = (text or "").splitlines()
    i = 0
    k = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.count("|") >= 2:
            j = i
            while j < len(lines) and lines[j].count("|") >= 2:
                j += 1
            rows = _md_rows(lines[i:j])
            if j - i >= 2 and rows:
                _add_table(doc, rows)
                i = j
                continue
        h = _heading_of(line)
        if h is not None and not line.lstrip().startswith("#") and re.match(r"^\s*\d{1,2}[.)]\s", line):
            nxt = next((x for x in lines[i + 1:] if x.strip()), "")
            if re.match(r"^\s*\d{1,2}[.)]\s", nxt):
                h = None                      # «1. Сбор» + «2. Вывоз» — перечень
        if h is not None:
            k += 1
            _heading(doc, f"{n}.{k}. {h[1]}", level + 1)
            i += 1
            continue
        s = re.sub(r"^\s*#+\s*", "", line).strip()
        s = re.sub(r"^(\d{1,2})\.\s+(?=\S)", r"\1) ", s)
        s = re.sub(r"^[-•]\s+", "— ", s)
        p = doc.add_paragraph()
        _add_marked(p, s)
        i += 1


def _gaps_of(r: dict) -> list[str]:
    """Строки ведомости «◈ ВНЕСТИ»: у таблицы — «таблица: «первая ячейка строки» — ◈ ВНЕСТИ: …», а не сырая
    строка markdown с «|»."""
    out = []
    for line in (r.get("text") or "").splitlines():
        if "◈ ВНЕСТИ" not in line:
            continue
        if line.count("|") >= 2:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            head = next((c for c in cells if c and "◈" not in c), "")
            for c in cells:
                if "◈ ВНЕСТИ" in c:
                    out.append(f"Подраздел {r['n']}, таблица: «{head[:80]}» — {c[c.find('◈'):].strip()[:160]}")
            continue
        out.append(f"Подраздел {r['n']}: {line.strip()[:200]}")
    return out


def _checks_of(r: dict) -> list[str]:
    out = []
    for line in (r.get("text") or "").splitlines():
        if line.count("|") >= 2:
            for c in line.strip().strip("|").split("|"):
                mm = _CELL_MARK_RX.search(c)
                if mm:
                    out.append(f"Подраздел {r['n']}, таблица: «{c[:mm.start()].strip()[:80]}» {c[mm.start():].strip()}")
            continue
        for seg in re.findall(r"◈ (?:ПРОВЕРИТЬ|ОБРЫВ)[^◈]*", line):
            out.append(f"Подраздел {r['n']}: {seg.strip()[:220]}")
    return out


def _write_docx(project: str, target: str, tname: str, results: list[dict],
                indicators: str, *, out_path=None, appendix: list[str] | None = None) -> Path:
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    from docx.shared import Pt, RGBColor
    from ..output.common import add_title, set_default_font
    doc = Document()
    set_default_font(doc)
    _setup_styles(doc)
    add_title(doc, f"{tname} — проект раздела, сформированный ИИ ({project})")
    p = doc.add_paragraph(
        "Текст сформирован системой STR.RAG по данным других разделов проектной "
        "документации и показателям из базы проекта. Каждое утверждение снабжено "
        "ссылкой на источник; места, где данных нет, помечены «◈ ВНЕСТИ», места, требующие сверки "
        "(число не найдено в источниках, показатель одного пускового комплекса, подраздел по существующему "
        "тому), — «◈ ПРОВЕРИТЬ». Документ требует проверки инженером и нормоконтроля.")
    p.runs[0].font.size = Pt(9)
    p.runs[0].font.color.rgb = RGBColor(0x66, 0x66, 0x66)
    _add_toc(doc)
    gaps: list[str] = []
    checks: list[str] = []
    empty: list[dict] = []
    # остатки markdown (**жирный**, `код`) убираем ВЕЗДЕ — в тексте, заглушках, ячейках
    # таблиц и в ведомости «что добавить» (18.09: оставались в заглушках и таблицах)
    results = [dict(r, text=_demd(r.get("text") or ""), ai_need=_demd(r.get("ai_need") or ""))
               for r in results]
    for r in results:
        lvl = int(r.get("level", 1))
        if r.get("chapter_title"):
            _heading(doc, f"{r.get('chapter_n', '')}. {r['chapter_title']}", 1)
        _heading(doc, f"{r['n']}. {r['chapter']}", lvl)
        if r.get("placeholder"):
            # ПУСТОЙ ПОДРАЗДЕЛ: выделенная заглушка с тем, что нужно добавить
            for line in (r["text"] or "").splitlines():
                if not line.strip():
                    continue
                pp = doc.add_paragraph()
                rr = pp.add_run(line.strip())
                rr.font.highlight_color = WD_COLOR_INDEX.YELLOW
                rr.font.color.rgb = RGBColor(0xB0, 0x30, 0x00)
            empty.append(r)
            continue
        _write_body(doc, r["text"] or "", str(r["n"]), lvl)
        gaps += _gaps_of(r)
        checks += _checks_of(r)
        if r.get("sources"):
            ps = doc.add_paragraph("Источники: " + "; ".join(r["sources"]))
            ps.runs[0].font.size = Pt(8)
            ps.runs[0].font.color.rgb = RGBColor(0x55, 0x55, 0x55)
    _heading(doc, "Список литературы", 1)
    pl = doc.add_paragraph()
    rl = pl.add_run("◈ ВНЕСТИ: перечень нормативных документов и источников, "
                    "использованных в разделе (ПП РФ № 87, ФЗ-7, ФЗ-96, ФЗ-89, СанПиН "
                    "1.2.3685-21, СП, методики расчётов).")
    rl.font.highlight_color = WD_COLOR_INDEX.YELLOW
    if target == "OOS":
        _heading(doc, "Приложения (текстовая часть)", 1)
        for i, name in enumerate(OOS_APPENDICES_TEXT, start=1):
            pa = doc.add_paragraph()
            ra = pa.add_run(f"Приложение {i}. {name} — ЗАРЕЗЕРВИРОВАНО: вложить документ.")
            ra.font.highlight_color = WD_COLOR_INDEX.YELLOW
        _heading(doc, "Приложения (графическая часть)", 1)
        for i, name in enumerate(OOS_APPENDICES_GRAPHIC, start=1):
            pa = doc.add_paragraph()
            ra = pa.add_run(f"Приложение {i}. {name} — ЗАРЕЗЕРВИРОВАНО: вложить чертёж.")
            ra.font.highlight_color = WD_COLOR_INDEX.YELLOW
    _heading(doc, "Показатели проекта, использованные при генерации", 1)
    lines = appendix if appendix is not None else _humanize_indicators(indicators)
    for line in lines or ["(показатели не собраны — соберите во вкладке ДАННЫЕ)"]:
        doc.add_paragraph(line)
    if empty:
        _heading(doc, "Ведомость: что добавить, чтобы сформировать пустые подразделы", 1)
        tbl = doc.add_table(rows=1, cols=2)
        try:
            tbl.style = "Table Grid"
        except Exception:  # noqa: BLE001
            pass
        tbl.rows[0].cells[0].text = "Подраздел"
        tbl.rows[0].cells[1].text = "Что добавить в базу проекта"
        for r in empty:
            c = tbl.add_row().cells
            c[0].text = f"{r['n']}. {r['chapter']}"
            c[1].text = _join_need(r.get("ai_need") or "",
                                   ("По форме раздела: " + _tidy(r.get("needs", ""))) if r.get("needs") else "")
    if gaps:
        _heading(doc, "Ведомость недостающих данных внутри текста (◈ ВНЕСТИ)", 1)
        for g in gaps:
            pg = doc.add_paragraph(g)
            pg.runs[0].font.color.rgb = RGBColor(0xB0, 0x30, 0x00)
    if checks:
        _heading(doc, "Ведомость мест для проверки (◈ ПРОВЕРИТЬ)", 1)
        for c in dict.fromkeys(checks):
            pc = doc.add_paragraph(c)
            pc.runs[0].font.color.rgb = RGBColor(0x8A, 0x5A, 0x00)
    if out_path:
        out = Path(out_path)
    else:
        out = project_paths(project)["out"] / f"ГЕНЕРАЦИЯ_{target}_{project}.docx".replace("/", "_")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return out


# ───────────────────── фоновый запуск ─────────────────────
def start_background(project: str, target: str = "OOS",
                     object_type: str | None = None) -> int:
    import subprocess
    if is_running(project):
        return 0
    try:
        from ..index.indexer import is_running as _idx
        if _idx(project):
            raise RuntimeError("идёт индексация — генерация после её завершения")
    except ImportError:
        pass
    st = read_state(project)
    st.update({"status": "starting", "pid": 0, "total": 0, "done": 0,
               "message": "Запуск фонового процесса…", "target": target, "output": ""})
    write_state(project, st)
    lp = log_path(project)
    lp.parent.mkdir(parents=True, exist_ok=True)
    logf = open(lp, "ab")
    logf.write(f"\n===== {datetime.now().isoformat(timespec='seconds')} генерация "
               f"{target}: {project} =====\n".encode("utf-8"))
    logf.flush()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    args = [sys.executable, "-m", "pmoos.pipeline.section_gen",
            "--project", project, "--target", target]
    if object_type:
        args += ["--object-type", object_type]
    kwargs: dict[str, Any] = {"env": env, "cwd": str(APP_ROOT), "stdout": logf, "stderr": logf}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000200 | 0x00000008
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(args, **kwargs)
    except Exception as e:  # noqa: BLE001
        logf.write(f"не удалось запустить: {e}\n".encode("utf-8"))
        logf.close()
        st.update({"status": "error", "message": f"Не удалось запустить фоновый процесс: {e}"})
        write_state(project, st)
        return 0
    logf.close()
    return proc.pid


def _heartbeat(project: str) -> None:
    import threading

    def beat() -> None:
        while True:
            time.sleep(5)
            try:
                st = read_state(project)
                if int(st.get("pid") or 0) != os.getpid() or st.get("status") != "running":
                    return
                write_state(project, st)
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=beat, daemon=True).start()


def _main() -> None:
    import argparse
    import traceback
    ap = argparse.ArgumentParser(description="Фоновая генерация раздела STR.RAG")
    ap.add_argument("--project", required=True)
    ap.add_argument("--target", default="OOS")
    ap.add_argument("--object-type", default=None)
    a = ap.parse_args()
    print(f"[gen] старт: {a.project} / {a.target}, pid={os.getpid()}", flush=True)
    st = read_state(a.project)
    st.update({"status": "running", "pid": os.getpid(), "message": "Подготовка…", "target": a.target})
    write_state(a.project, st)
    _heartbeat(a.project)
    try:
        run_section_gen(a.project, a.target, object_type=a.object_type)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        st = read_state(a.project)
        st.update({"status": "error", "pid": 0, "message": f"Ошибка: {e}"})
        write_state(a.project, st)


if __name__ == "__main__":
    _main()
