"""Переход от явного адреса в замечании к подписи в выбранном PDF. Только чтение."""
from __future__ import annotations

import re
from collections import Counter, defaultdict

from ..pipeline.volnum import file_volume_token
from ..table_refs import table_labels

_NUM = r"[0-9]{1,5}(?:\.[0-9]{1,5}){0,4}"
_VOLUME = re.compile(rf"\bтом(?:а|е)?\s*№?\s*({_NUM})(?![\w./-])", re.I)
_POINT = re.compile(rf"\s*(?:п\.|пункт(?:е|а)?)\s*{_NUM}(?!\w|\.\d)\s*", re.I)
_LIST = re.compile(rf"(?:лист[ае]?\s*№?\s*{_NUM}\s*[,;]\s*)?"
                   rf"(?:табл\.|таблиц(?:а|ы|е|ах))\s*№?\s*{_NUM}"
                   rf"(?:(?:\s*[,;–—‑-]\s*|\s+и\s+)(?:(?:табл\.|таблиц(?:а|ы|е|ах))\s*)?№?\s*{_NUM})*", re.I)
_CAPTION = re.compile(rf"таблица\s*№?\s*({_NUM})\.?", re.I)
_UNAVAILABLE = "Не удалось сверить все подписи. Проверьте листы вручную."
_BOOK = re.compile(rf"\bтом\s*№?\s*({_NUM})\s*$", re.I)
_FOREIGN = re.compile(r"\b(?:внешн\w*|справочник\w*|рекомендац\w*|СП|ГОСТ|СНиП|СанПиН|стандарт\w*)\b", re.I)


_EXCLUDE = re.compile(
    r"\b(?:не|кроме|исключая|за\s+исключением|(?<!не\s)исключ(?:ить|ите)(?:\s+из\s+рассмотрения)?|"
    r"не\s+(?:учитывать|рассматривать|применять|использовать|ссылаться\s+на))\s*[\u00ab\"]?\s*$", re.I)
_OTHER = re.compile(
    r"\b(?:(?:(?:внешн|сторонн|чуж|друг)\w*\s+)?(?:справочник\w*|стандарт\w*)"
    r"(?:\s+«[^»]{1,90}»)?|(?:сторонн|чуж|друг|внешн)\w*\s+(?:проект|объект|документ)\w*|"
    r"(?:ГОСТ|СП|СНиП|СанПиН)\b(?:\s+[РP])?(?:\s+[\d.‑–-]+)?)\s*[,:\u00ab\"]?\s*$", re.I)
_DISMISS = re.compile(
    r"^[\s»\"—–-]*(?:не\s+относится\s+к\s+(?:(?:данному|этому)\s+)?(?:проекту|объекту)\b|"
    r"не\s+(?:применять|использовать|учитывать|рассматривать|принимать\s+во\s+внимание)\b|"
    r"исключ[её]н\b|исключить(?=\s*(?:$|[.;,!?]|из\s+рассмотрения))|"
    r"(?:из\s+)?(?:друг|чуж|сторонн|внешн)\w*\s+(?:проект|объект|документ)\w*\b)", re.I)


def _excluded_context(before):
    before = " ".join(before.split())
    return _EXCLUDE.search(before) or _OTHER.search(before)


def _numbers(fields):
    # Сначала ограничиваем лексику адресом, затем раскрываем только однозначные диапазоны.
    fields = re.sub(rf"^лист[ае]?\s*№?\s*{_NUM}\s*[,;]\s*", "", fields.strip(), flags=re.I)
    labels = re.sub(r"(?:табл\.|таблиц(?:а|ы|е|ах))\s*№?\s*", "", fields, flags=re.I)
    numbers = table_labels("Таблицы " + labels.replace(";", ","))
    if any(not re.fullmatch(_NUM, number) for number in numbers):
        return set()
    return numbers


def card_tables(remark, volumes):
    """Кнопка обозначает запрос из замечания. Выбор подписи возможен только по самому PDF."""
    if not isinstance(volumes, (list, tuple)) or len(volumes) != 1:
        return []
    token = str(volumes[0])
    if not re.fullmatch(_NUM, token):
        return []
    numbers = requested(remark, f"том {token}.pdf")
    return sorted(numbers, key=lambda n: (tuple(map(int, n.split("."))), n)) if len(numbers) <= 12 else []


def requested(remark, name):
    """Читаем адрес до конца перечня пунктов. Нормативы дальше в тексте к нему не относятся."""
    if not isinstance(remark, str) or len(remark) > 40000:
        return set()
    filename = name.rsplit("/", 1)[-1]
    token = file_volume_token(filename)
    stem = filename.rsplit(".", 1)[0].replace("_", " ")
    if (not token or _BOOK.findall(stem) != [token] or len(_VOLUME.findall(stem)) != 1
            or re.search(r"\b(?:ПК|пусков\w*)\b", stem, re.I)):
        return set()
    wanted = set()
    for volume in _VOLUME.finditer(remark):
        if volume[1] != token or _excluded_context(remark[max(0, volume.start()-240):volume.start()]):
            continue
        tail = remark[volume.end():volume.end()+2000].lstrip()
        if not tail.startswith((",", ":", ";", "(")):
            continue
        if not tail.startswith("("):
            tail = tail[1:].lstrip()
        for _ in range(24):
            point = _POINT.match(tail)
            if point:
                tail = tail[point.end():]
            if tail.startswith("("):
                fields, close, rest = tail[1:].partition(")")
                if not close or not _LIST.fullmatch(fields.strip()):
                    break
                clause = re.split(r"[.;!?]|\s*,\s*(?:а|но)\s+", rest, maxsplit=1, flags=re.I)[0]
                if _DISMISS.match(rest) or _FOREIGN.search(clause):
                    break
                wanted.update(_numbers(fields))
                tail = rest.lstrip()
            elif point is None or tail.startswith(","):
                direct = tail.removeprefix(",").strip()
                address = _LIST.match(direct)
                if address:
                    suffix = direct[address.end():].lstrip()
                    if not suffix or re.match(r"[.;](?:\s|$)", suffix):
                        wanted.update(_numbers(address[0]))
                break
            if not tail.startswith(";"):
                break
            tail = tail[1:].lstrip()
    return wanted if len(wanted) <= 24 else set()


def table_difference(answer, location=None):
    """Адрес из подлинного замечания не равнозначен предложенному месту правки."""
    from ..pipeline.legacy_destination import effective

    loc = answer.get("edit_location") if location is None else location
    if not isinstance(loc, str) or not loc.strip() or len(loc) > 4000 or answer.get("no_change"):
        return ""
    volumes = effective(answer)
    original = card_tables(answer.get("remark"), volumes)
    if not original:
        return ""
    if any(v != volumes[0] for v in _VOLUME.findall(loc)):
        return ""
    suggested = {n for n in table_labels(loc, in_location=True) if re.fullmatch(_NUM, n)}
    if not suggested or suggested.intersection(original) or len(suggested) > 12:
        return ""
    numbers = sorted(suggested, key=lambda n: (tuple(map(int, n.split("."))), n))
    source = "указана таблица" if len(original) == 1 else "указаны таблицы"
    target = "предложена таблица" if len(numbers) == 1 else "предложены таблицы"
    return (f"Том {volumes[0]}. В замечании {source} {', '.join(original)}. "
            f"Для правки {target} {', '.join(numbers)}.")


def _pages(rows, count, wanted):
    # Индекс сокращает поиск до нескольких страниц. Одинаковые номера в
    # пересекающихся фрагментах не умножают число результатов.
    candidates = defaultdict(set)
    for _, text, meta in rows:
        number = meta.get("page_number")
        if type(number) is not int or not 1 <= number <= count or meta.get("is_table"):
            continue
        for line in text.splitlines():
            match = _CAPTION.fullmatch(line.strip())
            if match and match[1] in wanted:
                candidates[number].add(match[1])
                if len(candidates) > 32:
                    raise ValueError("Слишком много страниц с одинаковыми номерами.")
    return candidates


def _visible(page, numbers):
    import pymupdf as pdf
    from ..ingest.loaders import decode_garbled_text
    from .noise_tables import _obscured, _page_layers
    from .pdf_reference import _clear_band

    if page.rotation:
        return
    layers = _page_layers(page)
    drawings = page.get_drawings()

    def clear(line):
        if _obscured(page, line, layers=layers):
            return False
        rect = pdf.Rect(line["bbox"])
        # У некоторых изданий фон нарисован сплошным белым прямоугольником.
        # Допускаем светлую заливку только под всеми буквами проверяемой строки.
        start = min((span["seqno"] for span in layers[2] if rect.intersects(span["bbox"])), default=-1)
        if start < 0:
            return False
        obstacles = [d for d in drawings if not (
            d["type"] == "f" and d.get("seqno", start) < start and d.get("fill_opacity") == 1
            and d.get("fill") and min(d["fill"]) >= .89)]
        inset = rect.height * .2
        try:
            _clear_band(obstacles, rect + (0, inset, 0, -inset))
        except ValueError:
            return False
        return True

    blocks = page.get_text("dict", flags=pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]
    lines = []
    for block in blocks:
        for line in block.get("lines", []):
            spans = line["spans"]
            text = decode_garbled_text("".join(s["text"] for s in spans).strip())
            if not text:
                continue
            if re.fullmatch(r"(?:содержание|оглавление|(?:перечень|список) таблиц)\.?", text, re.I):
                return
            ok = (line["dir"] == (1, 0) and page.rect.contains(line["bbox"])
                  and all(max(s["color"].to_bytes(3, "big")) <= 150
                          and s.get("alpha", 255) == 255 and s["size"] >= 4
                          for s in spans))
            lines.append((text, line, ok))
    for i, (text, line, ok) in enumerate(lines):
        match = _CAPTION.fullmatch(text)
        if not ok or not match or match[1] not in numbers or not clear(line):
            continue
        x, y, right, bottom = line["bbox"]
        if not (x < right and y < bottom) or i + 1 == len(lines):
            continue
        title, below, readable = lines[i+1]
        if (not readable or not -2 <= below["bbox"][1]-bottom <= 36
                or below["bbox"][0] > right+16 or below["bbox"][2] < x-16
                or not re.match(r"[А-ЯЁA-Zа-яёa-z]{2}", title) or _CAPTION.fullmatch(title)
                or re.search(r"\.{3}|…|\s\d{1,5}$|[\x00-\x1f\u202a-\u202e\u2066-\u2069]", title)
                or not clear(below)):
            continue
        following = i + 2
        if title.endswith("-") and i+2 < len(lines):
            word, next_line, ok = lines[i+2]
            if (ok and re.fullmatch("[а-яё]{2,30}", word) and clear(next_line)
                    and -2 <= next_line["bbox"][1]-below["bbox"][3] <= 12
                    and below["bbox"][0] <= next_line["bbox"][0]+2 <= below["bbox"][2]):
                title = title[:-1]+word
                following += 1
        title = re.sub(r"(?<=\s)œ(?=\s|$)", "–", title)
        hit = dict(number=match[1], page=page.number+1, title=title[:140],
                   box=[x/page.rect.width, y/page.rect.height, right/page.rect.width, bottom/page.rect.height])
        # Закладка полезна и при оборванном названии, но по ней нельзя
        # устанавливать единственную тему таблицы для согласования.
        extra = lines[following][0] if following < len(lines) else ""
        if (len(title) > 140 or title.endswith("-") or re.match("[а-яё]", extra)
                or re.search(r"\b(?:и\b|выброс|рассеив|атмосфер|воздух|загрязн)", extra, re.I)):
            hit["partial_title"] = True
        yield hit


def hints(remark, name, rows, count, data):
    """Координаты только из проверяемых байтов PDF. Не меняет выбор источников."""
    try:
        wanted = requested(remark, name)
        if not wanted:
            return {}
        import pymupdf as pdf
        candidates = _pages(rows, count, wanted)
        with pdf.open(stream=data, filetype="pdf") as doc:
            if len(doc) != count:
                return dict(table_status=_UNAVAILABLE)
            hits = [h for n in sorted(candidates) for h in _visible(doc[n-1], candidates[n])]
        if len(hits) > 60:
            return dict(table_status=_UNAVAILABLE)
        counts = Counter(h["number"] for h in hits)
        from .mass_review import matches_heading
        for hit in hits:
            hit["repeated"] = counts[hit["number"]] > 1
            if not hit["repeated"] and matches_heading(hit["number"], hit["title"]):
                hit["mass"] = True
        missing = sorted(wanted - counts.keys())
        return dict(tables=hits, table_status=("Проверьте вручную · " + ", ".join(missing)) if missing else "")
    except Exception:
        # Повреждённая таблица не лишает доступа к остальному тому и закладкам.
        return dict(table_status=_UNAVAILABLE)
