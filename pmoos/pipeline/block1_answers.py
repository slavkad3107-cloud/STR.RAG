"""Блок 1 (МОДУЛЬ 4): найти ответ на каждое замечание ПМООС с указанием источника.

Логика:
  1. Загрузить ВСЕ замечания (ingest.remarks) — не теряем ни одного.
  2. Один раз поднять ресурсы (эмбеддер, BM25-корпус, реранкер) — батчевый
     retrieval вместо N независимых поисков (ускорение для 75 замечаний).
  3. По каждому замечанию найти релевантные фрагменты разделов-источников
     (ТКР/ПОС/ИЭИ/…) с провенансом (раздел/файл/страница).
  4. Сгенерировать ответ ИИ (провайдер/модель — автоматически под модуль),
     параллельными запросами (batch_chat).
  5. Прогнать проверку согласованности (consistency) и каскад (cascade).
  6. Сохранить предложения в answers.json со статусом «proposed» — финальное
     принятие за пользователем (human-in-the-loop).

Ничего из проектных файлов не сохраняется отдельно — работаем по индексу.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import Config, load_config
from ..paths import project_paths
from ..ingest.remarks import load_remarks, Remark
from ..ingest.sections import source_section_codes
from ..retrieval.hybrid import HybridRetriever
from ..core.ai_providers import batch_chat
from ..core.json_utils import extract_json_safe
from .consistency import compare
from ..graph.cascade import explain_cascade, downstream

_SYS_TMPL = (
    "Ты — главный инженер профильного раздела, готовишь ответы на замечания "
    "государственной экспертизы к разделу «{target}» проектной документации "
    "(Постановление Правительства РФ №87). Отвечай профессионально, по существу, "
    "со ссылками на конкретные данные проекта и действующие нормативы. Не "
    "выдумывай данные, которых нет в предоставленных фрагментах: если данных не "
    "хватает — прямо укажи, какой раздел/расчёт нужно дополнить."
)
# обратная совместимость: прежнее имя используется в тестах и внешних вызовах
_SYS = _SYS_TMPL.format(target="Перечень мероприятий по охране окружающей среды (ПМООС)")


_CALC_RULES = (
    "\nЭТО РАСЧЁТНОЕ ЗАМЕЧАНИЕ (рассеивание, шум, отходы, плата, параметры источников). ИИ расчёт не "
    "выполняет. ПРАВИЛА: (а) edit_shall — ШАБЛОН правки с полями «____» вместо всех расчётных значений, "
    "БЕЗ чисел с единицами измерения; (б) обязательно заполни поле calc_task: что именно пересчитать, по "
    "какой методике, какие исходные данные нужны и где они лежат (том, страница — из фрагментов); "
    "(в) в answer и correction не пиши «пересчитано/уточнено/внесено» и не приводи чисел-результатов — пиши "
    "«Требуется пересчёт: …»; (г) в calc_task исходное значение пиши ТОЛЬКО если оно есть во фрагментах, и сразу "
    "с адресом (том, стр.); чего во фрагментах нет — «нет данных: …», значения не придумывай (приёмка: «высота "
    "0,2 м», «Том 8, стр. 38» в задании были выдуманы); методикой называй только методический документ, а не "
    "постановление о плате или о составе разделов.\n"
    "Добавь в JSON поле \"calc_task\": \"текст задания расчётчику\".\n"
)
_NUM_UNIT_LINE_RX = re.compile(
    r"([^.;\n]{0,90}?\d{1,3}(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?\s*"
    r"(?:км/ч|км|м[²³23]?(?:/с|/ч|/сут)?|чел\w*|мес\w*|т/год|г/с|\bт\b|шт\w*|дБА?|га\b|%|руб\w*|л/с|мг/м[³3])"
    r"[^.;\n]{0,50})", re.I)


def _data_sheet(hits: list[dict], passport_lines: str, limit: int = 25) -> str:
    """ЛИСТ ИСХОДНЫХ ДАННЫХ (узел 4, Opus): предложения с числом и единицей из фрагментов
    проекта (кроме тома-адресата) с адресом источника — вместо сырых фрагментов как
    единственный разрешённый источник чисел для «стало»."""
    lines: list[str] = []
    seen: set[str] = set()
    for h in hits:
        pl = h.get("payload") or {}
        tag = str(pl.get("_tag") or "")
        if tag.startswith("ТОМ-АДРЕСАТ"):
            continue
        src = f"[{pl.get('file', '')}, {pl.get('loc', '')}]"
        # v0.58: числа — из того окна фрагмента, что видит ИИ (вокруг находки), а не из начала склейки: табличные
        # чанки документа нумеруются подряд, и склейка таблицы начиналась с первых таблиц тома (стр. 3–7)
        wide = bool(pl.get("is_table")) or int(h.get("table_chunks") or 0) >= 2 or bool(h.get("wide"))
        for m in _NUM_UNIT_LINE_RX.finditer(_center_snippet(h.get("text") or "", 6000 if wide else 3000,
                                                            pos=h.get("hit_offset"))):
            frag = re.sub(r"\s+", " ", m.group(1)).strip(" ,;:-–")
            key = re.sub(r"\W+", "", frag.lower())[:60]
            if len(frag) < 8 or key in seen:
                continue
            seen.add(key)
            lines.append(f"- {frag} {src}")
            if len(lines) >= limit:
                break
        if len(lines) >= limit:
            break
    if passport_lines:
        lines.append("- показатели по пусковым комплексам: " + passport_lines.replace("\n", " | ")[:600])
    return "\n".join(lines)


_PASSPORT_TOPIC_RX = re.compile(
    r"численн|работающ|работник|рабочих|персонал|протяж[её]н|длин\w*\s+(?:трасс|участк|дорог)|"
    r"продолжительн|срок\w*\s+(?:строит|реконстр|производства)|площад\w*\s+(?:участк|отвод|землеотвод)|"
    r"пусков\w+\s+комплекс", re.I)
_DONE_RX = re.compile(
    r"\b(?:внесен[ыоа]?|уточнен[ыоа]?|пересчитан[ыоа]?|указан[ыоа]?|добавлен[ыоа]?|дополнен[ыоа]?|"
    r"откорректирован[ыоа]?|исправлен[ыоа]?|приведен[ыоа]?|актуализирован[ыоа]?|заменен[ыоа]?|"
    r"выполнен[ыоа]?|представлен[ыоа]?)\b", re.I)


# ─────────── «ПРАВКА НЕ ЗАВЕРШЕНА»: заявление о сделанном без готовой правки (Т8, B3) ───────────
# ОДНО правило для генерации ответа и для перепроверки без ИИ (volumes._reflag): ответ, correction или
# само «стало» заявляют «внесено/уточнено/выполнено», а текста для тома нет. Оценка прогона 6: №8, 13,
# 15, 21, 28, 30, 46, 51, 52, 53, 58, 70, 71, 75 — «сделано» без приставки; «стало» — заявление («Расчёт
# выполнен…», «В разделе ПМООС уточнено…», «В приложение 6 добавлены…», «будет представлен…») или штамп
# листа «…/ООС Лист 11 Изм Кол.уч»; correction «Уточнены…» при служебном «стало». Полноценный текст тома
# (замена по подтверждённому «было» или добавление настоящего текста без заглушек и чисел без источника)
# приставку не получает: «В п.5.7 добавлен абзац: <текст>» — нормальный ответ.
_PREFIX = "ПРАВКА НЕ ЗАВЕРШЕНА"
_DRAFT_MARK = "Черновик ответа: "
_CLAIM_MORE_RX = re.compile(
    r"\b(?:обновлен|включен|учтен|произведен|проведен|определен|рассчитан|скорректирован|изменен|отражен|"
    r"разработан|составлен|устранен|получен)[ыоа]?\b", re.I)
_FUTURE_RX = re.compile(
    r"\bбуд(?:ет|ут)\s+(?:[а-я]+\s+){0,2}?(?:внесен|уточнен|дополнен|представлен|приведен|выполнен|пересчитан|"
    r"откорректирован|скорректирован|актуализирован|добавлен|включен|учтен|заменен|отражен)\w*", re.I)
_PLACEHOLDER_RX = re.compile(
    r"<[^<>\n]{2,80}>|_{3,}|(?<![А-Яа-яA-Za-z])(?:ХХ+|XX+)(?![А-Яа-яA-Za-z])|"
    r"\[[^\[\]\n]{0,40}(?:назван|наименован|номер|дат[аы]|значени|адрес|указать)[^\[\]\n]{0,40}\]", re.I)
# «стало» — не текст тома, а служебный текст (слова ищутся с «ё» → «е»). Заявления о правке документа и о выполненном
# расчёте block1 своими регэкспами больше не ищет (Т9): их судит единый детектор claim_in_text (docx_writer)
_SHALL_NOVALUE_RX = re.compile(
    r"\b(?:высот|объем|количеств|значени|концентраци|расход|параметр|размер|площад|протяж|величин|норматив|"
    r"ставк|численност|интенсивност)\w*(?:[^.;\n]|\.(?=\d)){0,120}?\b(?:принят|определен|установлен|рассчитан|"
    r"уточнен|учтен)[аоы]?\s+(?:в\s+соответстви|согласно|исходя|по\s+(?:данн|методик|результат|норм)|на\s+основ)",
    re.I)
_SHALL_FUTURE_RX = re.compile(
    r"\bбуд(?:ет|ут)\s+(?:[а-я]+\s+){0,2}?(?:представлен|внесен|приведен|дополнен|уточнен|откорректирован|"
    r"скорректирован|актуализирован|пересчитан|включен|добавлен|заменен)\w*|"
    r"\bрасчет\w*(?:[^.;\n]){0,60}?\bбуд(?:ет|ут)\s+(?:выполнен|проведен|произведен)\w*|"
    r"\bбуд(?:ет|ут)\s+(?:выполнен|проведен|произведен)\w*\s+(?:[а-я]+\s+){0,2}?(?:расчет|пересчет)\w*", re.I)
_SHALL_STAMP_RX = re.compile(r"Изм\.?\s*Кол\.?\s*уч|Кол\.?\s*уч\.?\s*Лист|Лист\s+№\s*док|№\s*док\.?\s*Подп", re.I)
_SHALL_META_RX = re.compile(
    r"см\.\s*поле|edit_shall|edit_was|паспорт\w*\s+проекта|служебн\w+\s+справк\w+|фрагмент\w*\s*\[\d+\]|"
    r"\(существующ\w+\s+(?:строк|данн|текст|значен)|см\.\s*(?:таблиц\w*\s*)?(?:выше|ниже)|\S\s*(?:→|->|=>)\s*\S", re.I)
_SHALL_DOCS_RX = re.compile(
    r"(?:договор\w*|лицензи\w*|документ\w*|соглашени\w*|разрешени\w*|выписк\w*|копи[ияй]\w*|справк\w*|письм\w*)"
    r"(?:[^.;\n]|\.(?=\s*[а-я\d_№])){0,90}?\b(?:заключен[ыао]?|прилага(?:ются|ется)|приложен[ыао]?|оформлен[ыао]?|"
    r"добавлен[ыао]?)\b|"
    r"(?<!быть\s)(?<!должны\s)\bсогласован[ыао]?\b[^.;\n]{0,160}?№\s*_{2,}|"
    r"\b(?:заключен|оформлен)[ыао]?\s+(?:договор|лицензи|соглашени)\w*|"
    # Т9: «В приложение 6 добавлены обновлённые копии писем» — то же утверждение о документах, что «копии приложены»
    # (документов программа не видела); на тексте трёх томов Опочки — 0 срабатываний
    r"\b(?:добавлен|приложен)[ыао]?\s+(?:[а-я«»\-]+\s+){0,3}?(?:копи|документ|письм|справк|договор|лицензи|выписк|"
    r"сертификат|протокол)\w*", re.I)
# ответ заявляет, что ДОКУМЕНТЫ уже добавлены/приложены (Т9, №43: «в раздел ПМООС добавлены документы …: договор с
# полигоном, лицензия полигона…»), а эти документы стоят в перечне «что приложить» — у программы их нет
_DOCS_ADDED_RX = re.compile(
    # между глаголом и документом — не «ссылки на», не «в проектную документацию» (№73: «внесены ссылки на проектную
    # документацию» — о ссылках, а не о приложенных документах)
    r"\b(?:добавлен|приложен|представлен|включен|внесен)[ыао]?\s+(?:(?!ссылк|проектн|в\s|во\s|на\s)[а-я«»,\-]+\s+){0,3}?"
    r"(?:документ|копи|договор|лицензи|справк|письм|сертификат|протокол|заключени|выписк)\w*|"
    r"(?:документ|копи[ияй]|договор|лицензи|справк|письм)\w*(?:[^.;\n]){0,60}?\b(?:добавлен|приложен)[ыао]?\b", re.I)
# ответ заявляет ОБНОВЛЁННЫЕ ЗНАЧЕНИЯ (№8, 30, 53: «уточнены фоновые концентрации и климатические
# характеристики»), а в «стало» — только ссылка на таблицу/справку без самих значений
_VALUE_NOUNS = (r"(?:концентраци|значени|характеристик|показател|величин|параметр|количеств|объем|расход|ставк|"
                r"численност|высот|норматив)\w*")
_VALUE_VERBS = r"(?:уточнен|обновлен|заменен|пересчитан|внесен|откорректирован|скорректирован|актуализирован)[ыоа]?"
_VALUES_CLAIM_RX = re.compile(
    _VALUE_NOUNS + r"(?:[^.;\n]|\.(?=\d)){0,60}?\b" + _VALUE_VERBS + r"\b|\b" + _VALUE_VERBS +
    r"\s+(?:[а-я,«»\-]+\s+){0,3}?" + _VALUE_NOUNS, re.I)
# перед глаголом — отрицание или будущее/долженствование: «не указаны», «будут внесены», «должны быть
# уточнены» — не заявление о СДЕЛАННОМ (будущее время учитывается отдельно, _FUTURE_RX)
_NOT_DONE_BEFORE_RX = re.compile(r"(?:^|[^а-яa-z])(?:не|будет|будут|быть|может|могут)\s+(?:[а-я]+\s+)?$")
# ПОЯСНЕНИЕ БЕЗ ПРАВКИ (Т8, проверка F3): «Расчёт выполнен в томе 6.2 (табл. 4), дополнительных изменений не
# требуется», «Замечание учтено ранее … правка не требуется» при пустом «стало» получали «ПРАВКА НЕ ЗАВЕРШЕНА —
# составить текст правки». Ответ прямо говорит, что правка не нужна, или правка не планировалась вовсе (нет ни
# «где править», ни описания правки), и о ВНЕСЁННОЙ правке ответ не заявляет — это пояснение, а не недоделка
_NO_EDIT_RX = re.compile(
    r"(?:правк\w*|изменени\w*|корректировк\w*|дополнени\w*|исправлени\w*)\s+(?:[а-я]+\s+){0,3}?не\s+требу\w*|"
    r"не\s+требу\w*\s+(?:[а-я]+\s+){0,2}?(?:правк\w*|изменени\w*|корректировк\w*|дополнени\w*|исправлени\w*)|"
    r"(?:правк\w*|изменени\w*)\s+не\s+(?:вносятся|вносится|нужн\w*)", re.I)
# заявление именно о ВНЕСЁННОЙ правке — в отличие от слов о состоянии тома («что указано в п. 2.4», «расчёт
# выполнен в томе 6.2», «сведения уже приведены», «замечание учтено ранее»)
_EDIT_MADE_RX = re.compile(
    r"\b(?:внесен|уточнен|пересчитан|добавлен|дополнен|откорректирован|скорректирован|исправлен|актуализирован|"
    r"заменен|обновлен|изменен|переработан)[ыоа]?\b|\bприведен[ыоа]?\s+в\s+соответстви", re.I)
# ответ заявляет ДОБАВЛЕННЫЕ ССЫЛКИ на документы (Т8, проверка R2: №9 «Указанные таблицы дополнены ссылками на
# технологические карты и ведомости объемов работ», а в «стало» — те же таблицы без единой такой ссылки)
_REF_VERBS = r"(?:дополнен|добавлен|внесен|приведен|указан|включен|оформлен)[ыоа]?"
_REF_CLAIM_RX = re.compile(
    r"\b" + _REF_VERBS + r"\s+(?:[а-я«»\"]+\s+){0,3}?ссылк\w*\s+на\s+([^.;\n]{3,160})|"
    r"\bссылк\w*\s+на\s+([^.;\n]{3,160}?)\s+" + _REF_VERBS + r"\b", re.I)
# слова-«что угодно» в названии документа: по ним наличие ссылки в «стало» не проверить (№73 «ссылки на
# проектную документацию и нормативы» — проверять нечего): основы и отдельные служебные слова
_REF_GENERIC = ("проект", "документ", "норм", "материал", "данн", "сведени", "источник", "литератур", "работ",
                "раздел", "подраздел", "пункт", "том", "страниц", "лист", "требован", "законодат", "соответств",
                "указанн", "прочи", "необходим", "действующ", "актуальн", "официальн", "приложени", "таблиц",
                "настоящ")
_REF_STOP = {"этот", "эти", "это", "этих", "эту", "этой", "другие", "других", "иные", "иных", "иной", "все", "всех",
             "также", "для", "при", "над", "под", "без", "или", "как", "что", "его", "них", "соответствующие"}


def _yo(s: str) -> str:
    return (s or "").replace("ё", "е").replace("Ё", "Е")


def _has_claim(text: str, *rxs) -> bool:
    """Заявление о сделанном в тексте (ответ/correction); «не указаны», «не выполнен» — констатация,
    «будут внесены» — обещание (для _FUTURE_RX фильтр не применяется: там будущее и ищется)."""
    t = _yo(text)
    for rx in rxs:
        for m in rx.finditer(t):
            w = t[max(0, m.start() - 30): m.start()].lower()
            if m.start() > 30 and " " in w:
                w = w.split(" ", 1)[1]                 # без обрезанного первого слова окна
            if rx is not _FUTURE_RX and _NOT_DONE_BEFORE_RX.search(w):
                continue
            return True
    return False


def _explains_no_edit(a: dict, said: str, shall: str) -> bool:
    """Ответ — пояснение без правки (Т8, проверка F3): прямо сказано «правка/изменения не требуются» (при пустом
    «стало» или «стало» = текст тома) либо правка не планировалась вовсе — пустое «стало», нет ни «где
    править», ни описания правки; и о ВНЕСЁННОЙ правке ответ не заявляет, а будущую не обещает («данные будут
    внесены» — правка нужна, B3). Расчётное замечание (calc_task) пояснением не закрывается: программа не
    считает — там действует общее правило (B3). Расчётность — по calc_task_real (Т9: «Нет расчётных задач…» — не
    задание)."""
    if calc_task_real(a.get("calc_task")) or _has_claim(said, _EDIT_MADE_RX) or _has_claim(said, _FUTURE_RX):
        return False
    if _NO_EDIT_RX.search(_yo(said)):
        return True
    return not shall and not (a.get("edit_location") or "").strip() and not (a.get("correction") or "").strip()


def _ref_keys(item: str) -> tuple[list[str], list[str]]:
    """Ключи названия документа из заявленной ссылки: основы первых двух значимых слов («технологические карты»
    → «технол», «карт») и шифры с цифрами («ПОС1», «117-24/С-ИЭИ»)."""
    codes = [c.lower() for c in re.findall(r"[A-Za-zА-Яа-яЁё]*\d[\w./\-]*", item) if len(c) >= 2]
    stems: list[str] = []
    for w in re.findall(r"[а-яa-z]{3,}", item.lower()):
        if w in _REF_STOP or w.startswith(_REF_GENERIC):
            continue
        stems.append(w[:max(4, min(6, len(w) - 2))])
        if len(stems) == 2:
            break
    return stems, codes


def _unbacked_refs(said: str, shall: str) -> str:
    """Ответ заявляет «дополнено/внесены ссылки на X», а в «стало» нет НИ ОДНОГО из названных документов X
    (Т8, проверка R2, №9) → X; есть хоть один или названия общие («проектная документация») → «»."""
    t = _yo(said)
    sh = _yo(shall).lower()
    for m in _REF_CLAIM_RX.finditer(t):
        w = t[max(0, m.start() - 30): m.start()].lower()
        if _NOT_DONE_BEFORE_RX.search(w.split(" ", 1)[1] if m.start() > 30 and " " in w else w):
            continue                                   # «не внесены ссылки», «будут добавлены ссылки»
        x = (m.group(1) or m.group(2) or "").strip(" ,:")
        if m.group(2) and re.search(r"(?:^|\s)(?:не|будут|будет|быть|могут|может|должны|должен|должна)$", x, re.I):
            continue                                   # «ссылки на ПОС не внесены», «… будут добавлены»
        checkable = backed = False
        for item in re.split(r"\s*[,(]\s*|\s+и\s+|\s+или\s+", x):
            stems, codes = _ref_keys(item)
            if not stems and not codes:
                continue
            checkable = True
            if any(s in sh for s in stems) or any(c in sh for c in codes):
                backed = True
                break
        if checkable and not backed:
            return x[:100]
    return ""


# ЗАМЕЧАНИЕ ТРЕБУЕТ КОНКРЕТНОГО, а «стало» отвечает общими словами (Т8, Б-Т8-1, №42: «Представить конкретную
# информацию о местах повторного использования, обезвреживания…» — «направляются на специализированные
# предприятия для повторного использования и обезвреживания», а ответ: «представлена информация о местах…»).
# Общие слова — не правка, если в той же фразе нет ни названия, ни адреса, ни реквизита
_SPECIFIC_DEMAND_RX = re.compile(r"\bконкретн\w*", re.I)
_GENERIC_PLACE_RX = re.compile(
    r"\b(?:специализированн|лицензированн|сторонн|соответствующ|специальн|профильн)\w*\s+(?:[а-я]+\s+)?"
    r"(?:предприяти|организаци|объект|полигон|площадк|мест|пункт)\w*", re.I)
_NAMED_RX = re.compile(
    r"[«\"]|\b(?:ООО|АО|ПАО|ЗАО|ОАО|ИП|МУП|ГУП|ФГУП|ГБУ|ГКУ|ОГУП|ОГБУ|ИНН|ОГРН|ГРОРО)\b|№|"
    r"\b(?:д|г|ул|пос|пгт|с|дер)\.\s*[А-ЯЁ]|\b(?:[Рр]айон|[Оо]бласт|[Дд]еревн|[Пп]осел)\w*")


def _generic_for_specific(a: dict, shall: str) -> str:
    """Замечание требует конкретного («конкретную информацию о местах…»), а в «стало» на это — общие слова
    («специализированные предприятия») без названия/адреса/реквизита в той же фразе → эти слова; иначе «»."""
    if not _SPECIFIC_DEMAND_RX.search(a.get("remark") or ""):
        return ""
    s = _yo(shall)
    for m in _GENERIC_PLACE_RX.finditer(s):
        st = max(s.rfind(".", 0, m.start()), s.rfind(";", 0, m.start()), s.rfind("\n", 0, m.start())) + 1
        if not _NAMED_RX.search(s[st: m.start()] + _sentence_tail(s, m.start())):
            return m.group(0)[:60]
    return ""


def _draft_answer(ans: str) -> str:
    """Ответ без приставки программы «ПРАВКА НЕ ЗАВЕРШЕНА — …\\nЧерновик ответа: …» (и без её повторов)."""
    s = ans or ""
    while s.startswith(_PREFIX) and _DRAFT_MARK in s:
        s = s.split(_DRAFT_MARK, 1)[1]
    return s


def _has_values(text: str) -> bool:
    """В тексте есть значения: число с единицей, «N ПДК» или число в строке таблицы (реквизиты, номера
    пунктов/таблиц, даты, коды ФККО, годы — не значения)."""
    from .volumes import _mask_not_values, _num_unit_pairs
    m = _mask_not_values(text or "")
    m = re.sub(r"(?<![\d.,])(?:19|20)\d{2}(?![\d.,])", " ", m)
    if any(f for _, f in _num_unit_pairs(m)[1]):
        return True
    if re.search(r"\d+(?:[.,]\d+)?\s*(?:доли|долей)?\s*ПДК", m, re.I):
        return True
    return any(ln.count("|") >= 2 and re.search(r"\d", ln) for ln in m.splitlines())


def _sentence_tail(text: str, start: int) -> str:
    """Предложение от start до точки/«;»/конца строки (точка в числе «2.2.2» — не конец)."""
    m = re.search(r"[;\n]|\.(?!\d)", text[start:])
    return text[start: start + m.start()] if m else text[start:]


def claim_in_text(text: str, calc: bool = False) -> str:
    """ЕДИНЫЙ ДЕТЕКТОР заявлений о сделанной работе (Т9, ревизия кода): тот же, что в плане корректировки,
    docx_writer.claim_in_text. Т8 правил ложные срабатывания (F1, R1) только в docx_writer._claim_text, а block1 держал
    свои регэкспы: на обычном тексте томов 87 ложных «заявлений» против 3, без отрицания («В расчетах также не учтены
    выбросы» → «учтены выбросы»), а от него зависит «ПРАВКА НЕ ЗАВЕРШЕНА». Запас — прежнее имя _claim_text (та же
    сигнатура), если docx_writer ещё старый. calc — замечание расчётное."""
    try:
        from ..output import docx_writer as _dw
    except Exception:  # noqa: BLE001
        return ""
    fn = getattr(_dw, "claim_in_text", None)
    if fn is not None:
        return fn(text, calc=calc) or ""
    old = getattr(_dw, "_claim_text", None)
    return (old(text, calc) or "") if old is not None else ""


def calc_task_real(calc_task) -> bool:
    """«Задание расчётчику» по существу — единое правило docx_writer.calc_task_real (Т9; см. volumes.calc_real)."""
    from .volumes import calc_real
    return calc_real(calc_task)


# «Требуется пересчёт/расчёт» в самом ответе — замечание расчётное и без «Задания расчётчику» (ответ ИИ признаёт, что
# расчёт нужен): «Расчёт выполнен…» без результата в «стало» при таком ответе — заявление о несделанном расчёте
_NEEDS_CALC_RX = re.compile(r"\bтребу\w*\s+(?:[а-я]+\s+){0,2}?(?:перерасчет|пересчет|расчет)", re.I)
# обещание (будущее время глагола правки), а не заявление о сделанном (Т9: №11 «Расчет … будет представлен…», №75
# «будет представлен в таблице 5.10» подписывались «заявление о сделанном»)
_FUT_CLAIM_RX = re.compile(
    r"(?<![а-я])буд(?:ет|ут)\s+(?:[а-я]+\s+){0,2}?(?:представлен|внесен|приведен|дополнен|уточнен|откорректирован|"
    r"скорректирован|актуализирован|пересчитан|включен|добавлен|заменен|выполнен|проведен|произведен|учтен|отражен|"
    r"обновлен)\w*", re.I)


def _promise(fragment: str) -> bool:
    """Фрагмент заявления — обещание: глагол правки в будущем времени, а вне «будет …» сделанного нет."""
    f = _yo(fragment)
    if not _FUT_CLAIM_RX.search(f):
        return False
    rest = _FUT_CLAIM_RX.sub(" ", f)
    return not (_has_claim(rest, _DONE_RX, _CLAIM_MORE_RX) or _has_claim(rest, _EDIT_MADE_RX))


def _calc_context(a: dict, said: str = "") -> bool:
    """Замечание расчётное для детектора заявлений: «Задание расчётчику» по существу или «Требуется пересчёт» в
    самом ответе."""
    return calc_task_real(a.get("calc_task")) or bool(_NEEDS_CALC_RX.search(_yo(said)))


def _shall_service(shall: str, calc: bool = False) -> str:
    """«Стало» — заявление о сделанном / обещание / служебный текст / ссылка на документ вместо текста тома →
    короткое описание с цитатой; иначе «». Заявления — ОДНИМ детектором с планом корректировки (claim_in_text, Т9);
    свои регэкспы block1 «правка документа» / «расчёт выполнен» сняты (на тексте томов они давали 87 ложных).
    «Заявление без самого значения» («Высота источников … принята в соответствии с …») — только при расчётном
    замечании и только если значений нет во ВСЁМ «стало» (Т9: у №28 значения 75/63/8/2/2/50 в «стало» были, а причина
    говорила «без самого значения»; «Количество отходов рассчитано на основании ведомостей…» — обычный текст тома)."""
    if not (shall or "").strip():
        return ""
    s = _yo(shall)
    is_table = sum(1 for ln in s.splitlines() if ln.count("|") >= 2) >= 2
    claim = "" if is_table else claim_in_text(s, calc=calc)
    if claim:
        kind = "обещание без текста правки" if _promise(claim) else "заявление о сделанном"
        return f"{kind} («{claim.strip()[:70]}»)"
    if calc and not _has_values(s):
        m = _SHALL_NOVALUE_RX.search(s)
        if m:
            return f"заявление без самого значения («{m.group(0)[:70]}»)"
    m = _SHALL_FUTURE_RX.search(s)
    if m:
        return f"обещание без текста правки («{m.group(0)[:70]}»)"
    m = _SHALL_STAMP_RX.search(s)
    if m:
        return f"штамп листа («{m.group(0)[:40]}»)"
    m = _SHALL_META_RX.search(s)
    if m:
        return f"служебную пометку («{m.group(0)[:50]}»)"
    for m in _SHALL_DOCS_RX.finditer(s):
        w = s[max(0, m.start() - 30): m.start()].lower()
        if m.start() > 30 and " " in w:
            w = w.split(" ", 1)[1]
        if _NOT_DONE_BEFORE_RX.search(w) or re.search(
                r"(?<![а-я])(?:не|будут|будет)\s+(?:[а-я]+\s+)?(?:заключен|прилага|приложен|оформлен|добавлен)",
                m.group(0), re.I):
            continue                                   # «не приложены», «копии … будут добавлены»
        return f"утверждение о документах («{m.group(0)[:70]}»)"
    return ""


def _is_replacement(a: dict) -> bool:
    """Правка — замена по подтверждённому «было» (общему или во всех правках по томам)."""
    if a.get("was_verified"):
        return True
    eds = [ed for ed in (a.get("volume_edits") or {}).values()
           if isinstance(ed, dict) and (ed.get("edit_shall") or "").strip()]
    return bool(eds) and all(ed.get("was_verified") for ed in eds)


def _novel_in_shall(a: dict) -> list[str]:
    """Ссылки/реквизиты «стало» без источника (unsupported_entities_shall), кроме названных в самом
    замечании или в «было» («Том 1.2» из замечания №15/37 — не выдумка)."""
    ents = [str(x) for x in (a.get("unsupported_entities_shall") or []) if str(x).strip()]
    if not ents:
        return []
    from .volumes import tok_norm
    base = tok_norm((a.get("remark") or "") + " " + (a.get("edit_was") or "") + " " + " ".join(
        str(ed.get("edit_was") or "") for ed in (a.get("volume_edits") or {}).values() if isinstance(ed, dict)))
    return [x for x in ents if tok_norm(x) not in base]


# диапазон пикетажа «км 35+200 – км 41+120» / «ПК 136+50 – 170+47,06»
_PICKET_RANGE_RX = re.compile(
    r"(?:км|пк)\.?\s*\d{1,4}\s*\+\s*\d{1,3}(?:[.,]\d+)?\s*[–—-]\s*(?:(?:км|пк)\.?\s*)?\d{1,4}\s*\+\s*\d{1,3}(?:[.,]\d+)?",
    re.I)


def _num_label_text(label: str, shall: str) -> str:
    """Метка детектора чисел — для причины: пикетаж целиком, а не обломок метров (Т9, №27: «120 (пикетаж км
    41+120)» → «пикетаж км 35+200 – км 41+120», если пикет — конец диапазона в «стало»); однозначное число с
    подписью — подписью («служащих — 2»), без голой цифры, которая в сдаточных помечалась бы у постороннего «2»."""
    from .volumes import _PICKET_LABEL_RX, _LABELLED_TAG, _picket_key, _picket_keys
    lab = str(label)
    pm = _PICKET_LABEL_RX.search(lab)
    if pm:
        key = _picket_key(pm.group(1), pm.group(2))
        for m in _PICKET_RANGE_RX.finditer(shall or ""):
            if key in _picket_keys(m.group(0)):
                return "пикетаж " + re.sub(r"\s+", " ", m.group(0)).strip()
        return lab[pm.start() + 1: -1] if lab.endswith(")") else lab
    lt = _LABELLED_TAG.match(lab)
    if lt:
        return f"{lt.group(2)} — {lt.group(1)}"
    return lab


def _num_labels_text(labels: list, shall: str, limit: int = 6) -> str:
    """Метки чисел для текста причины (_num_label_text), без повторов."""
    return ", ".join(dict.fromkeys(_num_label_text(x, shall) for x in labels[:limit]))


def overclaim_reason(a: dict) -> str:
    """ПРАВКА НЕ ЗАВЕРШЕНА? (Т8, B3) — причина-«что сделать» или «». Ответ/correction/«стало» заявляют о
    сделанном И правка — не готовый текст для тома: «стало» пустое; совпадает с томом (no_change /
    already_in_volume); заглушки «<…>»/«____»; само «стало» — заявление/служебный текст/ссылка/штамп;
    неподтверждённые или расчётные числа (shall_unverified); расчётное замечание (calc_task) — программа не
    считает, «выполнено/пересчитано» ложно; ответ заявляет обновлённые значения, а в «стало» их нет;
    показатель чужого ПК; ссылки без источника; добавляемый текст с числами без источника или при
    «не хватает данных»; заявленных в ответе ссылок на документы в «стало» нет. Будущее время («будет
    внесено/представлено») — только при пустом/служебном «стало». Пояснение без правки («правка не
    требуется») приставку не получает (Т8, проверка F3)."""
    said, shall, service = _said_shall(a)
    claims = _has_claim(said, _DONE_RX, _CLAIM_MORE_RX) or bool(service)
    if not claims and not (_has_claim(said, _FUTURE_RX) and not shall):
        return ""
    if _explanatory(a, (said, shall, service)):
        return ""
    return not_ready_reason(a, _parts=(said, shall, service))


def _explanatory(a: dict, parts: tuple | None = None) -> bool:
    """Ответ — пояснение без правки (_explains_no_edit) при пустом «стало» или «стало» = текст тома."""
    said, shall, service = parts or _said_shall(a)
    return (not shall or bool(a.get("no_change") or a.get("already_in_volume"))) and not service and \
        _explains_no_edit(a, said, shall)


def _said_shall(a: dict) -> tuple[str, str, str]:
    """(ответ без приставки + correction, все проверяемые «стало» ответа, служебность «стало»).
    Т9fix (проверка Y1, №31, 54, 70): «стало» — по volumes.checked_shalls: что уходит в тома, и верхнее поле ИИ, пока
    в тома идёт хоть одна правка ИИ. Верхнее «стало» ИИ, которое в тома не идёт, когда все правки по томам написал
    эксперт, правку не держит (заглушка «<значение>» из него давала «заполнить поля» после правки тома)."""
    from .volumes import checked_shalls
    said = _draft_answer(a.get("answer") or "") + "\n" + (a.get("correction") or "")
    shall = "\n".join(dict.fromkeys(s.strip() for _t, s, _f in checked_shalls(a) if s.strip()))
    return said, shall, _shall_service(shall, calc=_calc_context(a, said))


def not_ready_reason(a: dict, _parts: tuple | None = None) -> str:
    """Правка НЕ готова для тома — причина-«что сделать» (без проверки заявлений ответа); готова — «».
    Нужна перепроверке: приставку, которую программа уже поставила, снимаем только с готовой правки
    (честное «Требуется… будет внесено» при заглушках остаётся с приставкой, как и было).
    «Стало», которое написал эксперт (expert_fields, Т8, проверка F1), — его решение: расчётное замечание,
    его числа и ссылки правку не делают «незавершённой» (пометки чисел и ссылок остаются в сдаточных
    документах); пустое «стало», заглушки, служебный текст, «стало» = том, чужой ПК — по-прежнему причина.
    Т9: «стало» эксперта — ВСЕ «стало», что уходят в тома, включая правки по томам (volumes.expert_shall);
    расчётность — по calc_task_real; числа в причине — с подписью и пикетажем целиком (_num_labels_text)."""
    from .volumes import expert_shall as _expert_shall
    said, shall, service = _parts or _said_shall(a)
    expert_shall = _expert_shall(a)
    if a.get("no_change") or a.get("already_in_volume"):
        return ("составить изменение — «стало» совпадает с текстом тома (правку подготовить вручную или "
                "обосновать, что она не требуется)")
    if not shall:
        return "составить текст правки — «стало» пустое"
    ph = _PLACEHOLDER_RX.search(shall)
    if ph:
        return f"заполнить поля в «стало» («{ph.group(0)[:40]}»)"
    if service:
        return f"заменить в «стало» {service} текстом для тома"
    if a.get("shall_unverified"):
        calc = [str(x) for x in (a.get("calc_numbers") or [])]
        if calc:
            return "выполнить расчёт — в «стало» расчётные значения без расчёта: " + ", ".join(calc[:6])
        nums = [str(x) for x in (a.get("unsupported_numbers") or []) if "расчётное" not in str(x)]
        return "подтвердить числа в «стало» по источникам" + (": " + _num_labels_text(nums, shall) if nums else "")
    if calc_task_real(a.get("calc_task")) and not expert_shall:
        return ("выполнить расчёт по «Заданию расчётчику» — программа расчёт не выполняет, "
                "«выполнено/пересчитано» не подтверждено")
    if _has_claim(said, _VALUES_CLAIM_RX) and not _has_values(shall):
        return "внести в «стало» сами значения — в ответе заявлены обновлённые значения, в «стало» только ссылка"
    refs = _unbacked_refs(said, shall)
    if refs:
        return (f"внести в «стало» ссылки, заявленные в ответе («{refs}»), — в «стало» их нет; "
                "или убрать это заявление из ответа")
    atts = [str(x).strip() for x in (a.get("attachments") or []) if str(x).strip()]
    if atts and _has_claim(said, _DOCS_ADDED_RX):
        # Т9, №43: ответ говорит «добавлены документы …», а они в перечне «что приложить» — у программы их нет
        return ("приложить документы, которые ответ называет добавленными («" + "; ".join(atts[:3])[:160] +
                "»), — у программы их нет; или убрать это заявление из ответа")
    if a.get("foreign_pk_values"):
        return "заменить показатели другого пускового комплекса: " + "; ".join(
            str(x) for x in a["foreign_pk_values"][:2])
    if expert_shall:
        return ""
    gen = _generic_for_specific(a, shall)
    if gen:
        return (f"указать в «стало» конкретные места/организации, которых требует замечание, — в «стало» только "
                f"общие слова («{gen}»)")
    ents = _novel_in_shall(a)
    if ents:
        return "подтвердить источник ссылок/реквизитов в «стало»: " + "; ".join(ents[:4])
    if not _is_replacement(a):
        nums = [str(x) for x in (a.get("unsupported_numbers") or []) if "расчётное" not in str(x)]
        if nums:
            return "подтвердить по источникам числа добавляемого текста: " + _num_labels_text(nums, shall)
        if (a.get("missing_data") or "").strip():
            return "получить недостающие данные"
    return ""


def overclaim_text(a: dict, reason: str) -> str:
    """Ответ с приставкой «ПРАВКА НЕ ЗАВЕРШЕНА — требуется: …» (формат прежний; без повторов приставки)."""
    draft = _draft_answer(a.get("answer") or "")
    md = re.sub(r"\s+", " ", (a.get("missing_data") or "")).strip(" .;")
    md = re.sub(r"(?:раздел\w*|пол[ея])\s+(?:attachments|missing_data|edit_\w+)", "перечень приложений", md, flags=re.I)
    need = reason.strip(" .;") + (f"; не хватает данных: {md}" if md and md.lower() not in reason.lower() else "")
    if len(need) > 400:                       # режем по границе предложения, а не слова
        _cut = max(need[:400].rfind(". "), need[:400].rfind("; "))
        need = need[:_cut] if _cut > 120 else need[:400].rsplit(" ", 1)[0] + "…"
    loc = (a.get("edit_location") or "место уточнить")[:160]
    return f"{_PREFIX} — требуется: {need}. После получения данных правка вносится в: {loc}.\n{_DRAFT_MARK}{draft}"


def ready_state(a: dict) -> dict:
    """ЕДИНАЯ ПОДПИСЬ «правка не завершена» (Т9, для answers_table и сервера): {incomplete, reason, prefix}.
    prefix — в ответе стоит приставка «ПРАВКА НЕ ЗАВЕРШЕНА» (answer_overclaims; её ведёт recheck_overclaim), reason —
    её причина (overclaim_reason, сохранённая перепроверкой, или пересчитанная). Без приставки правка тоже не завершена,
    если: «Задание расчётчику» по существу (calc_task_real), а «стало» писал не эксперт; в «стало» числа без источника
    при «Требуется…» или расчётные числа до расчёта (shall_unverified); в «стало»/описании правки поля «____»/«<…>».
    Тогда reason — что сделать (not_ready_reason), чтобы подпись «НЕ ЗАВЕРШЕНА» не отсылала к ответу без причины
    (Т9: у 11 ответов «Правка в ПМООС (НЕ ЗАВЕРШЕНА — см. ответ)», а в ответе приставки нет). Статус ответа здесь не
    учитывается (отклонённый — решает вызывающий)."""
    from .volumes import checked_shalls, expert_shall as _expert_shall
    if a.get("answer_overclaims"):
        reason = str(a.get("overclaim_reason") or "").strip() or not_ready_reason(a) or "см. ответ"
        return {"incomplete": True, "reason": reason, "prefix": True}
    calc = calc_task_real(a.get("calc_task")) and not _expert_shall(a)
    # Т9fix: «стало» — проверяемые (checked_shalls), без верхнего поля ИИ, которое в тома не идёт (№31, 54)
    edit = "\n".join([s for _t, s, _f in checked_shalls(a)] + [str(a.get("correction") or "")]).strip()
    ph = _PLACEHOLDER_RX.search(edit) if edit else None
    if not (calc or (edit and (a.get("shall_unverified") or ph))):
        return {"incomplete": False, "reason": "", "prefix": False}
    reason = not_ready_reason(a)
    if not reason and ph:
        reason = f"заполнить поля в описании правки («{ph.group(0)[:40]}»)"
    if calc and (not reason or reason.startswith("выполнить расчёт по «Заданию")):
        # ответ о сделанном расчёте не заявлял (приставки нет) — «выполнено не подтверждено» тут не к месту
        reason = ("выполнить расчёт по «Заданию расчётчику» — программа расчёт не выполняет, «стало» до расчёта "
                  "в том не вносится")
    return {"incomplete": True, "reason": reason or "проверить правку", "prefix": False}


def _ws(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _expert_answer(a: dict) -> bool:
    """Текст ответа — эксперта: правил его в форме (expert_fields; правленный до v0.56 — status «edited» без
    списка) или дал СВОЙ текст решения (user_answer ≠ answer): приставку не трогаем. user_answer, равный
    answer, — копия, которую edit_answer пишет при ЛЮБОЙ правке (Т8, проверка F1: эксперт поправил только
    «стало» — ответ остался ответом ИИ, и приставка «ПРАВКА НЕ ЗАВЕРШЕНА» с устаревшей причиной оставалась
    навсегда)."""
    from .volumes import _expert_field
    if _expert_field(a, "answer"):
        return True
    ua = _ws(a.get("user_answer"))
    return bool(ua) and ua != _ws(a.get("answer"))


def recheck_overclaim(a: dict) -> bool:
    """Перепроверка «ПРАВКА НЕ ЗАВЕРШЕНА» без ИИ (Т8, B1(3) + B3); True — что-то изменилось.
    Ответ ЭКСПЕРТА: новую приставку в его текст не ставим; флаг = есть ли приставка в его тексте (убрал
    приставку — флаг снят). Но приставку ПРОГРАММЫ (её формат «ПРАВКА НЕ ЗАВЕРШЕНА — …\\nЧерновик ответа: …»),
    которую эксперт при правке оставил, программа ведёт сама (Т8, доработка 13.11): причины больше нет —
    снимает, остаётся «Черновик ответа» эксперта; причина ещё есть — обновляет её текст (иначе «…«стало»
    пустое» висело после того, как эксперт заполнил «стало», навсегда). Ответ ИИ: правило overclaim_reason —
    приставка ставится (без повтора, с актуальной причиной); уже стоящая снимается только с ГОТОВОЙ правки
    (например, «уже есть в томе» оказалось ложным, Т8, B2), а у честного «Требуется… будет внесено» при
    заглушках остаётся."""
    if a.get("needs_ai"):
        return False
    ans = a.get("answer") or ""
    before = (bool(a.get("answer_overclaims")), ans, a.get("overclaim_reason"), a.get("confidence"),
              a.get("user_answer"))
    if _expert_answer(a):
        ua = a.get("user_answer") or ""
        own_ua = bool(_ws(ua)) and _ws(ua) != _ws(ans)          # свой текст решения эксперта (печатается он)
        fld = "user_answer" if own_ua else "answer"
        txt = str(a.get(fld) or "")
        if txt.startswith(_PREFIX) and _DRAFT_MARK in txt:
            b = dict(a, answer=txt)                             # правило — по тексту эксперта с его черновиком
            reason = overclaim_reason(b) or ("" if _explanatory(b) else not_ready_reason(b))
            new_txt = overclaim_text(b, reason) if reason else _draft_answer(txt)
            a[fld] = new_txt
            if not own_ua and ua and _ws(ua) == _ws(ans):
                a["user_answer"] = new_txt                      # копия ответа — вслед за ответом
            a["answer_overclaims"] = bool(reason)
            if reason:
                a["overclaim_reason"] = reason
                if a.get("confidence") != "low":
                    a["confidence"] = "low"
            else:
                a.pop("overclaim_reason", None)
        else:
            a["answer_overclaims"] = txt.startswith(_PREFIX)
            if not a["answer_overclaims"]:
                a.pop("overclaim_reason", None)
    else:
        reason = overclaim_reason(a)
        if not reason and ans.startswith(_PREFIX) and not _explanatory(a):
            reason = not_ready_reason(a)               # приставка уже стоит, а правка всё ещё не готова
        if reason:
            a["answer"] = overclaim_text(a, reason)
            a["answer_overclaims"] = True
            a["overclaim_reason"] = reason
            if a.get("confidence") != "low":
                a["confidence"] = "low"
        elif ans.startswith(_PREFIX) and _draft_answer(ans) == ans:
            a["answer_overclaims"] = True              # приставка без черновика — снять нечем, флаг по тексту
        else:
            a["answer"] = _draft_answer(ans)
            a["answer_overclaims"] = False
            a.pop("overclaim_reason", None)
        # копия ответа в user_answer (её пишет edit_answer, по ней печатаются сдаточные документы) — вслед за
        # ответом, иначе в таблицу ушла бы старая приставка (Т8, проверка F1)
        if a.get("user_answer") and _ws(a.get("user_answer")) == _ws(ans):
            a["user_answer"] = a.get("answer") or ""
    return before != (bool(a.get("answer_overclaims")), a.get("answer") or "", a.get("overclaim_reason"),
                      a.get("confidence"), a.get("user_answer"))


# тема замечания → прицельный запрос; разделы None = искать в томе-адресате (его приложения).
# v0.58 (Т9/Т11, «данные есть в базе, но не доходят»): словарь запросов — словами самих ведомостей («Снос зелёных
# насаждений, валка деревьев, стволов» — в ТКР.АД-ВР1 нет слова «вырубка»; «монтаж светодиодного светильника» —
# в ТКР.НО.ВР), ЛОС ищутся и в ПОС (ЛОС ПК 2 — ПОС 5.1.2, стр. 25, №45), добавлена интенсивность движения (№10, 32, 55)
_TOPIC_SOURCES: list[tuple[Any, str, str, list[str] | None]] = [
    (re.compile(r"высот\w*\s+источник|газовоздушн|\bГВС\b|параметр\w*\s+(?:источник|выброс)|диаметр\w*\s+усть", re.I),
     "Параметры источников выбросов: номер ИЗА, высота, диаметр устья, объём и температура газовоздушной смеси",
     "параметры источников выбросов", None),
    (re.compile(r"рассеиван|приземн\w*\s+концентрац|УПРЗА|расч[её]тн\w*\s+точк", re.I),
     "Результаты расчёта рассеивания: максимальные приземные концентрации в расчётных точках, доли ПДК",
     "расчёт рассеивания", None),
    (re.compile(r"\bшум|акустич|уров\w+\s+звук", re.I),
     "Расчёт шума: источники шума, уровни звука, расчётные точки, эквивалентный и максимальный уровень, дБА",
     "расчёт шума", None),
    (re.compile(r"деревь|вырубк|зел[её]н\w*\s+насажден|древесн|корчев", re.I),
     "Ведомость объёмов работ: снос зелёных насаждений, вырубка, валка деревьев, количество стволов по диаметрам, "
     "корчёвка пней, итого стволов",
     "вырубка деревьев", ["TKR", "PPO", "POS", "PZU"]),
    (re.compile(r"светильник|освещени|\bламп", re.I),
     "Наружное освещение: ведомость объёмов работ и спецификация — монтаж светодиодных светильников, марка "
     "светильника, количество, шт, опоры",
     "наружное освещение", ["TKR", "IOS_ES", "IOS"]),
    (re.compile(r"очистн\w*\s+сооружен|\bЛОС\b|поверхностн\w*\s+сток|ливнев", re.I),
     "Локальные очистные сооружения поверхностного стока: марка, производительность, расход, степень очистки",
     "очистные сооружения", ["TKR", "IOS_VK", "IOS_NVK", "IOS", "POS"]),
    (re.compile(r"отход\w*[^.]{0,80}(?:количеств|объ[её]м|расч[её]т|норматив)|(?:количеств|объ[её]м)\w*[^.]{0,40}отход", re.I),
     "Ведомость объёмов работ: демонтаж, разборка покрытия, объёмы материалов и отходов, потери материалов",
     "объёмы работ и отходов", ["POS", "TKR", "SM"]),
    (re.compile(r"численност|количеств\w*\s+(?:работающ|строител|рабочих)", re.I),
     "Потребность в кадрах: максимальная численность работающих, рабочие, ИТР, служащие, МОП",
     "численность работающих", ["POS"]),
    (re.compile(r"интенсивност\w*\s+(?:движени|автотранспорт|транспорт)", re.I),
     "Интенсивность движения автотранспорта: существующая и перспективная, автомобилей в сутки, авт/сут, "
     "доля грузовых, расчётный год",
     "интенсивность движения", ["TKR"]),
]

# Якоря замечания для прицельного запроса (v0.58): номера ИЗА («№ 5501»), сокращения объекта («ДЭС», «ЛОС») и период —
# общий запрос «параметры источников выбросов» приносил шапки расчёта эксплуатации (6.1 стр. 288/249) вместо строк
# ДЭС 5501–5503 периода реконструкции (№12, 34, 57)
_ANCHOR_STOP = {"РФ", "ПП", "ООС", "ПД", "ТКР", "ПОС", "ИЭИ", "ИГМИ", "ИГИ", "ИГДИ", "ИРД", "ГОСТ", "СП", "ФЗ", "НИИ",
                "ЦГМС", "МООС", "ПМООС", "СЭЗ", "ГРРО", "ООО", "АО", "ВР", "СО", "АД", "НО", "НК", "ПДК", "МРР",
                "ИЗА", "ПК", "СЗЗ", "ОВОС", "ГрК", "III", "II", "IV", "VI", "ТУ", "СНиП", "СН", "РД"}


def _remark_anchors(text: str) -> str:
    t = text or ""
    nums = list(dict.fromkeys(re.findall(r"№\s*(\d{4})(?!\d)", t)))[:6]
    abbr = [w for w in dict.fromkeys(re.findall(r"(?<![А-Яа-яЁёA-Za-z])([А-ЯЁ]{2,4})(?![А-Яа-яЁёA-Za-z])", t))
            if w not in _ANCHOR_STOP][:4]
    per = re.search(r"период\w*\s+(реконструкци|строительств|эксплуатаци)\w*", t, re.I)
    return " ".join((["ИЗА " + " ".join(nums)] if nums else []) + abbr + ([per.group(0)] if per else [])).strip()


_TAG_VOL = "ТОМ-АДРЕСАТ"
_TAG_APP = "ПРИЛОЖЕНИЕ"


def _tag(h: dict) -> str:
    return str((h.get("payload") or {}).get("_tag") or "")


def _select_context(hits: list[dict], top_k: int = 8, *, min_general: int = 3,
                    targeted_max: int = 8) -> list[dict]:
    """ФРАГМЕНТЫ КОНТЕКСТА ОТВЕТА (v0.58): фрагменты тома-адресата (для «было») — СВОЙ бюджет, прицельные
    (ДОЗАГРУЖЕНО, ПРИЛОЖЕНИЕ, ОСНОВАНИЕ, ПО ТЕМЕ — до targeted_max) идут все, общий поиск — не меньше min_general.
    Раньше лимит top_k = 8 был общим: у замечаний к трём томам 8 из 8 мест занимал ТОМ-АДРЕСАТ (№1, 5, 70–75 — ни
    одного источника), у остальных прицельные и общие делили 5 мест (Т11 п. 3: «данные есть в базе, но не доходят»).
    Порядок: догруженное, том-адресат, приложения, основание, тема, общий поиск. Повтор того же чанка отбрасывается;
    чанк внутри склейки «страницами» (приложение, лист — wide, видна почти целиком) — тоже. Внутри обычной склейки
    соседей/таблицы — нет: её окно показывает лишь часть (замер на 30 замечаниях: так терялись таблицы ИЭИ стр. 444/445,
    ТКР.НК стр. 72, на которые ИИ опирался в прогоне 6)."""
    seen: set[str] = set()
    out_d, out_v, out_t, out_g = [], [], [], []
    order = sorted(range(len(hits)), key=lambda i: (
        0 if _tag(hits[i]).startswith("ДОЗАГРУЖЕНО") else 2 if _tag(hits[i]).startswith(_TAG_VOL) else
        1 if _tag(hits[i]).startswith(_TAG_APP) else 3 if _tag(hits[i]) else 4, i))
    for i in order:
        h = hits[i]
        if str(h.get("id")) in seen:
            continue
        seen.add(str(h.get("id")))
        if h.get("wide"):
            seen.update(str(x) for x in (h.get("expanded_from") or []))
        tg = _tag(h)
        if tg.startswith("ДОЗАГРУЖЕНО"):
            out_d.append(h)
        elif tg.startswith(_TAG_VOL):
            out_v.append(h)
        elif tg:
            out_t.append(h)
        else:
            out_g.append(h)
    out_t = out_t[:max(0, targeted_max)]
    n_src = max(int(top_k), len(out_d) + len(out_t) + int(min_general))
    rest = max(0, n_src - len(out_d) - len(out_t))
    # порядок в промпте прежний: догруженное, том-адресат, прицельные, общий поиск
    return out_d + out_v + out_t + out_g[:rest]


def _fit_budget(sel: list[dict], budget: int, *, max_chars: int = 3000, table_chars: int | None = None,
                min_general: int = 3) -> list[dict]:
    """Общий объём контекста (v0.58): сверх budget знаков снимаются последние фрагменты общего поиска (не меньше
    min_general). Замер на ОПОЧКЕ: у замечаний к трём томам 9 фрагментов тома-адресата + 8 общих давали до 78 тыс.
    знаков промпта; прицельные и том-адресат не трогаются."""
    if not budget or budget <= 0:
        return sel
    tc = int(table_chars or 2 * max_chars)

    def _len(h: dict) -> int:
        pl = h.get("payload") or {}
        wide = bool(pl.get("is_table")) or int(h.get("table_chunks") or 0) >= 2 or bool(h.get("wide"))
        return min(len(h.get("text") or ""), tc if wide else max_chars) + 150
    out = list(sel)
    total = sum(_len(h) for h in out)
    n_gen = sum(1 for h in out if not _tag(h))
    i = len(out) - 1
    while total > budget and n_gen > min_general and i >= 0:
        if not _tag(out[i]):
            total -= _len(out[i])
            out.pop(i)
            n_gen -= 1
        i -= 1
    return out


def _was_fits_shall(was: str, shall: str) -> bool:
    """«Стало» — правка ЭТОЙ цитаты: заметное сходство (≥ 0,5) либо цитата целиком входит
    в «стало»; markdown-таблица против одной фразы — не подходит."""
    import difflib
    from .volumes import normalize
    w, s = normalize(was), normalize(shall)
    if not w or not s:
        return False
    if s.count("|") >= 4 and w.count("|") < 2:
        return False
    if w in s:
        return True
    if len(s) > 4 * len(w) or len(w) > 4 * len(s):
        return False
    return difflib.SequenceMatcher(None, w, s, autojunk=False).ratio() >= 0.5


def _sys_for(target: str, scope_text: str | None = None) -> str:
    """scope_text — замечание + найденные фрагменты: справка об устаревших
    нормативах даётся только по документам, которые там названы."""
    from ..ingest.sections import target_name
    base = _SYS_TMPL.format(target=target_name(target))
    try:
        from .volumes import normatives_block
        nb = normatives_block(scope_text=scope_text)
    except Exception:  # noqa: BLE001
        nb = ""
    if nb:
        base += ("\n\nУСТАРЕВШИЕ НОРМАТИВЫ, названные в замечании или в томе (не называть их "
                 "актуальными; в «стало» ставить действующие):\n" + nb +
                 "\nФразы «в актуальной/действующей редакции» без номера и даты документа запрещены."
                 "\nНе ссылайся на нормативный документ, если его нет ни в замечании, ни во фрагментах.")
    return base

_USER_TMPL = (
    "ЗАМЕЧАНИЕ ЭКСПЕРТА №{num}:\n«{remark}»\n\n"
    "{volumes_block}"
    "НАЙДЕННЫЕ ФРАГМЕНТЫ ПРОЕКТНОЙ ДОКУМЕНТАЦИИ (источники; фрагменты с меткой "
    "{{ТОМ-АДРЕСАТ …}} — из самого тома, который правим: ТОЛЬКО для дословной цитаты edit_was, "
    "ФАКТЫ и ЧИСЛА для «стало» из него не брать (в нём и есть ошибки, на которые указал эксперт); "
    "{{ПРИЛОЖЕНИЕ N тома …}} — приложение тома-адресата, названное в адресе замечания: в нём место правки "
    "(цитата edit_was) и/или исходные данные тома, на которые ссылается замечание («согласно приложению 3.1» — "
    "значения бери оттуда со ссылкой на приложение); {{ОСНОВАНИЕ …}} — из тома (листа), названного в "
    "замечании; {{ПО ТЕМЕ: …}} — прицельно найденные по теме замечания таблицы и ведомости: числа для "
    "правки бери в первую очередь из них; {{ДОЗАГРУЖЕНО для №N}} — документ, который эксперт добавил "
    "специально по этому замечанию: используй его обязательно):\n{context}\n\n"
    "ПРАВИЛА (нарушение = брак):\n"
    "1) edit_was — ТОЛЬКО дословная копия фрагмента с меткой {{ТОМ-АДРЕСАТ}} или {{ПРИЛОЖЕНИЕ …}} (без "
    "пересказа и без текста замечания); если такого фрагмента нет — оставь edit_was "
    "пустым и напиши в missing_data, какой пункт тома нужен.\n"
    "2) Реквизиты (номера лицензий/договоров/писем/справок, названия организаций, "
    "даты, марки оборудования) — ТОЛЬКО из фрагментов; иначе плейсхолдер «№ ___ от "
    "___» и документ в attachments.\n"
    "3) Если замечание требует документ/пересчёт, которых нет в фрагментах (договор, "
    "лицензия, справка ЦГМС, СЭЗ, отчёт, согласование, расчёт в УПРЗА/акустике) — "
    "ответ начинается со слов «Требуется:» с перечнем, что запросить/пересчитать; "
    "не пиши «представлен/приложен/выполнен».\n"
    "4) Числа по пусковым комплексам — только из паспорта проекта и фрагментов того "
    "же ПК; числа другого ПК в том не переносить; при РАСХОЖДЕНИИ источников — "
    "назвать оба значения и какое принято.\n"
    "6) Если данных нет («Требуется…»), в edit_shall — только формулировка с "
    "плейсхолдерами «<значение по …>» без придуманных чисел, кодов и организаций.\n"
    "7) edit_shall не должен повторять edit_was без изменений; если «было» найдено, "
    "edit_shall обязателен.\n"
    "5) edit_location — существующий пункт/таблица тома-адресата (как во фрагментах).\n\n"
    "Сформируй ответ строго в формате JSON:\n"
    "{{\n"
    '  "answer": "текст ответа эксперту (что сделано/уточнено в ПМООС)",\n'
    '  "correction": "краткая суть правки одной фразой",\n'
    '  "edit_location": "ТОЧНЫЙ адрес правки: том, раздел, пункт, таблица/рисунок '
    '(например: Том 6.1, п. 2.1.4, Таблица 2.3). Если адрес не следует из '
    'источников — пустая строка",\n'
    '  "edit_was": "как написано СЕЙЧАС — дословная цитата или близкий пересказ '
    'фрагмента, который надо заменить (пусто, если текста ещё нет и его надо '
    'ДОБАВИТЬ)",\n'
    '  "edit_shall": "как должно быть — ГОТОВЫЙ текст для вставки в том, с '
    'конкретными значениями/ссылками, а не описание задачи",\n'
    '  "attachments": ["какие документы приложить/получить: точное название и '
    'кто выдаёт, напр. «Справка Псковского ЦГМС о фоновых концентрациях»"],\n'
    '  "used_sources": [номера фрагментов, реально использованных, напр. [1,3]],\n'
    '  "confidence": "high|medium|low",\n'
    '  "missing_data": "какие ИСХОДНЫЕ ДАННЫЕ отсутствуют в документации '
    '(конкретно: что за данные и в каком томе/разделе их не хватает); пусто, '
    'если всё есть",\n'
    '  "volume_edits": {{"6.1": {{"edit_location": "…", "edit_was": "…", '
    '"edit_shall": "…"}}, "6.2": {{…}}}} — ТОЛЬКО если томов-адресатов несколько: '
    'правка ДЛЯ КАЖДОГО тома со своими числами; иначе пустой объект {{}}\n'
    "}}\n"
    "ВАЖНО: edit_was/edit_shall — это то, что инженер скопирует в том, поэтому "
    "пиши формулировками документа, а не «необходимо уточнить». "
    "Верни ТОЛЬКО JSON."
)


def _center_snippet(text: str, max_chars: int, anchor: str = "", pos: int | None = None) -> str:
    """Обрезка вокруг НАЙДЕННОГО места, а не «первые N символов».

    Находка аудита: обрезка до 900 символов применялась ПОСЛЕ склейки соседних
    чанков и таблиц — в запрос уходило начало соседнего фрагмента, а сама
    находка (например строка «ИТОГО: 12,345 т/год») в контекст не попадала.
    v0.58: pos — где в склейке сам найденный чанк (hybrid.expand_hits → hit_offset); anchor важнее."""
    text = text or ""
    if len(text) <= max_chars:
        return text
    p = text.find(anchor) if anchor else -1
    if p < 0:
        p = pos if isinstance(pos, int) and 0 <= pos < len(text) else 0
    start = max(0, min(p - max_chars // 3, len(text) - max_chars))
    out = text[start:start + max_chars]
    return ("…" if start else "") + out + ("…" if start + max_chars < len(text) else "")


def _format_context(hits: list[dict], limit: int = 8,
                    max_chars: int = 3000, table_chars: int | None = None) -> tuple[str, list[dict]]:
    """table_chars (v0.58) — окно фрагмента-таблицы: таблица (склейка табличных чанков) показывается до конца,
    если влезает в table_chars (по умолчанию 2 × max_chars), иначе — окно вокруг найденной строки (Т11: «Итого
    стволов: 106», количества FREGAT LED 58/10/18 в конце ведомостей в окно 3000 знаков от начала не входили)."""
    table_chars = int(table_chars or 2 * max_chars)
    lines, srcs = [], []
    for i, h in enumerate(hits[:limit], 1):
        pl = h.get("payload", {})
        loc = pl.get("loc", "")
        file = pl.get("file", "")
        sec = pl.get("section", "")
        # 3000 символов вместо 900: окно моделей — десятки тысяч токенов, а
        # таблица выбросов со склеенным заголовком в 900 символов не влезала
        is_tab = bool(pl.get("is_table")) or int(h.get("table_chunks") or 0) >= 2 or bool(h.get("wide"))
        snippet = _center_snippet(h.get("text", "") or "", table_chars if is_tab else max_chars,
                                  (pl.get("match") or ""), pos=h.get("hit_offset"))
        tag = pl.get("_tag") or ""
        lines.append(f"[{i}] {('{' + tag + '} ') if tag else ''}(раздел: {sec}; файл: {file}; место: {loc})\n{snippet}")
        srcs.append({"n": i, "file": file, "loc": loc, "section": sec, "tag": tag,
                     "score": round(float(h.get("rerank_score", h.get("rrf_score", h.get("score", 0.0)))), 4),
                     "snippet": snippet[:300]})
    return "\n\n".join(lines), srcs


def _process(raw: str) -> dict:
    data = extract_json_safe(raw, expect="object") or {}
    if not isinstance(data, dict):
        data = {}
    return data


# №10-6: категории замечаний для систематизации в М4
CATEGORIES = ["Перерасчёт", "Нормативы", "Доп. документы", "Ввести данные",
              "Правка по источникам"]


_CALC_RX = re.compile(
    r"(?:количеств\w*|объ[её]м\w*|масс\w*)\s+(?:[а-яё]+[,\s]+){0,5}?(?:отход|лом\w*\s)|"
    r"образовани\w*\s+(?:[а-яё]+[,\s]+){0,5}?(?:отход|лом\w*\s)|"
    r"\bотход\w*\s+от\s+(?:работ|вырубк|установк|уборк|эксплуатац|освещени|очистн)|вид\w*\s+и\s+количеств\w*|"
    r"количеств\w*\s+(?:вырубаем\w*|деревьев|светильник\w*|ламп)|"
    r"концентрац\w*[^.]{0,80}?сток|сток\w*[^.]{0,80}?концентрац|очистк\w*[^.]{0,160}?до\s+норматив", re.I)


# ОБОСНОВАТЬ ПРИНЯТЫЕ ЗНАЧЕНИЯ — не перерасчёт (Т8, B4: №10/32/55 «Обосновать принятую для источников
# выбросов и уровня шумового воздействия … интенсивность движения», №16/38 «Обосновать расчётные значения
# количества образования лома…» уходили в «Перерасчёт» по словам «шумового»/«количества … лома»; по эталону
# это пояснение по данным проекта). «Обосновать возможность очистки … до норматива» (№3) — не про принятые
# значения: там нужен расчёт эффективности очистки
_JUSTIFY_RX = re.compile(
    r"\b(?:обосновать|пояснить|подтвердить)\s+(?:[а-яё]+\s+){0,2}?"
    r"(?:принят\w*|расч[её]тн\w*\s+значени\w*|значени\w*|величин\w*|показател\w*|исходн\w*\s+данн\w*)", re.I)
# требование ИЗМЕНИТЬ значения или выполнить расчёт — тогда перерасчёт, даже если рядом «обосновать»
# (№70: «Уточнить или обосновать принятые … расходы асфальтобетона»)
_CHANGE_RX = re.compile(
    r"\b(?:уточн\w*|откоррект\w*|скоррект\w*|корректир\w*|пересчит\w*|перерасч\w*|привести|исправ\w*|"
    r"заменить|учесть|прин[яи]ть|определить|(?:выполнить|представить|провести|произвести|повторить)\s+"
    r"(?:[а-яё]+\s+){0,2}?(?:расч[её]т|пересч[её]т)\w*)", re.I)
# ПОДТВЕРДИТЬ/ОБОСНОВАТЬ РАСЧЁТОМ — требуют расчёт (Т8, проверка R5: «Подтвердить расчётом размер
# санитарно-защитной зоны» уходило в «Правку по источникам»). «Обосновать принятую в расчёте рассеивания
# высоту источников» — обоснование принятого значения, не расчёт: «расчёт» там не средство («расчётом»)
_CALC_DEMAND_RX = re.compile(
    r"\b(?:подтвердить|обосновать)\s+(?:[а-яё]+\s+)?расч[её]т(?:ом|ами)\b|\bподтвердить\s+расч[её]т(?:ы)?\b", re.I)
# документ требуют в ТОМ ЖЕ предложении, где расчётные слова («Представить паспорта отходов и
# сведения о количестве отходов») — это документы; «Представить расчёт …» — расчёт
_DOC_DEMAND_RX = re.compile(r"\b(?:приложить|представить|предоставить)\b", re.I)
_DOC_CALC_RX = re.compile(r"\b(?:приложить|представить|предоставить)\s+(?:[а-яё]+\s+){0,2}?(?:расч[её]т|пересч[её]т)", re.I)


def _calc_by_sentence(t: str) -> bool:
    """Расчётные формы слов (_CALC_RX) — в предложении, которое НЕ требует документ (Т8, B4: №3 — первое
    предложение «Обосновать возможность очистки … до норматива» расчётное, а «Представить СЭЗ…» стоит
    в другом предложении; запрет «представить» по всему замечанию относил его к «Доп. документы»)."""
    for s in re.split(r"(?<=[.;!?])\s+", t):
        if _CALC_RX.search(s) and (not _DOC_DEMAND_RX.search(s) or _DOC_CALC_RX.search(s)):
            return True
    return False


def _classify_remark(text: str) -> str:
    """Детерминированная классификация замечания по типу требуемого действия."""
    t = (text or "").lower()

    def has(*ws: str) -> bool:
        return any(w in t for w in ws)

    if _CALC_DEMAND_RX.search(t):
        return "Перерасчёт"                         # «подтвердить/обосновать расчётом» — нужен расчёт (R5)
    if _JUSTIFY_RX.search(t) and not _CHANGE_RX.search(t):
        # только обоснование принятых значений (без требования изменить/пересчитать) — пояснение по
        # данным проекта; документы — если их требуют
        if has("приложить", "представить", "предоставить", "лиценз", "договор", "справк", "письм",
               "протокол", "сертификат", "выписк", "согласован", "заключени"):
            return "Доп. документы"
        return "Правка по источникам"
    if has("перерасч", "пересчит", "упрза", "рассеиван", "высот источник", "высоты источник",
           "объем газовоздушн", "объём газовоздушн", "акустическ", "шумов", " шум", "уровн звук", "дба"):
        return "Перерасчёт"
    # ревью Opus 27.09: расчёт платы и количества отходов — тоже расчётные
    if has("плат") and has("ставк", "расч", "исчисл", "коэффициент"):
        return "Перерасчёт"
    if has("количеств отход", "объем отход", "объём отход", "норматив образован", "образован отход") and \
            has("расч", "уточн", "откоррект", "привести"):
        return "Перерасчёт"
    # по формам слов (приёмка Т7: «количество образования отходов», «учесть образование отходов»,
    # «вид и количество отходов», концентрации поверхностного стока уходили в «Нормативы»/«Правку
    # по источникам» без задания расчётчику — №2, 3, 17, 18, 22, 39, 40, 41, 45, 61, 63, 75)
    if _calc_by_sentence(t):
        return "Перерасчёт"
    if has("расчёт", "расчет") and has("уточн", "выполн", "привести",
                                        "откоррект", "провести", "повтор"):
        return "Перерасчёт"
    # документы — РАНЬШЕ нормативов (проверка 15.09: 31 замечание про договоры/
    # справки/СЭЗ уходило в «Нормативы» из-за слов «в соответствии с требованиями»)
    if has("приложить", "представить", "предоставить", "лиценз", "договор", "справк",
           "письм", "протокол", "паспорт отход", "сертификат", "выписк", "согласован",
           "санитарно-эпидемиологическ", "сэз", "заключени", "отчет по", "отчёт по",
           "актуальн", "неактуальн", "устаревш"):
        return "Доп. документы"
    if has("гост", "санпин", "снип", "гн 2", "сп 2", "сп 5", "норматив", "методик",
           "приказ", "постановлен", "-фз", "фз-", "в соответствии с требованиями"):
        return "Нормативы"
    if has("указать", "заполнить", "внести данные", "привести данные", "добавить данные",
           "отсутствуют данные", "не указан", "не приведен", "не приведён", "не представлены данные"):
        return "Ввести данные"
    return "Правка по источникам"


# шаблонное «Задание расчётчику», которое ставит классификатор (а не ИИ), когда ИИ поле не заполнил
CALC_TASK_TEMPLATE = "Требуется расчёт по замечанию: "


def recheck_category(a: dict) -> str:
    """Т9 (приёмка Т9-А, классификатор): перепроверка без ИИ пересчитывает категорию замечания по текущему
    _classify_remark — исправленный классификатор не доходил до готовых ответов (на данных 33 из 34 расчётных и 6
    лишних, в коде — 34 из 34 и 1 лишний). Категорию, которой нет в списке программы (пришла из файла замечаний),
    не трогаем. Шаблонное задание классификатора (CALC_TASK_TEMPLATE) снимается вместе с расчётными числами, если
    замечание больше не «Перерасчёт»; ставится, если замечание стало «Перерасчёт», а задания нет. Задание, которое
    ИИ написал по существу, не трогаем. → «» — ничего; «cat» — сменилась только категория; «set» — задание
    поставлено; «dropped» — задание снято."""
    cat = a.get("category")
    remark = a.get("remark") or ""
    if cat is None or (cat and cat not in CATEGORIES) or not remark.strip():
        return ""
    new = _classify_remark(remark)
    state = ""
    if new != cat:
        a["category"] = new
        state = "cat"
    ct = str(a.get("calc_task") or "").strip()
    if new != "Перерасчёт" and ct.startswith(CALC_TASK_TEMPLATE.strip()):
        a["calc_task"] = ""
        a["calc_numbers"] = []
        a["unsupported_numbers"] = [x for x in (a.get("unsupported_numbers") or [])
                                    if "расчётное значение без расчёта" not in str(x)]
        return "dropped"
    if new == "Перерасчёт" and not ct:
        a["calc_task"] = CALC_TASK_TEMPLATE + remark[:300]
        return "set"
    return state


_CONF_VALUES = {"high", "medium", "low"}
_CONF_MAP = {"высокая": "high", "средняя": "medium", "низкая": "low",
             "high": "high", "medium": "medium", "med": "medium", "low": "low"}


def _as_text(v) -> str:
    """Поле ответа ИИ как текст: объект или список (ИИ иногда возвращает {'текст': …, 'отходы': …})
    — значения через перевод строки, без Python-разметки (приёмка Т7, 6.1 №20: «стало» = repr словаря)."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, dict):
        return "\n".join(t for t in (_as_text(x) for x in v.values()) if t)
    if isinstance(v, (list, tuple)):
        return "\n".join(t for t in (_as_text(x) for x in v) if t)
    return str(v).strip()


def _normalize_answer(data: dict) -> dict:
    """Валидация/нормализация схемы ответа ИИ (устойчивость к вольностям модели):
    непустые строковые поля, confidence из фиксированного набора, used_sources → int."""
    if not isinstance(data, dict):
        return {"answer": "", "correction": "", "missing_data": "",
                "confidence": "low", "used_sources": []}
    out = dict(data)
    # edit_location/was/shall — структурированная правка «где / было / стало»
    # (жалоба пользователя: «не понятно, что на что менять»)
    for key in ("answer", "correction", "missing_data",
                "edit_location", "edit_was", "edit_shall"):
        v = out.get(key)
        out[key] = _as_text(v)
    att = out.get("attachments")
    if isinstance(att, str):
        att = [x.strip() for x in att.split(";") if x.strip()]
    out["attachments"] = [_as_text(x) for x in att if _as_text(x)] \
        if isinstance(att, list) else []
    c = str(out.get("confidence", "") or "").strip().lower()
    c = _CONF_MAP.get(c, c)
    out["confidence"] = c if c in _CONF_VALUES else ("low" if not out.get("answer") else "medium")
    us = out.get("used_sources")
    norm_us: list[int] = []
    if isinstance(us, list):
        for x in us:
            try:
                norm_us.append(int(x))
            except (TypeError, ValueError):
                try:
                    norm_us.append(int(str(x).strip("[] .")))
                except ValueError:
                    pass
    out["used_sources"] = norm_us
    return out


def _provenance(cfg: Config, object_type: str) -> dict:
    """Снимок конфигурации пайплайна — чтобы при регрессии было видно, ЧЕМ
    отличался прогон (модель/чанкинг/top_k/rerank/expansion/версия).

    Информационный снимок НЕ должен ронять run_block1 (он собирается в самом
    конце, после всех затрат на LLM) — любые касты под защитой."""
    from .. import __version__
    prov: dict = {"version": __version__, "object_type": object_type}
    try:
        prov.update({
            "chunking_mode": str(cfg.get("chunking.mode", "char")),
            "top_k": int(cfg.get("retrieval.top_k", 8)),
            # дефолт = фактическому дефолту поиска (hybrid.py), чтобы снимок не врал
            "candidates": int(cfg.get("retrieval.candidates", 60)),
            "use_rerank": bool(cfg.get("retrieval.use_rerank", True)),
            "reranker_max_length": int(cfg.get("reranker.max_length", 1024)),
            "expansions": (int(cfg.get("retrieval.expansions", 3))
                           if cfg.get("retrieval.use_query_expansion", True) else 0),
            "bm25_weight": float(cfg.get("retrieval.bm25_weight", 1.0)),
            "dense_weight": float(cfg.get("retrieval.dense_weight", 1.0)),
        })
    except Exception:  # noqa: BLE001 — мусор в конфиге не должен убить результат
        prov["config_error"] = "часть значений конфига не удалось прочитать"
    try:  # провайдер/модель — намерение (фактического из-за fallback-цепочки может отличаться)
        prov["answer_provider"] = str(cfg.get("ai.modules.module4.provider",
                                              cfg.get("ai.default_provider", "")) or "")
    except Exception:  # noqa: BLE001
        prov["answer_provider"] = ""
    return prov


def run_block1(project: str, cfg: Config | None = None, *,
               remarks_path: str | Path | None = None,
               object_type: str | None = None,
               progress=None) -> dict[str, Any]:
    cfg = cfg or load_config()
    object_type = object_type or cfg.get("object_type", "площадной")
    paths = project_paths(project)

    # 1) замечания
    if remarks_path is None:
        # ищем файл замечаний: постоянная папка remarks/ — приоритет имени со
        # словом «замечания»; если такого нет — единственный файл папки или
        # новейший (ревью: «⏯ Продолжить» после перезапуска приложения не
        # находил файл с произвольным именем и падал). Затем — старое место.
        cand = []
        rd = paths.get("remarks_dir")
        if rd and rd.exists():
            allf = [fp for fp in sorted(rd.rglob("*")) if fp.is_file()]
            # среди нескольких файлов «замечаний» берём СВЕЖАЙШИЙ, а не первый
            # по алфавиту (ревью: после F5 стартовал старый раунд замечаний)
            kw = sorted((fp for fp in allf
                         if any(k in fp.name.lower() for k in ("замечан", "remark"))),
                        key=lambda f: f.stat().st_mtime, reverse=True)
            cand = kw[:1] or (allf if len(allf) == 1 else
                              sorted(allf, key=lambda f: f.stat().st_mtime,
                                     reverse=True)[:1])
        if not cand and paths["uploads"].exists():
            cand = [fp for fp in sorted(paths["uploads"].rglob("*"))
                    if fp.is_file() and any(k in fp.name.lower()
                                            for k in ("замечан", "remark"))]
        remarks_path = cand[0] if cand else None
    if not remarks_path:
        raise FileNotFoundError("Не найден файл замечаний (ожидается имя со словом «замечания»). "
                                "Загрузите его в поле выше.")
    rp = Path(remarks_path)
    if not rp.exists():
        raise FileNotFoundError(
            f"Файл замечаний не найден на диске: {rp}. Загрузите файл заново в поле выше — "
            f"теперь он сохраняется в постоянную папку remarks/ и не удаляется кнопкой "
            f"«Очистить временные файлы».")
    if rp.suffix.lower() == ".docx":
        with open(rp, "rb") as _fh:
            _head = _fh.read(8)
        if _head[:2] != b"PK":
            if _head == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                # это старый бинарный .doc, переименованный в .docx —
                # load_remarks сам сконвертирует его через Microsoft Word
                pass
            else:
                raise ValueError(
                    f"Файл «{rp.name}» повреждён или это не настоящий docx (нет ZIP-заголовка). "
                    f"Откройте его в Word и пересохраните, либо загрузите заново.")
    remarks: list[Remark] = load_remarks(rp, cfg)
    if not remarks:
        raise ValueError("Из файла замечаний не удалось извлечь ни одного пункта.")

    # РЕЗЮМ (v0.33): уже отвеченные замечания не переспрашиваем — «Продолжить»
    # после Стопа/обрыва доделывает только остаток. Готовым считаем ответ
    # принятый/правленый ЛИБО с непустым текстом.
    # «Стоп», нажатый ПОКА ИДЁТ подготовка (разбор PDF бывает долгим), раньше
    # терялся: флаг сбрасывался уже ПОСЛЕ разбора (находка аудита). Теперь флаг
    # снимает тот, кто ЗАПУСКАЕТ прогон: фоновый _main — до подготовки, прямой
    # вызов — здесь; а тут мы только проверяем нажатие «во время подготовки».
    if _ANS_BG:
        if _ans_stop_requested(project):
            _ans_progress(project, 0, 0,
                          "⏹ Остановлено до начала генерации.", status="paused")
            return load_answers(project) or {"answers": []}
    else:
        clear_answers_stop(project)

    # ДУБЛИ НОМЕРОВ (ревью): «перезапуск нумерации с 1» из PDF/таблиц давал два
    # замечания №N — by_num схлопывал бы их в один ответ. Перенумеровываем:
    # второй дубль становится «N.2» и живёт своей жизнью.
    _seen: dict[str, int] = {}
    for r in remarks:
        k = str(r.number)
        _seen[k] = _seen.get(k, 0) + 1
        if _seen[k] > 1:
            r.number = f"{k}.{_seen[k]}"

    import re as _re

    def _norm_txt(s: str) -> str:
        return _re.sub(r"\s+", " ", (s or "")).strip().lower()

    prev_by_num = {str(a.get("number")): a
                   for a in (load_answers(project) or {}).get("answers", [])}
    rem_by_num = {str(r.number): r for r in remarks}
    # Готовым считаем ответ, только если ТЕКСТ замечания не изменился (ревью:
    # замена файла замечаний с теми же номерами иначе молча выдавала старые
    # ответы на новые вопросы) и он принят/правлен ЛИБО непустой и не отклонён.
    done_prev = {}
    for n, a in prev_by_num.items():
        r = rem_by_num.get(n)
        if r is not None and _norm_txt(a.get("remark")) not in ("", _norm_txt(r.text)):
            continue  # текст замечания сменился → переспросить
        if a.get("status") in ("accepted", "edited") or (
                a.get("status") != "rejected"           # ✗ отклонён → переспросить
                and not a.get("needs_ai")               # заглушка «ИИ не ответил» → переспросить
                and (a.get("user_answer") or a.get("answer") or "").strip()):
            done_prev[n] = a
    pending = [r for r in remarks if str(r.number) not in done_prev]
    by_num: dict[str, dict] = {n: a for n, a in done_prev.items()}
    total = len(remarks)
    _ans_progress(project, total, len(by_num),
                  (f"Возобновление: готово {len(by_num)}/{total}…" if by_num
                   else f"Старт: замечаний {total}…"))

    # 2) обработка ПАКЕТАМИ (v0.33): между пакетами — сохранение на диск,
    #    прогресс и проверка «Стоп». Обрыв/стоп теряет максимум один пакет.
    pack_size = max(1, int(cfg.get("answers.batch_size", 10)))
    # ЦЕЛЕВОЙ РАЗДЕЛ (ТЗ 30.07): ООС / ИЭИ / ОЦЕНКА — от него зависят и набор
    # разделов-источников, и формулировки промпта, и «том раздела» у ответа
    target = str(cfg.get("target_section", "OOS") or "OOS")
    src_codes = source_section_codes(object_type, target)
    for p0 in range(0, len(pending), pack_size):
        if _ans_stop_requested(project):
            _save_merged(project, remarks, by_num, cfg, object_type, partial=True)
            _ans_progress(project, total, len(by_num),
                          f"⏹ Остановлено: готово {len(by_num)}/{total}. "
                          f"«⏯ Продолжить» доделает остальные.", status="paused")
            return load_answers(project)
        pack = pending[p0:p0 + pack_size]
        _ans_progress(project, total, len(by_num),
                      f"Пакет {p0 // pack_size + 1}: замечания "
                      f"{pack[0].number}–{pack[-1].number}…")
        pack_ans = _answer_pack(project, cfg, object_type, pack, src_codes, progress)
        for a in pack_ans:
            # НЕ ТЕРЯТЬ ПОДТВЕРЖДЁННОЕ «БЫЛО» (тестировщик №4, рек. 14): при переспросе ИИ
            # часто даёт пересказ там, где раньше стояла дословная цитата тома — старая
            # цитата и её место сохраняются, новое «стало» остаётся
            old = prev_by_num.get(str(a["number"])) or {}
            if old.get("was_verified") and not a.get("was_verified") and (old.get("edit_was") or "").strip() \
                    and not _was_fits_shall(old.get("edit_was") or "", a.get("edit_shall") or ""):
                # цитата есть, но новое «стало» к ней не подходит (приёмка, рек. 8: таблица против
                # одной фразы) — не подставляем, а отдаём как кандидата места
                a.setdefault("edit_was_candidates", []).insert(
                    0, {"volume": "", "score": old.get("was_score", 0.0), "quote": (old.get("edit_was") or "")[:500],
                        "note": "подтверждённая цитата прошлого прогона"})
            elif old.get("was_verified") and not a.get("was_verified") and (old.get("edit_was") or "").strip():
                a["edit_was_unverified"] = a.get("edit_was") or a.get("edit_was_unverified") or ""
                a["edit_was"] = old["edit_was"]
                a["edit_was_src"] = old.get("edit_was_src") or {}
                a["was_verified"] = True
                a["was_score"] = old.get("was_score", 0.0)
                a["was_kept_from_previous"] = True
                # и в правку по тому-адресату — иначе цитата не доходила до тома (приёмка)
                for _tok, _ed in (a.get("volume_edits") or {}).items():
                    _old_ed = (old.get("volume_edits") or {}).get(_tok) or {}
                    if isinstance(_ed, dict) and not (_ed.get("edit_was") or "").strip():
                        _q = (_old_ed.get("edit_was") or "") if _old_ed.get("was_verified") else ""
                        if not _q and len(a.get("target_volumes") or []) == 1:
                            _q = old["edit_was"]
                        if _q and _was_fits_shall(_q, _ed.get("edit_shall") or ""):
                            _ed["edit_was"] = _q
                            _ed["was_verified"] = True
            by_num[str(a["number"])] = a
        _save_merged(project, remarks, by_num, cfg, object_type, partial=True)
        # ИИ МЁРТВ ЦЕЛИКОМ (все провайдеры упали на всём пакете) — дальше идти
        # бессмысленно: 06.09.2026 так «успешно» получились 39 пустых ответов
        # из 75. Останавливаемся с понятной причиной; готовое сохранено.
        if pack_ans and all(a.get("needs_ai") for a in pack_ans):
            err = next((a.get("error") for a in pack_ans if a.get("error")), "") \
                or "провайдер не вернул ответ"
            _ans_progress(project, total, len(by_num),
                          f"⛔ ИИ недоступен — остановлено после пакета "
                          f"{p0 // pack_size + 1}: {str(err)[:220]}. Откройте СЕРВИС, "
                          f"выберите рабочую модель и снова нажмите «① Найти ответы» — "
                          f"ответы без ИИ переспросятся.", status="error")
            return load_answers(project)
        _ans_progress(project, total, len(by_num),
                      f"Готово ответов: {len(by_num)}/{total}")

    out = _save_merged(project, remarks, by_num, cfg, object_type, partial=False)
    # v0.55: если тома уже загружены во ВЫГРУЗКУ — проверить «было» по их полному тексту
    try:
        from .volumes import reverify_answers
        rv = reverify_answers(project)
        if rv.get("verified"):
            print(f"[block1] «было» подтверждено по полному тексту томов: {rv['verified']} из {rv['checked']}",
                  flush=True)
            out = load_answers(project)
    except Exception as e:  # noqa: BLE001
        print(f"[block1] повторная проверка «было»: {e}", flush=True)
    _ans_progress(project, total, len(by_num),
                  f"Готово: {len(by_num)} ответов.", status="done")
    return out


def collect_context_hits(project: str, cfg: Config, remarks: list, src_codes: list) -> dict:
    """СБОР ФРАГМЕНТОВ ДЛЯ ОТВЕТОВ ПАКЕТА без ИИ (v0.58: вынесено из _answer_pack — сбор контекста проверяется на
    реальной базе отдельно от генерации). → {hits_per, tv_by_idx, vol_hits_by_idx, oos_map, oos_files, oos_by_num,
    passport}; hits_per[k] — все найденные фрагменты замечания k с метками, в контекст ответа их отбирает
    _select_context."""
    retr = HybridRetriever(cfg)
    try:
        queries = [r.text for r in remarks]
        # ПОИСК ПО ВСЕЙ БАЗЕ (07.09.2026, замечание юзера: «план был — RAG по
        # ВСЕМ разделам ПД, а потом искать ответы»). Раньше фильтр src_codes
        # оставлял только разделы с флагом is_source: на ОПОЧКЕ невидимыми были
        # 14 520 из 44 067 фрагментов (ППО, ТКР-как-АР, ОДИ, ПБ, ИОС.СС) — треть
        # базы. Ограничить набор можно только осознанно: answers.search_all_sections: false.
        all_sections = bool(cfg.get("answers.search_all_sections", True))
        # ТОМА ЦЕЛЕВОГО РАЗДЕЛА (неисправленные ООС) ИЗ ОБЩЕГО ПОИСКА ИСКЛЮЧЕНЫ (задание 14.09:
        # «весь проект без неисправленных ООС как источников»; аудит Opus 25.09: они стояли
        # первыми в подборке). Фрагменты тома-адресата приходят отдельно, прицельно — только
        # как основа для цитаты «было»
        _target0 = str(cfg.get("target_section", "OOS") or "OOS")
        hits_per = retr.batch_search(project, queries,
                                     sections=(None if all_sections else (src_codes or None)),
                                     exclude_sections=[_target0] if all_sections else None,
                                     top=int(cfg.get("retrieval.top_k", 8)))
        # №10-5: к какому ТОМУ ООС относится замечание — лёгкий поиск top-1
        # только по разделу OOS (томов может быть несколько). Расширение запроса
        # не нужно; пул реранка сжат 60→16: этот пасс выбирает ЛИШЬ файл-том
        # (payload.file) для top-1, полный пул тратил ~половину rerank-бюджета
        # всего прогона на второстепенное поле.
        try:
            _target = str(cfg.get("target_section", "OOS") or "OOS")
            oos_per = retr.batch_search(
                project, queries, sections=[_target], top=1, use_expansion=False,
                candidates=int(cfg.get("retrieval.oos_candidates", 16)))
        except Exception:  # noqa: BLE001
            oos_per = []
    finally:
        # освобождаем embedded-Qdrant СРАЗУ: он однопроцессный, и удержание
        # блокировки ломало фоновую индексацию («already accessed»)
        retr.close()
    oos_by_num: dict[str, str] = {}
    for _k, _r in enumerate(remarks):
        _hit = (oos_per[_k][0] if _k < len(oos_per) and oos_per[_k] else None)
        oos_by_num[str(_r.number)] = ((_hit.get("payload") or {}).get("file", "")
                                      if _hit else "")
    # ТОМ-АДРЕСАТ И ПУСКОВОЙ КОМПЛЕКС (v0.55, проверка на ОПОЧКЕ): том берётся из
    # текста замечания (не из первого чанка), фрагменты чужого ПК — вон/в конец,
    # плюс отдельный поиск ПО САМОМУ ТОМУ для дословного «было».
    from .volumes import (oos_volumes, target_volumes, pk_of, pk_filter,
                          passport_text, volume_token, looks_like_toc)
    oos_map = oos_volumes(project, str(cfg.get("target_section", "OOS") or "OOS"))
    oos_files = set(oos_map.values())
    tv_by_idx: dict[int, list[str]] = {}
    vol_hits_by_idx: dict[int, dict[str, list[dict]]] = {}
    if oos_map:
        for _k, _r in enumerate(remarks):
            tv = target_volumes(_r.text, oos_map)
            tv_by_idx[_k] = tv
            if len(tv) == 1:
                oos_by_num[str(_r.number)] = oos_map[tv[0]]
            pk = pk_of(tv[0]) if len(tv) == 1 else None
            hits_per[_k] = pk_filter(hits_per[_k], pk, oos_files)
        # фрагменты тома-адресата: по одному запросу на (замечание, том). v0.58: у них свой бюджет (_select_context) —
        # раньше при общем лимите 8 у замечания к трём томам третий том получал 2 места, а источники — ни одного
        per_file: dict[tuple[str, int], list[int]] = {}
        for _k, tv in tv_by_idx.items():
            _top = 3 if len(tv) == 1 else max(1, int(cfg.get("answers.volume_frags_multi", 3)))
            for tok in tv[:3]:
                per_file.setdefault((oos_map[tok], _top), []).append(_k)
        retr2 = HybridRetriever(cfg, embedder=getattr(retr, 'embedder', None), reranker=getattr(retr, 'reranker', None))
        try:
            for (fname, _top), idxs in per_file.items():
                tok = next(t for t, f in oos_map.items() if f == fname)
                try:
                    res = retr2.batch_search(project, [remarks[i].text for i in idxs],
                                             files=[fname], top=_top, candidates=24,
                                             use_expansion=False)
                except Exception as e:  # noqa: BLE001
                    print(f"[block1] поиск по тому {tok}: {e}", flush=True)
                    res = [[] for _ in idxs]
                for i, hs in zip(idxs, res):
                    for h in hs:
                        h["payload"] = dict(h.get("payload") or {}, _tag=f"ТОМ-АДРЕСАТ {tok}")
                    vol_hits_by_idx.setdefault(i, {})[tok] = hs
            # ПРИЛОЖЕНИЯ ТОМА-АДРЕСАТА ИЗ АДРЕСА ЗАМЕЧАНИЯ (v0.58; Т9/Т11, №11–14, 34, 57: «Том 6.1, приложение 4.2.
            # Том 6.1, приложение 3.1» — поиск по всему тому приносил текст п. 3.3 (стр. 29–33), а не таблицу параметров
            # ИЗА прил. 4.2 и расчёт ДЭС прил. 3.1 с Qог = 0,213467 м³/с, Тог = 723 К). Поиск — внутри страниц
            # приложения (от его заголовка до следующего); найденное — и в контекст (метка {ПРИЛОЖЕНИЕ …}), и в пул
            # дословного «было»
            _app_hits(project, cfg, retr2, remarks, tv_by_idx, oos_map, vol_hits_by_idx)
        finally:
            retr2.close()
        # том-адресат первым в контексте; дубли по id убираем
        for _k in range(len(remarks)):
            vh = [h for hs in (vol_hits_by_idx.get(_k) or {}).values() for h in hs]
            if vh:
                seen_ids = {str(h.get("id")) for h in vh}
                hits_per[_k] = vh + [h for h in hits_per[_k] if str(h.get("id")) not in seen_ids]
    passport = passport_text(project, oos_map)
    # ОБЯЗАТЕЛЬНЫЕ ИСТОЧНИКИ ИЗ «ОСНОВАНИЯ» (тестировщик №2, рек. 3): том,
    # названный в замечании («Раздел 3, Том 3.1.2, лист ТКР.АД-ВР19»), ищется
    # прицельно и попадает в контекст с меткой {ОСНОВАНИЕ …}
    from .volumes import ref_volumes, _state_files
    _all_files = {}
    for _rel in _state_files(project):
        _tok = volume_token(_rel)
        if _tok and _tok not in oos_map:
            _all_files.setdefault(_tok, _rel)
    ref_by_idx: dict[int, list[str]] = {}
    for _k, _r in enumerate(remarks):
        ref_by_idx[_k] = [t for t in ref_volumes(_r.text, oos_map) if t in _all_files][:3]
    # ЛИСТЫ ИЗ ОСНОВАНИЯ (v0.58; Т9/Т11, №62, 66: «Том 3.4.3, листы ТКР.НО.ВР1-ВР4», «Том 3.1.3, лист ТКР.АД - ВР1») —
    # ищутся по штампу листа на страницах тома (а не по всему тому: поиск по тексту замечания приносил ведомость
    # документов стр. 3 и титул стр. 21, а FREGAT LED 58/10/18 и «Итого стволов 106» — нет). Том, у которого листы
    # нашлись, общим поиском по основанию уже не ищется
    _sheet_done: dict[int, set[str]] = {}
    try:
        retr6 = HybridRetriever(cfg, embedder=getattr(retr, 'embedder', None), reranker=getattr(retr, 'reranker', None))
        try:
            _sheet_done = _sheet_hits(project, cfg, retr6, remarks, oos_map,
                                      {t: Path(f).name for t, f in _all_files.items()}, hits_per)
        finally:
            retr6.close()
    except Exception as e:  # noqa: BLE001 — листы вторичны: остаётся общий поиск по основанию
        print(f"[block1] листы основания: {e}", flush=True)
    for _k, _toks in _sheet_done.items():
        ref_by_idx[_k] = [t for t in ref_by_idx.get(_k, []) if t not in _toks]
    per_ref: dict[str, list[int]] = {}
    for _k, toks in ref_by_idx.items():
        for tok in toks:
            per_ref.setdefault(_all_files[tok], []).append(_k)
    if per_ref:
        retr3 = HybridRetriever(cfg, embedder=getattr(retr, 'embedder', None), reranker=getattr(retr, 'reranker', None))
        try:
            for fname, idxs in per_ref.items():
                tok = next(t for t, f in _all_files.items() if f == fname)
                try:
                    res = retr3.batch_search(project, [remarks[i].text for i in idxs],
                                             files=[fname], top=2, candidates=16, use_expansion=False)
                except Exception as e:  # noqa: BLE001
                    print(f"[block1] поиск по основанию {tok}: {e}", flush=True)
                    res = [[] for _ in idxs]
                for i, hs in zip(idxs, res):
                    hs = [h for h in hs if not looks_like_toc(h.get("hit_text") or h.get("text") or "")]   # v0.58: не содержание тома
                    for h in hs:
                        h["payload"] = dict(h.get("payload") or {}, _tag=f"ОСНОВАНИЕ том {tok}")
                    # после помеченных фрагментов, перед общим поиском; тот же чанк из общего поиска уступает место
                    # (v0.58: раньше пропадал «ОСНОВАНИЕ», оставалась безымянная копия)
                    hits_per[i] = _add_targeted(hits_per[i], hs)
        finally:
            retr3.close()

    # ДОГРУЖЕННЫЕ ПО ЗАМЕЧАНИЮ ДОКУМЕНТЫ (аудит Opus, 25.09: приставка «ЗАМ№N_» была только в
    # имени файла и на поиск не влияла) — файл, догруженный для замечания N, обязательно
    # попадает в его подборку первым, с меткой {ДОЗАГРУЖЕНО}
    try:
        _uploaded: dict[str, list[str]] = {}
        for _rel in _state_files(project):
            _m = re.match(r"ЗАМ№([\w.]+)_", Path(_rel).name)
            if _m:
                _uploaded.setdefault(_m.group(1), []).append(Path(_rel).name)
        if _uploaded:
            retr5 = HybridRetriever(cfg, embedder=getattr(retr, 'embedder', None), reranker=getattr(retr, 'reranker', None))
            try:
                for _k, _r in enumerate(remarks):
                    _files = _uploaded.get(str(_r.number))
                    if not _files:
                        continue
                    try:
                        _hs = retr5.batch_search(project, [_r.text], files=_files, top=3, candidates=24,
                                                 use_expansion=False)[0]
                    except Exception as e:  # noqa: BLE001
                        print(f"[block1] поиск по догруженным №{_r.number}: {e}", flush=True)
                        _hs = []
                    for h in _hs:
                        h["payload"] = dict(h.get("payload") or {}, _tag=f"ДОЗАГРУЖЕНО для №{_r.number}")
                    _seen = {str(h.get("id")) for h in hits_per[_k]}
                    hits_per[_k] = [h for h in _hs if str(h.get("id")) not in _seen] + hits_per[_k]
            finally:
                retr5.close()
    except Exception as e:  # noqa: BLE001
        print(f"[block1] догруженные документы: {e}", flush=True)

    # ОБЯЗАТЕЛЬНЫЕ ИСТОЧНИКИ ПО ТЕМЕ ЗАМЕЧАНИЯ (тестировщики №2/№4: у расчётных замечаний
    # суть ответа 0,26 из 2 — общий поиск не приносит приложения тома и листы ТКР, где лежат
    # высоты ИЗА, ведомости вырубки, марки светильников, параметры ЛОС). Для каждой темы —
    # прицельный запрос: в том-адресат (приложения) или в профильные разделы проекта
    # v0.58 (Т9/Т11): тема ищется в документах СВОЕГО пускового комплекса (ТКР.НК 3.7.1 ПК 1 приходил к тому ПК 2,
    # №45; ПОС 5.3.1.2 и ТКР.АД 3.1.2 ПК 2 — к тому ПК 3, №61/62/66), у замечания к нескольким томам — по каждому ПК
    # отдельно (№72: деревья 226 / 267 / 106 — по одному числу на ПК); запрос дополнен якорями замечания (№ ИЗА, ДЭС,
    # период), тема в томе-адресате — только по страницам его приложений
    try:
        _sf = _state_files(project)
        _present = {str((fi or {}).get("section") or "") for fi in _sf.values()}
        _sec_files: dict[str, list[str]] = {}
        for _rel, _fi in _sf.items():
            _sec_files.setdefault(str((_fi or {}).get("section") or ""), []).append(Path(_rel).name)
        _topic_jobs: list[tuple[int, str, str, list[str] | None, list[str] | None, str]] = []
        for _k, _r in enumerate(remarks):
            _tvk = [t for t in tv_by_idx.get(_k, []) if t in oos_map][:3]
            _anch = _remark_anchors(_r.text or "")
            for _rx, _q, _label, _secs in _TOPIC_SOURCES:
                if not _rx.search(_r.text or ""):
                    continue
                _qa = (_q + ". " + _anch) if _anch else _q
                if _secs is None:                       # искать в томе-адресате (приложения) — по тому отдельно
                    for _t in _tvk:
                        _topic_jobs.append((_k, _qa, _label, None, [oos_map[_t]], _t if len(_tvk) > 1 else ""))
                    continue
                _use = [c for c in _secs if c in _present]
                if not _use:
                    continue
                _pks = list(dict.fromkeys(pk_of(t) for t in _tvk)) if _tvk else [None]
                for _pk in _pks:
                    _fl = None
                    if _pk:
                        _fl = sorted({f for c in _use for f in _sec_files.get(c, [])
                                      if pk_of(volume_token(f)) in (None, _pk)}) or None
                    _topic_jobs.append((_k, _qa, _label, _use, _fl, f"ПК {_pk}" if _pk and len(_pks) > 1 else ""))
        if _topic_jobs:
            retr4 = HybridRetriever(cfg, embedder=getattr(retr, 'embedder', None), reranker=getattr(retr, 'reranker', None))
            _fc_cache: dict = {}
            try:
                _njobs: dict[tuple[int, str], int] = {}
                for _k, _q, _label, _use, _files, _sub in _topic_jobs:
                    _njobs[(_k, _label)] = _njobs.get((_k, _label), 0) + 1
                for _k, _q, _label, _use, _files, _sub in _topic_jobs[:160]:
                    _top = 2 if _njobs.get((_k, _label), 1) == 1 else 1
                    try:
                        if _use is None:
                            _keys = _volume_app_keys(project, retr4, _files[0], _fc_cache)
                            if _keys:
                                _hs = retr4.batch_search(project, [_q], chunks=_keys, top=_top, candidates=16,
                                                         use_expansion=False)[0]
                            else:
                                _hs = retr4.batch_search(project, [_q], files=_files, top=_top, candidates=16,
                                                         use_expansion=False)[0]
                        elif _files:
                            _hs = retr4.batch_search(project, [_q], sections=_use, files=_files, top=_top,
                                                     candidates=16, use_expansion=False)[0]
                        else:
                            _hs = retr4.batch_search(project, [_q], sections=_use, top=_top, candidates=16,
                                                     use_expansion=False)[0]
                    except Exception as e:  # noqa: BLE001
                        print(f"[block1] поиск по теме «{_label}»: {e}", flush=True)
                        _hs = []
                    _pk = None
                    _tvk = tv_by_idx.get(_k, [])
                    if len(_tvk) == 1:
                        _pk = pk_of(_tvk[0])
                    _hs = pk_filter(_hs, _pk, set(oos_map.values())) if _pk else _hs
                    _hs = [h for h in _hs if not looks_like_toc(h.get("hit_text") or h.get("text") or "")]   # v0.58: не содержание
                    if _use is None and _files:
                        # тема в приложениях тома — страница находки и следующая, как у приложения из адреса (№11: шапка
                        # «Параметры источников выбросов» стр. 197, строки ИЗА 6509/6510/5501 — стр. 197–198)
                        _ch = _file_chunks(project, retr4, _files[0], _fc_cache)
                        _hs = [_regroup_pages(h, _ch, {p, p + 1}) if (p := _hit_page(h)) is not None else h
                               for h in _hs]
                    for h in _hs:
                        _in_oos = (h.get("payload") or {}).get("file", "") in set(oos_map.values())
                        h["payload"] = dict(h.get("payload") or {},
                                            _tag=f"ПО ТЕМЕ: {_label}" + (f" ({_sub})" if _sub else "")
                                            + (" (приложение тома ООС — только для «было»)" if _in_oos else ""))
                    hits_per[_k] = _add_targeted(hits_per[_k], _hs)
            finally:
                retr4.close()
    except Exception as e:  # noqa: BLE001 — тематический поиск не должен ронять ответы
        print(f"[block1] источники по теме: {e}", flush=True)

    return {"hits_per": hits_per, "tv_by_idx": tv_by_idx, "vol_hits_by_idx": vol_hits_by_idx, "oos_map": oos_map,
            "oos_files": oos_files, "oos_by_num": oos_by_num, "passport": passport}


def _location_item_reason(project: str, a: dict) -> str:
    """Причина несовпадения «где править» с адресом замечания внутри тома (volumes.location_check) или «»;
    диапазоны страниц приложений — из кэша поиска проекта (нет кэша — страницы не сверяются)."""
    try:
        from .volumes import location_check, volume_appendix_ranges
        try:
            ranges = volume_appendix_ranges(project)
        except Exception:  # noqa: BLE001
            ranges = {}
        return location_check(a, ranges)
    except Exception as e:  # noqa: BLE001 — проверка вторична
        print(f"[block1] сверка места правки: {e}", flush=True)
        return ""


def _volume_mismatch_reason(location: str, toks) -> str:
    """Понятная причина location_mismatch (чужой том): «где править» — том X, замечание — к тому Y."""
    from ..output.docx_writer import _volume_tokens as _vt
    lv = ", ".join(sorted(_vt(location or ""))) or "другой том"
    tv = ", ".join(str(t) for t in toks or []) or "—"
    return f"«где править» указывает на том {lv}, а замечание — к тому {tv}: в том ООС автоматически не вносится"


def _add_targeted(hits: list[dict], add: list[dict]) -> list[dict]:
    """Прицельные фрагменты — перед общим поиском (после уже помеченных), без повторов по id. Тот же чанк, найденный
    общим поиском, уступает место прицельному (№62: лист ТКР.АД-ВР21 стр. 116 был и в общем поиске — прицельная склейка
    листа пропадала как «повтор»)."""
    tagged = {str(h.get("id")) for h in hits if _tag(h)}
    add = [h for h in add if str(h.get("id")) not in tagged]
    ids = {str(h.get("id")) for h in add}
    hits = [h for h in hits if _tag(h) or str(h.get("id")) not in ids]
    n0 = next((i for i, h in enumerate(hits) if not _tag(h)), len(hits))
    return hits[:n0] + add + hits[n0:]


def _file_chunks(project: str, retr, fname: str, cache: dict) -> list[dict]:
    """Чанки файла через ретривер (кэш на пакет); у заглушек поиска в тестах метода нет — пусто."""
    if fname not in cache:
        fc = getattr(retr, "file_chunks", None)
        try:
            cache[fname] = fc(project, fname) if callable(fc) else []
        except Exception as e:  # noqa: BLE001
            print(f"[block1] чанки {fname}: {e}", flush=True)
            cache[fname] = []
    return cache[fname]


def _volume_app_keys(project: str, retr, fname: str, cache: dict) -> set | None:
    """(файл, чанк) всех приложений тома (от первого заголовка «Приложение N» до конца) — для темы «в томе»."""
    from .volumes import appendix_ranges
    ch = _file_chunks(project, retr, fname, cache)
    rng = appendix_ranges(ch) if ch else {}
    if not rng:
        return None
    p0 = min(r[0] for r in rng.values())
    keys = {(fname, c["chunk_index"]) for c in ch if isinstance(c.get("page"), int) and c["page"] >= p0}
    return keys or None


def _regroup_pages(h: dict, chunks: list[dict], pages: set) -> dict:
    """Фрагмент = все чанки того же вида (текст/таблица) на страницах pages, по порядку (v0.58). Приложение-расчёт и
    лист ведомости читаются страницами: «Дизель» по ДЭС 5501 — стр. 181–182 тома 6.2, а соседи ±1 чанк от шапки расчёта
    не доходили до строки «Qог=…=0.213467» (№34); склейка таблиц ведомости шла через все листы подряд (ВР1…ВР4), и
    лист ВР3 с FREGAT LED 55 — 18 шт в окно не попадал (№66). wide — окно фрагмента как у таблицы."""
    pl = h.get("payload") or {}
    ci0 = pl.get("chunk_index")
    is_tab = bool(pl.get("is_table"))
    sel = sorted((c for c in chunks if c.get("page") in pages and bool(c.get("is_table")) == is_tab and c.get("id")),
                 key=lambda c: c["chunk_index"])
    if not sel or ci0 not in {c["chunk_index"] for c in sel}:
        return h
    parts: list[str] = []
    off = hit_off = 0
    for c in sel:
        if parts:
            off += len("\n…\n")
        if c["chunk_index"] == ci0:
            hit_off = off
        parts.append(c.get("text") or "")
        off += len(parts[-1])
    return dict(h, text="\n…\n".join(parts), expanded_from=[c["id"] for c in sel], hit_offset=hit_off, wide=True,
                table_chunks=len(sel) if is_tab else 0)


def _hit_page(h: dict) -> int | None:
    pl = h.get("payload") or {}
    v = str(pl.get("page_number") or "").strip()
    if not v.isdigit():
        m = re.search(r"стр\.\s*(\d+)", str(pl.get("loc") or ""))
        v = m.group(1) if m else ""
    return int(v) if v.isdigit() else None


def _app_hits(project: str, cfg: Config, retr, remarks: list, tv_by_idx: dict, oos_map: dict,
              vol_hits_by_idx: dict) -> None:
    """Фрагменты приложений тома-адресата, названных в адресе замечания (volumes.remark_appendices), — поиском
    внутри страниц приложения; в vol_hits_by_idx[k][том] с меткой {ПРИЛОЖЕНИЕ N тома …}. До 2 фрагментов на
    приложение (при трёх и более приложениях — по одному), не больше трёх приложений."""
    from .volumes import remark_appendices, appendix_ranges
    cache: dict = {}
    rng_cache: dict[str, dict] = {}
    per = max(1, int(cfg.get("answers.appendix_frags", 2)))
    for k, r in enumerate(remarks):
        apps = remark_appendices(r.text or "", [t for t in tv_by_idx.get(k, []) if t in oos_map])[:3]
        if not apps:
            continue
        top = per if len(apps) <= 2 else 1
        for tok, app in apps:
            fname = oos_map[tok]
            ch = _file_chunks(project, retr, fname, cache)
            if not ch:
                continue
            if fname not in rng_cache:
                rng_cache[fname] = appendix_ranges(ch)
            rg = rng_cache[fname].get(app)
            if not rg:
                continue
            keys = {(fname, c["chunk_index"]) for c in ch if isinstance(c.get("page"), int) and rg[0] <= c["page"] <= rg[1]}
            if not keys:
                continue
            try:
                hs = retr.batch_search(project, [r.text], chunks=keys, top=top, candidates=12, use_expansion=False)[0]
            except Exception as e:  # noqa: BLE001
                print(f"[block1] поиск по приложению {app} тома {tok}: {e}", flush=True)
                hs = []
            out = []
            for h in hs:
                p = _hit_page(h)
                if p is not None:                     # страница находки и следующая (продолжение расчёта/таблицы)
                    h = _regroup_pages(h, ch, {x for x in (p, p + 1) if rg[0] <= x <= rg[1]})
                h["payload"] = dict(h.get("payload") or {},
                                    _tag=f"{_TAG_APP} {app} тома {tok} (названо в замечании, стр. {rg[0]}–{rg[1]})")
                out.append(h)
            vol_hits_by_idx.setdefault(k, {}).setdefault(tok, []).extend(out)


def _sheet_hits(project: str, cfg: Config, retr, remarks: list, oos_map: dict, files_by_tok: dict,
                hits_per: list) -> dict[int, set[str]]:
    """Листы смежных томов из основания (volumes.remark_sheets): по фрагменту на лист (до 4), поиском внутри
    страниц со штампом листа; метка {ОСНОВАНИЕ том X, лист ТКР.НО.ВР1}. → {k: тома, у которых листы найдены}."""
    from .volumes import remark_sheets, sheet_pages
    cache: dict = {}
    done: dict[int, set[str]] = {}
    lim = max(1, int(cfg.get("answers.sheet_frags", 4)))
    for k, r in enumerate(remarks):
        for tok, code in remark_sheets(r.text or "", oos_map)[:lim]:
            fname = files_by_tok.get(tok)
            if not fname:
                continue
            ch = _file_chunks(project, retr, fname, cache)
            pages = sheet_pages(ch, code) if ch else set()
            if not pages:
                continue
            keys = {(fname, c["chunk_index"]) for c in ch if c.get("page") in pages}
            try:
                hs = retr.batch_search(project, [r.text], chunks=keys, top=1, candidates=8, use_expansion=False)[0]
            except Exception as e:  # noqa: BLE001
                print(f"[block1] поиск по листу {code} тома {tok}: {e}", flush=True)
                hs = []
            hs = [_regroup_pages(h, ch, pages) for h in hs]      # весь лист — его страницы, без соседних листов
            for h in hs:
                h["payload"] = dict(h.get("payload") or {}, _tag=f"ОСНОВАНИЕ том {tok}, лист {code}")
            if hs:
                hits_per[k] = _add_targeted(hits_per[k], hs)
                done.setdefault(k, set()).add(tok)
    return done


def _answer_pack(project: str, cfg: Config, object_type: str, remarks: list,
                 src_codes: list, progress=None) -> list[dict]:
    """Обработать ПАКЕТ замечаний: retrieval → задания ИИ → batch → сборка.
    Тело прежнего монолитного run_block1, вынесенное для пакетного режима; поиск — collect_context_hits (v0.58)."""
    if progress:
        progress(0, len(remarks), "Поиск источников по замечаниям…")
    _col = collect_context_hits(project, cfg, remarks, src_codes)
    hits_per, tv_by_idx, vol_hits_by_idx = _col["hits_per"], _col["tv_by_idx"], _col["vol_hits_by_idx"]
    oos_map, oos_files, oos_by_num, passport = _col["oos_map"], _col["oos_files"], _col["oos_by_num"], _col["passport"]
    from .volumes import pk_of, volume_token

    # 3) формируем задания для ИИ (с few-shot из памяти прошлых проектов)
    use_mem = bool(cfg.get("memory.enabled", True))
    mem_k = int(cfg.get("memory.k", 2))
    jobs, ctx_sources, ctx_sel = [], [], []
    for r, hits in zip(remarks, hits_per):
        # v0.58: отбор фрагментов — свой бюджет у тома-адресата, прицельные все, общий поиск ≥ 3 (_select_context)
        _sel = _select_context(hits, int(cfg.get("retrieval.top_k", 8)),
                               min_general=int(cfg.get("answers.context_min_general", 3)),
                               targeted_max=int(cfg.get("answers.context_targeted_max", 8)))
        _sel = _fit_budget(_sel, int(cfg.get("answers.context_max_chars", 50000)),
                           max_chars=int(cfg.get("retrieval.snippet_chars", 3000)),
                           table_chars=int(cfg.get("retrieval.table_snippet_chars", 0)) or None,
                           min_general=int(cfg.get("answers.context_min_general", 3)))
        ctx, srcs = _format_context(_sel, limit=len(_sel),
                                    max_chars=int(cfg.get("retrieval.snippet_chars", 3000)),
                                    table_chars=int(cfg.get("retrieval.table_snippet_chars", 0)) or None)
        ctx_sources.append((srcs, hits))
        ctx_sel.append(_sel)
        _tv = tv_by_idx.get(len(jobs), [])
        _vb = ""
        if _tv:
            _vb = ("ТОМА-АДРЕСАТЫ ПРАВКИ: " + ", ".join(f"том {t} ({oos_map[t]})" for t in _tv)
                   + (" — правка нужна В КАЖДОМ томе (заполни volume_edits)" if len(_tv) > 1 else "")
                   + "\n")
        if passport and _PASSPORT_TOPIC_RX.search(r.text or ""):
            # справка нужна только замечаниям про численность/длину/сроки/площадь и
            # только по ПК своего тома (тестировщик №4: «6,35 км» разошлось по 16
            # ответам, в тексте появился несуществующий «Паспорт проекта»)
            _pl = [ln for ln in passport.splitlines()
                   if not _tv or any(f"(том {t})" in ln for t in _tv)]
            if _pl:
                _vb += ("СЛУЖЕБНАЯ СПРАВКА ПО ПУСКОВЫМ КОМПЛЕКСАМ (значение · источник; в тексте ответа "
                        "ссылайся на сам источник, слов «паспорт проекта» и «справка» не пиши):\n"
                        + "\n".join(_pl) + "\n")
        _cat0 = getattr(r, "category", "") or _classify_remark(r.text)
        _own_pk = None
        if len(_tv) == 1:
            from .volumes import pk_of as _pk_of3
            _own_pk = _pk_of3(_tv[0])
        _hits_sheet = [h for h in hits
                       if (not _own_pk or pk_of(volume_token((h.get("payload") or {}).get("file", ""))) in (None, _own_pk))
                       and (h.get("payload") or {}).get("file", "") not in set(oos_map.values())]
        _pl_lines = "\n".join(ln for ln in passport.splitlines() if not _own_pk or f"ПК {_own_pk} " in ln) if passport else ""
        _sheet = _data_sheet(_hits_sheet, _pl_lines)
        if _sheet:
            _vb += ("ЛИСТ ИСХОДНЫХ ДАННЫХ (числа для «стало» — ТОЛЬКО отсюда и из фрагментов {ПО ТЕМЕ}, {ОСНОВАНИЕ …} "
                    "и {ПРИЛОЖЕНИЕ …}; числа другого пускового комплекса не брать):\n" + _sheet + "\n")
        if _vb:
            _vb += "\n"
        user_msg = _USER_TMPL.format(num=r.number, remark=r.text, context=ctx or "(не найдено)",
                                     volumes_block=_vb)
        if _cat0 == "Перерасчёт":
            user_msg += _CALC_RULES
        if use_mem:
            try:
                from ..memory import fewshot_block
                fs = fewshot_block(r.text, k=mem_k, exclude_project=project, cfg=cfg)
            except Exception:  # noqa: BLE001
                fs = ""
            if fs:
                user_msg = fs + "\n\n" + user_msg
        jobs.append([
            {"role": "system",
             "content": _sys_for(str(cfg.get("target_section", "OOS") or "OOS"),
                                 scope_text=(r.text or "") + "\n" + (ctx or ""))},
            {"role": "user", "content": user_msg},
        ])

    if progress:
        progress(0, len(remarks), "Генерация ответов ИИ (параллельно)…")
    results = batch_chat(cfg, jobs, processor=_process, module="module4",
                         role="answer", json_mode=True)

    # JSON-повтор в ПАКЕТНОМ пути (v0.21): если вызов прошёл (ok), но JSON не
    # распарсился (пустой result) — один batch-повтор с жёсткой инструкцией,
    # без кэша. Раньше такой повтор был только в одиночном chat_json, и битый
    # JSON в батче давал пустой ответ на замечание.
    if cfg.get("ai.json_repair_retry", True):
        bad = [i for i, res in enumerate(results)
               if res.get("ok") and not res.get("result")]
        if bad:
            if progress:
                progress(0, len(bad), f"Повтор JSON для {len(bad)} ответов…")
            retry_jobs = []
            for i in bad:
                retry_jobs.append(list(jobs[i]) + [{
                    "role": "user",
                    "content": ("Твой предыдущий ответ не распарсился как JSON-объект. "
                                "Верни ТОЛЬКО JSON-объект по требуемой схеме — без "
                                "markdown, без ```-ограждений и без пояснений."),
                }])
            retry_res = batch_chat(cfg, retry_jobs, processor=_process,
                                   module="module4", role="answer",
                                   json_mode=True, use_cache=False)
            for i, rr in zip(bad, retry_res):
                if rr.get("ok") and rr.get("result"):
                    results[i] = rr

    # 4) сборка ответов + consistency + cascade
    answers = []
    for idx, (r, (srcs, hits)) in enumerate(zip(remarks, ctx_sources)):
        res = results[idx]
        data = res.get("result") if res.get("ok") else {}
        data = _normalize_answer(data or {})
        used = data.get("used_sources") or []
        matched = [s for s in srcs if s["n"] in set(used)]
        # НЕ подменяем провенанс: если ИИ не указал использованные фрагменты —
        # оставляем список пустым и помечаем флагом (раньше молча клеили srcs[:3]
        # как «источники» — ложная атрибуция, недопустимая для экспертизы).
        used_sources = matched
        sources_unverified = not matched

        answer_text = data.get("answer", "").strip()
        # КОНТРАКТ «БЫЛО» (v0.55): цитата обязана встречаться в томе-адресате;
        # ИИ переставил слова — подставляем дословный фрагмент; нет — «место не
        # подтверждено» (такой ответ не станет заменой в томе)
        from .volumes import verify_was, unsupported_requisites
        _vh_all = vol_hits_by_idx.get(idx) or {}
        _pool = [h for hs in _vh_all.values() for h in hs] or [
            h for h in hits if (h.get("payload") or {}).get("file") in oos_files] or hits
        was_verified, was_score = False, 0.0
        if (data.get("edit_was") or "").strip():
            vw = verify_was(data["edit_was"], _pool)
            was_verified, was_score = vw["verified"], vw["score"]
            if vw["verified"] and vw["quote"]:
                data["edit_was"] = vw["quote"]
            elif not vw["verified"]:
                data["edit_was_unverified"] = data["edit_was"]
                data["edit_was"] = ""
        vol_edits = data.get("volume_edits") if isinstance(data.get("volume_edits"), dict) else {}
        clean_vol_edits: dict[str, dict] = {}
        for _tok, _ed in vol_edits.items():
            if not isinstance(_ed, dict):
                continue
            _e = {k: _as_text(_ed.get(k)) for k in ("edit_location", "edit_was", "edit_shall")}
            if _e["edit_was"]:
                _vw = verify_was(_e["edit_was"], _vh_all.get(str(_tok)) or _pool)
                if _vw["verified"] and _vw["quote"]:
                    _e["edit_was"] = _vw["quote"]
                    _e["was_verified"] = True
                else:
                    _e["edit_was_unverified"] = _e["edit_was"]
                    _e["edit_was"] = ""
                    _e["was_verified"] = False
            clean_vol_edits[str(_tok)] = _e
        # общее замечание: верхние поля правки пустые, а правки по томам есть —
        # берём первый том как «лицо» ответа (экспорт таблиц, старые сценарии)
        if clean_vol_edits and not (data.get("edit_shall") or "").strip():
            _first = next(iter(clean_vol_edits.values()))
            data["edit_shall"] = _first.get("edit_shall", "")
            data["edit_location"] = data.get("edit_location") or _first.get("edit_location", "")
            if not (data.get("edit_was") or "").strip() and _first.get("edit_was"):
                data["edit_was"] = _first["edit_was"]
                was_verified = bool(_first.get("was_verified"))
        # «где править» указывает на ЧУЖОЙ том (ПОС/ТКР вместо тома ООС) —
        # правка не может лечь в том-адресат (проверка 15.09: «Том 5.1.3, п. 24»)
        from ..output.docx_writer import _volume_tokens as _vt
        _loc_vols = _vt(data.get("edit_location") or "")
        _tv_set = set(tv_by_idx.get(idx, []))
        location_mismatch = bool(_loc_vols and _tv_set and not (_loc_vols & _tv_set))
        # контекст для проверки чисел/реквизитов «стало» — БЕЗ фрагментов исправляемого тома
        # (том не подтверждает «стало»; окрестность «было» проверяется отдельно в reverify)
        _oos_files = set(oos_map.values())
        # v0.58: приложение тома, НАЗВАННОЕ в адресе замечания как данные («согласно данным расчёта … (приложение
        # 3.1)»), — источник значений для «стало» (Qог из прил. 3.1 в таблицу прил. 4.2, №12/34/57), не «текст с ошибкой»
        _ctx_full = "\n".join((h.get("text") or "") for h in hits
                              if _tag(h).startswith(_TAG_APP) or (
                                  not _tag(h).startswith(_TAG_VOL)
                                  and (h.get("payload") or {}).get("file", "") not in _oos_files)) \
            + "\n" + passport
        unsupported = unsupported_requisites(
            " ".join([answer_text, data.get("edit_shall", ""), data.get("correction", "")]), _ctx_full)
        # ЧИСЛА В «СТАЛО» БЕЗ ИСТОЧНИКА и режим «нет данных» (тестировщик №2, рек. 1–2):
        # если ответ говорит «Требуется…»/не хватает данных, а в «стало» стоят
        # числа, которых нет ни во фрагментах, ни в паспорте, — это сочинённые
        # значения: правка не вносится автоматически (shall_unverified)
        from .volumes import unsupported_numbers, location_from_remark, normalize as _nz
        requires_docs = bool((data.get("missing_data") or "").strip()) or \
            answer_text.lstrip().lower().startswith("требуется") or bool(data.get("attachments"))
        unsupported_nums = unsupported_numbers(data.get("edit_shall", ""), _ctx_full + "\n" + (r.text or ""))
        foreign_pk: list[str] = []
        try:
            from .volumes import foreign_pk_flags, passport as _passport
            # Т8, B6: правки по томам — своим ПК; сводное «стало» — для томов, куда оно уйдёт
            foreign_pk = foreign_pk_flags({"target_volumes": tv_by_idx.get(idx, []),
                                           "edit_shall": data.get("edit_shall", ""),
                                           "volume_edits": clean_vol_edits}, _passport(project))
        except Exception:  # noqa: BLE001 — проверка вторична
            foreign_pk = []
        shall_unverified = bool(unsupported_nums) and requires_docs
        _cat_post = getattr(r, "category", "") or _classify_remark(r.text)
        calc_task = str(data.get("calc_task") or "").strip()
        calc_numbers: list[str] = []
        if _cat_post == "Перерасчёт" and not calc_task:
            calc_task = CALC_TASK_TEMPLATE + (r.text or "")[:300]
        if _cat_post == "Перерасчёт" and calc_task_real(calc_task):
            # узел 4 (Opus): в расчётном ответе число с единицей — не результат расчёта, а догадка ИИ → правка не
            # вносится, число уходит в причину. Т9: кроме чисел, которые уже есть рядом с тем же смыслом в замечании,
            # «было», фрагментах-источниках, справке по ПК, фрагментах тома-адресата или в базе проекта своего ПК
            # (ИИ переписал существующий текст тома — «на высоте 2 м», «шириной 7 м»); задания по существу нет («Нет
            # расчётных задач…») — чисел «до расчёта» нет (одно правило calc_task_real)
            from .volumes import calc_guesses, pk_of as _pk_c
            _all_shall = data.get("edit_shall", "") + "\n" + "\n".join(
                str(v.get("edit_shall") or "") for v in (data.get("volume_edits") or {}).values() if isinstance(v, dict))
            _known = "\n".join([r.text or "", data.get("edit_was", "") or "", _ctx_full] +
                               [str(v.get("edit_was") or "") for v in clean_vol_edits.values()])
            _vtexts = {str(t): "\n".join((h.get("text") or "") for h in hs) for t, hs in _vh_all.items()}
            _tvc = tv_by_idx.get(idx, [])
            try:
                calc_numbers = calc_guesses(_all_shall, known=_known, toks=list(_vtexts), texts=_vtexts,
                                            project=project, pk=_pk_c(str(_tvc[0])) if len(_tvc) == 1 else None)
            except Exception:  # noqa: BLE001 — сверка вторична: без неё все числа с единицей — догадки, как раньше
                from .volumes import calc_candidates
                calc_numbers = calc_candidates(_all_shall)
            if calc_numbers:
                shall_unverified = True
                unsupported_nums = list(dict.fromkeys(list(unsupported_nums) + [f"{x} (расчётное значение без расчёта)" for x in calc_numbers]))
        # флаги качества правки
        _shall = (data.get("edit_shall") or "").strip()
        shall_missing = bool(was_verified) and not _shall
        from ..output.docx_writer import _same_text
        no_change = bool(_shall) and bool((data.get("edit_was") or "").strip()) and \
            (_nz(_shall) == _nz(data.get("edit_was") or "") or _same_text(_shall, data.get("edit_was") or ""))
        # ОТВЕТ ЗАЯВЛЯЕТ «ВНЕСЕНО», А ПРАВКА НЕ ЗАВЕРШЕНА (тестировщик №4, рек. 13):
        # заглушки/поля в «стало», непустое «не хватает данных» или числа без источника
        # внутренняя справка программы не документ проекта — в текст не выходит
        _svc_rx = re.compile(r"(?:согласно|по|в соответствии с|см\.?)?\s*служебн\w+\s+справк\w+(?:\s+по\s+пусков\w+\s+комплекс\w+)?",
                             re.I)
        answer_text = _svc_rx.sub("по данным томов ПОС и ТКР", answer_text or "")
        for _k in ("edit_shall", "correction"):
            if data.get(_k):
                data[_k] = _svc_rx.sub("по данным томов ПОС и ТКР", data[_k])
        _shall = (data.get("edit_shall") or "").strip()
        answer_text = re.sub(r"\*\*|__|`", "", answer_text or "")
        for _k in ("edit_shall", "edit_was", "correction", "edit_location", "missing_data"):
            if isinstance(data.get(_k), str):
                data[_k] = re.sub(r"\*\*|`", "", data[_k])
        if isinstance(data.get("edit_location"), str):
            data["edit_location"] = re.sub(r",?\s*раздел\w*\s+OOS\b,?", ",", data["edit_location"], flags=re.I).strip(" ,")
        _shall = (data.get("edit_shall") or "").strip()
        # ЗАЯВЛЕНИЕ «СДЕЛАНО» БЕЗ ГОТОВОЙ ПРАВКИ — то же правило, что у перепроверки без ИИ (Т8, B3;
        # раньше: заглушки / числа без источника / «стало» = «было» / заявление при незавершённой замене;
        # заявление может стоять и только в correction — приёмка Т7, №10, №13, №21). Завершённая замена по
        # подтверждённому «было» без заглушек и чисел без источника — сделанная правка, даже если ИИ попутно
        # перечислил «чего не хватает» (приёмка: №47, №74)
        _oc = {"answer": answer_text, "correction": data.get("correction", ""), "edit_shall": _shall,
               "volume_edits": clean_vol_edits, "edit_was": data.get("edit_was", ""), "was_verified": was_verified,
               "no_change": no_change, "shall_unverified": shall_unverified, "unsupported_numbers": unsupported_nums,
               "calc_task": calc_task, "calc_numbers": calc_numbers, "missing_data": data.get("missing_data", ""),
               "foreign_pk_values": foreign_pk, "remark": r.text, "edit_location": data.get("edit_location", "")}
        overclaim_why = overclaim_reason(_oc) if answer_text else ""
        answer_overclaims = bool(overclaim_why)
        if answer_overclaims:
            answer_text = overclaim_text(_oc, overclaim_why)
        # адрес правки: из подтверждённого «было» (лист) или из текста замечания
        if _shall and not (data.get("edit_location") or "").strip():
            _from_remark = location_from_remark(r.text)
            _tv0 = (tv_by_idx.get(idx) or [""])[0]
            data["edit_location"] = (f"Том {_tv0}, " if _tv0 else "") + (_from_remark or "место уточнить")
        if was_verified:
            _src = _locate_in_hits(data.get("edit_was", ""), hits) or {}
            if _src.get("loc") and _src["loc"] not in (data.get("edit_location") or ""):
                data["edit_location"] = (data.get("edit_location") or "").rstrip(" ;") + f" ({_src['loc']})"
        # МЕСТО ПРАВКИ ПРОТИВ АДРЕСА ЗАМЕЧАНИЯ (v0.58; Т9/Т11: сверялся только номер тома) — пункт/таблица/приложение/
        # страница «где править» против адреса замечания; причина — в location_mismatch_reason
        location_item_why = _location_item_reason(project, {
            "remark": r.text, "edit_location": data.get("edit_location", ""), "target_volumes": tv_by_idx.get(idx, []),
            "volume_edits": clean_vol_edits})
        # источник для consistency = ТЕ ЖЕ фрагменты, что ушли модели в контекст
        # (раньше hits[:5] при контексте top_k=8 — сущности из фрагментов 6-8 давали
        # ложные «unsupported_refs»). Плюс текст самого замечания: норматив,
        # процитированный экспертом, — легитимная ссылка, а не «выдумка» ответа.
        src_text = "\n".join((h.get("text") or "") for h in ctx_sel[idx])
        cons = compare(src_text + "\n" + (r.text or ""),
                       answer_text + " " + data.get("correction", ""))

        # СЛАБАЯ ОПОРА НА ИСТОЧНИКИ (по итогам dex-ревью): для замечаний экспертизы
        # ответ «от себя» недопустим. Если retrieval НИЧЕГО не нашёл в ПД — помечаем
        # ответ, чтобы инженер проверил вручную (галлюцинация вероятна).
        low_support = not hits or not used_sources
        # ГЕЙТ ДОСТОВЕРНОСТИ: выдуманные нормативы/ЗВ/техника (consistency.issues)
        # или отсутствие опоры → принудительно снижаем confidence и помечаем.
        unsupported_refs = bool(cons.get("issues"))
        # КАЛИБРОВКА ПО ФАКТАМ (тестировщик №2, рек. 11): high — только дословное
        # «было» + непустое «стало» + ни одного неподтверждённого реквизита/числа +
        # есть источники; «Требуется»/нет источников → не выше medium; выдумки → low
        if unsupported_refs or low_support or unsupported or shall_unverified or no_change \
                or answer_overclaims or not _shall or foreign_pk:
            confidence = "low"
        elif was_verified and _shall and used_sources and not requires_docs and not location_mismatch \
                and not location_item_why and not no_change and not unsupported_nums:
            confidence = "high"
        else:
            confidence = "medium"

        # каскад: какие разделы затронет правка (по разделам источников; если ИИ не
        # атрибутировал — по найденным поиском, каскад носит справочный характер)
        affected_codes = sorted({s["section"] for s in (used_sources or srcs) if s.get("section")})
        cascade = downstream(project, affected_codes) if affected_codes else {"changed": [], "affected": []}

        # №10-6: категория из файла замечаний (если была колонка), иначе —
        # автоматическая классификация по тексту замечания
        category = (getattr(r, "category", "") or _classify_remark(r.text))
        # ПУСТОГО ОТВЕТА НЕ БЫВАЕТ (замечание юзера 06.09.2026: «(пусто) — так
        # быть не должно ни по одному замечанию: указывать, что данных нет, или
        # предложить варианты»). Если ИИ не ответил — заглушка с причиной,
        # найденными материалами и вариантами ответа; needs_ai=True — при
        # следующем запуске «Найти ответы» такое замечание переспрашивается.
        needs_ai = not answer_text
        if needs_ai:
            answer_text = _stub_answer(category, srcs, res.get("error"))
        answers.append({
            "number": r.number,
            "remark": r.text,
            "oos_volume": oos_by_num.get(str(r.number), ""),  # №10-5
            "category": category,
            "answer": answer_text,
            "needs_ai": needs_ai,
            "correction": data.get("correction", ""),
            # структурированная правка: где / было / стало / что приложить
            "edit_location": data.get("edit_location", ""),
            "edit_was": data.get("edit_was", ""),
            "edit_shall": data.get("edit_shall", ""),
            # ГДЕ НАЙДЕНО «БЫЛО» (ТЗ 08.09: «как было — том, страница, текст
            # страницы»): фрагмент контекста, в котором цитата действительно есть
            "edit_was_src": _locate_in_hits(data.get("edit_was", ""), hits) or {},
            "edit_was_unverified": data.get("edit_was_unverified", ""),
            "was_verified": was_verified,
            "was_score": was_score,
            "target_volumes": tv_by_idx.get(idx, []),
            "volume_edits": clean_vol_edits,
            "unsupported_requisites": unsupported,
            "location_mismatch": location_mismatch,
            # v0.58: «где править» не совпадает с адресом замечания внутри тома (пункт/таблица/приложение/страница);
            # причина — для эксперта (и для чужого тома тоже, location_mismatch)
            "location_item_mismatch": bool(location_item_why),
            "location_mismatch_reason": location_item_why or (
                _volume_mismatch_reason(data.get("edit_location", ""), tv_by_idx.get(idx, []))
                if location_mismatch else ""),
            "unsupported_numbers": unsupported_nums,
            "shall_unverified": shall_unverified,
            "shall_missing": shall_missing,
            "no_change": no_change,
            "answer_overclaims": answer_overclaims,
            "overclaim_reason": overclaim_why,          # Т8, B3: что сделать, чтобы правка стала готовой
            "calc_task": calc_task,
            "calc_numbers": calc_numbers,
            "foreign_pk_values": foreign_pk,
            "requires_docs": requires_docs,
            "attachments": data.get("attachments", []),
            "confidence": confidence,
            "missing_data": data.get("missing_data", ""),
            "sources": used_sources,
            "retrieved_sources": srcs,          # что реально нашёл поиск (прозрачность)
            "sources_unverified": sources_unverified,
            "unsupported_refs": unsupported_refs,
            "low_support": low_support,
            "consistency": cons,
            "cascade": cascade,
            "cascade_text": (explain_cascade(project, affected_codes, res=cascade)
                             if affected_codes else ""),
            "status": "proposed",          # proposed|accepted|rejected|edited
            "user_answer": None,
            "error": res.get("error"),
        })
        if progress:
            progress(idx + 1, len(remarks), f"Замечание {r.number}")

    return answers
    # Примечание: прежний kept-merge «не затирать принятые» теперь живёт выше —
    # в резюм-логике run_block1 (готовые ответы вообще не переспрашиваются).


_STUB_VARIANTS = {
    "Ввести данные": [
        "внести запрошенные данные в указанный пункт/таблицу тома по данным "
        "раздела-источника (ПОС, ПЗ, ИОС, изыскания) — см. материалы выше;",
        "если данных в ПД нет — запросить у заказчика / смежного раздела, до "
        "получения пометить место «◈ ВНЕСТИ» и отразить в ведомости недостающих данных.",
    ],
    "Доп. документы": [
        "приложить запрошенный документ (протокол, договор, справку, лицензию) и "
        "сослаться на него в томе;",
        "если документа нет — запросить у заказчика, указать срок представления;",
        "если документ не требуется — дать мотивированное пояснение со ссылкой на НПА.",
    ],
    "Нормативы": [
        "привести формулировку / расчёт в соответствие с указанным нормативом "
        "(проверить действующую редакцию);",
        "если норматив утратил силу — сослаться на действующий документ-замену.",
    ],
    "Правка по источникам": [
        "исправить указанное место тома по данным материалов выше;",
        "при расхождении данных между разделами — согласовать с разделом-источником "
        "(ПОС / ИОС / ПЗ) и внести единое значение во все тома;",
        "если замечание не подтверждается — дать мотивированное пояснение со ссылкой "
        "на лист тома.",
    ],
}


def _stub_answer(category: str, srcs: list[dict], error: str | None) -> str:
    """Текст вместо пустого ответа: причина, что найдено в базе, варианты."""
    reason = "ИИ не вернул ответ"
    if error:
        reason += f" ({str(error)[:220]})"
    L = [f"⚠ АВТОМАТИЧЕСКИЙ ОТВЕТ НЕ СФОРМИРОВАН: {reason}."]
    if srcs:
        L.append("По базе проекта найдены материалы по теме замечания:")
        L += [f"  — {s.get('file', '')} {s.get('loc', '')}".rstrip() for s in srcs[:5]]
    else:
        L.append("Данных по теме замечания в базе проекта НЕ НАЙДЕНО.")
    L.append("Варианты ответа (выберите и отредактируйте):")
    for i, v in enumerate(_STUB_VARIANTS.get(category) or _STUB_VARIANTS["Правка по источникам"],
                          start=1):
        L.append(f"  {i}) {v}")
    L.append("Повторить запрос к ИИ: вкладка СЕРВИС → выбрать рабочую модель → "
             "ОТВЕТЫ → «① Найти ответы» (такие ответы переспрашиваются).")
    return "\n".join(L)


def _save_merged(project: str, remarks: list, by_num: dict[str, dict],
                 cfg: Config, object_type: str, *, partial: bool) -> dict:
    """Собрать answers.json из готовых ответов (в порядке файла замечаний) и
    сохранить. partial=True — промежуточное сохранение между пакетами."""
    # РЕШЕНИЯ ПОЛЬЗОВАТЕЛЯ ПОБЕЖДАЮТ (ревью, high): пока фон генерирует,
    # пользователь мог принять/править/отклонить ответ в интерфейсе — версия
    # С ДИСКА главнее нашей в памяти, иначе очередное пакетное сохранение
    # молча откатывало бы его решение в «proposed».
    for n, a in {str(x.get("number")): x
                 for x in (load_answers(project) or {}).get("answers", [])}.items():
        # ТОЛЬКО принятые/правленые: «отклонён» означает «переспроси заново», и
        # возврат старого отклонённого ответа затирал бы свежесгенерированный
        # (находка аудита, critical). Если нового ответа ещё нет — старый
        # отклонённый остаётся как есть.
        if a.get("status") in ("accepted", "edited") or (
                a.get("status") == "rejected" and n not in by_num):
            by_num[n] = a
    ordered = [by_num[str(r.number)] for r in remarks if str(r.number) in by_num]
    known = {str(r.number) for r in remarks}
    # ответы прошлых прогонов на замечания, которых нет в текущем файле, — не
    # теряем (файл замечаний могли заменить), складываем в конец
    ordered += [a for n, a in by_num.items() if n not in known]
    out = {
        "project": project, "object_type": object_type,
        "block": 1, "count": len(ordered),
        "partial": bool(partial),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "provenance": _provenance(cfg, object_type),   # снимок пайплайна (атрибуция регрессий)
        "answers": ordered,
    }
    _save(project, out)
    return out


def _save(project: str, data: dict) -> Path:
    import os
    p = project_paths(project)["answers"]
    p.parent.mkdir(parents=True, exist_ok=True)
    # атомарно (tmp+replace, tmp уникален для процесса, замена с повторами):
    # «Стоп»/чтение из GUI не должны оставить answers.json битым (ревью)
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    _replace_atomic(tmp, p)
    return p


def reset_answers(project: str) -> None:
    """№10-4: полный сброс предложенных ответов (кнопка «🗑 Сбросить» в М4).
    Файл answers.json очищается; журнал решений decisions.jsonl сохраняется."""
    paths = project_paths(project)
    paths["answers"].parent.mkdir(parents=True, exist_ok=True)
    paths["answers"].write_text(
        json.dumps({"answers": [], "reset_at": datetime.now().isoformat()},
                   ensure_ascii=False, indent=1), encoding="utf-8")


def load_answers(project: str) -> dict[str, Any]:
    p = project_paths(project)["answers"]
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _audit_entry(data: dict, number: str, status: str,
                 user_answer: str | None) -> dict:
    """Строка append-only аудита decisions.jsonl со снимком принятого ответа."""
    ans_obj = next((a for a in data.get("answers", [])
                    if str(a["number"]) == str(number)), None)
    entry = {"ts": datetime.now().isoformat(), "number": number,
             "status": status, "user_answer": user_answer}
    if ans_obj is not None:
        from .. import __version__
        entry["snapshot"] = {
            "remark": ans_obj.get("remark", ""),
            "final": (ans_obj.get("user_answer") or ans_obj.get("answer") or "").strip(),
            "correction": ans_obj.get("correction", ""),
            "sources": ans_obj.get("sources", []),
            "confidence": ans_obj.get("confidence", ""),
            "low_support": bool(ans_obj.get("low_support")),
            "unsupported_refs": bool(ans_obj.get("unsupported_refs")),
            "generated_at": data.get("generated_at", ""),
            "version": __version__,
        }
    return entry


def _memorize(project: str, data: dict, number: str) -> None:
    """Пополнить память экспертизы принятым/правленым ответом (best-effort)."""
    try:
        from ..memory import record_one
        ans_obj = next((a for a in data.get("answers", [])
                        if str(a["number"]) == str(number)), None)
        if ans_obj:
            final = (ans_obj.get("user_answer") or ans_obj.get("answer") or "").strip()
            # sources может быть пуст (v0.26: ложный srcs[:3] убран) — раздел
            # берём из найденного поиском, иначе память few-shot потеряет секцию
            sec = ((ans_obj.get("sources") or ans_obj.get("retrieved_sources")
                    or [{}])[0]).get("section", "")
            record_one(remark=ans_obj.get("remark", ""), answer=final,
                       correction=ans_obj.get("correction", ""), section=sec,
                       project=project, number=number)
    except Exception:  # noqa: BLE001
        pass


def _locate_in_hits(text: str, hits: list[dict], limit: int = 8) -> dict | None:
    """В каком фрагменте контекста встречается цитата «было»: файл, место,
    выдержка страницы вокруг найденного. Точное вхождение — 1.0; иначе доля
    совпавших значимых слов (порог 0.5)."""
    import re as _re
    t = _re.sub(r"\s+", " ", (text or "")).strip().lower()
    if len(t) < 12:
        return None
    words = set(_re.findall(r"[а-яёa-z0-9]{4,}", t))
    best, best_score, best_pos = None, 0.0, 0
    for h in hits[:limit]:
        ht = _re.sub(r"\s+", " ", (h.get("text") or ""))
        htl = ht.lower()
        pos = htl.find(t[:80])
        if pos >= 0:
            score = 1.0
        else:
            hw = set(_re.findall(r"[а-яёa-z0-9]{4,}", htl))
            score = len(words & hw) / max(1, len(words))
            first = next((w for w in _re.findall(r"[а-яёa-z0-9]{4,}", t) if w in hw), "")
            pos = htl.find(first) if first else 0
        if score > best_score:
            best, best_score, best_pos = h, score, max(0, pos)
    if not best or best_score < 0.5:
        return None
    pl = best.get("payload") or {}
    ht = _re.sub(r"\s+", " ", (best.get("text") or ""))
    lo = max(0, best_pos - 160)
    return {"file": pl.get("file", ""), "loc": pl.get("loc", ""),
            "section": pl.get("section", ""), "score": round(best_score, 2),
            "snippet": ht[lo:lo + 600]}


_EDIT_FIELDS = ("answer", "correction", "edit_location", "edit_was", "edit_shall",
                "missing_data")


def accept_placement(project: str, number: str, volume: str, text: str, mode: str = "replace",
                     heading: str = "") -> dict:
    """УЗЕЛ 1: эксперт принял найденное программой место — текст абзаца тома становится
    дословным «было» (и в правке по этому тому), правка при записи вносится заменой.
    Храним текст, а не номер абзаца: том могут перезагрузить."""
    data = load_answers(project)
    by_num = {str(a.get("number")): a for a in data.get("answers", [])}
    a = by_num.get(str(number))
    if a is None:
        raise KeyError(f"замечание №{number} не найдено")
    text = (text or "").strip()
    pls = a.setdefault("placements", {})
    if mode == "insert":
        # ДОБАВЛЕНИЕ: эксперт разрешил вставку после заголовка пункта (авто-вставка выключена) — «было» не меняется
        if not (heading or "").strip():
            raise ValueError("не указан пункт для вставки")
        pls[str(volume or "")] = {"insert_after": heading.strip(),
                                  "accepted_at": datetime.now().isoformat(timespec="seconds")}
        if a.get("status") == "proposed":
            a["status"] = "accepted"
        _save(project, data)
        dec = project_paths(project)["decisions"]
        with dec.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_audit_entry(data, str(number), "placement", f"том {volume}: вставка после п. {heading}"),
                               ensure_ascii=False) + "\n")
        return a
    if len(text) < 12:
        raise ValueError("слишком короткий фрагмент места")
    if "_orig_was" not in pls:
        pls["_orig_was"] = a.get("edit_was") or ""
        pls["_orig_verified"] = bool(a.get("was_verified"))
    a["edit_was"] = text
    a["was_verified"] = True
    a["edit_was_unverified"] = ""
    a["edit_was_candidates"] = []
    pls[str(volume or "")] = {"was": text,
                                                         "accepted_at": datetime.now().isoformat(timespec="seconds")}
    ve = (a.get("volume_edits") or {}).get(str(volume or ""))
    if isinstance(ve, dict):
        ve["edit_was"] = text
        ve["was_verified"] = True
    if a.get("status") == "proposed":
        a["status"] = "accepted"
    _save(project, data)
    dec = project_paths(project)["decisions"]
    with dec.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_audit_entry(data, str(number), "placement", f"том {volume}: {text[:200]}"),
                           ensure_ascii=False) + "\n")
    return a


def edit_answer(project: str, number: str, fields: dict) -> dict:
    """РУЧНАЯ ПРАВКА ответа (ТЗ 08.09: таблица с возможностью редактирования):
    ответ / где / было / стало / приложить / не хватает. Статус → edited,
    user_answer = ответ; заглушка «без ИИ» снимается. След — в decisions.jsonl.
    Т9: и правки по томам — fields["volume_edits"] = {"6.1": {"edit_shall", "edit_was", "edit_location"}} (только
    присланные поля). Возвращает ответ с ключом warnings (список; в answers.json не пишется): например, эксперт
    поправил только верхнее «стало», а в тома уходят правки по томам."""
    import re as _re
    data = load_answers(project)
    by_num = {str(a.get("number")): a for a in data.get("answers", [])}
    a = by_num.get(str(number))
    if a is None:
        raise KeyError(f"замечание №{number} не найдено")
    # КАКИЕ ПОЛЯ ЭКСПЕРТ ДЕЙСТВИТЕЛЬНО ИЗМЕНИЛ (Т8, B1): форма присылает все поля сразу, а перепроверке
    # нужно знать, чьё «стало» и чей ответ — числа эксперта не «догадка ИИ», его ответ программа не
    # переписывает. Правленный до этой версии ответ — история неизвестна (Т8, проверка R3): экспертным
    # считаем только текст ответа (как volumes._expert_field), «стало» — когда эксперт изменит его сейчас
    if "expert_fields" not in a and a.get("status") == "edited":
        a["expert_fields"] = ["answer"]
    _before = {k: a.get(k) for k in _EDIT_FIELDS + ("attachments",)}
    for k in _EDIT_FIELDS:
        if k in fields:
            a[k] = str(fields.get(k) or "").strip()
    if "attachments" in fields:
        att = fields.get("attachments") or []
        if isinstance(att, str):
            att = [x.strip() for x in _re.split(r"[;\n]", att) if x.strip()]
        a["attachments"] = [str(x) for x in att]

    def _same(x, y) -> bool:
        if isinstance(x, list) or isinstance(y, list):
            return [str(v).strip() for v in (x or [])] == [str(v).strip() for v in (y or [])]
        return _re.sub(r"\s+", " ", str(x or "")).strip() == _re.sub(r"\s+", " ", str(y or "")).strip()
    _changed_f = [k for k in _before if k in fields and not _same(_before[k], a.get(k))]
    warnings: list[str] = []
    # ПРАВКИ ПО ТОМАМ (Т9, приёмка Т9-А: у 15 из 75 ответов в том уходит volume_edits[том]["edit_shall"], а форма
    # правила только верхнее «стало» — правка эксперта до тома не доходила, флаги по правкам по томам не снимались).
    # fields["volume_edits"] = {"6.1": {"edit_shall": …, "edit_was": …, "edit_location": …}} — только присланные поля,
    # сливаются с существующими; изменённое пишется в expert_fields как «volume_edits.6.1.edit_shall»
    _ve_changed, _ve_fields = _merge_volume_edits(a, fields.get("volume_edits"), _same, warnings)
    _changed_f += _ve_fields
    # верхнее «стало» — «лицо» ответа, скопированное из правки по тому (генерация: верхние поля пустые — берётся
    # первая правка по тому): эксперт поправил правку по тому, а верхнее поле он не трогал и оно совпадало со старой
    # правкой — идёт вслед, иначе в таблицах ответов печаталось бы старое «стало» ИИ с его метками
    for tok, old_shall in _ve_changed.items():
        if "edit_shall" not in _changed_f and old_shall.strip() and _same(a.get("edit_shall"), old_shall):
            a["edit_shall"] = str(((a.get("volume_edits") or {}).get(tok) or {}).get("edit_shall") or "")
            _changed_f.append("edit_shall")
            break
    # эксперт поправил ТОЛЬКО верхнее «стало», а в тома уходят правки по томам — сказать об этом, а не молчать
    if "edit_shall" in _changed_f and not _ve_fields:
        from .volumes import shall_parts
        _parts = shall_parts(a)
        own = [t for t, _s, _f in _parts if t]
        if own:
            warnings.append(f"у ответа правки по томам {', '.join(own)} — верхнее «стало» в "
                            f"{'эти тома' if any(not t for t, _s, _f in _parts) else 'тома'} не идёт, "
                            f"правьте правки по томам")
    a["expert_fields"] = sorted(set(a.get("expert_fields") or []) | set(_changed_f))
    # Т9fix (проверка Y1, №31, 54, 70): эксперт написал все правки по томам, а верхнее «стало» осталось текстом ИИ и
    # с ними не совпадает — флаги по нему больше не считаются (volumes.checked_shalls), но в карточке ответа оно
    # видно, поэтому сказать: сверить или очистить
    if _ve_fields and "edit_shall" not in _changed_f:
        from .volumes import _expert_field as _ef, stale_top
        if stale_top(a) and not _ef(a, "edit_shall"):
            warnings.append("верхнее «стало» осталось текстом ИИ и в тома не идёт (в тома уходят ваши правки по "
                            "томам) — сверьте его с правками по томам или очистите")
    a["status"] = "edited"
    a["user_answer"] = a.get("answer", "")
    a["needs_ai"] = False
    a["edited_at"] = datetime.now().isoformat(timespec="seconds")
    # ФЛАГИ ПО НОВОМУ ТЕКСТУ (ревью кода Т7: после ручной правки «стало» план брал старые
    # unsupported_entities_shall/shall_unverified — удалённая экспертом выдумка всё равно уводила
    # правку вручную, а новая не проверялась)
    if any(k in fields for k in ("edit_shall", "edit_was", "answer", "attachments", "correction", "volume_edits")):
        try:
            from .volumes import _reflag, volume_texts
            _texts = volume_texts(project)
            if _texts:
                _verify_ve_was(a, _ve_fields, _texts)
                _reflag(project, [a], _texts)
                a["flags_rechecked_at"] = datetime.now().isoformat(timespec="seconds")
        except Exception:  # noqa: BLE001 — перепроверка вторична, правка сохраняется
            a["flags_stale"] = True
    _save(project, data)
    dec = project_paths(project)["decisions"]
    with dec.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_audit_entry(data, str(number), "edited", a["user_answer"]),
                           ensure_ascii=False) + "\n")
    # предупреждения — в ответе вызова (интерфейс их показывает), в answers.json не сохраняются
    return dict(a, warnings=warnings)


_VE_EDIT_FIELDS = ("edit_shall", "edit_was", "edit_location")


def _merge_volume_edits(a: dict, sent, same, warnings: list[str]) -> tuple[dict[str, str], list[str]]:
    """Слить присланные правки по томам с ответом (Т9): только поля _VE_EDIT_FIELDS и только присланные; том — из
    правок ответа или его томов-адресатов (чужой том — предупреждение). → ({том: прежнее «стало»} у томов, где
    «стало» изменено; [имена изменённых полей «volume_edits.<том>.<поле>»])."""
    from .volumes import ve_field
    if not isinstance(sent, dict) or not sent:
        return {}, []
    ve = a.get("volume_edits")
    if not isinstance(ve, dict):
        ve = {}
    allowed = {str(t) for t in ve} | {str(t) for t in (a.get("target_volumes") or [])}
    shall_changed: dict[str, str] = {}
    changed: list[str] = []
    for tok, upd in sent.items():
        tok = str(tok).strip()
        if not isinstance(upd, dict) or not tok:
            continue
        if tok not in allowed:
            warnings.append(f"том {tok} не среди томов-адресатов ответа — правка по нему не принята")
            continue
        ed = ve.get(tok)
        if not isinstance(ed, dict):
            ed = {}
        for k in _VE_EDIT_FIELDS:
            if k not in upd:
                continue
            new = str(upd.get(k) or "").strip()
            old = str(ed.get(k) or "")
            if same(old, new):
                continue
            if k == "edit_shall":
                shall_changed[tok] = old
            if k == "edit_was":
                # «было» эксперта сверяется с томом заново (_verify_ve_was); прежняя цитата и её подтверждение — не его
                ed["was_verified"] = False
                ed["edit_was_unverified"] = ""
            ed[k] = new
            changed.append(ve_field(tok, k))
        ve[tok] = ed
    if changed:
        a["volume_edits"] = ve
    return shall_changed, changed


def _verify_ve_was(a: dict, changed_fields: list[str], texts: dict[str, str]) -> None:
    """«Было» правки по тому, которое написал эксперт, — подтверждено ли дословно в его томе (как reverify_answers);
    текст эксперта не подменяется цитатой."""
    from .volumes import ve_field, verify_was, _sliced
    for tok, ed in (a.get("volume_edits") or {}).items():
        if ve_field(tok, "edit_was") not in changed_fields or not isinstance(ed, dict):
            continue
        was = (ed.get("edit_was") or "").strip()
        if was and str(tok) in texts:
            ed["was_verified"] = bool(verify_was(was, _sliced(texts[str(tok)]))["verified"])


def set_decisions(project: str, decisions: list[dict]) -> dict:
    """ПАКЕТНОЕ принятие решений: [{number, status, user_answer?}, ...].

    Один load + один save + один append аудита вместо N полных перезаписей
    answers.json («Принять ВСЕ» на 75 замечаний — раньше 75 циклов чтения-записи)."""
    data = load_answers(project)
    by_num = {str(a.get("number")): a for a in data.get("answers", [])}
    applied: list[tuple[str, str, str | None]] = []
    for d in decisions:
        number = str(d.get("number"))
        status = d.get("status", "proposed")
        user_answer = d.get("user_answer")
        a = by_num.get(number)
        if a is None:
            continue
        a["status"] = status
        if user_answer is not None:
            a["user_answer"] = user_answer
        applied.append((number, status, user_answer))
    _save(project, data)
    # ИММУТАБЕЛЬНЫЙ АУДИТ (append-only): доказуемый след — что именно принято,
    # с каким текстом и источниками (снимок на момент решения).
    dec = project_paths(project)["decisions"]
    with dec.open("a", encoding="utf-8") as f:
        for number, status, user_answer in applied:
            f.write(json.dumps(_audit_entry(data, number, status, user_answer),
                               ensure_ascii=False) + "\n")
    for number, status, _ua in applied:
        if status in ("accepted", "edited"):
            _memorize(project, data, number)
    return data


def set_decision(project: str, number: str, *, status: str,
                 user_answer: str | None = None) -> dict:
    """Пользователь принимает/правит/отклоняет конкретное предложение."""
    return set_decisions(project, [{"number": number, "status": status,
                                    "user_answer": user_answer}])


# ─────────── фоновая генерация ответов (v0.33 — «как в индексации») ───────────
# Раньше «① Найти ответы» крутился в процессе интерфейса: час без прогресса,
# без пульса и стопа; обрыв вкладки убивал всё. Теперь — отдельный процесс с
# файлом состояния answers_state.json (прогресс/пульс/пауза), журналом
# answers_log.txt и возобновлением (готовые ответы не переспрашиваются).

_ANS_BG = False  # выставляется в True только в дочернем CLI-процессе


def _ans_state_path(project: str) -> Path:
    return project_paths(project)["root"] / "answers_state.json"


def read_answers_state(project: str) -> dict:
    p = _ans_state_path(project)
    if not p.exists():
        return {"status": "idle"}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"status": "idle"}


def _replace_atomic(tmp: Path, dst: Path) -> None:
    """tmp→dst с повторами: на Windows os.replace падает PermissionError, если
    другой процесс в этот миг читает dst (ревью; open() без FILE_SHARE_DELETE)."""
    import time
    for _ in range(6):
        try:
            tmp.replace(dst)
            return
        except PermissionError:
            time.sleep(0.15)
    tmp.replace(dst)


def write_answers_state(project: str, st: dict) -> None:
    import os
    import threading
    global _ANS_WRITE_LOCK
    try:
        _ANS_WRITE_LOCK
    except NameError:
        _ANS_WRITE_LOCK = threading.Lock()
    with _ANS_WRITE_LOCK:
        st["updated_at"] = st["heartbeat"] = datetime.now().isoformat(timespec="seconds")
        p = _ans_state_path(project)
        p.parent.mkdir(parents=True, exist_ok=True)
        # tmp уникален ДЛЯ ПРОЦЕССА (ревью: GUI и фон писали один tmp-путь —
        # межпроцессная коллизия при одновременной записи)
        tmp = p.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        _replace_atomic(tmp, p)


def _ans_progress(project: str, total: int, done: int, message: str,
                  status: str = "running") -> None:
    import os
    st = read_answers_state(project)
    st.update({"status": status, "total": int(total), "done": int(done),
               "message": message})
    if status == "running":
        st["pid"] = os.getpid() if _ANS_BG else int(st.get("pid") or 0)
    else:
        st["pid"] = 0
    write_answers_state(project, st)
    print(f"[block1] {message}", flush=True)


# Стоп — ОТДЕЛЬНЫМ файлом-флагом, а не полем в state (ревью: чтение-изменение-
# запись state из двух процессов затирало флаг — «Стоп» терялся).
def _ans_stop_flag(project: str) -> Path:
    return project_paths(project)["root"] / "answers_stop.flag"


def _ans_stop_requested(project: str) -> bool:
    return _ans_stop_flag(project).exists()


answers_stop_requested = _ans_stop_requested  # публичное имя для GUI


def request_answers_stop(project: str) -> None:
    try:
        _ans_stop_flag(project).touch()
    except OSError:
        pass


def clear_answers_stop(project: str) -> None:
    try:
        _ans_stop_flag(project).unlink(missing_ok=True)
    except OSError:
        pass


def answers_running(project: str) -> bool:
    """True = фоновая генерация жива (running/starting + свежий пульс).
    Пульс «из будущего» (перевод часов, файл с другой машины) считаем живым —
    иначе открывался бы двойной запуск (ревью)."""
    st = read_answers_state(project)
    if st.get("status") not in ("running", "starting"):
        return False
    try:
        age = (datetime.now() - datetime.fromisoformat(
            st.get("heartbeat") or "")).total_seconds()
    except (ValueError, TypeError):
        return False
    return age < 60


def stop_answers(project: str, *, hard: bool = False) -> bool:
    """«⏹ Стоп» (hard=False) — МЯГКО: флаг, генерация остановится после
    текущего пакета, всё готовое сохранено. «✋ Прервать» (hard=True) — жёстко:
    завершить процесс, но ТОЛЬКО опознанный как наш воркер (по командной
    строке) — не слепой kill по pid (ревью: pid мог переиспользоваться)."""
    import os
    import signal
    request_answers_stop(project)
    st = read_answers_state(project)
    if not hard:
        if st.get("status") in ("running", "starting"):
            st["message"] = ("⏹ Останавливаюсь после текущего пакета… "
                             "(готовые ответы сохранены)")
            write_answers_state(project, st)
        else:  # процесса нет — просто зафиксировать паузу
            st.update({"status": "paused", "pid": 0,
                       "message": "⏹ Остановлено. «⏯ Продолжить» доделает."})
            write_answers_state(project, st)
        return True
    pid = int(st.get("pid") or 0)
    if pid and pid != os.getpid():
        from ..core.session_guard import _cmdline
        if "block1_answers" in _cmdline(pid).lower():
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
    st = read_answers_state(project)
    st.update({"status": "paused", "pid": 0,
               "message": "✋ Прервано. Пакет в работе не сохранился; "
                          "«⏯ Продолжить» доделает оставшиеся."})
    write_answers_state(project, st)
    return True


def answers_log_path(project: str) -> Path:
    return project_paths(project)["root"] / "answers_log.txt"


def start_answers_background(project: str, *, object_type: str | None = None,
                             remarks_path: str | None = None) -> int:
    """Запустить генерацию ответов ОТДЕЛЬНЫМ процессом (переживает перерисовки
    интерфейса и закрытие вкладки). Возвращает pid (0 = не удалось/уже идёт)."""
    import os
    import subprocess
    import sys
    from ..paths import APP_ROOT
    # ЗАЩИТА ОТ ДВОЙНОГО ЗАПУСКА (ревью, high): disabled-кнопка в интерфейсе не
    # останавливает второй клик, пришедший до перерисовки — два процесса
    # отвечали бы на одни замечания (двойной расход API).
    if answers_running(project):
        return 0
    st = read_answers_state(project)
    st.update({"status": "starting", "pid": 0,
               "message": "Запуск фонового процесса…"})
    write_answers_state(project, st)
    lp = answers_log_path(project)
    lp.parent.mkdir(parents=True, exist_ok=True)
    logf = open(lp, "ab")  # журнал ДОПИСЫВАЕТСЯ (история прогонов непрерывна)
    logf.write(f"\n===== {datetime.now().isoformat(timespec='seconds')} "
               f"генерация ответов: {project} =====\n".encode("utf-8"))
    logf.flush()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    args = [sys.executable, "-m", "pmoos.pipeline.block1_answers",
            "--project", project]
    if object_type:
        args += ["--object-type", object_type]
    if remarks_path:
        args += ["--remarks", str(remarks_path)]
    kwargs: dict[str, Any] = {"env": env, "cwd": str(APP_ROOT),
                              "stdout": logf, "stderr": logf}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000200 | 0x00000008  # NEW_GROUP | DETACHED
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(args, **kwargs)
    except Exception as e:  # noqa: BLE001
        err = f"Не удалось запустить фоновый процесс: {e}"
        logf.write((err + "\n").encode("utf-8"))
        logf.close()
        st = read_answers_state(project)
        st.update({"status": "error", "pid": 0, "message": err})
        write_answers_state(project, st)
        return 0
    logf.close()  # дескриптор унаследован дочерним процессом
    return proc.pid


def _start_ans_heartbeat(project: str) -> None:
    """Пульс каждые 5 с — по нему видно, что процесс жив во время долгого
    вызова ИИ (reasoner может думать минутами)."""
    import os
    import threading
    import time

    def beat() -> None:
        while True:
            time.sleep(5)
            try:
                st = read_answers_state(project)
                if int(st.get("pid") or 0) != os.getpid():
                    return
                if st.get("status") != "running":
                    return
                write_answers_state(project, st)
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=beat, daemon=True).start()


def _main() -> None:
    import argparse
    import os
    import traceback
    global _ANS_BG
    ap = argparse.ArgumentParser(description="Фоновая генерация ответов STR.RAG (Блок 1)")
    ap.add_argument("--project", required=True)
    ap.add_argument("--object-type", default=None)
    ap.add_argument("--remarks", default=None)
    a = ap.parse_args()
    _ANS_BG = True
    print(f"[block1] старт: проект «{a.project}», pid={os.getpid()}", flush=True)
    st = read_answers_state(a.project)
    # самозащита от параллельного двойника: другой ЖИВОЙ pid уже отвечает
    _other = int(st.get("pid") or 0)
    if st.get("status") == "running" and _other and _other != os.getpid():
        try:
            age = (datetime.now() - datetime.fromisoformat(
                st.get("heartbeat") or "")).total_seconds()
        except (ValueError, TypeError):
            age = 1e9
        if age < 60:
            print(f"[block1] уже работает pid={_other} — выходим без дубля", flush=True)
            return
    st.update({"status": "running", "pid": os.getpid(),
               "message": "Подготовка (разбор файла замечаний)…"})
    write_answers_state(a.project, st)
    clear_answers_stop(a.project)   # старый флаг «Стоп» не глушит новый запуск
    _start_ans_heartbeat(a.project)
    try:
        run_block1(a.project, object_type=a.object_type, remarks_path=a.remarks)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        st = read_answers_state(a.project)
        st.update({"status": "error", "pid": 0,
                   "message": f"Ошибка: {e}. Готовые ответы сохранены — "
                              f"«⏯ Продолжить» доделает остальные."})
        write_answers_state(a.project, st)


if __name__ == "__main__":
    _main()
