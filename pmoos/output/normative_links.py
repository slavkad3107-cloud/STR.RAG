"""Проверка обозначения стандарта вместе с его пунктом по тексту источника.

Здесь проверяется наличие ссылки. Юридическая сила и применимость документа
требуют самостоятельной проверки специалистом.
"""

from functools import lru_cache
import re
from typing import NamedTuple


_DASHES = str.maketrans("‐‑‒–—−", "------")
_STANDARD = re.compile(
    r"(?<!\w)(?P<family>ГОСТ(?:\s*Р)?|СП|СНиП|СанПиН|РД|ОДМ|ВСН|МУ|ГН|(?:ISO|ИСО)(?:\s*/\s*(?:IEC|МЭК))?)"
    r"\s*№?\s*(?P<number>\d+(?:(?:[./:]|\s*[‐‑‒–—−-]\s*)\d+)*)(?!\w)",
    re.I,
)
_POINT = (
    r"(?<!\w)(?P<kind>пп?\.?|пункт[а-яё]{0,3}|подпункт[а-яё]{0,3}|разд\.|раздел[а-яё]{0,3}|"
    r"табл\.|таблиц[а-яё]{1,3}|приложени[а-яё]{1,2})\s*"
    r"(?P<value>[А-ЯЁA-Z]?\d+(?:\.\d+)*(?:(?:\s*[,‐‑‒–—−-]\s*|\s+и\s+)\d+(?:\.\d+)*)*)(?!\w)"
)
_LEFT = re.compile(_POINT + r"\s*$", re.I)
_RIGHT = re.compile(r"^\s*[,:(]?\s*" + _POINT, re.I)
_NEG_BEFORE = re.compile(
    r"\b(?:не\s+(?:применя\w*|использ\w*|учитыва\w*|соответству\w*)|взамен|вместо|исключи\w*|"
    r"отмен[её]\w*|недействующ\w*|устаревш\w*|утративш\w*\s+силу|ошибочн\w*|неверн\w*|"
    r"исправи\w*|подтверди\w*|провери\w*|уточни\w*)"
    r"(?:\s+[\w-]+){0,6}\s*[:«]?\s*$",
    re.I,
)
_NEG_AFTER = re.compile(
    r"^\s*[»(,:)—–-]*\s*(?:(?:больше|сейчас|ранее|уже|впредь)\s+)?"
    r"(?:не\s+(?:применя\w*|использ\w*|действ\w*|подтвержд\w*|существу\w*|актуал\w*)|"
    r"недейств\w*|отмен[её]\w*|устар\w*|замен[ёе]\w*|утрат\w*\s+силу|исключ[её]\w*)\b",
    re.I,
)


class Citation(NamedTuple):
    label: str
    code: str
    key: str
    denied: bool


def has_reference(text: str) -> bool:
    return bool(_STANDARD.search(text or ""))


def _citations(text):
    for match in _STANDARD.finditer(text or ""):
        number = re.sub(r"\s+", "", match["number"]).translate(_DASHES)
        if len(number) < 2:
            continue
        code = re.sub(r"\s+", "", match["family"]).lower() + " " + number
        start, end = match.span()
        prefix = text[max(0, start - 150) : start]
        point = _LEFT.search(prefix)
        if point:
            start -= len(point[0])
        else:
            point = _RIGHT.search(text[end : end + 150])
            if point:
                end += len(point[0])
        key = code
        if point:
            kind = point["kind"].lower()
            family = (
                "табл"
                if kind.startswith("табл")
                else "разд"
                if kind.startswith("разд")
                else "прил"
                if kind.startswith("прил")
                else "подп"
                if kind.startswith("подп")
                else "п"
            )
            value = re.sub(r"\s+", "", point["value"]).translate(_DASHES).lower()
            key += "|" + family + " " + value
        denied = bool(
            _NEG_BEFORE.search(text[max(start - 90, 0) : start]) or _NEG_AFTER.search(text[end : end + 90])
        )
        yield Citation(text[start:end].strip(), code, key, denied)


def single(label):
    """Только сама ссылка, без соседних слов и других документов."""
    label = str(label or "").strip()
    entry = next(_citations(label), None)
    return entry if entry and entry.label == label else None


def contains(text, citation, *, code_only=False):
    key = citation.code if code_only else citation.key
    return any((r.code if code_only else r.key) == key for r in _citations(text))


def _evidence(text):
    positive, negative = set(), set()
    for ref in _citations(text):
        target = negative if ref.denied else positive
        target.add(ref.key)
        if not ref.denied:
            target.add(ref.code)
    return positive, negative


@lru_cache(maxsize=2)
def _project_evidence(text):
    # Один и тот же уже загруженный корпус для карточек проекта.
    return _evidence(text)


def unresolved(text, basis, project_text, known, flagged=(), request=""):
    """Обозначение из справочника само по себе не подтверждает номер пункта."""
    entries = list(_citations(text))
    if not entries:
        return []
    # Замечание может указать на проблему. Свидетельством служит
    # самостоятельный фрагмент документа, а не формулировка вопроса.
    stated, denied = _evidence(basis)
    denied.update(_evidence(request)[1])
    project, excluded = _project_evidence(project_text)
    disputed = {ref.key for lab in flagged if (ref := single(lab))}
    missing = {}
    registry = {}
    for ref in entries:
        if ref.key in missing:
            continue
        if not any(k in d for k in (ref.code, ref.key) for d in (denied, excluded, disputed)):
            if ref.key in stated or ref.key in project:
                continue
            if ref.key == ref.code:
                if ref.code not in registry:
                    registry[ref.code] = known(ref.code)
                if registry[ref.code]:
                    continue
        missing[ref.key] = ref.label
    return list(missing.values())


_ARTICLE = re.compile(r"(?:ст\.|стать[еяию])\s*\d+(?:\.\d+)?", re.I)
_CODE_AFTER = re.compile(
    r"\s+(?:(?:ЗК|ВК|ЛК|ГрК|ГК|КоАП|БК|НК|ЖК|СК|ТК|УК|УПК|ГПК|АПК|КАС)"
    r"|(?:земельн|водн|лесн|градостроительн|гражданск|бюджетн|налогов|жилищн|семейн|трудов|уголовн)"
    r"[а-яё]{1,3}\s+кодекс[а-яё]{0,2})(?:\s+РФ)?\b",
    re.I,
)


def article_labels(text, label):
    """Два одноимённых номера из разных кодексов требуют отдельных решений."""
    if not _ARTICLE.fullmatch(label):
        return [label]
    labels = {}
    for match in re.finditer(r"(?<!\w)" + re.escape(label) + r"(?!\w|\.\d)", text, re.I):
        code = _CODE_AFTER.match(text, match.end())
        labels[text[match.start() : code.end() if code else match.end()]] = None
    return list(labels)


def article_key(text, label):
    """Устаревшая короткая подпись не может одобрить сразу несколько кодексов."""
    article = _ARTICLE.match(label)
    if not article:
        return None
    if label.casefold() not in {s.casefold() for s in article_labels(text, article[0])}:
        return []
    return ["статья:" + " ".join(label.casefold().split())]
