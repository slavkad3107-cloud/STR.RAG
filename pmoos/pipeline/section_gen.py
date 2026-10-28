"""ГЕНЕРАЦИЯ РАЗДЕЛА ИИ по исходным данным ДРУГИХ разделов ПД (v0.48).

ТЗ: «по исходным данным из разделов проектной документации (без ООС/ИЭИ/
ОЦЕНКИ) осуществить генерацию этих разделов в автоматическом режиме».

Схема (честная, без выдумок):
  для каждой главы целевого раздела (структура — по эталонам пользователя,
  см. output/section_draft.CHAPTERS) → поиск по базе проекта фрагментов из
  разделов-источников (ТКР/ПОС/КР/ТХ/изыскания…) + показатели из ДАННЫХ →
  ИИ пишет текст главы ТОЛЬКО по этим фрагментам, каждое утверждение с
  пометкой источника [файл, стр.], а чего нет в данных — помечает
  «◈ ВНЕСТИ: …». Итог — docx с главами, источниками и ведомостью пробелов.

Работает ФОНОВЫМ процессом (как ответы на замечания): состояние в
section_gen_state.json (прогресс/пульс/стоп), журнал в section_gen_log.txt.
"""
from __future__ import annotations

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
    "с абзацами; таблицы — в markdown (| колонка | колонка |). "
    "СТРОГО: используй ТОЛЬКО факты из предоставленных фрагментов и показателей; "
    "после каждого факта ставь ссылку на источник в квадратных скобках вида "
    "[файл, место]. Ничего не выдумывай и не пиши общих слов «в соответствии с "
    "требованиями» без конкретики. ПЕРВОЙ СТРОКОЙ ответа дай вердикт: "
    "«СТАТУС: ДОСТАТОЧНО» — если данных хватает написать подраздел по существу, "
    "или «СТАТУС: НЕДОСТАТОЧНО — нужно: …» (перечисли, какие документы/данные и "
    "из какого раздела нужны) — тогда текст подраздела НЕ пиши. Отдельные "
    "пробелы внутри достаточного текста помечай строкой «◈ ВНЕСТИ: …». "
    "Не повторяй текст замечаний экспертизы, не пиши вступлений и извинений. "
    "ВЫВОДЫ О СОСТОЯНИИ СРЕДЫ («не выявлено», «соответствует нормам», «без ограничений», «отсутствуют») "
    "пиши ТОЛЬКО если во фрагменте прямо приведён результат обследования/измерения именно этого объекта "
    "(почвы ≠ воды ≠ воздух); требования норм, таблицы ПДК и перечни запретов результатом не являются. "
    "Не приводи фамилии и инициалы людей (исполнители, подписи из штампов). Не пиши общих ссылок вида "
    "«[соответствующие источники]» — только конкретный [файл, место]. Показатель одного пускового "
    "комплекса не выдавай за показатель всего объекта."
)
_USER = (
    "РАЗДЕЛ: {target}\nПОДРАЗДЕЛ {n}: {chapter}\n"
    "ЧТО ДОЛЖЕН СОДЕРЖАТЬ (по форме раздела): {needs}\n\n"
    "ПОКАЗАТЕЛИ ПРОЕКТА ИЗ БАЗЫ (значение · источник):\n{indicators}\n\n"
    "ФРАГМЕНТЫ РАЗДЕЛОВ-ИСТОЧНИКОВ:\n{fragments}\n\n"
    "Сначала строка «СТАТУС: …», затем (если ДОСТАТОЧНО) текст подраздела "
    "«{chapter}» (300–1200 слов)."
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


_STATUS_RX = re.compile(r"^[\s*_#>]*СТАТУС\s*:\s*[*_]*\s*(ДОСТАТОЧНО|НЕДОСТАТОЧНО)[^\n]*", re.I | re.M)


def _parse_status(text: str) -> tuple[bool, str, str]:
    """(достаточно?, что нужно, текст без строки статуса). Модель может обернуть
    строку статуса в markdown («**СТАТУС: …**») и продолжить перечень «нужно»
    списком на следующих строках — забираем его целиком (16.09.2026)."""
    m = _STATUS_RX.search(text or "")
    if not m:
        return True, "", (text or "").strip()
    ok = m.group(1).upper() == "ДОСТАТОЧНО"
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


def placeholder_text(unit: dict, extra_need: str = "", hits: int = 0,
                     sources: list[str] | None = None) -> str:
    need = unit.get("_needs") or unit.get("needs", "")
    if extra_need:
        need = f"{extra_need}. По форме раздела также: {need}"
    if hits == 0:
        return ("◈ ПОДРАЗДЕЛ НЕ СФОРМИРОВАН: в базе проекта не найдено фрагментов по теме подраздела.\n"
                f"Для генерации добавьте в базу проекта: {need}.")
    # фрагменты ЕСТЬ, но ИИ счёл их недостаточными: совет «добавьте в базу» был неверен
    # для 10 из 19 пустых подразделов (тестировщик №5) — показываем, что уже найдено
    found = "; ".join((sources or [])[:4])
    return (f"◈ ПОДРАЗДЕЛ НЕ СФОРМИРОВАН: найденных фрагментов ({hits}) ИИ счёл недостаточными для текста по существу.\n"
            f"Нужные сведения: {need}.\n"
            + (f"Уже найдено в базе (проверьте эти места — возможно, сведения там есть): {found}.\n" if found else "")
            + "Если сведений действительно нет — дозагрузите документы и повторите генерацию.")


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


# ───────────────────── сбор данных для главы ─────────────────────
def _indicators_text(project: str) -> str:
    try:
        from ..data import registry as R
        inds = (R.load_registry(project).get("indicators") or {})
    except Exception:  # noqa: BLE001
        return "(показатели не собраны)"
    lines = []
    for m in R.INDICATORS:
        rec = inds.get(m["key"], {})
        v = str(rec.get("value") or "").strip()
        if not v:
            continue
        prov = rec.get("provenance") or {}
        line = (f"- {m['label']}: {v} {rec.get('unit', m['unit'])} · "
                f"[{prov.get('file', '—')}, {prov.get('loc', '')}]")
        # РАСХОЖДЕНИЕ (тестировщик №3, 16.09: генерация тиражировала неверные
        # показатели — «10 км», «1,5 мес.»): при конфликте даём варианты с
        # источниками и запрещаем брать значение без сверки по фрагментам
        try:
            from .volumes import pk_of as _pk_of, volume_token as _vt
            _pk = _pk_of(_vt(prov.get("file", "")))
        except Exception:  # noqa: BLE001
            _pk = ""
        if _pk and rec.get("conflict"):
            # «50,96 т/год» — отходы только ПК 3, «200 455 м²» — отвод только ПК 3
            # (тестировщик №5: подавались как показатели всего объекта в 11 подразделах)
            line += f" — ЗНАЧЕНИЕ ОТНОСИТСЯ ТОЛЬКО К ПУСКОВОМУ КОМПЛЕКСУ {_pk}, не к объекту в целом"
        if rec.get("conflict") and rec.get("source") == "auto":
            vars_ = [f"{x.get('value')} {x.get('unit', '')} [{(x.get('sources') or [{}])[0].get('file', '—')}, "
                     f"{(x.get('sources') or [{}])[0].get('loc', '')}]" for x in (rec.get("variants") or [])[:3]]
            line += " — РАСХОЖДЕНИЕ В ИСТОЧНИКАХ: " + "; ".join(vars_) + \
                    " (использовать только значение, подтверждённое фрагментом по теме подраздела, иначе «◈ ВНЕСТИ»)"
        lines.append(line)
    # ОБЪЕКТ ИЗ НЕСКОЛЬКИХ ПУСКОВЫХ КОМПЛЕКСОВ: общий реестр хранит одно значение,
    # а у каждого ПК свои длина/численность/сроки — даём паспорт по комплексам
    try:
        from .volumes import oos_volumes, passport_text
        omap = oos_volumes(project, "OOS")
        if len(omap) > 1:
            lines.append("ПО ПУСКОВЫМ КОМПЛЕКСАМ (значения не смешивать; в тексте указывать, "
                         "к какому комплексу относится число):")
            lines.append(passport_text(project, omap, for_answer=False))
    except Exception:  # noqa: BLE001 — паспорт вторичен
        pass
    return "\n".join(lines) or "(показатели не собраны — соберите во вкладке ДАННЫЕ)"


def _fragments_text(hits: list[dict], limit_chars: int = 9000) -> str:
    out, total = [], 0
    for h in hits:
        pl = h.get("payload") or {}
        txt = re.sub(r"\s+", " ", (h.get("text") or pl.get("text") or "")).strip()
        if not txt:
            continue
        piece = f"[{pl.get('file', '?')}, {pl.get('loc', '')}] {txt[:900]}"
        if total + len(piece) > limit_chars:
            break
        out.append(piece)
        total += len(piece)
    return "\n\n".join(out) or "(фрагменты не найдены)"


def _needs_for(unit: dict, object_type: str) -> str:
    """Подсказка «что нужно» под тип объекта: у линейного объекта нет котельных, вентиляции,
    трансформаторов и стоянок (приёмка: такие подсказки стояли у дороги)."""
    need = unit.get("needs", "")
    if (object_type or "").lower().startswith("лин"):
        need = re.sub(r",?\s*ИОС:\s*(?:котельная, вентиляция, стоянки|источники шума \(вентиляция,\s*"
                      r"трансформаторы, транспорт\))", ", ТКР/ИОС: транспортный поток, очистные сооружения, освещение", need)
        need = re.sub(r"\b(?:котельн\w*|вентиляци\w*|трансформатор\w*|стоянк\w*),?\s*", "", need)
    return re.sub(r"\s{2,}", " ", need).strip(" ,")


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
    run.close = retr.close  # type: ignore[attr-defined]
    run.target = run_target  # type: ignore[attr-defined]
    return run


# ───────────────────── основной проход ─────────────────────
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
        from .volumes import pk_of, volume_token
        inds = (R.load_registry(project).get("indicators") or {})
    except Exception:  # noqa: BLE001
        return []
    out: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    for key, rec in inds.items():
        unit = str(rec.get("unit") or "")
        cands = []
        prov = rec.get("provenance") or {}
        if str(rec.get("value") or "").strip() and prov.get("file"):
            cands.append((str(rec["value"]), [prov.get("file", "")]))
        for v in rec.get("variants") or []:
            cands.append((str(v.get("value") or ""), [x.get("file", "") for x in (v.get("sources") or [])]))
        for val, files in cands:
            # ПК читается только из номеров томов разделов ППО/ТКР/ПОС/ООС (2.x, 3.x, 5.x, 6.x):
            # у «Раздел 10, том 10.2» вторая цифра — не пусковой комплекс
            toks = [volume_token(f) for f in files if f]
            toks = [t for t in toks if t and t.split(".")[0] in ("2", "3", "5", "6")]
            if len(toks) != len([f for f in files if f]):
                continue
            pks = {pk_of(t) for t in toks}
            pks.discard(None)
            if len(pks) != 1 or not val or val in seen:
                continue
            pk = next(iter(pks))
            tok = next((volume_token(f) for f in files if f and pk_of(volume_token(f)) == pk), "")
            seen.add(val)
            out.append((val, unit, pk, tok))
    return out


_UNIT_ALIAS = {
    "м²": r"м[²2]|кв\.?\s*м", "м": r"м(?![²2³3а-яё/])", "км": r"км", "га": r"га\b",
    "т/год": r"т(?:/год|онн[а-яё]*)?(?![а-яё/])", "чел.": r"чел\w*|человек\w*|работ\w+", "мес.": r"мес\w*|месяц\w*",
    "шт.": r"шт\w*", "дБА": r"дБА?", "г/с": r"г/с", "м³/сут": r"м[³3]/сут\w*",
}


def _value_rx(val: str, unit: str = ""):
    """«200455»+«м²» → 200[ ]?455\s*м²; «50.96»+«т/год» → 50[.,]96\s*т(/год)?; «3.82705» → 3[.,]827\d*."""
    v = str(val).replace(",", ".")
    if "." in v:
        ip, dp = v.split(".", 1)
        dp = dp.rstrip("0")
        if not dp:
            return _value_rx(ip, unit)
        core = re.escape(ip) + r"[.,]" + re.escape(dp[:3]) + (r"\d*" if len(dp) > 3 else "")
    else:
        groups = []
        rest = v
        while len(rest) > 3:
            groups.insert(0, rest[-3:])
            rest = rest[:-3]
        groups.insert(0, rest)
        core = r"[\s\u00a0\u202f]?".join(re.escape(g) for g in groups)
    ua = _UNIT_ALIAS.get(unit or "")
    if ua:
        return re.compile(r"(?<![\d.,:])" + core + r"\s*(?:" + ua + r")", re.I)
    return re.compile(r"(?<![\d.,:])" + core + r"(?![\d])")


def _fmt_val(v: str) -> str:
    v = str(v).replace(".", ",")
    if "," not in v and len(v) > 3:
        return f"{int(v):,}".replace(",", " ")
    return v


_ABBR = ("стр", "п", "пп", "т", "г", "тыс", "руб", "ул", "д", "обл", "рис", "табл", "ст", "см", "гл", "разд", "прил", "им",
         "кв", "м", "км", "дер", "пос", "мес", "чел", "шт", "ед", "сут", "ч", "мин", "сек", "тел", "уч", "корп", "зд", "ок", "напр")


def _split_sentences(line: str) -> list[str]:
    """Границы предложений без разрыва на сокращениях («стр. 20», «п. 3.5», «т. ч.»)."""
    parts: list[str] = []
    start = 0
    for m in re.finditer(r"[.!?]+\s+", line):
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


def _compile_pk_values(pk_values):
    out = []
    for v, u, pk, tok in pk_values:
        digits = re.sub(r"\D", "", str(v))
        if (u or "") not in _UNIT_ALIAS and len(digits) < 4:
            continue                      # короткое число без известной единицы — слишком шумно
        out.append((_value_rx(v, u), v, u, pk, tok))
    return out


def _pk_marks(sent: str, compiled) -> list[str]:
    if _PK_MENTION_RX.search(sent):
        return []
    return [f"{_fmt_val(v)} {u}".strip() + f" — показатель только пускового комплекса {pk}" + (f" (том {tok})" if tok else "")
            for rx, v, u, pk, tok in compiled if rx.search(sent)]


def mark_pk_only_values(text: str, pk_values: list[tuple[str, str, str, str]]) -> str:
    """Предложение с числом одного ПК (вместе с его единицей) без упоминания ПК получает
    пометку «◈ ПРОВЕРИТЬ…»; в таблицах без ПК в шапке ячейка дополняется «(только ПК N)»."""
    compiled = _compile_pk_values(pk_values)
    if not text or not compiled:
        return text
    out_lines = []
    in_table = header_pk = False
    for line in text.split("\n"):
        is_row = line.count("|") >= 2
        if is_row and not in_table:
            in_table, header_pk = True, bool(_PK_MENTION_RX.search(line))
        elif not is_row:
            in_table = header_pk = False
        if is_row:
            if not header_pk and not _PK_MENTION_RX.search(line):
                cells = line.split("|")
                for ci, cell in enumerate(cells):
                    for rx, v, u, pk, tok in compiled:
                        if rx.search(cell) and "(только ПК" not in cell:
                            cells[ci] = f" {cell.strip()} (только ПК {pk}) "
                            break
                line = "|".join(cells)
            out_lines.append(line)
            continue
        new_s = []
        for sent in _split_sentences(line):
            marks = _pk_marks(sent, compiled) if "◈ ПРОВЕРИТЬ" not in sent else []
            if marks:
                sent = sent.rstrip() + " ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(marks)) + ", не всего объекта."
            new_s.append(sent)
        out_lines.append(" ".join(new_s))
    return "\n".join(out_lines)


def remark_generated_docx(path, project: str) -> int:
    """Постфактум: та же пометка в готовом docx (абзацы и ячейки таблиц без ПК в шапке). → число пометок."""
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    compiled = _compile_pk_values(pk_only_values(project))
    if not compiled:
        return 0
    doc = Document(str(path))
    n = 0
    for par in doc.paragraphs:
        t = par.text or ""
        if not t.strip() or "◈ ПРОВЕРИТЬ" in t:
            continue
        marks: list[str] = []
        for sent in _split_sentences(t):
            marks += _pk_marks(sent, compiled)
        if marks:
            r = par.add_run(" ◈ ПРОВЕРИТЬ: " + "; ".join(dict.fromkeys(marks)) + ", не всего объекта.")
            r.font.highlight_color = WD_COLOR_INDEX.YELLOW
            n += 1
    for tb in doc.tables:
        if not tb.rows or _PK_MENTION_RX.search(" ".join(c.text for c in tb.rows[0].cells)):
            continue
        for row in tb.rows:
            if _PK_MENTION_RX.search(" ".join(c.text for c in row.cells)):
                continue
            for cell in row.cells:
                for par in cell.paragraphs:
                    t = par.text or ""
                    if "(только ПК" in t:
                        continue
                    hit = next((pk for rx, v, u, pk, tok in compiled if rx.search(t)), None)
                    if hit:
                        r = par.add_run(f" (только ПК {hit})")
                        r.font.highlight_color = WD_COLOR_INDEX.YELLOW
                        n += 1
                        break
    if n:
        doc.save(str(path))
    return n


def _strip_own_heading(text: str, n: str, chapter: str) -> str:
    """ИИ часто начинает текст строкой-заголовком подраздела — в docx он уже есть
    (тестировщик №5: заголовок продублирован в 11 подразделах)."""
    lines = text.splitlines()
    b = chapter.lower().replace("ё", "е")
    while lines:
        first = re.sub(r"[#*_`]", "", lines[0]).strip()
        bare = re.sub(r"^(?:подраздел\s*)?\d+(?:\.\d+)*\.?\s*", "", first, flags=re.I).strip(" .:")
        a = bare.lower().replace("ё", "е")
        same = bool(a) and (a == b or a.startswith(b[:40]) or b.startswith(a[:40])) and len(a) >= min(12, len(b))
        if first and len(first) < 200 and same:
            lines.pop(0)
            while lines and not lines[0].strip():
                lines.pop(0)
        else:
            break
    return "\n".join(lines).strip() or text


def _partial_path(project: str) -> Path:
    return _stop_path(project).parent / "section_gen_partial.json"


def _partial_sig(target: str, indicators: str, units: list[dict]) -> str:
    import hashlib
    from .. import __version__
    raw = "|".join([__version__, target, indicators, _SYS, _USER] + [f"{u['n']}:{u['title']}" for u in units])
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
    from ..output.section_draft import CHAPTERS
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
    indicators = _indicators_text(project)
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
    try:
        for k, u in enumerate(units, start=1):
            n, chapter = u["n"], u["title"]
            u = dict(u, _needs=_needs_for(u, object_type))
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
            query = f"{chapter}. {u.get('needs', '')[:120]}"
            hits = retrieve(query)
            srcs = []
            for h in hits:
                pl = h.get("payload") or {}
                s = f"{pl.get('file', '')} {pl.get('loc', '')}".strip()
                if s and s not in srcs:
                    srcs.append(s)
            res = {"n": n, "chapter": chapter, "level": u["level"],
                   "chapter_title": u.get("chapter", ""), "chapter_n": u.get("chapter_n", ""),
                   "sources": srcs[:12], "hits": len(hits), "placeholder": False,
                   "needs": u.get("needs", "")}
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
            msgs = [{"role": "system", "content": _SYS.format(target=tname)},
                    {"role": "user", "content": _USER.format(
                        target=tname, n=n, chapter=chapter, needs=_needs_for(u, object_type),
                        indicators=indicators, fragments=_fragments_text(hits))}]
            ai_failed = False
            try:
                raw = chat(cfg, msgs, module="module4", max_tokens=3500) or ""
            except Exception as e:  # noqa: BLE001
                ai_failed = True
                raw = (f"СТАТУС: НЕДОСТАТОЧНО — нужно: повторить генерацию, ИИ недоступен "
                       f"({str(e)[:160]})")
            ok, need, text = _parse_status(raw)
            if (not ok or not text.strip()) and not ai_failed and hasattr(retrieve, "target"):
                # ВТОРОЙ ЗАХОД ПО СУЩЕСТВУЮЩИМ ТОМАМ РАЗДЕЛА (приёмка, рек. 13: расчётные главы
                # 5.x, 8.x, 9.x, 10.x оставались пустыми — расчёты лежат только в томах ООС)
                hits2 = retrieve.target(query)  # type: ignore[attr-defined]
                if hits2:
                    _progress(project, total, k - 1, f"Подраздел {n} ({k}/{total}): второй заход — по томам раздела")
                    msgs2 = [msgs[0], {"role": "user", "content": _USER.format(
                        target=tname, n=n, chapter=chapter, needs=_needs_for(u, object_type),
                        indicators=indicators, fragments=_fragments_text(hits2 + hits[:4]))}]
                    try:
                        raw2 = chat(cfg, msgs2, module="module4", max_tokens=3500) or ""
                        ok2, need2, text2 = _parse_status(raw2)
                        if ok2 and text2.strip():
                            ok, need, text = ok2, need2, text2
                            res["from_target"] = True
                            for h in hits2:
                                pl = h.get("payload") or {}
                                s2 = f"{pl.get('file', '')} {pl.get('loc', '')}".strip()
                                if s2 and s2 not in srcs:
                                    srcs.append(s2)
                            res["sources"] = srcs[:12]
                    except Exception:  # noqa: BLE001 — второй заход не обязателен
                        pass
            if not ok or not text.strip():
                res.update(text=placeholder_text(u, need, hits=len(hits), sources=srcs), placeholder=True,
                           ai_need=need)
            else:
                text = _strip_own_heading(text.strip(), n, chapter)
                text = _FIO_RX.sub("", text)
                text = mark_pk_only_values(text, pk_vals)
                text = re.sub(r"\s*\[(?:соответствующ\w+|указанн\w+)\s+источник\w*\]", "", text)
                if res.get("from_target"):
                    text = ("◈ ПРОВЕРИТЬ: подраздел сформирован по СУЩЕСТВУЮЩЕМУ тому раздела (данных в других "
                            "разделах проекта не хватило) — сверьте расчёты и показатели с актуальными решениями.\n" + text)
                res.update(text=text)
            results.append(res)
            if not ai_failed:                 # отказ ИИ не запоминаем — повторим при перезапуске
                cached[str(n)] = res
                _save_partial(project, sig, cached)
            _progress(project, total, k, f"Подраздел {n} ({k}/{total}) готов"
                      + (" (пустой — данных не хватает)." if res["placeholder"] else "."))
    finally:
        if own_retr:
            try:
                retrieve.close()  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass
    out = _write_docx(project, target, tname, results, indicators)
    st = read_state(project)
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


def _demd(text: str) -> str:
    """Текст без значков markdown-выделения (строки таблиц «| … |» не трогаем)."""
    text = re.sub(r"\*\*|__|`", "", text or "")
    text = re.sub(r"</?(?:sub|sup|b|i|br)\s*/?>", "", text, flags=re.I)
    text = re.sub(r"(?<![*\w])\*(?=\S)([^*\n]{1,200}?)(?<=\S)\*(?![*\w])", lambda m: m.group(1), text)
    text = re.sub(r";\s*;", ";", text)
    text = re.sub(r"(?<!\.)\.\.(?!\.)", ".", text)
    return re.sub(r"(?m)^(?P<ind>[ \t]*)[*][ \t]+", lambda m: m.group("ind") + "— ", text)


def _write_docx(project: str, target: str, tname: str, results: list[dict],
                indicators: str) -> Path:
    from docx import Document
    from docx.shared import Pt, RGBColor
    from ..output.common import add_heading, add_title, set_default_font
    from ..output.docx_writer import _is_md_table, _md_table_rows
    doc = Document()
    set_default_font(doc)
    add_title(doc, f"{tname} — проект раздела, сформированный ИИ ({project})")
    p = doc.add_paragraph(
        "Текст сформирован системой STR.RAG по данным других разделов проектной "
        "документации и показателям из базы проекта. Каждое утверждение снабжено "
        "ссылкой на источник; места, где данных нет, помечены «◈ ВНЕСТИ». Документ "
        "требует проверки инженером и нормоконтроля.")
    p.runs[0].font.size = Pt(9)
    p.runs[0].font.color.rgb = RGBColor(0x66, 0x66, 0x66)
    from docx.enum.text import WD_COLOR_INDEX
    gaps: list[str] = []
    empty: list[dict] = []
    # остатки markdown (**жирный**, `код`) убираем ВЕЗДЕ — в тексте, заглушках, ячейках
    # таблиц и в ведомости «что добавить» (18.09: оставались в заглушках и таблицах)
    results = [dict(r, text=_demd(r.get("text") or ""), ai_need=_demd(r.get("ai_need") or ""))
               for r in results]
    for r in results:
        if r.get("chapter_title"):
            add_heading(doc, f"{r.get('chapter_n', '')}. {r['chapter_title']}", level=1)
        add_heading(doc, f"{r['n']}. {r['chapter']}", level=int(r.get("level", 1)))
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
        block: list[str] = []
        for line in (r["text"] or "").splitlines():
            if line.strip():
                block.append(line)
            else:
                _flush(doc, block, _is_md_table, _md_table_rows)
                block = []
        _flush(doc, block, _is_md_table, _md_table_rows)
        for line in (r["text"] or "").splitlines():
            if "◈ ВНЕСТИ" in line:
                gaps.append(f"Подраздел {r['n']}: {line.strip()[:200]}")
        if r["sources"]:
            ps = doc.add_paragraph("Источники: " + "; ".join(r["sources"]))
            ps.runs[0].font.size = Pt(8)
            ps.runs[0].font.color.rgb = RGBColor(0x55, 0x55, 0x55)
    add_heading(doc, "Список литературы", level=1)
    pl = doc.add_paragraph()
    rl = pl.add_run("◈ ВНЕСТИ: перечень нормативных документов и источников, "
                    "использованных в разделе (ПП РФ № 87, ФЗ-7, ФЗ-96, ФЗ-89, СанПиН "
                    "1.2.3685-21, СП, методики расчётов).")
    rl.font.highlight_color = WD_COLOR_INDEX.YELLOW
    if target == "OOS":
        add_heading(doc, "Приложения (текстовая часть)", level=1)
        for i, name in enumerate(OOS_APPENDICES_TEXT, start=1):
            pa = doc.add_paragraph()
            ra = pa.add_run(f"Приложение {i}. {name} — ЗАРЕЗЕРВИРОВАНО: вложить документ.")
            ra.font.highlight_color = WD_COLOR_INDEX.YELLOW
        add_heading(doc, "Приложения (графическая часть)", level=1)
        for i, name in enumerate(OOS_APPENDICES_GRAPHIC, start=1):
            pa = doc.add_paragraph()
            ra = pa.add_run(f"Приложение {i}. {name} — ЗАРЕЗЕРВИРОВАНО: вложить чертёж.")
            ra.font.highlight_color = WD_COLOR_INDEX.YELLOW
    add_heading(doc, "Показатели проекта, использованные при генерации", level=1)
    for line in indicators.splitlines():
        # служебные указания для ИИ («использовать только…», «в тексте использовать…») —
        # не для читателя документа (тестировщик №5: утечка фразы промпта)
        line = re.sub(r"\s*\((?:использовать только|значения не смешивать)[^)]*\)", "", line)
        line = re.sub(r"\s*—\s*(?:в тексте использовать основное значение|укажи расхождение в ответе)", "", line)
        doc.add_paragraph(line.lstrip("- "))
    if empty:
        add_heading(doc, "Ведомость: что добавить, чтобы сформировать пустые подразделы",
                    level=1)
        tbl = doc.add_table(rows=1, cols=2)
        try:
            tbl.style = "Table Grid"
        except KeyError:
            pass
        tbl.rows[0].cells[0].text = "Подраздел"
        tbl.rows[0].cells[1].text = "Что добавить в базу проекта"
        for r in empty:
            c = tbl.add_row().cells
            c[0].text = f"{r['n']}. {r['chapter']}"
            c[1].text = (r.get("ai_need") or "") + (". " if r.get("ai_need") else "") + r.get("needs", "")
    if gaps:
        add_heading(doc, "Ведомость недостающих данных внутри текста (◈ ВНЕСТИ)", level=1)
        for g in gaps:
            pg = doc.add_paragraph(g)
            pg.runs[0].font.color.rgb = RGBColor(0xB0, 0x30, 0x00)
    out = project_paths(project)["out"] / f"ГЕНЕРАЦИЯ_{target}_{project}.docx".replace("/", "_")
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return out


def _flush(doc, block: list[str], is_table, rows_fn) -> None:
    if not block:
        return
    text = "\n".join(block)
    if is_table(text):
        rows = rows_fn(text)
        if rows:
            ncols = max(len(r) for r in rows)
            tbl = doc.add_table(rows=len(rows), cols=ncols)
            try:
                tbl.style = "Table Grid"
            except KeyError:
                pass
            for i, row in enumerate(rows):
                for j in range(ncols):
                    tbl.cell(i, j).text = row[j] if j < len(row) else ""
            doc.add_paragraph()
            return
    for line in block:
        line = re.sub(r"^\s*(#+\s*|\*\*|__)", "", line)
        line = re.sub(r"\*\*|__|`", "", line).strip()          # остатки markdown внутри строки
        line = re.sub(r"^\s*[-•]\s+", "— ", line)
        doc.add_paragraph(line)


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
