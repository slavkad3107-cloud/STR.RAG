"""Различать адрес замечания, доступную часть комплекта и книги для сверки."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .volnum import standalone_numbers, volume_numbers, _TEXT_RX, _CHAIN_RX

_BASIS = re.compile(
    r"(?:\b(?:основани[ея]|по данным|по материалам|источник|согласно|сверить с|сравнить с|см\.?(?: также)?)"
    r"\s*[:—–-]?\s*(?:раздел[а-я]*\s*№?\s*\d+[,.]?\s*)?)$", re.I)
_NO = r"не\s+(?:править|исправлять|трогать|изменять|менять|корректировать)"
_PC = re.compile(r"\b(VIII|VII|III|VI|IV|IX|II|X|V|I|\d{1,2})\s+пусков", re.I)


def _family(t):
    return str(t).split(".", 1)[0]


def _groups(text):
    """Общий контекст фразы для всего перечня, включая «том 8.1 и том 8.3»."""
    text = re.sub(r"(?<=\d) */ *(?=\d{1,3}\.\d)", ", ", text or "")
    matches = list(_TEXT_RX.finditer(text))
    start = end = None
    for m in matches:
        if end is None or not re.fullmatch(r"\s*(?:,|и|,\s*и)\s*", text[end:m.start()], re.I):
            if end is not None:
                yield text[max(0, start-100):start].rstrip(), volume_numbers(text[start:end]), text[end:end+60]
            start = m.start()
        end = m.end()
        if "." in m[1]:
            while more := _CHAIN_RX.match(text, end):
                end = more.end()
    if end is not None:
        yield text[max(0, start-100):start].rstrip(), volume_numbers(text[start:end]), text[end:end+60]


def roles(text, books, section="OOS"):
    """Родственные книги по номеру раздела. Смежные разделы не теряют роль основания."""
    text = " ".join((text or "").split("\t"))
    family = {_family(t) for t in books}
    if not family and section == "OOS":
        # Если раздел отсутствует целиком, не выдавать явно названный том
        # шестого раздела за основание к правке в другом разделе.
        family.add("6")
    direct = standalone_numbers(text)
    numbers, basis, excluded, addressed = [], [], [], set()
    for left, group, right in _groups(text):
        numbers.extend(group)
        if (re.match(r"\s*[,—-]?\s*" + _NO + r"\b", right, re.I)
                or re.search(r"\b" + _NO + "$", left, re.I)):
            excluded.extend(group)
        elif _BASIS.search(left):
            basis.extend(group)
        else:
            addressed.update(group)
    ordered = list(dict.fromkeys([*numbers, *direct]))
    refs = [t for t in ordered if t not in excluded and
            (_family(t) not in family or (t in basis and t not in addressed))]
    wanted = [t for t in direct if _family(t) in family and t not in refs and t not in excluded]
    if not wanted:
        # Старые свободные формулировки «проверить значения в томе …».
        wanted = [t for t in ordered if _family(t) in family and t not in refs and t not in excluded]
    return wanted, refs, excluded


@dataclass
class Assignment:
    available: list[str]
    required: list[str]
    missing: list[str]
    references: list[str]
    problem: str = ""


def _missing_message(missing):
    label = "недостающий том" if len(missing) == 1 else "недостающие тома"
    return f"загрузить и проиндексировать {label} " + ", ".join(missing)


def resolve(text, books, project=None, section="OOS"):
    from .volumes import pk_of, _ROMAN
    wanted, refs, excluded = roles(text, books, section)
    missing = [v for v in wanted if v not in books]
    eligible = [v for v in books if v not in excluded and v not in refs]
    available = [v for v in wanted if v in eligible]
    problem = ""
    if missing:
        problem = _missing_message(missing)
    complexes = list(dict.fromkeys(_ROMAN.get(m[1].upper(), m[1]) for m in _PC.finditer(text or "")))
    if complexes:
        scheme = {v: pk_of(v, project) for v in eligible}
        matched = [v for v in eligible if scheme[v] in complexes]
        absent = [pc for pc in complexes if pc not in scheme.values()]
        if not wanted:
            available = matched
            if absent:
                problem = "сверить по титулу и указать том для пускового комплекса " + ", ".join(absent)
        elif not problem and any(scheme[v] and scheme[v] not in complexes for v in available):
            problem = "сверить номер тома и пусковой комплекс в замечании с титульным листом"
    elif not wanted:
        available = eligible
    if not available and books and not problem:
        problem = "уточнить том для правки. Указанные книги исключены из числа адресатов"
    return Assignment(available, wanted, missing, refs, problem)


def mismatch(a):
    """Старый автоматический выбор мог присвоить первый найденный том."""
    if a.get("volume_problem"):
        return str(a["volume_problem"])
    if a.get("destination_choice"):
        return ""
    # Отдельные задания на изменение Word без карточки ответа уже имеют
    # свой адрес. Их не переназначаем по историческому полю замечания.
    if not any(k in a for k in ("answer", "user_answer", "needs_ai", "sources", "retrieved_sources")):
        return ""
    targets = a.get("target_volumes") or []
    if not targets or not a.get("remark"):
        return ""
    required, refs, excluded = roles(a["remark"], targets)
    if required and set(required) != set(targets):
        return ("сверить назначение. В замечании указаны тома " + ", ".join(required) +
                ", в карточке выбраны " + ", ".join(targets) + ". Проверьте комплект и выберите тома заново")
    if set(targets).intersection([*excluded, *refs]):
        return "проверить тома для правки. В назначении есть основание или книга с запретом изменения"
    return ""


def required_references(text, references):
    """Явное требование с указанием книги. Упоминание раздела само по себе недостаточно."""
    return list(dict.fromkeys(v for left, group, _ in _groups(text)
                              if _BASIS.search(left) for v in group if v in references))


def display(answer, problems, details):
    """Одинаковая подсказка для карточки, выбора томов и дозагрузки без записи в проект."""
    number = str(answer.get("number"))
    if issue := problems.get(number):
        return dict(answer, volume_problem=issue, missing_volumes=details.get(number, []))
    if (number in details and answer.get("volume_problem")
            and (answer.get("missing_volumes") or answer.get("missing_basis_volumes"))):
        return dict(answer, volume_problem="сверить восстановленные книги и повторить поиск или вручную выбрать тома",
                    missing_volumes=[], books_restored=True)
    return answer


def ready_file(item):
    """Поддержать старое описание без статуса, но исключить явно незавершённое."""
    return (isinstance(item, dict) and not item.get("error")
            and item.get("status", "done") == "done"
            and ("chunks" not in item or str(item["chunks"]).isdigit() and int(item["chunks"]) > 0))


def availability(project, answers, section=None, *, details=None, working=False):
    """Пересчитать по текущему каталогу один раз на список, включая прежние решения."""
    from ..paths import project_paths
    from ..output.issue_sources import _read_json
    from ..versioning.selection import Excluded
    from ..versioning.versions import inactive_files
    from .volnum import file_volume_token
    if not answers:
        return {}
    state = project_paths(project)["index_state"]
    if not state.exists():
        return {}
    try:
        index = _read_json(state)
        if index.get("status") != "done" or not isinstance(index.get("files"), dict):
            return {}
        inactive = Excluded(inactive_files(project))
        if not section:
            from ..config import load_config
            section = load_config().get("target_section", "OOS") or "OOS"
        books = {}
        all_tokens = set()
        for rel, item in index["files"].items():
            name = rel.replace("\\", "/").rsplit("/", 1)[-1]
            if rel in inactive or name in inactive or not isinstance(item, dict):
                continue
            token = file_volume_token(name)
            if not token or not ready_file(item):
                continue
            all_tokens.add(token)
            if item.get("section") == section or (
                    section == "OOS" and re.search("оос|пмоос|мооос", name, re.I)):
                books[token] = name
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
        return {str(a.get("number")): "проверить индекс и активные редакции томов"
                for a in answers if a.get("target_volumes") and a.get("remark")}
    if working:
        # Корректировка отдельной рабочей копии DOCX разрешена и без PDF
        # в поисковом индексе. Согласование и выпуск используют только индекс.
        from ..output.issue_sources import _ordinary
        folder = project_paths(project)["root"] / "corr_sources"
        for path in folder.glob("*.docx"):
            if _ordinary(path) and (token := file_volume_token(path.name)):
                books.setdefault(token, path.name)
    issues = {}
    for a in answers:
        if not a.get("remark"):
            continue
        required, refs, _ = roles(a["remark"], books, section)
        # По общим замечаниям тоже нельзя молча потерять ранее выбранную книгу.
        if a.get("destination_choice"):
            # Ручная смена адресата не снимает требование к документу-основанию.
            required = []
        # Старые самостоятельные задания могли иметь условное назначение
        # при индексе из одних приложений, без нумерованных книг раздела.
        has_catalog = (books or a.get("source_target_files") or a.get("destination_choice")
                       or "retrieved_sources" in a)
        saved = list(a.get("target_volumes") or []) if not required and has_catalog else []
        missing = [v for v in (required or saved) if v not in books]
        basis = [v for v in required_references(a["remark"], refs) if v not in all_tokens]
        if details is not None:
            details[str(a.get("number"))] = missing
        if missing:
            issues[str(a.get("number"))] = _missing_message(missing)
        if basis:
            number = str(a.get("number"))
            prefix = issues[number] + ". " if number in issues else ""
            issues[number] = prefix + "проверить наличие основания и загрузить том " + ", ".join(basis)
    return issues
