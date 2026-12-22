"""Состав проектной документации по Постановлению Правительства РФ №87
«О составе разделов проектной документации и требованиях к их содержанию».

Здесь учтены замечания пользователя:
  * «разделов больше, чем показывает приложение» — даны полные составы;
  * «меняется линейный/площадной — должны меняться автоматом разделы, которые
     нужны в составе ПД» — два набора (площадной/линейный) и required_sections();
  * ТКР — это Раздел 3 ИМЕННО для линейных объектов
     («Технологические и конструктивные решения линейного объекта»),
     поэтому ТКР появляется в составе только при object_type='линейный'.

Каждый раздел: code, num (номер по ПП-87), name, short (аббревиатура),
keywords (для авто-распознавания по имени файла), is_oos (целевой раздел),
is_source (является источником данных для ответов по ООС).
"""
from __future__ import annotations

import re

# Нумерацию уже разобранных комплектов сохраняем. Это схема старой версии
# программы, а не утверждение о применимой к конкретному проекту редакции.
LEGACY_SCHEME = "legacy"
CURRENT_SCHEME = "pp87-2025-10-21"
LEGACY_AREAL: list[dict] = [
    {"code": "PZ",   "num": "1",    "short": "ПЗ",   "name": "Пояснительная записка"},
    {"code": "PZU",  "num": "2",    "short": "СПОЗУ","name": "Схема планировочной организации земельного участка"},
    {"code": "AR",   "num": "3",    "short": "АР",   "name": "Архитектурные решения"},
    {"code": "KR",   "num": "4",    "short": "КР",   "name": "Конструктивные и объёмно-планировочные решения", "is_source": True},
    {"code": "IOS",  "num": "5",    "short": "ИОС",  "name": "Сведения об инженерном оборудовании, о сетях инженерно-технического обеспечения"},
    # ЭОМ/ОВиК/ГС — реальные источники выбросов/шума (ДЭС, вентвыбросы, котельная,
    # газоснабжение), поэтому помечены is_source: раньше их чанки жёстко исключались
    # из поиска источников для ООС, и данные по выбросам инж.систем терялись.
    {"code": "IOS_EOM","num": "5.1","short": "ЭОМ",  "name": "Система электроснабжения", "is_source": True},
    {"code": "IOS_VK", "num": "5.2","short": "ВК",   "name": "Система водоснабжения"},
    {"code": "IOS_VO", "num": "5.3","short": "ВО",   "name": "Система водоотведения"},
    {"code": "IOS_OV", "num": "5.4","short": "ОВиК", "name": "Отопление, вентиляция и кондиционирование", "is_source": True},
    {"code": "IOS_SS", "num": "5.5","short": "СС",   "name": "Сети связи"},
    {"code": "IOS_GS", "num": "5.6","short": "ГС",   "name": "Система газоснабжения", "is_source": True},
    {"code": "IOS_TH", "num": "5.7","short": "ТХ",   "name": "Технологические решения", "is_source": True},
    {"code": "POS",  "num": "6",    "short": "ПОС",  "name": "Проект организации строительства", "is_source": True},
    {"code": "POD",  "num": "7",    "short": "ПОД",  "name": "Проект организации работ по сносу и демонтажу"},
    {"code": "OOS",  "num": "8",    "short": "ПМООС","name": "Перечень мероприятий по охране окружающей среды", "is_oos": True, "is_source": True},
    {"code": "PB",   "num": "9",    "short": "ПБ",   "name": "Мероприятия по обеспечению пожарной безопасности"},
    {"code": "ODI",  "num": "10",   "short": "ОДИ",  "name": "Мероприятия по обеспечению доступа инвалидов"},
    {"code": "EE",   "num": "10.1", "short": "ЭЭ",   "name": "Мероприятия по обеспечению соблюдения требований энергетической эффективности"},
    {"code": "SM",   "num": "11",   "short": "СМ",   "name": "Смета на строительство"},
    {"code": "GOCHS","num": "11.1", "short": "ГОЧС", "name": "Перечень мероприятий по гражданской обороне, мероприятий по предупреждению ЧС"},
    {"code": "OTHER","num": "12",   "short": "ИД",   "name": "Иная документация в случаях, предусмотренных законами"},
]

# --- состав для ЛИНЕЙНЫХ объектов (трубопроводы, дороги, ЛЭП и т.п.) ---------
LEGACY_LINEAR: list[dict] = [
    {"code": "PZ",   "num": "1",  "short": "ПЗ",  "name": "Пояснительная записка"},
    {"code": "PPO",  "num": "2",  "short": "ППО", "name": "Проект полосы отвода"},
    {"code": "TKR",  "num": "3",  "short": "ТКР", "name": "Технологические и конструктивные решения линейного объекта. Искусственные сооружения", "is_source": True},
    {"code": "ZSS",  "num": "4",  "short": "ЗСС", "name": "Здания, строения и сооружения, входящие в инфраструктуру линейного объекта", "is_source": True},
    {"code": "POS",  "num": "5",  "short": "ПОС", "name": "Проект организации строительства", "is_source": True},
    {"code": "POD",  "num": "6",  "short": "ПОД", "name": "Проект организации работ по сносу и демонтажу"},
    {"code": "OOS",  "num": "7",  "short": "ПМООС","name": "Мероприятия по охране окружающей среды", "is_oos": True, "is_source": True},
    {"code": "PB",   "num": "8",  "short": "ПБ",  "name": "Мероприятия по обеспечению пожарной безопасности"},
    {"code": "SM",   "num": "9",  "short": "СМ",  "name": "Смета на строительство"},
    {"code": "GOCHS","num": "9.1","short": "ГОЧС","name": "Перечень мероприятий по гражданской обороне, предупреждению ЧС"},
    {"code": "OTHER","num": "10", "short": "ИД",  "name": "Иная документация"},
]

# ПП №87, пп. 3(1), 3(2). Порядок задаёт номер раздела для строительства.
# При реконструкции и капремонте состав определяется заданием (п. 3(3)).
_AREAL = "PZ PZU AR KR IOS IOS_TH POS OOS PB SAFE ODI SM OTHER"
_LINEAR = "PZ PPO TKR ZSS POS OOS PB SAFE SM OTHER"
_EXTRA_CODES = {"POD", "EE", "GOCHS"}


def _current_sections(linear: bool) -> list[dict]:
    previous = LEGACY_LINEAR if linear else LEGACY_AREAL
    by_code = {s["code"]: dict(s) for s in previous}
    by_code["SAFE"] = {"code": "SAFE", "short": "ТБЭ", "name": (
        "Требования к обеспечению безопасной эксплуатации линейного объекта" if linear else
        "Требования к обеспечению безопасной эксплуатации объектов капитального строительства")}
    if not linear:
        by_code["AR"]["name"] = "Объёмно-планировочные и архитектурные решения"
        by_code["KR"]["name"] = "Конструктивные решения"
        by_code["IOS"]["name"] = "Сведения об инженерном оборудовании, о сетях и системах инженерно-технического обеспечения"
        by_code["IOS_TH"]["condition"] = "Для непроизводственного объекта требуется при указании в задании на проектирование"
        by_code["OOS"]["name"] = "Мероприятия по охране окружающей среды"
        by_code["ODI"]["name"] = "Мероприятия по обеспечению доступа инвалидов к объекту капитального строительства"
    by_code["SM"].update(name="Смета на строительство, реконструкцию, капитальный ремонт, снос объекта капитального строительства",
                         condition="В случаях, указанных в п. 3(4) Положения")
    by_code["OTHER"].update(name="Иная документация", condition="В случаях, предусмотренных нормативными правовыми актами РФ")
    out = []
    for num, code in enumerate((_LINEAR if linear else _AREAL).split(), 1):
        out.append(dict(by_code[code], num=str(num)))
        if code == "IOS":
            # Внутренние коды томов остаются доступны поиску. Это части разд. 5,
            # а не шесть отдельно обязательных разделов. ТХ теперь раздел 6.
            out.extend(dict(s, parent="IOS") for s in previous if s["num"].startswith("5.") and s["code"] != "IOS_TH")
    return out


SECTIONS_AREAL = _current_sections(False)
SECTIONS_LINEAR = _current_sections(True)


def section_scheme(*records: dict | None) -> str:
    """Данные без метки, уже содержащие файлы, сохраняют прежнюю нумерацию."""
    for record in records:
        if not record:
            continue
        if record.get("section_scheme") in (LEGACY_SCHEME, CURRENT_SCHEME):
            return record["section_scheme"]
        if record.get("files") or record.get("sections_required"):
            return LEGACY_SCHEME
    return CURRENT_SCHEME


# --- инженерные изыскания (не разделы ПД, но ИСТОЧНИКИ данных для ООС) -------
SURVEYS: list[dict] = [
    {"code": "IEI",  "short": "ИЭИ",  "name": "Инженерно-экологические изыскания", "is_source": True},
    {"code": "IGMI", "short": "ИГМИ", "name": "Инженерно-гидрометеорологические изыскания", "is_source": True},
    {"code": "IGI",  "short": "ИГИ",  "name": "Инженерно-геологические изыскания", "is_source": True},
    {"code": "IGDI", "short": "ИГДИ", "name": "Инженерно-геодезические изыскания"},
    {"code": "IGEI", "short": "ИГЭИ", "name": "Инженерно-геотехнические изыскания"},
]

# ключевые слова распознавания: short-токены (целое слово) + длинные подстроки
KEYWORDS: dict[str, dict] = {
    "OOS":   {"tok": ["оос", "пмоос", "ос"], "sub": ["охран окружающ", "экологическ обоснов"]},
    "SAFE":  {"tok": ["тбэ", "тбэо"], "sub": ["безопасной эксплуатац"]},
    "TKR":   {"tok": ["ткр"], "sub": ["технологическ и конструктивн", "конструктивн решения линейн", "искусственные сооружен"]},
    "POS":   {"tok": ["пос"], "sub": ["организац строительств", "организации строительства"]},
    "POD":   {"tok": ["под"], "sub": ["организац работ по сносу", "снос", "демонтаж"]},
    "IEI":   {"tok": ["иэи"], "sub": ["инженерно-экологическ", "инженерно экологическ", "экологическ изыскан"]},
    "IGMI":  {"tok": ["игми"], "sub": ["гидрометеоролог"]},
    "IGI":   {"tok": ["иги"], "sub": ["инженерно-геологическ", "геологическ изыскан"]},
    "IGDI":  {"tok": ["игди"], "sub": ["геодезическ"]},
    "PZ":    {"tok": ["пз"], "sub": ["пояснительн записк"]},
    "PZU":   {"tok": ["пзу", "спозу"], "sub": ["планировочн организац земельн"]},
    "AR":    {"tok": ["ар"], "sub": ["архитектурн решен", "объёмно планировочн", "объемно планировочн"]},
    "KR":    {"tok": ["кр"], "sub": ["конструктивн"]},
    "IOS":   {"tok": ["иос"], "sub": ["инженерн оборудован", "сети инженерно-техническ"]},
    "IOS_EOM":{"tok": ["эом"], "sub": ["электроснабжен"]},
    "IOS_VK":{"tok": ["вк"], "sub": ["водоснабжен"]},
    "IOS_VO":{"tok": ["во"], "sub": ["водоотведен"]},
    "IOS_OV":{"tok": ["ов", "овик"], "sub": ["отоплен", "вентиляц", "кондиционирован"]},
    "IOS_SS":{"tok": ["сс"], "sub": ["сети связи", "слаботочн"]},
    "IOS_GS":{"tok": ["гс"], "sub": ["газоснабжен"]},
    "IOS_TH":{"tok": ["тх"], "sub": ["технологическ решен"]},
    "PPO":   {"tok": ["ппо"], "sub": ["полос отвод"]},
    "ZSS":   {"tok": ["зсс"], "sub": ["здания строения и сооружен"]},
    "PB":    {"tok": ["пб"], "sub": ["пожарн безопасност"]},
    "ODI":   {"tok": ["оди"], "sub": ["доступ инвалид", "маломобильн"]},
    "EE":    {"tok": ["ээ"], "sub": ["энергетическ эффективн", "энергоэффективн"]},
    "SM":    {"tok": ["см", "сметы", "смета"], "sub": ["сметн", "сметная документац"]},
    "GOCHS": {"tok": ["гочс", "итм"], "sub": ["гражданск оборон", "чрезвычайн ситуац", "предупреждению чс"]},
}

VERSION_HINTS = [
    (re.compile(r"\bкорр\w*", re.I), "корректировка"),
    (re.compile(r"\bиспр\w*", re.I), "исправленная"),
    (re.compile(r"\bизм\w*", re.I), "с изменениями"),
    (re.compile(r"\bфинал\w*|\bfinal\b", re.I), "финальная"),
    (re.compile(r"\bред\w*\.?\s*\d+|\brev\.?\s*\d+", re.I), "редакция"),
    (re.compile(r"\bv\s*\.?\s*(\d+)", re.I), "версия"),
    (re.compile(r"\b(\d{2})[._-](\d{2})[._-](\d{2,4})\b"), "дата"),
]


def all_sections() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for s in SECTIONS_AREAL + SECTIONS_LINEAR + SURVEYS:
        out.setdefault(s["code"], s)
    for s in LEGACY_AREAL:
        if s["code"] in _EXTRA_CODES:
            out.setdefault(s["code"], dict(s, num=""))
    return out


def required_sections(object_type: str, *, scheme: str = CURRENT_SCHEME) -> list[dict]:
    """Каталог разделов и подразделов, включая применимые при отдельных условиях."""
    linear = str(object_type).lower().startswith("лин")
    if scheme == LEGACY_SCHEME:
        base = LEGACY_LINEAR if linear else LEGACY_AREAL
    else:
        base = SECTIONS_LINEAR if linear else SECTIONS_AREAL
    return [dict(s) for s in base]


def missing_sections(catalog: list[dict], present: set[str]) -> list[dict]:
    """Базовые разделы без самостоятельного требования каждого тома ИОС."""
    parents = {s["parent"] for s in catalog if s.get("parent") and s["code"] in present}
    return [s for s in catalog if not s.get("parent") and not s.get("condition")
            and s["code"] not in present and s["code"] not in parents]


def _section(code: str, object_type: str, scheme: str) -> dict:
    if object_type:
        item = next((s for s in required_sections(object_type, scheme=scheme) if s["code"] == code), None)
        if item:
            return item
        return {}
    return all_sections().get(code, {})


def section_name(code: str, object_type: str = "", *, scheme: str = CURRENT_SCHEME) -> str:
    s = _section(code, object_type, scheme) or all_sections().get(code)
    return f"{s['short']} — {s['name']}" if s else code


def section_num(code: str, object_type: str = "", *, scheme: str = CURRENT_SCHEME) -> str:
    """Номер раздела по ПП-87 (например '8' или '5.4'); '' если неизвестно."""
    s = _section(code, object_type, scheme)
    return s.get("num", "") if s else ""


def section_short(code: str) -> str:
    """Краткая аббревиатура раздела (ПМООС/ПОС/ТКР...); сам код, если неизвестно."""
    s = all_sections().get(code)
    return s.get("short", code) if s else code


# ЦЕЛЕВЫЕ РАЗДЕЛЫ (ТЗ 30.07.2026): приложение готовит ответы и генерацию не
# только по ООС, но и по ИЭИ, ОЦЕНКЕ (ОВОС) и другим разделам строительной ПД.
# Для каждого целевого раздела — свой набор источников: ответ по ИЭИ опирается
# на другие тома, чем ответ по ПМООС.
TARGET_SECTIONS: dict[str, dict] = {
    "OOS": {
        "short": "ООС", "name": "Перечень мероприятий по охране окружающей среды (ПМООС)",
        "extra_sources": ["IEI", "IGMI", "IGI", "IGEI"],
    },
    "IEI": {
        "short": "ИЭИ", "name": "Инженерно-экологические изыскания",
        "extra_sources": ["IGMI", "IGI", "IGEI", "IGDI", "OOS"],
    },
    "OCENKA": {
        # по эталону пользователя («Оценка п. Пересыпь», ФГБУ «Главрыбвод»):
        # ОЦЕНКА = оценка воздействия на водные биоресурсы, не общая ОВОС
        "short": "ОЦЕНКА",
        "name": "Оценка воздействия на водные биологические ресурсы",
        "extra_sources": ["IEI", "IGMI", "OOS"],
    },
}

DEFAULT_TARGET = "OOS"


def target_sections() -> list[dict]:
    """Список целевых разделов для выбора в интерфейсе."""
    return [{"code": c, **v} for c, v in TARGET_SECTIONS.items()]


def target_name(code: str) -> str:
    t = TARGET_SECTIONS.get(code or DEFAULT_TARGET) or TARGET_SECTIONS[DEFAULT_TARGET]
    return t["name"]


def target_short(code: str) -> str:
    t = TARGET_SECTIONS.get(code or DEFAULT_TARGET) or TARGET_SECTIONS[DEFAULT_TARGET]
    return t["short"]


def source_section_codes(object_type: str, target: str = DEFAULT_TARGET) -> list[str]:
    """Коды разделов-ИСТОЧНИКОВ для ответов по ЦЕЛЕВОМУ разделу.

    Базовый набор (ТКР/ПОС/КР/ТХ…) задаётся флагом is_source в составе ПД,
    к нему добавляются изыскания и специфичные для целевого раздела источники."""
    codes = [s["code"] for s in required_sections(object_type) if s.get("is_source")]
    codes += [s["code"] for s in SURVEYS if s.get("is_source")]
    t = TARGET_SECTIONS.get(target or DEFAULT_TARGET) or TARGET_SECTIONS[DEFAULT_TARGET]
    codes += list(t.get("extra_sources") or [])
    codes.append(target or DEFAULT_TARGET)      # сам целевой раздел тоже источник
    return sorted({c for c in codes if c in
                   {s["code"] for s in required_sections(object_type)}
                   | {s["code"] for s in SURVEYS}})


def detect_version_hint(filename: str) -> str | None:
    # заменяем разделители на пробелы, чтобы _корр_ и -v2 распознавались
    name = re.sub(r"[._\-]+", " ", filename or "")
    hits = [label for rx, label in VERSION_HINTS if rx.search(name)]
    return ", ".join(dict.fromkeys(hits)) or None


def classify_filename(filename: str, object_type: str = "площадной", top: int = 3, *,
                      scheme: str = CURRENT_SCHEME) -> list[dict]:
    """Эвристическое определение раздела по имени файла.
    Возвращает ранжированный список [{code, score, name}]."""
    import unicodedata
    # NFKC: «ё»→«е» здесь НЕ трогаем, но убираем неразрывные пробелы/лигатуры/
    # экзотические формы, из-за которых токены не совпадали с ключевыми словами
    name = unicodedata.normalize("NFKC", filename or "").lower()
    # нормализуем разделители
    norm = re.sub(r"[._\-]+", " ", name)
    tokens = set(re.findall(r"[а-яёa-z0-9]+", norm))
    # «ПОС1», «ООС2» и т.п. — аббревиатура с приклеенной цифрой тома должна
    # матчиться на токен без цифры (реальные имена: «...П-1-ПОС1.pdf»)
    for t in list(tokens):
        t2 = re.sub(r"\d+$", "", t)
        if len(t2) >= 2 and t2 != t:
            tokens.add(t2)
    catalog = required_sections(object_type, scheme=scheme)
    valid = {s["code"] for s in catalog} | {s["code"] for s in SURVEYS} | _EXTRA_CODES

    scores: dict[str, float] = {}
    for code, kw in KEYWORDS.items():
        if code not in valid:
            continue
        sc = 0.0
        for t in kw.get("tok", []):
            if t in tokens:
                # более длинные/специфичные токены ценнее
                sc += 5.0 + 0.5 * len(t)
        for sub in kw.get("sub", []):
            parts = sub.split()
            if parts and all(p in norm for p in parts):
                sc += 3.0
        if sc:
            scores[code] = sc

    # «Раздел N[.M]» по НОМЕРУ ПП-87 (файлы часто называются «Раздел 3.1.1 …»
    # без аббревиатур — раньше такие уходили в UNKNOWN). Точный номер ценнее;
    # если точного нет в составе — поднимаемся к родителю (3.1.1 → 3.1 → 3).
    # реальные имена томов: «Раздел ПД №10_...» — допускаем «ПД» между словом
    # «раздел» и номером. ВАЖНО: NFKC-нормализация превращает символ «№» в
    # буквы «no» — поэтому матчим и «№», и «no»/«n» (раньше такие файлы
    # уходили в UNKNOWN именно из-за этого).
    m = re.search(r"(?:под)?раздел[аы]?\s*(?:пд\s*)?(?:№|no|n)?\s*(\d+(?:\.\d+)*)", name)
    if m:
        by_num = {s["num"]: s["code"] for s in catalog}
        # В старых комплектах «Раздел 7 ПМООС» возможен и сегодня. При
        # расхождении названия с номером сохраняем название первым кандидатом.
        probe, bonus = m.group(1), (2.0 if scores else 6.0)
        while probe:
            code = by_num.get(probe)
            if code:
                scores[code] = scores.get(code, 0.0) + bonus
                break
            probe = probe.rsplit(".", 1)[0] if "." in probe else ""
            bonus = 1.0 if scores else 4.0

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:top]
    names = all_sections()
    return [{"code": c, "score": round(s, 1),
             "name": section_name(c, object_type, scheme=scheme), "short": names.get(c, {}).get("short", c)}
            for c, s in ranked]


def guess_object_type(filenames: list[str]) -> str:
    """Грубая авто-оценка типа объекта по набору имён файлов."""
    blob = " ".join(filenames).lower()
    linear_signals = ["ппо", "полос отвод", "линейн", "трасс", "км ", "трубопровод",
                      "газопровод", "нефтепровод", "автомобильн дорог", "лэп", "ткр"]
    score = sum(1 for s in linear_signals if s in blob)
    return "линейный" if score >= 2 else "площадной"
