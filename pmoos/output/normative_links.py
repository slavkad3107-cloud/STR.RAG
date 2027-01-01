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
    r"(?<!\w)(?P<kind>пп?\.?|пункт[а-яё]{0,3}|подпункт[а-яё]{0,3}|подп\.|разд\.|раздел[а-яё]{0,3}|"
    r"табл\.|таблиц[а-яё]{1,3}|приложени[а-яё]{1,2})\s*"
    r"(?P<value>(?-i:[А-ЯЁA-Z])(?!\w)|[А-ЯЁA-Z]?\d+(?:\.\d+)*(?:(?:\s*[,‐‑‒–—−-]\s*|\s+и\s+)\d+(?:\.\d+)*)*)(?!\w)"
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


_DATE = r"\d{1,2}[./-]\d{1,2}[./-](?:19|20)\d{2}"
_EDITION = re.compile(
    r"^\s*[,;]?\s*[(]?\s*(?:в\s+)?ред(?:акци[яию]|\.)(?:\s+от)?\s*:?\s*"
    rf"(?P<date>{_DATE}|(?:19|20)\d{{2}})(?!\d)(?:\s*(?:г\.|года\b))?",
    re.I,
)
_FOLLOWUP = re.compile(
    r"^\s*[).»]*[.;]\s*(?:(?:этот|указанный|данный|настоящий|соответствующий)\s+)?"
    r"(?:документ|стандарт|норматив|пункт|свод\s+правил|эта\s+редакция|редакция|"
    r"статус(?:\s+(?:документа|стандарта|пункта))?)(?!\w)",
    re.I,
)
_STATUS = re.compile(
    rf"^\s*[»(,:)—–-]*\s*(?:с\s+{_DATE}(?:\s*г\.)?\s+)?"
    r"(?:признан[аоы]?\s+)?",
    re.I,
)
_GAP = r"(?:[«“\x22]?\s*[_?…]+|\.{2,}|[□☐]+|\[\s*(?:уточнить|указать|дата|номер|год|редакция)?\s*\])"
_NO_POINT = re.compile(
    rf"(?<!\w)(?:пп?\.|пункт[ауе]?|подп(?:ункт[ауе]?|\.)|раздел[ае]?|табл\.|таблиц[аеы]|приложени[ея])"
    rf"\s*(?:№\s*)?(?:{_GAP}\s*)?$",
    re.I,
)
_NO_TAIL = re.compile(
    rf"^\s*[,:(]?\s*(?:пп?\.|пункт[ауе]?|подп(?:ункт[ауе]?|\.)|раздел[ае]?|табл\.|таблиц[аеы]|приложени[ея])"
    rf"\s*(?:№\s*)?(?:{_GAP}|$|[.;)])",
    re.I,
)
_NO_EDITION = re.compile(
    rf"^\s*[,;]?\s*[(]?\s*(?:в\s+)?ред(?:акци[яию]|\.)(?:\s+от)?\s*:?\s*(?:{_GAP}|$|[.;)])",
    re.I,
)


def _negative_tail(tail):
    # Не переносим отмену произвольного соседнего акта на текущую ссылку.
    follow = _FOLLOWUP.match(tail)
    if follow:
        tail = tail[follow.end() :]
    elif re.match(
        r"^\s*[.»)]*[.;]\s*(?:отмен[её]н[аоы]?|утратил[аои]?\s+силу|не\s+действует)\s*(?:[.;]|$)", tail, re.I
    ):
        return True
    return bool(_NEG_AFTER.match(_STATUS.sub("", tail, count=1)))


def _edition_key(value):
    from datetime import date

    if len(value) == 4:
        return value
    day, month, year = map(int, re.split(r"[./-]", value))
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def _qualifiers(text, match):
    """Дата редакции и пункт могут стоять до или после друг друга."""
    start, end = match.span()
    point = _LEFT.search(text[max(0, start - 150) : start])
    if point:
        start -= len(point[0])
    edition = None
    for _ in range(2):
        tail = text[end : end + 150]
        if not point and (found := _RIGHT.match(tail)):
            point = found
        elif not edition and (found := _EDITION.match(tail)):
            edition = found
        else:
            break
        end += found.end()
        if "(" in found[0] and (close := re.match(r"\s*\)", text[end : end + 12])):
            end += close.end()
    return start, end, point, edition


def incomplete(text):
    """Пустой номер в связке с шифром и незаполненная дата не могут служить ссылкой."""
    for match in _STANDARD.finditer(text or ""):
        start, end, _, edition = _qualifiers(text, match)
        head = text[max(0, start - 120) : start]
        tail = text[end : end + 160]
        code = " ".join(match[0].split())
        if _NO_POINT.search(head) or _NO_TAIL.match(tail):
            return f"заполнить номер пункта или раздела для «{code}» и сверить с источником"
        if _NO_EDITION.match(tail):
            return f"указать редакцию «{code}» и сверить с источником"
        if edition and not _edition_key(edition["date"]):
            return f"проверить дату редакции «{code}» по источнику"
    return ""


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
        start, end, point, edition = _qualifiers(text, match)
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
        if edition:
            key += "|ред " + (_edition_key(edition["date"]) or "?")
        tail = text[end : end + 180]
        denied = bool(_NEG_BEFORE.search(text[max(start - 90, 0) : start]) or _negative_tail(tail))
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
        base, _, edition = ref.key.partition("|ред ")
        if ref.denied:
            negative.add(ref.key)
            if edition:
                # Указание на отмену конкретной редакции требует уточнить
                # недатированную ссылку, но не отменяет другую явную редакцию.
                negative.add(base + "|ред *")
        else:
            positive.update((ref.code, base, ref.key))
            if edition:
                positive.add(ref.code + "|ред " + edition)
    return positive, negative


def _denial_keys(ref):
    base, _, edition = ref.key.partition("|ред ")
    keys = {ref.code, base, ref.key}
    if edition:
        keys.add(ref.code + "|ред " + edition)
    else:
        keys.update((ref.code + "|ред *", base + "|ред *"))
    return keys


@lru_cache(maxsize=2)
def _project_evidence(text):
    # Один и тот же уже загруженный корпус для карточек проекта.
    return _evidence(text)


def disputed_labels(text, answer):
    """Пометка у ссылки, которая есть в цитате с оговоркой об отмене."""
    if not has_reference(text):
        return set()
    denied = set()
    sources = answer.get("sources")
    for source in sources if isinstance(sources, list) else ():
        if not isinstance(source, dict):
            continue
        value = source.get("snippet") or source.get("text")
        if isinstance(value, str):
            denied.update(_evidence(value)[1])
    if not denied:
        return set()
    return {entry.label for entry in _citations(text) if denied.intersection(_denial_keys(entry))}


def qualified_issues(text, snippets):
    """Проверяем связку номера, пункта и даты внутри одной независимой выдержки."""
    if not has_reference(text):
        return []
    if gap := incomplete(text):
        return [gap[:1].upper() + gap[1:] + "."]
    entries = [ref for ref in _citations(text) if not ref.denied]
    if not entries:
        return []
    stated, denied = set(), set()
    for snippet in snippets:
        positive, negative = _evidence(snippet)
        stated.update(positive)
        denied.update(negative)
    issues = []
    for ref in entries:
        keys = _denial_keys(ref)
        label = " ".join(ref.label.split())
        if keys.intersection(denied) or (
            ref.key == ref.code
            and ref.code not in stated
            and any(k.startswith(ref.code + "|") for k in denied)
        ):
            issues.append(
                f"Сверьте «{label}». В выдержке есть указание на отмену, замену или неприменимость ссылки."
            )
        elif ref.key != ref.code and ref.key not in stated:
            issues.append(
                f"Сверьте «{label}». Нужна выдержка, где обозначение документа, пункт или редакция указаны вместе."
            )
    return list(dict.fromkeys(issues))


def field_gaps(answer):
    from .common import final_answer_text

    fields = [
        ("Ответ", final_answer_text(answer)),
        ("Суть правки", answer.get("correction")),
        ("Стало", answer.get("edit_shall")),
    ]
    volumes = answer.get("volume_edits")
    if isinstance(volumes, dict):
        fields.extend(
            (f"Том {key}", v.get("edit_shall")) for key, v in volumes.items() if isinstance(v, dict)
        )
    for label, content in fields:
        if isinstance(content, str) and (gap := incomplete(content)):
            return f"в поле «{label}» {gap}"
    return ""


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
        if not any(k in d for k in _denial_keys(ref) for d in (denied, excluded, disputed)):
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
