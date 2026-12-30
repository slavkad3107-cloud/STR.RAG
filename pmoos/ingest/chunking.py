"""Нарезка текста на чанки со СТАБИЛЬНЫМИ идентификаторами.

Исправляет замечание всех ревью: раньше id = uuid.uuid4() менялся при каждой
переиндексации, из-за чего нельзя было сравнивать версии и удалять конкретные
чанки. Теперь id детерминирован: UUID из sha1(file|loc|index|text).
Qdrant требует UUID/целое — детерминированный UUID идеально подходит.
"""
from __future__ import annotations

import hashlib
import re
import uuid


def deterministic_id(*parts: str) -> str:
    key = "||".join(parts)
    digest = hashlib.sha1(key.encode("utf-8")).digest()[:16]
    return str(uuid.UUID(bytes=digest))


def normalize_text(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunk_text(text: str, *, size: int = 1200, overlap: int = 200,
               min_chunk: int = 80) -> list[str]:
    """Нарезка по символам с перекрытием. Стараемся резать по границам абзацев."""
    text = normalize_text(text)
    if not text:
        return []
    if len(text) <= size:
        return [text]
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        # пытаемся не рвать предложение/абзац — ищем ближайший разрыв назад
        if end < n:
            window = text[start:end]
            cut = max(window.rfind("\n"), window.rfind(". "), window.rfind("; "))
            if cut > size * 0.5:
                end = start + cut + 1
        piece = text[start:end].strip()
        if len(piece) >= min_chunk:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


# ─── семантический чанкинг (v0.23, opt-in) ──────────────────────────────────
# По вердикту dex-дебата: главный выигрыш качества для нормативных документов РФ
# — резать НЕ по символам, а по СМЫСЛОВЫМ границам (пункты НПА, заголовки,
# абзацы), собирая цельные положения до ~512 токенов bge-m3. Целевой размер в
# ТОКЕНАХ (а не символах): 1200 символов рус. ≈ 360 токенов, лимит модели 1024 —
# значит можно брать крупнее, но именно по границам пунктов, а не посреди фразы.
_BOUNDARY_NUM = re.compile(r"^\d+(?:\.\d+){0,4}[.)]?(?:\s|$)")
_BOUNDARY_KW = re.compile(
    r"^(?:п\.?\s*\d|пункт\s+\d|подпункт|раздел\b|глава\b|приложение\b|"
    r"таблица\b|рисунок\b|рис\.|статья\s+\d|part\b)", re.IGNORECASE)


def _is_boundary_line(line: str) -> bool:
    """Строка начинает НОВЫЙ смысловой блок (пункт НПА / заголовок)?"""
    s = line.strip()
    if not s:
        return False
    if _BOUNDARY_NUM.match(s) or _BOUNDARY_KW.match(s):
        return True
    # заголовок КАПСОМ отдельной строкой (короткий, буквы почти все заглавные)
    letters = [c for c in s if c.isalpha()]
    if letters and 6 <= len(s) <= 90 and sum(c.isupper() for c in letters) / len(letters) > 0.8:
        return True
    return False


def _split_sentences(block: str, cap: int) -> list[str]:
    """Блок крупнее cap → делим по предложениям (крайний случай — по символам),
    чтобы ни один чанк не превышал лимит модели."""
    sents = re.split(r"(?<=[.!?;])\s+", block)
    out, buf = [], ""
    for s in sents:
        if buf and len(buf) + 1 + len(s) > cap:
            out.append(buf)
            buf = s
        else:
            buf = (buf + " " + s) if buf else s
    if buf:
        out.append(buf)
    final: list[str] = []
    for x in out:
        if len(x) <= cap:
            final.append(x)
        else:  # одно сверх-длинное предложение — режем жёстко
            final.extend(x[i:i + cap] for i in range(0, len(x), cap))
    return final


def chunk_text_semantic(text: str, *, target_tokens: int = 512,
                        chars_per_token: float = 3.2, min_chunk: int = 80) -> list[str]:
    """Нарезка по смысловым границам, цель ~target_tokens токенов на чанк.

    Границы: нормативная нумерация («5.4.», «3.1.2)»), «п./пункт/раздел/таблица/
    приложение», заголовки капсом, абзацы. Блоки жадно упаковываются до целевого
    размера; сверх-крупные блоки дробятся по предложениям. Перекрытия нет —
    границы уже чистые (в отличие от посимвольного режима)."""
    text = normalize_text(text)
    if not text:
        return []
    target_chars = max(min_chunk, int(target_tokens * chars_per_token))
    hard_cap = int(target_chars * 1.4)

    # 1) блоки по смысловым границам (каждая строка — ровно в один блок)
    blocks: list[str] = []
    cur: list[str] = []
    for line in text.split("\n"):
        if cur and _is_boundary_line(line):
            blocks.append("\n".join(cur))
            cur = [line]
        else:
            cur.append(line)
    if cur:
        blocks.append("\n".join(cur))

    # 2) сверх-крупные блоки — по предложениям
    units: list[str] = []
    for b in blocks:
        units.extend([b] if len(b) <= hard_cap else _split_sentences(b, hard_cap))

    # 3) жадная упаковка блоков в чанки до целевого размера
    chunks: list[str] = []
    buf = ""
    for u in units:
        if buf and len(buf) + 1 + len(u) > target_chars:
            chunks.append(buf.strip())
            buf = u
        else:
            buf = (buf + "\n" + u) if buf else u
    if buf.strip():
        chunks.append(buf.strip())
    # короткие куски НЕ выбрасываем, а приклеиваем к соседу: раньше хвост
    # «ИТОГО: … т/год» под таблицей молча пропадал из индекса (аудит) —
    # терялись ровно суммарные показатели, которые запрашивает экспертиза
    merged: list[str] = []
    for c in chunks:
        if len(c) >= min_chunk or not merged:
            merged.append(c)
        else:
            merged[-1] += "\n" + c
    if len(merged) > 1 and len(merged[0]) < min_chunk:
        merged[1] = merged[0] + "\n" + merged[1]
        merged.pop(0)
    res = [c for c in merged if len(c) >= min_chunk]
    return res or ([text] if len(text) >= min_chunk else [])


def _page_number(loc: str) -> int | None:
    """Извлечь номер страницы/листа из строки loc ('стр. 45', 'Лист 3' → 45/3)."""
    m = re.search(r"\d+", loc or "")
    return int(m.group(0)) if m else None


def build_chunks(*, project: str, file_rel: str, section_code: str,
                 doc_sha: str, pages: list[dict], size: int = 1200,
                 overlap: int = 200, min_chunk: int = 80,
                 doc_type: str | None = None, mode: str = "char",
                 target_tokens: int = 512, chars_per_token: float = 3.2,
                 contextual: bool = False, object_type: str = "", scheme: str = "") -> list[dict]:
    """Собирает чанки со всеми метаданными (payload) для индексации.

    pages — результат loaders.extract_file (список единиц с loc/text/is_table).
    В payload добавлены метаданные (по требованию ревью и пользователя):
      doc_type      — тип документа (ПМООС/ПОС/ТКР… по разделу);
      section       — код раздела; section_num — номер по ПП-87 (5.4, 8 и т.п.);
      normative_ref — нормативы (СП/ГОСТ/СанПиН…), упомянутые в чанке;
      page_number   — номер страницы/листа; file_name — имя файла;
      is_table, doc_sha, chunk_index — как раньше.

    contextual=True (opt-in, chunking.contextual): каждому чанку добавляется
    embed_text = «[раздел · файл] текст» — префикс участвует в ЭМБЕДДИНГЕ и BM25
    (payload["ctx"]), но payload["text"] для показа/ИИ остаётся чистым. «Немой»
    обрывок таблицы выбросов без слов «ПМООС/раздел 8» становится находимым.
    Требует переиндексации; включать после A/B на golden-set (М7).
    """
    from .sections import section_short, section_num, section_name
    from ..normatives.engine import find_references
    from pathlib import PurePath

    file_name = PurePath(file_rel).name
    sec_num = section_num(section_code, object_type, scheme=scheme)
    if not doc_type:
        doc_type = section_short(section_code) if section_code and section_code != "UNKNOWN" else "—"
    ctx_prefix = ""
    if contextual:
        _sec_h = (section_name(section_code, object_type, scheme=scheme)
                  if section_code and section_code != "UNKNOWN" else "")
        ctx_prefix = f"[{doc_type}{' · ' + _sec_h if _sec_h else ''} · {file_name}]"

    out: list[dict] = []
    idx = 0
    for page in pages:
        loc = page.get("loc", "")
        is_table = bool(page.get("is_table"))
        # Цифры в имени вкладки и номере строки не обозначают страницу PDF.
        page_no = None if page.get("excel_rule") else _page_number(loc)
        # Таблицы НЕ режем по смыслу (их собирает merge_tables при поиске) —
        # семантический режим применяем только к сплошному тексту.
        row_cont: list[bool] = []           # v0.63: кусок таблицы продолжает строку предыдущего (строка длиннее куска)
        glued: dict[int, str] = {}          # v0.63: номер куска → приклеенная к нему шапка (для склейки)
        if mode == "semantic" and not is_table:
            pieces = chunk_text_semantic(page.get("text", ""), target_tokens=target_tokens,
                                         chars_per_token=chars_per_token, min_chunk=min_chunk)
        elif is_table:
            # v0.63 (C-06): таблица режется по ЦЕЛЫМ строкам, без перекрытия — продолжение не начинается с обрывка строки
            pieces, row_cont = chunk_table_rows(page.get("text", ""), size=size, min_chunk=min_chunk)
        else:
            pieces = chunk_text(page.get("text", ""), size=size, overlap=overlap, min_chunk=min_chunk)
        # Длинная таблица разрезана на несколько чанков → куски-продолжения теряли
        # строку заголовка (имена колонок), и связка «код → вещество → значение»
        # рвалась: поиск находил числа без смысла колонок. Приклеиваем заголовок
        # к каждому продолжению (вступает в силу для новой индексации/reindex).
        if is_table and len(pieces) > 1:
            # v0.62 (аудит, C-06): шапка — первая строка таблицы с двумя и более ячейками-словами, не рамка листа; раньше
            # бралась первая строка вообще — у 97 % продолжений примера это номер листа («|  | 96», «227») или надпись штампа
            _header = table_header(normalize_text(page.get("text", "") or ""))
            # v0.63: загрузчик знает шапку таблицы (подпись + строки шапки, в т. ч. из двух строк) — она точнее
            _own = normalize_text(str(page.get("header") or ""))
            if _own and len(_own) <= 600:
                _header = _own
            if _header and len(_header) <= (600 if _own else 400):
                for _k in range(1, len(pieces)):
                    if not pieces[_k].lstrip().startswith(_header):
                        pieces[_k] = f"{_header}\n(продолжение таблицы)\n{pieces[_k]}"
                        glued[_k] = _header
        for _pi, piece in enumerate(pieces):
            cid = deterministic_id(file_rel, loc, str(idx), piece)
            try:
                norm_refs = find_references(piece)
            except Exception:  # noqa: BLE001
                norm_refs = []
            chunk = {
                "id": cid,
                "text": piece,
                "payload": {
                    "project": project,
                    "file": file_rel,
                    "file_name": file_name,
                    "loc": loc,
                    "page_number": page_no,
                    "section": section_code,
                    "section_num": sec_num,
                    "doc_type": doc_type,
                    "normative_ref": norm_refs,
                    "is_table": is_table,
                    "doc_sha": doc_sha,
                    "chunk_index": idx,
                },
            }
            if page.get("excel_rule"):
                chunk["payload"]["excel_rule"] = page["excel_rule"]
            if is_table and page.get("origin"):
                # v0.63: таблица найдена по линиям сетки страницы PDF и повторяет её текст («grid») — потребители
                # «текста страницы» (сверка значений генерации) такие куски не добавляют к тексту страницы
                chunk["payload"]["table_src"] = str(page["origin"])
            if is_table and len(pieces) > 1:
                # v0.63: как разрезана таблица — для склейки кусков (uprza_emissions.stitch_chunks): строки целые,
                # шапка этого куска названа; у кусков прежних индексов этих полей нет — склейка работает по-старому
                chunk["payload"]["table_cut"] = "rows"
                if _pi in glued:
                    chunk["payload"]["table_head"] = glued[_pi]
                if _pi < len(row_cont) and row_cont[_pi]:
                    chunk["payload"]["row_cont"] = True
            if ctx_prefix:
                chunk["embed_text"] = f"{ctx_prefix}\n{piece}"  # для эмбеддинга
                chunk["payload"]["ctx"] = ctx_prefix            # для BM25-корпуса
            out.append(chunk)
            idx += 1
    return out


# ───────────── v0.62 (аудит, C-06): шапка таблицы для продолжений ─────────────
_STAMP_WORD_RX = re.compile(r"\bИзм\b|Кол\.?\s*уч|№\s*док|\bПодп\b|\bДата\b|\bЛист\b|\d{3}/\d{2}/\d{2}-", re.I)
_LETTER_RX = re.compile(r"[^\W\d_]")


def table_header(text: str, max_lines: int = 6) -> str:
    """Строка-шапка таблицы (единица «ячейка | ячейка | …»): первая из первых max_lines строк, где не меньше двух ячеек
    со словами (3+ буквы) и это не строка рамки листа («Изм | Кол.уч | Лист | № док. | Подп. | Дата»). Нет такой — «»:
    продолжение таблицы остаётся без приклеенной шапки (лучше, чем с номером листа)."""
    for ln in (text or "").splitlines()[:max_lines]:
        s = ln.strip()
        if not s or len(s) > 400:
            continue
        good = [x for x in s.split("|") if len(_LETTER_RX.findall(x)) >= 3]
        if len(good) >= 2 and len(_STAMP_WORD_RX.findall(s)) < 2:
            return s
    return ""


# ───────────── v0.63 (C-06): таблица режется по целым строкам ─────────────
def chunk_table_rows(text: str, *, size: int = 1200, min_chunk: int = 80) -> tuple[list[str], list[bool]]:
    """Текст таблицы («ячейка | ячейка | …» по строке) → (куски, признаки «кусок продолжает строку предыдущего»).
    Куски собираются из ЦЕЛЫХ строк до size знаков, без перекрытия: раньше таблица резалась по знакам с перекрытием
    200, и 3 727 продолжений корпуса примера начинались с обрывка строки — числа под приклеенной шапкой не совпадали с
    графами. Строка длиннее size (ячейки с длинным текстом) режется по границе ячеек или по пробелу, её части помечаются. Короткий
    хвост (меньше min_chunk) присоединяется к предыдущему куску, а не выбрасывается («Итого: …» под таблицей)."""
    text = normalize_text(text)
    if not text:
        return [], []
    if len(text) <= size:
        return [text], [False]
    pieces: list[str] = []
    cont: list[bool] = []
    buf = ""
    for ln in text.split("\n"):
        if len(ln) > size:
            if buf:
                pieces.append(buf)
                cont.append(False)
                buf = ""
            parts = _split_long_row(ln, size)
            pieces += parts
            cont += [False] + [True] * (len(parts) - 1)
            continue
        if buf and len(buf) + 1 + len(ln) > size:
            pieces.append(buf)
            cont.append(False)
            buf = ln
        else:
            buf = (buf + "\n" + ln) if buf else ln
    if buf:
        if pieces and len(buf) < min_chunk and len(pieces[-1]) + 1 + len(buf) <= size * 1.5:
            pieces[-1] += "\n" + buf
        else:
            pieces.append(buf)
            cont.append(False)
    return pieces, cont


def _split_long_row(ln: str, size: int) -> list[str]:
    """Строка таблицы длиннее куска → части не длиннее size: по границе ячеек (« | »), иначе по пробелу; части,
    соединённые пробелом, дают исходную строку."""
    parts: list[str] = []
    start, n = 0, len(ln)
    while n - start > size:
        lo, hi = start + size // 2, start + size
        cut = ln.rfind(" | ", lo, hi)
        if cut < 0:
            cut = ln.rfind(" ", lo, hi)
        if cut < 0:
            cut = ln.rfind(" ", start + 1, hi)
        if cut <= start:
            parts.append(ln[start:hi])          # без единого пробела на size знаков — режем как есть
            start = hi
            continue
        parts.append(ln[start:cut])
        start = cut + 1
    if start < n:
        parts.append(ln[start:])
    return parts
