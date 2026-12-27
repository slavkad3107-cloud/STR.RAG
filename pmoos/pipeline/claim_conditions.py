"""Условия применения и отрицание в ссылках черновика ООС.

Работает только с текстом названных страниц. Соседний лист той же книги
может быть подсказкой для специалиста, но не подтверждает исходный адрес.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass


def normalize(text: str) -> str:
    text = " ".join(text.lower().replace("ё", "е").replace("º", "°").split())
    text = re.sub(r"(?<=[а-я])-\s+(?=[а-я])", "", text)
    return re.sub(r"(?<=\d),(?=\d)", ".", text)


@dataclass(frozen=True)
class Page:
    book: str
    number: int
    text: str

    @property
    def label(self) -> str:
        return f"{self.book}, стр. {self.number}"


_SOIL = re.compile(r"\b(?:псп|плодородн\w* (?:сло\w*|грунт\w*)|почвенно-растительн\w* сло\w*)\b")
_OPEN = re.compile(r"\b(?:склад\w* открыт\w*|открыт\w* склад\w*)")
_SLOPE = re.compile(r"\b(?:уклон|наклон)\w*")
_NUM = r"(?<![\d.])(\d+(?:\.\d+)?)"
_COEFF = re.compile(r"(?:\b[кk]\s*[=:]|\bкоэффициент\w*\b[^\d;.!?]{0,62})\s*" + _NUM)
_HEIGHT = re.compile(r"\bвысот\w*[^;.!?\d]{0,80}" + _NUM + r"\s*м\b")
_ANGLE = re.compile(r"\b(?:угол|угла|крутизн\w*)[^;.!?\d]{0,85}" + _NUM + r"\s*(?:°|град)")
_GRADE = re.compile(r"\b(?:уклон|наклон)\w*[^;.!?\d]{0,65}" + _NUM + r"\s*(?:°|град)")
_BIO = re.compile(r"биологическ\w* активност\w* (?:почв|грунт)")
_WATER = re.compile(r"\bвод(?:а|ы|у|е|ам|ами|ах|ных|ные|ное|ной|ным)?\b")
_SHORT = re.compile(r"\b(?:(?:мал\w*|коротк\w*|непродолжительн\w*|кратк\w*) (?:срок|продолжительност)\w*"
                    r"|непродолжительност\w* (?:строительств|работ)\w*)")
_IMPACT = re.compile(r"\bвоздейств\w*")
_ALLOWED = re.compile(r"\bдопустим\w*")
_DENIED = re.compile(r"\b(?:недопустим\w*|не допустим\w*|не (?:является|признан\w*|считается|оценивается как) допустим\w*)")
_FLOW = re.compile(r"\bсброс\w* (?:очищенн\w* )?сточн\w* вод\w*\b")
_POS = re.compile(r"\b(?:предусм|планир|допуск|осуществ|выполня|производ|разрешен|предполага|следует)\w*")
_NEG = re.compile(r"\bне (?:будет )?" + _POS.pattern + r"|\b(?:исключен\w*|отсутств\w*|запрещен\w*)\b")
_ROAD = re.compile(r"временн\w* (?:автомобильн\w* )?дорог\w* с твердым покрытием")
_CHANNEL = re.compile(r"\b(?:водоотводн\w* |отводн\w* )?(?:канал|канав)\w*\b")
_CROSS = re.compile(r"\bпересечени\w*[^;.!?]{0,65}\b(?:водоем|водоток|водн\w* объект)\w*")
_END = re.compile(r"[!?;…]|\.(?!\d)")
_MONTH = re.compile(_NUM + r"\s*мес(?:яц\w*)?\b")
_INVERSE = re.compile(r"не (?:долж\w* быть )?(?:менее|ниже|меньше)|минимальн|[≥>]")
_REPAIR = re.compile(r"\bвосстан[ао]в\w*")


def _literal_nearby(claim: str, neighbors: Callable[[], Iterable[Page]]) -> bool:
    # Оставляем прежнюю точную правку Т12 только для полной цитаты. Фрагмент
    # «предусмотрен сброс» внутри «не предусмотрен сброс» ею не является.
    literal = claim.strip(" —–-•*.!;")
    if len(literal) < 34:
        return False
    for candidate in neighbors():
        pos = candidate.text.find(literal)
        if pos < 0:
            continue
        prefix = candidate.text[max(0, pos - 80):pos]
        suffix = candidate.text[pos + len(literal):].lstrip()
        if suffix and suffix[0] not in ".;!":
            continue
        if not re.search(r"\b(?:не|кроме|исключая|запрещ\w*)\b[^.!?;]{0,62}$", prefix) and not check_conditions(
            claim, [candidate], lambda: (), allow_literal=False
        ):
            return True
    return False


def _parts(text: str):
    return (p.strip() for p in _END.split(text) if p.strip())


def _flow_status(text: str) -> set[bool]:
    states = set()
    for part in _parts(text):
        for m in _FLOW.finditer(part):
            left = part[max(0, m.start() - 65):m.start()].rsplit(",", 1)[-1]
            right = part[m.end():m.end() + 85].split(",", 1)[0]
            # Не связываем «не» из предыдущего мероприятия с текущим действием.
            verbs = list(_POS.finditer(left))
            if verbs:
                scope = left[max(0, verbs[-1].start() - 3):]
            else:
                scope = right
            if _NEG.search(scope):
                states.add(False)
            elif _POS.search(scope):
                states.add(True)
    return states


def _impact_parts(text: str) -> list[str]:
    return [s for s in _parts(text) if _IMPACT.search(s) and _WATER.search(s)
            and (_ALLOWED.search(s) or _DENIED.search(s))]


def _number(value: str) -> str:
    return value.rstrip("0").rstrip(".") if "." in value else value


def _stock_limits(text: str, pattern: re.Pattern, pipes: bool) -> list[str]:
    limits = []
    for m in pattern.finditer(text):
        context = text[max(0, m.start() - 330):m.end()]
        materials = list(re.finditer(r"штабел\w* (труб\w*|плодородн\w* грунт\w*)", context))
        if not materials or materials[-1][1].startswith("труб") != pipes:
            continue
        if re.search(r"не более|не долж\w* превышать|до |предельн", m[0]):
            limits.append(_number(m[1]))
    return limits


def _warehouse_claims(claim: str, pages: list[Page], find: Callable) -> Iterable[str]:
    soil = _SOIL.search(claim)
    pipes = bool(re.search(r"штабел\w* труб", claim))
    if (soil or pipes) and "штабел" in claim:
        for pattern, kind, unit in ((_HEIGHT, "высота штабеля", " м"), (_ANGLE, "угол откоса", "°")):
            given = pattern.search(claim)
            if not given:
                continue
            # «Высота 8 м не превышает предельную высоту 10 м»: проверяется предел 10 м.
            following = pattern.search(claim, given.end())
            if following and "предельн" in claim[given.end():following.start()]:
                given = following
            if not re.search(r"предельн|максимальн|минимальн|не более|не превыш|рав[ен]|не менее|не долж|\bдо ", claim):
                continue
            values = [(v, p.label) for p in pages for v in _stock_limits(p.text, pattern, pipes)]
            if values and (_INVERSE.search(claim) or all(v != _number(given[1]) for v, _ in values)):
                v, where = values[0]
                material = "труб" if pipes else "плодородного грунта"
                yield f"для {material} {kind} по источнику не более {v.replace('.', ',')}{unit} ({where}) — сверьте предел"
    coeff = _COEFF.search(claim)
    if coeff and (soil or _OPEN.search(claim)):
        value = _number(coeff[1])

        def supports(text):
            for m in _COEFF.finditer(text):
                if _number(m[1]) != value:
                    continue
                local = _END.split(text[max(0, m.start() - 85):m.start()])[-1] + _END.split(text[m.end():m.end() + 65])[0]
                local += " " + m[0]
                if (_SOIL if soil else _OPEN).search(local):
                    return True
            return False

        why = ("проверьте применение коэффициента склада к плодородному слою" if soil
               else "проверьте коэффициент использования открытого склада")
        yield from find(supports, why)
    if not _SLOPE.search(claim) or not (grade := _GRADE.search(claim)):
        return
    if soil:
        def same_surface(text):
            return any(_SOIL.search(part) and any(_number(x[1]) == _number(grade[1]) for x in _GRADE.finditer(part))
                       for part in _parts(text))
        yield from find(same_surface, "обоснуйте уклон площадки именно для хранения плодородного слоя")
    elif "складирован" in claim:
        limits = [(_number(x[1]), p.label) for p in pages for part in _parts(p.text)
                  if "складирован" in part and "площадк" in part
                  for x in _GRADE.finditer(part) if "не более" in x[0]]
        if limits and (_INVERSE.search(claim) or all(v != _number(grade[1]) for v, _ in limits)):
            v, label = limits[0]
            yield f"уклон площадки складирования по источнику не более {v.replace('.', ',')}° ({label}) — сверьте предел"
        elif not limits and any(_ANGLE.search(p.text) and "откос" in p.text for p in pages):
            yield from find(lambda text: any(_GRADE.search(s) and "складирован" in s for s in _parts(text)),
                            "сверьте уклон площадки складирования отдельно от угла откоса штабеля")


def check_conditions(raw: str, pages: list[Page], neighbors: Callable[[], Iterable[Page]], *,
                     allow_literal: bool = True, soil_heading: bool = False) -> list[str]:
    """Возвращает только поводы для проверки. Пустой результат не означает согласования."""
    claim = normalize(raw)
    if not pages or not claim:
        return []
    cited = ", ".join(p.label for p in pages[:3])

    def find(test, why):
        if any(test(p.text) for p in pages):
            return
        near = next((p for p in neighbors() if test(p.text)), None)
        hint = f" — сверьте также {near.label}" if near else ""
        yield f"{why} ({cited}){hint}"

    notes = []
    if _BIO.search(claim) and _REPAIR.search(claim):
        notes.extend(find(lambda text: any(_BIO.search(s) and _REPAIR.search(s) for s in _parts(text)),
                          "нужен источник о восстановлении биологической активности почвы"))
    if _FLOW.search(claim):
        stated = _flow_status(claim)
        evidence = [(b, p.label) for p in pages for b in _flow_status(p.text)]
        if evidence and ("не исключ" in claim or "не запрещ" in claim):
            qualifier = "не исключён" if "не исключ" in claim else "не запрещён"
            notes.append(f"проверьте формулировку «{qualifier}» — она меняет смысл вывода о сбросе ({cited})")
        elif stated and evidence and stated != {b for b, _ in evidence}:
            if len({b for b, _ in evidence}) == 1:
                verb = "предусмотрен" if evidence[0][0] else "не предусмотрен"
                notes.append(f"проверьте отрицание — по источнику сброс сточных вод {verb} ({evidence[0][1]})")
            else:
                notes.append(f"по сбросу сточных вод в источниках есть разные условия ({cited})")
        if any("эксплуатац" in s and _FLOW.search(s) and not re.search(r"не на (?:время|период) эксплуатац", s)
               for s in _parts(claim)):
            relevant = [s for p in pages for s in _parts(p.text) if _FLOW.search(s)]
            if relevant and all("реконструкц" in s and "эксплуатац" not in s for s in relevant):
                notes.append(f"сброс рассмотрен на период реконструкции ({cited}) — подтвердите условия эксплуатации")
    if _CHANNEL.search(claim) and "сброс" in claim and "сточн" in claim:
        if any(_CHANNEL.search(p.text) and "осадк" in p.text for p in pages):
            notes.extend(find(lambda text: any(_CHANNEL.search(s) and "сброс" in s and "сточн" in s
                                               for s in _parts(text)),
                              "по канавам для отвода осадков отдельно подтвердите сброс сточных вод"))
    if _CHANNEL.search(claim) and _CROSS.search(claim):
        notes.extend(find(lambda text: any(_CHANNEL.search(s) and _CROSS.search(s) for s in _parts(text)),
                          "отдельно подтвердите каналы на пересечениях с водоёмами"))
    if _IMPACT.search(claim) and any(_impact_parts(p.text) for p in pages):
        for part in _parts(claim):
            if not _IMPACT.search(part):
                continue
            absent = re.search(r"\bотсутстви\w* (?:негативного )?воздействия|воздействие[^.;]{0,80}\bотсутствует\b", part)
            if _WATER.search(part) and absent and not any(
                "отсутств" in s and _WATER.search(s) for p in pages for s in _parts(p.text)
            ):
                notes.append(f"допустимое воздействие на воды не означает его отсутствия ({cited})")
            if "почв" in part and _ALLOWED.search(part) and not any(
                "почв" in s and _ALLOWED.search(s) for p in pages for s in _parts(p.text)
            ):
                notes.append(f"отдельно подтвердите вывод для почвы — в источнике рассмотрены воды ({cited})")
        for months in _MONTH.finditer(claim):
            if not any(_number(x[1]) == _number(months[1]) for p in pages for x in _MONTH.finditer(p.text)):
                notes.append(f"отдельно подтвердите длительность строительства в месяцах по ПОС ({cited})")
                break
    for part in _impact_parts(claim):
        shown = [(s, p.label) for p in pages for s in _impact_parts(p.text)]
        if not shown:
            nearby = [(s, p.label) for p in neighbors() for s in _impact_parts(p.text)]
            if nearby and all(bool(_DENIED.search(s)) != bool(_DENIED.search(part)) for s, _ in nearby):
                notes.append(f"вывод о допустимости воздействия на воды противоположен выводу на соседней странице "
                             f"({nearby[0][1]}) — проверьте текст и адрес")
            else:
                notes.extend(find(_impact_parts, "отдельно проверьте вывод о воздействии на воды и срок работ"))
            continue
        if all(bool(_DENIED.search(s)) != bool(_DENIED.search(part)) for s, _ in shown):
            notes.append(f"проверьте противоположный вывод о допустимости воздействия на воды ({shown[0][1]})")
        if all(_SHORT.search(s) for s, _ in shown) and (not _SHORT.search(part) or
                re.search(r"не только|люб\w* продолжительност|независимо от|эксплуатац", part)):
            notes.append(f"вывод о воздействии на воды дан при малых сроках строительства ({shown[0][1]})"
                         " — подтвердите срок работ отдельно")
    if _ROAD.search(claim):
        notes.extend(find(_ROAD.search, "сверьте источник о временных дорогах с твёрдым покрытием"))
        for part in _parts(claim):
            if not _ROAD.search(part):
                continue
            statements = [s for p in pages for s in _parts(p.text) if _ROAD.search(s)]
            if statements and all(bool(_NEG.search(s)) != bool(_NEG.search(part)) for s in statements):
                notes.append(f"проверьте отрицание в требовании об устройстве временных дорог ({cited})")
    previous_soil = soil_heading
    content = re.sub(r"^(?:[—–•*-]|\d{1,3}(?:\.\d{1,3})*[.)])\s+", "", claim)
    for part in _parts(content):
        if previous_soil and re.match(r"(?:(?:эти|такие|указанные) )?(?:площадк\w* (?:складирован|хранения)|открыт\w* склад)", part):
            part = "для псп " + part
        previous_soil = bool(_SOIL.search(part) and "хранен" in part and "площадк" in part)
        # Отдельные пределы в одном перечислении: высота труб, высота грунта,
        # уклон площадки и угол откоса нельзя оценивать по первому числу.
        fields = re.split(r",\s*(?:а )?(?=(?:предельн\w* |максимальн\w* )?(?:угол|штабел\w* |высота))", part)
        for field in fields:
            if field.startswith("штабел") and "высот" in part:
                field = "предельная высота " + field
            if field.startswith("угол") and _SOIL.search(part) and "штабел" in part:
                field += " у штабеля плодородного грунта"
            notes.extend(_warehouse_claims(field, pages, find))
    if notes and allow_literal and len(pages) == 1 and _literal_nearby(claim, neighbors):
        return []
    return list(dict.fromkeys(s[:1].upper() + s[1:] for s in notes))
