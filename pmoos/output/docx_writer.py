"""МОДУЛЬ 5 (часть 1): формирование откорректированного раздела ПМООС в .docx.

Архитектурное замечание (важно):
  По требованию пользователя исходные файлы проекта НЕ хранятся приложением
  (см. fix #9 — храним только имя проекта и чанки/токены в RAG-базе). Поэтому
  «откорректированный ПМООС» формируется как профессиональный документ-носитель
  корректировок: для каждого принятого ответа выводится конкретная правка в
  раздел ПМООС со ссылкой на источник (раздел/файл/страница). Если пользователь
  передаёт путь к исходному файлу ПМООС (original_oos_path), его текст
  извлекается и добавляется отдельным приложением для удобства сверки —
  непосредственного слепого переписывания произвольного документа не делаем,
  чтобы не повредить нормоконтроль.

Используется python-docx (работает на машине пользователя без Node.js).
Применяются принципы оформления из docx-skill: шрифт Arial, явные ширины
колонок таблиц (DXA), нумерация средствами Word, без юникод-«буллетов».
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

from ..paths import project_paths
from ..answer_fields import request_view, request_text
from ..pipeline.calc_text import display as calc_display
from ..pipeline.calc_tasks import for_work as task_for_work
from ..pipeline import table_location
from ..organization_names import _QNAME_RX, _QNAME_STR_RX, named_organization
from . import normative_links
from .common import clean_ctrl  # v0.62 (аудит, C-07)
from .common import (
    checked_answers, final_answer_text, source_ref, set_default_font,
    add_title, add_heading,
)


def _add_intro(doc: Document, project: str, object_type: str, n_corr: int, total: int) -> None:
    from .. import VERSION
    p = doc.add_paragraph()
    run = p.add_run(
        f"Документ сформирован автоматически системой {VERSION} "
        f"{datetime.now().strftime('%d.%m.%Y %H:%M')}. "
        f"Проект: «{project}». Тип объекта: {object_type}. "
    )
    run.font.size = Pt(10)
    p2 = doc.add_paragraph()
    note = (f"Включены решения по {n_corr} из {total} замечаний. "
            "Перечень для внутренней проверки. Внесение правок в исходные тома "
            "и согласование комплекта проверяются отдельно.")
    r2 = p2.add_run(note)
    r2.font.size = Pt(10)
    r2.italic = True
    r2.font.color.rgb = RGBColor(0xB0, 0x00, 0x00)


def _add_corrections(doc: Document, answers: list[dict]) -> None:
    from .answers_table import review_flags, volume_parts
    add_heading(doc, "1. Корректировки раздела ПМООС по замечаниям экспертизы", level=1)
    if not answers:
        doc.add_paragraph("Принятых корректировок нет.")
        return
    for raw_answer in answers:
        a = request_view(raw_answer)
        num = a.get("number", "?")
        add_heading(doc, f"Замечание №{num}", level=2)

        pr = doc.add_paragraph()
        pr.add_run("Замечание эксперта: ").bold = True
        pr.add_run(a.get("remark", "") or "—")

        for flag in review_flags(a):
            doc.add_paragraph("Проверить — " + flag)
        parts = volume_parts(a)
        for part in parts:
            volumes = ", ".join(str(t) for t in part["volumes"] if t)
            pc = doc.add_paragraph()
            pc.add_run("Правка" + (f" в том {volumes}" if volumes else "") + ". ").bold = True
            pc.add_run(part["shall"])
        if not parts and a.get("correction"):
            doc.add_paragraph("Предложение по корректировке. " + str(a["correction"]))

        ans = final_answer_text(a)
        if ans:
            pa = doc.add_paragraph()
            pa.add_run("Ответ для экспертизы: ").bold = True
            pa.add_run(ans)

        src = source_ref(a)
        ps = doc.add_paragraph()
        rs = ps.add_run(f"Источник: {src}")
        rs.italic = True
        rs.font.size = Pt(9)
        rs.font.color.rgb = RGBColor(0x55, 0x55, 0x55)

        md = (a.get("missing_data") or "").strip()
        if md:
            pm = doc.add_paragraph()
            rm = pm.add_run(f"Требуется дополнить данными: {md}")
            rm.font.size = Pt(9)
            rm.font.color.rgb = RGBColor(0xB0, 0x60, 0x00)


def _add_original_appendix(doc: Document, original_oos_path: str | Path, cfg) -> None:
    from ..ingest.loaders import extract_file
    try:
        pages = extract_file(Path(original_oos_path), ocr=False)
    except Exception as exc:  # noqa: BLE001
        doc.add_paragraph(f"(Не удалось прочитать исходный ПМООС: {exc})")
        return
    doc.add_page_break()
    add_heading(doc, "Приложение А. Исходный текст раздела ПМООС (для сверки)", level=1)
    note = doc.add_paragraph()
    rn = note.add_run(
        "Ниже приведён извлечённый текст исходного (неоткорректированного) раздела. "
        "Используйте его как основу: примените к нему правки из раздела 1."
    )
    rn.italic = True
    rn.font.size = Pt(9)
    for pg in pages:
        txt = (pg.get("text") or "").strip()
        if not txt:
            continue
        loc = pg.get("loc", "")
        if loc:
            h = doc.add_paragraph()
            rh = h.add_run(str(loc))
            rh.bold = True
            rh.font.size = Pt(9)
            rh.font.color.rgb = RGBColor(0x88, 0x88, 0x88)
        for para in txt.split("\n"):
            para = para.strip()
            if para:
                doc.add_paragraph(para)


def build_corrected_oos_docx(project: str, *, original_oos_path: str | Path | None = None,
                             cfg=None, out_path: str | Path | None = None) -> Path:
    """Сформировать рабочий перечень решений в DOCX. Тома не изменяются.

    Возвращает путь к созданному файлу (по умолчанию в out-папке проекта).
    """
    from ..config import load_config
    cfg = cfg or load_config()
    data = _load_answers(project)
    object_type = data.get("object_type") or cfg.get("object_type", "площадной")

    answers = checked_answers(project, data)
    if not answers:
        raise ValueError("Нет принятых ответов. Сначала согласуйте ответы или "
                         "выгрузите таблицу всех замечаний с параметром --what table.")

    doc = Document()
    set_default_font(doc, "Arial", 11)
    add_title(doc, "РАБОЧИЙ ПЕРЕЧЕНЬ РЕШЕНИЙ ПО ПМООС/ООС")
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rsub = sub.add_run("Перечень мероприятий по охране окружающей среды")
    rsub.font.size = Pt(12)
    rsub.bold = True

    _add_intro(doc, project, object_type, len(answers), len(data.get("answers", [])))
    _add_corrections(doc, answers)

    if original_oos_path:
        _add_original_appendix(doc, original_oos_path, cfg)

    out_dir = project_paths(project)["out"]
    out_dir.mkdir(parents=True, exist_ok=True)
    out = Path(out_path) if out_path else out_dir / f"ПМООС_рабочий_перечень_{project}.docx"
    if original_oos_path and Path(original_oos_path).resolve() == out.resolve():
        raise ValueError("Выберите отдельный файл для рабочего перечня. Исходный том сохранён.")

    def save(tmp):
        doc.save(str(tmp))
        if _load_answers(project).get("answers") != data.get("answers"):
            raise ValueError("За время подготовки изменились ответы. Сформируйте перечень заново.")
        checked_answers(project, data)

    _atomic_save(out, save)
    return out


def _load_answers(project: str) -> dict[str, Any]:
    from ..pipeline.block1_answers import load_answers
    return load_answers(project)


# ───────────── №10-11..14: правки ПРЯМО в исходных томах (жёлтым) ─────────────

def _anchor_token(text: str) -> str | None:
    """Маркер места из текста правки: «табл. 4.1», «т. 8.3», «раздел 5», «п. 2.3».

    Падежи учтены («в разделУ/пунктЕ/таблицАХ…») — иначе правка молча уходила
    «в конец» при обычной канцелярской формулировке замечания."""
    import re as _re
    # (?<![а-яёa-z]) — граница слова СЛЕВА: без неё «этап. 5» матчился на «п.»,
    # а «результат. 6» — на «т.» (находка аудита: якорь вставал в чужое место)
    m = _re.search(r"(?<![а-яёa-z])(?:табл(?:иц[аыеуах]{1,2}|\.)?|т\.|разд(?:ел[аеуы]?|\.)?|"
                   r"п(?:ункт[аеуы]?|\.)\.?)"
                   r"\s*№?\s*([\d][\d.]*)", (text or "").lower())
    return m.group(1).rstrip(".") if m else None


def _anchor_re(tok: str):
    """Регэксп поиска якоря с границами по цифрам: «4.1» НЕ должен находиться
    внутри «14.1», «4.12» или даты «04.11.2025» (иначе правка вставала не туда)."""
    import re as _re
    return _re.compile(r"(?<![\d.])" + _re.escape(tok) + r"(?![\d])")


def _find_anchor_paragraph(ptexts, tok: str | None):
    """Первый абзац, содержащий якорный номер (общая логика preview и записи).

    ptexts: список (paragraph|None, lower_text). Возвращает paragraph или None."""
    if not tok:
        return None
    rx = _anchor_re(tok)
    for p, lt in ptexts:
        if rx.search(lt):
            return p
    return None


def _iter_all_paragraphs(container, _seen=None):
    """Все абзацы документа: тело + ячейки таблиц (рекурсивно, включая вложенные).

    python-docx `document.paragraphs` НЕ включает абзацы внутри таблиц. В реальных
    томах ООС нумерованные таблицы/пункты («табл. 4.1», «п. 5.2») почти всегда
    лежат в таблицах — без этого обхода якорь не находится и правки уходят «в конец».
    Объединённые (merged) ячейки дедуплицируются по XML-элементу — иначе один и
    тот же абзац отдавался несколько раз."""
    if _seen is None:
        _seen = set()
    for p in container.paragraphs:
        yield p
    for tbl in getattr(container, "tables", []):
        for row in tbl.rows:
            for cell in row.cells:
                tc_id = id(cell._tc)
                if tc_id in _seen:
                    continue
                _seen.add(tc_id)
                yield from _iter_all_paragraphs(cell, _seen)


def _insert_paragraph_after(par, runs):
    """Вставляет новый абзац СРАЗУ ПОСЛЕ par. runs = [(text, bold, yellow)]."""
    from docx.text.paragraph import Paragraph
    from docx.oxml.ns import qn
    from docx.enum.text import WD_COLOR_INDEX
    new_p = par._p.makeelement(qn("w:p"), {})
    par._p.addnext(new_p)
    np = Paragraph(new_p, par._parent)
    for t, bold, hl in runs:
        r = np.add_run(t)
        r.bold = bold
        if hl:
            r.font.highlight_color = WD_COLOR_INDEX.YELLOW
    return np


def _sub_bounded(needle: str, hay: str) -> bool:
    """Подстрока с ЦИФРОВОЙ границей справа: «том 6» НЕ находится в «том 6.1»
    (иначе правка для тома 6.1 вставала и в том 6 — находка аудита; тома у
    пользователя реально нумеруются 6/6.1/6.2)."""
    import re as _re
    # граница: не цифра и не «.цифра» («том 6» ≠ «том 6.1»), но точка
    # РАСШИРЕНИЯ допустима («том 6.3» ∈ «том 6.3.docx») — иначе (05.08) ни один
    # ответ не матчился с томом и все 75 правок уезжали в первый том
    return bool(needle) and _re.search(_re.escape(needle) + r"(?!\.?\d)", hay) is not None


def _volume_tokens(text: str) -> set[str]:
    """Номера томов, названные в тексте: «Том 6.1», «том 6.2,», «тома 6.1–6.3»
    → {'6.1','6.2'}. Диапазон «6.1–6.3» раскрывается по последней цифре.
    v0.62 (A-10): общий разборщик (pipeline.volnum) — и «том 8» без точки, «томом 3.1.2»; прежний разбор ниже — запас."""
    try:
        from ..pipeline.volnum import volume_numbers
        return set(volume_numbers(text))
    except Exception:  # noqa: BLE001
        pass
    import re as _re
    out: set[str] = set()
    low = (text or "").lower().replace("ё", "е")
    num = r"\d+(?:\.\d+)+"
    # после слова «том/тома» — ЦЕПОЧКА номеров: «6.1, 6.2 и 6.3», «6.1–6.3»
    # (ревью: «тома 6.1 и 6.2» давало только 6.1)
    # v0.62 (A-02): «в томах 6.1, 6.2», «томов 6.1 и 6.3», «томам 6.1–6.3» — те же перечни томов
    for m in _re.finditer(r"том(?:ах|ами|ам|ов|[аеу])?\s*(?:№\s*)?(" + num + r"(?:\s*(?:,|;|и|[-–—])\s*" + num + r")*)", low):
        chain = m.group(1)
        parts = _re.split(r"\s*(?:,|;|и)\s*", chain)
        for part in parts:
            rng = _re.split(r"\s*[-–—]\s*", part)
            if len(rng) == 2:
                a, b = rng
                pa, pb = a.rsplit(".", 1), b.rsplit(".", 1)
                if pa[0] == pb[0] and pa[1].isdigit() and pb[1].isdigit() and int(pa[1]) <= int(pb[1]):
                    for k in range(int(pa[1]), int(pb[1]) + 1):
                        out.add(f"{pa[0]}.{k}")
                    continue
            for tok in _re.findall(num, part):
                out.add(tok)
    return out


def _src_volume_token(src: Path) -> str:
    """Номер тома из имени файла: «Раздел ПД №6_ООС_том 6.1.docx» → '6.1'."""
    import re as _re
    try:
        from ..pipeline.volnum import file_volume_token     # v0.62 (A-10): общий разборщик, и «том 8» без точки
        return file_volume_token(str(src))
    except Exception:  # noqa: BLE001
        pass
    m = _re.search(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)+)", src.stem.lower())
    if m:
        return m.group(1)
    m = _re.search(r"(\d+\.\d+(?:\.\d+)*)", src.stem)
    return m.group(1) if m else ""


def _match_volume(a: dict, src: Path) -> bool:
    """Относится ли принятый ответ к данному тому.

    Смотрим НЕ ТОЛЬКО служебное поле «Том ООС» (оно часто пусто/неверно), но и
    «где править» и текст замечания: «Том 6.2, п. 4.2.3» → том 6.2. Реальный
    случай (05.09): полтора десятка правок «Том 6.2/6.3» ложились в том 6.1."""
    tok = _src_volume_token(src)
    # 0) v0.55: тома-адресаты, определённые из текста замечания при ответе
    from ..pipeline.legacy_destination import adjacent_only, effective
    if adjacent_only(a) or _foreign_section(a, src):
        return False
    tv = effective(a)
    if tv:
        return _file_volume_token(src, set(tv)) in tv
    # Приоритет: 1) «Том X.Y» в «где править» (ИИ пишет адрес правки);
    # 2) служебное поле «Том ООС»; 3) только если оба пусты — тома из текста
    # замечания (ревью: в замечании часто упомянут ЧУЖОЙ том — «см. том 5.1
    # ПОС» — и он не должен перебивать верное поле)
    named = _volume_tokens(a.get("edit_location") or "")
    if named and tok:
        return tok in named
    v = (a.get("oos_volume") or "").lower().strip()
    n, stem = src.name.lower(), src.stem.lower()
    if not v:
        named = _volume_tokens(a.get("remark") or "")
        return bool(tok) and tok in named
    if _sub_bounded(v, n) or _sub_bounded(n, v) or _sub_bounded(stem, v):
        return True
    vp = Path(v)
    # stem берём ТОЛЬКО если v — имя файла с настоящим расширением
    # (иначе Path("том 6.1").stem == "том 6" и правка утекает в чужой том)
    if vp.suffix.lower() in (".docx", ".doc", ".pdf"):
        return _sub_bounded(vp.stem.lower(), n)
    return False


# ─────────────── v0.45: настоящая корректировка тома ───────────────
# Жалоба пользователя (05.08): «текст замечания просто напечатан поверх ООС —
# нужно в ООС находить, где исправлять, что на что, и делать откорректированный
# том». Диагностика на реальных томах ПРИМЕРА показала ТРИ причины:
#  1) исходные .docx — конверсия из PDF с ИСПОРЧЕННОЙ кодировкой шрифта: в XML
#     «Ɂɚɤɚɡɱɢɤ» вместо «Заказчик» (единое смещение +0x1D6 + 3 спецсимвола);
#     поиск по нормальному тексту не находил НИЧЕГО;
#  2) 33 % текста лежит в текстовых рамках (w:txbxContent) — python-docx их
#     не обходит;
#  3) каждая строка PDF — отдельный абзац (медиана 20 символов, слова разорваны
#     переносами «сель скохозяйственного») — сравнение с одним абзацем бессмысленно.
# Решение: декодер кодировки, обход всех w:p (включая рамки), поиск места по
# ОКНУ соседних строк через символьные n-граммы без пробелов (переносам всё
# равно), замена группы строк на «стало» СТАНДАРТНЫМ шрифтом (в кастомном
# шрифте тома обычная кириллица показалась бы кракозябрами), markdown-таблица
# → настоящая таблица docx, не найденное — компактно в конец без текста ответа.
# Один план для предпросмотра и записи.

_GARBLE_SHIFT = 0x1D6
_GARBLE_EXTRA = {"ʋ": "№", "ɺ": "ё", "ʌ": "/", "Ɫ": "Л"}
_GARBLE_FIRST = 0x0410 - _GARBLE_SHIFT
_GARBLE_LAST = 0x044F - _GARBLE_SHIFT
_GARBLE_RX = re.compile(f"[{chr(_GARBLE_FIRST)}-{chr(_GARBLE_LAST)}{''.join(_GARBLE_EXTRA)}]")
_GARBLE_MAP = {i: i + _GARBLE_SHIFT for i in range(_GARBLE_FIRST, _GARBLE_LAST + 1)}
_GARBLE_MAP.update(str.maketrans(_GARBLE_EXTRA))


def clip_phrases(s: str, n: int = 600) -> str:
    """v0.58, Т13, п.2 (доработка): причина ручной строки бывает из нескольких частей («своя причина; противоречит
    правке №7 …») — в выноске PDF она обрезалась на 300 знаков посреди слова («— сог»), и последняя, главная часть
    терялась (и в ТАБЛИЦЕ изменений — на 220). Теперь до n знаков, а если длиннее — по границе части («; ») с «…»."""
    s = (s or "").strip()
    if len(s) <= n:
        return s
    cut = s.rfind("; ", 0, n)
    return (s[:cut] if cut > n // 2 else s[:n].rsplit(" ", 1)[0]) + " …"


def decode_garbled(text: str) -> str:
    """Восстановить кириллицу из «ɡɚɤɚɡɱɢɤ»-кодировки PDF→DOCX конверсий."""
    if not text:
        return ""
    # По одному знаку на входе и на выходе. Не создаём список из миллионов
    # односимвольных строк при открытии проекта с нормальной кириллицей.
    return text.translate(_GARBLE_MAP) if _GARBLE_RX.search(text) else text


def garble_ratio(text: str) -> float:
    """Доля «испорченных» символов — признак конверсии из PDF."""
    if not text:
        return 0.0
    bad = sum(1 for ch in text if 0x0230 <= ord(ch) <= 0x02AF)
    return bad / len(text)


def _all_paragraphs(doc):
    """ВСЕ абзацы документа в документном порядке — тело, таблицы, текстовые
    рамки (w:txbxContent): python-docx `paragraphs` рамок не видит, а в
    PDF-конверсиях там треть текста."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    # БЕЗ дедупа по id(el): lxml отдаёт временные прокси, id переиспользуется —
    # такой «seen» молча пропускал абзацы (05.08: метки «терялись», 2 из 15).
    # body.iter и так выдаёт каждый элемент ровно один раз.
    for el in doc.element.body.iter(qn("w:p")):
        yield Paragraph(el, doc)


def _norm(s: str) -> str:
    """Для сравнения: декод, нижний регистр, ё→е, без пробелов и пунктуации —
    переносы строк PDF («свя зи») перестают мешать."""
    import re as _re
    s = decode_garbled(s or "").lower().replace("ё", "е")
    return _re.sub(r"[^а-яa-z0-9]+", "", s)


def _grams(s: str, n: int = 5) -> set[str]:
    return {s[i:i + n] for i in range(len(s) - n + 1)} if len(s) >= n else set()


_STOP_RU = {
    "в", "на", "и", "с", "по", "для", "от", "до", "из", "при", "не", "что", "как",
    "или", "а", "о", "об", "у", "к", "за", "же", "то", "это", "его", "их", "бы",
    "был", "была", "были", "было", "быть", "также", "том", "тома", "раздел",
    "разделе", "пункт", "пункте", "указано", "указан", "указана", "указаны",
    "данные", "данных", "проект", "проекта", "проектом", "объект", "объекта",
    "объекте", "настоящий", "настоящем", "рассматриваемого", "рассматриваемый",
    "согласно", "соответствии", "требований", "требованиями", "приведены",
    "приведен", "приведена", "представлены", "представлен", "представлена",
    "отсутствуют", "отсутствует", "имеются", "имеется", "необходимо", "следует",
    # юридические слова-паразиты: уводили правки в список нормативов
    # («Постановления Правительства Российской Федерации», 05.09)
    "постановление", "постановления", "постановлением", "правительства",
    "правительство", "российской", "федерации", "федеральный", "федерального",
    "закона", "закон", "приказ", "приказа", "приказом", "требования", "статьи",
    # общие слова названий глав ООС: без них «МЕРОПРИЯТИЯ ПО ОХРАНЕ ОКРУЖАЮЩЕЙ
    # СРЕДЫ» совпадала с любой темой и перебивала профильный раздел (ревью)
    "окружающей", "окружающую", "окружающая", "среды", "среду", "среда",
    "охрана", "природной", "природную", "природная", "перечень", "перечня",
    # каркасные слова заголовков ООС — тему задаёт ОБЪЕКТ воздействия
    # («…АКУСТИЧЕСКИХ ПОЛЕЙ», «…НА РАСТИТЕЛЬНЫЙ МИР»), а не эти слова
    "мероприятия", "мероприятий", "мероприятиям", "воздействие", "воздействия",
    "воздействию", "воздействий", "оценка", "оценки", "оценке", "оценку",
    "пункта", "пункту", "пунктом", "уточнить", "указать", "представить",
    "привести", "дополнить", "обосновать", "замечание", "замечания", "экспертизы",
}


_STOP_PREF: set[str] = set()


def _sig_words(text: str) -> set[str]:
    """Значимые слова → префиксы 5 букв (грубый стемминг). Стоп-слова
    сверяются ТОЖЕ по префиксу: иначе «мероприятиям»/«охраной» проходили и
    общая глава «МЕРОПРИЯТИЯ ПО ОХРАНЕ ОКРУЖАЮЩЕЙ СРЕДЫ» ловила любую тему."""
    import re as _re
    if not _STOP_PREF:
        _STOP_PREF.update(w[:5] for w in _STOP_RU if len(w) >= 5)
    out: set[str] = set()
    for w in _re.findall(r"[а-яёa-z0-9]+", decode_garbled(text or "").lower()):
        if len(w) < 5 or w in _STOP_RU or w[:5] in _STOP_PREF:
            continue
        out.add(w[:5])
    return out


def _loc_hints(location: str) -> list[tuple[str, str]]:
    """[(вид, номер)] из «где править»: вид — "table" или "item". «Таблица 3.6»
    ищется ТОЛЬКО как подпись таблицы и никогда не понижается до «п. 3.6»
    (тестировщик №4: правка к таблице 3.6 вставала в п. 3.6 «шум»)."""
    import re as _re
    out: list[tuple[str, str]] = []
    for m in _re.finditer(r"(п(?:ункт[аеуы]?|\.)|табл\w*\.?|разд\w*\.?)\s*№?\s*(\d+(?:\.\d+)*)",
                          (location or "").lower()):
        kind = "table" if m.group(1).startswith("табл") else "item"
        out.append((kind, m.group(2).rstrip(".")))
    multi = [h for h in out if "." in h[1]]
    single = [h for h in out if "." not in h[1]]
    return list(dict.fromkeys(multi + single))


def _is_md_table(text: str) -> bool:
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return len(lines) >= 2 and sum(1 for l in lines if l.count("|") >= 2) >= 2


def _md_table_rows(text: str) -> list[list[str]]:
    import re as _re
    rows = []
    for l in (text or "").splitlines():
        if l.count("|") < 2:
            continue
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        if all(_re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    return rows


def _protected_form(doc, pars) -> set[int]:
    """Титул, содержание и результат многоабзацного поля не являются текстом для автозамены."""
    from docx.oxml.ns import qn
    title = {"title", "subtitle", "название", "подзаголовок", "титул", "титульныйлист"}
    protected_styles, parents, titles = set(), {}, set()
    for st in doc.styles:
        sid = st.style_id
        if not sid:
            continue
        keys = {_norm(sid), _norm(st.name or "")}
        if keys & title:
            titles.add(sid)
        if keys & title or any(re.fullmatch(r"(?:toc|оглавление|содержание)(?:[1-9]|heading)?", s)
                               for s in keys):
            protected_styles.add(sid)
        base = st.element.find(qn("w:basedOn"))
        if base is not None:
            parents[sid] = base.get(qn("w:val"))
    for group in (titles, protected_styles):
        while derived := {sid for sid, base in parents.items() if base in group} - group:
            group.update(derived)

    protected = set()
    field_depth = 0
    first_page = True
    has_title = has_volume = volume_label = False
    centered = 0
    contents = None
    contents_titles = set()
    tag_field, attr_kind = qn("w:fldChar"), qn("w:fldCharType")
    cell_tag = qn("w:tc")
    for i, par in enumerate(pars):
        el = par._p
        style = el.style
        # В обычном DOCX заголовок содержания и титул могут быть набраны
        # стилем Normal. Ищем явные разрывы и начало основного раздела.
        if (i < 250 and re.fullmatch(r"\s*(содержание|оглавление)\s*", par.text, re.I)
                and next(el.iterancestors(cell_tag), None) is None):
            contents = i
            contents_titles.clear()
        if contents is not None:
            heading = _norm(style or "")
            # В конверсии из PDF разрыва и стиля Heading часто нет. Начало
            # двухстрочного пункта повторяется в тексте после оглавления.
            raw = par.text.strip()
            label = re.split(r"\.{3,}|…{2,}|\t", raw, maxsplit=1)[0].strip()
            numbered = re.match(r"^(\d+(?:\.\d+)*)\.?\s+[А-ЯЁA-Za-zа-яё]", label)
            key = (numbered[1], _norm(label)) if numbered else None
            repeated = (key in contents_titles and raw == label and style not in protected_styles
                        and not field_depth and next(el.iterancestors(cell_tag), None) is None)
            if i > contents and (
                el.xpath('./w:pPr/w:pageBreakBefore[not(@w:val="0" or @w:val="false" or @w:val="off")]')
                or re.fullmatch(r"(?:heading|заголовок)[1-9]", heading)
                or repeated
            ):
                contents = None
            else:
                protected.add(i)
                if key:
                    contents_titles.add(key)
                if el.xpath('./w:pPr/w:sectPr | ./w:r/w:br[@w:type="page"]'):
                    contents = None
        if style in protected_styles or field_depth:
            protected.add(i)
        for field in el.iter(tag_field):
            kind = field.get(attr_kind)
            if kind == "begin":
                field_depth += 1
            elif kind == "end" and field_depth:
                field_depth -= 1
        if first_page and i < 80:
            # В учебном/рабочем томе часто лишь одна строка титула имеет стиль Title.
            # Соседние строки защищаем только при распознанном титуле с явной границей.
            before = el.xpath('./w:pPr/w:pageBreakBefore[not(@w:val="0" or @w:val="false" or @w:val="off")]')
            if before and i:
                if volume_label or (has_title or centered >= 3) and has_volume:
                    protected.update(range(i))
                first_page = False
                continue
            if el.xpath('./w:pPr/w:jc[@w:val="center"]') and par.text.strip():
                centered += 1
            has_title |= style in titles
            has_volume |= bool(re.match(r"^\s*том\s*№?\s*\d", par.text, re.I))
            # Отдельная строка «Том 6.2» и явный конец первой страницы
            # достаточны и без центрирования, в том числе заданного стилем.
            volume_label |= bool(re.fullmatch(r"\s*том\s*№?\s*\d+(?:[.-]\d+)*\.?\s*", par.text, re.I))
            if el.xpath('./w:pPr/w:sectPr | ./w:r/w:br[@w:type="page"]'):
                if volume_label or (has_title or centered >= 3) and has_volume:
                    protected.update(range(i + 1))
                first_page = False
    # Word хранит встроенный титул и некоторые оглавления в отдельном блоке.
    by_element = None
    for gallery in doc.element.body.iter(qn("w:docPartGallery")):
        if _norm(gallery.get(qn("w:val"))) not in {
                "coverpages", "tableofcontents", "титульныестраницы", "титульныелисты", "оглавления"}:
            continue
        sdt = next(gallery.iterancestors(qn("w:sdt")), None)
        if sdt is not None:
            if by_element is None:
                by_element = {p._p: j for j, p in enumerate(pars)}
            protected.update(by_element[p] for p in sdt.iter(qn("w:p")) if p in by_element)
    return protected


class _Index:
    """Индекс абзацев тома для быстрого нечёткого поиска."""

    def __init__(self, doc):
        from docx.oxml.ns import qn as _qn
        from .word_tables import WordTables
        self.word_tables = WordTables(doc.element.body, doc=doc)
        self.pars = list(_all_paragraphs(doc))
        self.text = [(p.text or "") for p in self.pars]
        # v0.62 (аудит, C-01): ЯЧЕЙКА ТАБЛИЦЫ Word каждого абзаца — путь ближайшего w:tc («» — абзац вне таблицы). Окно
        # замены из абзацев РАЗНЫХ ячеек (или ячейки и текста вне таблицы) склеивало ячейки: весь текст «стало» вставал в
        # первую, остальные пустели, статус «✓ заменено». Путь, а не id элемента: lxml отдаёт временные прокси
        # проверка R_C, п. 5: номер w:tc за один проход, а не getpath() на каждый абзац ячейки (том с 400 таблицами строился
        # в 4 раза дольше); список ячеек держится в индексе — пока на элементы есть ссылки, прокси lxml постоянны
        self._tcs = list(doc.element.body.iter(_qn("w:tc")))
        _tc_num = {tc: n for n, tc in enumerate(self._tcs)}
        self.cell: list[str] = []
        for p in self.pars:
            _tc = next(iter(p._p.iterancestors(_qn("w:tc"))), None)
            self.cell.append(f"tc{_tc_num[_tc]}" if _tc is not None else "")
        # ДЕРЖАТЕЛИ НЕТЕКСТОВОГО СОДЕРЖИМОГО: абзацы с рисунком, текстовой
        # рамкой (в PDF-конверсиях один «пустой» абзац держит до 1500 рамок =
        # страницы тома) или полем. В окно замены такие абзацы НЕ попадают —
        # иначе очистка окна уносила рисунок/страницы (ревью 05.09)
        self.form = _protected_form(doc, self.pars)
        self.holders: set[int] = set(self.form)
        for i, p in enumerate(self.pars):
            el = p._p
            for child in el.iter(_qn("w:drawing"), _qn("w:pict"), _qn("w:txbxContent"),
                                 _qn("w:fldChar"), _qn("w:object")):
                # рамка/рисунок ВНУТРИ вложенной рамки принадлежат её абзацу
                anc = child.getparent()
                nested = False
                while anc is not None and anc is not el:
                    if anc.tag == _qn("w:txbxContent"):
                        nested = True
                        break
                    anc = anc.getparent()
                if not nested:
                    self.holders.add(i)
                    break
        self.norm = [_norm(t) for t in self.text]
        self.words = [_sig_words(t) for t in self.text]
        self.garbled = garble_ratio("".join(self.text[:3000]))
        # КОЛОНТИТУЛЫ: в PDF-конверсии верхний/нижний колонтитул повторяется на
        # каждой странице отдельной строкой («ПРИЛОЖЕНИЕ РАСЧЕТ РАССЕИВАНИЯ…»,
        # шифр тома). Пять правок легли в такую строку (05.09) — исключаем
        # строки, повторяющиеся ≥5 раз, из поиска мест и заголовков
        cnt: dict[str, int] = {}
        for nrm in self.norm:
            if nrm:
                cnt[nrm] = cnt.get(nrm, 0) + 1
        # только ДЛИННЫЕ повторы (≥20 символов без пробелов): короткие ячейки
        # «шт», «м3», числа повторяются сотни раз и не колонтитулы (порог без
        # длины вычёркивал 25 % строк тома — всё уходило «вручную»)
        self.noise: set[int] = {i for i, nrm in enumerate(self.norm)
                                if nrm and 20 <= len(nrm) < 160 and cnt[nrm] >= 5}
        # v0.62 (аудит, C-03): СТРОКИ ТАБЛИЦ — не колонтитул, хотя и повторяются: вещество с кодом в таблице выбросов по
        # этапам («0301 Азота диоксид…» — 5–6 раз в томе), «ИТОГО…», строка с кодом ФККО, абзац в ячейке таблицы Word.
        # Раньше цитата «было» с такой строкой «в томе не находилась» (в томе с таблицами Word — любая ячейка с названием
        # вещества)
        self.noise -= {i for i in self.noise if self.cell[i] or _table_line(self.text[i])}
        # ОГЛАВЛЕНИЕ (тестировщик №4: 5 вставок легли в оглавление — двухстрочный
        # пункт оглавления несёт отточие только во второй строке, и первая
        # проходила как «заголовок»). Зона оглавления = самый плотный кластер
        # строк с отточием в первых 40 % тома; вся зона исключается из поиска
        self.toc: set[int] = set()
        front = max(200, int(len(self.text) * 0.4))
        dotted = [i for i, t in enumerate(self.text[:front]) if re.search(r"\.{5,}|…{3,}", t)]
        groups: list[list[int]] = []
        for i in dotted:
            if groups and i - groups[-1][-1] <= 8:
                groups[-1].append(i)
            else:
                groups.append([i])
        best_g = max(groups, key=len) if groups else []
        if len(best_g) >= 5:
            self.toc = set(range(max(0, best_g[0] - 2), best_g[-1] + 1))
            self.noise |= self.toc
        self.noise.update(self.form)
        # слово → множество индексов абзацев (для предфильтра кандидатов)
        self.inv: dict[str, set[int]] = {}
        for i, ws in enumerate(self.words):
            if i in self.noise:
                continue
            for w in ws:
                self.inv.setdefault(w, set()).add(i)
        # ЗАГОЛОВКИ РАЗДЕЛОВ ТОМА (для поиска места ПО ТЕМЕ): в PDF-конверсиях
        # заголовки идут ЗАГЛАВНЫМИ и БЕЗ номеров («ОХРАНА НЕДР»), номера
        # пунктов из ответов («п. 3.5.1») в тексте не существуют (05.09).
        # Кандидат: короткая строка, не колонтитул, не конец фразы, после неё
        # идёт текст; ЗАГЛАВНЫМИ — всегда, обычным регистром — если перед ней
        # пустая/короткая строка (подраздел).
        import re as _re
        # heads: (idx_первой_строки, слова, заголовок ЗАГЛАВНЫМИ?, текст)
        self.heads: list[tuple[int, set[str], bool, str]] = []
        n = len(self.text)
        i = 0
        while i < n:
            dt = decode_garbled(self.text[i]).strip()
            L = len(dt)
            ok = (12 <= L <= 120 and i not in self.noise and "\t" not in dt
                  and dt[-1] not in ".,;:" and _re.search(r"[А-ЯЁа-яё]{4,}", dt))
            if not ok:
                i += 1
                continue
            letters = _re.sub(r"[^А-ЯЁа-яёA-Za-z]", "", dt)
            caps = bool(letters) and letters == letters.upper()
            prev_short = i == 0 or len(self.text[i - 1].strip()) < 40
            if not (caps or (dt[0].isupper() and prev_short)):
                i += 1
                continue
            # ЗАГЛАВНЫЙ заголовок часто разорван PDF на 2–3 строки
            # («ВЫБРОСЫ ЗАГРЯЗНЯЮЩИХ» / «ВЕЩЕСТВ В АТМОСФЕРУ») — склеиваем
            j = i + 1
            title = dt
            if caps:
                while j < n:
                    nx = decode_garbled(self.text[j]).strip()
                    nl = _re.sub(r"[^А-ЯЁа-яёA-Za-z]", "", nx)
                    if 3 <= len(nx) <= 120 and nl and nl == nl.upper() and "\t" not in nx \
                            and _re.search(r"[А-ЯЁ]{3,}", nx) and j not in self.noise:
                        title += " " + nx
                        j += 1
                    else:
                        break
            body = sum(1 for q in range(j, min(n, j + 6)) if len(self.text[q]) > 60)
            if body >= 2:
                ws = _sig_words(title)
                if ws:
                    # last = ПОСЛЕДНЯЯ строка склеенного заголовка: вставка идёт
                    # после неё, а не между строками заголовка (ревью)
                    self.heads.append((i, ws, caps, title[:100], j - 1))
            i = j
        self._head_pos = [h[0] for h in self.heads]
        self.head_lines: set[int] = set()
        self.caps_head_lines: set[int] = set()     # только заголовки ЗАГЛАВНЫМИ — надёжные
        for h in self.heads:
            self.head_lines.update(range(h[0], h[4] + 1))
            if h[2]:
                self.caps_head_lines.update(range(h[0], h[4] + 1))

    def heading_end(self, i: int) -> int:
        """Последняя строка заголовка, начатого строкой i: PDF рвёт длинный
        заголовок на 2–3 строки, вставка «после заголовка» в первую из них
        разрывала его (тестировщик №4: 5 разорванных заголовков)."""
        n = len(self.text)
        j = i
        for _ in range(3):
            cur = decode_garbled(self.text[j]).strip()
            if j + 1 >= n or not cur or cur[-1] in ".:;!?":
                break
            nx = decode_garbled(self.text[j + 1]).strip()
            if not nx or len(nx) > 120 or (j + 1) in self.noise or (j + 1) in self.holders:
                break
            nl = re.sub(r"[^А-ЯЁа-яёA-Za-z]", "", nx)
            cl = re.sub(r"[^А-ЯЁа-яёA-Za-z]", "", cur)
            caps_cont = bool(nl) and nl == nl.upper() and bool(cl) and cl == cl.upper() \
                and not re.match(r"^\d", nx)
            if not (caps_cont or nx[0].islower()):
                break
            j += 1
        return j

    def sentence_end(self, i: int) -> int:
        """Строка, где кончается предложение, начатое в строке i (в PDF-конверсии
        абзац = строка; вставка после середины предложения рвала его)."""
        n = len(self.text)
        j = i
        for _ in range(8):
            cur = decode_garbled(self.text[j]).strip()
            if not cur or cur[-1] in ".!?;:" or j + 1 >= n:
                break
            if (j + 1) in self.holders or (j + 1) in self.noise or (j + 1) in self.head_lines \
                    or _HEAD_LINE_RX.match(decode_garbled(self.text[j + 1])):
                break
            j += 1
        return j

    def find_topic_heading(self, topic: set[str], *, strict: bool = False
                           ) -> tuple[int, int, float, str]:
        """Заголовок раздела, лучше всего совпадающий с темой ответа (значимые
        слова «где править» + замечания). Возвращает (idx, end_idx, score,
        текст заголовка); idx=-1 если совпадение слабое. Заголовки ЗАГЛАВНЫМИ
        (главы) надёжнее строк обычного регистра — для последних порог выше.
        strict=True (название в кавычках): достаточно и одного точного слова,
        если оно покрывает ≥ половины заголовка."""
        best = (-1, -1, 0.0, "")
        for pos, (i, ws, caps, title, last) in enumerate(self.heads):
            ov = len(topic & ws)
            if ov == 0:
                continue
            cover = ov / len(ws)
            if strict:
                if ov < 2 and cover < 0.5:
                    continue
            elif ov < 2 or (not caps and (ov < 3 and cover < 0.6)):
                continue
            score = cover + 0.05 * ov + (0.1 if caps else 0.0)
            # слабое совпадение по теме (0.27–0.29 на реальных томах) уводило
            # правку в чужой раздел — лучше честно «вручную»
            if score < 0.35 and not strict:
                continue
            if score > best[2]:
                end = self._head_pos[pos + 1] if pos + 1 < len(self._head_pos) else min(len(self.text), i + 600)
                # возвращаем ПОСЛЕДНЮЮ строку заголовка: вставка — после неё
                best = (last, end, score, title[:80])
        return best

    def window_text(self, i: int, k: int) -> str:
        return "".join(self.norm[i:i + k])

    def find(self, was: str, used: set[int], lo: int = 0, hi: int | None = None):
        """Лучшее окно строк [i, i+k) для «было»: (i, k, score)."""
        hi = len(self.pars) if hi is None else hi
        ww = _sig_words(was)
        wn = _norm(was)
        wg = _grams(wn)
        if len(ww) < 2 or len(wg) < 8:
            return -1, 0, 0.0
        # кандидаты: абзацы, где встречаются ≥2 значимых слова «было»
        cnt: dict[int, int] = {}
        for w in ww:
            for i in self.inv.get(w, ()):
                if lo <= i < hi:
                    cnt[i] = cnt.get(i, 0) + 1
        # топ-60 кандидатов по числу совпавших значимых слов: на 64k строк ×
        # 75 ответов полный перебор окон занимал бы минуты. При равном числе слов — по
        # порядку строк (Т8: порядок множества слов зависит от хэш-сида процесса, и один и
        # тот же план давал то замену, то «вручную» — 6.2 №42)
        cands = sorted(cnt, key=lambda i: (-cnt[i], i))[:60]
        best = (-1, 0, 0.0)
        best_dist = 10 ** 9
        conflicts = {}

        def mismatch(pos, count):
            if (pos, count) not in conflicts:
                conflicts[pos, count] = _quantity_problem(self, pos, count, was)
            return conflicts[pos, count]

        target_len = len(wn)
        for c in cands:
            for start in range(max(lo, c - 3), c + 1):
                if start in used or start in self.noise or start in self.holders:
                    continue
                if not self.norm[start]:
                    # окно не начинается с пустой строки или строки из одних знаков («.» в
                    # PDF-конверсии): оно равно окну со следующей строки, а при равном сходстве
                    # выигрывало первым и тащило в замену «.»-строки штампа (Т8, 6.2 №42)
                    continue
                acc = ""
                for k in range(1, 12):
                    # окно НЕ пересекает уже занятые правкой строки (ревью:
                    # вторая замена затирала первую) и держателей рамок/рисунков
                    j = start + k - 1
                    if start + k > hi or j in self.noise or j in used or j in self.holders:
                        break
                    acc += self.norm[start + k - 1]
                    if len(acc) < target_len * 0.5:
                        continue
                    if len(acc) > target_len * 2.2 + 40:
                        break
                    g = _grams(acc)
                    if not g:
                        continue
                    score = len(wg & g) / len(wg)
                    # штраф за окно сильно длиннее «было» (захват чужого текста)
                    if len(acc) > target_len * 1.6:
                        score *= 0.9
                    # при РАВНОМ сходстве берём окно, ближайшее по длине к «было»:
                    # иначе выигрывало окно с лишней строкой сверху (заголовок
                    # «Раздел 10…» затирался заменой — найдено тестом)
                    dist = abs(len(acc) - target_len)
                    if (score > best[2] or (score == best[2] and dist < best_dist)
                            or (score == best[2] and score >= REPLACE_MIN_SCORE and dist == best_dist
                                and (start, k) != best[:2] and mismatch(*best[:2]) and not mismatch(start, k))):
                        best = (start, k, score)
                        best_dist = dist
        return best

    _FRONT_RX = None   # строки состава проекта / оглавления — не заголовки тела

    def _is_front_matter(self, i: int) -> bool:
        """«3.3.2 717/14/15-П-1/ТКР.ЭС» (состав проекта), «3.3.2 …….. 45»
        (оглавление) — такие строки первыми содержат номер пункта и раньше
        перехватывали вставку «по заголовку» (реальный случай 05.09)."""
        import re as _re
        if _Index._FRONT_RX is None:
            _Index._FRONT_RX = _re.compile(
                r"\d+/\d+/\d+-|\.{4,}\s*\d*\s*$|\s\d{1,3}\s*$|^содержание|^оглавление")
        return bool(_Index._FRONT_RX.search(decode_garbled(self.text[i]).strip().lower()))

    def find_heading(self, hint: str, kind: str = "item"):
        """Индекс ЗАГОЛОВКА пункта/таблицы «hint» В ТЕЛЕ тома: короткая строка,
        НАЧИНАЮЩАЯСЯ с номера (не «рис. 3.5.1» посреди текста), не из состава
        проекта/оглавления, и после неё идёт обычный текст (≥2 из следующих 6
        строк длиннее 60 символов). Первое такое вхождение."""
        import re as _re
        # после номера — пробел и слово с ЗАГЛАВНОЙ («3.3.2 Характеристика…»);
        # строки таблиц «1 п п Наименование», списки «5 - Особо большой», текст
        # «7 время в течении…» — не заголовки (реальные промахи 05.09)
        # заголовок бывает и ЗАГЛАВНЫМИ («3.5.1 ИНТЕНСИВНОСТЬ ДВИЖЕНИЯ»)
        if kind == "table":
            # только ПОДПИСЬ таблицы («Таблица 5.11 – …» в начале строки)
            rx_t = _re.compile(r"^(?i:табл(?:ица|\.))\s*№?\s*" + _re.escape(hint) + r"(?!\d|\.\d)")
            for i, t in enumerate(self.text):
                dt = decode_garbled(t).strip()
                if dt and len(dt) <= 200 and rx_t.match(dt) and i not in self.noise \
                        and not self._is_front_matter(i):
                    return i
            return -1
        rx = _re.compile(r"^(?i:п\.?|пункт|раздел)?\s*№?\s*"
                         + _re.escape(hint) + r"(?![\d])[.)]?\s+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z]{2,}")
        n = len(self.text)
        for i, t in enumerate(self.text):
            dt = decode_garbled(t).strip()
            if not dt or len(dt) > 140 or "\t" in dt or not rx.match(dt):
                continue
            if self._is_front_matter(i) or i in self.noise:
                continue
            body = sum(1 for j in range(i + 1, min(n, i + 7)) if len(self.text[j]) > 60)
            if body >= 2:
                return i
        return -1


# СТРОГАЯ РАСКЛАДКА (08.09.2026): правка встаёт в том ТОЛЬКО по подтверждённому
# месту — найденное «было», цитата замечания или явный заголовок пункта/таблицы
# из «где править». Тематическое угадывание раздела выключено.
STRICT_PLACEMENT = True
# ВСТАВКА ПОД ЗАГОЛОВОК ВЫКЛЮЧЕНА (тестировщик №5, 18.09): все 5 из 5 таких вставок
# дали дубль или противоречие со старым текстом пункта. Добавления идут в ручной
# раздел и выноской в PDF у заголовка пункта; включить можно в настройках
# (corrections.insert_under_heading) — на свой риск.
INSERT_UNDER_HEADING = False
# ЗАМЕНА — только при почти дословном совпадении «было» (раньше 0.55: замена била
# «не в то окно» — 6.1 №16, 6.2 №75)
REPLACE_MIN_SCORE = 0.80


class _PlanContext(threading.local):
    """Запись и предпросмотр из разных вкладок не должны делить имя проекта и набор томов."""

    def get(self, key, default=None):
        return vars(self).get(key, default)

    def __setitem__(self, key, value):
        vars(self)[key] = value


_PLAN_PROJECT = _PlanContext()


# ─────────────── v0.58b, Т13: автозамена — только безопасная ───────────────
# Приёмка Т13 (прогон 17): из 10 автозамен чистых 0 — чужой пусковой комплекс в «стало» (№5 в томах 6.2/6.3),
# противоречащие замены одного тома (№1 и №7 в 6.1, №1 и №29 в 6.2), правка не по адресу замечания (№6), порча
# структуры (6.1 №5: заголовок 6.7 и дубль абзаца внутри «стало»), косметика вместо обоснования (№16), заглушки
# вместо значений тома. Принцип: автозамена — только когда она безопасна; сомнительное — вручную с понятной причиной
# (лучше ручная строка, чем порча тома).

_ROMAN_PK = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10"}
_ORD_PK = (("перв", "1"), ("втор", "2"), ("трет", "3"), ("четв", "4"), ("пят", "5"))
# пусковой комплекс в единственном числе («во 2 пусковых комплексах» — количество, а не номер)
_PK_WORD_SG = r"[Пп]усков(?:ой|ого|ом|ому)\s+комплекс(?:а|у|ом|е)?(?![А-Яа-яЁё])"
_PK_NUM = r"(\d{1,2}|[IVX]{1,4})"
_PK_NUM_END = r"(?![\dA-Za-zА-Яа-яЁё]|\s*\+|[.,]\d)"     # не пикет «ПК 73+00», не «2,3 км»
# Т13, п.1: явное указание пускового комплекса — «I пусковой комплекс», «2-й пусковой комплекс», «второго пускового
# комплекса», «пусковой комплекс № 2», «ПК 1» (не пикет «ПК 0+00»)
_PK_LABEL_RXS = (
    re.compile(r"(?<![A-Za-zА-Яа-яЁё\d.,+])" + _PK_NUM + r"(?:[\s\-‑–]*(?:го|й|ой|ого))?\s+" + _PK_WORD_SG),
    re.compile(r"(?<![А-Яа-яЁё])((?i:перв|втор|трет|четв[её]рт|пят))[а-яё]*\s+" + _PK_WORD_SG),
    re.compile(_PK_WORD_SG + r"\s*(?:№|N)?\s*" + _PK_NUM + _PK_NUM_END),
    re.compile(r"(?<![А-Яа-яЁёA-Za-z])ПК[\s\-‑]*(?:№|N)?\s*" + _PK_NUM + _PK_NUM_END),
)
# пикет «ПК 73+00», «ПК170+47,06» (сотни метров + метры); «км 35+200» — километраж всего объекта, не ПК
_PICKET_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])ПК\s*(\d{1,4})\s*\+\s*(\d{1,3}(?:[,.]\d{1,2})?)(?!\d)")
# «II пусковой комплекс - ПК73+00 – ПК 136+50» — пикетаж ПК, как его называет сам том
_PK_RANGE_RX = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё])([IVX]{1,4}|\d{1,2})(?:[\s\-‑–]*(?:го|й|ой|ого))?\s+" + _PK_WORD_SG +
    r"[\s(:\-‑–—œ]*ПК\s*(\d{1,4})\s*\+\s*(\d{1,3}(?:[,.]\d{1,2})?)\s*[\-‑–—œ]+\s*ПК\s*(\d{1,4})\s*\+\s*(\d{1,3}(?:[,.]\d{1,2})?)")


def _pk_norm(g: str) -> str:
    g = (g or "").strip()
    if g.upper() in _ROMAN_PK and g == g.upper():
        return _ROMAN_PK[g.upper()]
    low = g.lower().replace("ё", "е")
    for stem, n in _ORD_PK:
        if low.startswith(stem):
            return n
    return str(int(g)) if g.isdigit() else ""


def _pk_labels(text: str) -> dict[str, str]:
    """Т13, п.1: пусковые комплексы, явно названные в тексте → {номер ПК: как написано}."""
    out: dict[str, str] = {}
    t = decode_garbled(text or "")
    for rx in _PK_LABEL_RXS:
        for m in rx.finditer(t):
            n = _pk_norm(m.group(1))
            if n and n not in out:
                out[n] = re.sub(r"\s+", " ", m.group(0)).strip()
    return out


def _picket_value(m: "re.Match") -> float:
    return int(m.group(1)) * 100 + float(m.group(2).replace(",", "."))


def _pickets(text: str) -> list[tuple[float, str]]:
    """Пикеты текста: [(метры от начала трассы, как написано)]."""
    return [(_picket_value(m), re.sub(r"\s+", " ", m.group(0))) for m in _PICKET_RX.finditer(decode_garbled(text or ""))]


def _ix_dtext(ix: "_Index") -> list[str]:
    """Декодированные строки тома (кэш на индексе)."""
    d = getattr(ix, "_dtext", None)
    if d is None:
        d = [decode_garbled(t) for t in ix.text]
        ix._dtext = d
    return d


def _ix_joined(ix: "_Index") -> tuple[str, list[int]]:
    """Весь текст тома одной строкой (строки через «\\n») и начала строк — для поиска значений по тому."""
    j = getattr(ix, "_joined", None)
    if j is None:
        lines = _ix_dtext(ix)
        starts, pos = [], 0
        for t in lines:
            starts.append(pos)
            pos += len(t) + 1
        j = ("\n".join(lines), starts)
        ix._joined = j
    return j


def pk_ranges(ix: "_Index") -> dict[str, tuple[float, float]]:
    """Т13, п.1: пикетаж пусковых комплексов по тексту самого тома («I пусковой комплекс – ПК 0+00 – ПК 73+00; II …»)
    → {номер ПК: (начало, конец) в метрах}. Разные редакции границы в томе (ПК 132+20 и ПК 136+50) — объединяются:
    чужим считается только пикет вне всех вариантов своего ПК."""
    r = getattr(ix, "_pk_ranges", None)
    if r is None:
        r = {}
        full = _ix_joined(ix)[0].replace("\n", " ")
        for m in _PK_RANGE_RX.finditer(full):
            n = _pk_norm(m.group(1))
            if not n:
                continue
            a = int(m.group(2)) * 100 + float(m.group(3).replace(",", "."))
            b = int(m.group(4)) * 100 + float(m.group(5).replace(",", "."))
            lo, hi = min(a, b), max(a, b)
            if n in r:
                lo, hi = min(lo, r[n][0]), max(hi, r[n][1])
            r[n] = (lo, hi)
        ix._pk_ranges = r
    return r


def _own_pk(vol_token: str) -> str:
    """Номер ПК тома — по его ТИТУЛУ (v0.62, A-10: volumes.pk_of, схема пусковых комплексов проекта корректировки;
    последняя цифра номера тома ПК не считается); ПК в титуле не назван — «»: проверки чужого ПК не применяются."""
    try:
        from ..pipeline.volumes import pk_of, current_project
        return pk_of((vol_token or "").strip(), current_project() or _PLAN_PROJECT.get("name") or None) or ""
    except Exception as e:  # noqa: BLE001
        print(f"[m5] ПК тома {vol_token}: {e}", flush=True)
        return ""


def _foreign_pk_reason(ix: "_Index | None", found: str, shall: str, own: str) -> str:
    """Т13, п.1 (критично, №5 в томах 6.2/6.3: в том II/III ПК вписано «I пусковой комплекс — ПК 0+00 — ПК 73+00»):
    «стало» называет ДРУГОЙ пусковой комплекс (явно или пикетажем вне своего ПК), которого нет в заменяемом тексте
    тома (found) — в том не вносится. Пикетаж ПК — из текста тома (pk_ranges). → причина или «»."""
    if not own or not shall:
        return ""
    had = _pk_labels(found)
    bad = [(n, txt) for n, txt in _pk_labels(shall).items() if n != own and n not in had]
    rng = pk_ranges(ix) if ix is not None else {}
    own_rng = rng.get(own)
    if own_rng:
        had_p = {round(v, 2) for v, _ in _pickets(found)}
        for v, txt in _pickets(shall):
            if round(v, 2) in had_p or own_rng[0] - 0.5 <= v <= own_rng[1] + 0.5:
                continue
            other = next((n for n, (lo, hi) in sorted(rng.items()) if n != own and lo - 0.5 <= v <= hi + 0.5), "")
            bad.append((other or "?", txt))
    if not bad:
        return ""
    pks = sorted({n for n, _ in bad if n != "?"}, key=lambda x: int(x) if x.isdigit() else 99)
    what = "; ".join(dict.fromkeys(f"«{t[:50]}»" for _, t in bad))
    who = ("ПК " + ", ".join(pks)) if pks else "другого пускового комплекса"
    return (f"в «стало» данные {who} ({what[:160]}), а том — ПК {own}: в том не вносится — составьте правку для "
            f"своего ПК и внесите вручную")


_PK_IND_FAM = {"km": "length_route", "chel": "workers", "mes": "duration"}


def _pk_dependent(shall: str) -> list[str]:
    """Т13, п.1: что в «стало» зависит от пускового комплекса — явные ПК, пикетаж, показатели ПК (протяжённость
    трассы/участка, численность работающих, срок строительства — по смыслу у числа, volumes._pk_meaning)."""
    t = decode_garbled(shall or "")
    out = [f"«{x}»" for x in _pk_labels(t).values()]
    out += [f"«{x}»" for _v, x in _pickets(t)]
    try:
        from ..pipeline.volumes import _NUM_TOK_RX, _UNIT_AFTER_RX, _pk_meaning
        for m in _NUM_TOK_RX.finditer(t):
            um = _UNIT_AFTER_RX.match(t[m.end(): m.end() + 14])
            key = _PK_IND_FAM.get(um.lastgroup or "") if um else None
            if key and _pk_meaning(t, m.start(), m.end() + len(um.group(0)), key):
                out.append(f"«{(m.group(0) + um.group(0)).strip()}»")
    except Exception:  # noqa: BLE001 — без модуля томов: только явные ПК и пикеты
        pass
    return list(dict.fromkeys(out))


# Т13, п.5: заглушка на месте значения — «<номер сертификата>», «____», «[Название…]»; «____ (уточнить)» ставит сам
# сторож новизны вместо выдуманного реквизита (его в «было» нет) — это не заглушка вместо значения тома
_PH_TOKEN = (r"<[^<>\n]{1,80}>|(?<!_)_{3,}(?!_)(?!\s*\(уточнить\))|"
             r"\[(?!\s*⚠)[^\[\]\n]{0,60}?(?:назван|наименован|номер|дат[аы]|указ|значени|реквизит|ФИО|адрес|"
             r"организац|объ[её]м|количеств|величин|год)[^\[\]\n]{0,60}\]|\[[^\[\]\n⚠]{1,60}(?:…|\.\.\.)\s*\]")
_PH_RX = re.compile(_PH_TOKEN, re.I)
_PH_WORD = r"[0-9A-Za-zА-Яа-яЁё]+(?:(?:[.,/\-‑]|\s?\+\s?)(?=[0-9A-Za-zА-Яа-яЁё])[0-9A-Za-zА-Яа-яЁё]+)*"   # «73+00» — одно
_PH_SPLIT_RX = re.compile(r"(" + _PH_TOKEN + r")|([«»\"№]|" + _PH_WORD + r")", re.I)
_PH_VALUE_RX = re.compile(r"\d|[A-Z]{2,}|«|\.(?:docx?|pdf|xlsx?|dwg|txt)\b", re.I)


def _ph_tokens(t: str) -> list[str]:
    t = decode_garbled(t or "")
    t = re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", t)            # перенос строки тома «об-\nласти»
    return [m.group(0) for m in _PH_SPLIT_RX.finditer(t)]


def _seq_at(hay: list[str], seq: list[str]) -> list[int]:
    n = len(seq)
    return [p for p in range(0, len(hay) - n + 1) if hay[p:p + n] == seq] if n else []


def _wipe_label(label: str, field) -> str:
    """v0.59c, Т14в: подпись затирания из поля ответа shall_placeholder_wipes, если оно уточняет то же значение
    («4.70» → «4.6 (на месте правки, стр. 29; в «было» ИИ — «4.70» со стр. 35)»); иначе — как есть."""
    lab = str(label or "").strip()
    if not lab or not isinstance(field, list):
        return label
    # подпись плана — «было» → «заглушка» (««4.70» → «<версия программы>»»); поле ответа — значение («4.70») или
    # уточнённая подпись; сверяем по значению «было»
    m = re.match(r"^«(.+?)» → («.*»)$", lab)
    val, tail = (m.group(1), " → " + m.group(2)) if m else (lab, "")
    for f in field:
        if not isinstance(f, str):
            continue
        body = re.sub(r"^тома?\s+[\d.,\s]+:\s*", "", f.strip())
        if body == val:
            return label
        if body.startswith(val + " (") or f"«{val}»" in body:
            return body + tail
    return label


def placeholder_wipes(was: str, shall: str) -> list[str]:
    """Т13, п.5 (№11, 17, 23, 38, 39, 55, 62): «стало» с заглушкой там, где в «было» стоит конкретное значение,
    реквизит, имя файла или название («РОСС RU.CG04.H00023» → «<номер сертификата>», «от 28.02.2019 № 206» →
    «от <дата> № <номер>») → [«было» → «заглушка»]. Такая правка никогда не вносится автоматически (не только
    при расчётном замечании): значение тома затёрлось бы заглушкой. Место заглушки в «было» — по словам вокруг неё
    (до 3 слева и справа, между ними в «было» не больше 8 слов): переписанный целиком абзац не сопоставляется."""
    if not was or not shall or not _PH_RX.search(shall):
        return []
    a, b = _ph_tokens(was), _ph_tokens(shall)
    al = [x.lower().replace("ё", "е") for x in a]
    bl = [x.lower().replace("ё", "е") for x in b]
    is_ph = [bool(_PH_RX.fullmatch(x)) for x in b]
    out: list[str] = []
    jp = 0
    while jp < len(b):
        if not is_ph[jp]:
            jp += 1
            continue
        jq = jp
        while jq + 1 < len(b) and is_ph[jq + 1]:
            jq += 1                            # подряд стоящие заглушки — одно место
        new = " ".join(b[jp:jq + 1])
        left = [bl[jp - n:jp] for n in (3, 2, 1) if jp - n >= 0 and not any(is_ph[jp - n:jp])]
        right = [bl[jq + 1:jq + 1 + n] for n in (3, 2, 1) if jq + 1 + n <= len(b) and not any(is_ph[jq + 1:jq + 1 + n])]
        old = None
        gap = 8 * (jq - jp + 1)                # на каждую заглушку — до 8 слов «было» (строка таблицы-шаблона)
        for L in left:
            for pl in _seq_at(al, L):
                s0 = pl + len(L)
                if right:
                    for R in right:
                        pr = next((p for p in _seq_at(al, R) if s0 < p <= s0 + gap), None)
                        if pr is not None:
                            old = a[s0:pr]
                            break
                elif len(al) - s0 <= gap:
                    old = a[s0:]               # заглушка в конце «стало» — хвост «было»
                if old is not None:
                    break
            if old is not None:
                break
        if old is None and not left and right:
            for R in right:
                pr = next((p for p in _seq_at(al, R) if 0 < p <= gap), None)
                if pr is not None:
                    old = a[:pr]               # заглушка в начале «стало»
                    break
        if old:
            o = " ".join(old).replace("« ", "«").replace(" »", "»")
            if _PH_VALUE_RX.search(o):
                lab = f"«{o[:60]}» → «{new[:60]}»"
                if lab not in out:
                    out.append(lab)
        jp = jq + 1
    return out


def _shall_heading(shall: str, kept_heading: str = "") -> str:
    """Т13, п.4 (6.1 №5: «стало» = новый текст п. 6.6 + «6.7. Мероприятия…» + абзац п. 6.7 → под заголовком 6.7 —
    текст про рыбохозяйственные критерии и второй заголовок 6.7): строка-заголовок пункта ВНУТРИ «стало» (заголовок
    окна, сохраняемый строкой, в начале «стало» не считается — его снимает _strip_heading) → её текст или «»."""
    body = _strip_heading(shall, kept_heading) if kept_heading else shall
    for ln in (body or "").splitlines():
        t = decode_garbled(ln).strip()
        if t and len(t) <= 160 and _HEAD_LINE_RX.match(t):
            return t
    return ""


def _heading_reason(shall: str, kept_heading: str = "", insert: bool = False) -> str:
    """Причина ручной строки по _shall_heading («» — заголовка внутри «стало» нет)."""
    h = _shall_heading(shall, kept_heading)
    if not h:
        return ""
    if insert:
        return f"в «стало» заголовок пункта «{h[:70]}» — вставка дала бы второй заголовок: внести вручную"
    return (f"в «стало» заголовок пункта «{h[:70]}» — замена перешла бы границу пункта (второй заголовок, текст не в "
            f"своём пункте): внести вручную")


def _dup_elsewhere(ix: "_Index", i: int, k: int, kept: list[int], was: str, shall: str) -> str:
    """Т13, п.4: абзац «стало», которого нет в «было», дословно (≥ 0,85) стоит в томе в другом месте — после замены
    он был бы в томе дважды (6.1 №5: критерии ПП № 206 из п. 6.6 и «В целях предотвращения деградации…» — следующий
    абзац п. 6.7). → причина или «»."""
    wg = _grams(_norm(was))
    excl = set(range(i, i + k)) | set(kept or [])
    for p in re.split(r"\n+", shall or ""):
        pn = _norm(p)
        if len(pn) < 60:
            continue
        pg = _grams(pn)
        if wg and pg and len(pg & wg) / len(pg) >= 0.5:
            continue                           # это и есть «было» (с уточнением) — не повтор
        j, kk, s = ix.find(p, excl)
        if j >= 0 and s >= 0.85:
            sec = _section_of(ix, j)
            place = decode_garbled(" ".join(ix.text[j:j + kk]))[:70]
            return (f"в «стало» повторяется текст, который в томе уже есть ({sec + ': ' if sec else ''}«{place}…») — "
                    f"после замены он стоял бы в томе дважды: внести вручную")
    return _dup_sentence(ix, i, k, kept, was, shall) if i >= 0 else ""


# v0.58, Т13в, п.3: граница предложений «стало» (после «.!?» и заглавной/кавычки; «28.02.2019», «ст. 87» не режутся)
_SENT_SPLIT_RX = re.compile(r"(?<=[.!?])\s+(?=[«\"А-ЯЁA-Z])")
# v0.58, Т13в, п.3 (приёмка: порог «~0,85», а не 0,70): сходство по 5-граммам — предложение «стало» в абзаце тома
# ≥ 0,85 (6.1 №18: «В ходе строительных работ отходы образуются в результате: …» — дословно первая фраза п. 5.1, 1,0)
# ИЛИ фраза тома в предложении «стало» ≥ 0,85 при предложении в ней ≥ 0,70 (6.3 №1: «Категория земель … транспорта»
# в дописанном предложении — 0,86, предложение в ней — 0,73: своё начало «Земельные участки, отводимые для…»). Сходство
# ниже 0,85 с обеих сторон (0,77 / 0,73) — не повтор
DUP_SENT_HIGH = 0.85           # предложение в абзаце тома ИЛИ фраза тома в предложении
DUP_SENT_GRAMS = 0.70          # при фразе тома в предложении — предложение в ней не меньше
DUP_SENT_WORDS = 0.75          # доля значимых слов предложения в этом месте (± строка; 6.3 №1 — 0,79)
_SENT_END_LINE_RX = re.compile(r"[.!?]\s*$")      # строка кончает фразу («:» и «;» — фраза продолжается списком)


def _section_span(ix: "_Index", i: int) -> tuple[int, int] | None:
    """v0.58, Т13в, п.3: строки пункта тома, где стоит строка i: [строка заголовка, следующий заголовок с номером) —
    как у _section_of (до 600 строк вверх, до 400 вниз). Нет заголовка — None."""
    n = len(ix.text)
    lo = -1
    for j in range(min(i, n - 1), max(-1, i - 600), -1):
        if j in ix.toc or j in ix.noise:
            continue
        t = decode_garbled(ix.text[j]).strip()
        if t and len(t) <= 140 and "\t" not in t and _SECTION_HEAD_RX.match(t) and not ix._is_front_matter(j) \
                and sum(1 for q in range(j + 1, min(n, j + 7)) if len(ix.text[q]) > 60) >= 2:
            lo = j
            break
    if lo < 0:
        return None
    hi = min(n, i + 400)
    for j in range(max(i, lo) + 1, min(n, i + 400)):
        if j in ix.toc or j in ix.noise:
            continue
        t = decode_garbled(ix.text[j]).strip()
        if t and len(t) <= 140 and _SECTION_HEAD_RX.match(t) \
                and sum(1 for q in range(j + 1, min(n, j + 7)) if len(ix.text[q]) > 60) >= 2:
            hi = j
            break
    return lo, hi


def _par_unit(ix: "_Index", j: int, kk: int, lo: int, hi: int, excl: set[int]) -> tuple[int, int]:
    """v0.58, Т13в, п.3: абзац тома (строки PDF-конверсии), на который пришлось окно [j, j+kk) поиска предложения:
    с первой строки окна, не заголовка, назад до конца прошлой фразы (строка кончается «.», «:», «;»), вперёд до конца
    фразы (не дальше 12 строк, в пределах пункта, без строк самой правки), но не короче окна → (первая, последняя)."""
    a0 = next((q for q in range(j, j + kk) if q not in excl and not _HEAD_LINE_RX.match(decode_garbled(ix.text[q]))), j)
    while a0 - 1 > lo and a0 - 1 not in excl and j - a0 < 8 and \
            not _SENT_END_LINE_RX.search(decode_garbled(ix.text[a0 - 1])) and \
            not _HEAD_LINE_RX.match(decode_garbled(ix.text[a0 - 1])):
        a0 -= 1
    a1 = a0
    while a1 + 1 < hi and a1 - a0 < 12 and a1 + 1 not in excl and \
            not _SENT_END_LINE_RX.search(decode_garbled(ix.text[a1])) and \
            not _HEAD_LINE_RX.match(decode_garbled(ix.text[a1 + 1])):
        a1 += 1
    while a1 + 1 < min(hi, j + kk) and a1 + 1 not in excl:
        a1 += 1
    return a0, a1


def _sent_restated(ix: "_Index", sg: set[str], j: int, kk: int, lo: int, hi: int, excl: set[int]) -> bool:
    """v0.58, Т13в, п.3: предложение «стало» (его 5-граммы sg) повторяет абзац тома, найденный окном [j, j+kk):
    предложение почти целиком в абзаце (≥ DUP_SENT_HIGH, 0,85) или какая-то фраза абзаца почти целиком в предложении
    (≥ 0,85) при предложении в ней ≥ DUP_SENT_GRAMS (0,70). Фраза, а не весь абзац: в длинном абзаце пересказанное
    утверждение — одна фраза из нескольких. Короткие фразы (подпись, «в т.ч.») — не в счёт."""
    a0, a1 = _par_unit(ix, j, kk, lo, hi, excl)
    par = decode_garbled(" ".join(ix.text[a0:a1 + 1]))       # перенос «раз- решенного» снимает _norm
    ug = _grams(_norm(par))
    if ug and len(sg & ug) / len(sg) >= DUP_SENT_HIGH:
        return True
    for vs in _SENT_SPLIT_RX.split(par):
        vg = _grams(_norm(vs))
        if len(vg) < 40:
            continue
        if len(sg & vg) / len(vg) >= DUP_SENT_HIGH and len(sg & vg) / len(sg) >= DUP_SENT_GRAMS:
            return True
    return False


def _dup_sentence(ix: "_Index", i: int, k: int, kept: list[int], was: str, shall: str) -> str:
    """v0.58, Т13в, п.3 (6.3 №1: к «Трасса … не затрагивает земель…» дописано «Земельные участки … относятся к категории
    земель населённых пунктов, вид разрешённого использования — сооружения транспорта…», а это почти дословно абзац 1105
    того же п. 2.1.4 «Категория земель … земли населённых пунктов, вид разрешённого использования…»): ПРЕДЛОЖЕНИЕ
    «стало», которого нет в «было», почти дословно стоит в другом абзаце ТОГО ЖЕ пункта тома (_sent_restated: 5-граммы
    ≥ 0,85 в одну из сторон; значимые слова предложения ≥ 0,75; те же числа) — после замены пункт повторял бы его
    дважды. Проверка абзацами (_dup_elsewhere, ≥ 0,85) такое не видит:
    предложение дописано к «было», и абзац «стало» в целом — это «было». → причина или «»."""
    span = _section_span(ix, i)
    if not span:
        return ""
    lo, hi = span
    wg = _grams(_norm(was))
    excl = set(range(i, i + k)) | set(kept or [])
    for p in re.split(r"\n+", shall or ""):
        if p.count("|") >= 2:
            continue                           # строка таблицы: та же подпись с новыми числами — не повтор
        for snt in _SENT_SPLIT_RX.split(p):
            sn = _norm(snt)
            if len(sn) < 60:
                continue
            sg = _grams(sn)
            if wg and sg and len(sg & wg) / len(sg) >= 0.5:
                continue                       # предложение из «было» (с уточнением) — не повтор
            sw = {w[:5] for w in _sig_words(snt)}
            if len(sw) < 8:
                continue
            j, kk, s = ix.find(snt, excl, lo, hi)
            if j < 0 or s < DUP_SENT_GRAMS:
                continue
            if not _sent_restated(ix, sg, j, kk, lo, hi, excl):
                continue
            near = " ".join(ix.text[q] for q in range(max(lo, j - 1), min(hi, j + kk + 1)) if q not in excl)
            near = re.sub(r"([а-яё])[-‐‑]\s+([а-яё])", r"\1\2", decode_garbled(near))   # «раз- решенного» — одно слово
            tw = {w[:5] for w in _sig_words(near)}
            if len(sw & tw) / len(sw) < DUP_SENT_WORDS or not _num_set(snt) <= _num_set(near):
                continue                       # другие числа — уточнение значения (см. «старое значение»), не повтор
            sec = _section_of(ix, j) or "этом пункте"
            first = next((q for q in range(j, j + kk) if q not in excl and not _HEAD_LINE_RX.match(
                decode_garbled(ix.text[q]))), j)
            place = decode_garbled(" ".join(ix.text[first:j + kk]))[:80]
            return (f"такое предложение уже есть в {sec} («{place}…»): «стало» дописывает его почти дословно ещё раз "
                    f"(«{snt.strip()[:60]}…») — внести вручную")
    return ""


# Т13, п.3: число с единицей (смысл значения — по словам перед ним в той же фразе)
_VAL_RX = re.compile(
    r"(?<![\d.,/])(\d{1,3}(?:[   ]\d{3})+|\d+)(?:[.,](\d+))?\s*[\-–—]?\s*"
    r"(?:(?P<chel>человек\w*|чел\.?)|(?P<tyear>т/год)|(?P<tper>т/период)|(?P<t>тонн\w*|т\.?(?![А-Яа-яЁёA-Za-z/]))|"
    r"(?P<m3>м[³3](?![/А-Яа-яЁё])|куб\.?\s*м)|(?P<km>км(?![А-Яа-яЁё/]))|(?P<ha>га(?![А-Яа-яЁё]))|(?P<mes>мес\w*)|"
    r"(?P<sht>шт\.?)|(?P<pct>%)|(?P<gs>г/с)|(?P<mgm3>мг/м[³3])|(?P<db>дБА?))")
_CLAUSE_CUT = re.compile(r"[;\n]|\.\s+(?=[А-ЯЁA-Z])")


def _val_pairs(t: str) -> list[tuple[str, str, int, int]]:
    """[(число, семейство единицы, начало, конец)] — «66 человек», «0,89 т/период», «27 м3»."""
    out = []
    for m in _VAL_RX.finditer(t or ""):
        num = re.sub(r"[   ]", "", m.group(1)) + (("." + m.group(2)) if m.group(2) else "")
        if "." in num:
            num = num.rstrip("0").rstrip(".")
        out.append((num, m.lastgroup or "", m.start(), m.end()))
    return out


def _ctx_stems(t: str, start: int) -> set[str]:
    """Значимые слова (основы) перед числом в той же фразе (до 100 знаков) — «смысл» значения."""
    left = t[max(0, start - 100): start]
    cut = list(_CLAUSE_CUT.finditer(left))
    if cut:
        left = left[cut[-1].end():]
    return {w[:5] for w in _sig_words(left)}


def _old_value_elsewhere(ix: "_Index", windows: list[tuple[int, int]], was: str, shall: str) -> str:
    """Т13, п.3 (6.1 №6: в п. 1 и п. 5.1 осталось «66 человек»): «стало» меняет значение из «было» (число с той же
    единицей: «66 человек» → «82 человека»), а прежнее значение с той же единицей и смыслом стоит в томе ещё в других
    местах (не в окнах этой правки — «та же фраза» меняется во всех местах сама) — после замены в томе было бы два
    разных значения. → причина или «»."""
    w = re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", decode_garbled(was or ""))
    s = decode_garbled(shall or "")
    pw, ps = _val_pairs(w), _val_pairs(s)
    if not pw or not ps:
        return ""
    have_s = {(n, f) for n, f, _a, _b in ps}
    fam_s = {f for _n, f, _a, _b in ps}
    changed = []
    for n, f, a, b in pw:
        # v0.58, Т13в: в changed — четвёрки (число, семейство, как написано, смысл); распаковка по два падала на втором
        # изменённом значении (через _more_reasons — у ручных строк прогона 6, 6.2)
        if (n, f) in have_s or f not in fam_s or any(n == c[0] for c in changed):
            continue
        changed.append((n, f, w[a:b].strip(), _ctx_stems(w, a)))
    if not changed:
        return ""
    full, starts = _ix_joined(ix)
    import bisect
    in_win = set()
    for wi, wk in windows:
        in_win.update(range(wi, wi + wk))
    for n, f, shown, ctx in changed:
        secs: list[str] = []
        for m in _VAL_RX.finditer(full):
            if m.lastgroup != f:
                continue
            num = re.sub(r"[   ]", "", m.group(1)) + (("." + m.group(2)) if m.group(2) else "")
            if "." in num:
                num = num.rstrip("0").rstrip(".")
            if num != n:
                continue
            j = bisect.bisect_right(starts, m.start()) - 1
            if j in in_win or j in ix.toc or j in ix.noise:
                continue
            here = _ctx_stems(full, m.start())
            # смысл тот же: общих значимых слов перед числом не меньше двух и половины слов «было»
            need = min(len(ctx), max(2, (len(ctx) + 1) // 2))
            if need and len(ctx & here) < need:
                continue                       # то же число с другим смыслом («66 человек» населения)
            sec = _section_of(ix, j) or f"стр. тома «{_ix_dtext(ix)[j].strip()[:40]}»"
            if sec not in secs:
                secs.append(sec)
        if secs:
            return (f"старое значение «{shown}» есть ещё в {', '.join(secs[:4])} — исправьте во всех местах "
                    f"(автоматически заменено было бы только одно место)")
    return ""


# Т13, п.6: замечание требует обоснования, расчёта или дополнения (а не «уточнить формулировку»)
_SUBSTANCE_RX = re.compile(r"обоснов|(?<![а-яё])расч[её]т|рассчит|пересчит|пересч[её]т|добав|дополн|"
                           r"представить|привести|включить|отсутству|не\s+(?:приведен|представлен|учтен)\w*|учесть|"
                           r"разработ", re.I)


def _stem_tokens(t: str) -> list[str]:
    t = decode_garbled(t or "").lower().replace("ё", "е")
    t = re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", t)
    out = []
    for w in re.findall(r"[а-яa-z]+|\d+(?:[.,]\d+)?", t):
        out.append(w if (w[0].isdigit() or len(w) <= 3) else w[:max(3, len(w) - 3)])
    return out


def _cosmetic_only(was: str, shall: str, remark: str) -> str:
    """Т13, п.6 (6.1 №16: «ведомостей» → «проектных», а замечание — «Обосновать расчётные значения…»): «стало»
    отличается от «было» только 1–2 словами, без новых чисел и сведений, а замечание требует обоснования, расчёта
    или дополнения — правка на замечание не отвечает. → причина или «»."""
    import difflib
    m = _SUBSTANCE_RX.search(remark or "")
    if not m or not was or not shall:
        return ""
    a, b = _stem_tokens(was), _stem_tokens(shall)
    if len(a) < 5 or abs(len(a) - len(b)) > 3:
        return ""
    if _num_set(shall) - _num_set(was):
        return ""                              # новые числа — уже не косметика
    changed, pairs = 0, []
    # слова для показа — тем же разбиением, что и основы (_stem_tokens), чтобы индексы совпадали
    wa = re.findall(r"[а-яёa-z]+|\d+(?:[.,]\d+)?", re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", decode_garbled(was).lower()))
    wb = re.findall(r"[а-яёa-z]+|\d+(?:[.,]\d+)?", decode_garbled(shall).lower())
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        changed += max(i2 - i1, j2 - j1)
        if len(wa) == len(a) and len(wb) == len(b):
            pairs.append(f"«{' '.join(wa[i1:i2])}» → «{' '.join(wb[j1:j2])}»")
    if changed == 0 or changed > 2:
        return ""
    st = m.group(0).lower()
    need = ("обоснования" if st.startswith("обоснов") else
            "расчёта" if re.match(r"расч|рассчит|пересч", st) else "учёта" if st.startswith("учесть") else
            "разработки" if st.startswith("разработ") else "дополнения сведений")
    return (f"правка не отвечает на замечание по существу: «стало» отличается от «было» только словами "
            f"({'; '.join(pairs[:2]) or 'одно-два слова'}), без новых сведений, а замечание требует {need} — "
            f"дополнить правку и внести вручную")


def _new_topic_addition(ix: "_Index", i: int, k: int, was: str, shall: str) -> str:
    """Т13, п.4: «стало» заметно длиннее «было» (+400 знаков и в 1,5 раза), и добавленный текст — о другом, чем
    заменяемый абзац и его соседи (значимых слов общих < 25 %), — это добавление в пункт, а не замена: вручную."""
    import difflib
    a = re.findall(r"\S+", re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", decode_garbled(was or "")))
    b = re.findall(r"\S+", decode_garbled(shall or ""))
    al = [x.lower() for x in a]
    bl = [x.lower() for x in b]
    added: list[str] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, al, bl, autojunk=False).get_opcodes():
        if tag in ("insert", "replace"):
            added += b[j1:j2]
    add_txt = " ".join(added)
    if len(add_txt) < 400 or len(add_txt) < 1.5 * len(" ".join(a)):
        return ""
    aw = {w[:5] for w in _sig_words(add_txt)}
    if len(aw) < 8:
        return ""
    ctx = " ".join(_ix_dtext(ix)[max(0, i - 3): min(len(ix.text), i + k + 3)]) + " " + (was or "")
    cw = {w[:5] for w in _sig_words(ctx)}
    if len(aw & cw) / len(aw) >= 0.25:
        return ""
    return (f"«стало» намного длиннее «было» (+{len(add_txt)} знаков) и добавляет текст о другом, чем заменяемый абзац "
            f"(«{add_txt[:60]}…») — это добавление в пункт, а не замена: внести вручную в нужный пункт")


def _unconfirmed_refs(shall: str, was: str, basis: str) -> str:
    """Т13 (ПРОВЕРКА, вредная замена Т7 6.3 №52 на ответах прогона 5: «(согласно ст. 87 Земельного кодекса РФ)» шло
    заменой со статусом «⚠ заменено — проверить ссылки»): замена вносит в том норматив/статью/реквизит, которых нет ни в
    «было», ни в замечании, ни в источниках ответа, ни в базе проекта, — сомнительная, вручную (та же сверка, что
    в финал-проверке, _verify_new_refs). → причина или «»."""
    refs = _verify_new_refs({"shall": shall, "was": was, "basis": basis})
    return ("в «стало» ссылки, которых нет ни в «было», ни в замечании, ни в источниках и базе проекта: "
            + "; ".join(refs[:4]) + " — проверить и внести вручную") if refs else ""


def _loc_reason(a: dict, loc: str) -> str:
    """Т13, п.3: место правки в ответе не совпадает с адресом замечания (location_item_mismatch — другой пункт того же
    тома, location_mismatch — другой том) → причина ручной строки («» — совпадает)."""
    if not (a.get("location_item_mismatch") or a.get("location_mismatch")):
        from .book_tables import table_difference
        if difference := table_difference(a, loc):
            return f"{difference} Сверьте адрес правки перед внесением в том вручную."
        return ""
    why = str(a.get("location_mismatch_reason") or "").strip()
    if not why:
        why = (f"место правки в ответе ({loc[:80] or 'не указано'}) не совпадает с адресом замечания"
               if a.get("location_item_mismatch") else "место в ответе не соответствует замечанию (другой том)")
    return f"{why} — в том автоматически не вносится: проверьте место по замечанию и внесите вручную"


def _struct_reason(a: dict, tok: str) -> str:
    """v0.62 (A-04): причина «адрес правки не сходится с томом» для тома tok (перепроверка: volumes.location_struct_check
    → поле ответа location_struct); поля нет — «». Сбой проверки — правка вручную с причиной (R-A-10: защита не
    снимается молча)."""
    try:
        from ..pipeline.volumes import location_struct_text
        return location_struct_text(a, tok)
    except Exception as e:  # noqa: BLE001
        print(f"[m5] №{a.get('number')}: адрес правки не сверен с томом {tok}: {e}", flush=True)
        return f"{ADDR_CHECK_FAILED}: {str(e)[:120]}"


def _fvol_reason(a: dict, shall: str, tok: str) -> str:
    """v0.62 (A-03): причина «в «стало» ссылка на другой том ООС» для правки в том tok (volumes.foreign_volume_in_shall
    по полю ответа foreign_volume_refs); поля нет или ссылки в «стало» нет — «»."""
    try:
        from ..pipeline.volumes import foreign_volume_in_shall, foreign_volume_reason
        vols = foreign_volume_in_shall(a, shall, tok)
        return foreign_volume_reason(a, vols, tok) if vols else ""
    except Exception as e:  # noqa: BLE001
        print(f"[m5] №{a.get('number')}: ссылки «стало» на другие тома не проверены ({tok}): {e}", flush=True)
        return f"{ADDR_CHECK_FAILED}: ссылки на другие тома не проверены ({str(e)[:120]}) — проверьте и внесите вручную"


ADDR_CHECK_FAILED = "проверка адреса не выполнена"     # v0.62 (R-A-10): сбой проверки адреса — правка вручную


def _pref_reason(a: dict, shall: str, tok: str) -> str:
    """v0.63 (A-13, п. 3): причина «в «стало» ссылка на страницу не подтверждена» для правки в том tok (перепроверка:
    volumes.page_refs_unconfirmed → поле ответа page_refs_unconfirmed); поля нет или ссылки в «стало» нет — «».
    Сбой проверки — правка вручную с причиной (как у адреса: защита не снимается молча)."""
    if not a.get("page_refs_unconfirmed"):
        return ""
    try:
        from ..pipeline.volumes import page_refs_in_shall, page_refs_text
        recs = page_refs_in_shall(a, shall, tok)
        return ("в «стало» " + page_refs_text(a, recs) + ": проверьте ссылку и внесите вручную") if recs else ""
    except Exception as e:  # noqa: BLE001
        print(f"[m5] №{a.get('number')}: ссылки «стало» на страницы не проверены ({tok}): {e}", flush=True)
        return f"{ADDR_CHECK_FAILED}: ссылки на страницы не проверены ({str(e)[:120]}) — проверьте и внесите вручную"


def _struct_to_hint(e: dict, demote: bool = False) -> None:
    """v0.62: дополнительные причины строки — A-04 «адрес правки не сходится с томом» (struct_why) и A-03 «в «стало»
    ссылка на другой том ООС» (fvol_why). demote=True (до отметок эксперта): замена/вставка с такой причиной не вносится
    сама — строка уходит вручную с этой причиной (по отметке «Проверено — внести» _force_rows вернёт её, причина — в
    предупреждении). demote=False (конец плана): у ручной строки причина дописывается — во всех документах."""
    for key, tail in (("struct_why", "проверьте адрес по тому и внесите вручную"), ("fvol_why", ""),
                      ("pref_why", "")):          # v0.63 (A-13): ссылка на страницу в «стало» не подтверждена
        sw = e.get(key) or ""
        if not sw:
            continue
        h0 = e.get("hint") or ""
        if e["mode"] == "manual":
            if not demote and sw not in h0:
                e["hint"] = (h0.rstrip("; ") + "; " if h0 else "") + sw
        elif demote and e["mode"] in ("replace", "insert") and not e.get("forced") and not e.get("place_accepted"):
            e["vol_section"] = e.get("vol_section") or e.get("section") or ""
            e["vol_place"] = e.get("vol_place") or (e.get("par_text") or "")[:100]
            e.update(mode="manual", idx=-1, k=0, hint=sw + (f" — в том автоматически не вносится: {tail}" if tail else ""))
            e.pop("extra", None)


# v0.59, п.1–3: «ПРОВЕРЕНО — ВНЕСТИ» (решение эксперта, поле ответа force_apply) и значения, которые программа подставила
# вместо заглушек ИИ (filled_values / filled_values_volume: [{placeholder, value, source, page, how}])
FILLED_REASON = "значения подставлены программой"
FORCED_VIA = "по решению эксперта («Проверено — внести»)"
# v0.59c, Т14в, п.2: вид отказа force-пути по служебному тексту / полю для заполнения (_META_RX) в «стало»
FORCE_META_KIND = "в «стало» служебный текст / поле для заполнения"
# круг 3 (решение по R63-05): вид отказа — запись ИИ, которую программа не подтвердила и заглушкой не заменяет
FORCE_UNCONF_KIND = "в «стало» реквизит без подтверждения"


def force_for(a: dict, tok: str = "") -> bool:
    """v0.59, п.2: эксперт отметил «Проверено — внести» для тома tok — force_apply {"6.1": true} или {"*": true}
    (ставит интерфейс через правку ответа). v0.59c, Т14в, п.5в: том без номера («» — том без «6.x» в имени) — не любая
    отметка: «*» (все тома) или отметки у ВСЕХ томов-адресатов верхнего «стало» — то же правило, что у
    volumes._force_fn (fill_placeholders / filled_unreviewed), иначе карточка считала подстановки проверенными, а план
    держал строку вручную «отметьте «Проверено — внести»» — тупик (ревизия R, apply: unnamed_volume_rule)."""
    fa = a.get("force_apply")
    if fa is True:
        return True
    if not isinstance(fa, dict) or not fa:
        return False
    if fa.get("*") or (tok and fa.get(str(tok))):
        return True
    if tok:
        return False
    try:
        from ..pipeline.volumes import _force_fn
        return bool(_force_fn(a)(""))
    except Exception:  # noqa: BLE001 — без общего правила безымянный том форсирует только «*»
        return False


def filled_reviewed(a: dict, tok: str = "") -> bool:
    """v0.59c, Т14в, п.4: подстановки программы в «стало», которое ПРАВИЛ ЭКСПЕРТ (expert_fields: «edit_shall» или
    «volume_edits.<том>.edit_shall» — поле, чьё «стало» идёт в этот том; _volume_answers кладёт его в «_filled_field»),
    считаются проверенными — как volumes.filled_unreviewed и подпись «(проверено экспертом)» в карточке. Такая правка
    идёт обычным путём v0.58 (со всеми его защитами), а не вручную с «проверьте и отметьте «Проверено — внести»»."""
    field = str(a.get("_filled_field") or "").strip()
    if not field:
        ve = (a.get("volume_edits") or {}).get(str(tok)) if tok else None
        own = str(ve.get("edit_shall") or "").strip() if isinstance(ve, dict) else ""
        field = f"volume_edits.{tok}.edit_shall" if own and own == str(a.get("edit_shall") or "").strip() else "edit_shall"
    try:
        from ..pipeline.volumes import reviewed_field
        return bool(reviewed_field(a, field))
    except Exception:  # noqa: BLE001 — то же правило без импорта
        return field in (a.get("expert_fields") or [])


def filled_for(a: dict, tok: str = "") -> list[dict]:
    """v0.59, п.3: значения, которые программа подставила вместо заглушек ИИ в «стало», идущее в ЭТОТ том. Раскладка по
    томам (_volume_answers) кладёт их в «_filled»: правка по тому — filled_values_volume[том], верхнее «стало» —
    filled_values; без неё — по тому строки, иначе верхние. Записи без значения отбрасываются."""
    if "_filled" in a:
        raw = a.get("_filled")
    else:
        fvv = a.get("filled_values_volume")
        raw = (fvv.get(str(tok)) if isinstance(fvv, dict) and tok else None) or a.get("filled_values")
    out: list[dict] = []
    for f in raw or []:
        if isinstance(f, dict) and str(f.get("value") or "").strip():
            out.append({k: f.get(k, "") for k in ("placeholder", "value", "source", "page", "how")})
    return out


def _filled_src(f: dict) -> str:
    """«источника ответа: ПОС, том 5.1.2, стр. 125» / ««было»: том 6.1, стр. 101» — откуда программа взяла подставленное
    значение. v0.59b, Т14а, п.3: формат ОДИН на все сдаточные — answers_table.fill_source_text (раньше здесь было «из том
    6.1, стр. 101», в «Ответах» — «из «было»: том 6.1, стр. 101»)."""
    try:
        from .answers_table import fill_source_text
        return fill_source_text(f)
    except Exception:  # noqa: BLE001 — запасной вариант того же вида
        how = "«было»" if "было" in str(f.get("how") or "") else "источника ответа"
        src = str(f.get("source") or "").strip()[:90]
        pg = str(f.get("page") or "").strip()
        return how + (f": {src}" if src else "") + (f", стр. {pg}" if pg else "")


def filled_note(filled) -> str:
    """«<номер>» → «206» (из ПОС, стр. 12); … — для причины ручной строки, статуса и перечня (без повторов)."""
    parts = []
    for f in filled or []:
        ph = str(f.get("placeholder") or "").strip()
        v = str(f.get("value") or "").strip()
        if v:
            parts.append((f"«{ph[:50]}» → " if ph else "") + f"«{v[:60]}» (из {_filled_src(f)})")
    return "; ".join(dict.fromkeys(parts))


def filled_mark(text: str, filled) -> str:
    """v0.59, п.3: «[◈ подставлено из …, стр. N — проверить]» после значения, которое программа подставила вместо
    заглушки ИИ, — в «_РУЧНЫХ_ПРАВКАХ», выносках PDF, перечне и ТАБЛИЦЕ изменений (в тело тома — без пометки). Значение
    ищется по границам слов (первое вхождение); стоящие за ним пометки «[⚠ …]» остаются перед ◈. Уже помеченное
    значение повторно не помечается."""
    if not text or not filled:
        return text
    out = text
    for f in filled:
        v = str(f.get("value") or "").strip()
        if not v:
            continue
        rx = re.compile(("(?<![0-9A-Za-zА-Яа-яЁё])" if v[0].isalnum() else "") + re.escape(v)
                        + ("(?![0-9A-Za-zА-Яа-яЁё])" if v[-1].isalnum() else ""))
        m = rx.search(out)
        if not m:
            continue
        end = m.end()
        tail = re.match(r"(?:\s*\[⚠[^\]\n]*\])*", out[end:])
        end += tail.end() if tail else 0
        if re.match(r"\s*\[◈", out[end:]):
            continue                         # уже помечено (то же значение у другой заглушки или повторный вызов)
        # v0.59b, Т14а, п.3: текст пометки — общий с «Ответами» (answers_table.fill_mark_text)
        out = out[:end] + f" [◈ подставлено из {_filled_src(f)} — проверить]" + out[end:]
    return out


FILLED_SKIP_HINT = ("менять нечего: после подстановки значений программой «стало» совпало с томом — правка ИИ пустая, "
                    "составьте изменение по замечанию")
# v0.59b, Т14а, п.1: заглушка в «стало», с которой правка по решению эксперта в том не вносится, — распознаватель тот
# же, что у «ПРАВКА НЕ ЗАВЕРШЕНА» (block1_answers._PLACEHOLDER_RX: «<…>», «____», «ХХ», «[Название …]»), плюс
# «[… уточнить …]» и «(уточнить)» (сторож новизны ставит «____ (уточнить)» вместо неподтверждённого реквизита)
_PH_EXTRA_RX = re.compile(r"\[[^\[\]\n]{0,60}уточнить[^\[\]\n]{0,60}\]|\(\s*уточнить\s*\)", re.I)
_PH_TAIL_RX = re.compile(r"\s*\(\s*уточнить\s*\)")


def shall_placeholders(shall: str) -> list[str]:
    """v0.59b, Т14а, п.1: заглушки, оставшиеся в «стало» (после подстановок программы): «<5920 м>», «____ (уточнить)»,
    «[Название документа]» — без повторов, в порядке текста; [] — заглушек нет.
    Третья допроверка v0.63 (R4-06): время линейно. Раньше каждое «(уточнить)» сверялось со ВСЕМИ найденными заглушками,
    а хвост текста копировался на каждую заглушку: «стало» сбойного ответа, где сторож заменил заглушками тысячи мест
    (60 выдуманных организаций по кругу, 240 тыс. знаков), — 43 с из 48 с карточки на один показ (так же и в main)."""
    t = shall or ""
    if not t:
        return []
    try:
        from ..pipeline.block1_answers import _PLACEHOLDER_RX as rx
    except Exception:  # noqa: BLE001
        rx = re.compile(r"<[^<>\n]{2,80}>|_{3,}", re.I)
    spans: list[tuple[int, int]] = []
    for m in rx.finditer(t):
        s, e = m.span()
        tail = _PH_TAIL_RX.match(t, e)
        if tail:
            e = tail.end()
        spans.append((s, e))
    # заглушки первого прохода идут по возрастанию начала: «(уточнить)» внутри одной из них — если наибольший конец
    # среди начавшихся не позже лежит правее (то же условие, что прежний перебор всех заглушек)
    import bisect
    starts = [s for s, _e in spans]
    ends: list[int] = []
    for _s, e in spans:
        ends.append(e if not ends or e > ends[-1] else ends[-1])
    extra: list[tuple[int, int]] = []
    for m in _PH_EXTRA_RX.finditer(t):
        i = bisect.bisect_right(starts, m.start()) - 1
        if i < 0 or ends[i] <= m.start():
            extra.append(m.span())
    spans += extra
    out: list[str] = []
    for s, e in sorted(spans):
        tok = re.sub(r"\s+", " ", t[s:e]).strip()
        if tok and tok not in out:
            out.append(tok)
    return out


_SVC_NOTE_RX = re.compile(r"см\.\s*поле|edit_shall|edit_was|^\s*attachments\s*$", re.I | re.M)


_SWAP_NEW_RX = re.compile(r"→\s*от\s+(\d{1,2}\.\d{1,2}\.\d{4})\s*№\s*(\S+?)\s*$")


def swap_requisites(a: dict, shall: str) -> list[str]:
    """Аудит v0.62 (B, П4): новые реквизиты подмен (requisite_swaps: «от Д1 № N1 → от Д2 № N2») так, как они записаны
    в этом «стало» («от Д2 № N2» или «№ N2 от Д2») — их программа уже признала неподтверждёнными (volumes.
    requisite_swaps), но до сторожа плана и «Проверено — внести» они не доходили."""
    out: list[str] = []
    for sw in (a.get("requisite_swaps") or []) if isinstance(a, dict) else []:
        m = _SWAP_NEW_RX.search(str(sw))
        if not m:
            continue
        d, n = re.escape(m.group(1)), re.escape(m.group(2))
        rx = re.compile(rf"от\s+{d}\s*(?:г\.?\s*|года\s*)?(?:№|N)\s*{n}(?![\w])|(?:№|N)\s*{n}\s*,?\s*от\s+{d}", re.I)
        for mm in rx.finditer(shall or ""):
            if mm.group(0) not in out:
                out.append(mm.group(0))
    return out


def _ents_text(ents: list, n: int = 4) -> str:
    """Перечень сущностей для причины. Проверка v0.63 (R63-04): метки аудита B («<запись> (номер есть в источниках, но у
    другого органа: <орган>)») — целиком, до 220 знаков (на 60 знаках пометка обрывалась «…но у др)» и не называла то,
    ради чего стоит); прочие — до 60 знаков, как раньше."""
    ents = [str(x) for x in ents or []]
    return "; ".join(x[:(220 if b_label_split(x) else 60)] for x in ents[:n]) + \
        (f" и ещё {len(ents) - n}" if len(ents) > n else "")


# ─────────── v0.63, круг 3 (решение по R63-05): реквизит, которого нет в источниках, и решение эксперта ───────────
# Правило. Реквизит «стало», который программа не подтвердила (организация, «№ … от …», дата, шифр — их она заменяет на
# «____ (уточнить)»; письмо «у другого органа» и акт с чужим названием — их не заменяет), в том НЕ вносится — ни сам, ни
# по отметке «Проверено — внести», — пока его не подтвердит эксперт. Подтверждение — одно из двух:
#   1) эксперт вписал реквизит САМ: поле «стало» правил эксперт (expert_fields), текст ИИ этого поля сохранён при первой
#      правке (ai_shall), и записи нет НИ В ОДНОМ тексте ИИ этого ответа НИ В КАКОМ НАПИСАНИИ (круг 4, R3-01 и R3-02:
#      _req_in_ai — кавычки, пробелы, регистр, «№» / «N», вид даты, латинские буквы-двойники; _req_ai_texts — «стало»
#      всех полей, текст ответа, «исправление», «не хватает», «что приложить», задание расчётчику, «где», «было»);
#   2) эксперт нажал «реквизит верен» у этой записи в карточке (confirmed_requisites — ключи записей, req_keys).
# Реквизит из текста ИИ остаётся «от ИИ», что бы эксперт ни правил в других словах поля; отметка «внести» сама ничего не
# подтверждает (и поставленная до появления пометки — тоже); старый answers.json без новых полей — всё «от ИИ», отказ как
# в main. Круг 2 считал «текстом эксперта» всё поле после правки любого слова — выдумка ИИ проходила в том (main отказывал).
# Подтверждённый и вписанный экспертом реквизит заглушкой не заменяется и не стирается; правка с ним без отметки — вручную
# с причиной, с отметкой — вносится, реквизит назван в предупреждении во всех документах.
B_DEFUSED_ADVICE = ("сверьте реквизит с документом и нажмите «реквизит верен» в карточке ответа (после отметки «Проверено — "
                    "внести» правка встанет в том) — или исправьте «стало»")
B_DEFUSED_ADVICE_FORCE = ("отметка «внести» реквизит не подтверждает: сверьте его с документом и нажмите «реквизит верен» в "
                          "карточке ответа — или исправьте «стало»")
B_UNCONF_REASON = "в «стало» есть реквизит, который не сходится с источниками"
B_KEPT_REASON = "в «стало» реквизиты, которых нет в загруженных документах (вписаны экспертом)"
B_CONF_REASON = "в «стало» реквизиты, подтверждённые экспертом (в загруженных документах их нет)"
B_KEPT_ADVICE = "отметьте «Проверено — внести» (правка встанет в том с предупреждением) или внесите правку вручную"


def req_text(text) -> str:
    """«Стало» в том виде, в каком его видят план и запись (plan_corrections): по нему считаются ключи записей."""
    t = decode_garbled(str(text or "").strip()).replace("\\n", "\n").replace("\\t", " ")
    return clean_ctrl(_clean_shall(t))


def req_keys(text: str, ent: str) -> list[str]:
    """Ключи подтверждения записи ent в тексте — по одному на каждое разное вхождение. Ключ — сама запись словами
    (_tok_norm: номер и дата, название организации, шифр); у записи с номером («№ 15 от 10.03.2026», письмо «у другого
    органа») — ещё и орган, названный перед ней в тексте (той же фразы, до 170 знаков), у акта с чужим названием — название
    документа из текста. Изменился номер, дата, орган или название — ключ другой, прежнее подтверждение не действует.
    Записи в тексте нет — []."""
    ent = str(ent or "").strip()
    citation = normative_links.single(ent)
    if citation:
        # Подтверждение относится к редакции и указанному пункту вместе.
        return ["норматив:" + citation.key] if normative_links.contains(text, citation) else []
    article = normative_links.article_key(text, ent)
    if article is not None:
        return article
    bl = b_label_split(ent)
    rec, note = (bl[0], bl[1]) if bl else (ent, "")
    base = _tok_norm(rec).strip()
    if not base or not text:
        return []
    tq = quote_fold(text)                     # круг 5: «…», “…” и „…“ вокруг названия органа и акта — одно и то же
    keys: list[str] = []
    if "название акта не совпадает" in note:
        mnum = re.search(r"(?:№|N)\s*([0-9A-Za-zА-Яа-яЁё/\-‐‑–]+)\s*$", rec) or re.search(r"(?:№|N)\s*([0-9A-Za-zА-Яа-яЁё/\-‐‑–]+)", rec)
        num = _tok_norm(mnum.group(1)).strip() if mnum else ""
        for a_, b_, name, _title in _b63_title_mismatches(tq):
            if num and _tok_norm(tq[a_:b_]).strip().split()[-len(num.split()):] == num.split():
                keys.append(base + "|название:" + ",".join(sorted(_b63_stems(name))))
    elif "№" in rec or note.startswith("номер есть в источниках"):
        # запись с номером: текст и запись — без различия пробелов и дефисов (как _entity_in), по границам слов
        organ = note.startswith("номер есть в источниках")
        tw = re.sub(r"\s+", " ", _cmp_chars(tq))
        rx = _bounded_rx(re.sub(r"\s+", " ", _cmp_chars(quote_fold(rec))).strip())
        if organ and " от " not in rec:
            rx = re.compile(rx.pattern + r"(?!,?\s*от\s*\d)")      # номер без даты — не тот же номер в записи с датой
        for m in rx.finditer(tw):
            prim, sec, fam = _b63_org_stems(tw[max(0, m.start() - 170): m.start()])
            st = ",".join(sorted(prim | sec | fam))
            keys.append(base + ("|орган:" + st if st or organ else ""))
        if not keys and not organ and _entity_in(ent, text):
            keys.append(base)                 # запись внутри более длинного обозначения — без органа
    elif _entity_in(ent, text):
        keys.append(base)
    return list(dict.fromkeys(keys))


def req_confirmed(a: dict, text: str, ent: str) -> bool:
    """Эксперт подтвердил запись («реквизит верен»): все её вхождения в тексте — среди confirmed_requisites ответа."""
    conf = a.get("confirmed_requisites") if isinstance(a, dict) else None
    if not conf:
        return False
    ks = req_keys(text, ent)
    conf = {str(x) for x in conf}
    return bool(ks) and all(k in conf for k in ks)


def _shall_field(a: dict, tok: str = "") -> str:
    """Имя поля «стало», которое идёт в том tok (как filled_reviewed): «edit_shall» или «volume_edits.<том>.edit_shall»."""
    field = str(a.get("_filled_field") or "").strip()
    if not field:
        ve = (a.get("volume_edits") or {}).get(str(tok)) if tok else None
        own = str(ve.get("edit_shall") or "").strip() if isinstance(ve, dict) else ""
        field = f"volume_edits.{tok}.edit_shall" if own and own == str(a.get("edit_shall") or "").strip() else "edit_shall"
    return field


def req_by_expert(a: dict, field: str, ent: str) -> bool:
    """Запись вписал САМ эксперт: поле правил эксперт, текст ИИ этого поля сохранён (ai_shall — пишет edit_answer при
    первой правке поля), и записи НЕТ НИ В ОДНОМ тексте ИИ этого ответа ни в каком написании (_req_in_ai, _req_ai_texts).
    Текста ИИ поля нет (ответ правлен до этой версии) — отличить нельзя: «от ИИ»."""
    ai = a.get("ai_shall") if isinstance(a, dict) else None
    if not isinstance(ai, dict) or field not in ai:
        return False
    try:
        from ..pipeline.volumes import _expert_field
        if not _expert_field(a, field):
            return False
    except Exception:  # noqa: BLE001 — то же правило без импорта
        if field not in (a.get("expert_fields") or []):
            return False
    # Круг 4 (вторая допроверка, R3-01 и R3-02; решение координатора): запись «от ИИ», если она — В ЛЮБОМ НАПИСАНИИ — есть в
    # ЛЮБОМ тексте ИИ этого ответа; «вписана экспертом» — только то, чего ИИ в этом ответе не писал нигде. Раньше запись
    # сверялась дословной подстрокой и только с текстом ИИ того же поля: лапки вместо ёлочек, «№77-О» слитно, прописные
    # буквы или перенос реквизита из текста ответа ИИ в «стало» делали выдумку ИИ «вписанной экспертом»
    texts = _req_ai_texts(a, field)
    citation = normative_links.single(ent)
    if citation and any(normative_links.contains(t, citation, code_only=True) for t in texts if isinstance(t, str)):
        # Правка соседних слов или перестановка пункта и обозначения не
        # превращает предложенную ИИ ссылку в собственную запись эксперта.
        return False
    return not _req_in_ai(str(ent), texts)


# латинские буквы-двойники кириллицы: «77-O» (латинская O) и «77-О», «ЭкоTранс» и «ЭкоТранс» — одна запись
_REQ_FOLD = str.maketrans("ABCEHKMOPTXYaceopxyk", "АВСЕНКМОРТХУасеорхук")
_REQ_QUOTED_RX = re.compile(r"[«\"“„][ \t]*([^«»\"“”„\n]{2,300}?)[ \t]*[»\"”“]")
# знак номера: «№», «№№», латинские «N», «No», «N.» перед обозначением с цифрой («N 77-О», «No пр-05-6132»)
_REQ_DOCNUM_RX = re.compile(
    r"(?:№|(?<![0-9A-Za-zА-Яа-яЁё])N[oо°º]?\.?(?=[ \t]{0,3}[0-9A-Za-zА-Яа-яЁё/.\-]{0,40}\d))[ \t\n]{0,3}"
    r"([0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё/.\-]{0,60})")
_REQ_DATE_NUM_RX = re.compile(r"(?<!\d)\d{1,2}[ \t]?\.[ \t]?\d{1,2}[ \t]?\.[ \t]?(?:\d{4}|\d{2})(?!\d)")
_REQ_DATE_WORD_RX = re.compile(r"(?<!\d)\d{1,2}[ \t\n]+[а-яё]{3,9}[ \t\n]+\d{4}(?!\d)", re.I)
# поля ответа с текстом ИИ (кроме «стало»): эксперт правит часть из них (edit_answer), остальные всегда текст ИИ
_REQ_AI_FIELDS = ("answer", "correction", "missing_data", "calc_task", "edit_location", "edit_was", "edit_was_unverified",
                  "edit_shall_ai")
# третья допроверка (R4-05): и «было» ИИ без подтверждения по тому (edit_was_unverified в правке по тому) — текст ИИ
_REQ_AI_VE_FIELDS = ("edit_shall", "edit_shall_ai", "edit_was", "edit_was_unverified", "edit_location")
# организация без кавычек после формы собственности: отличительная часть — название без формы (как у названия в кавычках)
_REQ_UNQ_ORG_RX = re.compile(r"^(?:ООО|ОАО|ЗАО|ПАО|НАО|АО|ИП|ФГБУ|ФГАУ|ФГБНУ|ФБУЗ|ФБУ|ФГУП|ГУП|МУП|ГБУ|ГКУ)\s+(?:[ТУС]К\s+)?(?=[А-ЯЁA-Z])"
                             r"([^«»\"“”„‟\n]{2,80})$")
_REQ_VIEW_BIG = 2000
_REQ_VIEW_MEMO: dict = {}


def _req_words(s: str) -> str:
    """Слова для сверки НАПИСАНИЙ одной записи: как _tok_norm (строчные, «ё» → «е», кавычки, дефисы, пробелы и прочие знаки
    — пробел; слова по границам) и без различия латинских букв-двойников кириллицы."""
    return _tok_norm(_cmp_chars(str(s or "")).translate(_REQ_FOLD))


def _req_docnum(s: str) -> str:
    """Номер документа словами: «№77-О», «N 77-О», «№ 77‑О.», «77-O» латиницей → «77 о»."""
    return _req_words(str(s or "").rstrip(".-/")).strip()


def _req_dates(rec: str) -> list[str]:
    """Написания дат записи словами пула (_b_date_forms): «01.02.2025», «1.02.25», «1 февраля 2025» — одна дата."""
    out: list[str] = []
    for m in list(_REQ_DATE_NUM_RX.finditer(rec)) + list(_REQ_DATE_WORD_RX.finditer(rec)):
        p = _b_date_parts(re.sub(r"\s+", " ", m.group(0)).replace(" .", ".").replace(". ", "."))
        if p:
            out += [f for f in _b_date_forms(p) if f not in out]
    return out


def _req_cores(ent: str) -> "list[tuple[str, str]]":
    """Отличительные части записи — то, что делает её той же записью при другом написании: [(вид, слова)]. «name» —
    название в кавычках (без формы собственности), «num» — номер документа, «date» — написания даты через «|», «rec» —
    запись целиком (шифр, обозначение без кавычек и номера)."""
    bl = b_label_split(str(ent or ""))
    rec = quote_fold(_cmp_chars(bl[0] if bl else str(ent or "")))      # круг 5: ‘…’, ‚…‘, ‟…” — тоже название в кавычках
    out: list[tuple[str, str]] = []
    for m in _REQ_QUOTED_RX.finditer(rec):
        w = _req_words(m.group(1)).strip()
        if w and ("name", w) not in out:
            out.append(("name", w))
    if not out:
        # третья допроверка (R4-05): «АО ЭкоТранс-Сервис» без кавычек — то же название, что «ООО «ЭкоТранс-Сервис»» в
        # тексте ИИ (эксперт снял кавычки и сменил форму): раньше запись сверялась целиком с формой («ао экотранс
        # сервис») и становилась «вписанной экспертом», тогда как «АО «ЭкоТранс-Сервис»» в кавычках — «от ИИ»
        mu = _REQ_UNQ_ORG_RX.match(rec.strip())
        w = _req_words(mu.group(1)).strip() if mu else ""
        if w:
            out.append(("name", w))
    mn = _REQ_DOCNUM_RX.search(rec)
    if mn and _req_docnum(mn.group(1)):
        out.append(("num", _req_docnum(mn.group(1))))
    dates = _req_dates(rec)
    if dates:
        out.append(("date", "|".join(dates)))
    if not any(k in ("name", "num") for k, _v in out) and not dates:
        w = _req_words(rec).strip()
        if w:
            out.append(("rec", w))
    return out


def _req_ai_texts(a: dict, field: str = "") -> list:
    """ВСЕ тексты ИИ ответа, кроме нынешнего текста проверяемого поля field: сохранённые при первой правке эксперта
    (ai_shall — поля «стало», ai_text — остальные поля; пишет edit_answer) и нынешние тексты полей, которые эксперт не
    правил (ответ, «исправление», «не хватает», «что приложить», задание расчётчику, «где», «было», верхнее «стало» и
    правки по томам, «стало» ИИ до подстановок программы). Поле, которое эксперт правил, а текста ИИ этого поля нет
    (правка до этой версии), — отличить его слова от слов ИИ нельзя: нынешний текст поля считается текстом ИИ.
    Замечание эксперта-заказчика, фрагменты источников и другие ответы — не тексты ИИ этого ответа."""
    out: list = []
    if not isinstance(a, dict):
        return out

    def add(v, name="") -> None:
        # Задание может быть вложенным объектом или строкой с экранированными
        # символами. При переносе реквизита в «стало» учитывать и то, что видел
        # специалист, и исходную запись, включая неизвестные поля.
        if name == "calc_task" and v:
            raw = str(v)
            shown = calc_display(raw)
            if shown != raw:
                out.append(shown)
            if not isinstance(v, str):
                out.append(raw)
                return
        if isinstance(v, str):
            if v.strip():
                out.append(v)
        elif isinstance(v, (list, tuple)):
            for x in v:
                if isinstance(x, str) and x.strip():
                    out.append(x)
    base: set = set()
    # Старые реквизиты нельзя признавать введёнными специалистом только
    # потому, что он выбрал вариант из архива ответов.
    for event in a.get("archive_returns") or []:
        if isinstance(event, dict):
            add(event.get("imported"))
    for event in a.get("calc_history") or []:
        if isinstance(event, dict) and not event.get("manual"):
            add(event.get("text"), "calc_task")
    for key in ("ai_shall", "ai_text"):
        d = a.get(key) if isinstance(a.get(key), dict) else {}
        for k, v in d.items():
            base.add(str(k))
            add(v, k)
    exp = {str(x) for x in a.get("expert_fields")} if isinstance(a.get("expert_fields"), (list, tuple)) else set()

    ve = a.get("volume_edits") if isinstance(a.get("volume_edits"), dict) else {}
    # верхнее «стало»: у ответа, подготовленного для тома (_volume_answers), в edit_shall лежит правка по тому, а верхнее
    # поле сохранено в _top_shall
    # поле сохранено в _top_shall. (Копию текста проверяемого поля в другом поле пропускать нельзя: эксперт мог дословно
    # вставить в «стало» текст «исправления» ИИ или верхнее «стало» ИИ — это и есть перенос выдумки. Ответ для тома,
    # собранный без _top_shall, даёт «от ИИ» у всех записей — ошибка в строгую сторону.)
    top = a.get("_top_shall") if isinstance(a.get("_top_shall"), str) else a.get("edit_shall")

    def cur(name: str, v) -> None:
        if name == field or (name in exp and name in base):
            return                             # проверяемое поле; поле эксперта с сохранённым текстом ИИ — уже учтён он
        add(v, name)
    for f in _REQ_AI_FIELDS:
        cur(f, a.get(f))
    cur("attachments", a.get("attachments"))
    cur("edit_shall", top)
    for tok, ed in ve.items():
        if isinstance(ed, dict):
            for k in _REQ_AI_VE_FIELDS:
                cur(f"volume_edits.{tok}.{k}", ed.get(k))
    return out


def _req_ai_view(raw: str) -> "tuple[str, str, frozenset]":
    """Текст ИИ для сверки записей: (текст как у плана, слова, номера документов после «№»). Длинный текст готовится один
    раз (память по самому объекту строки): записей на текст — десятки и сотни, время не должно расти как «записи × длина»."""
    big = len(raw) >= _REQ_VIEW_BIG
    hit = _REQ_VIEW_MEMO.get(id(raw)) if big else None
    if hit is not None and hit[0] is raw:
        return hit[1]
    t = req_text(raw)
    tc = _cmp_chars(t)
    view = (t, _req_words(tc), frozenset(_req_docnum(m.group(1)) for m in _REQ_DOCNUM_RX.finditer(tc)))
    if big:
        if len(_REQ_VIEW_MEMO) >= 64:
            _REQ_VIEW_MEMO.clear()
        _REQ_VIEW_MEMO[id(raw)] = (raw, view)
    return view


def _req_in_ai(ent: str, ai_texts: list) -> bool:
    """Запись стояла в тексте ИИ — дословно либо отличительной частью в любом написании (по границам слов): название в
    кавычках; номер документа после «№» / «N», а приметный номер (с буквой, составной, от пяти знаков) — и без знака; тот
    же номер с той же датой одной записью; дата без номера; шифр. Номер ИИ с новой датой — запись ИИ. Число «15» в тексте
    ИИ номером «№ 15» не считается. Сомнение — «да» (строже: записи понадобится «реквизит верен»)."""
    cores = _req_cores(ent)
    names = [v for k, v in cores if k == "name"]
    num = next((v for k, v in cores if k == "num"), "")
    forms = next((v.split("|") for k, v in cores if k == "date"), [])
    rec = next((v for k, v in cores if k == "rec"), "")
    marked = bool(num) and (" " in num or len(num) >= 5 or bool(re.search(r"\d", num) and re.search(r"[a-zа-я]", num)))
    for raw in ai_texts:
        if not isinstance(raw, str):
            continue
        t, words, nums = _req_ai_view(raw)
        if not t:
            continue
        if _entity_in(ent, t):
            return True
        if any(" " + n + " " in words for n in names):
            return True
        if num:
            if num in nums or (marked and " " + num + " " in words) or (forms and _b_pair_in(num, forms, words)):
                return True
        elif forms and any(" " + f + " " in words for f in forms):
            return True
        if rec and " " + rec + " " in words:
            return True
    return False


def req_state(a: dict, field: str, text: str, ent: str) -> str:
    """Чей реквизит: «confirmed» — подтверждён экспертом, «expert» — вписан экспертом, «ai» — из текста ИИ (не подтверждён)."""
    if req_confirmed(a, text, ent):
        return "confirmed"
    return "expert" if req_by_expert(a, field, ent) else "ai"


def req_split(text: str, ents: list, state=None) -> dict:
    """Сущности «стало» по тому, что с ними делает запись: defuse — реквизит ИИ без подтверждения (заглушка), blocked —
    запись ИИ без подтверждения, которую заглушкой не заменяют (письмо «у другого органа», акт с чужим названием),
    expert / confirmed — вписаны или подтверждены экспертом (не трогаются), norm — прочие предупреждения.
    Неподтверждённая нормативная ссылка остаётся в задании для сверки. Общая отметка её не подтверждает."""
    out: dict = {"defuse": [], "blocked": [], "expert": [], "confirmed": [], "norm": []}
    _t, defused, remaining = _defuse_requisites(text, list(ents or []))
    for x in remaining:
        bl = b_label_split(x)
        guarded = (bl and bl[1].startswith(_B_KEEP_NOTES)) or _guarded_norm(x, text)
        (out["blocked"] if guarded else out["norm"]).append(x)
    cand, out["blocked"] = defused + out["blocked"], []
    for x in cand:
        st = state(x) if state is not None else "ai"
        if st in ("expert", "confirmed"):
            out[st].append(x)
        elif x in defused:
            out["defuse"].append(x)
        else:
            out["blocked"].append(x)
    return out


def _guarded_norm(label: str, text: str) -> bool:
    """Реквизиты нормативов отделены от километража и иных данных проекта."""
    if normative_links.single(label) or re.match(
            r"(?:ст\.|стать|название документа|дата закона|(?:№\s*)?\d+[-‑–]ФЗ)", label, re.I):
        return True
    if _METH_CODE_RX.fullmatch(label) or _conflict_label(label):
        return True
    if "№" not in label:
        return False
    pos = text.find(label)
    return pos >= 0 and _norm_type_before(text[max(0, pos - 90):pos + label.index("№")])


_ACT_MENTION = re.compile(r"(?:\bст\.|стать[яеию])\s*\d|\d[-‑–]ФЗ\b", re.I)


def _mentions_act(text: str) -> bool:
    return bool(_ACT_MENTION.search(text) or ("№" in text and _NORM_STEM_RX.search(text)))


def _review_links(text: str, was: str, basis: str, entries: list, project: str = "", remark: str = "",
                  swaps=()) -> list:
    """Список перепроверки старой версии мог не учитывать пункт или отрицание."""
    acts = _mentions_act(text)
    if not acts and not normative_links.has_reference(text):
        return entries
    raw = tokens = ""
    if project:
        from ..pipeline.volumes import project_text_tokens
        tokens = project_text_tokens(project)
        raw = _raw_of_tokens(tokens)
    evidence = was + "\n" + basis.removeprefix(remark)
    current = [x for x in entries if not normative_links.single(x)]
    current += normative_links.unresolved(text, evidence, raw, _known_actual, entries, remark)
    if acts:
        # Прежняя перепроверка могла оставить пустой список. При смене
        # статьи или номера повторяем проверку по самому тексту записи.
        for ref, pos in _new_refs_pos(text, evidence):
            if ref in current or normative_links.single(ref) or not _guarded_norm(ref, text):
                continue
            # Уже отмеченная замена даты и номера проверяется
            # отдельно с заглушкой, не дублируем её как ссылку на весь акт.
            if any(_bounded_rx(swap).search(ref) for swap in swaps if swap):
                continue
            if tokens and _ref_confirmed(ref, text, pos, (tokens,), raws=(raw,)):
                continue
            current.append(ref)
    if acts:
        current = list(dict.fromkeys(label for ref in current
                                     for label in normative_links.article_labels(text, str(ref))))
    return current


def _at_edit(ent: str, text: str, was: str) -> bool:
    citation = normative_links.single(ent)
    if citation:
        # «ГОСТ 123» не является «ГОСТ 1234», а отменённый стандарт
        # в исходном абзаце не подтверждает ссылку.
        return normative_links.contains(text, citation)
    return _entity_in(ent, text) and not _entity_in(ent, was)


def requisite_checks(a: dict, project: str = "") -> list[dict]:
    """Для карточки ответа и сдаточных: реквизиты «стало» (всех правок, идущих в тома), которых программа не подтвердила,
    — [{ent, state, fields}] (state худший по правкам: «ai», если хоть в одной правке запись не подтверждена)."""
    if not isinstance(a, dict):
        return []
    try:
        from ..pipeline.volumes import shall_parts
        parts = shall_parts(a)
    except Exception:  # noqa: BLE001
        parts = [("", str(a.get("edit_shall") or ""), "edit_shall")] if (a.get("edit_shall") or "").strip() else []
    ents = [str(x) for x in (a.get("unsupported_entities_shall") or []) if str(x).strip() and str(x) != B_LONG_LABEL]
    ents += [str(x) for x in (a.get("unsupported_requisites") or []) if str(x).strip() and str(x) not in ents]
    if not parts:
        return []
    basis = str(a.get("remark") or "") + "\n" + "\n".join(
        str(s.get("snippet") or "") for s in (a.get("sources") or [])[:8] if isinstance(s, dict))
    ve = a.get("volume_edits") if isinstance(a.get("volume_edits"), dict) else {}
    res: dict[str, dict] = {}
    for tok, raw, field in parts:
        text = req_text(raw)
        was = decode_garbled(str(((ve.get(tok) or {}).get("edit_was") if tok and isinstance(ve.get(tok), dict) else None)
                                 or a.get("edit_was") or "").strip())
        current = _review_links(text, was, basis, ents, project, str(a.get("remark") or ""), swap_requisites(a, text))
        here = [x for x in current if _at_edit(x, text, was)]
        sp = req_split(text, here, lambda x, f=field, t=text: req_state(a, f, t, x))
        for st, key in (("ai", "defuse"), ("ai", "blocked"), ("expert", "expert"), ("confirmed", "confirmed")):
            for x in sp[key]:
                r = res.setdefault(x, {"ent": x, "state": st, "fields": []})
                if _guarded_norm(x, text):
                    r["kind"] = "norm"
                r["fields"].append(field)
                if st == "ai" or (st == "expert" and r["state"] == "confirmed"):
                    r["state"] = st
    return list(res.values())


def defused_reason(phs: list, defused: list) -> str:
    """v0.63 (B, п. 5): перечень заглушек «стало» для причины «в «стало» остались заглушки: …». Раньше — «<5920 м>»,
    «____ (уточнить)» (вместо неподтверждённых реквизитов: …)»: скобка относилась только к «____ (уточнить)», а читалась
    как ко всем заглушкам. Теперь прямо: какую заглушку поставила программа и вместо чего; остальные — из текста правки."""
    own = "«" + "», «".join(str(p)[:60] for p in phs[:4]) + "»" + (f" и ещё {len(phs) - 4}" if len(phs) > 4 else "")
    if not defused:
        return own
    what = _ents_text(defused)
    if all(str(p) == "____ (уточнить)" for p in phs):
        return f"{own} (её программа поставила вместо неподтверждённых реквизитов: {what})"
    return f"{own} (из них «____ (уточнить)» программа поставила вместо неподтверждённых реквизитов: {what})"


def prepare_force_shall(shall: str, was: str, novel: list, requisites: list, state=None) -> dict:
    """v0.59c, Т14в, п.1–2: ОДИН путь подготовки «стало» к записи по решению эксперта («Проверено — внести») — им
    пользуются и карточка (force_shall_placeholders → предупреждение у галочки), и запись (_force_one), поэтому они видят
    одно и то же «стало» и одни и те же заглушки. Шаги: _clean_shall → сторож новизны (неподтверждённые реквизиты и
    организации из списка перепроверки unsupported_entities_shall / unsupported_requisites → «____ (уточнить)»; в сыром
    «стало» этой заглушки нет — её ставит сама программа) → снятие указаний исполнителю → заглушки «<…>», «____»,
    «[Название …]» (shall_placeholders) + служебный текст / поля для заполнения по _META_RX («{значение по расчёту}»,
    «(см. таблицу выше)», «было → стало»), которые обычный путь уводит вручную (Т14в, №2).
    Раньше _force_one обезвреживания не повторял: строки, ушедшие вручную РАННИМ выходом плана (заявление о сделанном,
    утверждение о документах, служебный текст) до сторожа новизны не доходили, и по отметке в тело тома уходил
    неподтверждённый реквизит как есть (Пример №15/№60: «том 1.2»), хотя карточка обещала отказ.
    → {shall: подготовленный текст, svc: служебная пометка вместо текста, defused: обезвреженные реквизиты,
       instr: убранные указания, instr_only: кроме указаний текста нет, placeholders: заглушки (с служебным текстом),
       real_placeholders: заглушки без служебного текста, meta: первое совпадение _META_RX или «»,
       remaining: записи без источника, не заменяемые заглушкой. Для нормативов без подтверждения
       заполняется также blocked — запись в том по одной отметке запрещена,
       круг 3 (решение по R63-05) — state(x) → «ai» | «expert» | «confirmed» (req_state; None — всё «ai», как в main):
       kept — реквизиты, которые эксперт вписал сам, confirmed — которые он подтвердил («реквизит верен»): заглушкой не
       заменяются, по отметке идут в том, называются в предупреждении; blocked — записи ИИ без подтверждения, которые
       заглушкой не заменяют (письмо «у другого органа», акт с чужим названием): по отметке правка НЕ вносится}."""
    out: dict = {"shall": "", "svc": False, "defused": [], "instr": [], "instr_only": False,
                 "placeholders": [], "real_placeholders": [], "meta": "", "remaining": [], "kept": [], "confirmed": [],
                 "blocked": []}
    t = decode_garbled((shall or "").strip()).replace("\\n", "\n").replace("\\t", " ")
    t = _clean_shall(t)
    out["shall"] = t
    if not t:
        return out
    if _SVC_NOTE_RX.search(t):
        out["svc"] = True
        return out
    was = decode_garbled((was or "").strip())
    ents = [str(x) for x in (novel or []) if str(x).strip() and _at_edit(str(x), t, was)]
    t0 = t                                    # состояние записи считается по тексту ДО заглушек
    for group in (ents, None):
        if group is None:
            group = [str(x) for x in (requisites or []) if str(x).strip() and str(x).strip() in t]
        if not group:
            continue
        sp = req_split(t, group, (lambda x: state(t0, x)) if state is not None else None)
        if sp["defuse"]:
            t, defused, _rem = _defuse_requisites(t, sp["defuse"])
            out["defused"] += [x for x in defused if x not in out["defused"]]
        for k_out, k_sp in (("kept", "expert"), ("confirmed", "confirmed"), ("blocked", "blocked"), ("remaining", "norm")):
            out[k_out] += [x for x in sp[k_sp] if x not in out[k_out]]
        out["remaining"] += [x for x in sp["blocked"] if _guarded_norm(x, t) and x not in out["remaining"]]
    sw, instr = _strip_instructions(t)
    if instr:
        out["instr"] = instr
        if len(_norm(sw)) < 30:
            out["instr_only"] = True
        else:
            t = sw
    out["shall"] = t
    real = shall_placeholders(t)
    out["real_placeholders"] = list(real)
    phs = list(real)
    spans: list[tuple[int, int]] = []
    for p in real:
        for m in re.finditer(re.escape(p), re.sub(r"\s+", " ", t)):
            spans.append(m.span())
    tn = re.sub(r"\s+", " ", t)
    for m in _META_RX.finditer(tn):
        if any(s <= m.start() < e for s, e in spans):
            continue                         # «<…>» уже в списке заглушек
        frag = m.group(0).strip()
        if re.search(r"→|->|=>", frag):
            frag = tn[max(0, m.start() - 20):m.end() + 20].strip()   # «ОНД-86 → МРР-2017» целиком, а не «6 → М»
        if frag and not out["meta"]:
            out["meta"] = frag
        if frag and frag not in phs:
            phs.append(frag)
    # ревизия R (apply, meta_line2_dobavit): якорные альтернативы _META_RX («^В раздел … добавить») ловятся только в
    # начале СТРОКИ — план смотрит «стало» с переносами (строка 2), а здесь пробелы уже свёрнуты; смотрим и исходный текст
    for m in _META_RX.finditer(t):
        frag = re.sub(r"\s+", " ", m.group(0)).strip()
        if frag and not any(frag in p or p in frag for p in phs):
            if not out["meta"]:
                out["meta"] = frag
            phs.append(frag)
    out["placeholders"] = phs
    return out


def force_shall_placeholders(a: dict, texts: "dict[str, str] | None" = None, project: str = "") -> dict[str, list[str]]:
    """Ревью v0.59b (F1, п.1): заглушки, которые ОСТАНУТСЯ в «стало» каждого тома при записи, — так, как их увидит
    _force_one: после _clean_shall, обезвреживания неподтверждённых реквизитов (сторож новизны / unsupported_requisites →
    «____ (уточнить)» — его ставит сама программа, в сыром «стало» карточки его нет: 6.2 №37) и снятия указаний
    исполнителю. {том: [заглушки], "*": [по верхнему «стало»]} — для карточки (api_answers → force_placeholders):
    предупреждение у галочки «Проверено — внести» и confirm совпадают с причиной отказа при записи. Список сущностей —
    как у плана: перепроверки (unsupported_entities_shall), а у ответа БЕЗ этого ключа (не перепроверялся) — тот же сторож
    _novel_index по тексту тома (texts = volumes.volume_texts(project), даёт сервер; без текстов — по замечанию и
    источникам: строже записи, но при незагруженных томах записи и нет). Ревизия R (apply, card_vs_write_no_recheck_list):
    раньше у такого ответа карточка заглушек не показывала, а запись отказывала «____ (уточнить)»."""
    return _force_shall_view(a, texts, project, "placeholders")


def force_shall_blocked(a: dict, texts: "dict[str, str] | None" = None, project: str = "") -> dict[str, list[str]]:
    """v0.63, круг 3 (решение по R63-05): записи «стало» каждого тома, из-за которых правка НЕ внесётся и по отметке
    «Проверено — внести», хотя заглушек в тексте нет, — запись ИИ без подтверждения, которую программа заглушкой не
    заменяет (письмо «у другого органа», акт с чужим названием). {том: [записи], "*": […]} — для карточки (api_answers →
    force_blocked): предупреждение у галочки и вопрос при отметке совпадают с причиной отказа при записи (_force_one)."""
    if isinstance(a, dict) and "unsupported_entities_shall" in a:
        # ответ перепроверен: такие записи — только метки сторожа из его списка; меток нет — считать нечего (список
        # ответов не должен готовить «стало» каждого ответа дважды)
        labs = [b_label_split(str(x)) for x in (a.get("unsupported_entities_shall") or [])]
        values = [str(a.get("edit_shall") or a.get("correction") or "")]
        values += [str(v.get("edit_shall") or "") for v in (a.get("volume_edits") or {}).values() if isinstance(v, dict)]
        if (not any(bl and bl[1].startswith(_B_KEEP_NOTES) for bl in labs)
                and not any(normative_links.has_reference(t) or _mentions_act(t) for t in values)
                and not any(_guarded_norm(str(x), "\n".join(values)) for x in (a.get("unsupported_entities_shall") or []))):
            return {}
    return _force_shall_view(a, texts, project, "blocked")


def _force_shall_view(a: dict, texts: "dict[str, str] | None", project: str, key: str) -> dict[str, list[str]]:
    """Общий расчёт force_shall_placeholders / force_shall_blocked: prepare_force_shall для «стало» каждого тома."""
    out: dict[str, list[str]] = {}
    if not isinstance(a, dict):
        return out
    was_top = decode_garbled((a.get("edit_was") or "").strip())
    ve_all = a.get("volume_edits") if isinstance(a.get("volume_edits"), dict) else {}
    toks = [str(t) for t in (a.get("target_volumes") or []) if str(t).strip()]
    toks += [str(t) for t in ve_all if str(t).strip() and str(t) not in toks]
    fa = a.get("force_apply") if isinstance(a.get("force_apply"), dict) else {}
    toks += [str(t) for t in fa if str(t).strip() and str(t) != "*" and str(t) not in toks]
    rechecked = "unsupported_entities_shall" in a
    sources = a.get("sources") or []
    if not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources):
        # Неполные основания уже блокируют запись. При просмотре карточки
        # не подставляем содержимое повреждённой подборки.
        sources = []
    basis = str(a.get("remark") or "") + " " + " ".join(str(s.get("snippet") or "") for s in sources[:8])

    def one(shall_raw: str, was: str, tok: str = "", field: str = "edit_shall") -> list[str]:
        # v0.59c, Т14в, п.1: тот же путь, что у записи (_force_one) — prepare_force_shall
        if rechecked:
            ents = [str(x) for x in (a.get("unsupported_entities_shall") or [])]
            ents = _review_links(req_text(shall_raw), was, basis, ents, project, str(a.get("remark") or ""),
                                 swap_requisites(a, req_text(shall_raw)))
        else:
            vt = (texts or {}).get(tok, "") if tok else ""
            if not vt and texts and len(texts) == 1:
                vt = next(iter(texts.values()))
            ents = _novel_index(_clean_shall(decode_garbled((shall_raw or "").strip())), was, basis, None,
                                project=project or "", volume_text=vt, remark=str(a.get("remark") or ""))
        # круг 3 (решение по R63-05): реквизит, вписанный или подтверждённый экспертом, заглушкой не заменяется (как
        # при записи, _force_one) — предупреждение у галочки о нём молчит
        prep = prepare_force_shall(shall_raw, was, ents, list(a.get("unsupported_requisites") or [])
                                   + swap_requisites(a, decode_garbled(shall_raw or "")),
                                   state=lambda t, x: req_state(a, field, t, x))
        if prep["svc"]:
            return []                        # служебная пометка вместо текста — отказ по другой причине
        return list(prep[key])
    top = str(a.get("edit_shall") or a.get("correction") or "")

    def view_failed(ex: BaseException) -> None:
        # v0.63, круг 7: расчёт предупреждения упал (сторож или подготовка «стало») — карточка не молчит: под ключом «!»
        # причина «не удалось проверить»; при записи тот же сбой даст отказ (см. _force_rows)
        from ..pipeline.volumes import CHECK_WRITE, check_fail_log
        check_fail_log(a.get("number"), CHECK_WRITE, ex, "карточка ответа")
        out["!"] = [_checks_hint([CHECK_WRITE], "по отметке «Проверено — внести» правка не внесётся; запустите "
                                               "перепроверку ещё раз")]
    try:
        out["*"] = one(top, was_top, toks[0] if len(toks) == 1 else "")
    except Exception as ex:  # noqa: BLE001 — защитная (круг 7): заглушки — по сырому тексту, и причина под ключом «!»
        out["*"] = shall_placeholders(top) if key == "placeholders" else []
        view_failed(ex)
    for t in toks:
        ve = ve_all.get(t) if isinstance(ve_all.get(t), dict) else {}
        own = str(ve.get("edit_shall") or "").strip()
        shall_t = own if own and not _SVC_NOTE_RX.search(own) else top
        was_t = str(ve.get("edit_was") or "").strip() if own else was_top
        try:
            out[t] = one(shall_t, decode_garbled(was_t), t,
                         f"volume_edits.{t}.edit_shall" if (own and not _SVC_NOTE_RX.search(own)) else "edit_shall")
        except Exception as ex:  # noqa: BLE001 — защитная (круг 7): см. выше
            out[t] = shall_placeholders(shall_t) if key == "placeholders" else []
            view_failed(ex)
    return out


def _wipes_not_filled(wipes: list[str], was: str, shall: str, filled) -> list[str]:
    """v0.59b, Т14а, п.2 (6.1 №23): затирание ««28.02.2019» → «_____»» ложное, если это значение «было» ПРОГРАММА вернула
    в «стало» вместо заглушки (filled_values), а оставшиеся заглушки «от _____ № _____» относятся к другому документу
    (эвристика placeholder_wipes сопоставила их по словам «РФ от … №»).
    Ревью v0.59b (F12, критично): раньше затирание гасилось, если значение просто ВСТРЕЧАЛОСЬ в «стало» где угодно —
    дата/номер, повторённые в абзаце дважды и затёртые ИИ в одном месте, уходили ЗАМЕНОЙ с пустыми полями «от _____
    № _____» в тело тома. Теперь ложным считается только затирание значения из filled_values (или составленного из них:
    «28.02.2019 № 206» из «28.02.2019» и «206»), и лишь когда в «стало» это значение стоит не реже, чем в «было» — т. е.
    ни одно его вхождение не затёрто. Остальное (в т. ч. «100 100» у 6.3 №61) — как до v0.59b: вручную."""
    if not wipes:
        return []

    def nw(s: str) -> str:                   # как _norm, но слова через пробел — для поиска по границам слов
        s = decode_garbled(s or "").lower().replace("ё", "е")
        return re.sub(r"[^а-яa-z0-9]+", " ", s).strip()

    def cnt(hay: str, needle: str) -> int:
        return len(re.findall(r"(?<!\S)" + re.escape(needle) + r"(?!\S)", hay))
    sn, wn = nw(shall), nw(was)
    vals = {nw(str(f.get("value") or "")) for f in (filled or []) if isinstance(f, dict)}
    vals.discard("")
    val_words = {w for v in vals for w in v.split()}
    out: list[str] = []
    for w in wipes:
        m = re.match(r"\s*«(.+?)»\s*→", str(w))
        old = nw(m.group(1)) if m else ""
        from_filled = bool(old) and (old in vals or (len(old.split()) > 1 and all(t in val_words for t in old.split())))
        if from_filled and cnt(sn, old) >= max(1, cnt(wn, old)):
            continue
        out.append(w)
    return out


def _filled_hint(filled, forced: bool = False) -> str:
    """Причина ручной строки с подставленными значениями (v0.59, п.3)."""
    note = filled_note(filled)
    note = clip_phrases(note, 300) if note else ""
    return f"{FILLED_REASON}" + (f" ({note})" if note else "") + \
        ("" if forced else " — проверьте и отметьте «Проверено — внести»")


# части причины, которые описывают МЕСТО в томе, а не предупреждение (в статус «внесено по решению эксперта» не идут)
_PLACE_PART_RX = re.compile(r"^(?:«было» в томе:|«было» найдено в томе:|похожее место в томе:|найденное место:|"
                            r"похожее место в п\.)")


def _forced_warn_text(s: str) -> str:
    """v0.59, п.2: причины, по которым программа увела бы правку вручную, — для статуса «⚠ внесено по решению эксперта —
    …»: без повторов, без частей о месте в томе и без концовок «— внести вручную» (эксперт уже решил внести)."""
    parts = []
    for p in _top_parts(dedup_reasons(s or "")):
        p = p.strip()
        if not p or _PLACE_PART_RX.match(p):
            continue
        p = re.sub(r"\s*—\s*в том автоматически не вносится:[^;]*?внесите вручную", "", p)
        p = re.sub(r",?\s*(?:и\s+)?(?:внести|внесите)\s+(?:вручную|во\s+всех\s+местах\s+вручную)(?:\s+в\s+нужный\s+пункт)?", "", p)
        p = re.sub(r"\s*[—:]\s*$", "", p).strip()
        if p:
            parts.append(p)
    return "; ".join(dict.fromkeys(parts))


def _req_st(e: dict, x: str) -> str:
    """Чей реквизит x в «стало» строки плана (круг 3, решение по R63-05): req_state по данным строки («_rq»: ответ, имя
    поля «стало», текст до заглушек). Данных нет — «ai»."""
    rq = e.get("_rq")
    if not isinstance(rq, dict):
        return "ai"
    try:
        return req_state(rq["a"], rq["field"], rq["text"], x)
    except Exception as ex:  # noqa: BLE001 — сбой проверки подтверждения: реквизит остаётся «от ИИ» (строже)
        print(f"[m5] №{e.get('number')}: подтверждение реквизита не проверено ({type(ex).__name__}: {ex}) — считается неподтверждённым",
              flush=True)
        return "ai"


def _req_keep(e: dict, sp: dict) -> None:
    """Записать в строку плана реквизиты, вписанные (kept_reqs) и подтверждённые (confirmed_reqs) экспертом."""
    for key, src in (("kept_reqs", "expert"), ("confirmed_reqs", "confirmed")):
        add = [x for x in (sp.get(src) or []) if x not in (e.get(key) or [])]
        if add:
            e[key] = list(e.get(key) or []) + add


def _kept_parts(e: dict) -> list[str]:
    return [f"{reason}: {_ents_text(e[key])}" for key, reason in (("kept_reqs", B_KEPT_REASON), ("confirmed_reqs", B_CONF_REASON))
            if e.get(key)]


def _kept_hint(e: dict, advice: bool = False) -> str:
    """Причина строки с реквизитами, вписанными или подтверждёнными экспертом (без отметки правка в том не идёт)."""
    parts = _kept_parts(e)
    return ("; ".join(parts) + (f" — {B_KEPT_ADVICE}" if advice else "")) if parts else ""


def _unconf_hint(blocked: list) -> str:
    """Причина строки с записью ИИ без подтверждения, которую программа заглушкой не заменяет."""
    if any(_guarded_norm(x, x) for x in blocked):
        return (f"{B_UNCONF_REASON}: {_ents_text(blocked)}. Можно проверить и внести вручную. "
                f"Для записи программой {B_DEFUSED_ADVICE}")
    return f"{B_UNCONF_REASON}: {_ents_text(blocked)} — {B_DEFUSED_ADVICE}" if blocked else ""


# ─────────── v0.63, круг 7: сбой защитной проверки — «не проверено», а не «чисто» ───────────
FORCE_UNCHECKED_KIND = "правка не проверена"


def _answer_checks_failed(a) -> list:
    """Проверки ответа, не выполненные при перепроверке из-за сбоя программы (volumes.checks_failed)."""
    from ..pipeline.volumes import checks_failed
    return checks_failed(a)


def _checks_hint(names: list, todo: str = "") -> str:
    from ..pipeline.volumes import checks_failed_hint
    return checks_failed_hint(names, todo)


def _write_check_failed(e: dict, ex: BaseException, where: str) -> str:
    """Сторож реквизитов упал на пути плана или записи тома: строка плана остаётся ручной (никогда не замена), сбой — в
    консоль (журнал). → причина «проверка «правка перед записью в том» не выполнена из-за сбоя программы — …»."""
    from ..pipeline.volumes import CHECK_WRITE, check_fail_log
    check_fail_log(e.get("number"), CHECK_WRITE, ex, where)
    e["mode"] = "manual"
    e["suspect"] = True
    e["checks_failed"] = list(dict.fromkeys(list(e.get("checks_failed") or []) + [CHECK_WRITE]))
    for k in ("forced", "forced_warn"):
        e.pop(k, None)
    return _checks_hint([CHECK_WRITE])


def _check_manual_destination(e: dict, ix: "_Index") -> None:
    """Мягкое совпадение можно показать, но им нельзя изменить выбранную цитату."""
    was = e.pop("_manual_was", None)
    if was is None or e.get("mode") not in ("replace", "insert"):
        return
    phrase = _docx_text(was)
    windows = _plan_windows(e)
    reason = "В выбранном месте нет точной цитаты из поля «Было»."
    if phrase and len(windows) == 1 and e["mode"] == "replace":
        i, count = windows[0]
        found = _docx_text(" ".join(ix.text[i:i + count]))
        if found == phrase:
            if not hasattr(ix, "_literal_text"):
                ix._literal_text = _docx_text(" ".join(ix.text))
            start = ix._literal_text.find(phrase)
            if start >= 0 and ix._literal_text.find(phrase, start + 1) == -1:
                return
            reason = "Цитата из поля «Было» повторяется в томе."
    elif not phrase:
        reason = "Специалист очистил поле «Было»."
    e.update(mode="manual", idx=-1, k=0, extra=[], forced=False, force_failed=bool(e.get("force")),
             hint=reason + " Уточните место и текст в исходном томе. " + (e.get("hint") or ""))


def _check_destination_section(e: dict, ix: "_Index") -> None:
    """Старый выбор мог остаться в «Было» даже после удаления сведений о месте."""
    from .placement_address import conflict
    from .placement_source import lost_address
    if e.get("mode") not in ("replace", "insert"):
        return
    address = e.get("location") or ""
    tok = str(e.get("vol") or "")
    named = _loc_volumes(address)
    if not tok or not named or tok in named:
        local = loc_for_volume(address, tok) if tok else address
        windows = _plan_windows(e)
        issue = conflict(ix, windows, local, e.get("remark") or "", tok)
        if not issue:
            indices = [i for start, count in windows for i in range(start, start + count)]
            issue = ix.word_tables.check(indices, local, e.get("remark") or "", tok,
                                         insert=e["mode"] == "insert")
        if issue:
            reason = f"По адресу «{local or 'из замечания'}» {issue}. Уточните адрес и цитату."
            e.update(mode="manual", idx=-1, k=0, extra=[], forced=False, place_accepted=False,
                     force_failed=bool(e.get("force") or e.get("forced")), hint=reason,
                     address_problem=reason, candidate_blocked=reason)
            e.pop("candidate", None)
            return
    if e.get("place_accepted"):
        return
    for i, _ in _plan_windows(e):
        # _section_of ищет длинный последующий текст. Для короткого раздела
        # перед таблицей он иногда возвращает предыдущий пункт. Для запрета
        # нужен ближайший заголовок Word с явным номером и стилем заголовка.
        actual = ""
        for j in range(i, max(-1, i - 600), -1):
            if j in ix.toc or j in ix.noise:
                continue
            text = decode_garbled(ix.text[j]).strip()
            match = _SECTION_HEAD_RX.match(text)
            if not match:
                continue
            style = str(ix.pars[j]._p.style or "")
            if re.fullmatch(r"(?:heading|заголовок)\s*\d+", style, re.I):
                actual = "п. " + match.group(1).rstrip(".")
            break
        if not actual:
            continue
        if lost_address({"location_answer": address, "vol_section": actual}):
            reason = f"В ответе указан адрес «{address}», найдено другое место — {actual}. Уточните адрес и цитату."
            e.update(mode="manual", idx=-1, k=0, extra=[], forced=False, force_failed=bool(e.get("force")),
                     hint=reason, candidate_blocked=reason, vol_section=actual, address_problem=reason)
            e.pop("candidate", None)
            return


def plan_corrections(doc, answers: list[dict], vol_token: str = "", *, project: str = "") -> tuple[list[dict], "_Index"]:
    """ПЛАН правок для одного тома: где и что менять. Общий для preview и записи.
    Элемент: {number, mode: replace|insert|manual|skip, idx, k, score,
    par_text, shall, location, is_table}.
    vol_token — номер тома («6.2»): по нему пусковой комплекс тома (Т13, п.1: «стало» с данными другого ПК не
    вносится); «» — без проверки ПК."""
    ix = _Index(doc)
    from ..table_refs import table_warnings, table_caption, local_table_reference
    local_captions = set()
    for paragraph in ix.text:
        if re.match(r"^\s*(?:продолжение\s+)?табл(?:ица|ицы|\.)\s*", paragraph, re.I):
            if label := table_caption(paragraph.splitlines()[0]):
                local_captions.add("таблица " + label)
    own_pk = _own_pk(vol_token)
    occupied: set[int] = set()
    plan: list[dict] = []
    insert_on = INSERT_UNDER_HEADING
    if not insert_on:
        try:
            from ..config import load_config
            insert_on = bool(load_config().get("corrections.insert_under_heading", False))
        except Exception:  # noqa: BLE001
            insert_on = False
    from .source_review import missing_basis
    from . import word_preview
    unconfirmed = {}
    for raw_answer in answers:
        a = request_view(raw_answer)
        num = a.get("number", "?")
        manual = set(a.get("expert_fields") or [])
        fallback = "" if "edit_shall" in manual else a.get("correction")
        raw_shall = (a.get("edit_shall") or fallback or "").strip()
        raw_was = (a.get("edit_was") or "").strip()
        inputs = (raw_was, raw_shall, a.get("edit_location"), a.get("_insert_after"))
        damaged = any(word_preview.preview(str(x)) is not None for x in inputs if x)
        why = missing_basis(a, project)
        if damaged:
            why = " ".join(filter(None, (why, word_preview.READ_ONLY)))
        if why:
            unconfirmed[num] = why
        # Сохраняем подсказки для ручной проверки, но не бронируем абзацы
        # такой строкой. Порядок карточек не должен менять результат соседа.
        used = set() if why else occupied
        if why and a.get("sources"):
            # Повреждённые ссылки оставляем в исходной карточке для сверки.
            # Они не дают ни места, ни текста для обоснования правки.
            a = dict(a, sources=[])
        # ДЕКОДИРУЕМ поля ответа: ИИ мог скопировать «ɢɧɬɟɧɫɢɜɧɨɫɬɶ» из индекса,
        # собранного до фикса кодировки, — иначе мусор уехал бы в том (05.08)
        # Декодированный текст повреждённой записи используется только для подсказки.
        # Обычный текст (в том числе фонетические знаки) оставляем без подмен.
        shall = decode_garbled(raw_shall) if damaged else raw_shall
        # литеральные «\n» из JSON-ответа ИИ — это переводы строк (приёмка: 8 штук в 6.3 №55)
        shall = shall.replace("\\n", "\n").replace("\\t", " ")
        shall = _clean_shall(shall)
        was = decode_garbled(raw_was) if damaged else raw_was
        loc = decode_garbled((a.get("edit_location") or "").strip())
        remark = decode_garbled((a.get("remark") or "").strip())
        # v0.62 (аудит, C-07): управляющие символы (текстовый слой PDF, OCR) — иначе запись тома, «_РУЧНЫХ_ПРАВОК» и
        # перечня падала целиком (ValueError «All strings must be XML compatible»)
        shall, was, loc, remark = clean_ctrl(shall), clean_ctrl(was), clean_ctrl(loc), clean_ctrl(remark)
        e = {"number": num, "mode": "manual", "idx": -1, "k": 0, "score": 0.0,
             "par_text": "", "shall": shall, "was": was, "location": loc,
             "sources": [f"{s.get('file', '')} {s.get('loc', '')}".strip()
                         for s in (a.get("sources") or [])[:4]],
             "is_table": _is_md_table(shall), "via": "", "remark": remark,
             "calc_task": task_for_work(a).strip(),
             # текст, которым правка подтверждается: замечание + фрагменты-источники
             "basis": remark + " " + " ".join(str(s.get("snippet") or "") for s in (a.get("sources") or [])[:8]),
             # документы, которых не хватает, — под них резервируется место
             # в конце тома (ТЗ 08.09: «оставить пустое место и выделить»)
             "attachments": [str(x) for x in (a.get("attachments") or []) if str(x).strip()],
             "att_ents": [str(x) for x in (a.get("unsupported_entities_att") or []) if str(x).strip()],
             # Т8, Б-Т8-3: место принято экспертом («Принять место») — правка вносится, но без «✓»: проверить текст
             "place_accepted": bool(a.get("_place_accepted")),
             # Т8, Б-Т8-5: флаги ответа для пометок у значения в «_РУЧНЫЕ_ПРАВКИ», перечне и PDF
             "mark_src": _mark_src(a, decode_garbled((a.get("edit_was") or "").strip()), vol_token),
             # v0.58, Т13в, п.1: том строки («Куда» — по этому тому) и тома одного верхнего «стало» (причина ручной
             # строки по любой первой причине)
             "vol": vol_token, "shared_top": [str(x) for x in (a.get("_shared_top") or [])],
             # v0.59, п.2/п.3: эксперт отметил «Проверено — внести» для этого тома; значения, подставленные программой
             "force": force_for(a, vol_token), "filled": filled_for(a, vol_token),
             # v0.59c, Т14в, п.4: подстановки в «стало», которое правил эксперт, — проверенные (обычный путь v0.58)
             "filled_reviewed": filled_reviewed(a, vol_token),
             # круг 3 (решение по R63-05): чей каждый неподтверждённый реквизит «стало» — _req_st(e, x): «ai» / «expert» /
             # «confirmed» (req_state: ключи подтверждённых записей, текст ИИ поля, поле; текст — до заглушек)
             "_rq": {"a": a, "field": _shall_field(a, vol_token), "text": shall},
             # v0.59c, Т14в, п.1: списки перепроверки для сторожа новизны в force-пути (_force_one → prepare_force_shall);
             # None — ответ не перепроверялся, сущности ищет сам план (_novel_index), как в обычном пути
             "_ents": ([str(x) for x in (a.get("unsupported_entities_shall") or [])]
                       if "unsupported_entities_shall" in a else None),
             "_reqs": [str(x) for x in (a.get("unsupported_requisites") or [])] + swap_requisites(a, shall)}
        # v0.62 (аудит, C-07): и в остальных полях, которые попадают в документы
        e["calc_task"] = clean_ctrl(e["calc_task"])
        was_key = a.get("_was_field", "edit_was")
        if was_key in manual and not a.get("_insert_after"):
            e["_manual_was"] = str(a.get("edit_was") or "")
        e["sources"] = [clean_ctrl(x) for x in e["sources"]]
        e["attachments"] = [clean_ctrl(x) for x in e["attachments"]]
        # Т13, п.3: место правки в ответе не совпадает с адресом замечания — правка в том не вносится (место, принятое
        # экспертом кнопкой «Принять место», — его решение); причина нужна и ручной строке по другой причине
        e["loc_why"] = "" if (e["place_accepted"] or str(a.get("_insert_after") or "").strip()) else _loc_reason(a, loc)
        # v0.62 (A-04): «где править» не сходится с самим томом (пункта/таблицы нет, таблица или «было» вне пункта) —
        # отдельной причиной: первая причина строки не меняется, автозамена с такой причиной не идёт (см. конец плана)
        e["struct_why"] = "" if e["place_accepted"] else _struct_reason(a, vol_token)
        # v0.62 (A-03): в «стало» ссылка на другой том ООС — в обычном пути только вручную (отметка эксперта — его решение)
        e["fvol_why"] = _fvol_reason(a, shall, vol_token)
        # v0.63 (A-13, п. 3): в «стало» ссылка ИИ «том X, стр. N», которую страница не подтверждает, — тоже вручную
        e["pref_why"] = _pref_reason(a, shall, vol_token)
        # признак выдумки — сразу, до ранних выходов: от него зависит резерв приложений (Т8: ранний выход по
        # «заявлению о сделанном» снимал признак, и в «_РУЧНЫЕ_ПРАВКИ» появлялись заготовки приложений №15/№37)
        e["suspect"] = bool(a.get("unsupported_requisites")) or any(
            _entity_in(str(x), shall) and not _entity_in(str(x), was) for x in (a.get("unsupported_entities_shall") or []))
        # Страница цитаты не удостоверяет номер таблицы. Даже прежняя отметка
        # «внести» или отдельно принятое место не устраняют это противоречие.
        problem = a.get("_table_address_note") or table_location.reason(_PLAN_PROJECT.get("name"), a, vol_token)
        if problem:
            e.update(table_address_note=problem, struct_why=_struct_reason(table_location.other_struct(a), vol_token),
                     candidate_blocked=problem, force=False, force_failed=bool(e["force"]),
                     place_accepted=False, suspect=True)
        if a.get("_placement_problem"):
            why = a["_placement_problem"]
            e.update(hint=why, candidate_blocked=why, placement_problem=why, was="", place_accepted=False,
                     review_place=a.get("_review_place") or "",
                     force=False, force_failed=bool(e["force"]), attachments=[], suspect=True)
            plan.append(e)
            continue
        if a.get("_needs_volume_text"):
            e.update(hint=f"Укажите отдельный текст «Стало» для тома {vol_token} в «Ответах». "
                          "Общий текст в этот том не перенесён.",
                     force=False, force_failed=bool(e["force"]), attachments=[], suspect=True)
            plan.append(e)
            continue
        from .answer_changes import unsafe_replacement
        from .formula_guard import loss as formula_loss
        if shall and not a.get("no_change") and (why := formula_loss(was, shall)):
            # Сохраняем и прежнюю причину ручной сверки. Отметка специалиста
            # о месте вставки не разрешает потерю части выражения.
            e["_formula_problem"] = why
            e.update(force=False, force_failed=bool(e["force"]), suspect=True)
        if "=" in shall:
            from .calculation_guard import excerpts
            e["_calculation_sources"] = excerpts(a, vol_token)
        from .quote_location import ambiguous, joined_text
        if shall and (mismatch := unsafe_replacement(a, vol_token, was, shall, defer_formula=True)
                      or ambiguous(a, lambda: joined_text(ix), project)):
            from ..pipeline.legacy_destination import display_location
            e["location"] = display_location(a, e["location"])
            e.update(hint="Сверьте ответ с правкой. Нужно " + mismatch, force=False,
                     force_failed=bool(e["force"]), suspect=True)
            plan.append(e)
            continue
        if not shall or a.get("no_change") or _same_text(was, shall):
            if e.get("_formula_problem"):
                plan.append(e)
                continue
            if not shall and (a.get("_manual_clear") or "edit_shall" in manual):
                e["hint"] = "Специалист очистил поле «Стало». Проверьте, нужна ли правка в этом томе."
                plan.append(e)
                continue
            # нет текста правки / «стало» = «было»
            e["mode"] = "skip"
            if shall and e["filled"] and not e["filled_reviewed"]:
                # v0.59b, Т14а, п.4 (6.1 №11, 6.2 №36): ИИ лишь заменил значения тома заглушками, программа вернула их —
                # «стало» совпало с томом. Это не «менять нечего», а пустая правка ИИ: причина об этом в перечне,
                # ТАБЛИЦЕ и выноске PDF («⚠ ПРАВКА НЕ СОСТАВЛЕНА»), не только в «Ответах»
                e["filled_skip"] = True
                e["hint"] = FILLED_SKIP_HINT
            else:
                e["hint"] = "нет текста правки («стало»)" if not shall else "«стало» совпадает с «было» — менять нечего"
            plan.append(e)
            continue
        if a.get("inactive_sources"):
            e["hint"] = ("Источник отключён во вкладке «Версии документов». "
                         "Перепроверьте ответ по актуальной редакции: " + ", ".join(a["inactive_sources"]))
            e["inactive_sources"] = a["inactive_sources"]
            plan.append(e)
            continue
        _cf = _answer_checks_failed(a)
        if _cf:
            # v0.63, круг 7: защитная проверка этого ответа при перепроверке не выполнена (сбой программы) — «чистым» он
            # не считается: правка только вручную, во всех томах, и по отметке «Проверено — внести» (см. _force_one)
            e["suspect"] = True
            e["checks_failed"] = _cf
            e["hint"] = _checks_hint(_cf)
            plan.append(e)
            continue
        _fs = foreign_script(shall)
        if _fs:
            # v0.62, аудит B-12: посторонние письменности в тексте ИИ (арабское слово в №63 примера) — не в том
            e["hint"] = "в «стало» посторонние символы (" + "; ".join(_fs[:2]) + ") — проверить текст и внести вручную"
            plan.append(e)
            continue
        # Т13, п.5: заглушка на месте значения из тома («РОСС RU.CG04.H00023» → «<номер сертификата>», «от 28.02.2019
        # № 206» → «от <дата> № <номер>») — никогда не вносится автоматически, и не только при расчётном замечании.
        # Признак перепроверки ответов (shall_placeholder_wipes) — если он есть, тоже
        _ph = placeholder_wipes(was, shall) or [str(x) for x in (a.get("shall_placeholder_wipes") or [])
                                                if isinstance(x, str) and x.strip()]
        # v0.59b, Т14а, п.2 (6.1 №23): значение «было», которое программа вернула в «стало» (filled_values), затёртым
        # не считается — оставшиеся заглушки относятся к другому месту текста
        _ph = _wipes_not_filled(_ph, was, shall, e["filled"])
        # v0.59c, Т14в (6.1 №11): подпись затирания — та же, что в поле ответа (volumes.answer_wipes сверяет значение со
        # страницей места: «4.6 (на месте правки, стр. 29; в «было» ИИ — «4.70» со стр. 35)»), чтобы перечень, PDF,
        # КОРР и ТАБЛИЦА не называли «значением из тома» то, чего на месте правки нет
        _ph = [_wipe_label(x, a.get("shall_placeholder_wipes")) for x in _ph]
        if _ph:
            e["placeholder_wipes"] = _ph
            e["hint"] = ("заглушка вместо значения из тома: " + "; ".join(_ph[:4]) + " — заполнить значениями и внести "
                         "вручную" + (" (расчётное замечание — см. «Задание расчётчику»)"
                                      if calc_task_real(e["calc_task"]) else ""))
            plan.append(e)
            continue
        if problem:
            plan.append(e)
            continue
        if calc_task_real(e["calc_task"]) and (re.search(r"<[^<>\n]{2,80}>", shall) or _CALC_FIELD_RX.search(shall)):
            # расчётная правка с полями «<высота_5503>» / «____» — внести после расчёта (ревью кода Т7:
            # поля «<…>» уходили вручную с неверной причиной «не текст правки»)
            e["hint"] = "расчётная правка: шаблон с полями для значений — внести после расчёта (см. «Задание расчётчику»)"
            plan.append(e)
            continue
        stamp = _stamp_text(shall)
        if stamp:
            # Т8, A1(б): штамп/колонтитул листа PDF-конверсии в «стало» (6.x №71: «717/14/15-П-1/ООС Лист 11 Изм
            # Кол.уч…») — не текст тома, в тело не вносится вообще. Проверка R3: после штампа идёт сама правка
            # («Приложение А Список сокращений …») — она остаётся «стало» строки (перечень, «_РУЧНЫЕ_ПРАВКИ», PDF), штамп убран
            e["stamp"] = stamp
            rest = _strip_stamp(shall)
            if len(_norm(rest)) >= 15:
                e["shall"] = rest
                e["stamp_removed"] = True
                e["hint"] = (f"в «стало» штамп/колонтитул листа («{stamp[:50]}») — это не текст тома: штамп убран, "
                             f"текст правки («{rest[:60]}…») проверить и внести вручную")
            else:
                e["hint"] = (f"в «стало» штамп/колонтитул листа («{stamp[:50]}») — это не текст тома: правку составить и "
                             f"внести вручную")
            plan.append(e)
            continue
        meta = _META_RX.search(shall)
        if meta:
            # вместо текста правки — указание, что сделать («см. таблицу выше»,
            # «<значение по методике>», «(существующие строки…)»): в том не вносим
            e["hint"] = _meta_hint(meta.group(0))
            plan.append(e)
            continue
        # Т9: без отрицания («значения не уточнены»), обещания и прилагательного («уточнённые данные») — _done_claim;
        # фраза, которая дословно есть в «было» (текст самого тома), — не заявление (проверка X)
        was_n = _norm(was)
        claim = _done_claim(shall, was_n)
        if claim and not e["is_table"]:
            # «таблица 7.5 пересчитана», «значения уточнены» — заявление о сделанном, а не
            # текст правки (приёмка: 6.2 №48 внесла в том ложное «пересчитана»)
            e["hint"] = (f"в «стало» заявление о сделанном вместо самой правки: «{claim[:60]}» — "
                         f"пересчёт/таблицу выполнить и внести вручную")
            plan.append(e)
            continue
        claim2 = "" if e["is_table"] else claim_in_text(shall, calc=calc_task_real(e["calc_task"]), source=was)
        if claim2:
            # Т8, A1(а): «В разделе ПМООС (Том 6.2, п.5.7) добавлено…», «(том 6.1, п.5.7) уточняются…», «В приложение 6
            # включены…», «проведена оценка…» без результата, «Расчёт выполнен…» при расчётном замечании — это
            # заявление о работе, а не текст тома (через «Принять место» вставлялось в тело со «✓ вставлено»)
            e["hint"] = (f"в «стало» не текст тома, а заявление о сделанной работе или служебный текст: «{claim2[:70]}» — "
                         f"текст правки составить и внести вручную")
            plan.append(e)
            continue
        usable_captions = local_captions if local_table_reference(shall) else set()
        missing_tables = [v for v in table_warnings(a, text=shall, vol_token=vol_token)
                          if v not in usable_captions and not (
                              vol_token and v.endswith(f" (том {vol_token})")
                              and v.removesuffix(f" (том {vol_token})") in usable_captions)]
        if missing_tables:
            e["hint"] = ("Проверьте по оригиналу и внесите вручную. Требуется сверка: "
                         + "; ".join(missing_tables))
            plan.append(e)
            continue
        docs = _DOCS_CLAIM_RX.search(shall)
        if docs:
            # «договоры … заключены», «документы прилагаются», «лицензия получена» — утверждение о
            # документах, которых программа не видела (приёмка Т7, 6.3 №65: вместе с выдуманным
            # полигоном и ГРРО ушло в том заменой)
            e["hint"] = (f"в «стало» утверждение о документах: «{docs.group(0)[:70]}» — внести вручную после "
                         f"проверки самих документов")
            plan.append(e)
            continue
        # УКАЗАНИЕ ИСПОЛНИТЕЛЮ в «стало» («Пересчитать плату…; результат указать в таблице 7.5») —
        # не текст тома (приёмка Т7, 6.2 №48): такие предложения убираются из «стало» и уходят в
        # причину; если кроме них ничего нет — правка вручную
        shall_wo, instr = _strip_instructions(shall)
        if instr:
            if len(_norm(shall_wo)) < 30:
                mt_ = re.search(r"таблиц\w*\s*№?\s*(\d+(?:\.\d+)*)", loc + " " + shall, re.I)
                e["hint"] = (f"правка относится к таблице {mt_.group(1).rstrip('.')} — внести в таблицу вручную "
                             f"(в «стало» указание исполнителю: «{instr[0][:80]}»)" if mt_ else
                             "в «стало» только указание исполнителю, а не текст тома: «" + instr[0][:80] + "» — выполнить вручную")
                plan.append(e)
                continue
            shall = shall_wo
            e["shall"] = shall
            e["instr_removed"] = instr
            e["instr_note"] = "из «стало» убрано указание исполнителю (выполнить вручную): «" + "; ".join(i[:80] for i in instr) + "»"
        e["suspect"] = bool(e.get("suspect") or a.get("unsupported_requisites"))
        # перепроверка ответов (reverify) уже сверила «стало» со ВСЕЙ базой проекта — берём её
        # итог; иначе сверяем сами с «было», замечанием, источниками и томом
        if "unsupported_entities_shall" in a:
            # список общий на ответ (с правками по томам) — берём только то, что есть в ЭТОМ «стало» и чего нет
            # в заменяемом «было» (проверка 06.11, 6.2 №43: реальные реквизиты из самого «было» тома — «№ 13-3005/178»,
            # «№ 3209-85» — заменялись заглушками, потому что сверялись с «было» ответа, а не правки по тому)
            try:
                current = _review_links(shall, was, e["basis"], list(a.get("unsupported_entities_shall") or []),
                                        _PLAN_PROJECT.get("name", ""), e["remark"], swap_requisites(a, shall))
            except Exception as ex:  # noqa: BLE001
                e["hint"] = _write_check_failed(e, ex, "сверка нормативной ссылки")
                plan.append(e)
                continue
            novel = [x for x in current if _at_edit(str(x), shall, was)]
        else:
            try:
                novel = _novel_index(shall, was, e["basis"], ix, remark=e["remark"])
            except Exception as ex:  # noqa: BLE001 — защитная (круг 7): сторож упал — не «чисто», а вручную с причиной
                e["hint"] = _write_check_failed(e, ex, "план правок")
                plan.append(e)
                continue
        if B_LONG_LABEL in novel or B_LONG_LABEL in (a.get("unsupported_entities_shall") or []):
            # v0.62, R_B (R-07): предел сторожа сработал — реквизиты «стало» проверены не полностью: только вручную
            e["suspect"] = True
            e["hint"] = B_UNCHECKED_HINT
            plan.append(e)
            continue
        if novel:
            e["suspect"] = True
            # СТОРОЖ НОВИЗНЫ: сущности «стало», которых нет ни в «было», ни в замечании, ни в
            # источниках ответа, ни в остальной базе проекта. Три исхода (узел 3, Opus):
            # реквизиты и организации — обезвреживаются заглушкой «____ (уточнить)» и правка
            # идёт дальше; нормативы/статьи/названия документов — вручную с причиной
            # круг 3 (решение по R63-05): реквизит, который эксперт вписал сам или подтвердил («реквизит верен»),
            # не стирается; реквизит из текста ИИ без подтверждения — заглушка, как в main, что бы эксперт ни правил
            # в других словах поля
            sp = req_split(shall, novel, lambda x: _req_st(e, x))
            _req_keep(e, sp)
            remaining = sp["norm"]
            if sp["defuse"]:
                shall, defused, _r = _defuse_requisites(shall, sp["defuse"])
                e["shall"] = shall
                e["defused"] = defused
                e["via_note"] = "заглушки вместо неподтверждённых реквизитов: " + "; ".join(defused[:4])
            if remaining or sp["blocked"]:
                e["hint"] = "; ".join(x for x in (
                    ("в «стало» ссылки без источника: " + "; ".join(_ent_note(x) for x in remaining[:5]) +
                     " — проверить и внести вручную") if remaining else "",
                    _unconf_hint(sp["blocked"])) if x)
                plan.append(e)
                continue
        if a.get("already_in_volume"):
            e["mode"] = "skip"
            e["hint"] = "такой текст уже есть в томе — менять нечего"
            plan.append(e)
            continue
        if a.get("foreign_pk_values"):
            e["hint"] = "в «стало» показатель другого пускового комплекса: " + \
                        "; ".join(str(x) for x in a["foreign_pk_values"][:3])
            plan.append(e)
            continue
        _reqs_all = [str(x) for x in (a.get("unsupported_requisites") or [])] + swap_requisites(a, shall)
        if _reqs_all:
            e["suspect"] = True
            # реквизиты (№ … от …, организации), которых нет в источниках: обезвреживаем заглушкой
            # (узел 3); что обезвредить нельзя — вручную
            # то, что уже заменено заглушкой сторожем новизны, в текущем «стало» отсутствует
            _left = [str(x) for x in _reqs_all if str(x).strip() in shall]
            sp3 = req_split(shall, _left, lambda x: _req_st(e, x))
            _req_keep(e, sp3)
            remaining3 = sp3["norm"]
            if sp3["defuse"]:
                shall, defused3, _r = _defuse_requisites(shall, sp3["defuse"])
                e["shall"] = shall
                e["defused"] = list(e.get("defused") or []) + defused3
                e["via_note"] = "заглушки вместо неподтверждённых реквизитов: " + "; ".join((e.get("defused") or [])[:4])
            if remaining3 or sp3["blocked"]:
                e["hint"] = "; ".join(x for x in (
                    ("в «стало» реквизиты без источника: " + "; ".join(remaining3[:5]) + " — проверить и внести вручную")
                    if remaining3 else "", _unconf_hint(sp3["blocked"])) if x)
                plan.append(e)
                continue
        if calc_task_real(e["calc_task"]) and _CALC_FIELD_RX.search(shall):
            e["hint"] = "расчётная правка: шаблон с полями «____» — внести после расчёта (см. «Задание расчётчику»)"
            plan.append(e)
            continue
        if a.get("shall_unverified"):
            # «стало» с числами без источника при «Требуется…» — не вносить
            nums = "; ".join(str(x) for x in (a.get("unsupported_numbers") or [])[:8])
            e["hint"] = "«стало» содержит неподтверждённые числа" + (f": {nums}" if nums else "") + " (нужны данные)"
            plan.append(e)
            continue
        if calc_task_real(e["calc_task"]):
            # Т8, A1(в): РАСЧЁТНОЕ замечание — «стало» ИИ составил до расчёта (значения, «расчёт выполнен…»): ни
            # заменой, ни вставкой в том не вносится, даже без полей «<…>/____»
            e["hint"] = "расчётное замечание: «стало» внести после расчёта (см. «Задание расчётчику»)" + \
                _dry_place(ix, was, shall, remark, used)
            plan.append(e)
            continue
        if a.get("answer_overclaims"):
            # ответ сам помечен «ПРАВКА НЕ ЗАВЕРШЕНА» (заглушки, нет данных) — незавершённая правка в том не идёт
            # ни заменой, ни через принятое место (Т8: 6.2 №45, 6.3 №60 вставлялись «✓ вставлено»)
            md_ = request_text(a.get("missing_data"))
            e["hint"] = "ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»" + (f" (не хватает: {md_[:120]})" if md_ else "") + \
                " — дополнить и внести вручную" + _dry_place(ix, was, shall, remark, used)
            plan.append(e)
            continue
        _shared = [str(x) for x in (a.get("_shared_top") or [])]
        if _shared:
            # Т13, п.1: ОДНО верхнее «стало» без правок по томам уходит в тома разных пусковых комплексов (№5: текст
            # тома 6.1 с «I пусковой комплекс — ПК 0+00 — ПК 73+00» встал в тома 6.2 и 6.3) — если в нём есть то, что
            # зависит от ПК (ПК, пикетаж, протяжённость, численность, срок), в тома автоматически не вносится
            dep = _pk_dependent(shall)
            if dep:
                e["hint"] = (f"одно «стало» на тома разных пусковых комплексов ({', '.join(_shared)}) с данными, "
                             f"зависящими от ПК ({'; '.join(dep[:4])}) — составьте правку для каждого тома (своего ПК) и "
                             f"внесите вручную")
                plan.append(e)
                continue
        cosm = _cosmetic_only(was, shall, remark)
        if cosm:
            # Т13, п.6 (6.1 №16): «стало» меняет 1–2 слова без новых сведений, а замечание требует обоснования/расчёта
            e["hint"] = cosm + _dry_place(ix, was, shall, remark, used)
            plan.append(e)
            continue
        if e["filled"] and not e["force"] and not e["filled_reviewed"]:
            # v0.59, п.3: заглушки ИИ программа заполнила значениями из «было»/источников — это её догадка о месте
            # значения; автоматически не вносится, пока эксперт не проверит и не отметит «Проверено — внести».
            # v0.59c, Т14в, п.4: «стало», которое правил сам эксперт (expert_fields), — проверено: обычный путь
            e["hint"] = _filled_hint(e["filled"]) + _dry_place(ix, was, shall, remark, used)
            plan.append(e)
            continue
        if e.get("defused") or e.get("kept_reqs") or e.get("confirmed_reqs"):
            # v0.63 (B, п. 2) и круг 3 (решение по R63-05): правка с реквизитом, которого нет в загруженных документах, в том
            # автоматически не вносится. Заглушка программы (реквизит ИИ без подтверждения) — причина называет её и
            # говорит, что делать; реквизит, вписанный или подтверждённый экспертом, не стёрт — нужна отметка «внести»
            e["hint"] = "; ".join(x for x in (
                ("в «стало» остались заглушки: " + defused_reason(["____ (уточнить)"], e["defused"]) + f" — {B_DEFUSED_ADVICE}")
                if e.get("defused") else "", _kept_hint(e, advice=True)) if x) + _dry_place(ix, was, shall, remark, used)
            plan.append(e)
            continue
        # Т8, A6: неподтверждённые числа ответа, которые есть в ЭТОМ «стало» (6.2 №42: «500 м», «27 км» — адрес
        # полигона реален, замену не блокируем, но в перечне и PDF — «⚠ проверить числа»)
        e["unsup_numbers"] = _unsup_nums_in(a.get("unsupported_numbers"), shall)
        # Т8, A1(б): можно ли предлагать кандидата места (все три ветки ниже); Т13, п.3: и не по адресу замечания
        loc_why = e["loc_why"]
        cb = _candidate_block(a, e, shall) or loc_why
        # заголовки пунктов/таблиц из «где править» — В ТЕЛЕ тома (не в составе
        # проекта и не в оглавлении); окно поиска — сам пункт (до 400 строк)
        hints = _loc_hints(loc)
        heads_all = [(h, ix.find_heading(h, kind), kind) for kind, h in hints]
        # окно поиска «было» — любой найденный пункт/таблица; ЯКОРЬ ВСТАВКИ — только
        # заголовок пункта с составным номером: под заголовок главы («раздел 5») и
        # к подписи таблицы текст не вставляется (18.09: «5.1.13 …» легло под «5.
        # ВОЗДЕЙСТВИЕ…», текст — между «Таблица 1.1.» и её названием) → вручную
        heads = [(h, hi_) for h, hi_, _k in heads_all if hi_ >= 0]
        insert_heads = [(h, hi_) for h, hi_, kind in heads_all if hi_ >= 0 and kind == "item" and "." in h]
        table_hits = [h for h, hi_, kind in heads_all if hi_ >= 0 and kind == "table"]
        if a.get("location_mismatch"):
            # место из ответа не сходится с замечанием (чужой том/раздел) —
            # по заголовку НЕ ставим; остаётся только дословное «было»
            heads = []
            insert_heads = []
            _lv = ", ".join(sorted(_volume_tokens(loc))) or "другой том"
            e["hint"] = (f"место в ответе не соответствует замечанию: правка адресована в том {_lv} — "
                         f"в этот том ООС автоматически не вносится")
        elif loc_why:
            # Т13, п.3: пункт/таблица из ответа — не адрес замечания: по заголовку из ответа не ищем и не вставляем
            heads = []
            insert_heads = []
        i, k, s, via = -1, 0, 0.0, ""
        near = None
        if was:
            # 1) «было» внутри нужного пункта — самое надёжное место
            for h, hi_ in heads:
                i2, k2, s2 = ix.find(was, used, hi_, min(len(ix.pars), hi_ + 400))
                if s2 >= REPLACE_MIN_SCORE and s2 > s:
                    i, k, s, via = i2, k2, s2, f"«было» в п. {h}"
                elif s2 >= 0.50 and (near is None or s2 > near[2]):
                    near = (i2, k2, s2)
            # 2) по всему тому — только при УВЕРЕННОМ сходстве (замена); при
            #    среднем 0.45–0.55 — вставка после найденного места. Ниже 0.45
            #    в чужой текст не лезем (05.09: 0.35 давало «куда попало»)
            if i < 0:
                i2, k2, s2 = ix.find(was, used)
                if s2 >= REPLACE_MIN_SCORE:
                    i, k, s, via = i2, k2, s2, "«было» найдено в томе"
                elif s2 >= 0.50 and (near is None or s2 > near[2]):
                    near = (i2, k2, s2)
        if i >= 0 and loc_why:
            # Т13, п.3 (6.1 №6: «82 человека» легли в п. 4.1.1 о водоснабжении, а в п. 1 и п. 5.1 — адресе замечания —
            # осталось «66 человек»): «было» найдено, но место не то, на которое указывает замечание
            _sec = _section_of(ix, i)
            e["hint"] = (f"{loc_why}; «было» найдено в томе: {_sec + ' ' if _sec else ''}"
                         f"«{decode_garbled(' '.join(ix.text[i:i + k]))[:100]}»")
            i = -1
            near = None
        if i >= 0:
            i, k, kept = _trim_window(ix, i, k, was, used)
            found0 = decode_garbled("\n".join(ix.text[i:i + k]))
            kept_h = decode_garbled(" ".join(ix.text[j] for j in kept))
            # Т13: чужой ПК (п.1), заголовок пункта внутри «стало» (п.4), повтор текста тома (п.4), добавление на другую
            # тему вместо замены (п.4), норматив/реквизит без подтверждения (проверка)
            bad = _unsafe_replace(ix, i, k, was) or _off_topic(ix, i, k, was, remark) \
                or _list_boundary(ix, i, k, was) or _loses_info(was, shall) or _loses_terms(was, shall) \
                or _orphan_tail(ix, i, k, was) or _list_to_paragraph(ix, i, k, shall) or _loses_fkko(was, shall) \
                or _dup_below(ix, i, k, shall) or _stale_near_window(ix, i, k, shall) \
                or _eats_caption(ix, i, k, shall) \
                or _foreign_pk_reason(ix, found0, shall, own_pk) or _heading_reason(shall, kept_h) \
                or _dup_elsewhere(ix, i, k, kept, was, shall) or _new_topic_addition(ix, i, k, was, shall) \
                or _unconfirmed_refs(shall, was, e["basis"])
            if bad:
                # замена небезопасна (фрагмент таблицы / окно заметно больше «было») —
                # в ручной раздел с найденным местом
                e["hint"] = (f"{bad}; найденное место: «"
                             f"{decode_garbled(' '.join(ix.text[i:i + k]))[:120]}»")
                i = -1
                near = None
        extra: list[dict] = []
        similar: list[dict] = []
        if i >= 0:
            # Т8, A11: ТА ЖЕ фраза «было» в томе ещё раз (6.1 №7: «Категория земель размещения трассы…» в п. 1 и
            # в п. 2.1.4) — заменялось одно вхождение, второе оставалось старым (в томе противоречие), а PDF-выноска
            # стояла у другого. Теперь — все вхождения, каждое через те же защиты; не проходит хоть одно — вручную
            # Т9 (ревизия кода, критично): доп. вхождение — только ТА ЖЕ фраза (текст цитаты в окне совпадает с «было»
            # или с первым местом после нормализации, с проверкой чисел и знаков — _same_text).
            # Раньше брался любой абзац со сходством ≥ 0,80: «…площадью 14,8 га…» (0,94) заменялся «стало» с «12,5 га»,
            # а финал-проверка писала «✓ заменено во всех местах». Похожий, но не тот же текст не заменяется — в перечне
            # и PDF «⚠ похожий текст есть ещё в п. …, сверьте»
            excl = set(used) | set(range(i, i + k)) | set(kept)
            bad_x = ""
            main_core = _occ_core(ix, i, k, was)
            for _ in range(6):
                i8, k8, s8 = ix.find(was, excl)
                if i8 < 0 or s8 < REPLACE_MIN_SCORE:
                    break
                i8, k8, kept8 = _trim_window(ix, i8, k8, was, excl)
                excl |= set(range(i8, i8 + k8)) | set(kept8)
                core8 = _occ_core(ix, i8, k8, was)
                if not (_same_text(core8, was) or (main_core and _same_text(core8, main_core))):
                    # В почти дословном повторе есть дополнительная охраняемая
                    # категория. Не потерять её даже при отказе от второй замены.
                    if s8 >= 0.97 and (loss := _loses_terms(core8, shall)):
                        bad_x = loss
                        extra.append({"idx": i8, "k": k8})
                        break
                    similar.append({"idx": i8, "k": k8, "score": round(s8, 2), "section": _section_of(ix, i8),
                                    "par_text": decode_garbled(" ".join(ix.text[i8:i8 + k8]))[:200]})
                    continue
                # те же защиты, что у первого места (Т9: потеря сведений/охраняемых категорий/кодов ФККО — по тексту
                # САМОГО этого места тома)
                w8 = core8 or was
                b8 = _unsafe_replace(ix, i8, k8, was) or _off_topic(ix, i8, k8, was, remark) \
                    or _list_boundary(ix, i8, k8, was) or _loses_info(w8, shall) or _loses_terms(w8, shall) \
                    or _orphan_tail(ix, i8, k8, was) or _list_to_paragraph(ix, i8, k8, shall) \
                    or _loses_fkko(w8, shall) or _dup_below(ix, i8, k8, shall) \
                    or _stale_near_window(ix, i8, k8, shall) or _eats_caption(ix, i8, k8, shall) \
                    or _foreign_pk_reason(ix, decode_garbled("\n".join(ix.text[i8:i8 + k8])), shall, own_pk) \
                    or _heading_reason(shall, decode_garbled(" ".join(ix.text[j] for j in kept8)))
                extra.append({"idx": i8, "k": k8, "score": round(s8, 2), "section": _section_of(ix, i8),
                              "kept_heading": decode_garbled(" ".join(ix.text[j] for j in kept8)),
                              "par_text": decode_garbled(" ".join(ix.text[i8:i8 + k8]))[:200],
                              "found_text": decode_garbled("\n".join(ix.text[i8:i8 + k8]))[:3000],
                              "keep_lines": _keep_lines(ix, i8, k8)})
                if b8 and not bad_x:
                    bad_x = f"{b8} (место «{decode_garbled(' '.join(ix.text[i8:i8 + k8]))[:80]}»)"
            if bad_x:
                e["hint"] = (f"фраза «было» встречается в томе {1 + len(extra)} раз: «{decode_garbled(was)[:80]}» — "
                             f"внести во всех местах вручную ({bad_x})")
                e["occurrences"] = 1 + len(extra)          # PDF: выноска у каждого места
                i = -1
                near = None
                extra = []
        if i >= 0:
            # Т13, п.3: «стало» меняет значение из «было» («66 человек» → «82 человека»), а прежнее значение с тем же
            # смыслом стоит в томе ещё где-то, кроме мест этой правки, — замена оставила бы в томе два значения
            _wins = [(i, k)] + [(x["idx"], x["k"]) for x in extra] + [(j, 1) for j in kept]
            stale = _old_value_elsewhere(ix, _wins, main_core or was, shall)
            if stale:
                e["hint"] = (f"{stale}; найденное место: «{decode_garbled(' '.join(ix.text[i:i + k]))[:100]}»")
                if extra:
                    e["occurrences"] = 1 + len(extra)
                i = -1
                near = None
                extra = []
        if i >= 0:
            used.update(range(i, i + k))
            used.update(kept)
            for x in extra:
                used.update(range(x["idx"], x["idx"] + x["k"]))
            if e["place_accepted"]:
                via = (via + " " if via else "") + "(место принято экспертом)"
            e.update(mode="replace", idx=i, k=k, score=round(s, 2), via=via, _kept=list(kept),
                     kept_heading=decode_garbled(" ".join(ix.text[j] for j in kept)),
                     par_text=decode_garbled(" ".join(ix.text[i:i + k]))[:200],
                     found_text=decode_garbled("\n".join(ix.text[i:i + k]))[:3000],
                     keep_lines=_keep_lines(ix, i, k), section=_section_of(ix, i))
            if extra:
                e["extra"] = extra
                e["via"] = (via + "; " if via else "") + f"фраза встречается в томе {1 + len(extra)} раз — заменены все"
            if similar:
                # Т9: похожий, но не тот же текст (другие числа/слова) — не заменён; эксперт сверяет сам
                e["similar_places"] = similar
        elif near:
            # похожее место есть, но не дословно: вставка «рядом» оставляла старый
            # абзац (противоречия 66/82 чел. — тестировщик №3) → вручную с подсказкой
            i2, k2, s2 = near
            cand = decode_garbled(" ".join(ix.text[i2:i2 + k2])).strip()
            # v0.62 (аудит, C-03): цитата стоит в томе дословно, но длиннее окна поиска (таблица по ячейкам) — так и
            # сказать; «похожее место» (обрывок той же таблицы) кандидатом не предлагается
            _ww = _whole_was_reason(ix, was)
            if _ww and not e.get("hint"):
                e["hint"] = _ww
            if not e.get("hint"):
                e["hint"] = ("цитата «было» найдена в томе не дословно — сверьте место: "
                             f"«{cand[:120]}»")
            # УЗЕЛ 1 (dex 7/7 = Opus): кандидат места — эксперт принимает его кнопкой «Принять
            # место», текст абзаца становится «было», и правка вносится заменой (все защиты
            # — таблица, список, потеря сведений, выдумки — остаются). Т8, A1(б): не для незавершённых,
            # расчётных, без документов/источников и со служебным текстом в «стало»
            # Т8, Б-Т8-3: кандидат — не ниже 0,60 и не через подпись таблицы/заголовок/штамп (6.2 №30: 58 % и подпись
            # табл. 3.2 в окне); сходство уходит в preview — интерфейс показывает его у кнопки
            svc = _window_service(ix, i2, k2, shall)
            if not _ww and not _unsafe_replace(ix, i2, k2, cand) and s2 >= CANDIDATE_MIN_SCORE:
                if not cb and not svc:
                    from ..quote_values import excerpt_difference
                    # При принятии заменяется весь кандидат, а не только совпавшее начало.
                    cb = excerpt_difference(decode_garbled(was), cand)
                if cb:
                    e["candidate_blocked"] = cb
                elif svc:
                    e["candidate_blocked"] = f"найденное место захватывает {svc} — место указать вручную"
                else:
                    e["candidate"] = _candidate(cand[:3000], s2, e)
        elif was:
            # «было» есть, но в томе не найдено — под заголовок НЕ вставляем
            # (старый текст остался бы рядом с новым): в ручное размещение
            pass
        else:
            # 3) сразу после заголовка нужного пункта/таблицы (в теле тома) —
            #    только для ДОБАВЛЯЕМОГО текста (без «было»)
            for h, hi_ in insert_heads:
                # в названном пункте уже есть почти такое же предложение (приёмка, рек. 10):
                # ≥ 0,97 — правка уже в томе (пропуск); 0,85–0,97 — это и есть «было» → замена
                i6, k6, s6 = ix.find(shall, used, hi_, min(len(ix.pars), hi_ + 400))
                if s6 >= 0.97:
                    e.update(mode="skip", hint=f"такой текст уже есть в п. {h} — менять нечего")
                    break
                if s6 >= 0.85 and not _unsafe_replace(ix, i6, k6, shall):
                    # те же защиты, что у основной замены (приёмка Т7, 6.3 №52: окно захватило
                    # заголовок «2.1.4. Характер землепользования…» и оборвалось на «транс-», в томе
                    # пропал заголовок и осталась сирота «порта.»)
                    i6, k6, kept6 = _trim_window(ix, i6, k6, shall, used)
                    found = decode_garbled(" ".join(ix.text[i6:i6 + k6]))
                    bad6 = _unsafe_replace(ix, i6, k6, found) or _off_topic(ix, i6, k6, found, remark) \
                        or _list_boundary(ix, i6, k6, found) or _loses_info(found, shall) or _loses_terms(found, shall) \
                        or _orphan_tail(ix, i6, k6) or _list_to_paragraph(ix, i6, k6, shall) or _loses_fkko(found, shall) \
                        or _dup_below(ix, i6, k6, shall) or _stale_near_window(ix, i6, k6, shall) \
                        or _eats_caption(ix, i6, k6, shall) \
                        or _foreign_pk_reason(ix, decode_garbled("\n".join(ix.text[i6:i6 + k6])), shall, own_pk) \
                        or _heading_reason(shall, decode_garbled(" ".join(ix.text[j] for j in kept6))) \
                        or _dup_elsewhere(ix, i6, k6, kept6, found, shall) \
                        or _old_value_elsewhere(ix, [(i6, k6)] + [(j, 1) for j in kept6], found, shall) \
                        or _unconfirmed_refs(shall, found, e["basis"])
                    if bad6:
                        e["hint"] = f"{bad6}; похожее место в п. {h}: «{found[:120]}»"
                        break
                    used.update(range(i6, i6 + k6))
                    used.update(kept6)
                    e.update(mode="replace", idx=i6, k=k6, score=round(s6, 2), was=found, _kept=list(kept6),
                             via=f"в п. {h} найдено предложение, которое правка уточняет",
                             kept_heading=decode_garbled(" ".join(ix.text[j] for j in kept6)),
                             par_text=found[:200], found_text=decode_garbled("\n".join(ix.text[i6:i6 + k6]))[:3000],
                             keep_lines=_keep_lines(ix, i6, k6))
                    break
            if e["mode"] != "manual":
                plan.append(e)
                continue
            mt = re.match(r"^\s*таблица\s*№?\s*(\d+(?:\.\d+)*)", shall, re.I)
            if mt and ix.find_heading(mt.group(1).rstrip("."), "table") >= 0:
                # «стало» — таблица, которая в томе УЖЕ ЕСТЬ: вставка дала бы дубль
                insert_heads = []
                e["hint"] = f"таблица {mt.group(1)} в томе уже есть — заменить её содержимое вручную"
            elif not insert_heads and table_hits:
                e["hint"] = f"правка относится к таблице {table_hits[0]} — внести в таблицу вручную"
            if not e.get("candidate") and insert_heads and not a.get("location_mismatch"):
                h0, hi0 = insert_heads[0]
                i7, k7, s7 = ix.find(shall, used, hi0, min(len(ix.pars), hi0 + 400))
                if CANDIDATE_MIN_SCORE <= s7 < 0.85 and not _unsafe_replace(ix, i7, k7, shall):
                    svc7 = _window_service(ix, i7, k7, shall)
                    if cb:
                        e["candidate_blocked"] = cb
                    elif svc7:
                        e["candidate_blocked"] = f"похожее место в п. {h0} захватывает {svc7} — место указать вручную"
                    else:
                        e["candidate"] = _candidate(decode_garbled(" ".join(ix.text[i7:i7 + k7])).strip()[:1500],
                                                    s7, e, note=f"похожее предложение в п. {h0}")
            accepted_ins = str(a.get("_insert_after") or "").strip()
            if accepted_ins and cb:
                # место принято экспертом раньше, но содержание правки в том не готово (Т8, A1(б))
                e["hint"] = f"место «после заголовка п. {accepted_ins}» принято экспертом, но {cb} — внести вручную"
                accepted_ins = ""
            ins_heads = insert_heads if (insert_on and not cb) else \
                [(h, hi_) for h, hi_ in insert_heads if accepted_ins and h == accepted_ins]
            if ins_heads:
                # Т13, п.1/п.4: вставка с данными другого ПК или со строкой-заголовком пункта внутри — вручную
                why_i = _foreign_pk_reason(ix, "", shall, own_pk) or _heading_reason(shall, "", insert=True)
                if why_i:
                    e["hint"] = why_i
                    ins_heads = []
            if not insert_on and insert_heads and not ins_heads and not e.get("hint"):
                e["hint"] = (f"добавление в п. {insert_heads[0][0]} — внести вручную (авто-вставка под заголовок "
                             f"выключена: оставляет старый текст пункта рядом с новым)")
                # эксперт может сам разрешить вставку после заголовка кнопкой «Принять место» (содержание правки
                # прошло проверки: числа, ссылки, заявления, указания; Т8, A1(б) — и не расчётное, не незавершённое,
                # без документов и служебного текста)
                if not e.get("candidate") and not a.get("location_mismatch"):
                    if cb:
                        e["candidate_blocked"] = cb
                    else:
                        h0, hi0 = insert_heads[0]
                        end0 = ix.heading_end(hi0)
                        ctx0 = decode_garbled(" ".join(ix.text[hi0:min(len(ix.text), end0 + 4)])).strip()
                        e["candidate"] = {"text": ctx0[:1500], "score": 1.0, "mode": "insert", "heading": h0,
                                          "note": f"вставить после заголовка п. {h0}"}
            for h, hi_ in ins_heads:
                end_ = ix.heading_end(hi_)
                if hi_ not in used and end_ not in used:
                    if accepted_ins:
                        e["place_accepted"] = True          # Т8, Б-Т8-3: без «✓» — проверить текст
                    e.update(mode="insert", idx=end_, k=1,
                             via=(f"после заголовка п. {h} (место принято экспертом)" if accepted_ins else f"после заголовка п. {h}"),
                             par_text=decode_garbled(" ".join(ix.text[hi_:end_ + 1]))[:160])
                    used.update(range(hi_, end_ + 1))
                    break
            # 4) ПО ТЕМЕ: раздел тома, чей заголовок совпадает со значимыми
            #    словами «где править» + замечания (в PDF-конверсиях номеров
            #    пунктов нет — только названия). Внутри раздела ещё раз ищем
            #    «было»/цитату замечания (порог ниже: область уже верная);
            #    иначе — сразу после заголовка раздела.
            if e["mode"] == "manual" and not e.get("hint"):
                import re as _re2
                # название раздела/таблицы в кавычках из «где править» —
                # самый точный ориентир, пробуем его первым
                quoted = " ".join(_re2.findall(r"[«\"„]([^»\"“]{4,80})[»\"“]", loc))
                ti = -1
                explicit = False      # раздел НАЗВАН в «где править» (в кавычках)
                if quoted:
                    ti, tend, ts, ttitle = ix.find_topic_heading(_sig_words(quoted), strict=True)
                    explicit = ti >= 0
                if ti < 0:
                    topic = _sig_words(loc) | _sig_words(remark)
                    ti, tend, ts, ttitle = ix.find_topic_heading(topic)
                if ti >= 0:
                    placed = False
                    if was:
                        i4, k4, s4 = ix.find(was, used, ti, tend)
                        if s4 >= REPLACE_MIN_SCORE or (insert_on and s4 >= 0.40):
                            used.update(range(i4, i4 + k4))
                            e.update(mode="replace" if s4 >= REPLACE_MIN_SCORE else "insert",
                                     idx=i4 if s4 >= REPLACE_MIN_SCORE else i4 + k4 - 1,
                                     k=k4 if s4 >= REPLACE_MIN_SCORE else 1, score=round(s4, 2),
                                     via=f"«было» в разделе «{ttitle[:40]}»",
                                     par_text=decode_garbled(" ".join(ix.text[i4:i4 + k4]))[:160])
                            placed = True
                    if not placed and remark and insert_on and not cb:
                        i5, k5, s5 = ix.find(remark, used, ti, tend)
                        if s5 >= 0.40:
                            used.update(range(i5, i5 + k5))
                            e.update(mode="insert", idx=ix.sentence_end(i5 + k5 - 1), k=1, score=round(s5, 2),
                                     via=f"цитата замечания в разделе «{ttitle[:40]}»",
                                     par_text=decode_garbled(" ".join(ix.text[i5:i5 + k5]))[:160])
                            placed = True
                    if not placed and ti not in used and insert_on and not cb and (explicit or not STRICT_PLACEMENT):
                        # после заголовка раздела: если раздел НАЗВАН в «где
                        # править» — это явный якорь; угадывание «по теме» без
                        # подтверждения цитатой ОТКЛЮЧЕНО (08.09.2026: «опять
                        # куда попало») — такие правки идут в раздел ручного
                        # размещения с указанием раздела-кандидата
                        used.add(ti)
                        e.update(mode="insert", idx=ti, k=1, score=round(ts, 2),
                                 via=(f"в раздел «{ttitle[:40]}» (назван в «где править»)"
                                      if explicit else f"в раздел «{ttitle[:40]}» (по теме)"),
                                 par_text=ttitle)
                    elif not placed:
                        e["hint"] = (f"добавление в раздел «{ttitle[:60]}» — внести вручную (авто-вставка выключена)"
                                     if explicit else f"вероятный раздел: «{ttitle[:60]}»")
            # 5) по ТЕКСТУ ЗАМЕЧАНИЯ по всему тому — только при высоком сходстве
            if e["mode"] == "manual" and remark and not e.get("hint") and insert_on and not cb:
                i3, k3, s3 = ix.find(remark, used)
                if s3 >= 0.50:
                    last = ix.sentence_end(i3 + k3 - 1)
                    used.update(range(i3, last + 1))
                    e.update(mode="insert", idx=last, k=1, score=round(s3, 2),
                             via="по цитате из замечания",
                             par_text=decode_garbled(" ".join(ix.text[i3:i3 + k3]))[:160])
        if e["mode"] == "manual" and not e.get("hint"):
            # причина есть у КАЖДОЙ ручной строки (приёмка: у 6 строк причины не было)
            e["hint"] = ((_whole_was_reason(ix, was) or "дословная цитата «было» в томе не найдена") if was else
                         "в ответе нет цитаты «было», а заголовок пункта из «где править» в томе не найден")
        plan.append(e)
    # v0.59, п.2: строки тома, которые занимает правка с отметкой «Проверено — внести», — если проверка противоречий
    # (_mark_related) уведёт её вручную, по решению эксперта она встанет на то же место (иначе оно числилось бы занятым)
    for e in plan:
        if e.get("force") and _plan_windows(e):
            own: set[int] = set(e.get("_kept") or [])
            for i_, k_ in _plan_windows(e):
                own.update(range(i_, i_ + k_))
            e["_own"] = sorted(own)
    for e in plan:
        _struct_to_hint(e, demote=True)       # v0.62 (A-03/A-04): до отметок эксперта — по ним строка может встать
    _more_reasons(plan, ix, own_pk, occupied)
    eligible = [e for e in plan if e["number"] not in unconfirmed]
    _mark_related(eligible, ix)
    _force_rows(eligible, ix, own_pk, occupied)
    for e in plan:
        # Из прежней отметки берём диагностику (в частности, неподтверждённые
        # реквизиты), но не разрешение занять абзац или заменить текст.
        if e["number"] in unconfirmed and e.get("force"):
            _force_rows([e], ix, own_pk, set())
        _check_destination_section(e, ix)
        _check_manual_destination(e, ix)
        _check_word_site(e, ix)
        if e.get("_formula_problem") and e["mode"] != "manual":
            e.update(mode="manual", forced=False, hint="", extra=[], idx=-1, k=0)
        # Сначала собираем все прежние причины, включая неподтверждённые
        # реквизиты. Старая отметка и совпадение «Было» не доказывают «Стало».
        if why := unconfirmed.get(e["number"]):
            e.update(mode="manual", idx=-1, k=0, extra=[], place_accepted=False,
                     force_failed=bool(e.get("force_failed") or e.get("force") or e.get("forced")),
                     forced=False, force=False, suspect=True, candidate_blocked=why,
                     hint=" ".join(filter(None, (e.get("hint"), why))))
            e.pop("candidate", None)
        if e["mode"] == "replace":
            _prepare_replacement(ix, e)
        lw = (e.get("loc_why") or "").split(" — в том автоматически")[0]
        h0 = e.get("hint") or ""
        if e["mode"] == "manual" and lw and lw not in h0 and "не соответствует замечанию" not in h0:
            # Т13, п.7: «место правки не совпадает с адресом замечания» — во всех документах (было только в Ответах и
            # ТАБЛИЦЕ: у ручных по другой причине в перечне, PDF и «_РУЧНЫХ_ПРАВКАХ» его не было)
            e["hint"] = (h0.rstrip("; ") + "; " if h0 else "") + lw
        _struct_to_hint(e)
        if e["mode"] == "manual" and e.get("filled") and not e.get("filled_reviewed") \
                and not _has_reason(e.get("hint") or "", FILLED_REASON):
            # v0.59, п.3: подставленные значения — причина и у строки, ушедшей вручную по другой причине
            # (v0.59c, Т14в, п.4: не у «стало», которое правил эксперт, — оно проверено)
            h0 = (e.get("hint") or "").rstrip("; ")
            e["hint"] = (h0 + "; " if h0 else "") + _filled_hint(
                e["filled"], forced=bool(e.get("force") or e.get("table_address_note")))
        if e["mode"] == "manual" and e.get("defused") and "вместо неподтверждённых реквизитов" not in (e.get("hint") or ""):
            # проверка v0.63 (R63-04): строка ушла вручную по ДРУГОЙ причине (ссылки без источника, расчётная правка…), а
            # в её «стало» программа поставила заглушку: в ручном файле, выноске PDF и финал-проверке стояло «… ____
            # (уточнить)» без объяснения — причина заглушки видна везде, где виден текст
            h0 = (e.get("hint") or "").rstrip("; ")
            e["hint"] = (h0 + "; " if h0 else "") + "в «стало» заглушки: " + defused_reason(["____ (уточнить)"], e["defused"])
        if e["mode"] == "manual" and (e.get("kept_reqs") or e.get("confirmed_reqs")):
            h0 = (e.get("hint") or "").rstrip("; ")
            _kh = "; ".join(x for x in _kept_parts(e) if x not in h0)
            if _kh:
                e["hint"] = (h0 + "; " if h0 else "") + _kh
        if note := e.get("table_address_note"):
            e["hint"] = " ".join(filter(None, [note, e.get("hint")]))
        if (note := e.pop("_formula_problem", "")) and note not in (e.get("hint") or ""):
            e["hint"] = " ".join(filter(None, [e.get("hint"), "Нужно " + note + "."]))
        e.pop("_rq", None)
        e.pop("_kept", None)
        e.pop("_own", None)
        e.pop("_ents", None)
        e.pop("_reqs", None)
    for e in plan:
        # Нечёткий поиск может выбрать уже исправленный пункт, если в исходнике
        # отличается одно число. Совпадение в другом месте здесь не учитывается.
        if (e["mode"] == "replace" and e.get("k") == 1 and not e.get("extra")
                and not e.get("is_table") and _docx_text(ix.text[e["idx"]]) == _docx_text(e["shall"])):
            e.update(mode="skip", forced=False, hint="в выбранном месте уже есть требуемый текст — замены не было")
        # Дополнительное объяснение не должно влиять на решение о замене,
        # выбор кандидата или проверку прежней отметки «Проверено — внести».
        problem = e.pop("_manual_quantity_note", "")
        if e["mode"] == "manual" and problem and not e.get("candidate") and not e.get("address_problem"):
            hint = e.get("hint") or ""
            if not _has_reason(hint, problem):
                # Есть сходство, но дословного совпадения нет.
                if hint.startswith(_OFF_TOPIC_REASON):
                    hint = "похожее место не по теме замечания" + hint[len(_OFF_TOPIC_REASON):]
                hint = hint.rstrip("; ")
                sep = " " if hint.endswith((".", "!", "?")) else "; "
                e["hint"] = hint + sep + problem if hint else problem
                if not e.get("candidate_blocked"):
                    e["candidate_blocked"] = e["hint"].rstrip(".")
        if e["mode"] == "manual" and not e.get("candidate") and not e.get("candidate_blocked"):
            # Т9 (приёмка: у 89 строк кандидата нет, а причины нет — интерфейс не мог объяснить, почему нет кнопки
            # «Принять место»): причина есть всегда, когда кандидата нет
            e["candidate_blocked"] = _no_candidate_reason(e)
    return plan, ix


def _reason_key(r: str) -> str:
    """Начало причины без знаков и регистра — по нему причина узнаётся в уже собранной строке."""
    return re.sub(r"[^0-9a-zа-яё]+", "", decode_garbled(r or "").lower().replace("ё", "е"))[:45]


def _has_reason(hint: str, r: str) -> bool:
    k = _reason_key(r)
    return bool(k) and k in re.sub(r"[^0-9a-zа-яё]+", "", decode_garbled(hint or "").lower().replace("ё", "е"))


def _more_reasons(plan: list[dict], ix: "_Index", own_pk: str, used: set[int]) -> None:
    """v0.58, Т13в, п.1 (№5 в 6.1/6.2/6.3, 6.1 №16): у ручной строки — ВСЕ причины, а не только первая. Правка уходит
    вручную по первой найденной причине («ответ помечен ПРАВКА НЕ ЗАВЕРШЕНА», расчётная, ссылки без источника…), и
    проверки безопасности (одно «стало» на тома разных ПК, чужой ПК, заголовок пункта и дубль в «стало», косметика
    вместо ответа по существу, старое значение в других пунктах, добавление на другую тему) до неё не доходили — эксперт
    не знал, что ещё не так. Здесь они считаются для каждой ручной строки по её месту в ЭТОМ томе (цитата «было»,
    найденная уверенно; место ничего не занимает) и дописываются к причине через «; » — первая причина остаётся первой
    (по её началу интерфейс и сдаточные узнают вид строки). Найденное место — e["vol_section"]/e["vol_place"] («Куда»)."""
    for e in plan:
        if e.get("mode") != "manual" or not (e.get("shall") or "").strip():
            continue
        try:
            _more_reasons_one(e, ix, own_pk, used)
        except Exception as ex:  # noqa: BLE001 — доп. причины вторичны: сбой проверки не должен ронять план тома
            print(f"[m5] №{e.get('number')}: дополнительные причины не посчитаны: {ex}", flush=True)


def _more_reasons_one(e: dict, ix: "_Index", own_pk: str, used: set[int]) -> None:
    """Все причины одной ручной строки (см. _more_reasons)."""
    shall, was, remark = e["shall"], e.get("was") or "", e.get("remark") or ""
    i, k, kept, found = -1, 0, [], ""
    if was:
        i0, k0, s0 = ix.find(was, used)
        if i0 >= 0 and s0 >= REPLACE_MIN_SCORE:
            i, k, kept = _trim_window(ix, i0, k0, was, used)
            found = decode_garbled("\n".join(ix.text[i:i + k]))
            e["vol_section"] = _section_of(ix, i)
            e["vol_place"] = decode_garbled(" ".join(ix.text[i:i + k]))[:100]
    kept_h = decode_garbled(" ".join(ix.text[j] for j in kept)) if kept else ""
    more: list[str] = []
    if was:
        # v0.62 (аудит, C-03): цитата в томе дословно, но место не берётся (длиннее 11 строк тома / таблица по ячейкам;
        # место не найдено — и по строкам, принятым за колонтитул)
        more.append(_whole_was_reason(ix, was, long_only=i >= 0))
    shared = [str(x) for x in (e.get("shared_top") or [])]
    if shared:
        dep = _pk_dependent(shall)
        if dep:
            more.append(f"одно «стало» на тома разных пусковых комплексов ({', '.join(shared)}) с данными, "
                        f"зависящими от ПК ({'; '.join(dep[:4])}) — составьте правку для каждого тома (своего ПК) "
                        f"и внесите вручную")
    more.append(_foreign_pk_reason(ix, found, shall, own_pk))
    more.append(_heading_reason(shall, kept_h))
    hint = (e.get("hint") or "").rstrip("; ")
    if i >= 0:
        # повтор текста тома — только при найденном месте «было»: без него неизвестно, что правка заменит (похожий
        # абзац тома и есть, может быть, её место); тот же абзац, уже названный «повторяется … ниже», — не второй раз
        dup = _dup_elsewhere(ix, i, k, kept, was, shall)
        q = re.search(r"«([^«»]{15,})", dup.split("(", 1)[-1]) if dup else None
        if dup and not (q and _has_reason(hint, q.group(1)[:40])):
            more.append(dup)
        more.append(_old_value_elsewhere(ix, [(i, k)] + [(j, 1) for j in kept], was, shall))
        more.append(_new_topic_addition(ix, i, k, was, shall))
    more.append(_cosmetic_only(was, shall, remark))
    add = [r for r in dict.fromkeys(x for x in more if x) if not _has_reason(hint, r)]
    if add:
        e["more_reasons"] = add
        e["hint"] = (hint + "; " if hint else "") + "; ".join(add)
    if i >= 0 and not kept and not e.get("loc_why") and not e.get("is_table"):
        if problem := _manual_quantity_problem(e, ix, i, k, was):
            e["_manual_quantity_note"] = problem


def _manual_quantity_problem(e, ix, i, count, was):
    """Диагностика уже отклонённого места. Одного сходства абзацев недостаточно."""
    if not re.search(r"\d", was) or any(ix.cell[j] for j in range(i, i + count)):
        return ""
    # Слова и позиции чисел должны совпасть во всём окне. Не приписывать
    # цитате величины, попавшие в него из соседней строки или подписи.
    key = re.sub(r"\d+", "#", _norm(was))
    if len(key.replace("#", "")) < 24 or key != re.sub(r"\d+", "#", "".join(ix.norm[i:i+count])):
        return ""
    problem = _quantity_problem(ix, i, count, was)
    if not problem:
        return ""
    # Проверяем весь том, в том числе места других правок и повторы
    # с другим знаком, значением или переносом строки, а не только топ поиска.
    if not hasattr(ix, "_quantity_context"):
        ix._quantity_context = re.sub(r"\d+", "#", _ix_norm_joined(ix)[0])
    start = ix._quantity_context.find(key)
    if start < 0 or ix._quantity_context.find(key, start + 1) >= 0:
        return ""
    from .placement_address import conflict
    token = str(e.get("vol") or "")
    address = e.get("location") or ""
    named = _loc_volumes(address)
    if token and named and token not in named:
        return ""
    local = loc_for_volume(address, token) if token else address
    if conflict(ix, [(i, count)], local, e.get("remark") or "", token):
        return ""
    return problem


def _force_struct(ix: "_Index", i: int, k: int, was: str, shall: str, kept_h: str) -> str:
    """v0.59, п.2: СТРУКТУРНЫЕ защиты замены — их не снимает и решение эксперта «Проверено — внести»: фрагмент таблицы,
    окно больше «было» (стёрся бы соседний текст), граница списка, перечень → сплошной абзац, оборванное предложение,
    подпись таблицы/заголовок пункта в окне, заголовок пункта внутри «стало» (граница пункта). → причина или «»."""
    return _unsafe_replace(ix, i, k, was) or _list_boundary(ix, i, k, was) or _orphan_tail(ix, i, k, was) \
        or _list_to_paragraph(ix, i, k, shall) or _eats_caption(ix, i, k, shall) or _heading_reason(shall, kept_h)


def _novel_index(shall: str, was: str, basis: str, ix: "_Index | None", *, project: str | None = None,
                 volume_text: str | None = None, remark: str = "") -> list[str]:
    """Сторож новизны по индексу тома (ответ без списка перепроверки unsupported_entities_shall): сущности «стало»,
    которых нет ни в «было», ни в замечании и источниках (basis), ни в остальной базе проекта, ни в томе. v0.59c, Т14в,
    п.1: вынесен из plan_corrections, чтобы force-путь (_force_one) искал сущности тем же способом, что обычный.
    Ревизия R (apply, card_vs_write_no_recheck_list): карточка (force_shall_placeholders) ищет сущности тем же сторожем
    без индекса — по тексту тома (volume_text из volumes.volume_texts) и имени проекта (project)."""
    _pname = _PLAN_PROJECT.get("name", "") if project is None else project
    try:
        from ..pipeline.volumes import project_text_key, project_text_tokens, project_volume_tokens
        _pkey = project_text_key(_pname) if _pname else ""
        _ptok = project_text_tokens(_pname) if _pname else ""
        _pvols = project_volume_tokens(_pname) if _pname else set()
    except Exception:  # noqa: BLE001
        _pkey, _ptok, _pvols = "", "", set()
    if ix is None and volume_text:
        raw, toks = _volume_text_ctx(volume_text)
    else:
        raw, toks = _ix_raw(ix), _ix_tokens(ix)
    entries = _novel_entities(shall, (was or "") + " " + (basis or ""), None, extra_key=_pkey, extra_tokens=_ptok,
                              known_volumes=_pvols, volume_tokens=toks, volume_text=raw,
                              norm_basis=(was or "") + "\n" + (basis or "").removeprefix(remark), request=remark)
    if _mentions_act(shall):
        return _review_links(shall, was or "", basis or "", entries, _pname, remark)
    return entries


_VT_CTX: dict[int, tuple[str, str]] = {}


def _volume_text_ctx(text: str) -> tuple[str, str]:
    """Текст тома (volumes.volume_texts) → (декодированный текст, текст словами _tok_norm) — то же, что _ix_raw/_ix_tokens
    у индекса; кэш по хэшу текста (карточка считает заглушки у каждого ответа)."""
    key = hash(text)
    hit = _VT_CTX.get(key)
    if hit is None:
        raw = decode_garbled(text)
        hit = (raw, _tok_norm(raw))
        if len(_VT_CTX) > 8:
            _VT_CTX.clear()
        _VT_CTX[key] = hit
    return hit


def _force_rows(plan: list[dict], ix: "_Index", own_pk: str, used: set[int]) -> None:
    """v0.59, п.2: ПРОВЕРЕНО — ВНЕСТИ (решение эксперта, force_apply этого тома). Ручная строка вносится, даже если её
    увели вручную СОДЕРЖАТЕЛЬНЫЕ правила (чужой ПК, противоречие, заглушка, косметика, новый норматив, «правка не
    завершена», подставленные значения, место не по адресу замечания): «было» найдено в томе уверенно (≥ REPLACE_MIN_SCORE)
    и проходят СТРУКТУРНЫЕ защиты (_force_struct, штамп, служебный текст) → замена; без «было» и с заголовком пункта из
    «где править» → вставка после заголовка. Прежние причины — в forced_warn (статус «⚠ внесено по решению эксперта — …»).
    Иначе — вручную с причиной «отмечено «внести», но место в томе не найдено / замена небезопасна: …». Строка, которую
    программа внесла бы и сама, — как есть; с подставленными значениями — тоже «по решению эксперта»."""
    for e in plan:
        if not e.get("force"):
            continue
        if e.get("mode") in ("replace", "insert"):
            if e.get("filled") and not e.get("filled_reviewed"):
                # (v0.59c, Т14в, п.4: подстановки в «стало» эксперта проверены — строка остаётся обычной)
                e["forced"] = True
                e["forced_warn"] = _filled_hint(e["filled"], forced=True)
            continue
        if e.get("mode") != "manual" or not (e.get("shall") or "").strip():
            continue
        try:
            _force_one(e, ix, own_pk, used)
        except Exception as ex:  # noqa: BLE001 — защитная (круг 7): сбой одной строки не роняет план тома; строка
            # остаётся ручной, но не молча: отказ с причиной (раньше — только строка в консоли, причина строки прежняя)
            h0 = (e.get("hint") or "").rstrip("; ")
            why = _write_check_failed(e, ex, "запись по отметке «внести»")
            e["force_failed"] = True
            e["hint"] = f"отмечено «внести», но {FORCE_UNCHECKED_KIND}: {why}" + (f"; {h0}" if h0 and why not in h0 else "")


def _drop_repeated_reason(hint0: str, why: str) -> str:
    """R-F-05 (итоговая проверка v0.62): причина отказа по отметке «внести» печаталась дважды подряд — второй раз в
    прежней причине строки («…; <та же причина> и внести вручную», «…; при замене: <та же причина>»). Из прежней
    причины убирается часть (до следующего «; »), которая повторяет причину отказа."""
    w = (why or "").strip()
    out = hint0 or ""
    if len(w) < 12:
        return out
    for _ in range(4):
        i, n = out.find(w), len(w)
        if i < 0 and len(w) > 60:
            i, n = out.find(w[:60]), 60
        if i < 0:
            break
        j = out.find("; ", i + n)
        j = len(out) if j < 0 else j + 2
        s = out.rfind("; ", 0, i)
        s = 0 if s < 0 else s + 2
        if out[s:i].strip() not in ("", "при замене:"):
            s = i
        out = (out[:s] + out[j:]).rstrip("; ").strip()
    return out


def _drop_unconf_reason(hint: str) -> str:
    """Убрать из причины строки причину обычного пути о записи без подтверждения — целиком, от её начала
    (B_UNCONF_REASON) до конца совета (B_DEFUSED_ADVICE): записей в ней может быть несколько, они разделены «; »."""
    out = hint or ""
    for _ in range(8):
        i = out.find(B_UNCONF_REASON)
        j = out.find(B_DEFUSED_ADVICE, i) if i >= 0 else -1
        if j < 0:
            break
        out = "; ".join(x for x in (out[:i].strip("; "), out[j + len(B_DEFUSED_ADVICE):].strip("; ")) if x)
    return out


def _force_one(e: dict, ix: "_Index", own_pk: str, used: set[int]) -> None:
    """Одна ручная строка с отметкой «Проверено — внести» (см. _force_rows)."""
    hint0 = (e.get("hint") or "").rstrip("; ")
    if e.get("kept_reqs") or e.get("confirmed_reqs"):
        # круг 3 (решение по R63-05): причина обычного пути о реквизитах, вписанных или подтверждённых экспертом («…—
        # отметьте «Проверено — внести»…»), — отметка уже стоит: в предупреждение они пойдут без совета (см. ниже)
        _kh = _kept_hint(e, advice=True)
        hint0 = "; ".join(x for x in (p.strip("; ") for p in hint0.split(_kh)) if x)
    lw = (e.get("loc_why") or "").split(" — в том автоматически")[0]
    sw = e.get("struct_why") or ""                    # v0.62 (A-04): адрес не сходится с томом — в предупреждение
    fw = e.get("fvol_why") or ""                      # v0.62 (A-03): ссылка на другой том ООС в «стало» — тоже
    pw = e.get("pref_why") or ""                      # v0.63 (A-13): ссылка на страницу не подтверждена — тоже
    warn = _forced_warn_text("; ".join(x for x in (
        hint0, lw if lw and lw not in hint0 else "", sw if sw and sw not in hint0 else "",
        fw if fw and fw not in hint0 else "", pw if pw and pw not in hint0 else "",
        _filled_hint(e["filled"], forced=True) if e.get("filled") and not e.get("filled_reviewed")
        and not _has_reason(hint0, FILLED_REASON) else "")
        if x))
    shall, was = e["shall"], (e.get("was") or "").strip()

    def fail(kind: str, why: str) -> None:
        e["force_failed"] = True
        h0 = _drop_repeated_reason(hint0, why)        # R-F-05: прежняя причина строки — та же, что причина отказа
        e["hint"] = f"отмечено «внести», но {kind}: {why}" + (f"; {h0}" if h0 else "")
        # кандидат места остаётся при «место не найдено» и при заглушках (v0.59b, п.1: причина не в месте, а в тексте)
        if kind not in ("место в томе не найдено", "в «стало» остались заглушки", FORCE_META_KIND, FORCE_UNCONF_KIND):
            e.pop("candidate", None)
            e["candidate_blocked"] = e["hint"]

    if e.get("inactive_sources"):
        return fail("источник отключён", e["hint"])
    if e.get("checks_failed"):
        # v0.63, круг 7: защитная проверка ответа не выполнена из-за сбоя программы — непроверенный текст и по отметке
        # эксперта в том не идёт (как «реквизиты проверены не полностью»)
        return fail(FORCE_UNCHECKED_KIND, _checks_hint(e["checks_failed"]))
    if e.get("stamp"):
        return fail("замена небезопасна", f"в «стало» штамп/колонтитул листа («{e['stamp'][:50]}») — это не текст тома")
    _fs = foreign_script(shall)
    if _fs:                                # v0.62, аудит B-12: и по отметке посторонние символы в том не идут
        return fail("замена небезопасна", "в «стало» посторонние символы (" + "; ".join(_fs[:2]) + ") — проверить текст")
    # v0.59c, Т14в, п.1: «стало» к записи готовит ОДИН путь — prepare_force_shall, тот же, что у карточки
    # (force_shall_placeholders): сторож новизны (неподтверждённые реквизиты → «____ (уточнить)») повторяется здесь,
    # потому что строки раннего выхода плана (заявление о сделанном, утверждение о документах, служебный текст) до него
    # не дошли — и по отметке в тело тома уходило «том 1.2» как есть (Пример №15/№60). Список сущностей — тот же, что у
    # плана: перепроверки (e["_ents"]) или свой поиск по индексу (_novel_index); записывается только подготовленный текст
    ents = e.get("_ents")
    if ents is None:
        ents = _novel_index(shall, was, e.get("basis") or "", ix, remark=e.get("remark") or "")
    else:
        ents = _review_links(shall, was, e.get("basis") or "", ents, _PLAN_PROJECT.get("name", ""),
                             e.get("remark") or "", swap_requisites((e.get("_rq") or {}).get("a") or {}, shall))
    if B_LONG_LABEL in ents:
        # v0.62, R_B (R-07): реквизиты проверены не полностью — выдумка за пределом сторожа не названа и не обезврежена,
        # поэтому и по отметке эксперта в том не вносится
        return fail("замена небезопасна", B_UNCHECKED_HINT)
    # круг 3 (решение по R63-05): реквизит, который эксперт вписал сам или подтвердил, заглушкой не заменяется; реквизит
    # из текста ИИ без подтверждения — заглушка и отказ, как в main (отметка «внести» его не подтверждает)
    prep = prepare_force_shall(shall, was, ents, e.get("_reqs") or [], state=lambda _t, x: _req_st(e, x))
    if prep["svc"]:
        return fail("замена небезопасна", "в «стало» служебная пометка (ссылка на поле ответа) вместо текста правки")
    if prep["instr_only"]:
        return fail("замена небезопасна", f"в «стало» только указание исполнителю, а не текст тома: «{prep['instr'][0][:80]}»")
    # v0.59b, Т14а, п.1: в «стало» (после подстановок программы) остались заглушки «<…>», «____», «[Название …]» — в том
    # не вносится и по решению эксперта: отметка стояла, а значения не вписаны (6.2 №27 внесла в том «<5920 м>», №37 —
    # «____ (уточнить)» сторожа новизны). Распознаватель — тот же, что у «ПРАВКА НЕ ЗАВЕРШЕНА» (shall_placeholders)
    phs = prep["placeholders"]
    if prep["real_placeholders"]:
        # v0.63 (B, п. 2): строка ушла вручную обычным путём с той же причиной — в отказе она не повторяется
        hint0 = "; ".join(p for p in _top_parts(hint0) if not p.startswith("в «стало» остались заглушки:"))
        # заглушку мог поставить уже обычный путь плана (e["defused"]) — тогда в подготовленном тексте реквизитов нет
        _def = prep["defused"] or e.get("defused") or []
        _own_ph = [p for p in prep["real_placeholders"] if str(p) != "____ (уточнить)"]
        # круг 3 (решение по R63-05): совет — по тому, чья заглушка. Заглушка из самого текста («<…>», «____») — «впишите
        # значение и отметьте снова»; заглушка программы на реквизите ИИ без подтверждения — сверить и нажать «реквизит
        # верен» или исправить (B_DEFUSED_ADVICE_FORCE): отметка «внести» реквизит не подтверждает
        if not _def:
            advice = "впишите значение и отметьте снова"
        elif _own_ph:
            advice = "впишите значения вместо заглушек текста и отметьте снова, а реквизит под заглушкой программы — " + \
                B_DEFUSED_ADVICE_FORCE.split(": ", 1)[1]
        else:
            advice = B_DEFUSED_ADVICE_FORCE
        return fail("в «стало» остались заглушки", defused_reason(phs, _def) + " — " + advice)
    if phs:
        # v0.59c, Т14в, п.2: «{значение по расчёту}», «(см. таблицу выше)», «было → стало» — служебный текст / поле для
        # заполнения (_META_RX): обычный путь уводит вручную, force раньше вносил без предупреждения
        return fail(FORCE_META_KIND, "«" + "», «".join(p[:60] for p in phs[:4]) + "»"
                    + (f" и ещё {len(phs) - 4}" if len(phs) > 4 else "") + " — впишите текст правки и отметьте снова")
    if prep["shall"] != shall:
        shall = prep["shall"]
        e["shall"] = shall
    if prep["instr"] and not e.get("instr_removed"):
        e["instr_removed"] = prep["instr"]
        e["instr_note"] = "из «стало» убрано указание исполнителю (выполнить вручную): «" + \
            "; ".join(x[:80] for x in prep["instr"]) + "»"
    if prep["blocked"]:
        # круг 3 (решение по R63-05): запись ИИ, которую программа не подтвердила (письмо «у другого органа», акт с чужим
        # названием), по отметке в том не идёт, пока эксперт не подтвердит именно её («реквизит верен»): отметка могла
        # быть поставлена до появления пометки
        # круг 4 (R3-04): причина обычного пути о тех же записях («в «стало» есть реквизит, который не сходится с
        # источниками: … — сверьте…») в отказе не повторяется. Раньше общий разбор повторов (_drop_repeated_reason) вырезал
        # из неё только перечень записей, и её начало приклеивалось к следующей причине: «…не сходится с источниками:
        # «стало» намного длиннее «было»…»
        hint0 = _drop_unconf_reason(hint0)
        if any(_guarded_norm(x, shall) for x in prep["blocked"]):
            return fail("не подтверждена нормативная ссылка",
                        _ents_text(prep["blocked"]) + ". Сверьте обозначение, редакцию и пункт с источником. "
                        "Исправьте «Стало» или нажмите «реквизит верен» у сверенной записи в карточке ответа.")
        return fail(FORCE_UNCONF_KIND, _ents_text(prep["blocked"]) + " — " + B_DEFUSED_ADVICE_FORCE)
    _req_keep(e, {"expert": prep["kept"], "confirmed": prep["confirmed"]})
    if e.get("kept_reqs") or e.get("confirmed_reqs"):
        # реквизит, вписанный или подтверждённый экспертом, вносится как есть и назван в предупреждении (совет «отметьте…»
        # из причины обычного пути снят выше — отметка уже стоит)
        warn = _forced_warn_text((warn.rstrip("; ") + "; " if warn else "") + "; ".join(f"{x} — проверить" for x in _kept_parts(e)))
    if prep["remaining"] and "ссылки без источника" not in warn:
        # Прочие предупреждения (например, километраж). Нормативы без источника остановлены выше.
        warn = _forced_warn_text((warn.rstrip("; ") + "; " if warn else "") + "в «стало» ссылки без источника: "
                                 + "; ".join(_ent_note(x) for x in prep["remaining"][:5]) + " — проверить")
    # место, которое строка занимала до проверки противоречий, — снова её
    excl = set(used) - set(e.get("_own") or [])
    heads_all = [(h, ix.find_heading(h, kind), kind) for kind, h in _loc_hints(e.get("location") or "")]
    if was:
        i, k, s, via = -1, 0, 0.0, ""
        for h, hi_, _kind in heads_all:
            if hi_ < 0:
                continue
            i2, k2, s2 = ix.find(was, excl, hi_, min(len(ix.pars), hi_ + 400))
            if s2 >= REPLACE_MIN_SCORE and s2 > s:
                i, k, s, via = i2, k2, s2, f"«было» в п. {h}"
        if i < 0:
            i2, k2, s2 = ix.find(was, excl)
            if s2 >= REPLACE_MIN_SCORE:
                i, k, s, via = i2, k2, s2, "«было» найдено в томе"
            else:
                i3, k3, s3 = ix.find(was, set())
                if i3 >= 0 and s3 >= REPLACE_MIN_SCORE:
                    return fail("место в томе не найдено", "место «было» в томе уже занято другой правкой («"
                                + decode_garbled(" ".join(ix.text[i3:i3 + k3]))[:80] + "»)")
                # v0.62 (аудит, C-03): цитата стоит в томе ДОСЛОВНО, но длиннее окна поиска (таблица по ячейкам) или идёт
                # по строкам, принятым за колонтитул, — раньше «цитата не найдена» / «найдена не дословно (сходство 54 %)
                # — примите место или поправьте „было“» (править нечего, кандидата места нет)
                _ww = _whole_was_reason(ix, was)
                if _ww:
                    hint0 = "; ".join(p for p in _top_parts(hint0) if not _has_reason(p, _ww))
                    return fail("замена небезопасна", _ww)
                if i2 >= 0 and s2 >= 0.5:
                    return fail("место в томе не найдено", f"цитата «было» найдена в томе не дословно (сходство "
                                f"{int(round(s2 * 100))} %): «{decode_garbled(' '.join(ix.text[i2:i2 + k2]))[:100]}» — "
                                + ("примите место или поправьте «было»" if e.get("candidate") else
                                   "поправьте «было» по тексту тома или внесите вручную"))
                return fail("место в томе не найдено", "дословная цитата «было» в томе не найдена")
        i, k, kept = _trim_window(ix, i, k, was, excl)
        kept_h = decode_garbled(" ".join(ix.text[j] for j in kept))
        bad = _force_struct(ix, i, k, was, shall, kept_h)
        if bad:
            return fail("замена небезопасна", f"{bad}; найденное место: «{decode_garbled(' '.join(ix.text[i:i + k]))[:100]}»")
        # та же фраза «было» в томе ещё раз (как у обычной замены, Т8 A11/Т9): все места — через те же структурные защиты
        extra: list[dict] = []
        similar: list[dict] = []
        ex2 = excl | set(range(i, i + k)) | set(kept)
        main_core = _occ_core(ix, i, k, was)
        for _ in range(6):
            i8, k8, s8 = ix.find(was, ex2)
            if i8 < 0 or s8 < REPLACE_MIN_SCORE:
                break
            i8, k8, kept8 = _trim_window(ix, i8, k8, was, ex2)
            ex2 |= set(range(i8, i8 + k8)) | set(kept8)
            core8 = _occ_core(ix, i8, k8, was)
            if not (_same_text(core8, was) or (main_core and _same_text(core8, main_core))):
                if s8 >= 0.97 and (loss := _loses_terms(core8, shall)):
                    return fail("замена небезопасна", loss)
                similar.append({"idx": i8, "k": k8, "score": round(s8, 2), "section": _section_of(ix, i8),
                                "par_text": decode_garbled(" ".join(ix.text[i8:i8 + k8]))[:200]})
                continue
            kh8 = decode_garbled(" ".join(ix.text[j] for j in kept8))
            b8 = _force_struct(ix, i8, k8, was, shall, kh8)
            if b8:
                return fail("замена небезопасна", f"фраза «было» стоит в томе ещё раз, и там {b8} (место «"
                            f"{decode_garbled(' '.join(ix.text[i8:i8 + k8]))[:80]}») — внести во всех местах вручную")
            extra.append({"idx": i8, "k": k8, "score": round(s8, 2), "section": _section_of(ix, i8),
                          "kept_heading": kh8, "par_text": decode_garbled(" ".join(ix.text[i8:i8 + k8]))[:200],
                          "found_text": decode_garbled("\n".join(ix.text[i8:i8 + k8]))[:3000],
                          "keep_lines": _keep_lines(ix, i8, k8)})
        used.update(range(i, i + k))
        used.update(kept)
        for x in extra:
            used.update(range(x["idx"], x["idx"] + x["k"]))
        e.update(mode="replace", idx=i, k=k, score=round(s, 2), via=f"{via}; {FORCED_VIA}", kept_heading=kept_h,
                 par_text=decode_garbled(" ".join(ix.text[i:i + k]))[:200],
                 found_text=decode_garbled("\n".join(ix.text[i:i + k]))[:3000],
                 keep_lines=_keep_lines(ix, i, k), section=_section_of(ix, i))
        e.pop("extra", None)
        e.pop("similar_places", None)
        if extra:
            e["extra"] = extra
            e["via"] += f"; фраза встречается в томе {1 + len(extra)} раз — заменены все"
        if similar:
            e["similar_places"] = similar
    else:
        # ДОБАВЛЕНИЕ (без «было»): после заголовка пункта из «где править» — как «Вставить после заголовка»
        ins = [(h, hi_) for h, hi_, kind in heads_all if hi_ >= 0 and kind == "item" and "." in h]
        if not ins:
            tab = [h for h, hi_, kind in heads_all if hi_ >= 0 and kind == "table"]
            if tab:
                return fail("вставка небезопасна", f"правка относится к таблице {tab[0]} — внести в таблицу вручную")
            return fail("место в томе не найдено", "в ответе нет цитаты «было», а заголовок пункта из «где править» "
                        "в томе не найден")
        why_i = _heading_reason(shall, "", insert=True)
        if why_i:
            return fail("вставка небезопасна", why_i)
        for h, hi_ in ins:
            i6, _k6, s6 = ix.find(shall, excl, hi_, min(len(ix.pars), hi_ + 400))
            if i6 >= 0 and s6 >= 0.97:
                e.update(mode="skip", hint=f"такой текст уже есть в п. {h} — менять нечего")
                e.pop("candidate", None)
                return
            end_ = ix.heading_end(hi_)
            if hi_ in excl or end_ in excl:
                continue
            used.update(range(hi_, end_ + 1))
            e.update(mode="insert", idx=end_, k=1, via=f"после заголовка п. {h}; {FORCED_VIA}",
                     par_text=decode_garbled(" ".join(ix.text[hi_:end_ + 1]))[:160], section=f"п. {h}")
            break
        else:
            return fail("место в томе не найдено", f"после заголовка п. {ins[0][0]} уже вносится другая правка")
    e["forced"] = True
    e["forced_warn"] = warn
    e["hint"] = ""
    e.pop("candidate", None)
    e.pop("candidate_blocked", None)
    e.pop("occurrences", None)


_VOL_IN_LOC_RX = re.compile(r"(?i)том\w*\s*(?:№\s*)?(\d+(?:\.\d+)+)")    # v0.62 (R-A-06): без перебора


# v0.62 (A-13): пустой адрес правки — одними словами во всех документах (было: «место в замечании не указано» в ручном
# файле, имя файла тома в ТАБЛИЦЕ изменений, «ГДЕ: —» в PDF)
NO_PLACE_TEXT = "место правки не указано"

# v0.62 (A-05): страница цитаты «было» в адресе на несколько томов — с номером своего тома
_WAS_VOL_NOTE_RX = re.compile(r"\(«было»:\s*том\s+(\d+(?:\.\d+)*),\s*стр\.[^()]{0,30}\)")   # R-A-06: без «\s*» в начале


def _loc_volumes(loc: str) -> set[str]:
    """v0.62 (A-02): тома, названные в «где править», — С ПЕРЕЧНЯМИ («Том 6.1, 6.2, 6.3, п. 4.4», «Тома 6.1–6.3»,
    «в томах 6.1 и 6.2»): раньше бралось только первое число после слова «Том», и строка тома 6.2 сообщала «в ответе
    указан том 6.1», хотя ответ называл все три тома (№73 на примере)."""
    return _volume_tokens(loc) | set(_VOL_IN_LOC_RX.findall(loc or ""))


def loc_for_volume(loc: str, tok: str) -> str:
    """Т13, п.7: «где» верхней правки, адресованной нескольким томам («Том 6.1, п. 2.1.4; Том 6.2, п. 2.1.4; …»), —
    только часть про этот том; если ответ называет другие тома, а этот нет — «Том 6.2 (в ответе: Том 6.1, п. 6.6)»."""
    loc = (loc or "").strip()
    if not loc or not tok:
        return loc
    # v0.62 (A-05): скобка «(«было»: том 6.1, стр. 70)» адреса на несколько томов — страница ОДНОГО тома: у строки своего
    # тома она остаётся, у других не показывается (раньше «(стр. 70)» тома 6.1 стояла и в строках томов 6.2 и 6.3)
    wm = _WAS_VOL_NOTE_RX.search(loc)
    if wm:
        core = (loc[:wm.start()].rstrip() + loc[wm.end():]).strip()
        part = loc_for_volume(core, tok)
        return f"{part} {wm.group(0).strip()}" if wm.group(1) == str(tok) and \
            not part.startswith(f"Том {tok} (в ответе:") else part
    named = _loc_volumes(loc)
    if not named:
        return loc
    if tok not in named:
        return f"Том {tok} (в ответе: {loc})"
    if len(named) == 1:
        return loc
    parts = [p.strip() for p in re.split(r";\s*(?=(?i:том))", loc) if p.strip()]
    mine = [p for p in parts if tok in _loc_volumes(p)]
    return "; ".join(mine) or loc


def where_for_volume(e: dict) -> str:
    """v0.58, Т13в, п.1 (6.2/6.3 №5: «Куда: Том 6.1, п. 6.6, п. 6.7» в ручном файле тома 6.2 — адрес чужого тома):
    «Куда» строки для ЕЁ тома — из правки по этому тому (часть «где» про этот том) или из места, найденного в ЭТОМ томе
    по цитате «было»; ответ называет только другой том — так и написано: «в ответе указан том 6.1 — место в томе 6.2
    определить вручную». Без тома строки — «где» ответа как есть."""
    loc = (e.get("location") or "").strip()
    tok = str(e.get("vol") or "")
    named = _loc_volumes(loc)
    if not tok or not named or tok in named:
        return loc_for_volume(loc, tok) if tok else loc
    other = ", ".join(sorted(named))
    sec = e.get("vol_section") or (e.get("section") if e.get("mode") in ("replace", "insert") else "") or ""
    place = e.get("vol_place") or (e.get("par_text") if e.get("mode") in ("replace", "insert") else "") or ""
    if sec or place:
        here = f"Том {tok}" + (f", {sec}" if sec else f" («{place[:60]}…»)")
        return f"{here} — место найдено в этом томе по цитате «было» (в ответе указан том {other}: {loc})"
    return f"в ответе указан том {other} — место в томе {tok} определить вручную (в ответе: {loc})"


# v0.58, Т13в, п.1: одна и та же причина дважды в выноске PDF и ТАБЛИЦЕ (6.3 №1: статус «⚠ заменено — та же тема в
# правке №4 (…): согласуйте формулировки» + примечание «…; та же тема в правке №4 (вручную; тот же абзац тома) — …»)
_REL_MARK_RX = re.compile(r"(противоречит\s+правк\w*|та\s+же\s+тема(?:,\s*что)?\s+в\s+правк\w*)\s*№\s*([\w.\-]+)", re.I)


def _top_parts(s: str) -> list[str]:
    """Части через «; » вне скобок и кавычек «…» («(«I пусковой комплекс»; «ПК 0+00»)» — одна часть)."""
    parts, depth, q, cur = [], 0, 0, []
    d0 = 0
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "«":
            if q == 0:
                d0 = depth                      # скобки, открытые до цитаты
            q += 1
        elif ch == "»":
            q = max(0, q - 1)
            if q == 0:
                # итоговая проверка v0.63 (Н-6): скобка, открытая ВНУТРИ цитаты, наружу не выходит. Цитата «было»
                # обрезается на 100 знаках («…несортированные (4 61»): незакрытая скобка склеивала все дальнейшие
                # причины в одну часть, и она отбрасывалась как «часть о месте» вместе с причинами после неё
                depth = d0
        if ch == ";" and depth == 0 and q == 0 and s[i + 1:i + 2].isspace():
            parts.append("".join(cur))
            cur = []
            i += 1
            while i < len(s) and s[i].isspace():
                i += 1
            continue
        cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def dedup_reasons(s: str) -> str:
    """Части причины через «; » без повторов: та же часть (без знаков и регистра) или та же связь «противоречит правке
    №N» / «та же тема в правке №N», уже названная раньше, — выбрасывается. Порядок частей сохраняется."""
    out: list[str] = []
    keys: set[str] = set()
    rels: set[tuple[str, str]] = set()
    for part in _top_parts(s or ""):
        p = part.strip()
        if not p:
            continue
        k = re.sub(r"[^0-9a-zа-яё]+", "", p.lower().replace("ё", "е"))
        rel = {(("противоречит" if m.group(1).lower().startswith("противореч") else "тема"), m.group(2))
               for m in _REL_MARK_RX.finditer(p)}
        if (k and k in keys) or (rel and rel <= rels):
            continue
        keys.add(k)
        rels |= rel
        out.append(p)
    return "; ".join(out)


def _no_candidate_reason(e: dict) -> str:
    """Т9: почему у ручной строки нет кандидата места («Принять место»), если программа не назвала причину сама:
    правка ушла вручную ещё до поиска места (незавершённая, расчётная, заглушки, ссылки без источника…) или похожего
    места в томе нет."""
    hint = str(e.get("hint") or "")
    if hint.startswith("дословная цитата «было» в томе не найдена"):
        return "похожего места в томе нет (сходство «было» с текстом тома ниже 60 %) — место указать вручную"
    if hint.startswith("цитата «было» найдена в томе не дословно"):
        return ("найденное место слишком непохоже (сходство ниже 60 %) или это фрагмент таблицы — место указать "
                "вручную")
    if hint.startswith("в ответе нет цитаты «было»"):
        return "нет цитаты «было» и заголовка пункта в томе — место указать вручную"
    # интерфейс сам пишет «кнопка «Принять место» не предлагается — …»: здесь только причина
    return hint[:200] or "программа не подтвердила текст правки"


def _plan_warn(e: dict) -> str:
    """Т9: предупреждение внесённой правки уже в предпросмотре (до записи): та же тема в другой правке тома, похожий
    (не тот же) текст в другом месте; у ручной — та же тема во внесённой правке. «» — нет.
    v0.59, п.2: у правки, внесённой по решению эксперта, — первым «⚠ внесено по решению эксперта — <что было не так>»."""
    out: list[str] = []
    if e.get("forced"):
        out.append(forced_status(e))
    for r in (e.get("related") or [])[:2]:
        out.append(f"⚠ та же тема в правке №{r['number']} ({r['mode']}) — согласуйте формулировки")
    if e.get("similar_places"):
        out.append("⚠ похожий текст (другие числа или слова) есть ещё: " + "; ".join(
            (x.get("section") or f"«{(x.get('par_text') or '')[:40]}»") for x in e["similar_places"][:3]) + " — сверьте")
    if e.get("related_note"):
        out.append("⚠ " + e["related_note"])
    return "; ".join(out)


def forced_status(e: dict) -> str:
    """v0.59, п.2: статус правки, внесённой по решению эксперта: «⚠ внесено по решению эксперта — <предупреждения>»
    (вставка — «⚠ вставлено …»); предупреждения — до 500 знаков по границе части, полностью — в примечании перечня."""
    word = "вставлено" if e.get("mode") == "insert" else "внесено"
    fw = (e.get("forced_warn") or "").strip()
    return f"⚠ {word} по решению эксперта" + (f" — {clip_phrases(fw, 500)}" if fw else "")


def _plan_windows(e: dict) -> list[tuple[int, int]]:
    """Окна тома [idx, idx+k), которые правка заменяет (с остальными местами той же фразы) или куда вставляет."""
    if e.get("mode") not in ("replace", "insert") or int(e.get("idx", -1)) < 0:
        return []
    return [(int(e["idx"]), int(e.get("k") or 1))] + [(int(x["idx"]), int(x["k"])) for x in e.get("extra") or []]


def _related_why(e: dict, f: dict, wins_e: list, wins_f: list) -> str:
    """Т9 (6.1 №7 и №1: обе про «категорию земель», №7 внесена заменой со «✓», №1 — вручную с другой формулировкой):
    правка f того же тома касается того же текста, что и внесённая e. → чем («тот же абзац тома», «похожая цитата
    «было»», «та же тема: …») или «»."""
    for i1, k1 in wins_e:
        for i2, k2 in wins_f:
            if i2 < i1 + k1 and i1 < i2 + k2:
                return "тот же абзац тома"
            if i2 <= i1 + k1 and i1 <= i2 + k2:          # строки вплотную: в конверсии из PDF абзац = строки
                return "соседние строки тома"
    return _subject_why(e, f)


def _subject_why(e: dict, f: dict) -> str:
    """Т9/Т13: правка f говорит о том же, что заменяет e, — по тексту, а не по месту в томе («похожая цитата «было»»,
    «та же тема: …») или «»."""
    ga, gb = _grams(_norm(e.get("was") or "")), _grams(_norm(f.get("was") or ""))
    if len(ga) >= 30 and len(gb) >= 30 and len(ga & gb) / min(len(ga), len(gb)) >= 0.6:
        return "похожая цитата «было»"
    # значимые слова заменяемого текста (или вставки — если «было» нет), которые есть в тексте другой правки:
    # калибровка на 1306 парах правок примера — у №7/№1 0,83, у остальных пар с №7 не выше 0,17
    wa = {w[:6] for w in _sig_words(e.get("was") or e.get("shall") or "")}
    wb = {w[:6] for w in _sig_words((f.get("shall") or "") + " " + (f.get("was") or ""))}
    common = wa & wb
    if len(wa) >= 8 and len(common) >= 5 and len(common) / len(wa) >= 0.6:
        # для эксперта — сами слова «было» (по порядку), а не их основы
        words: list[str] = []
        for w in re.findall(r"[а-яёa-z0-9]+", decode_garbled(e.get("was") or e.get("shall") or "").lower()):
            if w[:5] in {c[:5] for c in common} and w not in words and len(w) >= 5:
                words.append(w)
            if len(words) >= 5:
                break
        return "та же тема: " + ", ".join(words) + "…"
    return ""


# v0.58, Т13в, п.3: свойства, у которых в томе одно значение, — две правки, называющие его по-разному, противоречат
# друг другу, даже когда ни место в томе, ни «было» у них не общие (6.3 №1 «…относятся к категории земель населённых
# пунктов, вид разрешённого использования — сооружения транспорта…» и №52 «Категория земель … — земли промышленности,
# энергетики, транспорта…; Вид разрешённого использования — под полосу отвода…»)
_ATTRS = (("категория земель", re.compile(r"категори\w*\s+земел\w*", re.I)),
          ("вид разрешённого использования", re.compile(r"вид\w*\s+разреш[её]нн\w*\s+использовани\w*", re.I)))
_ATTR_LINK_RX = re.compile(r"\s*(?:[—–:]|-\s|œ|\s-\s|это\s|является\s|относ\w*\s+к\s+)")
_ATTR_STOP = {"земли", "земел", "катег", "разме", "трасс", "рекон", "участ", "отвод", "относ", "объек", "проек",
              "котор", "являе", "соотв", "согла", "кодек", "стать"}


def _attr_values(text: str) -> dict[str, tuple[str, frozenset]]:
    """v0.58, Т13в, п.3: «свойство → (значение как написано, основы значимых слов значения)» в тексте: значение — после
    связки («—», «:», «это», «относится к …») в пределах 60 знаков от названия свойства или сразу за ним («к категории
    земель населённых пунктов»), до конца фразы / «;» / следующего свойства."""
    t = re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", decode_garbled(text or ""))
    t = re.sub(r"\s+", " ", t)
    out: dict[str, tuple[str, frozenset]] = {}
    for name, rx in _ATTRS:
        for m in rx.finditer(t):
            rest = t[m.end(): m.end() + 260]
            # сначала — граница фразы и следующее свойство («…населённых пунктов, вид разрешённого использования — …»:
            # тире после «вид …» — связка второго свойства, а не первого)
            cut = re.search(r"\s\(|[.;]\s|[.;]$|\bвид\w*\s+разреш|\bкатегори\w*\s+земел", rest)
            piece = rest[:cut.start()] if cut else rest[:160]
            lk = _ATTR_LINK_RX.search(piece[:60])
            val = piece[lk.end():] if lk else piece
            stems = frozenset(w[:5] for w in _sig_words(val) if w[:5] not in _ATTR_STOP)
            if len(stems) >= 1 and name not in out:
                out[name] = (val.strip(" ,—–-")[:70], stems)
    return out


def _attr_conflict(e: dict, f: dict) -> str:
    """v0.58, Т13в, п.3: «стало» двух правок одного тома называют свойство с одним значением (категория земель, вид
    разрешённого использования) по-разному (общих основ меньше половины) → «категория земель: «…» ↔ «…»» или «»."""
    va, vb = _attr_values(e.get("shall") or ""), _attr_values(f.get("shall") or "")
    out = []
    for name, _rx in _ATTRS:
        if name not in va or name not in vb:
            continue
        (ta, sa), (tb, sb) = va[name], vb[name]
        if len(sa & sb) / max(1, len(sa | sb)) < 0.5:
            out.append(f"{name}: здесь «{ta[:50]}», в №{f.get('number')} — «{tb[:50]}»")
    return "; ".join(out)


def _same_content(e: dict, f: dict) -> bool:
    """Т13, п.2: две правки говорят одно и то же — тот же текст «стало» или текст одной целиком входит в другую
    (≥ 0,9 общих 5-грамм от меньшей); тогда они не противоречат друг другу."""
    a, b = e.get("shall") or "", f.get("shall") or ""
    if _same_text(a, b):
        return True
    ga, gb = _grams(_norm(a)), _grams(_norm(b))
    if not ga or not gb or len(ga & gb) / min(len(ga), len(gb)) < 0.9:
        return False
    na, nb = _num_set(a), _num_set(b)
    return na >= nb or nb >= na                # числа меньшей правки — все в большей (не «12,5 га» против «14,8 га»)


def _mark_related(plan: list[dict], ix: "_Index") -> None:
    """Т9: у внесённой правки (замена/вставка) есть другая правка ТОГО ЖЕ тома (другой номер) про тот же текст —
    формулировки надо согласовать: у внесённой — related (статус «⚠ … согласуйте формулировки», в PDF «⚠ ПРОВЕРИТЬ»),
    у другой — related_note (в перечне, «_РУЧНЫХ_ПРАВКАХ» и PDF)."""
    done = [e for e in plan if _plan_windows(e)]
    # v0.58, Т13в, п.3: без внесённых правок — тоже дальше: противоречие свойств бывает и у двух ручных
    found: dict[int, list] = {}

    def wins_of(f: dict) -> list:
        w = _plan_windows(f)
        if w or not f.get("was"):
            return w
        if id(f) not in found:
            # ручная правка: где её «было» в томе (уверенное совпадение), место ничего не занимает
            i, k, s = ix.find(f["was"], set())
            found[id(f)] = [(i, k)] if i >= 0 and s >= REPLACE_MIN_SCORE else []
        return found[id(f)]
    # Т13, п.2 (критично: №1 и №7 в 6.1, №1 и №29 в 6.2 вписали в п. 2.1.4 разные категории земель, было только
    # «⚠ та же тема»): две правки тома с РАЗНЫМ содержанием, которые обе вносятся в том (тот же абзац или та же тема),
    # — НИ ОДНА не вносится автоматически: обе вручную с причиной «противоречит правке №N того же тома». Внесённая и
    # ручная правка об одном — см. ниже (в разных местах тома — тоже обе вручную; на одном месте — ⚠)
    clash: dict[int, list[tuple[dict, str]]] = {}
    for e in done:
        for f in done:
            if f is e or str(f.get("number")) == str(e.get("number")) or not f.get("shall"):
                continue
            why = _related_why(e, f, _plan_windows(e), _plan_windows(f))
            if not why or _same_content(e, f):
                continue
            clash.setdefault(id(e), []).append((f, why))
            clash.setdefault(id(f), []).append((e, why))           # противоречие — у обеих
    # v0.58, Т13, п.2 (доработка; проверяющий: на ответах прогона 6 6.1 №7 вносилась заменой «земли населённых пунктов
    # и земли промышленности…», хотя №1 того же тома про ту же категорию земель (п. 2.1.4) ушла вручную по своей
    # причине — «замена стёрла бы сведения: водный фонд»): ручную правку человек тоже внесёт — в СВОЁ место тома.
    # Если это место не то, что заменяет внесённая (другой абзац или «было» в томе не найдено), а говорят обе об одном
    # (похожая цитата «было» / та же тема) и по-разному — в томе окажутся два разных утверждения: внесённая тоже уходит
    # вручную, у обеих «противоречит правке №N». Ручная на ТО ЖЕ место (её «было» и заменила внесённая: v0.47 «вторая
    # замена не затирает первую», приёмка Т13 1в — 6.3 №1 и №4 дописывают один абзац) — в томе одна версия, у неё
    # «⚠ та же тема … согласуйте формулировки», как раньше.
    for e in done:
        if id(e) in clash:
            continue
        wins_e = _plan_windows(e)
        for f in plan:
            if (f is e or f.get("mode") != "manual" or not f.get("shall")
                    or str(f.get("number")) == str(e.get("number"))):
                continue
            wins_f = wins_of(f)
            if any(i2 < i1 + k1 and i1 < i2 + k2 for i1, k1 in wins_e for i2, k2 in wins_f):
                continue                                        # то же место — ⚠ ниже
            why = _subject_why(e, f)
            if not why or _same_content(e, f):
                continue
            clash.setdefault(id(e), []).append((f, why))
            clash.setdefault(id(f), []).append((e, why))
    # v0.58, Т13в, п.3 (6.3 №1 и №52: категория земель п. 2.1.4 — «населённых пунктов» против «промышленности…», а
    # пары не было: «было» у них разные, №52 ушла вручную по своей причине — «ст. 87»): свойство с одним значением
    # (категория земель, вид разрешённого использования) две правки тома называют по-разному — противоречие при любом
    # режиме обеих, и у двух ручных тоже: эксперт внёс бы в том оба утверждения
    act = [e for e in plan if e.get("mode") != "skip" and e.get("shall")]
    for x_, e in enumerate(act):
        for f in act[x_ + 1:]:
            if str(f.get("number")) == str(e.get("number")):
                continue
            why_e = _attr_conflict(e, f)
            if why_e:
                clash.setdefault(id(e), []).append((f, why_e))
                clash.setdefault(id(f), []).append((e, _attr_conflict(f, e)))
    for e in plan:
        if id(e) not in clash:
            continue
        others = clash[id(e)]
        nums = ", ".join(dict.fromkeys(f"№{f['number']}" for f, _w in others))
        whys = "; ".join(dict.fromkeys(w for _f, w in others))
        e["conflict_with"] = list(dict.fromkeys(str(f["number"]) for f, _w in others))   # Т13в: пара — один раз
        why_c = f"противоречит правке {nums} того же тома ({whys}) — согласуйте и внесите вручную"
        if e["mode"] == "manual":
            # уже ручная по своей причине: причина остаётся первой (по её началу интерфейс и сдаточные узнают вид
            # строки), противоречие — следом; «Принять место» не предлагается — внесёт противоречие в том
            h0 = (e.get("hint") or "").rstrip("; ")
            e["hint"] = (h0 + "; " if h0 else "") + why_c
            e.pop("candidate", None)
            e["candidate_blocked"] = why_c
            continue
        e["hint"] = why_c
        e["candidate_blocked"] = e["hint"]
        if e.get("extra"):
            e["occurrences"] = 1 + len(e["extra"])      # PDF: выноска у каждого места фразы
        e["mode"] = "manual"
        e.pop("extra", None)
        e.pop("similar_places", None)
    done = [e for e in plan if _plan_windows(e)]
    for e in done:
        for f in plan:
            if f is e or str(f.get("number")) == str(e.get("number")) or f.get("mode") == "skip" or not f.get("shall"):
                continue
            why = _related_why(e, f, _plan_windows(e), wins_of(f))
            if not why:
                continue
            mode_f = {"replace": "внесена заменой", "insert": "вставлена", "manual": "вручную"}.get(f["mode"], f["mode"])
            e.setdefault("related", []).append({"number": str(f["number"]), "why": why, "mode": mode_f,
                                                "shall": decode_garbled(f.get("shall") or "")[:80]})
            mode_e = "внесена заменой" if e["mode"] == "replace" else "вставлена"
            note = f"та же тема, что в правке №{e['number']} ({mode_e}; {why}) — согласуйте формулировки"
            f["related_note"] = (f["related_note"] + "; " + note) if f.get("related_note") else note
    # v0.58, Т13в, п.2: две РУЧНЫЕ правки меняют один и тот же абзац тома (6.3 №1 и №4 — обе дописывают «Трасса объекта
    # проектирования не затрагивает…»; пока №1 шла заменой, у №4 было «⚠ та же тема, что в правке №1») — эксперт вносит
    # их в одно место: у обеих «та же тема, что в правке №N (вручную; тот же абзац тома)», если противоречия уже нет
    man = [e for e in plan if e.get("mode") == "manual" and e.get("shall") and e.get("was")]
    for x_, e in enumerate(man):
        for f in man[x_ + 1:]:
            if str(f.get("number")) == str(e.get("number")) or str(f.get("number")) in (e.get("conflict_with") or []):
                continue
            we, wf = wins_of(e), wins_of(f)
            if not any(i2 < i1 + k1 and i1 < i2 + k2 for i1, k1 in we for i2, k2 in wf):
                continue
            for a_, b_ in ((e, f), (f, e)):
                note = f"та же тема, что в правке №{b_['number']} (вручную; тот же абзац тома) — согласуйте формулировки"
                a_["related_note"] = (a_["related_note"] + "; " + note) if a_.get("related_note") else note


_HEAD_LINE_RX = re.compile(r"^\s*\d{1,2}(?:\.\d{1,2}){1,4}\.?\s+[А-ЯЁA-Z]")
# «____» — поле расчётного шаблона, а не заглушка «____ (уточнить)» сторожа новизны: подчёркивания берутся
# целиком (Т8: «_{3,}» откатывался на «___» внутри «____ (уточнить)», и у 5 строк — 6.1/6.2/6.3 №70, 6.3 №66,
# 6.3 №68 — была ложная причина «расчётная правка: шаблон с полями «____»»)
_CALC_FIELD_RX = re.compile(r"(?<!_)_{3,}(?!_)(?!\s*\(уточнить\))")
_META_RX = re.compile(r"см\.\s*поле|edit_shall|edit_was|<[^<>\n]{2,80}>|\{[^{}\n]{2,60}\}|"
                      r"\(существующ\w+\s+(?:строк|данн|текст|значен)[^)]{0,80}\)|см\.\s*(?:таблиц\w*\s*)?(?:выше|ниже)|"
                      r"паспорт\w*\s+проекта|служебн\w+\s+справк\w+|фрагмент\w*\s*\[\d+\]|раздел\w*\s+OOS\b|attachments|таблиц\w*\s+[XХ](?:[./][YУ])?\b|№\s*[\w\-]*(?:…|\.{3})|"
                      # ревизия R (apply, b_meta_anchor): точка внутри номера пункта («В раздел 7.1 добавить») не обрывает окно
                      r"^\s*в\s+раздел\w*\s+(?:[^.\n]|\.(?=\d)){0,60}?\bдобавить|"
                      # «(см. текст выше…)» с любыми словами между (интерфейс Т7: «Принять место» №18 вставил бы заглушку)
                      r"\(\s*см\.\s*[^)\n]{0,40}?(?:выше|ниже)[^)\n]{0,30}\)|см\.\s*(?:[а-яё]+\s+){1,3}(?:выше|ниже)|"
                      # журнал замен вместо текста тома (Т7, 6.3 №65: «ссылки заменены: ОНД-86 → …»)
                      r"(?:ссылк\w*|норматив\w*|документ\w*)[^.\n]{0,40}?замен[её]н\w*\s*:|\S\s*(?:→|->|=>)\s*\S", re.I | re.M)
# утверждение о документах, которых программа не видела (Т7, 6.3 №65: «договоры … заключены»,
# «указанные документы прилагаются»)
_DOCS_CLAIM_RX = re.compile(
    r"(?:договор\w*|лицензи\w*|документ\w*|соглашени\w*|разрешени\w*|выписк\w*)(?:[^.;\n]|\.(?=\s*[а-яё\d_№])){0,90}?"
    r"\b(?:заключ[её]н[ыао]?|прилага(?:ются|ется)|приложен[ыао]?|оформлен[ыао]?)(?![а-яё])|"
    # «согласованы с … (письмо № ___ от ___)» — согласование заявлено, документа нет (проверка 06.11, 6.1 №73);
    # «должны быть согласованы» — обычный текст тома, не ловится
    r"(?<!быть\s)(?<!должны\s)\bсогласован[ыао]?(?![а-яё])[^.;\n]{0,160}?№\s*_{2,}|"
    r"\b(?:заключ[её]н[ыао]?|оформлен[ыао]?)\s+(?:договор\w*|лицензи\w*|соглашени\w*)", re.I)
# указание исполнителю: предложение начинается с глагола ПРАВКИ в неопределённой форме («Пересчитать…»,
# «Указать…», «Дополнить…») или содержит «результат указать/внести…» (Т7, 6.2 №48). Глаголы мероприятий
# («выполнить рекультивацию», «исключить сброс») — обычный текст тома, их нет в списке
_INSTR_START_RX = re.compile(
    r"^(?:пересчитать|указать|привести\s+(?:значени|расч[её]т|таблиц|данн)|дополнить|добавить|заменить|уточнить|внести|"
    r"откорректировать|скорректировать|предоставить|приложить|запросить|перенести|удалить|отразить|актуализировать|"
    r"обновить|вписать)\b", re.I)
_INSTR_ANY_RX = re.compile(r"\bрезультат\w*\s+(?:указать|внести|привести|отразить)\b", re.I)


def _meta_hint(frag: str) -> str:
    """Понятная причина ручного размещения по найденной заглушке/указанию в «стало»."""
    f = (frag or "").strip()
    if f.startswith("<") or f.startswith("{"):
        return f"в «стало» заглушка — поля для заполнения («{f[:50]}»): заполнить данными и внести вручную"
    if re.search(r"→|->|=>", f):
        return "в «стало» запись изменения «было → стало», а не готовый текст тома — внести вручную"
    if re.search(r"edit_shall|edit_was|attachments", f, re.I):
        return "в «стало» служебная пометка вместо текста правки — текст правки написать вручную"
    if re.search(r"выше|ниже", f, re.I):
        return f"в «стало» ссылка «{f[:40]}» вместо самого текста правки — внести вручную"
    if re.search(r"замен[её]н", f, re.I):
        return "в «стало» перечень замен ссылок вместо текста тома — внести вручную"
    return f"в «стало» не текст правки, а указание/заглушка: «{f[:50]}»"


def _strip_instructions(shall: str) -> tuple[str, list[str]]:
    """«Стало» без предложений-указаний исполнителю → (текст, убранные указания)."""
    if not shall or _is_md_table(shall):
        return shall, []
    sents = re.split(r"(?<=[.!?;])\s+(?=[А-ЯЁA-Z«(•\-–—])", shall.strip())
    keep, instr = [], []
    for s_ in sents:
        if re.match(r"\s*(?:[•\-–—*]|\d{1,2}[.)]|[а-я]\))\s", s_):
            keep.append(s_)                       # пункт перечня (мероприятия) — текст тома
            continue
        core = s_.strip()
        if _INSTR_START_RX.match(core) or _INSTR_ANY_RX.search(core):
            instr.append(core)
        else:
            keep.append(s_)
    return (" ".join(keep).strip() if instr else shall), instr


def _num_set(t: str) -> set[str]:
    """Числа и номера текста: «3 827,05» = «3827.05», «№ 913», «10 месяцев» → {'3827.05', '913', '10'}."""
    s = decode_garbled(t or "")
    s = re.sub(r"(?m)^\s*\d{1,4}\s*$", " ", s)          # номер листа отдельной строкой (цитата из PDF) — не содержание
    s = re.sub(r"(?<=\d)[\s  ](?=\d{3}(?!\d))", "", s)           # разряды через пробел
    return {m.group(0).replace(",", ".") for m in re.finditer(r"\d+(?:[.,]\d+)*", s)}


def _same_text(a: str, b: str) -> bool:
    """Процент похожести не доказывает тождество слов или реквизитов."""
    from ..quote_values import difference

    def clean(t):
        # Отдельная цифра может быть количеством («100\nлитров»). Оставляем
        # только характерный случай из PDF с отступом перед новой фразой.
        page = re.match(r"^[ \t]*(\d{1,4})[ \t]+\r?\n(?=([А-ЯЁ][а-яё]{3,})\s)", t or "")
        if page and not difference(page[1], page[1] + " " + page[2]):
            return t[page.end():]
        return t or ""

    left, right = clean(a), clean(b)
    if left != a and right != b and _norm(a) != _norm(b):
        return False
    a, b = left, right
    na, nb = _norm(a), _norm(b)
    if not na or na != nb:
        return False
    # Без знаков совпадают, например, обозначения приборов АБ-В и А-БВ.
    # Тире между словами и переносы строк не входят в обозначения.
    def markers(text):
        text = re.sub(r"(?<=\w)[‐‑‒–—−](?=\w)", "-", decode_garbled(text).lower().replace("ё", "е"))
        return re.findall(r"\b\w+(?:-\w+)+|[<>≤≥=%‰]", text)

    if markers(a) != markers(b):
        return False
    numbers = _num_set(a)
    if numbers != _num_set(b):
        return False                      # и «1,5 м» ≠ «15 м», хотя без знаков строки равны
    if numbers or any(ch in (a or "") + (b or "") for ch in "±∓+"):
        if difference(decode_garbled(a), decode_garbled(b)):
            return False
    return _meaning_words(a) == _meaning_words(b)


# Т9 (проверка доработки X): слова, которые меняют смысл фразы при тех же числах, — отрицание и сравнение. Абзац тома
# с одним лишним «не» («…превышения ПДК не выявлены…») при сходстве 0,98 и тех же числах считался ТОЙ ЖЕ фразой:
# доп. место правки заменялось «стало» первого места, а «стало», отличное от «было» одним «не», — «менять нечего»
_MEANING_WORDS = frozenset(("не", "ни", "нет", "без", "кроме"))
_MEANING_STEMS = ("более", "менее", "больше", "меньше", "выше", "ниже", "свыше", "максимальн", "минимальн",
                  "запрещ", "разреш", "допуска", "допустим", "недопуст")


def _meaning_words(t: str) -> list[str]:
    """Отрицания и слова сравнения текста по порядку (основа: «допускается» → «допуска»), для _same_text."""
    out = []
    for w in re.findall(r"[а-яё]+", decode_garbled(t or "").lower().replace("ё", "е")):
        if w in _MEANING_WORDS:
            out.append(w)
            continue
        stem = next((x for x in _MEANING_STEMS if w.startswith(x)), "")
        if stem:
            out.append(stem)
    return out


def _dry_place(ix: "_Index", was: str, shall: str, remark: str, used: set[int]) -> str:
    """Где в томе «было» и чем была бы опасна замена — для причины ручной строки, когда правку не вносим по
    содержанию (расчётное замечание, «ПРАВКА НЕ ЗАВЕРШЕНА»): место ничего не занимает (used не меняется)."""
    if not was:
        return ""
    i, k, s = ix.find(was, used)
    if i < 0 or s < REPLACE_MIN_SCORE:
        # v0.62 (аудит, C-03): цитата стоит в томе дословно, но программа её место не берёт (таблица по ячейкам длиннее
        # окна поиска) — причина сразу, а не после того, как эксперт заполнит заглушки и отметит «внести»
        _ww = _whole_was_reason(ix, was)
        if _ww:
            return "; " + _ww
    if i < 0 or s < 0.5:
        return ""
    place = decode_garbled(" ".join(ix.text[i:i + k]))[:100]
    if s < REPLACE_MIN_SCORE:
        return f"; похожее место в томе: «{place}»"
    i, k, _kept = _trim_window(ix, i, k, was, used)
    bad = _unsafe_replace(ix, i, k, was) or _off_topic(ix, i, k, was, remark) or _list_boundary(ix, i, k, was) \
        or _loses_info(was, shall) or _loses_terms(was, shall) or _orphan_tail(ix, i, k, was) \
        or _list_to_paragraph(ix, i, k, shall) or _loses_fkko(was, shall) or _dup_below(ix, i, k, shall) \
        or _stale_near_window(ix, i, k, shall)
    # v0.58, Т13в, п.1: причина при замене — целиком, без обрыва посреди слова («правка шире найденной ц»)
    return f"; «было» в томе: «{place}»" + (f"; при замене: {clip_phrases(bad, 300)}" if bad else "")


def _occ_core(ix: "_Index", i: int, k: int, was: str) -> str:
    """Т9: текст самой цитаты «было» в окне тома [i, i+k) — без того, что на первой и последней строке окна стоит до
    и после неё (это сохраняется при замене, _span_context). По нему решается, та же ли это фраза (_same_text)."""
    lines = [ix.text[j] for j in range(i, min(len(ix.text), i + k))]
    wt = "\n".join(decode_garbled(t) for t in lines).strip()
    pre, post = _span_context(lines, was)
    if pre and wt.startswith(pre):
        wt = wt[len(pre):]
    if post:
        j = wt.rfind(post)
        if j > 0:
            wt = wt[:j]
    return wt.strip(" \n,;:")


# заголовок пункта с номером («2.1.4. Характер землепользования…», «1. Общие сведения», «3 ОХРАНА НЕДР»)
_SECTION_HEAD_RX = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,4})\.?\s+[А-ЯЁA-Z][А-ЯЁа-яёA-Za-z]{2,}")


def _section_of(ix: "_Index", i: int) -> str:
    """Т9: пункт тома, где стоит строка i, — для перечня и PDF у правки в нескольких местах («п. 1», «п. 2.1.4») и у
    предупреждения «похожий текст есть ещё в п. …». Ближайший заголовок выше (до 600 строк): с номером — «п. N», без
    номера ЗАГЛАВНЫМИ — «раздел «…»»; не оглавление, не колонтитул, после заголовка идёт текст. Нет — «»."""
    n = len(ix.text)
    for j in range(min(i, n - 1), max(-1, i - 600), -1):
        if j in ix.toc or j in ix.noise:
            continue
        t = decode_garbled(ix.text[j]).strip()
        if not t or len(t) > 140 or "\t" in t:
            continue
        m = _SECTION_HEAD_RX.match(t)
        caps = j in ix.caps_head_lines and (j - 1) not in ix.caps_head_lines
        if not (m or caps) or ix._is_front_matter(j):
            continue
        if sum(1 for q in range(j + 1, min(n, j + 7)) if len(ix.text[q]) > 60) < 2:
            continue                       # строка таблицы/перечня «1 Земли…», а не заголовок пункта
        if m and not caps and not t.isupper() and _list_item_line(ix, j, m.group(1)):
            continue                       # v0.62 (A-02): «2. Работы должны выполняться…» — пункт перечня, не раздел
        return f"п. {m.group(1)}" if m else f"раздел «{t[:50]}»"
    return ""


_LIST_ITEM_SPAN = 15


def _list_item_line(ix: "_Index", j: int, num: str) -> bool:
    """v0.62 (A-02): строка j с одноуровневым номером «N.» — пункт нумерованного перечня, а не заголовок раздела: рядом
    (до 15 строк) стоит соседний пункт того же перечня — «N−1.» выше или «N+1.» ниже. №73 на примере: «было» начиналось
    с «2. Работы должны выполняться в строгом соответствии с Проектом…» (перечень мероприятий в п. 4.4), и строка тома
    получала адрес «Том 6.2, п. 2». Составные номера («4.4», «2.1.4») и заголовки ЗАГЛАВНЫМИ не трогаются."""
    if "." in num or not num.isdigit():
        return False
    k = int(num)
    n = len(ix.text)

    def _has(v: int, lines) -> bool:
        pref = f"{v}."
        pref2 = f"{v})"
        for q in lines:
            if q < 0 or q >= n or q in ix.toc:
                continue
            t = decode_garbled(ix.text[q]).lstrip()
            if (t.startswith(pref) or t.startswith(pref2)) and len(t) > len(pref) and t[len(pref)] in " \t ":
                return True
        return False
    return (k > 1 and _has(k - 1, range(j - _LIST_ITEM_SPAN, j))) or _has(k + 1, range(j + 1, j + 1 + _LIST_ITEM_SPAN))


def _keep_lines(ix: "_Index", i: int, k: int) -> list[int]:
    """Т8, A10: строки внутри окна замены, которые НЕ стираются, — штамп/колонтитул листа и номер листа рядом со
    штампом (окно через границу страницы PDF-конверсии); первая строка окна принимает новый текст."""
    out: list[int] = []
    for j in range(i + 1, i + k):
        t = ix.text[j]
        if _stamp_line(t):
            out.append(j)
        elif _page_num_line(t) and any(_stamp_line(ix.text[q]) for q in (j - 1, j + 1) if 0 <= q < len(ix.text)):
            out.append(j)
    return out


# Т8, Б-Т8-3 (доработка 13.11): подпись таблицы в начале строки — «Таблица 3.2 – …», «Табл. 5.11»
_CAPTION_LINE_RX = re.compile(r"^\s*(?i:табл(?:ица|\.))\s*№?\s*[\dА-ЯЁA-Z]")
# кандидат места («Принять место») — не ниже этого сходства: 6.2 №30 при 58 % затёр 9 строк, включая подпись табл. 3.2
CANDIDATE_MIN_SCORE = 0.60


def _window_service(ix: "_Index", i: int, k: int, shall: str = "", stamps: bool = True) -> str:
    """Т8, Б-Т8-3: окно тома [i, i+k) захватывает подпись таблицы («Таблица 3.2 – …»), заголовок пункта
    («3.2. Климат…» или ЗАГЛАВНЫМИ) или штамп листа — «» если нет. Такое окно не предлагается кандидатом места и
    не заменяется по принятому месту (6.2 №30: замена стёрла подпись и название табл. 3.2). Подпись/заголовок,
    которые «стало» повторяет (shall), окно может содержать — замена их сохранит."""
    sh = _norm(shall) if shall else ""
    for j in range(i, min(len(ix.text), i + k)):
        t = decode_garbled(ix.text[j]).strip()
        if not t:
            continue
        if stamps and _stamp_line(t):
            return f"штамп листа «{t[:40]}»"
        what = "подпись таблицы" if _CAPTION_LINE_RX.match(t) else \
            "заголовок пункта" if (_HEAD_LINE_RX.match(t) or j in ix.caps_head_lines) else ""
        if what and not (sh and _norm(t)[:40] and _norm(t)[:40] in sh):
            return f"{what} «{t[:60]}»"
    return ""


def _eats_caption(ix: "_Index", i: int, k: int, shall: str) -> str:
    """Т8, Б-Т8-3: окно замены (после _trim_window — заголовок на краю уже вынесен в kept) содержит подпись
    таблицы или заголовок пункта, которых нет в «стало», — замена стёрла бы их (6.2 №30 по принятому месту:
    абзац п. 3.2, подпись и название табл. 3.2). Штамп внутри окна сохраняет _keep_lines — здесь не судим."""
    svc = _window_service(ix, i, k, shall, stamps=False)
    return f"замена стёрла бы {svc} (в «стало» её нет)" if svc else ""


def _candidate(text: str, score: float, e: dict, note: str = "") -> dict:
    """Кандидат места для кнопки «Принять место»: текст, сходство (интерфейс показывает его у кнопки) и
    предупреждения — сходство ниже порога замены, неподтверждённые числа «стало» (Т8, Б-Т8-3)."""
    c = {"text": text, "score": round(score, 2)}
    if note:
        c["note"] = note
    warn = []
    if score < REPLACE_MIN_SCORE:
        warn.append(f"сходство {int(round(score * 100))} % — ниже {int(REPLACE_MIN_SCORE * 100)} %: сверить место")
    if e.get("unsup_numbers"):
        warn.append("числа без подтверждения: " + "; ".join(str(x) for x in e["unsup_numbers"][:4]))
    if warn:
        c["warn"] = warn
    return c


def _mark_src(a: dict, was: str, tok: str = "") -> dict:
    """Т8, Б-Т8-5: флаги ответа для пометок у значения (answers_table.mark_text): сущности без источника — из всех
    списков (ответ, «стало», правки по томам, «что приложить», реквизиты первичной проверки), неподтверждённые и
    расчётные числа. Статус «edited» — только пометка, без замены заглушкой: «____ (уточнить)» план ставит сам
    (_defuse_requisites), а в ручном файле эксперт должен видеть, ЧТО предложил ИИ и что не подтверждено.
    v0.59b, Т14а, п.2 (№12): и значения, подставленные программой (filled_values этого тома), — mark_text не ставит
    «[⚠ число не подтверждено]» у числа, которое программа взяла из тома/источника со страницей."""
    ents: list[str] = []
    for k in ("unsupported_entities", "unsupported_entities_shall", "unsupported_entities_att"):
        for x in a.get(k) or []:
            if str(x).strip() and str(x) not in ents:
                ents.append(str(x))
    side = a.get("unsupported_numbers_side")
    return {"status": "edited", "unsupported_entities": ents,
            "unsupported_requisites": [str(x) for x in (a.get("unsupported_requisites") or [])],
            "unsupported_numbers": [str(x) for x in (a.get("unsupported_numbers") or [])],
            "unsupported_numbers_side": dict(side) if isinstance(side, dict) else {},
            "calc_numbers": [str(x) for x in (a.get("calc_numbers") or [])], "edit_was": was,
            # аудит v0.62 (B, П3): пометки «[⚠ реквизит тома заменён — нет в источниках]» и значения ИЗА — и в ручном
            # файле, PDF и перечне (answers_table._mark_t13 читает эти поля; раньше сюда они не передавались)
            "requisite_swaps": [str(x) for x in (a.get("requisite_swaps") or [])],
            "iza_param_conflicts": [str(x) for x in (a.get("iza_param_conflicts") or [])],
            # v0.63, круг 3 (решение по R63-05): подтверждения эксперта («реквизит верен») — пометка у такой записи в
            # ручном файле, перечне и выноске PDF та же, что в сдаточных: «… — реквизит подтверждён экспертом»
            "confirmed_requisites": [str(x) for x in (a.get("confirmed_requisites") or [])],
            "filled_values": filled_for(a, tok),
            # v0.62 (A-03): ссылка на другой том ООС — пометка у неё в ручном файле, перечне и PDF
            "foreign_volume_refs": [str(x) for x in (a.get("foreign_volume_refs") or []) if str(x) != str(tok)],
            # R-A-07: ПК томов по титулам не известен — мягкая пометка «проверить ссылку» (правка не уходит в ручные)
            "foreign_volume_soft": [str(x) for x in (a.get("foreign_volume_soft") or []) if str(x) != str(tok)],
            # v0.63 (A-13, п. 3): ссылка ИИ «том X, стр. N» не подтверждена — пометка у неё в ручном файле, перечне, PDF
            "page_refs_unconfirmed": [dict(r) for r in (a.get("page_refs_unconfirmed") or []) if isinstance(r, dict)]}


def _marked(text: str, e: dict, numbers: bool = True) -> str:
    """Текст с пометками у неподтверждённых значений — те же правила, что в сдаточных (answers_table.mark_text):
    «[⚠ нет в источниках]» после сущности, «[⚠ число не подтверждено]» / «[⚠ расчётное — до расчёта]» после числа
    с единицей. Пометки уже стоят — повторно не ставятся. Модуль пометок не загрузился — текст как есть."""
    ms = e.get("mark_src")
    if not text or not ms:
        return text
    try:
        from .answers_table import mark_text
        return mark_text(text, ms, numbers=numbers)
    except Exception:  # noqa: BLE001 — пометки вторичны, ручной файл важнее
        return text


def _ent_note(x: str) -> str:
    """Сущность для причины ручного внесения — с видом, если он не очевиден (Т8, Б-Т8-5)."""
    if _conflict_label(x):
        return f"{x} (реквизиты расходятся со справочником нормативов)"
    if _METH_CODE_RX.fullmatch(x):
        return f"{x} (кода нет в справочнике и в источниках)"
    return x


def _drop_if_empty(par) -> bool:
    """Т8, A10: удалить абзац, опустевший после переноса его текста в первую строку замены (6.1 №7 — 3, 6.2 №42 —
    9 пустых абзацев). Только обычный абзац ТЕЛА: не ячейка таблицы и не рамка; без рисунков, полей, закладок-
    якорей, примечаний, разрывов раздела/страницы. → удалён ли."""
    from docx.oxml.ns import qn
    el = par._p
    parent = el.getparent()
    if parent is None or parent.tag != qn("w:body"):
        return False
    # Т9 (ревизия кода, регрессия Т8): формула Word (m:oMath, m:oMathPara) и символ w:sym — не текст w:t, _blank_par_text
    # их не стирает, а абзац с ними считался пустым и удалялся вместе с формулой/символом
    bad = {qn(t) for t in ("w:drawing", "w:pict", "w:object", "w:fldChar", "w:fldSimple", "w:instrText",
                           "w:bookmarkEnd", "w:txbxContent", "w:sectPr", "w:pageBreakBefore",
                           "w:footnoteReference", "w:endnoteReference", "w:commentRangeStart", "w:commentRangeEnd",
                           "w:commentReference", "w:sdt", "w:ins", "w:del", "w:moveFrom", "w:moveTo",
                           "m:oMath", "m:oMathPara", "w:sym", "w:control", "w:ruby")}
    # закладка — якорь ссылок и оглавления: абзац с ней не удаляется; служебные закладки Word («_GoBack» — место
    # последней правки, «_Hlk…» — скрытые якоря копирования) не держат абзац, только если и начало, и конец — в нём
    marks = {b.get(qn("w:id")): (b.get(qn("w:name")) or "") for b in el.iter(qn("w:bookmarkStart"))}
    ends = {b.get(qn("w:id")) for b in el.iter(qn("w:bookmarkEnd"))}
    for bid, name in marks.items():
        if not (name == "_GoBack" or name.startswith("_Hlk")) or bid not in ends:
            return False
    service_ids = set(marks)
    for ch in el.iter():
        tag = ch.tag
        if not isinstance(tag, str):
            continue
        if tag == qn("w:bookmarkEnd") and ch.get(qn("w:id")) in service_ids:
            continue
        if tag in bad or tag.endswith("}AlternateContent"):
            return False
        if tag == qn("w:br") and ch.get(qn("w:type")) in ("page", "column"):
            return False
        if tag == qn("w:t") and (ch.text or "").strip():
            return False
    parent.remove(el)
    return True


def _trim_window(ix: "_Index", i: int, k: int, was: str, used: set[int]) -> tuple[int, int, list[int]]:
    """Окно замены по ФАКТИЧЕСКИ совпавшим строкам (тестировщик №4): строки с
    краёв, которых в «было» нет, не стираются; заголовок пункта, попавший в
    «было», остаётся строкой (kept); окно, оборванное на переносе «коэффици-»,
    дотягивается до следующей строки."""
    wg = _grams(_norm(was))

    def cover(j: int) -> float:
        g = _grams(ix.norm[j])
        return (len(g & wg) / len(g)) if g else 1.0
    while k > 1 and cover(i + k - 1) < 0.3:
        k -= 1
    while k > 1 and cover(i) < 0.3:
        i += 1
        k -= 1

    def edge_service(j: int, lead: bool) -> bool:
        # Т8, A10: служебная строка листа на краю окна — штамп, «стр. 81», номер листа (6.2 №42: «было» начиналось
        # с номера листа «80», он стирался заменой). Номер листа — только если он не часть фразы: в начале окна
        # дальше идёт новая фраза (заглавная), в конце — перед ним фраза закончилась
        t = ix.text[j]
        if _stamp_line(t):
            return True
        if _page_num_line(t):
            if lead:
                nx = decode_garbled(ix.text[j + 1]).strip() if j + 1 < len(ix.text) else ""
                return nx[:1].isupper()
            pv = decode_garbled(ix.text[j - 1]).rstrip() if j > 0 else ""
            return pv[-1:] in ".!?:;"
        return False
    while k > 1 and edge_service(i, True):
        i += 1
        k -= 1
    while k > 1 and edge_service(i + k - 1, False):
        k -= 1
    kept: list[int] = []
    # заголовок = строка с номером пункта («3.3.1. Воздействие…») либо ЗАГЛАВНЫМИ; строка
    # обычного регистра из эвристики заголовков — НЕ заголовок (18.09: первая строка
    # абзаца «Территория размещения…» считалась заголовком, и замена легла в хвост фразы)
    if k > 1 and (_HEAD_LINE_RX.match(decode_garbled(ix.text[i])) or i in ix.caps_head_lines):
        end_ = min(ix.heading_end(i), i + k - 2)
        kept = list(range(i, end_ + 1))
        k -= len(kept)
        i = end_ + 1
    last = i + k - 1
    tail = decode_garbled(ix.text[last]).rstrip()
    nxt = last + 1
    if tail[-1:] in "-‐‑" and nxt < len(ix.text) and nxt not in used and nxt not in ix.noise \
            and nxt not in ix.holders and nxt not in ix.head_lines:
        k += 1
    return i, k, kept


# «приложение» из ответа ИИ, которое на деле норматив (его в том не вкладывают)
_NORMATIVE_ATT_RX = re.compile(
    r"^\s*(?:ГОСТ|СП\s|СНиП|СанПиН|Федеральн\w+\s+закон|Постановлени\w+\s+Правительств|Приказ\s+Мин|Распоряжени\w+\s+Правительств|"
    r"Методическ\w+\s+(?:пособи|указани|рекомендаци)|Кодекс|ФЗ\b)", re.I)
# прежнее правило «таблица пересчитана» (до Т9); план и детектор теперь судят _done_claim — оставлено для старых импортов
_DONE_CLAIM_RX = re.compile(
    r"(?:таблиц\w*|расч[её]т\w*|значени\w*|показател\w*|данны\w*|плат\w*|объ[её]м\w*)(?:[^.;\n]|\.(?=\d)){0,80}?"
    r"\b(?:пересчитан\w*|обновлен\w*|уточнен\w*|откорректирован\w*|актуализирован\w*|приведен\w*\s+в\s+соответстви\w*|"
    r"дополнен[аоы]?\s+(?:столбц|строк|граф|данн|сведени))",
    re.I)
_ORG_RX = re.compile(
    r"(?<!\w)(?i:ООО|ОАО|ЗАО|ПАО|АО|ФГБУ|ФГАУ|ФГБНУ|ФБУ|ФБУЗ|ФГУП|ГУП|МУП|ГБУ|ГКУ|ИП)\s*"
    r"(?:(?i:НТЦ|НПП|НИИ|НПО)\s*)?[«\"][^«»\"]{1,300}[»\"]|"
    r"(?:Департамент|Управлени[ея]|Комитет|Министерств[оа]|Служб[аы]|Инспекци[яи])\s+[а-яё][а-яё \-]{4,70}|"
    # Т8, Б-Т8-5: «отделом дорожного мониторинга», «отдела транспортного планирования» (6.1 №10, в корпусе 0)
    # Т9: стратиграфия — «отдел(а) девонской системы», «отдел … яруса/подъяруса/серии» — геология, не организация
    r"(?<![А-Яа-яЁё])[Оо]тдел(?:а|у|ом|е|ы|ов)?(?!\s+(?:[а-яё\-]+(?:ой|ей|ого|его)\s+){1,2}(?:систем|подъярус|ярус|"
    r"сери[ийя]|свит|горизонт|эратем|эонотем)\w*)\s+[а-яё][а-яё\-]{3,}(?:\s+[а-яё][а-яё\-]{3,}){0,3}|"
    r"\b[А-ЯЁ][а-яё]*надзор[а-яё]*", re.U)
_TITLE_AFTER_REF_RX = re.compile(
    r"(?:№\s*(?:[^\W\d]|[/\-–‑])*\d[\w/\-–‑]*|(?<!\d)\d+-ФЗ)(?:\s*от\s*[\d.]+(?:\s*г\.?)?)?\s*[«\"]([^»\"\n]{12,160})[»\"]")
_DATE_LAW_RX = re.compile(r"(?:кодекс\w*|закон\w*|ФЗ)[^.;\n]{0,40}?\bот\s+(\d{1,2}\.\d{1,2}\.\d{4})", re.I)


# ───── Т8, A1(а): «стало» — заявление о сделанной работе или служебный текст, а не текст тома ─────
# Реальные случаи прогона 6: «В разделе ПМООС (Том 6.2, п.5.7; п.5.8) добавлено описание…» (6.2 №45),
# «(том 6.1, п.5.7, п.5.8) уточняются…» (6.1 №21), «В приложение 6 включены…» (6.3 №60), «В разделе ПМООС
# уточнено…» (6.3 №51), «проведена оценка… Расчет размера вреда выполнен…» (6.2 №46), «Расчёт выполнен…»
# при расчётном замечании (6.1 №13, 6.3 №58). Кнопка «Принять место» вставляла это в тело тома.
# Сам том о своих правках не пишет: ссылка на САМ документ + глагол сделанного изменения = заявление.
# «Расчёт рассеивания выполнен по программе УПРЗА «Эколог» (версия 4.70)» — обычный текст тома: «расчёт
# выполнен» — заявление только без результата И при расчётном замечании или ссылке на сам документ.
# Перекрёстная проверка Т8 (F1, R1): обычные фразы тома тоже ловились — «Мероприятия по ООС включены в сметную
# документацию», «Согласно проектной документации … включены очистные сооружения», «Результаты расчёта выбросов
# включены в таблицу 3.2», «СЗЗ уточнена в п. 3.1 и составляет 100 м», «Оценка шумового воздействия выполнена в
# соответствии с СП 51.13330.2011», «Для оценки … почв было произведено обследование». Поэтому ссылки на сам документ
# делятся на СИЛЬНЫЕ (раздел ПМООС/ООС, «в ПМООС», «том 6.1») — заявление при любом глаголе изменения — и СЛАБЫЕ
# («в проектную документацию»): с ними заявление, только если в предложении нет результата (числа с единицей).
# «В п./таблице/приложении N» — ссылка внутрь текста тома, не на сам документ: заявлением не считается (доработка 13.11).
# Сильная ссылка на сам раздел ООС: «в разделе ПМООС», «раздел ООС», «в ПМООС»; голое «ООС» («мероприятия по ООС»)
# и «ПМООС» без «в»/«раздел» — обычные слова тома
_SELF_OOS_RX = re.compile(
    r"раздел\w*\s+(?:пмоос|моос|оос|овос)(?![а-яё])|(?<![а-яё])(?:в|во)\s+(?:пмоос|моос)(?![а-яё])", re.I)
# проектная документация — только как МЕСТО правки («в проектную документацию внесены», «в проектной документации
# уточнена»); «согласно проектной документации», «в составе проектной документации» — обычные фразы тома
_SELF_PD_RX = re.compile(r"(?<![а-яё])(?:в|во)\s+проектн(?:ую|ой)\s+документаци(?:ю|и)(?![а-яё])", re.I)
_SELF_VOL_RX = re.compile(r"(?<![а-яё])том\w{0,2}\s*№?\s*\d+(?:\.\d+)+", re.I)
_SELF_WEAK_RX = re.compile(
    r"(?<![а-яё])(?:в|во)\s+(?:п\.|пп\.|пункт\w*|подраздел\w*|раздел\w*|приложени\w*|таблиц\w*|табл\.)\s*№?\s*\d", re.I)
_DONE_VERB_RX = re.compile(
    r"(?<![а-яё])(?:добавлен|уточнен|включен|внесен|дополнен|откорректирован|скорректирован|исправлен|"
    r"актуализирован|переработан|заменен|изменен|пересчитан|обновлен)[аоы]?(?![а-яё])|"
    r"(?<![а-яё])(?:уточняются|дополняются|добавляются|вносятся|корректируются|включаются)(?![а-яё])|"
    r"дополнительно\s+учтен[аоы]?(?![а-яё])", re.I)
# только при ссылке на САМ раздел ООС («в разделе ПМООС учтены/отражены/приведены…»): «в таблице 3.2 учтены
# фоновые концентрации», «сведения приведены в томе 1.2» — обычные фразы тома
_DONE_VERB_STRONG_RX = re.compile(r"(?<![а-яё])(?:учтен|отражен|приведен)[аоы]?(?![а-яё])", re.I)
# «проведена (ориентировочная) оценка …», «Оценка … выполнена»: оценка — подлежащее, глагол согласован с ней.
# «Для оценки … было произведено обследование» (оценки — не подлежащее) — обычный текст тома (Т8, проверка R1)
_ASSESS_ADJ = r"(?:[а-яё]+(?:ая|ое|ые|ие|ой|ий|ый|ей|ую)\s+)"
_ASSESS_DONE_RX = re.compile(
    r"(?<![а-яё])(?:провед[её]н|выполнен|произвед[её]н)(?:а\s+" + _ASSESS_ADJ + r"{0,2}оценка|"
    r"ы\s+" + _ASSESS_ADJ + r"{0,2}оценки)(?![а-яё])|"
    r"(?<![а-яё])оценка(?:\s+[^\s.;]+){0,6}?\s+(?:провед[её]н|выполнен|произвед[её]н)а(?![а-яё])", re.I)
# названа методика/норматив/программа ПОСЛЕ «оценка выполнена»: «… выполнена в соответствии с СП 51.13330.2011» —
# так том описывает метод (Т8, проверка F1); заявлением это будет только при расчётном замечании или «в разделе ПМООС»,
# как «Расчёт рассеивания выполнен по программе УПРЗА…»
_METHOD_AFTER_RX = re.compile(
    r"в\s+соответствии\s+с|согласно|(?<![а-яё])по\s+(?:методик|программ|СП(?![а-яё])|ГОСТ|РД(?![а-яё])|МУ(?![а-яё])|"
    r"СанПиН|приказ|постановлени|указани|рекомендаци|норматив|требовани)|"
    r"с\s+(?:использованием|применением|помощью|уч[её]том\s+требовани)|на\s+основании\s+(?:методик|требовани|норматив)",
    re.I)
_CALC_DONE_RX = re.compile(
    r"(?<![а-яё])расч[её]т\w*(?:\s+[^\s.;]+){0,8}?\s+(?:выполнен|произвед[её]н|провед[её]н)[аоы]?(?![а-яё])|"
    r"(?<![а-яё])(?:выполнен|произвед[её]н|провед[её]н)[аоы]?\s+расч[её]т\w*", re.I)
_FUTURE_RX = re.compile(
    r"(?<![а-яё])(?:будет|будут)\s+(?:[а-яё]+\s+)?(?:представлен|внесен|добавлен|дополнен|пересчитан|"
    r"откорректирован|скорректирован|уточнен|выполнен)\w*", re.I)
_FUTURE_CTX_RX = re.compile(r"после\s+получени|дополнительн|позднее|отдельн\w+\s+(?:документ|письм|том)", re.I)
_CHANGES_DONE_RX = re.compile(
    r"(?<![а-яё])(?:внесен|выполнен|произвед[её]н)[аоы]?\s+(?:соответствующ\w+\s+|необходим\w+\s+)?"
    r"(?:изменени|правк|корректировк|исправлени)\w*|"
    r"(?<![а-яё])(?:изменени|правк|корректировк|исправлени)\w*\s+(?:[^\s.;]+\s+){0,3}?(?:внесен|выполнен|произвед[её]н)[аоы]?(?![а-яё])",
    re.I)
_REMARK_REF_RX = re.compile(
    r"(?:(?<![а-яё])по|согласно|в\s+соответствии\s+с|во\s+исполнени\w*|в\s+ответ\s+на)\s+замечани\w*|"
    r"замечани\w*\s+(?:эксперт\w*|госэксперт\w*|экспертиз\w*)", re.I)
# результат расчёта/оценки в самом «стало»: число с единицей, «составляет», «не превышает» и т. п. Год документа
# («от 12.03.2025 г.», «в 2023 году») и части даты — не результат (Т8, доработка: «В приложение 6 включены письма
# … от 12.03.2025 г.» иначе считалось бы предложением с результатом)
_RESULT_RX = re.compile(
    r"(?<![\d.,])(?!(?:19|20)\d{2}\s*(?:г(?:\.|ода|оду|(?![а-яё/]))|год(?:а|у)?(?![а-яё])))"
    r"\d+(?:[.,]\d+)?\s*(?:%|‰|пдк|дб|руб|шт|чел|га|сут|мес|лет|год|т/год|г/с|мг/м|м[²³23]?|км|т(?![а-яё])|кг|г(?![а-яё])|л(?![а-яё]))|"
    r"составля\w*|состав(?:ит|ил[аои]?)(?![а-яё])|не\s+превыша\w*|превышени\w*\s+(?:не|нет)|показал\w*|"
    r"в\s+пределах\s+(?:норм|допуст)", re.I)


_NO_CALC = re.compile(
    r"(?:нет|отсутству[ею]т|[-–—]|нет расчетных задач(?: по (?:данному |этому )?замечанию)?|"
    r"расчетных задач нет|без расчета|(?:(?:новый |повторный )?(?:пересчет|(?:пере)?расчет)[аы]? )?"
    r"не (?:требу[ею]тся|нужен|нужны)(?: по (?:данному |этому )?замечанию)?|"
    r"не требуется (?:пересчет|(?:пере)?расчет)а?)[.!]?"
)


def calc_task_real(calc_task: str) -> bool:
    """ЕДИНОЕ ПРАВИЛО (Т9, для docx_writer, block1_answers и answers_table): «Задание расчётчику» — задание по
    существу. «Нет расчётных задач…», «Расчёт не требуется», «без расчёта» — так ИИ иногда заполнял поле (6.3 №66),
    это не задание: замечание не расчётное, «нужен расчёт» и «ПРАВКА НЕ ЗАВЕРШЕНА» по нему не ставятся."""
    t = " ".join(str(calc_task or "").casefold().replace("ё", "е").split())
    # «Расчёт не требуется по шуму. Пересчитать плату» — не чистое отрицание.
    if not t or _NO_CALC.fullmatch(t):
        return False
    # Уточнение исходных данных бывает длинным, в том числе со ссылкой
    # на таблицу. Самостоятельная расчётная задача отменяет отрицание.
    parts = re.split(r"\s*[;,.–—-]\s*", t, maxsplit=1)
    if len(parts) == 2 and _NO_CALC.fullmatch(parts[0]) and re.match(
            r"(?:требуется )?(?:лишь |только )?(?:уточн(?:ение|ить)\b|откорректировать ссылку\b)", parts[1]):
        return bool(re.search(r"расчет(?!н)|пересчет|счит|вычисл|определить|подсч|калькул|моделир|"
                              r"оценить|обосновать|выполнить|провести", parts[1]))
    return True


def _calc_real(ct) -> bool:
    """Прежнее имя calc_task_real (Т9: оставлено для старых вызовов)."""
    return calc_task_real(ct)


# Т9 (единое правило, ревизия кода: «В расчетах также не учтены выбросы…» считалось заявлением о расчёте): ОТРИЦАНИЕ —
# глагол сделанного после «не» («не учтены», «расчёт не выполнен», «не были внесены», «не будет представлен») — это
# обычный текст тома, а не заявление о сделанной работе
_NEG_BEFORE_RX = re.compile(r"(?<![а-яё])не\s+(?:(?:был[аио]?|были|будет|будут|ещ[её]|пока|полностью)\s+)?$", re.I)
_CLAIM_VERB_RX = re.compile(
    r"(?<![а-яё])(?:добавлен|уточнен|включен|внесен|дополнен|откорректирован|скорректирован|исправлен|актуализирован|"
    r"переработан|заменен|изменен|пересчитан|обновлен|учтен|отражен|приведен|выполнен|провед[её]н|произвед[её]н|"
    r"представлен)[аоы]?(?![а-яё])|(?<![а-яё])(?:уточня|дополня|добавля|внося|корректиру|включа)(?:ют|е)тся(?![а-яё])",
    re.I)


def _negated(st: str, m: "re.Match") -> bool:
    """Т9: найденный фрагмент заявления отрицается — его глагол сделанного стоит после «не» (± «был/будет/ещё»). Нет
    глагола внутри фрагмента («по замечанию») — смотрим перед самим фрагментом."""
    verbs = list(_CLAIM_VERB_RX.finditer(st, m.start(), m.end()))
    if not verbs:
        return bool(_NEG_BEFORE_RX.search(st[max(0, m.start() - 30): m.start()]))
    return any(_NEG_BEFORE_RX.search(st[max(0, v.start() - 30): v.start()]) for v in verbs)


# Т9: заявление «таблица 7.5 пересчитана», «значения уточнены» — только КРАТКОЕ причастие («уточнены»), не прилагательное
# («с учётом уточнённых данных» — №75) и не обещание («будет пересчитан» — №11: его судит _FUTURE_RX).
# Т9 (проверка доработки X): заявление «таблица пересчитана» ищется от ГЛАГОЛА (краткого причастия) назад к подлежащему
# в той же части фразы. Раньше бралось совпадение _DONE_CLAIM_RX целиком («Расчёт не выполнен, но таблица пересчитана»
# — от «Расчёт» до «пересчитана»), и «не» перед «выполнен» гасило всю фразу: заявление после «, но» терялось
_DONE_PART_RX = re.compile(
    r"(?<![а-яё])(?:(?:пересчитан|обновл[её]н|уточн[её]н|откорректирован|актуализирован)[аоы]?(?![а-яё])|"
    r"привед[её]н[аоы]?\s+в\s+соответстви\w*|дополнен[аоы]?\s+(?:столбц|строк|граф|данн|сведени)\w*)", re.I)
_DONE_SUBJ_RX = re.compile(r"(?<![а-яё])(?:таблиц|расч[её]т|значени|показател|данны|плат|объ[её]м)\w*", re.I)
# граница части сложной фразы: «;», точка (не десятичная), «, но», «, а», «, однако», «, при этом», «, тогда как»
_CLAUSE_CUT_RX = re.compile(
    r"[;\n]|\.(?!\d)|,\s*(?:но|а|однако|при\s+этом|зато|тогда\s+как)(?![а-яё])|(?<![а-яё])однако(?![а-яё])", re.I)
_PROMISE_BEFORE_RX = re.compile(r"(?<![а-яё])(?:будет|будут)\s+(?:[а-яё]+\s+)?$", re.I)


def _done_claim(text: str, source_norm: str = "") -> str:
    """Заявление «таблица 7.5 пересчитана», «значения уточнены» (Т9): краткое причастие без отрицания и обещания перед
    ним и подлежащее (таблица/расчёт/значения/данные/плата/объём) в той же части фразы. «Расчёт не обновлён», «расчёт
    будет пересчитан», «по уточнённым данным» — не заявление; «Расчёт не выполнен, но таблица пересчитана» — заявление
    «таблица пересчитана». source_norm (_norm текста тома) — найденное есть в самом томе: это его текст, не заявление.
    → найденный фрагмент или «»."""
    s = decode_garbled(text or "")
    for v in _DONE_PART_RX.finditer(s):
        lo = max(0, v.start() - 80)
        cuts = list(_CLAUSE_CUT_RX.finditer(s, lo, v.start()))
        if cuts:
            lo = cuts[-1].end()
        subj = _DONE_SUBJ_RX.search(s, lo, v.start())
        if not subj:
            continue
        before = s[max(0, v.start() - 30): v.start()]
        if _NEG_BEFORE_RX.search(before) or _PROMISE_BEFORE_RX.search(before):
            continue
        frag = s[subj.start(): v.end()]
        if source_norm and _norm(frag) and _norm(frag) in source_norm:
            continue
        return frag[:90]
    return ""


def claim_in_text(text: str, *, calc: bool = False, source: str = "") -> str:
    """ЕДИНЫЙ ДЕТЕКТОР (Т9, для docx_writer, block1_answers и answers_table): фрагмент текста, который заявляет о
    сделанной (или будущей) работе либо ссылается на замечание вместо того, чтобы быть текстом тома; «» — такого нет.
    calc — замечание расчётное (calc_task_real). Отрицание («не учтены выбросы», «расчёт не выполнен») — не заявление
    о сделанном, но только в своей части фразы: «Расчёт не выполнен, но таблица пересчитана» — заявление «таблица
    пересчитана». «Таблица 7.5 пересчитана», «значения уточнены» — заявление (краткое причастие, не «уточнённые данные»;
    так план корректировки решал и до Т9 — приёмка 6.2 №48 внесла в том ложное «пересчитана»).
    source — текст самого тома («было», цитата места): предложение или фрагмент, который в нём есть дословно (без
    знаков и регистра), — текст тома, а не заявление программы (Т9, проверка X: «Значения уточнены по данным
    мониторинга» из тома не должно уводить правку вручную). «Учтены выбросы от котельной», «Данные внесены в
    таблицу 3» без ссылки на сам раздел/том/ПМООС — обычные фразы тома (Т8, проверка F1/R1), не заявления."""
    s = decode_garbled(text or "")
    if not s.strip() or _is_md_table(s):
        return ""
    src_n = _norm(source) if source else ""
    oos_any = bool(_SELF_OOS_RX.search(s))
    has_result = bool(_RESULT_RX.search(s))
    for sent in re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«(])|\n+", s):
        st = sent.strip()
        if not st:
            continue
        if src_n and len(_norm(st)) >= 12 and _norm(st) in src_n:
            continue                      # предложение самого тома
        got = _claim_in_sentence(st, calc, oos_any, has_result)
        if got:
            return got
    return _done_claim(s, src_n)


def _claim_text(shall: str, calc: bool = False) -> str:
    """Прежнее имя claim_in_text (Т9: оставлено для старых вызовов)."""
    return claim_in_text(shall, calc=calc)


def _first_claim(rx: "re.Pattern", st: str) -> "re.Match | None":
    """Первое совпадение rx в предложении без отрицания перед глаголом сделанного (Т9)."""
    return next((m for m in rx.finditer(st) if not _negated(st, m)), None)


def _claim_in_sentence(st: str, calc: bool, oos_any: bool, has_result: bool) -> str:
    """Заявление о сделанном в одном предложении «стало» (правила — у claim_in_text); найденное с отрицанием
    перед глаголом («не учтены», «не выполнен») пропускается (Т9)."""
    strong = [m for m in (_SELF_OOS_RX.search(st), _SELF_VOL_RX.search(st)) if m]
    # Т8, доработка 13.11 (проверка волны 1): ссылка на таблицу/пункт/приложение ВНУТРИ текста («В таблицу 5.3
    # включены все источники выбросов», «В таблице 3.2 дополнены значения…», «В приложение 6 включены письма…») —
    # так том описывает своё содержание; заявление о сделанном — только ссылка на САМ раздел/том/ПМООС
    # (strong), на проектную документацию как место правки или на замечание («по замечанию» — ниже).
    # Слабая ссылка на таблицу/пункт остаётся признаком только для обещаний «будет представлен в таблице …»
    weak = [m for m in (_SELF_PD_RX.search(st),) if m]
    refs = strong + weak + [m for m in (_SELF_WEAK_RX.search(st),) if m]
    mv = _first_claim(_DONE_VERB_RX, st)
    if strong and mv:
        a_ = min([x.start() for x in strong] + [mv.start()])
        a_ = 0 if a_ <= 25 else a_                   # «В разделе ПМООС…» — с начала фразы
        return st[a_: a_ + 90]
    if weak and mv and not _RESULT_RX.search(st):
        # слабая ссылка («в проектную документацию внесены …»): заявление, только если результата в предложении
        # нет; «… включены в проектную документацию» — описание содержания
        w0 = min(x.start() for x in weak)
        for v in _DONE_VERB_RX.finditer(st):
            if (v.group(0).lower().startswith("включ") and w0 > v.start()) or _negated(st, v):
                continue
            a_ = min(w0, v.start())
            a_ = 0 if a_ <= 25 else a_
            return st[a_: a_ + 90]
    mo = _SELF_OOS_RX.search(st)
    mv2 = _first_claim(_DONE_VERB_STRONG_RX, st) if mo else None
    if mo and mv2:
        a_ = min(mo.start(), mv2.start())
        a_ = 0 if a_ <= 25 else a_
        return st[a_: a_ + 90]
    m = _first_claim(_CHANGES_DONE_RX, st) or _first_claim(_REMARK_REF_RX, st)
    if m:
        return st[m.start(): m.start() + 90]
    m = _first_claim(_FUTURE_RX, st)
    if m and (refs or _FUTURE_CTX_RX.search(st)):
        return st[m.start(): m.start() + 90]
    if not has_result:
        m = _first_claim(_ASSESS_DONE_RX, st)
        # «Оценка … выполнена в соответствии с СП …» — метод назван: как «расчёт выполнен по программе …»
        if m and (not _METHOD_AFTER_RX.search(st[m.end():]) or calc or oos_any):
            return st[m.start(): m.start() + 90]
        m = _first_claim(_CALC_DONE_RX, st)
        if m and (calc or oos_any):
            return st[m.start(): m.start() + 90]
    return ""


# ───── Т8, A1(б)/A10: штамп и колонтитул листа PDF-конверсии ─────
# «717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата» — в «стало» это не текст тома (6.x №71),
# а в окне замены такие строки (и номер листа «80») стирались вместе с «было» (6.2 №42)
_STAMP_WORD = r"(?:Изм\.?|Кол\.?\s*уч\.?|Лист(?:ов)?|№\s*док\.?|Подп\.?|Дата)"
_STAMP_SEQ_RX = re.compile(_STAMP_WORD + r"(?:[\s.,|]+(?:" + _STAMP_WORD + r"|\d{1,4}(?![\d/]))){2,}")
# шифр + «Лист N» + слово штампа или отточие («717/14/15-П-1/ООС Лист 11 Изм Кол.уч …»), либо «шифр Лист N» целой
# строкой. «…раздела 717/14/15-П-2/ПОС1 Лист 5 таблица» и «Объёмы приведены в проекте 717/14/15-П-2/ПОС1 Лист 5.» —
# ссылка, не штамп (Т8, проверка R2: точка конца предложения и конец текста принимались за штамп)
_STAMP_CODE = r"\d+/\d+/\d+-[ПP]-?\d+/[А-ЯЁA-Z][\w.]*\s+Лист\s+\d{1,4}"
_STAMP_CODE_RX = re.compile(_STAMP_CODE + r"(?=\s*(?:Изм|Кол\.?\s*уч|№\s*док|Подп|Дата|\.\s*\.))")
_STAMP_CODE_LINE_RX = re.compile(r"^[ \t]*" + _STAMP_CODE + r"[ \t.]*$", re.M)
_STAMP_LINE_RX = re.compile(
    r"^(?:" + _STAMP_WORD + r"(?:\s+" + _STAMP_WORD + r")*|стр\.?\s*\d{1,4}|\d+/\d+/\d+-[ПP]-?\d+/[А-ЯЁA-Z][\w.]*|"
    r"Подп\.?\s*и\s*дата|Инв\.?\s*№\s*подл\.?|Взам\.?\s*инв\.?\s*№|Разраб\.?|Пров\.?|Н\.?\s*контр\.?|Утв\.?|ГИП|Стадия|"
    # строка из точек: «\s*\.[.\s]*» — линейно (Т9, ревизия кода: «[.\s]*\.[.\s]*$» откатывался квадратично — 10 тыс.
    # «. » перед буквой — 2,2 с)
    r"\s*\.[.\s]*)$", re.I)


def _stamp_text(t: str) -> str:
    """Штамп/колонтитул листа в тексте: ≥3 разных слов штампа подряд («Изм Кол.уч Лист № док. Подп. Дата»)
    или шифр с «Лист N». → найденный фрагмент или «»."""
    s = decode_garbled(t or "")
    m = _STAMP_CODE_RX.search(s) or _STAMP_CODE_LINE_RX.search(s)
    if m:
        return m.group(0).strip(" \t.")
    seqs = _stamp_seqs(s)
    return seqs[0].group(0) if seqs else ""


def _stamp_seqs(s: str) -> list:
    """Подряд идущие слова штампа, среди которых ≥3 разных («Изм Кол.уч Лист № док. Подп. Дата . . . . 11»)."""
    out = []
    for m in _STAMP_SEQ_RX.finditer(s):
        words = {re.sub(r"[\s.]", "", w).lower() for w in re.findall(_STAMP_WORD, m.group(0))}
        if len(words) >= 3:
            out.append(m)
    return out


def _strip_stamp(t: str) -> str:
    """«Стало» без штампа/колонтитула листа и оставшихся от него отточия и номера листа. Т8, проверка R3: в 6.x №71 после
    штампа «717/14/15-П-1/ООС Лист 11 Изм Кол.уч Лист № док. Подп. Дата . . . . 11» идёт сама правка «Приложение А
    Список сокращений …» — её эксперт должен увидеть отдельно, без мусора листа."""
    s = decode_garbled(t or "")
    s = _STAMP_CODE_LINE_RX.sub(" ", _STAMP_CODE_RX.sub(" ", s))
    for m in reversed(_stamp_seqs(s)):
        s = s[:m.start()] + " " + s[m.end():]
    s = re.sub(r"^(?:[\s.]+|\d{1,4}(?=\s))+", "", s)          # «. . . . 11» в начале — остатки листа
    s = re.sub(r"\n[ \t]*(?=\n)", "", s)                        # пустые строки на месте штампа
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _stamp_line(t: str) -> bool:
    """Строка тома — служебная строка листа: слово штампа, «стр. 81», шифр «717/14/15-П-2/ООС», строка из
    точек или целый штамп (номер листа отдельной строкой — см. _page_num_line)."""
    s = decode_garbled(t or "").strip()
    if not s:
        return False
    return bool(_STAMP_LINE_RX.match(s)) or (len(s) <= 120 and bool(_stamp_text(s)))


def _page_num_line(t: str) -> bool:
    return bool(re.fullmatch(r"\d{1,4}", decode_garbled(t or "").strip()))


def _unsup_nums_in(labels, shall: str) -> list[str]:
    """Неподтверждённые числа ответа («500 м», «0,667», «10 (расчётное значение без расчёта)»), которые
    есть в ЭТОМ «стало» (список общий на ответ с правками по томам)."""
    s = re.sub(r"(?<=\d)[\s  ](?=\d{3}(?!\d))", "", decode_garbled(shall or ""))
    out: list[str] = []
    for lab in labels or []:
        m = re.match(r"\s*(\d+(?:[.,]\d+)?)", str(lab))
        if not m:
            continue
        num = m.group(1)
        for x in {num, num.replace(".", ","), num.replace(",", ".")}:
            if re.search(r"(?<![\d.,])" + re.escape(x) + r"(?!\d|[.,]\d)", s):
                out.append(str(lab))
                break
    return out


def _candidate_block(a: dict, e: dict, shall: str) -> str:
    """Т8, A1(б): почему кандидат места («Принять место» / «Вставить после заголовка») НЕ предлагается
    («» — можно). Принятое экспертом место — решение о МЕСТЕ, а не о содержании: незавершённый ответ,
    расчёт, документы, числа и ссылки без источника, служебный текст в «стало» в том не идут."""
    if a.get("answer_overclaims"):
        return "ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»"
    if calc_task_real(e.get("calc_task")):
        return "расчётное замечание — «стало» до расчёта"
    if a.get("requires_docs"):
        return "для правки нужны документы/данные"
    nums = _unsup_nums_in(a.get("unsupported_numbers"), shall)
    if nums:
        return "в «стало» числа без подтверждения: " + "; ".join(nums[:4])
    ents = [str(x) for x in (a.get("unsupported_entities_shall") or []) if _entity_in(str(x), shall)]
    if ents:
        return "в «стало» ссылки без источника: " + "; ".join(ents[:3])
    if e.get("instr_removed"):
        return "в «стало» было указание исполнителю"
    if claim_in_text(shall, calc=calc_task_real(e.get("calc_task"))) or _META_RX.search(shall) or _DOCS_CLAIM_RX.search(shall) \
            or _strip_instructions(shall)[1] or _stamp_text(shall):
        return "в «стало» служебный текст"
    if e.get("suspect") or a.get("shall_unverified") or a.get("foreign_pk_values") or a.get("location_mismatch"):
        return "правка не подтверждена"
    return ""


def _clean_shall(shall: str) -> str:
    """«Стало» перед внесением (приёмка, рек. 5 и 10б): без markdown-выделения; шаблонные
    поля реквизитов «№ <номер> от <дата>» — в вид «№ _____ от _____» (заполняет эксперт)."""
    # «__жирный__» — разметка, а «____» (3+ подчёркиваний) — поле для значения: не трогать (Т7, Б3: поля
    # расчётного шаблона исчезали, «Высота ____ м» → «Высота  м», правка уходила заменой)
    t = re.sub(r"\*\*|`|(?<!_)__(?!_)", "", _repr_to_text(shall or ""))
    t = re.sub(r"(?m)^\s*#+\s*", "", t)
    t = re.sub(r"(№|от|N)\s*<[^<>\n]{0,40}>", lambda m: m.group(1) + " _____", t)
    return t.strip()


def _repr_to_text(t: str) -> str:
    """«Стало», записанное как Python-словарь «{'text': '…', 'осадок': '…'}» (ответы до v0.56:
    ИИ вернул объект, программа сохранила его repr — приёмка Т7, 6.1 №20) → обычный текст."""
    s = (t or "").strip()
    if len(s) > 4 and s[0] in "{[" and s[-1] in "}]" and re.search(r"['\"]\s*:", s):
        try:
            import ast
            v = ast.literal_eval(s)
        except Exception:  # noqa: BLE001
            return t

        def flat(x) -> str:
            if isinstance(x, dict):
                return "\n".join(y for y in (flat(z) for z in x.values()) if y)
            if isinstance(x, (list, tuple)):
                return "\n".join(y for y in (flat(z) for z in x) if y)
            return str(x).strip()
        return flat(v) or t
    return t


def _alnum_key(t: str) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", (t or "").lower().replace("ё", "е"))


# v0.58 (приёмка Т11, ТОП-10 п. 10: «при сверке неразрывные пробелы и дефисы не приводятся к обычным»): ИИ пишет
# «ГОСТ 12.1.005‑88», «№ 0456/23‑01» с неразрывным дефисом U+2011 и узким неразрывным пробелом U+202F, а справочник
# нормативов, «было» и тома — с обычными. Сверка словами (_tok_norm, _alnum_key) их и так не различает; различали
# сверки по самой записи: номер норматива (volumes._norm_key берёт «\d[\d./\-]*\d» — на «‑» номер рвался:
# «12.1.005‑88» → «12.1.005», и действующий ГОСТ из справочника шёл в «ссылки без источника», 6.2 №54) и «сущность
# есть в этом тексте» (_entity_in). Метки флагов остаются как написал ИИ — нормализуется только сравнение.
_CMP_CHARS = str.maketrans({"\u00a0": " ", "\u202f": " ", "\u2007": " ", "\u2009": " ", "\u200a": " ",
                            "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-"})


def _cmp_chars(t: str) -> str:
    """Текст для СРАВНЕНИЯ: неразрывные и узкие пробелы → обычный пробел, дефисы U+2010–U+2013 → «-» (длина та же —
    позиции совпадений не сдвигаются)."""
    return (t or "").translate(_CMP_CHARS)


# ─────────── v0.63, круг 5: типографские кавычки “…”, „…“, ‟…”, ‘…’, ‚…‘ — для проверок то же, что «…» ───────────
# Сторож и проверки B узнавали название по «…» и "…": организация в “…” или „…“ (так пишут и бесплатные модели, и Word
# при вставке) не называлась вовсе — выдуманная ИИ организация могла уйти в том без пометки. Чинится на стороне
# ПРОВЕРОК: текст ответа, «стало» и том программа не переписывает. Проверки смотрят на копию текста ТОЙ ЖЕ ДЛИНЫ
# (quote_fold), где парные типографские кавычки заменены на «…» — все прежние правила работают как для «ёлочек», а места
# совпадений годятся для исходного текста. Найденные сущности возвращаются в написании самого текста (quote_unfold) и
# дальше идут обычным путём: заглушка при записи, состояния «от ИИ / вписан экспертом / подтверждён», пометки.
# Заменяются только ПАРЫ в пределах строки: одиночная „ («не менее 3„» — промилле из PDF), апостроф («д’Арк») и кавычка
# без пары остаются как есть. “ бывает открывающей (английский набор) и закрывающей (немецкий „…“) — решает пара.
# круг 6: и одинарные «ёлочки» ‹…›; «»» сразу перед буквой — открывающая пары »…« (немецкий и датский набор)
_TQ_RX = re.compile("[“”„‟‘’‚‛‹›]|»[0-9A-Za-zА-Яа-яЁё]")
_TQ_SCAN_RX = re.compile("[«»“”„‟‘’‚‛‹›\"\n]")
# кавычка вплотную к форме собственности («ООО“Ромашка”», «ООО‘Ромашка’», «ООО"Ромашка”») — открывающая
_TQ_INNER_RX = re.compile("[“”„‟\"]")
_TQ_FORM_END_RX = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])(?:ООО|ОАО|ЗАО|ПАО|НАО|АО|ИП|ФГБУ|ФГАУ|ФГБНУ|ФБУЗ|ФБУ|ФГУП|ГУП|МУП|ГБУ|ГКУ)$")
_TQ_MAX = 320                # длина названия в кавычках (самое длинное правило — название акта до 300 знаков)
_TQ_OPEN_PREV = "([«\"„“‟—–-"
_TQ_TITLE_LABEL = "название документа «"
_TQ_BIG = 4000
_TQ_MEMO: dict = {}


def quote_fold(s: str) -> str:
    """Копия текста для проверок: парные типографские кавычки → «…» (длина та же). Нечего менять — тот же объект.
    Пары ищутся в пределах строки, вложенные — стопкой («“Группа „Ромашка“ и партнёры”» → ««Группа «Ромашка» и партнёры»»,
    как вложенные «ёлочки»). Прямая кавычка закрывает ждущую типографскую («„Ромашка"»), если у неё нет своей пары.
    Длинный текст сворачивается один раз (память — по самому объекту строки): карточка и сдаточные спрашивают копию того
    же «стало» на каждую сущность списка."""
    # круг 6 (R4-03): пара бывает и без типографского знака — «ёлочка» с прямой кавычкой («полигон «Красный Бор"»)
    if not s or not (_TQ_RX.search(s) or ('"' in s and ("«" in s or "»" in s))):
        return s
    if len(s) < _TQ_BIG:
        return _quote_fold(s)
    hit = _TQ_MEMO.get(id(s))
    if hit is not None and hit[0] is s:
        return hit[1]
    r = _quote_fold(s)
    if len(_TQ_MEMO) >= 8:
        _TQ_MEMO.clear()
    _TQ_MEMO[id(s)] = (s, r)
    return r


def _tq_own_close(s: str, j: int, i: int) -> bool:
    """У «ёлочки», открытой в j, есть своя закрывающая после места i (в той же строке, в пределах длины названия, без
    новой открывающей между ними): знак ”, “ или " в i — не её пара («Труба 5” стальная», «Группа „Ромашка“ и партнёры»)."""
    k = s.find("»", i + 1, j + _TQ_MAX + 1)
    if k < 0 or s.find("«", i + 1, k) >= 0 or s.find("\n", i + 1, k) >= 0:
        return False
    # между знаком и той «»» открыта ещё одна кавычка без пары («Красный Бор" и "Лютик») — «»» закрывает её, а не «ёлочку»
    return len(_TQ_INNER_RX.findall(s, i + 1, k)) % 2 == 0


def _quote_fold(s: str) -> str:
    n = len(s)
    fix: list = []                           # (место, знак)
    # открывающие двойные, ждущие пары: (место, вид) — «g» ёлочка, «t» типографская, «s» прямая, «r» — «»» в начале слова
    # (пара »…«). Третья допроверка (R4-03): пара бывает СМЕШАННОЙ — «…”, “…», "…”, „…", «…", "…» (правка руками поверх
    # вставки из Word, автозамена половины кавычек): раньше такая пара не складывалась, и организация в ней не
    # называлась вовсе (в «…» и в “…” — называется)
    sd: list = []
    ss: list = []                            # открывающие одинарные ‘ ‚ ‛, ждущие пары
    sa: list = []                            # открывающие ‹
    for m in _TQ_SCAN_RX.finditer(s):
        i, ch = m.start(), m.group(0)
        if ch == "\n":
            if sd:
                sd = []
            if ss:
                ss = []
            if sa:
                sa = []
            continue
        prev = s[i - 1] if i else ""
        nxt = s[i + 1] if i + 1 < n else ""
        can_open = bool(nxt) and not nxt.isspace() and nxt not in ".,;:!?)]»"
        can_close = bool(prev) and not prev.isspace() and prev not in "([«"
        # в начале слова: после пробела, скобки, тире, другой открывающей — или вплотную к форме собственности
        start = not prev or prev.isspace() or prev in _TQ_OPEN_PREV or \
            (prev.isupper() and _TQ_FORM_END_RX.search(s, max(0, i - 6), i) is not None)
        # пробел внутри кавычек («“ Ромашка ”» — как «« Ромашка »»): за открывающей один пробел и буква
        sp_open = start and nxt == " " and i + 2 < n and s[i + 2].isalnum()
        top = sd[-1] if sd else None
        if ch == "«":
            if top and top[1] == "r" and can_close and not nxt.isalnum():
                sd.pop()
                if i - top[0] <= _TQ_MAX:
                    fix += [(top[0], "«"), (i, "»")]          # »Ромашка« — пара наоборот
            else:
                sd.append((i, "g"))
        elif ch == "»":
            if top and top[1] != "r":
                sd.pop()
                if top[1] != "g" and i - top[0] <= _TQ_MAX:
                    fix.append((top[0], "«"))                # «“Ромашка»», «"Ромашка»» — открывающая другого вида
            elif start and nxt.isalnum():
                sd.append((i, "r"))                          # «»» в начале слова, открытой «ёлочки» нет: »Ромашка«
        elif ch in "„‟":
            if can_open or sp_open:
                sd.append((i, "t"))
        elif ch in "“”":
            # закрывает: перед ней не пробел — либо пробел, если и открывающая стоит с пробелом («“ Х ”», «« Х ”»)
            closes = top is not None and top[1] != "r" and (
                can_close or (prev == " " and i >= 2 and not s[i - 2].isspace() and s[top[0] + 1: top[0] + 2] == " "
                              and not nxt.isalnum() and (ch == "”" or s[top[0]] in "„‟")))
            if closes and not (top[1] == "g" and _tq_own_close(s, top[0], i)):
                sd.pop()
                if i - top[0] <= _TQ_MAX:
                    fix.append((i, "»"))
                    if top[1] != "g":
                        fix.append((top[0], "«"))
            elif (can_open and (ch == "“" or start)) or (ch == "“" and sp_open):
                sd.append((i, "t"))
        elif ch == '"':
            if not can_close or (can_open and start and prev.isupper() and not (top and top[1] == "s")):
                sd.append((i, "s"))          # прямая открывающая: её закроет своя прямая, типографская или «ёлочка»
            elif top and top[1] == "s":
                sd.pop()                     # своя пара "…" — остаётся как есть
            elif top and top[1] == "t":
                sd.pop()
                if i - top[0] <= _TQ_MAX:
                    fix += [(top[0], "«"), (i, "»")]   # «„Ромашка"» — закрывает прямая кавычка: в копии это пара «…»
            elif top and top[1] == "g" and not _tq_own_close(s, top[0], i):
                sd.pop()
                if i - top[0] <= _TQ_MAX:
                    fix.append((i, "»"))     # ««Ромашка"» — «ёлочку» без своей закрывающей закрывает прямая кавычка
        elif ch == "‹":
            if start and can_open:
                sa.append(i)
        elif ch == "›":
            if sa and can_close:
                j = sa.pop()
                if i - j <= _TQ_MAX:
                    fix += [(j, "«"), (i, "»")]
        else:
            first = start and nxt.isalnum()                  # в начале слова («‘Ромашка’»), не внутри него
            if ch in "‚‛":
                if first:
                    ss.append(i)
            elif ss and can_close and not nxt.isalnum():
                j = ss.pop()                 # ‘ или ’ закрывает: перед ней не пробел, после — не буква и не цифра
                if i - j <= _TQ_MAX:
                    fix += [(j, "«"), (i, "»")]
            elif first:
                if ch == "‘":
                    ss.append(i)             # одинарная открывающая — только в начале слова
                else:
                    ss = []                  # апостроф в начале слова («’n’») — ждущая ‘ остаётся одиночной
    if not fix:
        return s
    buf = list(s)
    for i, c in fix:
        buf[i] = c
    return "".join(buf)


def quote_unfold(ents: list, orig: str, folded: str) -> list:
    """Сущности, найденные в копии для проверок (quote_fold), — в написании самого текста: запись ищется в копии, берётся
    тот же отрезок исходного текста. Запись стоит в тексте в разных кавычках — по сущности на каждое написание (каждое
    потом заменит заглушка и пометят сдаточные). Метки «название документа «…»», «дата закона …» — как есть."""
    if folded is orig or not ents:
        return ents
    out: list = []
    for e in ents:
        e = str(e)
        if e.startswith(_TQ_TITLE_LABEL):
            # название с кавычками внутри («О порядке “особого” учёта…») — в метке оно как в тексте: по нему метку
            # находят план (_entity_in) и пометки сдаточных
            t = e[len(_TQ_TITLE_LABEL):]
            t = t[:-1] if t.endswith("»") and len(t) > 1 else t
            i = folded.find(t) if ("«" in t or "»" in t) else -1
            out.append(_TQ_TITLE_LABEL + orig[i: i + len(t)] + e[len(_TQ_TITLE_LABEL) + len(t):] if i >= 0 else e)
            continue
        bl = b_label_split(e)
        rec = bl[0] if bl else e
        if ("«" not in rec and "»" not in rec) or e.startswith("дата закона") or not e.startswith(rec):
            out.append(e)
            continue
        forms: list = []
        i, k = folded.find(rec), 0
        while i >= 0 and k < 200:
            o = orig[i: i + len(rec)]
            if o not in forms:
                forms.append(o)
            i, k = folded.find(rec, i + 1), k + 1
        out += [o + e[len(rec):] for o in forms] or [e]
    return list(dict.fromkeys(out))


_NORM_KEY_MEMO: dict = {}


def _norm_key_cmp(ident: str) -> str:
    """volumes._norm_key по тексту с обычными пробелами и дефисами (см. _cmp_chars). Результат — из памяти: справочник
    (сотни записей) перебирается на каждую ссылку текста (R_B, R-07: тысячи ссылок сбойного ответа ИИ)."""
    r = _NORM_KEY_MEMO.get(ident)
    if r is None:
        from ..pipeline.volumes import _norm_key
        if len(_NORM_KEY_MEMO) > 20000:
            _NORM_KEY_MEMO.clear()
        r = _NORM_KEY_MEMO[ident] = _norm_key(_cmp_chars(ident))
    return r


def _tok_norm(t: str) -> str:
    """Слова через один пробел с пробелами по краям (строчные, ё→е, прочее — пробел), как
    volumes.tok_norm: «подстрока с пробелами по краям» = совпадение по границам слов."""
    if t and len(t) >= _TOK_NORM_BIG:
        hit = _TOK_NORM_MEMO.get(id(t))
        if hit is not None and hit[0] is t:
            return hit[1]
        r = " " + re.sub(r"[^0-9a-zа-я]+", " ", t.lower().replace("ё", "е")).strip() + " "
        if len(_TOK_NORM_MEMO) >= 4:
            _TOK_NORM_MEMO.clear()
        _TOK_NORM_MEMO[id(t)] = (t, r)
        return r
    t = (t or "").lower().replace("ё", "е")
    return " " + re.sub(r"[^0-9a-zа-я]+", " ", t).strip() + " "


# R_B (R-07, допроверка): фрагменты подраздела (контекст генерации, десятки тысяч знаков) нормализовались заново на каждую
# строку текста ИИ — последние большие тексты из памяти (тот же объект строки — тот же результат)
_TOK_NORM_BIG = 20000
_TOK_NORM_MEMO: dict = {}
# Слова большого пула (база проекта — 15 млн знаков): если хотя бы одного слова токена в пуле нет, то и токена по
# границам слов в нём нет — точный быстрый отказ вместо поиска по всему пулу (8 мс на каждый промах)
_BIG_POOL = 3000000
_POOL_WORDS: dict = {}
_RAW_PLAIN: dict = {}
_RAW_ODD_RX = re.compile("[\u0130\u0131\u017f\u212a\u1c80-\u1c88]")


def _pool_words(pool: str) -> "frozenset | None":
    """Множество слов большого пула (из памяти по объекту строки); небольшой пул — None (поиск и так быстрый)."""
    if len(pool) < _BIG_POOL:
        return None
    hit = _POOL_WORDS.get(id(pool))
    if hit is not None and hit[0] is pool:
        return hit[1]
    ws: set = set()
    n, i = len(pool), 0
    while i < n:                              # кусками до границы слова — без списка из миллионов слов разом
        j = min(n, i + 2000000)
        if j < n:
            k = pool.rfind(" ", i, j)
            if k <= i:
                k = pool.find(" ", j)
            j = n if k < 0 else k + 1
        ws.update(pool[i:j].split())
        i = j
    if len(_POOL_WORDS) >= 4:
        _POOL_WORDS.clear()
    _POOL_WORDS[id(pool)] = (pool, frozenset(ws))
    return _POOL_WORDS[id(pool)][1]


def _alnum_absent(num_part: str, raw: str) -> bool:
    """R_B (R-07, допроверка): запись буквенно-цифрового номера («5-5/р», «12-47/9678а») ЗАВЕДОМО отсутствует в исходном
    тексте raw — без поиска регулярным выражением (по базе проекта, 18 млн знаков, — 0,5 с на номер) и без его сборки.
    Запись в тексте — её части (буквы / цифры) подряд: слитно либо через пробелы и один знак «-/.», по краям не буква и
    не цифра (_alnum_record_rx). В словах того же текста (tok_norm: у базы проекта — пара из кэша volumes._PROJECT_KEYS, у
    небольшого текста считаются здесь) это слова, склеенные из соседних частей; ни одной такой последовательности слов
    нет — записи нет. False — «не знаю» (решает прежний поиск): большой текст не из кэша базы или в тексте есть редкие
    знаки, которые re.I приравнивает к буквам иначе, чем lower() (K, ſ, ı, İ, ᲀ…)."""
    ws = None
    if len(raw) >= _BIG_POOL:
        toks = ""
        try:
            from ..pipeline import volumes as _V
            for _mt, rec in list(_V._PROJECT_KEYS.values()):
                if rec.get("text") is raw:
                    toks = rec.get("tokens") or ""
        except Exception:  # noqa: BLE001
            return False
        ws = _pool_words(toks) if toks else None
        if ws is None:
            return False
    else:
        toks = _tok_norm(raw)                 # небольшой текст (замечание, фрагменты подраздела) — слова считаются сами
    if len(raw) >= _TOK_NORM_BIG:
        hit = _RAW_PLAIN.get(id(raw))
        if hit is None or hit[0] is not raw:
            if len(_RAW_PLAIN) >= 4:
                _RAW_PLAIN.clear()
            hit = _RAW_PLAIN[id(raw)] = (raw, _RAW_ODD_RX.search(raw) is None)
        plain = hit[1]
    else:
        plain = _RAW_ODD_RX.search(raw) is None
    chunks = [c.lower().replace("ё", "е") for c in re.findall(r"[A-Za-zА-Яа-яЁё]+|\d+", num_part)]
    if not plain or not chunks or len(chunks) > 8:
        return False
    for mask in range(1 << (len(chunks) - 1)):          # какие соседние части слиты в одно слово
        words, cur = [], chunks[0]
        for i in range(1, len(chunks)):
            if mask >> (i - 1) & 1:
                cur += chunks[i]
            else:
                words.append(cur)
                cur = chunks[i]
        words.append(cur)
        if (ws is None or all(w in ws for w in words)) and (" " + " ".join(words) + " ") in toks:
            return False
    return True


_RAW_NO_POS: dict = {}
_NO_POS_RX = re.compile(r"№|(?<![A-Za-zА-Яа-яЁё])[Nn]")


def _raw_no_pos(raw: str) -> "list | None":
    """R_B (R-07): места «№» и отдельной «N» в большом исходном тексте базы (из памяти по объекту строки) — с них только и
    может начинаться короткая запись «№ П-1» (выражение _ref_confirmed: «(?:№|N)\\s*запись»); небольшой текст — None."""
    if len(raw) < _BIG_POOL:
        return None
    hit = _RAW_NO_POS.get(id(raw))
    if hit is None or hit[0] is not raw:
        if len(_RAW_NO_POS) >= 2:
            _RAW_NO_POS.clear()
        hit = _RAW_NO_POS[id(raw)] = (raw, [m.start() for m in _NO_POS_RX.finditer(raw)])
    return hit[1]


def _alnum_anchor_hit(rx: "re.Pattern", num_part: str, raw: str) -> "bool | None":
    """R_B (R-07): то же, что bool(rx.search(raw)) для записи _alnum_record_rx(num_part) без «№» впереди, но без прохода
    выражением по всему тексту: в совпадении самая длинная цифровая часть записи стоит дословно — перебираются её
    вхождения, начало записи отсчитывается от вхождения назад (между частями — пробелы и не больше одного знака «-/.»,
    как в выражении), а решает rx.match с этого места. None — цифровая часть короче двух цифр (вхождений слишком много,
    выгоды нет): искать выражением, как раньше."""
    chunks = re.findall(r"[A-Za-zА-Яа-яЁё]+|\d+", num_part)
    j = max((i for i, c in enumerate(chunks) if c.isdigit()), key=lambda i: len(chunks[i]), default=-1)
    if j < 0 or len(chunks[j]) < 2:
        return None
    anchor = chunks[j]
    p = raw.find(anchor)
    while p >= 0:
        i = p
        for k in range(j - 1, -1, -1):
            while i > 0 and raw[i - 1].isspace():
                i -= 1
            if i > 0 and raw[i - 1] in "-‑–—/.":
                i -= 1
            while i > 0 and raw[i - 1].isspace():
                i -= 1
            i -= len(chunks[k])
            if i < 0:
                break
        if i >= 0 and rx.match(raw, i):
            return True
        p = raw.find(anchor, p + 1)
    return False


def _tok_near_any(pool: str, tok: str, conds: list, limit: int = 20000) -> bool:
    """R_B (R-07): то же, что any(_tok_near(pool, tok, before, after, win_b, win_a) for … in conds), за ОДИН обход
    вхождений tok (у частого числа их десятки тысяч, а условий — четыре): conds — [(before, after, win_b, win_a)]."""
    if not pool or not tok or not conds:
        return False
    if len(pool) >= _BIG_POOL:
        ws = _pool_words(pool)
        if ws is not None and not all(w in ws for w in tok.split()):
            return False
    pat = " " + tok + " "
    lp = len(pat)
    i = pool.find(pat)
    n = 0
    while i >= 0 and n < limit:
        for before, after, win_b, win_a in conds:
            if (before is None or before.search(pool[max(0, i - win_b): i + 1])) and \
                    (after is None or after.search(pool[i + lp - 1: i + lp + win_a])):
                return True
        i = pool.find(pat, i + 1)
        n += 1
    return False


def _tok_near(pool: str, tok: str, before: "re.Pattern | None" = None, after: "re.Pattern | None" = None,
              win_b: int = 100, win_a: int = 60, limit: int = 20000) -> bool:
    """tok (слова в форме _tok_norm без краёв) есть в pool по границам слов; если заданы
    before/after — с таким контекстом до/после (окна в знаках)."""
    if not pool or not tok:
        return False
    if len(pool) >= _BIG_POOL:
        ws = _pool_words(pool)                # R_B (R-07): слова токена, которого нет в большом пуле, — сразу «нет»
        if ws is not None and not all(w in ws for w in tok.split()):
            return False
    pat = " " + tok + " "
    i = pool.find(pat)
    n = 0
    while i >= 0 and n < limit:
        if (before is None or before.search(pool[max(0, i - win_b): i + 1])) and \
                (after is None or after.search(pool[i + len(pat) - 1: i + len(pat) + win_a])):
            return True
        i = pool.find(pat, i + 1)
        n += 1
    return False


def _tok_glued_left(pool: str, tok: str, raw: str = "") -> bool:
    """Название из нескольких слов есть в pool, но первое слово приклеено к предыдущему: в тексте тома-конверсии из
    PDF пропал пробел («светильникВолна\\nLED-100» → « светильникволна led 100 »). v0.58 (приёмка Т11, №66: «Волна
    LED‑100» из самого тома 6.3 шла в «ссылки без источника»). Только для названия от двух слов, первое — не короче
    4 букв (короткое «Тех» нашлось бы в «экотех»); справа — граница слова, как у _tok_near.
    Склейка должна быть видна, иначе любое название проходило бы как конец более длинного слова (проверка v0.58 ui:
    «Есть вода 5» подтверждалось словом «лесть»): приклеенная слева часть — сама слово от 4 букв и (а) встречается в
    том же тексте отдельным словом («светильник» в томе 6.3 есть) или (б) в исходном тексте raw название начинается
    с заглавной сразу после строчных («светильникВолна» — _camel_glued; у пула слов регистра уже нет)."""
    words = (tok or "").split()
    if len(words) < 2 or len(words[0]) < 4 or not words[0].isalpha() or not pool:
        return False
    pat = tok + " "
    i = pool.find(pat)
    n = 0
    camel = None
    while i >= 0 and n < 2000:
        left = pool[pool.rfind(" ", 0, i) + 1:i]
        if len(left) >= 4 and left.isalpha():
            if " " + left + " " in pool:
                return True
            if camel is None:
                camel = _camel_glued(raw, words)
            if camel:
                return True
        i = pool.find(pat, i + 1)
        n += 1
    return False


_GLUE_W = "0-9A-Za-zА-Яа-яЁё"


def _camel_glued(raw: str, words: list) -> bool:
    """В исходном тексте есть название (слова в форме _tok_norm) с заглавной первой буквой сразу после четырёх
    строчных: «светильникВолна\\nLED-100» — пробел потерян при конверсии (v0.58, _tok_glued_left). Разделители между
    словами — любые незнаковые (как у _tok_norm), справа — граница слова; «е» = «е/ё»."""
    if not raw or not words or not words[0]:
        return False

    def ci(w: str) -> str:
        return "".join("[её]" if ch == "е" else re.escape(ch) for ch in w)

    w0 = words[0]
    first = "[ЕЁ]" if w0[0] == "е" else re.escape(w0[0].upper())
    rx = (r"(?<=[a-zа-яё]{4})" + first + "(?i:" + ci(w0[1:]) + ")"
          + "".join(r"[^" + _GLUE_W + r"]+(?i:" + ci(w) + ")" for w in words[1:]) + r"(?![" + _GLUE_W + "])")
    try:
        return re.search(rx, raw) is not None
    except re.error:
        return False


# тип документа перед номером: «постановлением … № 274», «ИЗА № 5503», «лицензия № 12345-2024»
_DOC_TYPE_RX = re.compile(
    r"(постановлени|распоряжени|приказ|письм|решени|указ|закон|кодекс|лиценз|договор|протокол|справк|"
    r"заключени|свидетельств|сертификат|аттестат|разрешени|выписк|паспорт|"
    r"(?<![а-яё])акт(?=(?:а|у|ом|ы|ов|е|ах|ам|ами)?(?![а-яё]))|(?<![а-яё])пп(?![а-яё])|"
    r"(?<![а-яё])иза(?![а-яё])|источник|(?<![а-яё])ист(?![а-яё])|"
    # Т8, A13(3в): «Полигон № 12» — короткий номер объекта размещения отходов при неизвестном типе не проверялся
    r"полигон|площадк|карьер|(?<![а-яё])оро(?![а-яё])|объект\w*\s+размещени)", re.I)
# реквизиты документов проекта (справки, письма, лицензии, ИЗА…) подтверждает и сам том ООС: он их
# цитирует; нормативы (постановления, приказы, законы, статьи, ГОСТ/СП) — нет: в томе та же ошибка
_REQUISITE_TYPES = ("письм", "лиценз", "договор", "протокол", "справк", "заключени", "свидетельств", "сертификат",
                    "аттестат", "разрешени", "выписк", "паспорт", "акт", "иза", "источник", "ист",
                    "полигон", "площадк", "карьер", "оро")
# объекты размещения отходов: номер подтверждается только рядом (±40 знаков) с тем же словом
_PLACE_TYPES = ("полигон", "площадк", "карьер", "оро")
# документы-реквизиты: четырёхзначный номер подтверждается только с «№», типом или датой рядом (Т8, A13(2)); номера
# источников выбросов (ИЗА) — нет: в таблицах тома они стоят без «№»
_DOC_REQ_TYPES = ("письм", "лиценз", "договор", "протокол", "справк", "заключени", "свидетельств", "сертификат",
                  "аттестат", "разрешени", "выписк", "паспорт", "акт")
_LAW_ALIAS = {"зк": "земельн", "вк": "водн", "лк": "лесн", "грк": "градостро", "гк": "гражданск", "коап": "административн"}
_LAW_AFTER_RX = re.compile(r"^\W*(?:\w+\W+)??(земельн|водн|лесн|градостро|гражданск|административн|бюджетн|налогов|"
                           r"зк|вк|лк|грк|гк|коап)", re.I)
_ART_BEFORE_RX = re.compile(r"(?:^| )(?:ст|статья|статьи|статье|статью|статей|статьями?)\W*$")


def _alnum_record_rx(num: str) -> "re.Pattern":
    """Т8, A13(1): сама запись буквенно-цифрового номера в исходном тексте — буквы и цифры подряд через дефис/пробел/
    косую («М‑123», «пр-05-6256», «15-50/51-ог»); буквы в начале не должны быть единицей после числа («2 м 123»).
    Запись не должна быть куском составного шифра: «№ П-1» в «717/14/15-П-1/ООС» стоит между «15-» и «/ООС» —
    так выдуманный «Приказ № П-1» подтверждался шифром проекта (Т8, проверка R5)."""
    chunks = re.findall(r"[A-Za-zА-Яа-яЁё]+|\d+", num)
    sep = r"\s*[-‑–—/.]?\s*"
    an = r"0-9A-Za-zА-Яа-яЁё"
    lead = rf"(?<![{an}])(?<![{an}][-‑–—/])"
    if chunks and not chunks[0].isdigit():
        lead += r"(?<!\d\s)(?<!\d)"
    return re.compile(lead + sep.join(re.escape(c) for c in chunks) + rf"(?![{an}])(?![-‑–—/][{an}])", re.I)


# в пуле слов (без исходного текста): перед номером — не число (иначе «м» — единица: «на высоте 2 м 123»)
_NOT_AFTER_NUM_RX = re.compile(r"(?:^|\s)\S*[^\s\d]\S*\s$|^\s*$")


def _ref_confirmed(ref: str, shall: str, pos: int, pools: tuple, requisite: bool = False, raws: tuple = ()) -> bool:
    """Ссылка/реквизит из «стало» подтверждается текстом (замечание, «было», источники, база
    проекта без ООС) ПО ГРАНИЦАМ СЛОВ; короткий номер — только вместе с ТЕМ ЖЕ типом документа,
    статья — с тем же кодексом (приёмка Т7: «ст. 87» подтверждалась подстрокой «гост87362014»,
    «№ 274» — «м27422468», выдумки вносились в том заменой). raws — исходный (не нормализованный) текст
    тех же источников по порядку pools («» — нет): по нему сверяются «№» и запись буквенно-цифрового номера."""
    head = re.split(r"\s+от\s+", ref)[0]
    th = _tok_norm(head).strip()
    if not th:
        return True
    full = _tok_norm(ref).strip()
    if full != th and any(_tok_near(p, full) for p in pools):
        return True                                       # целиком с датой: «1043 от 31 05 2023»
    m_art = re.match(r"\s*(?:ст\.|стать\w*)\s*(\d+(?:\.\d+)?)", head, re.I)
    if m_art:
        num = _tok_norm(m_art.group(1)).strip()
        law = _LAW_AFTER_RX.match(shall[pos + len(ref): pos + len(ref) + 60] if pos >= 0 else "")
        after = None
        if law:
            stem = _LAW_ALIAS.get(law.group(1).lower(), law.group(1).lower())
            alias = [k for k, v in _LAW_ALIAS.items() if v == stem]
            after = re.compile(r"^\W*(?:\S+\W+)??(?:" + "|".join([re.escape(stem)] + [re.escape(a) + r"(?![а-я])" for a in alias]) + ")")
        return any(_tok_near(p, num, before=_ART_BEFORE_RX, after=after) for p in pools)
    digits = re.sub(r"\D", "", th)
    words = th.split()
    m_no = re.match(r"\s*(?:№|N)\s*(.+)$", head)
    num_part = m_no.group(1).strip() if m_no else ""
    if num_part and re.search(r"[A-Za-zА-Яа-яЁё]", num_part) and re.search(r"\d", num_part):
        # Т8, A13(1): буквенно-цифровой номер («Приказ … № М‑123») подтверждался случайным соседством слов базы
        # («на высоте 2 м 123 2 13») — нужна сама запись: по исходному тексту, а где его нет — по словам, но не
        # «единица после числа»
        # короткая запись («П-1», «М-123»): в базе примера «П-1» находилась 232 раза — «п. 1», «Стадия П Лист 1»,
        # «ПУЭ п.1.7.61» (Т8, проверка R5) — в исходном тексте нужен «№» перед ней
        short = len(re.sub(r"[^0-9A-Za-zА-Яа-яЁё]", "", num_part)) <= 4
        rx = None             # R_B (R-07): выражение собирается, только если запись может быть в тексте (_alnum_absent)
        for i_, p in enumerate(pools):
            raw = raws[i_] if i_ < len(raws) else ""
            if raw:
                if _alnum_absent(num_part, raw):
                    continue
                if rx is None:
                    rx = _alnum_record_rx(num_part)
                    if short:
                        rx = re.compile(r"(?:№|(?<![A-Za-zА-Яа-яЁё])N)\s*" + rx.pattern, re.I)
                cand = _raw_no_pos(raw) if short else None      # большой текст: только с мест «№»/«N» (то же, быстрее)
                if cand is not None:
                    hit = any(rx.match(raw, q) for q in cand)
                else:
                    hit = _alnum_anchor_hit(rx, num_part, raw) if not short and len(raw) >= _BIG_POOL else None
                    if hit is None:
                        hit = bool(rx.search(raw))
                if hit:
                    return True
            elif _tok_near(p, th, before=_NOT_AFTER_NUM_RX, win_b=60):
                return True
        return False
    tm = list(_DOC_TYPE_RX.finditer(shall[max(0, pos - 90): pos] if pos >= 0 else ""))
    stem_t = tm[-1].group(1).lower() if tm else ""
    if stem_t.startswith("объект"):
        stem_t = "объект"
    rx_t = re.compile(r"(?:^| )" + re.escape(stem_t) + (r"(?: |$)" if len(stem_t) <= 3 else "")) if stem_t else None
    md = re.search(r"от\s*(\d{1,2}[.\s]\d{1,2}[.\s]\d{2,4})", ref)
    date_t = _tok_norm(md.group(1)).strip() if md else ""

    def near4(w: str) -> bool:
        """Т8, A13(2): четырёхзначный номер реквизита — 17 % таких чисел есть в базе примера просто так: нужен рядом
        «№» (по исходному тексту), тот же тип документа (±40 знаков) или та же дата (±150 знаков)."""
        for i_, p in enumerate(pools):
            raw = raws[i_] if i_ < len(raws) else ""
            if raw and re.search(r"№\s*" + re.escape(w) + r"(?!\d)", raw):
                return True
            # R_B (R-07): четыре условия (тип до/после, дата до/после) — за один обход вхождений номера (_tok_near_any)
            conds = []
            if rx_t is not None:
                conds += [(rx_t, None, 40, 60), (None, re.compile(r"(?:^| )" + re.escape(stem_t)), 100, 40)]
            if date_t:
                d_rx = re.compile(" " + re.escape(date_t) + " ")
                conds += [(d_rx, None, 150, 60), (None, d_rx, 100, 150)]
            if _tok_near_any(p, w, conds):
                return True
        return False
    if requisite and len(words) >= 2 and all(w.isdigit() for w in words):
        # «справки № 7794/7795 от …» — каждый номер отдельно (четырёхзначный — с «№»/типом/датой рядом)
        longs = [w for w in words if len(w) >= 4]
        return bool(longs) and all((near4(w) if len(w) == 4 and stem_t in _DOC_REQ_TYPES
                                    else any(_tok_near(p, w) for p in pools)) for w in longs)
    if len(words) >= 2 or len(digits) >= 6 or (len(th) >= 6 and not th.isdigit()):
        return any(_tok_near(p, th) for p in pools)      # «гост 12 3 001 84», «89 фз», «12345 2024»
    # короткий номер («№ 274», «№ 5503»): только рядом с ТЕМ ЖЕ типом документа, что назван в «стало»
    if not tm:
        # тип не назван: «по замечанию №20», «№ 3 в перечне» — не реквизит, не судим; 4–5 цифр —
        # хотя бы само число по границам слов
        return len(digits) <= 3 or any(_tok_near(p, th) for p in pools)
    if requisite:
        # реквизит документа проекта (справка, письмо, ИЗА…): в сканах ИЭИ распознанный текст
        # перемешан («…данным 7794 угмс…»), тип рядом с номером не стоит. Подтверждает: номер рядом с ТОЙ ЖЕ
        # датой; четырёхзначный номер документа — только с «№», типом или датой рядом (Т8, A13(2)); номер из 5+
        # цифр и номер источника выбросов — по самому числу по границам слов
        _n4 = near4(th) if (date_t or (len(digits) == 4 and stem_t in _DOC_REQ_TYPES)) else False
        if date_t and _n4:
            return True
        if len(digits) == 4 and stem_t in _DOC_REQ_TYPES:
            if _n4:
                return True
        elif len(digits) >= 4 and stem_t not in _PLACE_TYPES and any(_tok_near(p, th) for p in pools):
            # номер источника выбросов (ИЗА № 5503) стоит в таблицах тома без «№» и типа — по самому числу, как раньше
            return True
    if stem_t in _PLACE_TYPES:
        # Т8, A13(3в): номер объекта размещения стоит сразу после его названия («полигон ТБО № 12»), а не любое
        # число рядом («полигон ТБО расположен в 12 км»): по исходному тексту — с «№», по словам — вплотную
        # Т9 (ревизия кода: «МВНО № 10» из текста самого тома 6.2/6.3 помечался): в томе-конверсии ячейка таблицы
        # разбита на строки («…на площадке\nведения работ\nМВНО №\n10») — перевод строки не обрывает запись; и та же
        # запись «слово перед № + номер» («МВНО № 10») в «было»/томе-адресате — номер объекта из самого тома, не выдумка
        rx_raw = re.compile(re.escape(stem_t) + r"[а-яё]*[^.;]{0,30}?№\s*" + re.escape(th) + r"(?!\d)", re.I)
        lead = re.search(r"(?<![\w])([А-ЯЁA-Zа-яё][\w\-‑]{1,30})\s*$", shall[max(0, pos - 40): pos]) if pos >= 0 else None
        rx_rec = re.compile(r"(?<![\w])" + re.escape(lead.group(1)) + r"\s*№\s*" + re.escape(th) + r"(?!\d)", re.I) \
            if lead and th.isdigit() else None
        for i_, p in enumerate(pools):
            raw = raws[i_] if i_ < len(raws) else ""
            if raw and (rx_raw.search(raw) or (rx_rec is not None and rx_rec.search(raw))):
                return True
            if not raw and _tok_near(p, th, before=rx_t, win_b=20):
                return True
        return False
    return any(_tok_near(p, th, before=rx_t, win_b=100) for p in pools)


def _org_confirmed(org: str, pools: tuple, raws: tuple = ()) -> bool:
    """Организация из «стало» есть в источниках: название в кавычках — дословно по словам,
    иначе («Департамент транспорта Псковской области») — по основам слов (падежи).
    Круг 6: название в кавычках, которое источники пишут только НАЧАЛОМ более длинного названия организации («ООО
    «Чистый»» при «ООО «Чистый город»», «ООО «Газпром»» при «АО «Газпром нефть»»), — не подтверждение (raws — исходный
    текст пулов: по нему видно, где название кончается); в замечании, «было» и источниках самого ответа — дословно."""
    q = re.search(r"[«\"]([^»\"]+)[»\"]", org)
    if q:
        t = _tok_norm(q.group(1)).strip()
        if not t:
            return False
        # Слово «мост» в описании сооружения не подтверждает АО «Мост».
        from ..pipeline.volumes import _org_name_in_pools
        return _org_name_in_pools(t, pools, raws, q.group(1), before=org[:q.start()])
    words = [w for w in _tok_norm(org).split() if len(w) >= 3]
    if not words:
        return True
    rx = re.compile(" " + r"(?: [0-9a-zа-я]{1,2}){0,2} ".join(re.escape(w[:5]) + r"[0-9a-zа-я]*" for w in words) + " ")
    return any(p and rx.search(p) for p in pools)


_ORG_CTX_RX = re.compile(
    r"(?:(?<![А-ЯЁA-Za-zа-яё])(?:ООО|ОАО|ЗАО|ПАО|АО|ИП|ФГБУ|ФГАУ|ФГУП|ГУП|МУП|ГБУ|ГКУ|НКО|ОРО)|организаци\w*|"
    r"предприяти\w*|компани\w*|фирм\w*|завод\w*|полигон\w*|лаборатори\w*|центр\w*|обществ\w*|подрядчик\w*|"
    r"перевозчик\w*|оператор\w*|исполнител\w*|поставщик\w*|объект\w*\s+размещени\w*)\W{0,4}$", re.I)
# реквизиты без «№ … от …»: длинные номера реестров/лицензий, коды договоров, даты документов.
# После номера допускается точка/запятая конца предложения («…под номером 9876543210.» — Т8: не ловилось),
# но не десятичная дробь («123456,78»): за знаком должен идти пробел, конец, кавычка или скобка
_LONGNUM_RX = re.compile(r"(?i:№|(?<![а-яёa-z])n(?![а-яёa-z])|номер\w*|грро|инн|огрн|кпп|реестр\w*|рег\.?|лиценз\w*)"
                         r"[^\d\n]{0,20}(\d{6,})(?!\d)(?![.,][^\s»\"”')\]])")
# «сч[её]т»/«акт» — с начала слова: «Расчёт … по МРР-2017» читался как «счёт МРР-2017», «факт» — как «акт»
# (доработка 13.11: код методики из справочника уходил в выдумки как «код договора»)
_DOCCODE_RX = re.compile(r"(?i:(?<![а-яё])(?:договор\w*|протокол\w*|акт(?:а|у|ом|ы|ов|е|ах|ам|ами)?(?![а-яё])|лицензи\w*|"
                         r"заявк\w*|сч[её]т\w*|контракт\w*))[^.;\n]{0,40}?"
                         r"(?<![А-ЯЁA-Za-zа-яё])([А-ЯЁA-Z]{1,3}[‑\-–]\d{2,}(?:[‑\-–/][А-ЯЁA-Z]?\d+)*)")
_DOCDATE_RX = re.compile(r"(?:справк\w*|письм\w*|протокол\w*|заключени\w*|(?<![а-яё])акт(?:а|у|ом|ы|ов|е|ах|ам|ами)?(?![а-яё])|договор\w*|лицензи\w*|"
                         r"разрешени\w*|выписк\w*|свидетельств\w*|сертификат\w*|аттестат\w*)[^.;\n]{0,80}?"
                         r"\b(?:от|выдан\w*)\s+(\d{1,2}\.\d{1,2}\.(?:19|20)\d{2})", re.I)
_VOLREF_RX = re.compile(r"(?<![А-Яа-яЁё])[Тт]ом[аеу]?\s*№?\s*(\d+(?:\.\d+)*)")


def _orgish(name: str, before: str) -> bool:
    """«…» похоже на название организации/объекта: стоит после «ООО», «полигоне», «лаборатория»…
    или само выглядит как фирменное («ЭкоТех», «Эко-Контроль», «Полигон‑IV»)."""
    if named_organization(before):
        return True
    if len(name) > 60 or len(name.split()) > 5:
        return False
    if _ORG_CTX_RX.search(before[-50:]):
        return True
    return bool(re.search(r"[а-яёa-z][А-ЯЁA-Z]|[‑\-–][IVXА-ЯЁA-Z\d]|(?<![A-Za-z])[IVX]{2,4}(?![A-Za-z])", name))


_ENT_W_BIG = 4000
_ENT_W_MEMO: dict = {}


def _entity_in(label: str, shall: str) -> bool:
    """Сущность из списка перепроверки относится к этому «стало» (а не к правке другого тома).
    v0.58: сравнение без различия обычных/неразрывных пробелов и дефисов и без различия пробела и переноса строки
    (_cmp_chars): метка «№ 0456/23‑01» (U+202F, U+2011) есть и в «стало», которое эксперт перепечатал с обычными
    знаками, и в «было» из тома, где та же запись разбита переносом строки."""
    def _w(t: str) -> str:
        # круг 4 (R3-03): длинный текст приводится к виду для сравнения один раз (память — по самому объекту строки).
        # Раньше «стало» заново приводилось на КАЖДУЮ сущность списка: карточка и сдаточные на сбойном тексте с сотнями
        # сущностей росли как «сущности × длина» — 240 тыс. знаков: 52 + 25 с на ответ при каждом показе списка
        if len(t) < _ENT_W_BIG:
            return re.sub(r"\s+", " ", _cmp_chars(t))
        hit = _ENT_W_MEMO.get(id(t))
        if hit is not None and hit[0] is t:
            return hit[1]
        r = re.sub(r"\s+", " ", _cmp_chars(t))
        if len(_ENT_W_MEMO) >= 16:
            _ENT_W_MEMO.clear()
        _ENT_W_MEMO[id(t)] = (t, r)
        return r
    label, shall = _w(label), _w(shall)
    bl = b_label_split(label)          # v0.62, B-03: «№ 7794 от 04.12.2025 (дата не подтверждена)» — по самой записи
    if bl:
        return bl[0] in shall
    m = re.match(r"название документа «(.+?)»?$", label)
    if m:
        return m.group(1)[:40] in shall
    if label.startswith("дата закона "):
        return label[len("дата закона "):] in shall
    return label in shall


def _ix_raw(ix: "_Index | None") -> str:
    """Исходный (декодированный) текст тома, кэш на объекте индекса — «№ 4521», «М‑123» сверяются по нему (Т8, A13)."""
    if ix is None:
        return ""
    t = getattr(ix, "_raw_cache", None)
    if t is None:
        t = decode_garbled("\n".join(ix.text))
        try:
            ix._raw_cache = t
        except Exception:  # noqa: BLE001
            pass
    return t


def _ix_tokens(ix: "_Index | None") -> str:
    """Текст тома словами (_tok_norm), кэш на объекте индекса — для номеров ИЗА."""
    if ix is None:
        return ""
    t = getattr(ix, "_tok_cache", None)
    if t is None:
        t = _tok_norm(decode_garbled(" ".join(ix.text)))
        try:
            ix._tok_cache = t
        except Exception:  # noqa: BLE001
            pass
    return t


def _volume_known(n: str, known: set) -> bool:
    return n in known or any(k.startswith(n + ".") or n.startswith(k + ".") for k in known)


# Т8, A13(3): организации без кавычек и формы собственности. (а) прилагательное-топоним с заглавной + слово-
# организация («Псковский завод переработки асфальтобетонной крошки»); (б) слово-организация + имя CamelCase/через
# дефис с заглавной/латиницей («предприятию ЭкоТех», «лаборатории Эко‑Контроль»)
_ORG_WORD = r"(?:завод|комбинат|предприяти|лаборатори|полигон|центр|филиал|станци|управлени|объединени|компани|фирм)[а-яё]*"
_TOPO_ORG_RX = re.compile(
    r"(?<![А-Яа-яЁё])(?:[А-ЯЁ][а-яё]+[‑\-–])?[А-ЯЁ][а-яё]+(?:ск|цк)(?:ий|ая|ое|ие|ого|ой|ому|им|ую|их|ими|ом)\s+"
    + _ORG_WORD + r"(?:\s+[а-яё]+(?:и|ы|ой|ей|ого|его|ых|их|ов|ев)(?![а-яё])){0,4}")
_ORG_NAME_RX = re.compile(
    r"(?<![А-Яа-яЁё])(?i:предприяти|лаборатори|компани|фирм|организаци|завод|комбинат|полигон|центр|оператор|"
    r"перевозчик|подрядчик|исполнител|поставщик)[а-яё]*\s+"
    r"([А-ЯЁ][а-яё]+[А-ЯЁ][А-Яа-яЁё]*|[А-ЯЁA-Z][а-яёa-z]+[‑\-–][А-ЯЁA-Z][А-Яа-яЁёA-Za-z]*|[A-Z][A-Za-z]{2,})"
    r"(?![А-Яа-яЁёA-Za-z0-9])")


def _raw_of_tokens(tokens: str) -> str:
    """Исходный текст базы проекта для пула слов project_text_tokens (кэш volumes._PROJECT_KEYS): «№» и запись
    буквенно-цифрового номера сверяются по нему, а интерфейс перепроверки ответов (volumes._reflag) не меняется."""
    if not tokens:
        return ""
    try:
        from ..pipeline import volumes as _V
        for _mt, rec in list(_V._PROJECT_KEYS.values()):
            if rec.get("tokens") is tokens:
                return rec.get("text") or ""
    except Exception:  # noqa: BLE001
        pass
    return ""


def _novel_entities(shall: str, basis: str, ix: "_Index | None" = None, extra_key: str = "",
                    extra_tokens: str = "", known_volumes: "set | None" = None, volume_tokens: str = "",
                    extra_text: str = "", volume_text: str = "", budget: "_BBudget | None" = None,
                    norm_basis: str | None = None, request: str = "") -> list[str]:
    """Сущности «стало», которых нет ни в «было»/замечании/источниках ответа, ни в остальной базе
    проекта (extra_key/extra_tokens — текст проекта без томов ООС): нормативы и статьи, НАЗВАНИЕ
    документа после номера, даты законов, организации и фирменные названия в кавычках, номера
    реестров/лицензий, коды договоров, даты справок/писем, ссылки на несуществующие тома.
    Сам исправляемый том (ix) — НЕ источник: в нём та же ошибка, что и в «стало»; исключение —
    номера источников выбросов (volume_tokens): ИЗА, которые есть в приложении тома, реальны.
    v0.63, круг 5: названия в кавычках “…”, „…“, ‘…’ видны так же, как в «…» (quote_fold / quote_unfold)."""
    s0 = shall or ""
    s = quote_fold(s0)
    # v0.62, R_B (R-07, допроверка): обычная проверка ссылок и нормативов (обозначения ГОСТ/СП/СанПиН…, статьи, даты законов,
    # коды методик) — на любой длине, как в main; ограничены только дорогие проверки, каждая из которых ищет по всей базе
    # проекта: номер документа «№ …», запись «№ … от …», название, организация, дата и код документа, токены B-01 — не больше
    # _B_MAX_COSTLY разных на текст (_B_MAX_COSTLY_LONG — на длинный; budget — общий для строк подраздела генерации), повтор
    # той же проверки — из памяти. Сработал предел — сущность-пометка B_LONG_LABEL: правка только вручную (обычный путь и
    # «Проверено — внести»), в карточке и сдаточных — отдельная строка
    budget = budget if budget is not None else _BBudget(chars=len(s))
    _c = budget.ctx                         # нормализованный контекст — один на все строки подраздела генерации
    if _c is not None and _c[0] is basis and _c[1] is extra_key:
        base, _p0 = _c[2], _c[3]
    else:
        base, _p0 = _alnum_key(basis) + (extra_key or ""), _tok_norm(basis)
        budget.ctx = (basis, extra_key, base, _p0)
    pools = (_p0, extra_tokens or "")
    # реквизиты документов проекта и организации том цитирует — им он свидетель; нормативам — нет
    pools_req = pools + ((volume_tokens,) if volume_tokens else ())
    # исходный текст тех же источников (Т8, A13: «№ 4521», «М‑123» в нормализованном пуле не отличить от «4521»,
    # «м 123»): замечание/источники — всегда, база проекта — из кэша, том — если передан
    raws = (basis or "", extra_text or _raw_of_tokens(extra_tokens))
    raws_req = raws + ((volume_text or "",) if volume_tokens else ())
    out: list[str] = []
    for ref, pos in _new_refs_pos(s, basis):
        tm = list(_DOC_TYPE_RX.finditer(s[max(0, pos - 90): pos]))
        req = bool(tm) and tm[-1].group(1).lower() in _REQUISITE_TYPES
        if _conflict_label(ref):
            if not _label_confirmed(ref, pools):            # Т8, Б-Т8-5(б): реквизиты норматива не из справочника
                out.append(ref)
            continue
        # R_B (R-07): результат зависит от ссылки и её окружения (90 знаков до, 60 после) — повтор из памяти; номер
        # документа «№ …» — дорогая проверка (в счёт предела), обозначение норматива, статья — без предела
        _k = ("ref", ref, req, s[max(0, pos - 90): pos], s[pos + len(ref): pos + len(ref) + 60])
        _f = lambda: _ref_confirmed(ref, s, pos, pools_req if req else pools, requisite=req,   # noqa: E731
                                    raws=raws_req if req else raws)
        if (budget.costly(_k, _f) if _B_SHORTNUM_RX.match(ref) else budget.cached(_k, _f)) is False:
            out.append(ref)
    if normative_links.has_reference(s):
        # Код из справочника без текста самого пункта не подтверждает пункт.
        out = [x for x in out if not normative_links.single(x)]
        out += normative_links.unresolved(s, raws[0] if norm_basis is None else norm_basis,
                                          raws[1], _known_actual, request=request)
    for m in _TITLE_AFTER_REF_RX.finditer(s):
        title = m.group(1).strip()
        if budget.costly(("title", m.group(0)), lambda: _alnum_key(title)[:60] in base
                         or _registry_title(title, m.group(0))) is False:
            out.append(f"название документа «{title[:70]}»")
    for m in _DATE_LAW_RX.finditer(s):
        _t = _tok_norm(m.group(1)).strip()
        if not budget.cached(("lawdate", _t), lambda: any(_tok_near(p, _t) for p in pools)):
            out.append(f"дата закона {m.group(1)}")
    org_spans: list[tuple[int, int]] = []
    _org_at = bytearray(len(s) + 1)         # R_B (R-07): знак текста внутри найденной организации (вместо перебора org_spans)

    def _in_req(t: str) -> "bool | None":
        """Слова t есть в источниках, базе проекта или томе; None — предел дорогих проверок исчерпан (не проверено)."""
        return budget.costly(("tok", t), lambda: any(_tok_near(p, t) for p in pools_req))
    for m in _ORG_RX.finditer(s):
        org = m.group(0).strip(" ,.;")
        org_spans.append((m.start(), m.end()))
        _org_at[m.start(): m.end()] = b"\x01" * (m.end() - m.start())
        if "<" in org or "_" in org:
            continue
        if (len(_alnum_key(org)) >= 6 or "«" in org or '"' in org) and budget.costly(("org", org), lambda: _org_confirmed(org, pools_req, raws_req)) is False:
            out.append(org)
    from ..pipeline.volumes import _org_name_in_pools
    _qnames = list(_QNAME_RX.finditer(s))
    if '"' in s:
        _qnames += list(_QNAME_STR_RX.finditer(s))             # R4-02: название в паре прямых кавычек
    for m in _qnames:
        if _org_at[m.start()]:
            continue
        name = m.group(1).strip()
        if "_" in name or "<" in name or not _orgish(name, s[max(0, m.start() - 125):m.start()]):
            continue
        t = _tok_norm(name).strip()
        # v0.58 (Т11, №66): в томе-конверсии из PDF название бывает приклеено к слову перед ним («светильникВолна
        # LED-100») — это то же название, а не выдумка (_tok_glued_left; пул и его исходный текст — парами: pools_req и
        # raws_req собраны в одном порядке)
        before = s[max(0, m.start() - 125):m.start()]
        if named_organization(before):
            if budget.costly(("named", name, before), lambda: _org_name_in_pools(
                    t, pools_req, raws_req, name, before=before)) is False:
                _add(out, m.group(0))
            continue
        if t and budget.costly(("qname", t), lambda: any(_tok_near(p, t) or _tok_glued_left(p, t, r)
                                                         for p, r in zip(pools_req, raws_req))) is False:
            _add(out, m.group(0))                          # «Полигон‑IV», «ЭкоТех»
    for m in _TOPO_ORG_RX.finditer(s):
        # Т8, A13(3а): «Псковский завод переработки асфальтобетонной крошки» (без кавычек и ООО)
        if _org_at[m.start()]:
            continue
        org = m.group(0).strip(" ,.;")
        org_spans.append((m.start(), m.end()))
        _org_at[m.start(): m.end()] = b"\x01" * (m.end() - m.start())
        if budget.costly(("org", org), lambda: _org_confirmed(org, pools_req)) is False:
            _add(out, org)
    for m in _ORG_NAME_RX.finditer(s):
        # Т8, A13(3б): «предприятию ЭкоТех», «лаборатории Эко‑Контроль» (имя без кавычек)
        if _org_at[m.start(1)]:
            continue
        name = m.group(1)
        t = _tok_norm(name).strip()
        if t and _in_req(t) is False:
            _add(out, name)
    for m in _LONGNUM_RX.finditer(s):
        if _in_req(m.group(1)) is False:
            _add(out, m.group(1))                          # ГРРО № 9876543210
    for m in _DOCCODE_RX.finditer(s):
        if _in_req(_tok_norm(m.group(1)).strip()) is False:
            _add(out, m.group(1))                          # договор Д‑001
    for m in _DOCDATE_RX.finditer(s):
        token = m.group(1)
        if _in_req(_tok_norm(token).strip()) is False:
            # В источнике дата может быть записана словами. Номер из той
            # же записи должен совпасть вместе с датой в одном источнике.
            from ..pipeline.volumes import _req_in_pools
            left, right = m.span(1)
            if budget.costly(("docdate", token, s[max(0, left-90):right+90]),
                             lambda: _req_in_pools(token, s, left, right, pools_req), 2) is not True:
                _add(out, token)
    for m in _METH_CODE_RX.finditer(s):
        # Т8, Б-Т8-5(а): код методики/документа «заглавные буквы + год» («МРОПР-2006», «МРР-2017»): нет ни в
        # справочнике нормативов, ни в замечании/источниках/базе проекта — выдумка (№70: «методика МРОПР-2006» во
        # всех трёх томах; сам том — не свидетель, как и для нормативов)
        code = m.group(1)
        if code.split("-")[0].split("‑")[0].split("–")[0].upper() in _CODE_NOT_DOC:
            continue
        t = _tok_norm(code).strip()
        if not budget.cached(("meth", t), lambda: _code_in_registry(t) or any(_tok_near(p, t) for p in pools)):
            _add(out, code)
    for m in _KM_RANGE_RX.finditer(s):
        # Т8, Б-Т8-5: километраж/пикет участка — данные проекта: подтверждает база проекта или сам том (как реквизиты),
        # иначе выдумка. Участок «км A – км B» — одной сущностью, если не подтверждён хотя бы один его конец (№27:
        # «км 35+200 – км 41+120» — начало дороги реально, конец выдуман; ПК 2 по ТКР.АД — км 42+264,5 – 48+187)
        ends = [x.group(0) for x in _KM_RX.finditer(m.group(0))]
        ends += [] if len(ends) > 1 or not m.group(1) else [m.group(1)]
        bad = [x for x in ends if _in_req(_tok_norm(("км " if x[:1].isdigit() else "") + x).strip()) is False]
        if bad:
            _add(out, m.group(0).strip())
    if known_volumes:
        # аудит v0.62 (B, П2): том, который называет само замечание, «было» или источник ответа (basis), — не выдумка
        # ИИ, даже если в базу он не загружен (Пример №15/37/60: «заменить актуальными данными из Раздела 1,
        # Том 1.2 (ИРД)» — «том 1.2» в ответе стирался заглушкой и блокировал «Проверено — внести»)
        named = {mm.group(1) for mm in _VOLREF_RX.finditer(basis or "")}
        for m in _VOLREF_RX.finditer(s):
            if not _volume_known(m.group(1), known_volumes) and not (named and _volume_known(m.group(1), named)):
                out.append(m.group(0).strip())             # «Том 8» — в проекте такого нет
    out = _b_more(s, pools, pools_req, out, raws_req, budget=budget)   # v0.62, аудит B: номер и дата одной записью
    if budget.hit:
        out.append(B_LONG_LABEL)
    return quote_unfold(list(dict.fromkeys(out)), s0, s)


# Т8, Б-Т8-5(а): код методики/документа — заглавные буквы, дефис и год («МРОПР-2006», «МРР-2017», «ОНД-86»). Не
# коды документов: ИЗА/ПК/ТП… («ИЗА-6001», «ПК-2»), обозначения нормативов с номером (ГОСТ/СП… — их ведёт _REF_RX)
_METH_CODE_RX = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё\-‑–/.])([А-ЯЁ]{2,7}[-‑–](?:19[5-9]\d|20[0-3]\d|[7-9]\d))"
                           r"(?![0-9A-Za-zА-Яа-яЁё]|[-‑–/.,]\d)")
_CODE_NOT_DOC = {"ИЗА", "ПК", "ИСТ", "НИЗ", "ТП", "КТП", "БКТП", "ВЛ", "КЛ", "ЛЭП", "АЗС", "ПС", "ГОСТ", "СП", "СНИП",
                 "РД", "МУ", "ГН", "ОДМ", "ВСН", "СН", "ФЗ", "КМ", "ФККО", "ОКПД", "ОКВЭД", "ДТ", "АИ", "ТО"}
# Т8, Б-Т8-5: километраж/пикет «км 35+200», «ПК 412+50»
_KM_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:км|КМ|ПК)\s*\d{1,4}\s*\+\s*\d{1,3}(?:[,.]\d{1,2})?(?!\d)")
# участок: «км 35+200 – км 41+120», «км 35+200 – 52+000» (второй конец без «км» — group(1))
_KM_RANGE_RX = re.compile(_KM_RX.pattern + r"(?:\s*[–—‑-]\s*(?:(?:км|КМ|ПК)\s*\d{1,4}\s*\+\s*\d{1,3}(?:[,.]\d{1,2})?(?!\d)|"
                          r"(\d{1,4}\s*\+\s*\d{1,3}(?:[,.]\d{1,2})?)(?!\d)))?")
_REG_TOKENS: dict[str, str] = {}


def _code_in_registry(tok: str) -> bool:
    """Код («мрр 2017») встречается в справочнике нормативов (обозначение, название, замена, примечание)."""
    if "t" not in _REG_TOKENS:
        try:
            from ..normatives.engine import _registry
            _REG_TOKENS["t"] = _tok_norm(" | ".join(
                " ".join(str(it.get(f) or "") for f in ("id", "title", "replaced_by", "note"))
                for it in _registry().values()))
        except Exception:  # noqa: BLE001
            _REG_TOKENS["t"] = ""
    return _tok_near(_REG_TOKENS["t"], tok)


# Т8, Б-Т8-5(б): орган, издавший акт, — по нему номер из справочника сверяется с ТЕМ актом («утв. Минприроды России
# 17.08.2003 № 87» — в справочнике № 87 — это ПП РФ от 16.02.2008 и приказ Минприроды России от 13.04.2009)
_ORGAN_RX = re.compile(
    r"(?<![А-Яа-яЁё])(?:Мин[а-яё]{3,}|МПР(?![А-Яа-яЁё])|Рос[а-яё]*(?:надзор|рыболовств|гидромет|недр|водресурс|лесхоз|"
    r"стандарт|стат|автодор)[а-яё]*|Госком[а-яё]+|Правительств[а-яё]*|Главн[а-яё]+\s+государственн[а-яё]+\s+"
    r"санитарн[а-яё]+\s+врач[а-яё]*)")
_MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")
_DATE_ANY_RX = re.compile(r"(\d{1,2})\.(\d{1,2})\.((?:19|20)\d{2})|(\d{1,2})\s+([а-яё]+)\s+((?:19|20)\d{2})", re.I)


def _date_norm(m: "re.Match") -> str:
    if m.group(1):
        return f"{int(m.group(1)):02d}.{int(m.group(2)):02d}.{m.group(3)}"
    w = m.group(5).lower()
    for i_, st in enumerate(_MONTHS):
        if w.startswith(st) and (st != "ма" or w in ("мая", "май")):
            return f"{int(m.group(4)):02d}.{i_ + 1:02d}.{m.group(6)}"
    return ""


def _registry_conflict(shall: str, start: int, end: int, head: str) -> "tuple[str, int] | None":
    """Т8, Б-Т8-5(б): номер «№ N» есть в справочнике нормативов, но названные рядом орган/тип акта/дата не
    совпадают ни с одной записью этого номера — значит, это не тот норматив, а реквизиты без подтверждения:
    → (подпись сущности — от органа/типа акта до номера, её позиция). None — нет справочного номера, нет
    сведений для сверки или они совпали. Реквизит документа проекта (письмо, справка, протокол… ближе к номеру,
    чем акт) не сверяется: номер принадлежит ему."""
    try:
        from ..normatives.engine import _registry
        from ..pipeline.volumes import _norm_key as _nk_src  # noqa: F401 — модуль доступен (иначе except)
        _norm_key = _norm_key_cmp            # v0.58: «12.1.005‑88» = «12.1.005-88» (_cmp_chars)
        k = _norm_key(head)
        if not k:
            return None
        same = [it for it in _registry().values() if _norm_key(str(it.get("id") or "")) == k]
        if not same:
            return None
    except Exception:  # noqa: BLE001
        return None
    lo = max(0, start - 110)
    pre = shall[lo:start]
    cut = max(pre.rfind(c) for c in "(;\n)№")
    # Орган из предыдущего законченного предложения не относится к акту.
    # Точки в дате и сокращениях «г.», «ред.» не отделяют реквизиты.
    for boundary in re.finditer(r"(?:[а-яё]{4,}\.|\bгод\.|[!?])(?=\s+[А-ЯЁ])", pre):
        cut = max(cut, boundary.end() - 1)
    c0 = lo + cut + 1
    clause = shall[c0:start]
    tms = list(_DOC_TYPE_RX.finditer(clause))
    if tms and tms[-1].group(1).lower() in _REQUISITE_TYPES:
        return None
    orgs = list(_ORGAN_RX.finditer(clause))
    organ = orgs[-1].group(0).lower()[:6] if orgs else ""
    if organ.startswith("минист"):
        organ = ""                     # «Министерство природных ресурсов…» — полное имя, со справочником не сверить
    dates = [d for d in (_date_norm(x) for x in _DATE_ANY_RX.finditer(clause)) if d]
    okey = _b_organ_key(clause)            # v0.62, B-08: орган и полным именем
    if not (organ or okey or dates):
        # перед номером нет ни органа, ни даты: тип акта и дату ПОСЛЕ номера («ПП РФ № 881 от 29.05.2024») уже
        # сверяет _known_actual — сущность остаётся прежней («№ 881 от 29.05.2024»)
        return None
    ma = re.match(r"\s*от\s*(\d{1,2}\.\d{1,2}\.(?:19|20)\d{2}|\d{1,2}\s+[а-яё]+\s+(?:19|20)\d{2})", shall[end:end + 30], re.I)
    if ma:
        dates.append(_date_norm(_DATE_ANY_RX.match(ma.group(1))))
    date = dates[-1] if dates else ""
    acts = list(_NORM_STEM_RX.finditer(clause))
    dtype = _doc_type_of(clause + " " + head)
    if not (organ or date or dtype):
        return None

    def _organ_ok(it) -> bool:
        idt = (str(it.get("id") or "") + " " + str(it.get("title") or "")[:60]).lower().replace("ё", "е")
        if organ.startswith("правит"):
            return "правительств" in idt or _doc_type_of(idt) in ("пп", "распоряжение")
        if organ.startswith(("мпр", "минпри")):
            return "минпри" in idt or "мпр " in idt          # МПР России — прежнее имя Минприроды (6.x №26)
        return organ.replace("ё", "е") in idt
    if date and any(str(it.get("date") or "") == date and _b_organ_ok(okey, it) for it in same):
        # номер и дата совпали со справочником — акт тот же, расходится лишь имя органа (вышестоящее министерство,
        # прежнее название: «Приказом Минсельхоза РФ от 06.05.2020 № 238» — в справочнике приказ Росрыболовства от
        # той же даты; так пишет и сам том 6.2 №46) — не выдумка
        return None
    cand = same
    if dtype:
        cand = [it for it in cand if not _doc_type_of(str(it.get("id") or "") + " " + str(it.get("title") or "")[:40])
                or _doc_type_of(str(it.get("id") or "") + " " + str(it.get("title") or "")[:40]) == dtype]
    if organ:
        cand = [it for it in cand if _organ_ok(it)]
    if okey:
        cand = [it for it in cand if _b_organ_ok(okey, it)]
    if date:
        cand = [it for it in cand if not str(it.get("date") or "") or str(it.get("date")) == date]
    if cand:
        return None
    starts = [x.start() for x in orgs[-1:]] + [x.start() for x in acts[-1:]] + \
        [x.start() for x in _DATE_ANY_RX.finditer(clause)][-1:]
    s0 = c0 + (min(starts) if starts else 0)
    e0 = end + (ma.end() if ma else 0)
    lab = shall[s0:e0].strip(" ,.;")
    return (lab, s0) if lab else None


def _conflict_label(ref: str) -> bool:
    """Подпись сущности «реквизиты не из справочника» начинается с органа, типа акта или даты (обычные ссылки
    _REF_RX — с «№», ГОСТ/СП, «ст.», числа)."""
    return "№" in ref and bool(_ORGAN_RX.match(ref) or _NORM_STEM_RX.match(ref) or _DATE_ANY_RX.match(ref))


def _label_confirmed(ref: str, pools: tuple) -> bool:
    """Такую подпись подтверждает номер ВМЕСТЕ с тем, что отличает акт: с той же датой рядом (±150 знаков), без
    даты — с тем же органом/типом акта перед номером (±100). Одно «приказом Минприроды России» в базе есть
    всегда, а «Приказ Росрыболовства от 06.05.2020 № 238» в базе подтверждает и «Приказом Минсельхоза РФ от
    06.05.2020 № 238» (формулировки органа у одного акта расходятся)."""
    t = _tok_norm(ref).strip()
    if t and any(_tok_near(p, t) for p in pools):
        return True
    mn = re.search(r"№\s*([\w/\-–‑]*\d[\w/\-–‑]*)\s*$", ref)
    num = _tok_norm(mn.group(1)).strip() if mn else ""
    if not num:
        return False
    md = list(_DATE_ANY_RX.finditer(ref))
    d = _date_norm(md[-1]) if md else ""
    if d:
        d_rx = re.compile(" " + re.escape(_tok_norm(d).strip()) + " ")
        okey = _b_organ_key(ref)
        if okey:                           # v0.62, B-08: «приказом Минсельхоза … № 109» ≠ «приказ Минприроды … № 109»
            return any(_b_num_date_organ(p, num, d_rx, okey) for p in pools)
        return any(_tok_near(p, num, before=d_rx, win_b=150) or _tok_near(p, num, after=d_rx, win_a=150) for p in pools)
    mo = list(_ORGAN_RX.finditer(ref)) or list(_NORM_STEM_RX.finditer(ref))
    if not mo:
        return False
    stem = _tok_norm(mo[-1].group(0)).split()[0][:5]
    return any(_tok_near(p, num, before=re.compile(" " + re.escape(stem)), win_b=100) for p in pools)


def _add(out: list, x: str) -> None:
    """Добавить сущность, если она не часть уже найденной («Д‑001» внутри «№ Д‑001 от 20.04.2024»)."""
    if x and not any(x in o for o in out):
        out.append(x)


def _registry_title(title: str, ref_with_number: str = "") -> bool:
    """Название совпадает с названием ТОГО норматива из справочника, чей номер стоит перед
    ним; если номер справочнику неизвестен — по любому названию справочника."""
    try:
        from ..normatives.engine import _registry
        from ..pipeline.volumes import _norm_key as _nk_src  # noqa: F401 — модуль доступен (иначе except)
        _norm_key = _norm_key_cmp            # v0.58: «12.1.005‑88» = «12.1.005-88» (_cmp_chars)
        k = _alnum_key(title)[:40]
        if not k:
            return False
        num = _norm_key(re.sub(r"[«\"].*$", "", ref_with_number or ""))
        items = [it for it in _registry().values() if it.get("title")]
        same_num = [it for it in items if num and _norm_key(str(it.get("id") or "")) == num]
        pool = same_num or items
        return any(k in _alnum_key(str(it.get("title") or "")) or
                   _alnum_key(str(it.get("title") or ""))[:40] in _alnum_key(title) for it in pool)
    except Exception:  # noqa: BLE001
        return False


# «указ» — только слово «указ» (не «указанному письму…»), «правил» — не «правильно»: с датой без точек (ниже)
# эти места стали доходить до проверки чаще
_NORM_STEM = (r"(?:постановлени|распоряжени|приказ|закон|кодекс|(?<![а-яё])указ(?:а|у|ом|е)?(?![а-яё])|"
              r"методик|правил(?!ьн)|(?<![а-яё])пп(?![а-яё]))")
_NORM_TYPE_BEFORE_RX = re.compile(_NORM_STEM + r"\w*[^.;\n]{0,80}$", re.I)
_NORM_STEM_RX = re.compile(_NORM_STEM, re.I)
# документы-реквизиты: если БЛИЖАЙШИЙ к «№» тип документа — письмо/справка/договор…, номер принадлежит ему, даже когда
# раньше в окне стоит «приказ»/«закон» («Согласно приказу Минприроды получено письмо от 12.03.2021 № 77», «На основании
# закона выдана справка от … № 77» — Т8, проверка F2: номер письма считался номером норматива и не заменялся заглушкой)
_REQ_STEM_RX = re.compile(
    r"письм|справк|договор|лиценз|протокол|заключени|свидетельств|сертификат|аттестат|разрешени|выписк|паспорт|"
    r"(?<![а-яё])акт(?:а|у|ом|ы|ов|е|ах|ам|ами)?(?![а-яё])", re.I)
# дата акта между типом и номером («Постановлению Правительства РФ от 31.05.2023 № 1043», «приказу Минприроды
# России от 08.12.2020 г. № 1028»): точки даты обрывали _NORM_TYPE_BEFORE_RX, и номер НОРМАТИВА уходил в
# заглушку «____ (уточнить)» (Т8, 6.3 №68) — перед проверкой дата заменяется словом без точек
_ACT_DATE_RX = re.compile(r"\d{1,2}\.\d{1,2}\.\d{2,4}(?:\s*г(?:ода|\.)?)?|"
                          r"\d{1,2}\s+[а-яё]+\s+\d{4}\s*(?:г(?:ода|\.)?)?", re.I)


def _norm_type_before(text_before: str) -> bool:
    """Перед номером — тип акта (постановление/приказ/закон…), в том числе с органом и датой «от …», и он
    БЛИЖАЙШИЙ к номеру тип документа (после него не назван документ-реквизит: письмо, справка, договор…)."""
    t = _ACT_DATE_RX.sub("ДАТА", text_before or "")
    if not _NORM_TYPE_BEFORE_RX.search(t):
        return False
    last_norm = max(m.start() for m in _NORM_STEM_RX.finditer(t))
    return not any(m.start() > last_norm for m in _REQ_STEM_RX.finditer(t))


# граница реквизита при замене заглушкой: «№ 12» не должен находиться внутри «№ 1234» (Т8: «№ 1234» →
# «____ (уточнить)34»); слева — не буква/цифра, справа — не цифра/буква. Исключение: дата в конце сущности слитно
# с «г.»/«года» («№ 4521 от 01.02.2023г.» — Т8, проверка F3: такой реквизит уходил вручную вместо заглушки)
_DATE_END_RX = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}$")


# метки аудита B, запись которых заглушкой не заменяется (правка — вручную с причиной, запись — с пометкой)
_B_KEEP_NOTES = ("название акта не совпадает", "нет в источниках; название акта не совпадает",
                 "номер есть в источниках, но у другого органа")


def _bounded_rx(ent: str) -> "re.Pattern":
    tail = r"(?![0-9A-Za-zА-Яа-яЁё])"
    if _DATE_END_RX.search(ent):
        tail = r"(?:" + tail + r"|(?=г(?:\.|ода(?![а-яё])|(?![а-яё]))))"
    return re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])" + re.escape(ent) + tail)


def _defuse_requisites(shall: str, novel: list[str]) -> tuple[str, list[str], list[str]]:
    """ОБЕЗВРЕЖИВАНИЕ (узел 3, Opus): неподтверждённые организации, лицензии и реквизиты
    «№ … от …» заменяются на «____ (уточнить)» — правка идёт дальше обычным путём;
    нормативы, статьи и названия документов без источника обезвредить нельзя — остаются
    причиной ручного размещения. → (новое «стало», обезвреженные, оставшиеся)."""
    defused: list[str] = []
    remaining: list[str] = []
    t = shall or ""
    for ent in novel:
        e = ent.strip()
        bl = b_label_split(e)
        if bl and bl[1].startswith(_B_KEEP_NOTES):
            # v0.63 (B, п. 1б): номер акта заглушкой не заменяется — вручную с причиной. Проверка v0.63 (R63-04): и запись
            # «у другого органа» — номер НАСТОЯЩИЙ, он нужен эксперту для сверки: заглушка стирала его в ручном файле, PDF и
            # финал-проверке без объяснения; теперь запись остаётся с пометкой во всех файлах, правка — вручную с причиной
            remaining.append(e)
            continue
        if bl:
            # v0.62, B-02/B-03: дата документа/акта не подтверждена — заглушка только на дате («№ 7794 от ____ (уточнить)»)
            t2 = b_defuse_label(t, bl)
            if t2 is not None:
                t = t2
                defused.append(e)
            elif b_defuse_label(shall or "", bl) is None:
                remaining.append(e)
            continue
        is_norm = bool(re.match(r"(?:ГОСТ|СП\b|СНиП|СанПиН|РД\b|ОДМ|ВСН|МУ\b|ГН\b|ISO|ИСО|ст\.|стать|название документа|дата закона|\d+-ФЗ)", e, re.I))
        # Т8, Б-Т8-5: код методики («МРОПР-2006»), норматив с реквизитами не из справочника («Минприроды России
        # 17.08.2003 № 87», «приказом … № 87») и километраж («км 35+200») заглушкой не заменяются — остаются причиной
        # ручного внесения (в сдаточных и ручном файле — с пометкой «[⚠ нет в источниках]»)
        is_norm = is_norm or bool(normative_links.single(e) or _METH_CODE_RX.fullmatch(e)
                                  or _KM_RANGE_RX.fullmatch(e) or _conflict_label(e)
                                  or ("№" in e and _norm_type_before(e[:e.find("№")])))
        rx_e = _bounded_rx(e) if e else None
        if not is_norm and e.startswith(("№", "N")):
            # «постановлением … № 274 от 01.03.2022» — номер НОРМАТИВА: заглушкой не обезвреживается
            # (иначе «____» превращало правку в «расчётный шаблон», Т7: 6.1 №25, 6.2 №48); дата акта
            # между типом и номером («… от 31.05.2023 № 1043») — тоже норматив (Т8, 6.3 №68)
            m_ = rx_e.search(t) if rx_e else None
            if m_ and _norm_type_before(t[max(0, m_.start() - 90): m_.start()]):
                is_norm = True
        if is_norm:
            remaining.append(e)
            continue
        # замена только ПО ГРАНИЦАМ (Т8: «№ 12» портил «№ 1234» → «____ (уточнить)34»); дата слитно с «г.»
        # («от 01.02.2023г.») — заглушка отделяется пробелом, как у даты с пробелом: «____ (уточнить) г.»
        if rx_e is not None and rx_e.search(t):
            t = rx_e.sub(lambda m: "____ (уточнить)" + (" " if m.string[m.end():m.end() + 1].isalpha() else ""), t)
            defused.append(e)
        elif rx_e is not None and rx_e.search(shall or "") and any(e in d for d in defused):
            continue                      # снята вместе с более длинной сущностью («Д‑001» в «№ Д‑001 от …»)
        else:
            remaining.append(e)
    t = re.sub(r"(?:____ \(уточнить\)[,;\s]*){2,}", "____ (уточнить) ", t)
    return t.strip(), defused, remaining


_OFF_TOPIC_REASON = "цитата «было» найдена, но место не по теме замечания"


def _off_topic(ix: "_Index", i: int, k: int, was: str, remark: str) -> str:
    """Цитата найдена, но не по теме замечания (приёмка, рек. 3: 6.2 №36 стёрла сведения
    об УПРЗА по замечанию о высоте источников): у замечания и места правки (окно ± 2
    строки) должно быть хотя бы два общих значимых слова."""
    rw = {w[:6] for w in _sig_words(remark or "")}
    if len(rw) < 4:
        return ""
    lo, hi = max(0, i - 2), min(len(ix.text), i + k + 2)
    ww = {w[:6] for j in range(lo, hi) for w in _sig_words(decode_garbled(ix.text[j]))}
    return "" if len(rw & ww) >= 2 else _OFF_TOPIC_REASON


def _loses_info(was: str, shall: str) -> str:
    """Замена стёрла бы сведения «было», которых в «стало» нет (приёмка: 6.2 №36 — по
    замечанию о высоте источника переписан абзац и пропали УПРЗА «Эколог», сертификат,
    МРР-2017, версия программы). Три и более потерянных именованных сущности → вручную."""
    sk = _alnum_key(shall)
    ents: list[str] = []
    for rx in (_REF_RX, re.compile(r"«[^»\n]{3,40}»"), re.compile(r"\b[A-ZА-ЯЁ]{2,}[-‑–]\d{2,4}\b"),
               re.compile(r"(?:верси[яи]|version)\s*\d+(?:\.\d+)+", re.I)):
        for m in rx.finditer(was or ""):
            t = m.group(0).strip()
            k = _alnum_key(t)
            if len(k) >= 3 and k not in sk and t not in ents:
                ents.append(t)
    if len(ents) >= 3:
        return "замена стёрла бы сведения, которых нет в «стало»: " + "; ".join(e[:40] for e in ents[:4])
    return ""


# охраняемые категории и ограничения: их упоминание в «было» — сведения, которые замена не вправе
# молча стереть (приёмка Т7, 6.2/6.3 №1: из «не затрагивает … водного фонда и ООПТ» осталось
# «не затрагивает земель сельхозназначения и лесного фонда» — эталон эти сведения сохраняет)
_KEY_TERMS = [
    (r"особо\s+охраняем\w*|\bоопт\b", "ООПТ"), (r"водоохран\w*", "водоохранная зона"),
    (r"водн\w*\s+фонд\w*|водного,?\s+(?:[а-яё]+,?\s+)?фонд", "водный фонд"), (r"лесн\w*\s+фонд\w*|лесного,?\s+(?:[а-яё]+,?\s+)?фонд", "лесной фонд"),
    (r"сельскохозяйствен\w*", "земли сельхозназначения"), (r"историко[\s\-‑–]*культурн\w*|культурного\s+наследия|\bокн\b", "объекты культурного наследия"),
    (r"природно[\s\-‑–]*заповедн\w*|заповедн\w*|заказник\w*|национальн\w*\s+парк\w*", "заповедные территории"),
    (r"оздоровительн\w*|курортн\w*|рекреацион\w*", "оздоровительные и рекреационные земли"),
    (r"красн\w*\s+книг\w*", "Красная книга"), (r"санитарно[\s\-‑–]*защитн\w*|\bсзз\b", "СЗЗ"),
    (r"зон\w*\s+санитарной\s+охраны|\bзсо\b", "ЗСО"), (r"рыбохозяйствен\w*", "рыбохозяйственное значение"),
    (r"скотомогильник\w*|биотермическ\w*\s+ям\w*", "скотомогильники"), (r"болот\w*", "болота"),
    (r"месторождени\w*|полезн\w*\s+ископаем\w*", "полезные ископаемые"),
]


def _loses_terms(was: str, shall: str) -> str:
    """Замена стёрла бы упоминание охраняемой категории/ограничения из «было»."""
    w, s = (was or "").lower().replace("ё", "е"), (shall or "").lower().replace("ё", "е")
    lost = [label for rx, label in _KEY_TERMS if re.search(rx, w) and not re.search(rx, s)]
    if lost:
        return "замена стёрла бы сведения из «было»: " + ", ".join(dict.fromkeys(lost))
    return ""


def _orphan_tail(ix: "_Index", i: int, k: int, was: str = "") -> str:
    """После замены осталась бы сирота — продолжение оборванного предложения со строчной буквы
    (приёмка Т7, 6.3 №52: «…общественного транс-» заменено, ниже осталось «порта.»)."""
    last = decode_garbled(ix.text[i + k - 1]).rstrip()
    if not last or last[-1] in ".!?:;»)":
        return ""
    if was:
        _pre, post = _span_context([ix.text[j] for j in range(i, i + k)], was)
        if post:
            return ""                     # после цитаты на строке остаётся свой текст — он и продолжится
    for j in range(i + k, min(len(ix.text), i + k + 3)):
        if j in ix.holders:
            break
        nxt = decode_garbled(ix.text[j]).strip()
        if not nxt:
            continue
        if nxt[:1].islower():
            return f"замена оборвала бы предложение — ниже осталось бы «{nxt[:40]}»"
        break
    return ""


_LIST_ITEM_RX = re.compile(r"^\s*(?:[-–—•]|\d{1,2}[.)]|[а-я]\))\s")


_FKKO_RX = re.compile(r"(?<!\d)\d[\s  ]\d{2}[\s  ]\d{3}[\s  ]\d{2}[\s  ]\d{2}[\s  ]\d(?!\d)")


def _loses_fkko(was: str, shall: str) -> str:
    """Замена стёрла бы код ФККО (и с ним — название отхода) из «было» (проверка 06.11, 6.1 №16: строка
    «Лом и отходы … (4 61 010 01 20 5)» пропала вместе с заменой абзаца о расчёте)."""
    norm = lambda t: re.sub(r"[\s  ]+", " ", t)          # noqa: E731
    lost = [c for c in (norm(m.group(0)) for m in _FKKO_RX.finditer(was or ""))
            if c not in norm(shall or "")]
    return ("замена стёрла бы код ФККО и название отхода: " + "; ".join(dict.fromkeys(lost))) if lost else ""


def _dup_below(ix: "_Index", i: int, k: int, shall: str) -> str:
    """«Стало» повторяет текст, который в томе уже стоит НИЖЕ места замены (до заголовка следующего пункта):
    после замены он оказался бы в томе дважды (проверка 06.11: 6.1 №8 — климат и таблица 3.1, 6.3 №65 —
    абзац «Согласно №89-ФЗ…»)."""
    gs = _grams(_norm(shall))
    if len(gs) < 30:
        return ""
    got: list[str] = []
    for j in range(i + k, min(len(ix.text), i + k + 20)):
        t = decode_garbled(ix.text[j]).strip()
        if not t or j in ix.noise:
            continue
        # только настоящий заголовок останавливает (эвристика head_lines считает заголовком любую короткую
        # строку после короткой — «Основные метеорологические характеристики…» в 6.1 №8)
        if _HEAD_LINE_RX.match(t) or j in ix.caps_head_lines or re.match(r"^табл\w*\s*\d", t, re.I):
            break
        got.append(t)
        if len(got) >= 5:
            break
    tail = " ".join(got)
    gt = _grams(_norm(tail))
    if len(gt) >= 20 and len(gt & gs) / len(gt) >= 0.6:
        return (f"в «стало» повторяется текст, который в томе уже стоит ниже («{tail[:70]}…») — правка шире "
                f"найденной цитаты, внести вручную")
    return ""


def _stale_near_window(ix: "_Index", i: int, k: int, shall: str, radius: int = 4) -> str:
    """До внесения: «стало» называет замену устаревшего норматива, а соседние строки тома (±radius) ссылаются
    на сам устаревший — после замены в томе было бы противоречие (проверка 06.11, 6.1 №25: строкой выше
    осталось «…приложениях к постановлению … № 913»)."""
    try:
        from ..normatives.engine import _registry
        from ..pipeline.volumes import _norm_key as _nk_src  # noqa: F401 — модуль доступен (иначе except)
        _norm_key = _norm_key_cmp            # v0.58: «12.1.005‑88» = «12.1.005-88» (_cmp_chars)
        reg = _registry()
    except Exception:  # noqa: BLE001
        return ""
    around = " ".join(decode_garbled(ix.text[j]) for j in list(range(max(0, i - radius), i))
                      + list(range(i + k, min(len(ix.text), i + k + radius))))
    around, shall = _cmp_chars(around), _cmp_chars(shall)      # v0.58: «№ 2409‑р» = «№ 2409-р»
    for item in reg.values():
        if str(item.get("status") or "") not in ("replaced", "cancelled"):
            continue
        old_key = _norm_key(str(item.get("id") or ""))
        new_keys = [x for x in re.findall(r"№\s*([\w\-]+)", str(item.get("replaced_by") or "")) if x]
        if not old_key or not new_keys:
            continue
        if any(re.search(r"№\s*" + re.escape(x) + r"(?![\w])", shall) for x in new_keys) and \
                re.search(r"№\s*" + re.escape(old_key) + r"(?![\d])", around):
            return (f"рядом в томе остаётся устаревший {item.get('id')}, а «стало» называет его замену — "
                    f"в томе было бы противоречие; заменить оба места вручную")
    return ""


def _list_to_paragraph(ix: "_Index", i: int, k: int, shall: str) -> str:
    """Перечень из «было» (после вводной фразы «…:») заменился бы сплошным абзацем — вводная фраза
    осталась бы без списка (приёмка Т7, 6.3 №65: «…будут образовываться следующие виды отходов:»
    + абзац вместо двух пунктов)."""
    lines = [decode_garbled(ix.text[j]).strip() for j in range(i, i + k)]
    items = [l for l in lines if _LIST_ITEM_RX.match(l)]
    if len(items) < 2:
        return ""
    prev = ""
    for j in range(i - 1, max(-1, i - 4), -1):
        prev = decode_garbled(ix.text[j]).strip()
        if prev:
            break
    if not prev.endswith(":"):
        return ""
    if sum(1 for l in (shall or "").splitlines() if _LIST_ITEM_RX.match(l)) >= 2:
        return ""
    return "перечень после «" + prev[-40:] + "» заменился бы сплошным абзацем — внести вручную"


def _list_boundary(ix: "_Index", i: int, k: int, was: str) -> str:
    """«Было» обрывается внутри списка или на метке «…:» — замена оставила бы хвост старого
    списка рядом с новым текстом (приёмка, рек. 4: 6.1 №10, 6.3 №55)."""
    last = decode_garbled(ix.text[i + k - 1]).rstrip()
    nxt = ""
    for j in range(i + k, min(len(ix.text), i + k + 3)):
        nxt = decode_garbled(ix.text[j]).strip()
        if nxt:
            break
    item = re.compile(r"^(?:[-–—•]|\d{1,2}[.)]|[а-я]\))\s")
    if last.endswith(":") and nxt and item.match(nxt):
        return "«было» кончается на вводной фразе списка — сам список остался бы старым"
    first = decode_garbled(ix.text[i]).lstrip()
    if item.match(first) and last.endswith((";", ".")) and nxt and item.match(nxt):
        return ""            # «было» — целый пункт списка: замена пункт-на-пункт безопасна (№73)
    if last.endswith(";") and nxt and (item.match(nxt) or nxt[:1].islower()):
        return "«было» обрывается внутри списка — хвост списка остался бы старым"
    return ""


@dataclass(frozen=True)
class _TextSpan:
    """Границы дословной цитаты внутри обычных w:t, без полей и других объектов."""
    first: Any
    start: int
    last: Any
    stop: int
    before: str
    after: str


def _quote_bounds(text: str, phrase: str):
    """Границы в исходной строке. Перенос в PDF мог стать пробелом в Word.
    Повтор даже с другим числом пробелов исключает выбор первого места."""
    words = phrase.replace("œ", "–").split()
    if not words:
        return None
    clean = " ".join(text.replace("œ", "–").split())
    target = " ".join(words)
    start = clean.find(target)
    if start < 0:
        return None
    if clean.find(target, start + 1) >= 0:
        return "multiple"
    if text == clean:
        return start, start + len(target)
    # Считаем пробельную последовательность за один знак, сохраняя
    # фактические отступы соседей, включая неразрывные пробелы.
    pos = 0
    for token in re.finditer(r"\S+", text):
        stop = pos + len(token[0])
        if pos <= start < stop:
            left = token.start() + start - pos
        if start + len(target) <= stop:
            return left, token.start() + start + len(target) - pos
        pos = stop + 1
    return None


def _literal_span(par, was: str) -> _TextSpan | None:
    """Ищем непрерывный участок текста. Нельзя пересекать границы закладки,
    гиперссылки, табуляцию или разрыв даже при склеенном Paragraph.text."""
    from docx.oxml.ns import qn
    visible = par.text
    bounds = _quote_bounds(visible, was)
    if not isinstance(bounds, tuple):
        return None
    left, right = bounds
    before, phrase, after = visible[:left], visible[left:right], visible[right:]
    run, prop, text = qn("w:r"), qn("w:rPr"), qn("w:t")
    groups = [[]]
    for child in par._p:
        if child.tag != run:
            groups.append([])
            continue
        for node in child:
            if node.tag == text:
                if node.text:
                    groups[-1].append(node)
            elif node.tag != prop:
                groups.append([])
    for group in groups:
        pos = "".join(t.text for t in group).find(phrase)
        if pos < 0:
            continue
        offset, end = 0, pos + len(phrase)
        for t in group:
            nxt = offset + len(t.text)
            if offset <= pos < nxt:
                first, start = t, pos - offset
            if end <= nxt:
                return _TextSpan(first, start, t, end - offset, before, after)
            offset = nxt
    return None


def _unsafe_print_style(ix, par) -> bool:
    """Скрытый или зачёркнутый фрагмент не должен стать действующим текстом."""
    from .docx_compare import _VISIBILITY, _W, _VAL, _obscures, _enabled
    tags = _VISIBILITY | {_W + "strike", _W + "dstrike"}

    def obscured(root):
        return any(_obscures(el) if el.tag in _VISIBILITY else _enabled(el) for el in root.iter(*tags))

    if obscured(par._p):
        return True
    doc = getattr(getattr(ix, "word_tables", None), "doc", None)
    if doc is None:
        return False
    # Смотрим только на применённые стили, включая стили по умолчанию и basedOn.
    # Значения свойств перечитываем непосредственно перед записью.
    root = doc.styles.element
    defaults = root.find(_W + "docDefaults")
    if defaults is not None and obscured(defaults):
        return True
    styles = {el.get(_W + "styleId"): el for el in root.findall(_W + "style")}
    names = {name for name, el in styles.items() if el.get(_W + "default") in ("on", "1", "true")}
    names.update(el.get(_VAL) for el in par._p.iter(_W + "pStyle", _W + "rStyle"))
    for table in par._p.iterancestors(_W + "tbl"):
        style = table.find(_W + "tblPr/" + _W + "tblStyle")
        if style is not None:
            names.add(style.get(_VAL))
    seen = set()
    while names:
        name = names.pop()
        if not name or name in seen or name not in styles:
            continue
        seen.add(name)
        if obscured(styles[name]):
            return True
        base = styles[name].find(_W + "basedOn")
        if base is not None:
            names.add(base.get(_VAL))
    return False


def _shape_reason(ix: "_Index", i: int, k: int, was: str) -> str:
    """Сложный абзац нельзя пересобирать целиком из плоского текста."""
    from docx.oxml.ns import qn
    from .docx_compare import _cuts_token
    from .word_numbering import numbered
    visible = "\n".join(par.text for par in ix.pars[i:i+k])
    def comparable(value):
        # Дополнительное сравнение служит только для отказа при обрыве.
        # Один знак на входе соответствует одному знаку в исходном тексте.
        value = decode_garbled(value).lower().replace("ё", "е")
        return re.sub(r"(?<=\d)\.(?=\d)", ",", value).translate(str.maketrans("×*·", "ххх"))
    bounds = _quote_bounds(comparable(visible), comparable(was))
    if bounds == "multiple":
        return "цитата повторяется в одном абзаце — уточните границы правки вручную"
    if isinstance(bounds, tuple) and _cuts_token(visible, *bounds):
        return "цитата обрывает слово или число, степень или единицу измерения — проверьте границы замены"
    for pos, par in enumerate(ix.pars[i:i+k]):
        if k > 1 and numbered(par):
            return "нельзя объединять пункты с автоматической нумерацией Word — задайте правку каждого абзаца отдельно"
        if (pos and not par._p.xpath(".//w:t") and par._p.xpath("./m:oMath|./m:oMathPara|./w:r/w:sym")):
            # Промежуточный абзац с формулой или символом Word не несёт
            # заменяемого текста и защищён от удаления в _drop_if_empty.
            continue
        if par._p.xpath(".//w:fldChar|.//w:instrText|.//w:ins|.//w:del|.//w:moveFrom|.//w:moveTo"
                        "|.//w:rPrChange|.//w:pPrChange|.//w:delText"):
            return "в месте замены есть поле или исправления Word — внесите правку вручную"
        if _unsafe_print_style(ix, par):
            return ("в абзаце есть скрытый, нечитаемый или зачёркнутый текст"
                    " — проверьте его в Word и внесите правку вручную")
        # У абзацев с разными стилями сохраняем прежнее требование
        # дословного выделения, в том числе неразрывных пробелов.
        styled = par._p.xpath("./w:r[2]") and par._p.xpath("./w:r/w:rPr")
        if k == 1 and (not styled or was.strip() in par.text) and _literal_span(par, was):
            continue
        if styled:
            return ("границы цитаты в абзаце с форматированием не определены дословно"
                    " — внесите правку вручную, чтобы сохранить оформление")
        for child in par._p:
            if child.tag == qn("w:pPr"):
                continue
            if child.tag == qn("w:r") and all(t.tag in (qn("w:t"), qn("w:rPr")) for t in child):
                continue
            # В старых томах встречается оболочка без адреса, целиком входящая в цитату.
            if (child.tag == qn("w:hyperlink") and not child.attrib and k == 1
                    and par.text.strip() == was.strip()
                    and all(node.tag in (qn("w:r"), qn("w:t"), qn("w:rPr")) for node in child.iterdescendants())):
                continue
            return ("границы цитаты пересекают объект Word или не совпадают с текстом сложного абзаца"
                    " — внесите правку вручную, чтобы сохранить оформление")
    return ""


@dataclass(frozen=True)
class _StyledPart:
    """Положение w:t относительно начала цитаты. Первый узел может начаться раньше."""
    node: Any
    start: int
    stop: int
    style: bytes


def _styled_change(par, change):
    """В цитате с несколькими стилями меняем только однозначный участок одного стиля.

    Все координаты считаем по исходным w:t. Соседние верхние и нижние индексы
    нельзя переносить в первый фрагмент цитаты, даже если его текст неизменен.
    """
    from lxml import etree
    span, body, result = change
    if span is None or span.first.getparent() is span.last.getparent():
        return change
    pieces, pos = [], -span.start
    nodes = par._p.xpath("./w:r/w:t")
    for node in nodes[nodes.index(span.first):nodes.index(span.last)+1]:
        if not node.text:
            continue
        props = node.getparent().rPr
        style = etree.tostring(props, method="c14n", exclusive=True) if props is not None and len(props) else b""
        pieces.append(_StyledPart(node, pos, pos + len(node.text), style))
        pos += len(node.text)
    if len({part.style for part in pieces}) == 1:
        return change
    paragraph = par.text
    original = paragraph[len(span.before):len(paragraph)-len(span.after)]
    if not pieces or len(original) != pieces[-1].start + span.stop:
        return None
    # Совпавшие края не трогаем. У повтора при вставке или удалении граница
    # могла попасть в разные фрагменты. Такое место оставляем специалисту.
    limit = min(len(original), len(body))
    left = right = 0
    while left < limit and original[left] == body[left]:
        left += 1
    while right < limit and original[-1-right] == body[-1-right]:
        right += 1
    if left + right > limit:
        return None
    # Для подсветки и примечания сохраняем целые изменённые слова.
    while left and original[left-1].isalnum() and (
            original[left:left+1].isalnum() or body[left:left+1].isalnum()):
        left -= 1
    while right and original[-right].isalnum() and (
            original[-right-1:-right].isalnum() or body[-right-1:-right].isalnum()):
        right -= 1
    stop = len(original) - right
    middle = body[left:len(body)-right]
    if left >= stop or not middle.strip():
        return None
    touched = [part for part in pieces if part.start < stop and part.stop > left]
    if len({part.style for part in touched}) != 1:
        return None
    first, last = touched[0], touched[-1]
    local = _TextSpan(first.node, left - first.start, last.node, stop - last.start,
                      span.before + original[:left], original[stop:] + span.after)
    return local, middle, result


def _splice_text(par, span: _TextSpan, text: str):
    """Заменить только выбранные w:t. Краевые части сохраняют стиль и порядок
    всех соседних узлов, в том числе внутри одного и того же w:r."""
    from copy import deepcopy
    from docx.oxml.ns import qn
    first = span.first.getparent()
    last = span.last.getparent()
    p = par._p

    def edge(node, offset, left):
        run = node.getparent()
        fragment = deepcopy(run)
        cut = fragment[run.index(node)]
        for extra in list(cut.itersiblings(preceding=not left)):
            if extra.tag != qn("w:rPr"):
                fragment.remove(extra)
        cut.text = node.text[:offset] if left else node.text[offset:]
        if not cut.text:
            fragment.remove(cut)
        elif cut.text != cut.text.strip():
            cut.set(qn("xml:space"), "preserve")
        return fragment if any(c.tag != qn("w:rPr") for c in fragment) else None

    left = edge(span.first, span.start, True)
    right = edge(span.last, span.stop, False)
    removed = p[p.index(first):p.index(last)+1]
    base = par.add_run(text)
    first.addprevious(base._r)
    if left is not None:
        base._r.addprevious(left)
    if right is not None:
        base._r.addnext(right)
    for run in removed:
        p.remove(run)
    return base


def _unsafe_replace(ix: "_Index", i: int, k: int, was: str) -> str:
    """Причина, по которой замену окна [i, i+k) делать нельзя («» — можно)."""
    # v0.62 (аудит, C-01): окно захватывает абзацы разных ячеек таблицы Word (или ячейку и текст вне таблицы)
    _cells = {ix.cell[j] for j in range(i, i + k) if ix.norm[j]} if getattr(ix, "cell", None) else set()
    if len(_cells) > 1:
        return (("«было» — фрагмент таблицы: захватывает текст вне таблицы и ячейку таблицы" if "" in _cells else
                 f"«было» — фрагмент таблицы: захватывает несколько ячеек ({len(_cells)})")
                + " — замена склеила бы ячейки (весь текст встал бы в первую, остальные опустели бы): внести в таблицу "
                  "вручную")
    # v0.62 (аудит, C-03): «было» стоит в томе дословно и занимает больше строк, чем окно поиска (11): найденное окно —
    # лишь его часть, замена оставила бы в томе остаток старого текста рядом с новым
    _lw = _whole_was_reason(ix, was, long_only=True)
    if _lw:
        return _lw
    # проверка R_C, п. 2: «было» НЕ дословно, но длиннее найденного окна, и соседняя строка тома продолжает цитату — окно
    # 11 строк набирало сходство ≥ 0,80, заменялась часть, остаток старого текста оставался в томе рядом с новым
    _tail = _was_runs_past_window(ix, i, k, was)
    if _tail:
        return _tail
    lines = [decode_garbled(ix.text[j]).strip() for j in range(i, i + k)]
    nonempty = [l for l in lines if l]
    short = [l for l in nonempty if len(l) < 28]
    numeric = [l for l in nonempty if re.fullmatch(r"[\d\s.,%+\-–/()*]+", l)]
    if len(nonempty) >= 4 and (len(short) / len(nonempty) >= 0.5 or len(numeric) >= 2):
        return "«было» — фрагмент таблицы (ячейки по строкам): замена разрушила бы таблицу"
    if "|" in was and was.count("|") >= 4:
        return "«было» — строки таблицы: заменить в таблице вручную"
    wn, win = len(_norm(was)), len("".join(ix.norm[i:i + k]))
    first, last = len(ix.norm[i]), len(ix.norm[i + k - 1])
    # окно может быть длиннее «было» только на «до» в первой строке и «после» в последней
    if win - wn > first + last + 20:
        return "найденное окно заметно больше «было» — стёрся бы соседний текст"
    return _shape_reason(ix, i, k, was)


def _strip_heading(shall: str, heading: str) -> str:
    """Заголовок пункта сохранён строкой — не повторяем его в начале «стало»."""
    m = re.match(r"^\s*(\d+(?:\.\d+)+)\.?\s*", heading or "")
    if not m:
        return shall
    m2 = re.match(r"^\s*" + re.escape(m.group(1)) + r"\.?\s*", shall)
    if not m2:
        return shall
    rest = shall[m2.end():]
    title = heading[m.end():].strip()
    nt = _norm(title)
    if nt and _norm(rest).startswith(nt[: max(10, int(len(nt) * 0.8))]):
        rest = rest[len(title):].lstrip(" .:–—-\n")
    return rest.strip() or shall


def _span_context(lines: list[str], was: str) -> tuple[str, str]:
    """Что в окне строк стоит ДО и ПОСЛЕ цитаты «было» (сохраняется при замене).
    Совпадение ищется difflib'ом по тексту без изменения длины (регистр, ё→е),
    чтобы индексы совпадали с оригиналом; при слабом покрытии (< 60 %) —
    контекст не выделяется (как раньше: заменяется всё окно)."""
    import difflib
    if not lines or not was:
        return "", ""
    wt = "\n".join(decode_garbled(l) for l in lines)
    a = wt.lower().replace("ё", "е")
    b = decode_garbled(was).lower().replace("ё", "е").strip()
    if len(b) < 8:
        return "", ""
    bounds = _quote_bounds(a, b)
    if isinstance(bounds, tuple) and not b.endswith(("-", "‐", "‑")):
        start, stop = bounds
        # Не прихватываем окончание соседнего предложения после «где:».
        # Одиночный знак в месте стыка раньше обрабатывался отдельно.
        return wt[:start].strip(), wt[stop:].lstrip(".,;: ").strip()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    blocks = [bl for bl in sm.get_matching_blocks() if bl.size >= 4]
    if not blocks:
        return "", ""
    cov = sum(bl.size for bl in blocks) / max(1, len(b))
    if cov < 0.6:
        return "", ""
    s0 = blocks[0].a
    s1 = blocks[-1].a + blocks[-1].size
    # НЕ РВЁМ СЛОВО: границы совпадения — по границам слов; перенос «коэффици-» +
    # «ент» на следующей строке — одно слово (тестировщик №4: обрывки «ент 1,19.»)
    while 0 < s0 < len(wt) and wt[s0 - 1].isalnum() and wt[s0].isalnum():
        s0 -= 1
    if 0 < s1 < len(wt) - 1 and wt[s1 - 1] in "-‐‑" and wt[s1] == "\n" and wt[s1 + 1].isalpha():
        s1 += 1
    while 0 < s1 < len(wt) and (wt[s1 - 1].isalnum() or wt[s1 - 1] == "\n") and wt[s1].isalnum():
        s1 += 1
    # короткий хвост ТОГО ЖЕ предложения (до 25 знаков) уходит вместе с «было»
    if s1 > 0 and wt[s1 - 1] not in ".!?:" and not b.endswith(":"):
        mt = re.match(r"[^.!?]{0,25}[.!?]", wt[s1:])
        if mt:
            s1 += mt.end()
    first_len = len(lines[0])
    last_start = len(wt) - len(lines[-1])
    pre = wt[:s0].strip() if s0 <= first_len else ""
    post = wt[s1:].strip() if s1 >= last_start else ""
    # знак препинания на стыке принадлежит заменяемой фразе — не дублируем
    post = post.lstrip(".,;:) ").strip()
    pre = pre.rstrip("(").strip()
    # обрывки короче 3 знаков (знаки препинания) — не тащим; номер в списке
    # («1.», «2)», «–») — сохраняем
    pre = pre if len(pre) >= 3 or re.fullmatch(r"\d{1,2}[.)]|[-–•]|\w[.:)]", pre) else ""
    post = post if len(post) >= 3 else ""
    return pre, post


def _blank_par_text(par) -> int:
    """Стереть ТЕКСТ абзаца (все w:t, в т.ч. внутри w:hyperlink / w:ins /
    w:smartTag / строчных sdt), НЕ трогая рисунки, разрывы, поля и текст
    ВЛОЖЕННЫХ текстовых рамок (w:txbxContent — это другие абзацы тома).
    Возвращает число очищенных w:t."""
    from docx.oxml.ns import qn
    el = par._p
    n = 0
    for t in el.iter(qn("w:t")):
        anc = t.getparent()
        nested = False
        while anc is not None and anc is not el:
            if anc.tag == qn("w:txbxContent"):
                nested = True
                break
            anc = anc.getparent()
        if nested:
            continue
        if t.text:
            t.text = ""
            n += 1
    return n


def _std_run(run):
    """Стандартный шрифт для ВСТАВЛЯЕМОГО текста: в томах-конверсиях шрифт
    кастомный (глифы по смещённым кодам) — обычная кириллица в нём показалась
    бы кракозябрами."""
    from docx.oxml.ns import qn
    from docx.shared import Pt
    run.font.name = "Times New Roman"
    rpr = run._r.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, rf)
    for k in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        rf.set(qn(k), "Times New Roman")
    run.font.size = Pt(12)


def _src_format(par) -> tuple:
    """Т9: свойства текста (w:rPr) первого непустого фрагмента абзаца тома и сам этот текст (не из вложенной рамки) —
    по ним новый текст правки получает формат окна. Нет текста — (None, «»)."""
    from docx.oxml.ns import qn
    if par is None:
        return None, ""
    el = par._p
    for r in el.iter(qn("w:r")):
        anc = r.getparent()
        nested = False
        while anc is not None and anc is not el:
            if anc.tag == qn("w:txbxContent"):
                nested = True
                break
            anc = anc.getparent()
        if nested:
            continue
        t = "".join(x.text or "" for x in r.iter(qn("w:t")))
        if t.strip():
            return r.find(qn("w:rPr")), t
    return None, ""


def _like_source(run, src_rpr, src_text: str, garbled_volume: bool) -> None:
    """Т9: формат нового текста = формат текста окна (копия w:rPr без подсветки и скрытия); нет своего формата у
    окна — без явного (наследует стиль абзаца, как соседние абзацы). Том-конверсия с испорченной кодировкой (шрифт с
    глифами по смещённым кодам: обычная кириллица в нём — кракозябры) — шрифт Times New Roman, размер окна."""
    import copy
    from docx.oxml.ns import qn
    r = run._r
    old = r.find(qn("w:rPr"))
    if old is not None:
        r.remove(old)
    if src_rpr is not None:
        new = copy.deepcopy(src_rpr)
        for tag in ("w:highlight", "w:vanish", "w:specVanish", "w:webHidden", "w:rPrChange"):
            for x in new.findall(qn(tag)):
                new.remove(x)
        r.insert(0, new)
    if garbled_volume or (src_text and decode_garbled(src_text) != src_text):
        rf = r.get_or_add_rPr().get_or_add_rFonts()
        for k in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
            if rf.get(qn(k)) is not None:
                del rf.attrib[qn(k)]
        for k in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rf.set(qn(k), "Times New Roman")


def _unnumbered(el) -> None:
    """Только новый w:p. Отменить и косвенный номер стиля, даже у Normal."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    props = el.get_or_add_pPr()
    props.get_or_add_numPr().get_or_add_numId().val = 0
    # Уровень основного текста даже в шаблоне со специальным стилем по умолчанию.
    level = OxmlElement("w:outlineLvl")
    level.set(qn("w:val"), "9")
    props.insert_element_before(level, "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")


def _plain_insert(el) -> bool:
    """Не полагаться на снимок абзаца, сделанный уже после вставки."""
    from docx.oxml.ns import qn
    if el is None or el.tag != qn("w:p"):
        return False
    ids = el.findall("/".join(qn(t) for t in ("w:pPr", "w:numPr", "w:numId")))
    levels = el.findall(qn("w:pPr") + "/" + qn("w:outlineLvl"))
    return (len(ids) == 1 and ids[0].get(qn("w:val")) == "0"
            and len(levels) == 1 and levels[0].get(qn("w:val")) == "9")


def _insert_sample(ix, pos):
    """Формат заимствуем только у соседнего абзаца того же контейнера."""
    j = pos + 1
    if j >= len(ix.pars) or j in ix.holders:
        return None
    par = ix.pars[j]
    if ix.pars[pos]._p.getnext() is not par._p:
        return None
    from docx.oxml.ns import qn
    if par._p.xpath("./w:pPr/w:framePr|./w:pPr/w:outlineLvl|./w:pPr/w:numPr"):
        return None
    # Встроенный или пользовательский заголовок, рамка и список не годятся как образец.
    seen = set()
    style = par.style
    while style is not None:
        if style.style_id in seen:
            return None
        seen.add(style.style_id)
        props = style.element.find(qn("w:pPr"))
        if props is not None and (props.find(qn("w:numPr")) is not None
                                  or props.find(qn("w:framePr")) is not None
                                  or props.find(qn("w:outlineLvl")) is not None):
            return None
        style = style.base_style
    return par


def _like_par_style(new_par, src_par) -> None:
    """Не переносить свойства раздела и нумерацию с исходного абзаца."""
    if src_par is not None and src_par._p.style:
        new_par._p.style = src_par._p.style
    _unnumbered(new_par._p)


def _aux_table(aux, par, rows: list[list[str]]) -> None:
    """Таблица Word в служебном документе сразу после абзаца par (ручной раздел)."""
    if not rows:
        return
    from docx.shared import Pt
    ncols = max(len(r) for r in rows)
    tbl = aux.add_table(rows=len(rows), cols=ncols)
    try:
        tbl.style = "Table Grid"
    except Exception:  # noqa: BLE001 — нет стиля: таблица без линий, но таблица
        pass
    for i, row in enumerate(rows):
        for j in range(ncols):
            cell = tbl.cell(i, j)
            cell.text = row[j] if j < len(row) else ""
            for p_ in cell.paragraphs:
                p_.paragraph_format.space_before = Pt(2)
                p_.paragraph_format.space_after = Pt(2)
                p_.paragraph_format.keep_with_next = i == 0 and len(rows) > 1
                for r_ in p_.runs:
                    _std_run(r_)
                    r_.font.size = Pt(9)
                    r_.bold = (i == 0)
    # Это таблица верхнего уровня. Пустой абзац после неё мог уйти на отдельную страницу.
    par._p.addnext(tbl._tbl)


def _docx_text(text: str) -> str:
    """Сравниваем видимый текст, сохраняя знаки, регистр и разделители чисел."""
    return " ".join((text or "").split())


def _paragraph_signature(el) -> str:
    """В частности, видимый текст не покажет перенос w:br, потерю поля или пустую закладку."""
    from lxml import etree
    return hashlib.sha256(etree.tostring(el, method="c14n", exclusive=True)).hexdigest()


def _replacement_text(ix, pos, count, heading, was, body):
    """До записи всех вхождений определяем текст абзаца целиком, со старым окружением."""
    if heading:
        body = _strip_heading(body, heading)
    span = _literal_span(ix.pars[pos], was) if count == 1 else None
    if span:
        if body[-1:] in (".", ",", ";", ":") and body[-1:] == span.after[:1]:
            body = body[:-1]
        result = span.before + body + span.after
    else:
        lines = [ix.text[j] for j in range(pos, pos + count)]
        pre, post = _span_context(lines, was)
        result = (pre + " " if pre else "") + body + (" " + post if post else "")
    return span, body, result


def _edit_body(entry):
    text = entry["shall"]
    if not entry["is_table"]:
        return text
    return " ".join(line for line in text.splitlines() if line.strip() and line.count("|") < 2)


def _check_word_site(entry, ix):
    """Проверяем само место, включая контекст в изменяемом абзаце и повторы."""
    from .word_preview import preview, READ_ONLY
    for pos, count in _plan_windows(entry):
        if (preview(entry.get("shall") or "") is not None
                or any(preview(t) is not None for t in ix.text[pos:pos + count])):
            entry.update(mode="manual", idx=-1, k=0, extra=[], place_accepted=False,
                         force_failed=bool(entry.get("force") or entry.get("forced")), forced=False,
                         hint=READ_ONLY, address_problem=READ_ONLY, candidate_blocked=READ_ONLY)
            entry.pop("candidate", None)
            return
    _check_table_room(entry, ix)


def _check_table_room(entry, ix):
    if not entry.get("is_table") or entry["mode"] not in ("replace", "insert"):
        return
    from .word_table_width import room, MIN_COLUMN
    count = max(map(len, _md_table_rows(entry["shall"])), default=0)
    if not count:
        return
    for pos, _ in _plan_windows(entry):
        space = room(ix.pars[pos]._p)
        if space is not None and space < count * MIN_COLUMN:
            hint = ("Не удалось подтвердить ширину ячейки Word" if not space
                    else f"В ячейке недостаточно места для таблицы из {count} граф")
            entry.update(mode="manual", forced=False, force_failed=bool(entry.get("force")),
                         hint=hint + ". Проверьте место и расположите таблицу отдельно.",
                         extra=[], idx=-1, k=0)
            break


def _doubled_unit(text):
    """Например, при замене числа на число с единицей перед оставшимся «мг/л»."""
    return re.search(r"\d\s*(?:мг|кг|т|г|м[³²32]|л)(?:\s*/\s*\w+)?\s+"
                     r"(?:мг|кг|т|г|м[³²32]|л)\b", text, re.I)


def _quantity_problem(ix, i, count, was, heading=""):
    """Сверяем цитату с фактически выбранным местом, включая границы и единицы."""
    from ..quote_values import difference
    if not was:
        return ""
    lines = ix.text[i:i+count]
    source = decode_garbled("\n".join(lines))
    if not re.search(r"[\d±∓+]", source) and not re.search(r"[\d±∓+]", was):
        return ""
    quoted = decode_garbled(was)
    if heading and quoted.startswith(heading):
        quoted = quoted[len(heading):].lstrip()
    # При переносе из PDF поле могло захватить отдельный номер листа.
    # Номер должен действительно стоять рядом, за пределами замены.
    page = re.match(r"^\s*(\d{1,4})[ \t]*\r?\n\s*(?=[А-ЯЁA-Z])", quoted)
    if page and i > 0 and ix.text[i-1].strip() == page[1] and _page_num_line(ix.text[i-1]):
        quoted = quoted[page.end():]
    span = _quote_bounds(source, quoted)
    if isinstance(span, tuple):
        return difference(quoted, source, *span)
    core = _occ_core(ix, i, count, quoted)
    offset = source.find(core)
    if core and offset >= 0:
        return difference(quoted, source, offset, offset+len(core))
    return difference(quoted, source)


def _prepare_replacement(ix, entry):
    """Один и тот же контроль всех мест в предварительном плане и перед записью."""
    from .calculation_guard import window_loss
    from .word_numbering import MESSAGE, new_marker, numbered
    was = entry.get("was") or ""
    body = _edit_body(entry)
    prepared = []
    windows = [entry, *(entry.get("extra") or [])]
    # Одинаковая фраза в тексте и таблице или в разных ячейках может
    # относиться к разным этапам. Не утверждаем весь набор одной галочкой.
    cells = {ix.cell[w["idx"]] for w in windows}
    explicit = False
    if len(cells) > 1 and "" not in cells:
        from .word_tables import IncompleteRange, numbers
        address = entry.get("location") or ""
        token = str(entry.get("vol") or "")
        local = loc_for_volume(address, token) if token else address
        try:
            required = numbers(local)
            if len(required) == len(cells):
                explicit = not ix.word_tables.check([w["idx"] for w in windows], local,
                                                    entry.get("remark") or "", token)
        except IncompleteRange:
            pass
    if len(cells) > 1 and not explicit:
        why = ("Текст повторяется в разных ячейках или в таблице и основном тексте. "
               "Сверьте строки и укажите место правки вручную.")
        entry.update(mode="manual", idx=-1, k=0, extra=[], forced=False, place_accepted=False,
                     force_failed=bool(entry.get("force") or entry.get("forced")), hint=why,
                     address_problem=why, candidate_blocked=why)
        entry.pop("candidate", None)
        return []
    for window in windows:
        idx, count = window["idx"], window["k"]
        conflict = _quantity_problem(ix, idx, count, was, window.get("kept_heading") or "")
        if conflict:
            if (count == 1 and not entry.get("extra") and not entry.get("is_table")
                    and ix.text[idx].strip() == body.strip()):
                entry.update(mode="skip", idx=-1, k=0, hint="Текст «Стало» уже на месте. Замена не нужна.")
                return []
            entry.update(mode="manual", forced=False, place_accepted=False,
                         force_failed=bool(entry.get("force") or entry.get("forced")),
                         hint=conflict, extra=[], idx=-1, k=0, address_problem=conflict,
                         score=0.0, via="", candidate_blocked=conflict)
            entry.pop("candidate", None)
            return []
        reason = _shape_reason(ix, idx, count, was)
        if not reason:
            change = _replacement_text(ix, idx, count, window.get("kept_heading") or "", was, body)
            change = _styled_change(ix.pars[idx], change)
            if change is None:
                reason = ("изменение пересекает участки с разным оформлением или граница неоднозначна"
                          " — уточните цитату или внесите правку вручную в Word")
        if not reason:
            # Сверяем то, что будет удалено, а не только цитату в ответе.
            # Штампы в keep_lines не стираются. Окружение уже возвращено в change[2].
            keep = window.get("keep_lines") or []
            before = "\n".join(ix.text[i] for i in range(idx, idx + count) if i == idx or i not in keep)
            problem = window_loss(before, change[2], "\n".join(ix.text[max(0, idx-2):idx]),
                                  "\n".join(ix.text[idx+count:idx+count+2]), entry.get("_calculation_sources"))
            if problem:
                reason = "До замены нужно " + problem + "."
            if _doubled_unit(change[2]) and not _doubled_unit(before):
                reason = "После замены единица измерения повторяется. Включите её целиком в «Было» и «Стало»."
            if new_marker(ix.pars[idx].text, change[2]) and numbered(ix.pars[idx]):
                reason = MESSAGE
        if reason:
            entry.update(mode="manual", forced=False, force_failed=bool(entry.get("force")),
                         hint=reason, extra=[], idx=-1, k=0)
            return []
        prepared.append((idx, count, window.get("keep_lines") or [], change))
    return prepared


def _manual_paragraph(aux, *, before=0, follow=False, new_page=False):
    """Верстать служебные записи без изменения стилей исходного тома."""
    p = aux.add_paragraph()
    fmt = p.paragraph_format
    fmt.space_before, fmt.space_after = Pt(before), Pt(3)
    fmt.line_spacing = 1.05
    fmt.keep_with_next = follow
    fmt.keep_together = False  # длинная цитата может занимать несколько страниц
    fmt.widow_control = True
    if new_page:
        fmt.page_break_before = True
    return p


def _manual_run(p, text, *, label=False, line=False):
    if line:
        p.add_run().add_break()
    r = p.add_run(text.replace("\r\n", "\n"))
    _std_run(r)
    if label:
        r.bold = True
        r.font.color.rgb = RGBColor(0x18, 0x3D, 0x57)
    return r


def _manual_record(aux, e):
    """Один абзац на номер, как в прежних файлах. Поля начинаются с новой строки."""
    from docx.enum.text import WD_COLOR_INDEX

    p = _manual_paragraph(aux, before=6)
    _manual_run(p, f"№{e['number']}. Куда: ", label=True)
    _manual_run(p, where_for_volume(e) or NO_PLACE_TEXT)

    # Указание страницы PDF и листа в штампе относится именно к этому тому.
    pdf = e.get("pdf_note") or ""
    if e.get("pdf_page"):
        page = f"стр. {e['pdf_page']}{e.get('pdf_sheet') or ''}"
        pdf = f"{page} — {pdf}" if pdf else page
    if pdf:
        _manual_run(p, "PDF: ", label=True, line=True)
        _manual_run(p, pdf)
    hint = dedup_reasons(e.get("hint") or "")
    if hint:
        _manual_run(p, "Причина: ", label=True, line=True)
        _manual_run(p, hint)
    if e.get("related_note"):
        _manual_run(p, f"⚠ {e['related_note']}", label=True, line=True)
    if e.get("instr_removed"):
        # Указания из «Стало» не должны оборваться на 200-м знаке.
        _manual_run(p, "УКАЗАНИЕ ИСПОЛНИТЕЛЮ: ", label=True, line=True)
        _manual_run(p, "\n".join(dict.fromkeys(str(x) for x in e["instr_removed"])))
    if e.get("was"):
        _manual_run(p, "БЫЛО: ", label=True, line=True)
        _manual_run(p, e["was"])

    # У добавлений нет «Было». Подпись «Стало» обязательна и для них.
    _manual_run(p, "СТАЛО: ", label=True, line=True)
    shall = filled_mark(_marked(e["shall"], e), e.get("filled"))
    if re.search(r"^\s*(?:edit_shall|edit_was|attachments)\s*$|см\.\s*поле\s+edit_", shall or "", re.I):
        shall = "(текст правки ИИ не составил — написать вручную по замечанию)"
    rows = _md_table_rows(shall) if e.get("is_table") else []
    if rows:
        shall = "\n".join(s for s in shall.splitlines() if s.strip() and s.count("|") < 2) or "(таблица ниже)"
    _manual_run(p, shall).font.highlight_color = WD_COLOR_INDEX.YELLOW
    if e.get("calc_task"):
        _manual_run(p, "ЗАДАНИЕ РАСЧЁТЧИКУ: ", label=True, line=True)
        _manual_run(p, _marked(calc_display(e["calc_task"]), e))
    if rows:
        p.paragraph_format.keep_with_next = True
        _aux_table(aux, p, rows)


def _apply_plan(doc, plan: list[dict], ix: "_Index", aux_doc=None) -> dict:
    """aux_doc — отдельный документ для служебных разделов (ручные правки, место под
    приложения): узел 2 (Opus) — в тело тома они не дописываются."""
    from docx.enum.text import WD_COLOR_INDEX
    from docx.shared import Pt
    aux = aux_doc if aux_doc is not None else doc
    stats = {"replace": 0, "insert": 0, "manual": 0, "skip": 0}
    manual: list[dict] = []
    # Учёт по исходному тексту и плану, а не по тому, что фактически записал Word.
    remaining = Counter(_docx_text(t) for t in ix.text)
    targets = []

    def _yellow(run):
        run.font.highlight_color = WD_COLOR_INDEX.YELLOW

    def _mark(par, num, run=None, was_txt: str = ""):
        """Т8, A15: метка правки — ПРИМЕЧАНИЕ Word «изм. по замечанию №N» (автор STR.RAG) на вставленном тексте
        (он же подсвечен жёлтым), а не видимая «[изм. по замечанию №N]» в теле тома (Т8: служебный текст в теле).
        Не удалось добавить примечание — прежняя видимая метка (финал-проверка понимает обе).
        Т9: вторым абзацем примечания — «было: …» (прежний текст места, до 300 знаков): эксперт видит в Word, что
        заменено, не открывая перечень; первая строка примечания прежняя — по ней финал-проверка находит правку."""
        if run is not None and hasattr(doc, "add_comment"):
            try:
                c = doc.add_comment(run, text=f"{_MARK_TEXT} №{num}", author="STR.RAG", initials="SR")
                if was_txt:
                    try:
                        c.add_paragraph("было: " + was_txt[:300] + ("…" if len(was_txt) > 300 else ""))
                    except Exception:  # noqa: BLE001 — без «было» примечание всё равно на месте
                        pass
                return
            except Exception:  # noqa: BLE001
                pass
        r = par.add_run(f" [{_MARK_TEXT} №{num}]")
        _std_run(r)
        r.italic = True
        r.font.size = Pt(8)
        _yellow(r)

    def _set_par(par, text, fmt_par=None, span=None):
        """Заменить ТЕКСТ абзаца на «стало», сохранив нетекстовое содержимое:
        рисунки, разрывы, поля, вложенные рамки остаются (ревью: Run.text=''
        удалял w:drawing/w:pict/w:fldChar); стирается и текст внутри
        гиперссылок/w:ins/w:smartTag (ревью: оставался хвост «старое+новое»).
        Т9: формат нового текста — как у текста этого абзаца (или fmt_par — абзаца-соседа у вставки): стиль, шрифт,
        размер окна, а не жёсткий Times New Roman 12 (приёмка: соседние абзацы без явного шрифта, вставка — TNR 12)."""
        if span is not None:
            src_rpr, src_text = span.first.getparent().rPr, span.first.text
            base = _splice_text(par, span, text)
        else:
            src_rpr, src_text = _src_format(fmt_par if fmt_par is not None else par)
            _blank_par_text(par)
            base = par.add_run(text)
            r_el = base._r
            par._p.remove(r_el)
            ppr = par._p.pPr
            if ppr is not None:
                ppr.addnext(r_el)
            else:
                par._p.insert(0, r_el)
        _like_source(base, src_rpr, src_text, ix.garbled > 0.03)
        _yellow(base)
        return base

    def _table_after(par, rows):
        if not rows:
            return
        from .word_table_width import fit, room
        ncols = max(len(r) for r in rows)
        tbl = doc.add_table(rows=len(rows), cols=ncols)
        try:
            tbl.style = "Table Grid"
        except KeyError:
            # в томах-конверсиях из PDF стандартных стилей нет — рисуем
            # границы вручную (w:tblBorders), иначе таблица без линий
            from docx.oxml.ns import qn as _qn
            from docx.oxml import OxmlElement
            tpr = tbl._tbl.tblPr
            borders = OxmlElement("w:tblBorders")
            for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
                b = OxmlElement(f"w:{side}")
                b.set(_qn("w:val"), "single")
                b.set(_qn("w:sz"), "4")
                b.set(_qn("w:color"), "000000")
                borders.append(b)
            tpr.append(borders)
        for i, row in enumerate(rows):
            for j in range(ncols):
                cell = tbl.cell(i, j)
                cell.text = row[j] if j < len(row) else ""
                for p in cell.paragraphs:
                    _unnumbered(p._p)
                    for r in p.runs:
                        _std_run(r)
                        r.font.size = Pt(9)
                        r.bold = (i == 0)
                        _yellow(r)
        par._p.addnext(tbl._tbl)
        fit(tbl, room(par._p))
        # ОБЯЗАТЕЛЬНО абзац ПОСЛЕ таблицы: если таблица оказывается последним
        # элементом ячейки (w:tc), Word считает файл повреждённым и не
        # открывает его (реальный случай: том 6.1, «Таблица 10.2» в ячейке —
        # «откорректированный файл не открыть, пишет ошибка»); в теле документа
        # абзац ещё и не даёт двум таблицам подряд слипнуться в одну
        from docx.oxml.ns import qn as _qn2
        spacer = par._p.makeelement(_qn2("w:p"), {})
        _unnumbered(spacer)
        tbl._tbl.addnext(spacer)

    for e in plan:
        _check_word_site(e, ix)
        mode = e["mode"]
        e.pop("_docx_checks", None)
        if mode == "skip":
            stats["skip"] += 1
            continue
        if mode == "replace":
            windows = _prepare_replacement(ix, e)
            if e["mode"] == "skip":
                stats["skip"] += 1
                continue
        if e["mode"] == "manual":
            manual.append(e)
            stats["manual"] += 1
            continue
        shall, num = e["shall"], e["number"]
        if mode != "replace":
            windows = [(e["idx"], 1, [], None)]
        for w_idx, w_k, w_keep, change in windows:
            par = ix.pars[w_idx]
            removed = []
            if mode == "replace":
                # ТОЧНАЯ ЗАМЕНА (тестировщик №3, 16.09: замена стирала соседний текст —
                # заголовки, шапки таблиц, полустроки): меняем только сам фрагмент
                # «было», текст до и после него в окне сохраняется
                span, body, body_new = change
                removed = [_docx_text(ix.text[j]) for j in range(w_idx, w_idx + w_k)
                           if j not in w_keep and ix.text[j].strip()]
                remaining.subtract(removed)
                changed = _set_par(par, body if span else body_new, span=span)
                body = body_new
                # Т9: «было» для примечания — текст самого этого места тома (у второго места — его собственный)
                was_here = re.sub(r"(\w)[-‐‑]\s*\n\s*(\w)", r"\1\2", _occ_core(ix, w_idx, w_k, e.get("was") or ""))
                _mark(par, num, changed, re.sub(r"\s+", " ", was_here).strip())
                # остальные строки окна — стираем ТОЛЬКО текст (рисунки/рамки/поля
                # остаются; текст перенесён в первую строку); штамп и номер листа не трогаем, а опустевший
                # обычный абзац тела удаляем (Т8, A10: пустые абзацы на месте перенесённых строк)
                for j in range(w_idx + 1, w_idx + w_k):
                    if j in w_keep:
                        continue
                    # v0.62 (аудит, C-01), страховка: текст стёрт в ДРУГОЙ ячейке таблицы, чем та, куда встала правка,
                    # — ячейки склеены; финал-проверка (verify_corrected) скажет об этом вместо «✓ заменено»
                    _cl = getattr(ix, "cell", None)
                    if _cl and ix.norm[j] and _cl[j] != _cl[w_idx]:
                        e.setdefault("cells_glued", []).append(decode_garbled(ix.text[j]).strip()[:80])
                    _blank_par_text(ix.pars[j])
                    _drop_if_empty(ix.pars[j])
            else:  # insert после заголовка
                body = _edit_body(e)
                nxt_par = _insert_sample(ix, w_idx)
                np = _insert_paragraph_after(par, [])
                _like_par_style(np, nxt_par)
                _mark(np, num, _set_par(np, body, nxt_par), "— (новый текст вставлен, прежний текст не менялся)")
                par = np
            remaining[_docx_text(body)] += 1
            rows = _md_table_rows(shall) if e["is_table"] else []
            in_box = False
            target = par._p
            if e["is_table"]:
                from docx.oxml.ns import qn as _qn
                in_box = any(anc.tag == _qn("w:txbxContent") for anc in par._p.iterancestors())
                if in_box:
                    # внутри текстовой рамки настоящую таблицу Word может не открыть —
                    # кладём строки текстом «ячейка | ячейка»
                    for row in rows:
                        np2 = _insert_paragraph_after(par, [])
                        _unnumbered(np2._p)
                        _set_par(np2, " | ".join(row))
                        remaining[_docx_text(" | ".join(row))] += 1
                        par = np2
                else:
                    _table_after(par, rows)
                    remaining.update(_docx_text(v) for row in rows for v in row)
            targets.append((e, target, _docx_text(body), rows, in_box, removed))
        stats[mode] += 1
        if e.get("forced"):
            stats["forced"] = stats.get("forced", 0) + 1      # v0.59, п.2: из них по решению эксперта

    # В томе отделяем служебные разделы от основного текста. В отдельном
    # файле шапка, первая правка и места для приложений идут подряд.
    in_volume = aux is doc
    if manual:
        h = _manual_paragraph(aux, before=6, follow=True, new_page=in_volume)
        _manual_run(h, "ПРАВКИ ПО ЗАМЕЧАНИЯМ, ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ", label=True)
        if in_volume:
            _manual_run(h, "После переноса правок удалите этот раздел.", line=True)
        for e in manual:
            _manual_record(aux, e)

    # ТЗ 08.09: под каждый недостающий документ — выделенное место.
    # выдуманные организации и реквизиты в названиях документов — заглушкой (приёмка Т7: в 7 заготовках
    # приложений «ЭкологТранс», «ЭкоТех», «ЭкоЛаб», «№ П-2024-09»)
    # Т8, Б-Т8-5: что заглушкой не заменить (нормативы, коды методик), — с пометкой «[⚠ нет в источниках]»
    reserved = [(e["number"], _marked(_defuse_requisites(att, e.get("att_ents") or [])[0] if e.get("att_ents") else att,
                                      e, numbers=False))
                for e in plan if e["mode"] != "skip" and not e.get("suspect")
                for att in (e.get("attachments") or []) if not _NORMATIVE_ATT_RX.search(att)]
    stats["reserved"] = len(reserved)
    if reserved:
        # один раздел-перечень с выделенным пустым местом под КАЖДЫЙ документ
        # (15.09: по 70 документов на том — отдельный лист под каждый раздувал
        # том на 70 страниц; юзеру нужно «пустое место, выделенное»)
        h = _manual_paragraph(aux, before=9, follow=True, new_page=in_volume)
        _manual_run(h, "ПРИЛОЖЕНИЯ (ЗАРЕЗЕРВИРОВАНО)", label=True)
        _manual_run(h, "Вложите документы после получения.", line=True)
        seen: dict[str, list[str]] = {}
        order: list[str] = []
        for num, att in reserved:
            key = att.strip().lower()
            if key not in seen:
                seen[key] = []
                order.append(att.strip())
            if str(num) not in seen[key]:
                seen[key].append(str(num))
        stats["reserved"] = len(order)
        for n, att in enumerate(order, start=1):
            p = _manual_paragraph(aux, before=6, follow=True)
            numbers = seen[att.strip().lower()]
            ref = "по замечанию" if len(numbers) == 1 else "по замечаниям"
            _manual_run(p, f"{n}. {att}", label=True)
            _manual_run(p, f" — {ref} № {', '.join(numbers)}")
            pe = _manual_paragraph(aux)
            _yellow(_manual_run(pe, "МЕСТО ДЛЯ ВСТАВКИ: " + "_" * 24))
    # Путь вычисляем после всех вставок и удалений. Он включает таблицу,
    # строку, конкретную ячейку, вложенную рамку и абзац внутри неё.
    for entry, target, body, rows, in_box, removed in targets:
        entry.setdefault("_docx_checks", []).append({
            "path": target.getroottree().getpath(target), "body": body, "rows": rows, "box": in_box,
            "shape": _paragraph_signature(target),
            "old_counts": {t: remaining[t] for t in removed},
        })
    return stats


_REPORT_NAME = "КОРР_финал-проверка"
_MARK_TEXT = "изм. по замечанию"          # текст примечания Word у внесённой правки (Т8, A15)


def _mark_positions(d, pars: list | None = None) -> dict[str, list[int]]:
    """Где в томе стоят правки: номер замечания → индексы абзацев (_all_paragraphs). По примечаниям Word
    «изм. по замечанию №N» (Т8, A15) и по видимой метке «[изм. по замечанию №N]» (тома прежних версий)."""
    from docx.oxml.ns import qn
    pars = pars if pars is not None else list(_all_paragraphs(d))
    out: dict[str, list[int]] = {}
    cid_num: dict[str, str] = {}
    try:
        for c in d.comments:
            m = re.match(r"\s*" + re.escape(_MARK_TEXT) + r"\s*№\s*(\S+)", c.text or "")
            if m:
                cid_num[str(c.comment_id)] = m.group(1)
    except Exception:  # noqa: BLE001 — в документе нет части примечаний
        cid_num = {}
    rx_vis = re.compile(r"\[" + re.escape(_MARK_TEXT) + r" №(\S+?)\]")
    for i, p in enumerate(pars):
        if cid_num:
            for el in p._p.iterchildren(qn("w:commentRangeStart")):
                n_ = cid_num.get(str(el.get(qn("w:id"))))
                if n_:
                    out.setdefault(n_, []).append(i)
        for m in rx_vis.finditer(p.text or ""):
            out.setdefault(m.group(1), []).append(i)
    return out


_REF_RX = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])(?:ГОСТ(?:\s*Р)?|СП|СНиП|СанПиН|РД|ОДМ|ВСН|МУ|ГН)\s*№?\s*\d[\d./\-–‑]*\d|"
    r"(?<![А-Яа-яЁёA-Za-z])(?:ISO|ИСО)(?:\s*/\s*(?:IEC|МЭК))?\s*\d{3,5}(?:[-:–]\d{2,4})*|"
    r"(?:ст\.|стать[яеию])\s*\d+(?:\.\d+)?|"
    r"№\s*[\w/\-–‑]*\d[\w/\-–‑]*(?:\s*от\s*\d{1,2}[.\s][\w.]+\s*\d{2,4})?|"
    r"(?<!\d)\d+[-‑–]ФЗ", re.I)           # с начала ряда цифр — на «1» × 30000 без квадратичного перебора


def _new_refs_pos(shall: str, basis: str) -> list[tuple[str, int]]:
    """Нормативы, статьи и реквизиты из «стало» (с позицией), которых нет в «было»/замечании/
    источниках: сверка по границам слов, короткий номер — с типом документа (_ref_confirmed)."""
    pools = (_tok_norm(basis),)
    out: list[tuple[str, int]] = []
    seen: set[str] = set()
    done: set = set()
    for m in _REF_RX.finditer(shall or ""):
        ref = m.group(0).strip()
        digits = re.sub(r"[^0-9]", "", ref)
        if (len(digits) < 2 and not _ACT_MENTION.search(ref)) or "_" in ref or ref in seen:
            continue
        # R_B (R-07): та же ссылка с тем же окружением (110 знаков до, 60 после — всё, на что смотрят проверки ниже) уже
        # разобрана — повтор ничего не добавляет (сбойный ответ ИИ: одна и та же ссылка тысячи раз)
        _w0 = max(0, m.start() - 110)
        _wk = (m.start() - _w0, m.end() - m.start(), (shall or "")[_w0: m.end() + 60])
        if _wk in done:
            continue
        done.add(_wk)
        head = re.split(r"\s+от\s+", ref)[0]              # «№ 1043 от 31.05.2023» → «№ 1043»
        conf = _registry_conflict(shall or "", m.start(), m.start() + len(head), head) \
            if head.lstrip().startswith(("№", "N")) else None
        if conf:
            # Т8, Б-Т8-5(б): номер справочный, а орган/тип/дата — чужие («утв. Минприроды России 17.08.2003 № 87»):
            # не «действующий норматив», а реквизиты без подтверждения — сверяются целиком с источниками
            if not _label_confirmed(conf[0], pools) and conf[0] not in seen:
                seen.add(conf[0])
                out.append(conf)
            continue
        _tm = list(_DOC_TYPE_RX.finditer((shall or "")[max(0, m.start() - 90): m.start()]))
        _req_doc = bool(_tm) and _tm[-1].group(1).lower() in _DOC_REQ_TYPES     # v0.62, B-08: «письмо № 273», «справка № 87»
        if not _req_doc and \
                _known_actual(head, ref, doc_type=_doc_type_of((shall or "")[max(0, m.start() - 90): m.start()] + " " + head)):
            continue                                        # действующий норматив из справочника (номер + дата) программы
        if _ref_confirmed(ref, shall or "", m.start(), pools, raws=(basis or "",)):
            continue
        seen.add(ref)
        out.append((ref, m.start()))
    return out


def _new_refs(shall: str, basis: str) -> list[str]:
    """Нормативы, статьи и реквизиты из «стало», которых нет в «было»/замечании/источниках."""
    return [r for r, _ in _new_refs_pos(shall, basis)]


def _doc_type_of(text: str) -> str:
    """Тип акта по ближайшему к номеру слову: «пп» / «распоряжение» / «приказ» / «фз» / «кодекс» / «»."""
    best, pos = "", -1
    for rx, name in ((r"постановлени|(?<![а-яё])пп(?![а-яё])", "пп"), (r"распоряжени|\d-р(?![а-яё])", "распоряжение"),
                     (r"приказ", "приказ"), (r"-фз(?![а-яё])|закон", "фз"), (r"кодекс", "кодекс")):
        for m in re.finditer(rx, (text or "").lower()):
            if m.start() > pos:
                best, pos = name, m.start()
    return best


def _known_actual(ref: str, full: str = "", doc_type: str = "") -> bool:
    """Номер — действующий норматив из справочника: тот же номер, ТОТ ЖЕ тип акта (если он назван) и та же
    дата (если названа). Перебор всех записей с этим номером (проверка справочника 06.11: под одним номером
    бывают разные акты — 52-ФЗ и 52-ФЗ, ПП № 87 и приказ № 87, ПП № 384 и 384-ФЗ; раньше бралась первая
    запись и при несовпадении даты сразу «нет»)."""
    try:
        from ..normatives.engine import _registry
        from ..pipeline.volumes import _norm_key as _nk_src  # noqa: F401 — модуль доступен (иначе except)
        _norm_key = _norm_key_cmp            # v0.58: «12.1.005‑88» = «12.1.005-88» (_cmp_chars)
        if re.match(r"\s*(?:ст\.|стать)", ref, re.I):
            return False                       # статья кодекса — не норматив из справочника
        k = _norm_key(ref)
        if not k:
            return False
        m_date = re.search(r"от\s*(\d{1,2})\.(\d{1,2})\.(\d{2,4})", full or ref)
        items = list(_registry().values())
        same_num = [it for it in items if _norm_key(str(it.get("id") or "")) == k]
        fam = _b_family(ref)                   # v0.62, B-08: «ГОСТ Р 17.4.3.02-85» — не «ГОСТ 17.4.3.02-85»
        if fam:
            same_num = [it for it in same_num if _b_family(str(it.get("id") or "")) in ("", fam)]
        for it in same_num:
            if str(it.get("status") or "") != "actual":
                continue
            have = _doc_type_of(str(it.get("id") or "") + " " + str(it.get("title") or "")[:40])
            if doc_type and have and have != doc_type:
                continue                       # тот же номер, другой акт
            # номер совпал — проверяем дату, если она названа в «стало»
            # (аудит Opus: «ПП № 881 „Методика расчёта дорожного движения“» проходило по номеру)
            d = str(it.get("date") or "")
            if m_date and d:
                dd, mm, yy = m_date.groups()
                yy = yy if len(yy) == 4 else "20" + yy
                if d != f"{int(dd):02d}.{int(mm):02d}.{yy}":
                    continue
            return True
        if same_num:
            return False                       # номер в справочнике есть, но тип/дата/статус не те
        # документ-замена, названный в справочнике («№ 2409-р» в replaced_by у ПП-913) и своей записи не имеющий
        for it in items:
            mrb = re.search(r"№\s*" + re.escape(k) + r"(?![\d])", str(it.get("replaced_by") or ""))
            # v0.62, B-08: только тот же вид акта («договор № 470/пр», «письмо № 182» — не приказ из «чем заменён»)
            if mrb and doc_type and _doc_type_of(str(it.get("replaced_by") or "")[:mrb.start()]) == doc_type:
                return True
        return False
    except Exception:  # noqa: BLE001
        return False


def _old_text_below(texts: list[str], mark: str, shall: str, pos: int | None = None) -> str:
    """Три следующих непустых абзаца после внесённой замены повторяют «стало» (сходство
    5-грамм ≥ 0,7) — значит старый вариант текста остался ниже (приёмка, рек. 4).
    pos — строка с меткой (правка в нескольких местах тома, Т8 A11); по умолчанию — первая."""
    if pos is None:
        try:
            pos = next(i for i, t in enumerate(texts) if mark in t)
        except StopIteration:
            return ""
    gs = _grams(_norm(shall))
    if len(gs) < 30:
        return ""
    got: list[str] = []
    for t in texts[pos + 1: pos + 12]:
        dt = decode_garbled(t).strip()
        # Т13, п.6 (6.1 №16: ложное «ниже остался старый текст» — сработало на подпись «Таблица 5.4. Лом и отходы…»,
        # повторяющую название отхода из «стало»): подпись таблицы и заголовок пункта — граница, а не старый текст
        if dt and (_CAPTION_LINE_RX.match(dt) or _HEAD_LINE_RX.match(dt)):
            break
        if dt:
            got.append(decode_garbled(t))
        if len(got) >= 4:
            break
    tail = " ".join(got)
    gt = _grams(_norm(tail))
    if len(gt) >= 30 and len(gt & gs) / len(gt) >= 0.7:
        return tail
    return ""


def _stale_normative_nearby(texts: list[str], mark: str, shall: str, radius: int = 4, pos: int | None = None) -> str:
    """Устаревший норматив, оставшийся в ±radius строках от внесённой правки, если «стало»
    уже называет его замену («№ 913» рядом с новым «№ 1043»). pos — строка с меткой (по умолчанию первая)."""
    try:
        from ..normatives.engine import _registry
        from ..pipeline.volumes import _norm_key as _nk_src  # noqa: F401 — модуль доступен (иначе except)
        _norm_key = _norm_key_cmp            # v0.58: «12.1.005‑88» = «12.1.005-88» (_cmp_chars)
        reg = _registry()
    except Exception:  # noqa: BLE001
        return ""
    if pos is None:
        try:
            pos = next(i for i, t in enumerate(texts) if mark in t)
        except StopIteration:
            return ""
    around = " ".join(decode_garbled(t) for j, t in enumerate(texts[max(0, pos - radius): pos + radius + 1])
                      if j != min(pos, radius))
    around, shall = _cmp_chars(around), _cmp_chars(shall)      # v0.58: «№ 2409‑р» = «№ 2409-р»
    for item in reg.values():
        if str(item.get("status") or "") not in ("replaced", "cancelled"):
            continue
        old_key = _norm_key(str(item.get("id") or ""))
        new_keys = [k for k in re.findall(r"№\s*([\w\-]+)", str(item.get("replaced_by") or "")) if k]
        if not old_key or not new_keys:
            continue
        if any(re.search(r"№\s*" + re.escape(k) + r"(?![\w])", shall) for k in new_keys) and \
                re.search(r"№\s*" + re.escape(old_key) + r"(?![\d])", around):
            return str(item.get("id"))
    return ""


def _verify_new_refs(e: dict) -> list[str]:
    """Ссылки «стало» без подтверждения — для статуса «⚠ проверить ссылки» в перечне. Сверка как в плане:
    замечание, «было», источники и база проекта по границам слов; реквизиты документов проекта — и по
    номеру с датой (проверка 06.11, 6.1 №8: настоящие справки ЦГМС № 7794/7795 шли «проверить ссылки»)."""
    shall = e.get("shall") or ""
    basis = (e.get("was") or "") + " " + (e.get("basis") or "")
    refs = _new_refs(shall, basis)
    if not refs:
        return []
    try:
        from ..pipeline.volumes import project_text_tokens
        ptok = project_text_tokens(_PLAN_PROJECT.get("name", "")) if _PLAN_PROJECT.get("name") else ""
    except Exception:  # noqa: BLE001
        ptok = ""
    if not ptok:
        return refs
    out = []
    for r in refs:
        pos = shall.find(r)
        tm = list(_DOC_TYPE_RX.finditer(shall[max(0, pos - 90): pos] if pos >= 0 else ""))
        req = bool(tm) and tm[-1].group(1).lower() in _REQUISITE_TYPES
        if not _ref_confirmed(r, shall, pos, (_tok_norm(basis), ptok), requisite=req, raws=(basis, _raw_of_tokens(ptok))):
            out.append(r)
    return out


def _check_docx_place(par, check, mark: str, counts: Counter, *, inserted=False) -> str:
    """Результат сверяется с тем местом и тем текстом, которые предусматривал план."""
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph
    el = par._p
    if inserted and not _plain_insert(el):
        return "в новом абзаце не подтверждено отсутствие нумерации"
    actual = _docx_text(par.text.removesuffix(" " + mark))
    if actual != check["body"]:
        return "в отмеченном абзаце или ячейке текст отличается от согласованной правки"
    if check.get("shape") and _paragraph_signature(el) != check["shape"]:
        return "в отмеченном абзаце или ячейке изменились оформление, поля или границы правки"
    if any(counts[t] > allowed for t, allowed in check["old_counts"].items()):
        return "в томе остался прежний абзац заменяемого фрагмента"
    rows = check["rows"]
    if not rows:
        if not actual or actual in check["old_counts"]:
            return "не подтверждено изменение исходного текста"
        return ""
    if check["box"]:
        for row in rows:
            el = el.getnext()
            if (not _plain_insert(el)
                    or _docx_text(Paragraph(el, par._parent).text) != _docx_text(" | ".join(row))):
                return "строка таблицы в текстовой рамке не совпала с правкой"
        return ""
    table = el.getnext()
    if table is None or table.tag != qn("w:tbl"):
        return "сразу после метки нет согласованной таблицы"
    from .word_table_width import fits, room
    if not fits(table, room(el), max(map(len, rows))):
        return "ширина вложенной таблицы не соответствует свободному месту в ячейке"
    spacer = table.getnext()
    if not _plain_insert(spacer) or Paragraph(spacer, par._parent).text:
        return "отсутствует пустой ненумерованный абзац после таблицы"
    for cell in table.iter(qn("w:tc")):
        paras = cell.findall(qn("w:p"))
        if len(paras) != 1 or not _plain_insert(paras[0]):
            return "не подтверждены абзацы без нумерации в новой таблице"
    width = max(map(len, rows))
    intended = [[_docx_text(t) for t in row] + [""] * (width - len(row)) for row in rows]
    saved = [[_docx_text(" ".join(Paragraph(p, par._parent).text for p in cell.findall(qn("w:p"))))
              for cell in row.findall(qn("w:tc"))] for row in table.findall(qn("w:tr"))]
    return "" if saved == intended else "содержимое или расположение ячеек таблицы не совпало с правкой"


def verify_corrected(out_path, plan: list[dict], aux_path=None) -> list[dict]:
    """ФИНАЛ-ПРОВЕРКА тома после записи (ТЗ 08.09): по каждому ответу — встала
    ли правка (примечание Word «изм. по замечанию №N» — Т8, A15 — или видимая метка прежних версий; ровно
    столько раз, сколько мест правки), ушла ли в раздел ручного размещения, зарезервированы ли приложения."""
    from docx import Document
    d = Document(str(out_path))
    from .word_tables import WordTables
    word_tables = WordTables(d.element.body, doc=d)
    vol_pars = list(_all_paragraphs(d))
    texts = [p.text for p in vol_pars]
    counts = Counter(_docx_text(t) for t in texts)
    marks = _mark_positions(d, vol_pars)
    if aux_path and Path(str(aux_path)).exists():
        texts += [p.text for p in _all_paragraphs(Document(str(aux_path)))]
    full = "\n".join(texts)
    rows = []
    for e in plan:
        num = str(e["number"])
        mark = f"[{_MARK_TEXT} №{num}]"
        positions = marks.get(num, [])
        cnt = len(positions)
        # Т8, A11: фраза «было» встречалась в томе несколько раз — правка внесена во все места
        expected = 1 + len(e.get("extra") or []) if e["mode"] == "replace" else 1
        where = (e.get("par_text") or e.get("location") or "")[:120]
        places_rows: list[dict] = []
        if e["mode"] == "skip":
            status, note = "пропуск", e.get("hint") or "у ответа нет текста правки («стало»)"
        elif e["mode"] == "manual":
            ok = f"№{num}. " in full
            status = "вручную" if ok else "✗ НЕ ВНЕСЕНО"
            note = ("в разделе ручного размещения" + (f"; {e['hint']}" if e.get("hint") else "")
                    if ok else "запись не найдена")
            if ok and e.get("instr_note"):
                note += f"; {e['instr_note']}"          # Т8, A8: указание исполнителю не теряется
            if ok and e.get("related_note"):
                note += f"; ⚠ {e['related_note']}"      # Т9: та же тема во внесённой правке другого номера
            note = dedup_reasons(note)                  # v0.58, Т13в, п.1: без повторов причины
        else:
            if cnt == expected:
                status = "✓ заменено" if e["mode"] == "replace" else "✓ вставлено (старый текст не тронут)"
                if e.get("defused"):
                    status = "⚠ заменено, реквизиты заменены заглушками «____»"
                if e.get("instr_note"):
                    status = ("⚠ заменено, указание исполнителю вынесено — выполнить вручную" if status.startswith("✓")
                              else status + "; указание исполнителю вынесено")
                note = ("заменён найденный фрагмент" if e["mode"] == "replace" else "вставлено после заголовка") + \
                    (f" ({e.get('via')})" if e.get("via") else "") + \
                    (f"; {e['via_note']}" if e.get("via_note") else "") + \
                    (f"; {e['instr_note']}" if e.get("instr_note") else "")
                if e.get("forced"):
                    # v0.59, п.2: эксперт отметил «Проверено — внести» — программа увела бы правку вручную (или в ней
                    # значения, подставленные программой): без «✓», «⚠ внесено по решению эксперта — <что было не так>»
                    st0 = status
                    status = forced_status(e) + ("" if st0.startswith("✓") else "; " + re.sub(r"^\s*⚠\s*", "", st0))
                    fw = (e.get("forced_warn") or "").strip()
                    note += "; внесено по решению эксперта («Проверено — внести»)" + \
                        (f": программа не внесла бы правку сама — {fw}" if fw else "")
                elif e.get("filled"):
                    note += "; " + _filled_hint(e["filled"], forced=True) + \
                        (" — «стало» проверено экспертом" if e.get("filled_reviewed") else "")   # v0.59c, Т14в, п.4
                if expected > 1:
                    # Т9: у каждого места — его пункт тома («п. 1», «п. 2.1.4»): раньше перечень и выноски называли
                    # одно «где» из ответа («п. 1, п. 2.1.4 (стр. 16)») для обоих мест
                    plc = [(e.get("section") or "", e.get("par_text") or "")] + \
                        [(x.get("section") or "", x.get("par_text") or "") for x in e.get("extra") or []]
                    where = " | ".join((f"{s_} " if s_ else "") + f"«{t_[:55]}»" for s_, t_ in plc)[:400]
                    note += f"; заменено во всех {expected} местах тома: " + \
                        "; ".join((f"{s_} " if s_ else "") + f"«{t_[:60]}»" for s_, t_ in plc)
                    places_rows = [{"label": s_, "text": t_[:120]} for s_, t_ in plc]
                new_refs = _verify_new_refs(e)
                if e["mode"] == "replace" and new_refs:
                    # замена аккуратна, но «стало» называет нормативы/реквизиты, которых нет ни в
                    # «было», ни в замечании, ни в источниках (приёмка: ПП № 881 с выдуманным
                    # названием, ст. 87 ЗК РФ, несуществующий СП) — без «✓», на проверку
                    status = "⚠ заменено — проверить ссылки, которых нет в источниках"
                    note += "; проверить: " + "; ".join(new_refs[:5])
                if e.get("unsup_numbers"):
                    # Т8, A6: числа «стало» без подтверждения в источниках (6.2 №42: «500 м», «27 км» шло «✓ заменено»)
                    # — замену не блокируем, но без «✓»: на проверку, и в PDF «⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ»
                    nums_ = "; ".join(str(x) for x in e["unsup_numbers"][:6])
                    status = (("⚠ заменено" if e["mode"] == "replace" else "⚠ вставлено") + " — проверить числа: " + nums_
                              if status.startswith("✓") else status + "; проверить числа: " + nums_)
                    note += "; числа без подтверждения в источниках: " + nums_
                if e.get("place_accepted"):
                    # Т8, Б-Т8-3: место принято экспертом («Принять место» / «Вставить после заголовка») — это решение о
                    # МЕСТЕ, а не проверка текста: «✓» не ставится, в PDF — «⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ»
                    acc = "по месту, принятому экспертом — проверить текст"
                    status = (("⚠ заменено " if e["mode"] == "replace" else "⚠ вставлено ") + acc
                              if status.startswith("✓") else status + "; место принято экспертом — проверить текст")
                    note += "; место принято экспертом — программа его не подтвердила, проверить текст правки"
                dup = ""
                left = ""
                for pos_ in positions:
                    if e["mode"] == "replace" and not dup:
                        dup = _old_text_below(texts, mark, e.get("shall") or "", pos=pos_)
                    if not left:
                        left = _stale_normative_nearby(texts, mark, e.get("shall") or "", pos=pos_)
                if dup:
                    status = ("⚠ заменено, ниже остался старый текст — удалить вручную" if status.startswith("✓")
                              else status + "; ниже остался старый текст")
                    note += f"; ниже повторяется: «{dup[:80]}»"
                if left:
                    # новая ссылка вставлена, а старая осталась строкой выше (тестировщик №5:
                    # «№ 913» прямо перед новым текстом про № 1043) — предупреждаем
                    status = ("⚠ заменено, рядом остался устаревший норматив" if status.startswith("✓")
                              else status + "; рядом остался устаревший норматив")
                    note += f"; в соседних строках осталась ссылка на {left} — удалить вручную"
                if e.get("cells_glued"):
                    # v0.62 (аудит, C-01), страховка: замена стёрла текст в соседних ячейках таблицы (перенесла его в
                    # первую ячейку) — без «✓»: таблицу восстановить по исходному тому
                    _cg = [str(x) for x in e["cells_glued"]]
                    _cgt = "; ".join(f"«{x[:50]}»" for x in _cg[:4]) + (f" и ещё {len(_cg) - 4}" if len(_cg) > 4 else "")
                    status = ("⚠ заменено — в таблице опустели ячейки, восстановить таблицу вручную" if status.startswith("✓")
                              else status + "; в таблице опустели ячейки — восстановить таблицу вручную")
                    note += f"; замена захватила несколько ячеек таблицы: текст ячеек {_cgt} стёрт — сверьте таблицу с исходным томом"
                if e.get("similar_places"):
                    # Т9 (Б-Т8-6): похожий, но не тот же текст (другие числа/слова) — не заменён: эксперт сверяет сам
                    sim = "; ".join((f"{x.get('section')} " if x.get("section") else "") + f"«{(x.get('par_text') or '')[:70]}»"
                                    for x in e["similar_places"][:3])
                    word = "заменено" if e["mode"] == "replace" else "вставлено"
                    status = (f"⚠ {word} — похожий текст есть ещё в другом месте тома: сверьте" if status.startswith("✓")
                              else status + "; похожий текст есть ещё в другом месте тома — сверьте")
                    note += f"; похожий текст (другие числа или слова, не заменён) есть ещё: {sim} — сверьте"
                if e.get("related"):
                    # Т9 (6.1 №7 и №1): другая правка того же тома касается того же текста — согласовать формулировки
                    rel = e["related"][0]
                    head = f"та же тема в правке №{rel['number']} ({rel['mode']}: «{rel['shall'][:60]}»)"
                    word = "заменено" if e["mode"] == "replace" else "вставлено"
                    status = (f"⚠ {word} — {head}: согласуйте формулировки" if status.startswith("✓")
                              else status + f"; {head} — согласуйте формулировки")
                    note += "; " + "; ".join(f"та же тема в правке №{r['number']} ({r['mode']}; {r['why']})"
                                             for r in e["related"][:4]) + " — согласуйте формулировки"
            elif cnt == 0:
                status, note = "✗ НЕ ВНЕСЕНО", "метка правки (примечание «изм. по замечанию») в томе не найдена"
            elif cnt < expected:
                status, note = "⚠ внесено не во всех местах", f"метка найдена {cnt} раз из {expected} — проверить все места"
            else:
                status, note = "⚠ дубль", f"метка правки встречается {cnt} раз"
        verification = {}
        if e["mode"] in ("replace", "insert"):
            checks = e.get("_docx_checks") or []
            verified = False
            if cnt == expected and not e.get("cells_glued"):
                marked = {vol_pars[pos]._p.getroottree().getpath(vol_pars[pos]._p): vol_pars[pos]
                          for pos in positions}
                issue = ""
                if (len(checks) != expected or len(marked) != expected
                        or set(marked) != {check["path"] for check in checks}):
                    issue = "метка не совпадает с запланированным абзацем или ячейкой"
                else:
                    for check in checks:
                        issue = _check_docx_place(marked[check["path"]], check, mark, counts,
                                                  inserted=e["mode"] == "insert")
                        if issue:
                            break
                if not issue:
                    token = str(e.get("vol") or "")
                    local = loc_for_volume(e.get("location") or "", token)
                    issue = word_tables.check(positions, local, e.get("remark") or "", token,
                                              insert=e["mode"] == "insert")
                if issue:
                    status, note = "✗ ВНЕСЕНИЕ НЕ ПОДТВЕРЖДЕНО", issue
                else:
                    verified = True
            verification["verified"] = verified
            # «Стало» может быть лишь частью абзаца. Сохраняем сверенный
            # текст с окружением для повторной проверки перед выдачей.
            if verified and e["mode"] == "replace" and "=" in (e.get("found_text") or ""):
                verification["written_paragraph"] = checks[0]["body"]
        rows.append({"number": num, "mode": e["mode"], "status": status, "note": note, **verification,
                     **({"address_problem": e["address_problem"]} if e.get("address_problem") else {}),
                     "remark": e.get("remark") or "",
                     "where": where, "places": places_rows,
                     # v0.58, Т13в, п.1: «где» — по ЭТОМУ тому (часть «где» ответа про него или место, найденное в нём
                     # по «было»); как в ответе — location_answer
                     "location": where_for_volume(e), "location_answer": e.get("location", ""),
                     "vol_section": e.get("vol_section") or (e.get("section") or ""),
                     # Т13, п.7: для ТАБЛИЦЫ изменений по строке на том — пункт и текст, который в ЭТОМ томе заменён
                     "section": e.get("section") or "",
                     "found": (e.get("found_text") or "") if e["mode"] == "replace" else "",
                     # Т8, Б-Т8-5: «стало», задание и приложения — с пометками у неподтверждённых значений
                     # v0.59, п.3: и «[◈ подставлено из …, стр. N — проверить]» у значений, подставленных программой
                     "was": e.get("was") or "",
                     "shall": filled_mark(_marked(e.get("shall") or "", e), e.get("filled")),
                     # v0.59, п.2/п.4: внесено по решению эксперта; отметка была, но внести не удалось; что подставлено
                     "forced": bool(e.get("forced")), "force_failed": bool(e.get("force_failed")),
                     "filled": list(e.get("filled") or []),
                     # ревью v0.59b (F2): пропуск после подстановки (п.4) — отдельным признаком, чтобы ТАБЛИЦА
                     # показывала причину только у него, а обычный пропуск — как раньше («в томе: пропуск»)
                     "filled_skip": bool(e.get("filled_skip")),
                     "calc_task": _marked(calc_display(e.get("calc_task") or ""), e),
                     "sources": list(e.get("sources") or []),
                     "attachments": [_marked(_defuse_requisites(x, e.get("att_ents") or [])[0] if e.get("att_ents") else x,
                                             e, numbers=False)
                                     for x in (e.get("attachments") or [])]})
    return rows


def _checked_rows(out: Path, plan: list[dict], aux_path: Path | None) -> list[dict]:
    try:
        rows = verify_corrected(out, plan, aux_path)
    except Exception as exc:
        raise RuntimeError(f"Не удалось проверить результат в «{out.name}». "
                           "Новый комплект не записан.") from exc
    expected = Counter((str(e["number"]), e["mode"]) for e in plan if e["mode"] in ("replace", "insert"))
    confirmed = Counter((r["number"], r["mode"]) for r in rows if r.get("verified") is True)
    if expected != confirmed:
        missing = ", ".join(f"№{n}" for n, mode in expected - confirmed)
        raise RuntimeError(f"В «{out.name}» не подтверждено внесение правок {missing}. "
                           "Проверьте абзацы и ячейки. Новый комплект не записан.")
    return rows


def _write_report(project: str, report: dict, *, out_dir: Path | None = None) -> Path:
    """Отчёт финал-проверки: JSON (для интерфейса) + docx-таблица (для папки out)."""
    out_dir = out_dir or project_paths(project)["out"]
    out_dir.mkdir(parents=True, exist_ok=True)
    # v0.62, D-03: JSON перечня пишет _write_report_safe (после docx, через временный файл)
    doc = Document()
    from docx.enum.section import WD_ORIENT
    from docx.shared import Mm
    from .common import set_default_font, add_title, add_heading, set_repeat_header
    set_default_font(doc, "Arial", 9)
    page = doc.sections[0]
    page.orientation = WD_ORIENT.LANDSCAPE
    page.page_width, page.page_height = Mm(297), Mm(210)
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Mm(12)
    doc.styles["Normal"].paragraph_format.space_after = Pt(3)
    add_title(doc, "Финал-проверка откорректированного раздела")
    doc.add_paragraph(f"Объект: {project}. Сформировано: {report.get('at', '')}. "
                      f"Итог: заменено по месту {report['stats'].get('replace', 0)}, "
                      f"вставлено под заголовок пункта (старый текст не тронут) {report['stats'].get('insert', 0)}, "
                      # v0.59, п.2: из них по решению эксперта («Проверено — внести»)
                      + (f"из замен и вставок по решению эксперта («Проверено — внести») "
                         f"{report['stats'].get('forced', 0)}, " if report['stats'].get('forced') else "") +
                      f"оставлено для ручного размещения {report['stats'].get('manual', 0)}, "
                      f"пропущено (нет правки / без изменений) {report['stats'].get('skip', 0)}, "
                      f"не найдено при проверке {report['stats'].get('missing', 0)}, "
                      f"приложений зарезервировано {report['stats'].get('reserved', 0)}.")
    doc.add_paragraph("В графах «БЫЛО» и «СТАЛО» приведены полные тексты из перечня. "
                      "Те же данные сохранены в файле " + _REPORT_NAME + ".json.")
    if report["stats"].get("manual"):
        doc.add_paragraph().add_run("⚠ Правки со статусом «вручную» в текст томов не внесены. "
                                      "Сверьте их с исходниками и перенесите из файлов «РУЧНЫЕ_ПРАВКИ». "
                                      "Выноски в PDF только показывают предложения.").bold = True
    # v0.62, D-01/D-04: незагруженные тома и тома, не записанные из-за открытого файла, — в начале перечня
    for _m in (report.get("missing_volumes") or []) + (report.get("unrecognized_files") or []):
        doc.add_paragraph(str(_m.get("text") or ""))
    for _v in report.get("volumes", []):
        if _v.get("busy"):
            doc.add_paragraph(f"⚠ {_v.get('volume')}: {_v.get('error')}")
    # ПЕРЕЧЕНЬ ИЗМЕНЕНИЙ (вердикт dex 15.09: главный сдаваемый документ —
    # реестр правок с точной привязкой: № · том · где · БЫЛО · СТАЛО ·
    # основание · способ внесения)
    for vol in report.get("volumes", []):
        add_heading(doc, vol["volume"], level=1)
        from .returned_docx import pdf_metadata
        from_pdf = pdf_metadata(report, vol)
        if from_pdf:
            doc.add_paragraph().add_run("Только рабочая копия Word из PDF. Исходный PDF не исправлен. "
                                        "Выноски служат для сверки.").bold = True
        rows = vol.get("rows") or []
        pdf = vol.get("pdf") or {}
        if pdf.get("output"):
            doc.add_paragraph(f"PDF для сверки: {Path(pdf['output']).name} — "
                              f"по месту {pdf.get('placed', 0)} (подсветка «было», "
                              f"закладки «★ ПРАВКА №…»), у заголовка пункта или похожего текста {pdf.get('at_heading', 0)} "
                              f"(закладки «☆»), в сводке на первой странице {pdf.get('loose', 0)} — "
                              f"всего {pdf.get('total', 0)} правок. {_page_note()}.")
            if pdf.get("no_icons"):
                doc.add_paragraph(f"Без значка на странице PDF — {pdf['no_icons']}. "
                                  "На листе не найдено свободное поле. См. строки ниже.")
        if not rows:
            # проверка R_D, R-D-03: том не записан (файл открыт, том не читается) — не «правок нет»
            doc.add_paragraph(f"⚠ Том не записан: {vol['error']}" if vol.get("error") else "Правок для этого тома нет.")
            continue
        pdf_rows = {str(r.get("number")): r for r in (pdf.get("rows") or [])}
        tbl = doc.add_table(rows=1, cols=8)
        tbl.autofit = False
        widths = [Mm(mm) for mm in (10, 34, 24, 39, 52, 30, 54, 30)]
        for col, width in zip(tbl.columns, widths):
            col.width = width
        try:
            tbl.style = "Table Grid"
        except KeyError:
            pass
        header = tbl.rows[0]
        set_repeat_header(header)
        for j, hdr in enumerate(("№", "Замечание", "Где (том, пункт)", "БЫЛО", "СТАЛО",
                                 "Основание (источник в ПД)", "Способ внесения / что сделать", "Приложения")):
            cell = header.cells[j]
            cell.width = widths[j]
            cell.paragraphs[0].add_run(hdr).bold = True
        for r in rows:
            c = tbl.add_row().cells
            pr = pdf_rows.get(str(r["number"]))
            # Т9: правка в нескольких местах — в графе PDF все страницы («стр. 16, 19»), а не только первая
            pages_ = (pr.get("pages") or ([pr["page"]] if pr.get("page") else [])) if pr else []
            way = r["status"] + (f"; в PDF: {pr['status']}" + (f" стр. {', '.join(map(str, pages_))}" if pages_ else "")
                                 if pr else "")
            if pr and pr.get("no_icon_pages"):
                way = r["status"] + ". В PDF " + pr["note"]
            if from_pdf:
                way = "В рабочей копии Word из PDF — " + way + "\nИсходный PDF не исправлен."
            for cell, width in zip(c, widths):
                cell.width = width
            c[0].text = r["number"]
            c[1].text = clean_ctrl(r.get("remark") or "—")
            c[2].text = (r.get("location") or r.get("where") or NO_PLACE_TEXT)   # v0.62 (A-13)
            if len(r.get("places") or []) > 1:
                # Т9: у правки в нескольких местах — каждое место со своим пунктом и страницей PDF (6.1 №7: п. 1 —
                # стр. 16, п. 2.1.4 — стр. 19; раньше одно «п. 1, п. 2.1.4 (стр. 16)» из ответа)
                pp_ = {str(x.get("label")): x.get("page") for x in ((pr or {}).get("places") or []) if x.get("label")}
                c[2].text += "\nместа правки: " + "; ".join(
                    (x.get("label") or f"место {j + 1}") + (f" (стр. PDF {pp_[x['label']]})" if pp_.get(x.get("label") or "") else "")
                    for j, x in enumerate(r["places"]))
            c[3].text = clean_ctrl(r.get("was") or "—")
            c[4].text = clean_ctrl(r.get("shall") or "—")
            c[5].text = "; ".join(_human_source(x) for x in (r.get("sources") or [])) or "—"
            c[6].text = clean_ctrl((way + (f"\n{r['note']}" if r.get("note") else "")
                                   + (f"\nЗАДАНИЕ РАСЧЁТЧИКУ: {r['calc_task']}" if r.get("calc_task") else "")).strip())
            c[7].text = "; ".join(r["attachments"])
    p = out_dir / f"{_REPORT_NAME}.docx"
    _atomic_save(p, lambda t: doc.save(str(t)))          # v0.62, D-03: через временный файл
    return p


def _human_source(src: str) -> str:
    """«Раздел ПД №5_ПОС1_том 5.1.2.pdf стр. 125» → «ПОС1, том 5.1.2, стр. 125»."""
    m = re.match(r"(?:Раздел ПД №\d+_)?([^_]+?)_?том\s*([\d.]+)\.(?:pdf|docx?)\s*(.*)$", src.strip(), re.I)
    if m:
        return f"{m.group(1).strip()}, том {m.group(2).rstrip('.')}" + (f", {m.group(3).strip()}" if m.group(3).strip() else "")
    return re.sub(r"\.(?:pdf|docx?)\b", "", src.strip(), flags=re.I)


def _comments_status(out_path, rows: list[dict]) -> int:
    """Т13, п.7: у внесённой правки со статусом «⚠ …» в перечне — та же строка в примечании Word («⚠ ПРОВЕРИТЬ: …»),
    третьим абзацем после «изм. по замечанию №N» и «было: …» (первая строка не меняется — по ней финал-проверка находит
    правку). → сколько примечаний дополнено."""
    from docx import Document
    warn = {str(r.get("number")): str(r.get("status") or "") for r in rows
            if r.get("mode") in ("replace", "insert") and str(r.get("status") or "").startswith("⚠")}
    if not warn:
        return 0
    d = Document(str(out_path))
    n = 0
    for c in d.comments:
        m = re.match(r"\s*" + re.escape(_MARK_TEXT) + r"\s*№\s*(\S+)", c.text or "")
        if not m or m.group(1) not in warn or "⚠ ПРОВЕРИТЬ" in (c.text or ""):
            continue
        c.add_paragraph("⚠ ПРОВЕРИТЬ: " + re.sub(r"^\s*⚠\s*", "", warn[m.group(1)])[:300])
        n += 1
    if n:
        d.save(str(out_path))
    return n


def volume_statuses(project: str, *, answers: list[dict] | None = None,
                    meta: dict | None = None) -> dict[str, dict[str, dict]]:
    """Т13, п.7: статусы финал-проверки по томам — ОДИН источник истины для сдаточных (ТАБЛИЦА изменений, Ответы):
    {номер замечания: {номер тома: {status, note, mode, found, section, where}}}. Перечень старше файла ответов (ответы
    менялись после корректировки) — {}: статусы устарели.
    v0.58, Т13в, п.2: и перечень относится к ТЕКУЩИМ ответам — совпадает отпечаток ответов (answers_key — те же поля,
    что у кэша планов: текст правки, место, флаги, статус); у перечня прежних версий отпечатка нет — только по времени.
    v0.59b, Т14а, п.6: перечень СТАРШЕ ответов (ответы менялись после записи — хоть переключением галочки «Проверено —
    внести») — статусы не прячутся ({} давало ТАБЛИЦУ без единого «в томе»), а идут с пометкой d["stale"] = «по записи
    томов от ДД.ММ ЧЧ:ММ; ответ менялся позже — перезапишите тома»: у строк тех ответов, что менялись после записи (по
    decisions.jsonl), а если это не определить — у всех строк (ТАБЛИЦА тогда ставит общее предупреждение).
    «Ответы» (answers_table._corr_statuses) строки с пометкой не берут — как раньше при {}.
    Ревью v0.59b (F21): какие ответы менялись — по отпечатку ответа в строке перечня (answer_key), а не только по
    decisions.jsonl (перепроверка без ИИ в журнал не пишет)."""
    if meta is None:
        meta = volume_statuses_meta(project, answers=answers)
    rep = meta.get("report") or {}
    stale_all = bool(meta.get("stale")) and not meta.get("changed") and not meta.get("known")
    changed = set(meta.get("changed") or [])
    note = str(meta.get("note") or "")
    out: dict[str, dict[str, dict]] = {}
    from .issue_volumes import manual_receipts
    receipts = {} if stale_all or changed else manual_receipts(project, rep, meta=meta)
    for v in rep.get("volumes") or []:
        tok = _src_volume_token(Path(str(v.get("volume") or "")))
        from .returned_docx import report_origin
        from_pdf, origin_warning = report_origin(project, rep, v)
        for r in v.get("rows") or []:
            if not isinstance(r, dict):
                continue
            d = {k: r.get(k) or "" for k in ("status", "note", "mode", "found", "section", "where", "was")}
            # v0.58, Т13в, п.1: «где» по этому тому — только из перечня новой версии (там есть location_answer)
            d["location"] = (r.get("location") or "") if "location_answer" in r else ""
            # v0.59, п.4: внесено по решению эксперта / отметка была, но не внесено; что программа подставила
            # (ТАБЛИЦА изменений пишет статус и источник подставленных значений)
            d["forced"] = bool(r.get("forced"))
            d["force_failed"] = bool(r.get("force_failed"))
            d["filled"] = [f for f in (r.get("filled") or []) if isinstance(f, dict)]
            # ревью v0.59b (F2): пропуск после подстановки значений (п.4) — отдельный признак для ТАБЛИЦЫ
            d["filled_skip"] = bool(r.get("filled_skip"))
            if from_pdf:
                d["from_pdf"] = True
            if origin_warning:
                d["origin_warning"] = origin_warning
            if d["mode"] == "manual" and not origin_warning:
                place = receipts.get((v.get("volume"), str(r.get("number"))))
                if place:
                    d["returned_place"] = place
            if stale_all or str(r.get("number")) in changed:
                d["stale"] = note
            if d["mode"] in ("replace", "insert"):
                d["verified"] = r.get("verified") is True and not d.get("stale") and not origin_warning
                if d.get("verified") is False and not d["status"].startswith("✗"):
                    d["status"] = "⚠ внесение текущей редакции не подтверждено"
            out.setdefault(str(r.get("number")), {})[tok] = d
    # У принятой после записи правки ещё нет строки в перечне. Пустая
    # ячейка в таблице скрывала, что требуется новая сборка.
    for answer in answers or []:
        num = str(answer.get("number"))
        if num not in changed or answer.get("status") not in ("accepted", "edited"):
            continue
        volumes = answer.get("target_volumes") or list(answer.get("volume_edits") or {}) or [""]
        for token in volumes:
            out.setdefault(num, {}).setdefault(str(token), {
                "status": "⚠ внесение текущей редакции не подтверждено", "stale": note,
            })
    return out


def _changed_by_keys(rep: dict, cur_answers: list[dict]) -> tuple[list[str], bool]:
    """Ревью v0.59b (F21, п.6): ответы, изменённые после записи томов, — по отпечатку ответа в строках перечня
    (answer_key, пишется с v0.59b): отпечаток текущего ответа другой или ответа больше нет → менялся. → (номера, есть ли
    отпечатки в перечне вообще: у перечня до v0.59b их нет — тогда решает decisions.jsonl или «у всех»)."""
    before = rep.get("accepted_keys")
    if isinstance(before, dict):
        # Отпечаток в самой строке обязателен. Если сведения в перечне
        # неполны или противоречат друг другу, оставляем старый путь проверки
        # по журналу решений с общей пометкой при отсутствии данных.
        if any(not row.get("answer_key") or row["answer_key"] != before[str(row.get("number"))]
               for vol in rep.get("volumes") or [] for row in vol.get("rows") or []
               if isinstance(row, dict) and str(row.get("number")) in before):
            return [], False
        now = {str(a.get("number")): _answers_key([a])[1] for a in cur_answers
               if isinstance(a, dict) and a.get("status") in ("accepted", "edited")}
        return [n for n in dict.fromkeys([*before, *now]) if before.get(n) != now.get(n)], True
    cur = {str(a.get("number")): _answers_key([a])[1] for a in cur_answers if isinstance(a, dict)}
    changed: list[str] = []
    known = False
    for v in rep.get("volumes") or []:
        for r in v.get("rows") or []:
            if not isinstance(r, dict) or not r.get("answer_key"):
                continue
            known = True
            num = str(r.get("number") or "")
            if cur.get(num) != r["answer_key"] and num not in changed:
                changed.append(num)
    return changed, known


def _outdated_meta(report: dict, note: str, changed=None, known: bool = False) -> dict:
    """Исторический JSON не меняем. В текущем представлении не оставляем «✓» у устаревших строк."""
    numbers = set(changed or [])
    for vol in report["volumes"]:
        for row in vol.get("rows") or []:
            if row.get("mode") not in ("replace", "insert"):
                continue
            if numbers and str(row.get("number")) not in numbers:
                continue
            row["verified"] = False
            if not str(row.get("status", "")).startswith("✗"):
                row["status"] = "⚠ внесение текущей редакции не подтверждено"
    return {"report": report, "at": report.get("at", ""), "stale": True,
            "changed": changed or [], "known": known, "note": note}


def volume_statuses_meta(project: str, *, answers: list[dict] | None = None) -> dict:
    """v0.59b, Т14а, п.6: перечень корректировки и его свежесть: {report, at, stale, changed, known, note}. stale —
    перечень старше файла ответов или отпечаток ответов (answers_key) другой; changed — номера ответов, которые менялись
    после записи томов; known — изменённые определены по отпечаткам ответов в строках перечня (answer_key, ревью v0.59b
    F21: перепроверка без ИИ меняет answers.json без записей в decisions.jsonl, и по одному журналу изменённые
    пропускались). Отпечатков нет (перечень до v0.59b) — по decisions.jsonl (строки с ts позже report.at), а если и
    там пусто — changed = [] и known = False: пометка у всех строк. Перечень старше ответов по времени, но все
    отпечатки совпали — статусы относятся к текущим ответам (stale = False). note — текст пометки.
    Ревью v0.59b (F23): строка журнала не-словарь или битая не роняет разбор (раньше AttributeError → ТАБЛИЦА без
    статусов и без предупреждения)."""
    p = project_paths(project)["out"] / f"{_REPORT_NAME}.json"
    a = project_paths(project)["answers"]
    empty = {"report": {}, "at": "", "stale": False, "changed": [], "known": False, "note": ""}
    try:
        if not p.exists():
            return empty
        stale = bool(a.exists() and p.stat().st_mtime < a.stat().st_mtime)
    except OSError:
        return empty
    rep = last_report(project)
    if not rep:
        return empty
    if rep.get("broken"):
        # v0.62, D-03: перечень повреждён — статусов нет, но и молчать нельзя: сдаточные ставят предупреждение
        return dict(empty, broken=True, note=REPORT_BROKEN_NOTE)
    # Совпадение ответов ещё не означает, что исходники и записанные документы те же.
    # Повторный импорт тома с тем же именем не должен сохранять «✓ заменено».
    outputs = rep.get("output_keys") or {}
    # Старые перечни оставляем для чтения. Без отпечатка нельзя отличить
    # выпущенный том от положенного на его место файла с тем же именем.
    for v in rep.get("volumes") or []:
        needs_output = any(r.get("mode") in ("replace", "insert") for r in v.get("rows") or [])
        required = [v.get("output")] if needs_output or v.get("output") else []
        if rep.get("release_id"):
            pdf = v.get("pdf") or {}
            if v.get("aux"):
                required.append(v["aux"])
            if pdf.get("output") and not pdf.get("error"):
                required.append(Path(pdf["output"]).name)
        if not isinstance(outputs, dict) or any(not name or name not in outputs for name in required):
            return _outdated_meta(rep, "нет отпечатка итогового файла — для проверки перезапишите тома")
    try:
        managed = project_paths(project)["root"] / "corr_sources"
        mismatch = ("source_keys" in rep and _source_keys(sorted(managed.glob("*.docx"))) != rep["source_keys"])
        if not mismatch:
            mismatch = any(Path(name).name != name or (p.parent / name).is_symlink()
                           or _file_key(p.parent / name) != key for name, key in outputs.items())
    except (OSError, ValueError):
        mismatch = True
    if mismatch:
        return _outdated_meta(rep, "исходные или записанные тома изменены либо недоступны — "
                                   "проверьте и перезапишите тома")
    cur_all: list[dict] | None = None
    try:
        if answers is None:
            answers = _load_answers(project).get("answers") or []
        cur_all = [x for x in answers if isinstance(x, dict)]
    except Exception:  # noqa: BLE001
        cur_all = None
    key = rep.get("answers_key")
    cur = [x for x in cur_all or [] if x.get("status") in ("accepted", "edited")]
    from .placement_source import report_problem
    try:
        reason = report_problem(rep, cur_all or [], managed)
    except (OSError, ValueError, TypeError, AttributeError):
        reason = "Не удалось сверить принятое место и исходную редакцию. Повторите проверку томов."
    if reason:
        return _outdated_meta(rep, reason)
    key_changed = bool(key) and (cur_all is None or _answers_key(cur)[1] != key)
    stale = stale or key_changed
    at = str(rep.get("at") or "")
    if not stale:
        return {"report": rep, "at": at, "stale": False, "changed": [], "known": False, "note": ""}
    changed, known = _changed_by_keys(rep, cur_all) if cur_all is not None else ([], False)
    if known and not changed and "accepted_keys" in rep and key_changed:
        # Повторный номер или смена порядка ответов. Общий отпечаток важнее
        # неполной разбивки по номерам.
        known = False
    if known and not changed:
        # файл ответов моложе по времени (сохранён заново), но ни один ответ из перечня не менялся — статусы верны
        return {"report": rep, "at": at, "stale": False, "changed": [], "known": True, "note": ""}
    at_dt = None
    try:
        at_dt = datetime.fromisoformat(at) if at else None
    except ValueError:
        at_dt = None
    when = at_dt.strftime("%d.%m %H:%M") if at_dt else (at[:16].replace("T", " ") if at else "")
    if at_dt is not None:
        try:
            dec = project_paths(project)["decisions"]
            if dec.exists():
                for ln in dec.read_text(encoding="utf-8", errors="replace").splitlines():
                    ln = ln.strip()
                    if not ln:
                        continue
                    try:
                        x = json.loads(ln)
                        if not isinstance(x, dict):
                            continue
                        ts = datetime.fromisoformat(str(x.get("ts") or ""))
                        num = str(x.get("number") or "").strip()
                    except Exception:  # noqa: BLE001 — битая строка журнала разбор не роняет
                        continue
                    if ts > at_dt and num and num not in changed:
                        changed.append(num)
        except OSError:
            pass
    note = (f"по записи томов от {when}; " if when else "по последней записи томов; ") + \
        ("ответ менялся позже — перезапишите тома" if changed else "ответы менялись позже — перезапишите тома")
    return _outdated_meta(rep, note, changed, known)


def corr_notes(st: dict | None) -> list[str]:
    """v0.58, Т13в, п.2 (№1, №7, №29: в корректировке «противоречит правке №N того же тома», в «Ответах» — «принято»
    без ⚠): связи правки с другими правками того же тома из строки перечня — «противоречит правке №7 того же тома» и
    «та же тема в правке №4» / «та же тема, что в правке №1» (без повторов, с номером тома). st — {том: строка}
    (volume_statuses()[номер])."""
    out: list[str] = []
    for tok, r in sorted((st or {}).items()):
        txt = f"{r.get('status') or ''}; {r.get('note') or ''}"
        seen: list[str] = []
        for m in re.finditer(r"противоречит\s+правк\w*\s+((?:№\s*[\w.\-]+(?:,\s*)?)+)", txt):
            nums = ", ".join(dict.fromkeys(re.findall(r"№\s*([\w.\-]+)", m.group(1))))
            seen.append(f"противоречит правке №{nums.replace(', ', ', №')}")
        for m in re.finditer(r"та\s+же\s+тема(?:,\s*что)?\s+в\s+правк\w*\s*№\s*([\w.\-]+)", txt):
            lab = f"та же тема в правке №{m.group(1)}"
            if not any(f"№{m.group(1)}" in x for x in seen):
                seen.append(lab)
        for x in dict.fromkeys(seen):
            out.append(f"том {tok}: {x}" if tok else x)
    return out


def last_report(project: str) -> dict:
    p = project_paths(project)["out"] / f"{_REPORT_NAME}.json"
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or not isinstance(data.get("volumes"), list)
                or not isinstance(data.get("output_keys", {}), dict)
                or any(not isinstance(v, dict) or not isinstance(v.get("output", ""), str)
                       or not isinstance(v.get("rows", []), list)
                       or not all(isinstance(r, dict) for r in v.get("rows", []))
                       for v in data["volumes"])):
            raise ValueError("нарушена структура перечня корректировки")
        return data
    except Exception as e:  # noqa: BLE001
        # v0.62, D-03: битый перечень — не «перечня нет» (сдаточные молча строились без статусов «в томе»), а признак
        return {"broken": True, "error": str(e)[:200]}


def repair_structure(doc) -> int:
    """Страховка перед сохранением: OOXML требует, чтобы ячейка таблицы (w:tc),
    текстовая рамка (w:txbxContent) и содержимое sdt заканчивались АБЗАЦЕМ, а
    тело документа — абзацем перед w:sectPr. Нарушение = «Word обнаружил
    нечитаемое содержимое». Добавляет пустые w:p где нужно; возвращает число
    ремонтов (в норме 0)."""
    from docx.oxml.ns import qn
    body = doc.element.body
    fixes = 0
    block_tags = {qn("w:p"), qn("w:tbl")}
    for tag in ("w:tc", "w:txbxContent", "w:sdtContent"):
        for el in body.iter(qn(tag)):
            kids = [c for c in el if c.tag not in (qn("w:tcPr"), qn("w:sdtPr"), qn("w:sdtEndPr"))]
            if not kids or kids[-1].tag == qn("w:p"):
                continue
            # sdtContent бывает СТРОЧНЫМ (внутри абзаца: дети w:r/w:hyperlink),
            # ячеечным (w:tc) или строковым (w:tr) — туда абзац класть НЕЛЬЗЯ
            # (ревью: w:p внутри w:p делал файл битым). Чиним только блочные.
            if tag == "w:sdtContent" and not all(k.tag in block_tags for k in kids):
                continue
            el.append(el.makeelement(qn("w:p"), {}))
            fixes += 1
    blocks = [c for c in body if c.tag != qn("w:sectPr")]
    if blocks and blocks[-1].tag != qn("w:p"):
        blocks[-1].addnext(body.makeelement(qn("w:p"), {}))
        fixes += 1
    return fixes


# кэш планов: предпросмотр и запись идут подряд, а разбор тома-конверсии
# (60k строк) стоит ~13 с на том — не делаем его дважды
_PLAN_CACHE: dict[tuple, tuple] = {}
_PLAN_CACHE_LOCK = threading.Lock()
_PLAN_TTL = 600.0


def _answers_key(answers: list[dict]) -> tuple:
    """Версия полного ответа, включая правки каждого тома, атрибуцию и решения эксперта.

    Прежний перечень полей пропускал volume_edits, confirmed_requisites и checks_failed.
    Не учитываем только служебные времена и отсутствие необязательных пустых отметок.
    """
    optional = {"force_apply", "filled_values", "filled_values_volume", "_filled"}
    rows = [{k: v for k, v in a.items() if k not in ("edited_at", "flags_rechecked_at")
             and (k not in optional or v)} for a in answers]
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str).encode("ascii")
    return len(answers), "v2:" + hashlib.sha256(raw).hexdigest()


def _file_key(path: Path) -> str:
    """Проверяем содержимое, даже если исходник заменили с сохранением даты."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _source_keys(srcs: list[Path]) -> dict[str, str]:
    from .placement_source import source_files
    result = {}
    for src in srcs:
        for path in source_files(src):
            name = path.name if path == src or path.suffix.casefold() == ".pdf" else "_orig/" + path.name
            result[name] = _file_key(path)
    return result


def _use_pk_scheme(project: str) -> None:
    """v0.62 (A-10): включить схему пусковых комплексов проекта (volumes.use_project) — сбой не роняет корректировку."""
    try:
        from ..pipeline.volumes import use_project
        use_project(project)
    except Exception as e:  # noqa: BLE001
        print(f"[m5] схема пусковых комплексов: {e}", flush=True)


def _pk_mode_key() -> str:
    """v0.62 (A-10): ПК томов проекта по титулам — в ключе кэша плана (изменилась схема — план заново)."""
    try:
        from ..pipeline.volumes import volume_pk_map, current_project
        return repr(sorted(volume_pk_map(current_project() or _PLAN_PROJECT.get("name") or None).items()))
    except Exception:  # noqa: BLE001
        return ""


def _pdf_label_note(label) -> str:
    """v0.62 (A-08): «выноска у таблицы 5.11» / «у п. 4.3» / «у приложения 4.2» — у чего именно стоит выноска PDF (раньше
    всегда «выноска у пункта», хотя 8 из 25 таких выносок на примере стояли у таблиц); метки нет — как раньше."""
    lab = str(label or "").strip()
    if lab.startswith("таблица "):
        return "выноска у таблицы " + lab[len("таблица "):]
    if lab.startswith("приложение "):
        return "выноска у приложения " + lab[len("приложение "):]
    if lab.startswith("п. "):
        return "выноска у " + lab
    if lab.startswith("«"):
        return f"выноска у заголовка {lab}"
    if lab.startswith("стр. "):
        return "выноска в начале страницы"
    return "выноска у пункта"


def _page_note() -> str:
    """v0.62 (A-06): пояснение в шапке документа: «стр. N» — страница PDF-файла, а не номер листа в штампе."""
    try:
        from ..pipeline.volumes import PAGE_NOTE
        return PAGE_NOTE[:1].upper() + PAGE_NOTE[1:]
    except Exception:  # noqa: BLE001
        return ""


def _sheet_note(project: str, src, page) -> str:
    """v0.62 (A-06): «(лист 18)» к странице PDF тома src — если сдвиг «страница − лист» по штампам тома надёжен."""
    try:
        from ..pipeline.volumes import oos_volumes, sheet_note
        f = oos_volumes(project, "OOS").get(_src_volume_token(Path(src))) or ""
        return sheet_note(project, f, page) if f else ""
    except Exception:  # noqa: BLE001
        return ""


def _plan_for(src, mine: list[dict], *, fresh: bool = False):
    """Кэш для предпросмотра. Запись строит независимый план и не меняет документ в кэше."""
    import time as _t
    from docx import Document
    from .volume_origin import check_volume
    project = _PLAN_PROJECT.get("name")
    paths = project_paths(project) if project else None
    check_volume(src, folder=paths["root"] / "corr_sources" if paths else None,
                 outputs=paths["out"] if paths else None)
    if fresh:
        with _PLAN_CACHE_LOCK:
            for old in [k for k in _PLAN_CACHE if k[0] == str(src)]:
                _PLAN_CACHE.pop(old, None)
    else:
        from .source_review import missing_basis
        basis = tuple(missing_basis(a, project) for a in mine)
        key = (str(src), _file_key(src), _answers_key(mine), _pk_mode_key(), project, basis)
        with _PLAN_CACHE_LOCK:
            hit = _PLAN_CACHE.get(key)
            if hit and _t.time() - hit[3] < _PLAN_TTL:
                return hit[0], hit[1], hit[2]
    doc = Document(str(src))
    plan, ix = plan_corrections(doc, mine, _src_volume_token(Path(src)), project=project)      # Т13, п.1: ПК тома
    # держим не больше 3 томов (по 30 МБ каждый)
    if not fresh:
        with _PLAN_CACHE_LOCK:
            if len(_PLAN_CACHE) >= 3:
                _PLAN_CACHE.pop(next(iter(_PLAN_CACHE)))
            _PLAN_CACHE[key] = (doc, plan, ix, _t.time())
    return doc, plan, ix


def uses_common_text(a, tok):
    """Метаинструкция в томе отсылает к общей правке. Одно правило для плана и проверки адреса."""
    own = (a.get("volume_edits") or {}).get(tok)
    if not isinstance(own, dict) or a.get("destination_choice") and len(a.get("target_volumes") or []) > 1:
        return False
    shall = (own.get("edit_shall") or "").strip()
    top = (a.get("edit_shall") or "").strip()
    return bool(shall and _META_RX.search(shall) and top and not _META_RX.search(top))


def _volume_answers(answers: list[dict], srcs: list, si: int, src) -> list[dict]:
    """Явный адрес требует ровно одной книги с этим номером.

    Неопознанные и повторяющиеся адреса остаются в unloaded_volumes. Лишь
    прежние карточки без адресата могут использовать первый исходный файл.
    """
    from ..pipeline.legacy_destination import adjacent_only, conflict
    known = _known_volume_tokens(answers)
    tokens = [_file_volume_token(book, known) for book in srcs]
    token = tokens[si]
    unique = bool(token) and tokens.count(token) == 1
    mine, unassigned = [], []
    for a in answers:
        if adjacent_only(a):
            continue
        targets = _addr_core(a, known)
        if targets:
            if unique and token in targets and not _foreign_section(a, src):
                mine.append(a)
        elif len(srcs) == 1 or _match_volume(a, src):
            mine.append(a)
        elif si == 0 and not any(_match_volume(a, other) for other in srcs):
            unassigned.append(a)
    mine.extend(unassigned)
    # ПРАВКА ПО ТОМУ (v0.55): если ИИ дал volume_edits для этого тома (свои
    # числа по пусковому комплексу) — подставляем их вместо общих полей
    tok = _src_volume_token(src)
    from .placement_source import edition, problem as placement_problem, leftover, past_choices, STALE, UNBOUND
    choices = past_choices(src.parent)
    files = None
    out = []
    for a in mine:
        # Проверяем до подстановки альтернативы из «Принять место» и до
        # вычисления ключа предпросмотра, пока доступна исходная цитата.
        if note := table_location.reason(_PLAN_PROJECT.get("name"), a, tok):
            a = dict(a, _table_address_note=note)
        if problem := conflict(a):
            # Индивидуальная правка не должна скрывать конфликт общей карточки.
            a = dict(a, _legacy_route_problem=problem)
        # принятое экспертом место (узел 1) действует ТОЛЬКО для того тома, где принято
        places = a.get("placements") or {}
        slot = tok or src.name
        pl = places.get(slot)
        prior = [k for k in places if not k.startswith("_")]
        if pl is not None:
            if files is None:
                files = edition(src)
            reason = placement_problem(files, slot, pl)
            if not reason and pl.get("was"):
                from ..quote_values import excerpt_difference
                previous = pl.get("previous_was", places.get("_orig_was")) or ""
                if mismatch := excerpt_difference(previous, pl["was"]):
                    reason = mismatch + " Отмените прежний выбор места и проверьте цитату."
            if sum((_src_volume_token(book) or book.name) == slot for book in srcs) != 1:
                reason = "Несколько исходных файлов с одним номером тома. Оставьте одну редакцию."
            if reason:
                a = dict(a, _placement_problem=reason, _review_place=slot)
        elif leftover(choices, a, slot):
            a = dict(a, _placement_problem=UNBOUND, _review_place=slot)
        elif prior and (not tok or any(k.lower().endswith(".docx") for k in prior)):
            a = dict(a, _placement_problem=STALE, _review_place=prior[0] if len(prior) == 1 else "")
        if a.get("_placement_problem"):
            a = dict(a, edit_was="", was_verified=False)
        elif isinstance(pl, dict) and (pl.get("was") or "").strip():
            a = dict(a, edit_was=pl["was"], was_verified=True, _place_accepted=True)   # Т8, Б-Т8-3
        elif isinstance(pl, dict) and (pl.get("insert_after") or "").strip():
            a = dict(a, _insert_after=pl["insert_after"])        # вставка после заголовка — решение эксперта
        elif a.get("placements") and tok and tok not in (a.get("placements") or {}):
            # принято для другого тома — здесь «было» из ответа остаётся прежним
            _orig = (a.get("placements") or {}).get("_orig_was")
            if _orig is not None:
                a = dict(a, edit_was=_orig, was_verified=bool((a.get("placements") or {}).get("_orig_verified")))
        ve = (a.get("volume_edits") or {}).get(tok) if tok else None
        manual = set(a.get("expert_fields") or [])
        was_key = f"volume_edits.{tok}.edit_was"
        from ..pipeline.volumes import _TOP_REF_RX, cleared_shall
        separate = bool(a.get("destination_choice") and len(a.get("target_volumes") or []) > 1)
        if separate and not a.get("no_change"):
            own = (ve.get("edit_shall") or "").strip() if isinstance(ve, dict) else ""
            if not own or _TOP_REF_RX.search(own):
                # Передаём в перечень незавершённое задание. Не допускаем
                # подстановку общего текста ни из edit_shall, ни из correction.
                out.append(dict(a, edit_shall="", correction="", edit_was="",
                                edit_location=f"Том {tok}", _needs_volume_text=True))
                continue
        if cleared_shall(a, tok):
            # Явное снятие правки одного тома не разрешает заменить её общим текстом.
            out.append(dict(a, edit_shall="", correction="", _manual_clear=True))
            continue
        # v0.59, п.3: значения, подставленные программой, — те, что в «стало», которое идёт в этот том (правка по тому —
        # filled_values_volume[том], верхнее — filled_values). Проверка R-apply: если верхнего filled_values нет, а по
        # тому записано filled_values_volume[том] без своей правки по тому (№6: volume_edits пустой) — берём его,
        # иначе подставленные значения терялись в статусе, ◈-пометках и ТАБЛИЦЕ
        has_fill = bool(a.get("filled_values") or a.get("filled_values_volume"))
        fvv = a.get("filled_values_volume") if isinstance(a.get("filled_values_volume"), dict) else {}
        top_fill = list(a.get("filled_values") or (fvv.get(tok) if tok else None) or [])
        if uses_common_text(a, tok):
            # ИИ в правке по тому сослался на общее поле («см. поле edit_shall») —
            # берём общий текст правки, место и «было» — из правки по тому
            a2 = dict(a)
            a2["edit_location"] = ve.get("edit_location") or a.get("edit_location", "")
            if ve.get("edit_was") or was_key in manual:
                a2["edit_was"] = ve.get("edit_was") or ""
                a2["edit_was_src"] = ve.get("edit_was_src") or {}
                a2["_was_field"] = was_key
            if has_fill:
                a2["_filled"] = top_fill
                a2["_filled_field"] = "edit_shall"            # v0.59c, Т14в, п.4: в том идёт верхнее «стало»
            out.append(a2)
        elif isinstance(ve, dict) and (ve.get("edit_shall") or "").strip():
            a2 = dict(a)
            a2["edit_location"] = ve.get("edit_location") or a.get("edit_location", "")
            a2["edit_was"] = ve.get("edit_was") or ""
            a2["edit_was_src"] = ve.get("edit_was_src") or {}
            a2["_was_field"] = was_key
            a2["_top_shall"] = str(a.get("edit_shall") or "")     # круг 4 (R3-02): верхнее «стало» — текст ИИ для req_by_expert
            a2["edit_shall"] = ve["edit_shall"]
            if has_fill:
                a2["_filled"] = list(fvv.get(tok) or [])
                # v0.59c, Т14в, п.4: чьё «стало» идёт в том — правки по тому (filled_reviewed смотрит expert_fields)
                a2["_filled_field"] = f"volume_edits.{tok}.edit_shall"
            out.append(a2)
        else:
            out.append(dict(a, _filled=top_fill, _filled_field="edit_shall") if has_fill else a)
    # Т13, п.1: ОДНО верхнее «стало» (без своей правки по тому) уходит в тома РАЗНЫХ пусковых комплексов — план
    # не вносит его автоматически, если в нём есть данные, зависящие от ПК (_pk_dependent)
    if tok:
        all_toks = [_src_volume_token(s2) for s2 in srcs]

        def _own_used(ve, top: str) -> bool:
            # правка по тому идёт в том вместо верхней (как выше): непустая и не ссылка на общее поле при верхнем
            # тексте; v0.58, Т13в, п.1 (№70: у каждого тома своя правка «для ПК N: <значение…>» — заглушка «<…>»
            # совпадала с _META_RX, и строка получала ложное «одно «стало» на тома разных ПК»)
            s_ = (ve.get("edit_shall") or "").strip() if isinstance(ve, dict) else ""
            return bool(s_) and not (_META_RX.search(s_) and top and not _META_RX.search(top))
        top_of = {id(a2): (a0.get("edit_shall") or "").strip() for a0, a2 in zip(mine, out)}   # верхнее «стало» ответа
        for k, a in enumerate(out):
            if a.get("destination_choice") and len(a.get("target_volumes") or []) > 1:
                continue  # Есть только индивидуальная правка либо ручное задание.
            ve_all = a.get("volume_edits") or {}
            top0 = top_of.get(id(a), (a.get("edit_shall") or "").strip())
            if _own_used(ve_all.get(tok), top0):
                continue                           # своя правка по тому — не общее «стало»
            vols = {str(t) for t in (a.get("target_volumes") or [])}
            vols |= {t for s2, t in zip(srcs, all_toks) if t and _match_volume(a, s2)}
            vols.add(tok)
            # тома, куда идёт именно верхнее «стало» (у остальных — своя правка)
            top_vols = sorted(t for t in vols if not _own_used(ve_all.get(t), top0))
            if len({_own_pk(t) for t in top_vols if _own_pk(t)}) >= 2:
                out[k] = dict(a, _shared_top=top_vols)
    # флаг «показатель чужого ПК» относится к КОНКРЕТНОМУ тому («том 6.2: …») — в остальных
    # томах он правку не блокирует
    if tok:
        for k, a in enumerate(out):
            fp = a.get("foreign_pk_values") or []
            mine_fp = [x for x in fp if not str(x).startswith("том ") or str(x).startswith(f"том {tok}:")]
            if len(mine_fp) != len(fp):
                out[k] = dict(a, foreign_pk_values=mine_fp)
    return out


def _placed_text(e: dict) -> str:
    via = f" [{e['via']}]" if e.get("via") else ""
    if e["mode"] == "replace":
        more = f" + ещё {len(e['extra'])} мест(а) с той же фразой" if e.get("extra") else ""
        first, last = e["idx"] + 1, e["idx"] + e["k"]
        place = f"абзац {first}" if first == last else f"абзацы {first}–{last}"
        return (f"ЗАМЕНА · {place} (сходство {int(e['score'] * 100)}%){via}{more}: "
                f"«{e['par_text'][:120]}…»")
    if e["mode"] == "insert":
        return f"ВСТАВКА после «{e['par_text'][:80]}»{via}"
    if e["mode"] == "skip":
        if e.get("filled_skip"):
            # v0.59b, Т14а, п.4: «стало» совпало с томом после подстановки значений программой
            return "пропуск: после подстановки значений программой «стало» совпало с томом — правка ИИ пустая"
        if e.get("shall") and e.get("hint"):
            return f"пропуск: {e['hint']}"
        return "пропуск: у ответа нет текста правки («стало»/«правка»)"
    return ("требуется ручная правка в отдельной копии Word. Задание будет в файле «РУЧНЫЕ_ПРАВКИ»"
            # v0.62: адрес не режется на полуслове («(«было»: том 6)» вместо «том 6.1, стр. 16») — целиком до 200 знаков
            + (f" (указано: {e['location'] if len(e['location']) <= 200 else e['location'][:197].rstrip() + '…'})"
               if e["location"] else ""))


def _require_volume_answers(answers: list[dict], project=None) -> None:
    """Ранние версии могли принять заглушку, сохранив ошибку генерации.

    У старых самостоятельных правок тома поля ответа могло не быть.
    """
    for a in answers:
        if a.get("needs_ai") or a.get("error"):
            raise ValueError(f"№{a.get('number')}. Вместо ответа осталась ошибка подготовки. "
                             "Введите ответ специалиста, проверьте и согласуйте его заново.")
        from .mass_product import reason as product_reason
        if problem := product_reason(a):
            raise ValueError(f"№{a.get('number')}. До внесения правки нужно {problem}")
        from .answer_topic import reason as topic_reason
        if topic := topic_reason(a, project):
            raise ValueError(f"№{a.get('number')}. До внесения правки нужно {topic}")


def _correction_sources(sources: list) -> list[Path]:
    """Два исходника не должны претендовать на одно имя выходного файла."""
    srcs = [Path(s) for s in sources if s]
    stems = set()
    for src in srcs:
        key = src.stem.casefold()
        if key in stems:
            raise ValueError(f"В списке несколько файлов с одним именем «{src.stem}». "
                             "Оставьте одну редакцию или уточните имена исходных томов.")
        stems.add(key)
    return srcs


def preview_corrections(project: str, sources: list, *, checked_data: dict | None = None) -> dict:
    """Используем тот же снимок, по которому перепроверены пометки и цитаты."""
    from ..pipeline.volumes import temporary_pk_scheme
    with temporary_pk_scheme():
        return _preview_plan(project, sources, checked_data)


def _preview_plan(project, sources, checked_data):
    """DRY-RUN: тот же план, что и при записи — что и КУДА встанет, с цитатой
    заменяемого фрагмента (декодированной) и оценкой сходства."""
    _PLAN_PROJECT["name"] = project
    _use_pk_scheme(project)
    data = _load_answers(project) if checked_data is None else checked_data
    answers = [a for a in data.get("answers", [])
               if a.get("status") in ("accepted", "edited")]
    _require_volume_answers(answers, project)
    _PLAN_PROJECT["all_tv"] = (project, _all_target_tokens(data))   # R-D-07: тома-адресаты всех ответов
    srcs = _correction_sources(sources)
    result = {"volumes": [], "total": 0, "accepted": len(answers),
              "stats": {"replace": 0, "insert": 0, "manual": 0, "skip": 0}}
    try:                                          # v0.62 (A-10): ПК по титулам не найдены — строка в предпросмотре
        from ..pipeline.volumes import pk_note
        result["pk_note"] = pk_note(project)
    except Exception as e:  # noqa: BLE001
        result["pk_note"] = ""
        print(f"[m5] строка о пусковых комплексах для предпросмотра не получена: {str(e)[:200]}", flush=True)
    for si, src in enumerate(srcs):
        mine = _volume_answers(answers, srcs, si, src)
        vol = {"volume": src.name, "changes": [], "answers": len(mine)}
        if (src.parent / "_orig" / f"{src.stem}.pdf").is_file():
            vol["from_pdf"] = True
        try:
            doc, plan, ix = _plan_for(src, mine)
        except Exception as e:  # noqa: BLE001
            vol["error"] = f"том не читается ({e}) — запись правок для него не выполнится"
            result["volumes"].append(vol)
            continue
        if ix.garbled > 0.03:
            vol["warning"] = (
                "том — конверсия из PDF с испорченной кодировкой текста; места "
                "найдены по восстановленному тексту, вставки сделаны стандартным "
                "шрифтом. Для чистого результата лучше исходный Word-том.")
        for e in plan:
            # «Стало» в ответе — иногда одна фраза внутри абзаца. Для
            # просмотра нужна граница фактической записи в каждом месте.
            pairs = []
            if e["mode"] == "replace":
                for idx, count, keep, change in _prepare_replacement(ix, dict(e)):
                    before = "\n".join(ix.text[i] for i in range(idx, idx + count) if i == idx or i not in keep)
                    pairs.append(dict(paragraph=idx + 1, end=idx + count, section=_section_of(ix, idx),
                                      before=decode_garbled(before), after=change[2]))
            vol["changes"].append({"number": e["number"], "placed": _placed_text(e),
                                   "correction": e["shall"][:300], "mode": e["mode"],
                                   # Т9: и предупреждения «та же тема» / «похожий текст» — уже в предпросмотре
                                   "hint": "; ".join(x for x in (e.get("hint", ""), _plan_warn(e)) if x),
                                   "was": (e.get("was") or "")[:600],
                                   # Т8, A14: интерфейсу для подсветки отличий нужен текст целиком (correction —
                                   # 300 знаков — оставлен для совместимости)
                                   "shall_full": e["shall"],
                                   "was_full": (pairs[0]["before"] if pairs else
                                                e.get("was") or e.get("found_text") or ""),
                                   "replacements": pairs,
                                   "candidate": e.get("candidate"), "candidate_blocked": e.get("candidate_blocked", ""),
                                   **({"address_problem": e["address_problem"]} if e.get("address_problem") else {}),
                                   **({"placement_problem": e["placement_problem"], "review_place": e["review_place"]}
                                      if e.get("placement_problem") else {}),
                                   "places": 1 + len(e.get("extra") or []),
                                   "volume_token": _src_volume_token(src),
                                   # v0.59, п.1–3: отметка эксперта «Проверено — внести» для этого тома, внесено ли по
                                   # ней, не удалось ли; значения, подставленные программой (интерфейс их показывает)
                                   "force_apply": bool(e.get("force")), "forced": bool(e.get("forced")),
                                   "force_failed": bool(e.get("force_failed")),
                                   "filled": list(e.get("filled") or [])})
            result["stats"][e["mode"]] = result["stats"].get(e["mode"], 0) + 1
        result["volumes"].append(vol)
        result["total"] += len(plan)
    # v0.62, D-01: тома-адресаты, которых нет среди загруженных, — их правки никуда не идут, сказать об этом
    result["missing_volumes"] = unloaded_volumes(answers, srcs)
    result["unrecognized_files"] = unrecognized_volume_files(answers, srcs)     # проверка R_D, R-D-01/02
    result["warnings"] = [m["text"] for m in result["missing_volumes"] + result["unrecognized_files"]]
    return result


def _window_context(ix: "_Index", i: int, k: int) -> dict:
    """Текст тома до и после окна правки (по 3 непустые строки, без штампа) — PDF выбирает по нему, у КАКОГО из
    одинаковых мест ставить выноску (Т8, A11: выноска стояла у п. 1, а заменено было в п. 2.1.4)."""
    def grab(rng) -> list[str]:
        got: list[str] = []
        for j in rng:
            t = decode_garbled(ix.text[j]).strip()
            if t and not _stamp_line(t) and not _page_num_line(t):
                got.append(t)
            if len(got) >= 3:
                break
        return got
    before = grab(range(i - 1, max(-1, i - 25), -1))
    after = grab(range(i + k, min(len(ix.text), i + k + 25)))
    return {"before": " ".join(reversed(before))[-300:], "after": " ".join(after)[:300]}


def _pdf_items(plan: list[dict], ix: "_Index", warn_after: dict | None = None) -> list[dict]:
    """Пункты для PDF-аннотаций по плану тома."""
    items = []
    for e in plan:
        if e["mode"] == "skip":
            if e.get("filled_skip") and (e.get("shall") or "").strip():
                # v0.59b, Т14а, п.4 (№11/№36): «стало» совпало с томом после подстановки — выноска «⚠ ПРАВКА НЕ
                # СОСТАВЛЕНА» у места «было» (или строка сводки на стр. 1, если места нет), чтобы эксперт увидел это не
                # только в «Ответах»
                items.append({"number": e["number"], "edit_was": e.get("was", ""), "edit_shall": e["shall"],
                              "edit_shall_marked": filled_mark(e["shall"], e.get("filled")),
                              "filled_note": filled_note(e.get("filled")), "not_composed": True,
                              "warn": e.get("hint") or FILLED_SKIP_HINT, "edit_location": where_for_volume(e),
                              "remark": e.get("remark", ""), "location_mismatch": False, "place_unreliable": False,
                              "forced": False})
            continue
        hint = e.get("hint") or ""
        if e["mode"] == "manual":
            warn = hint or "программа не подтвердила место правки"
            if e.get("instr_note"):
                warn += "; " + e["instr_note"]          # Т8, A8
            if e.get("related_note"):
                warn = e["related_note"] + "; " + warn   # Т9: та же тема во внесённой правке — первым, не обрежется
        else:
            warn = (warn_after or {}).get(str(e["number"]), "")
            if not warn and e.get("forced"):
                # v0.59, п.2: внесено по решению эксперта — «⚠ ПРОВЕРИТЬ» в выноске и до записи тома (статуса перечня
                # ещё нет), чтобы она не выглядела чистой правкой
                warn = forced_status(e)
        # v0.59: штамп — по признаку строки (причина «отмечено «внести», но …» теперь может стоять первой)
        stamp_row = e["mode"] == "manual" and (bool(e.get("stamp")) or hint.startswith("в «стало» штамп"))
        warn = dedup_reasons(warn)                       # v0.58, Т13в, п.1: без повторов причины
        it = {"number": e["number"], "edit_was": e.get("was", ""), "edit_shall": e["shall"],
              # Т8, Б-Т8-5: в тексте выноски — «[⚠ нет в источниках]» / «[⚠ число не подтверждено]» у значения;
              # v0.59, п.3: и «[◈ подставлено из …, стр. N — проверить]» у значений, подставленных программой
              "edit_shall_marked": filled_mark(_marked(e["shall"], e), e.get("filled")),
              # v0.59, п.2/п.3: внесено по решению эксперта; что программа подставила (строка «◈» в выноске)
              "forced": bool(e.get("forced")), "filled_note": filled_note(e.get("filled")),
              # v0.59c, Т14в, п.5д: отметка стояла, а внести не удалось — у выноски единая шапка «ОТМЕЧЕНО «ВНЕСТИ», НЕ
              # ВНЕСЕНА» (раньше у №27 «НЕ ПОДТВЕРЖДЕНА ПРОГРАММОЙ», у №55 — без шапки)
              "force_failed": bool(e.get("force_failed")),
              # v0.58, Т13в, п.1: «ГДЕ» — по этому тому (как «Куда» в «_РУЧНЫХ_ПРАВКАХ»)
              "edit_location": where_for_volume(e), "remark": e.get("remark", ""),
              # Т13, п.3: и пункт не тот, что в замечании («не совпадает с адресом замечания») — у пункта из ответа
              # выноску не ставим
              "location_mismatch": "не соответствует замечанию" in hint
                                   or (e["mode"] == "manual" and "не совпадает с адресом замечания" in hint),
              # Т8, A12: программа сама сочла место «не по теме» или «стало» — штамп листа (6.x №71: место из ответа —
              # «Список сокращений» на стр. 13) — в PDF не к случайному совпадению, а в сводку на первой странице
              "place_unreliable": e["mode"] == "manual" and ("не по теме" in hint or stamp_row),
              # у штампа причина в сводке PDF — своя, без «не по теме» и без повтора причины (Т8, проверка R3)
              "warn": "" if stamp_row else warn}
        if e.get("address_problem"):
            it.update(place_unreliable=True, place_why=e["address_problem"])
        elif stamp_row:
            # причина в сводке PDF — ТА ЖЕ строка, что в перечне и «_РУЧНЫЕ_ПРАВКИ» (доработка 13.11: у №71 тексты
            # расходились — «… штамп убран, текст правки … проверить» против «… ниже — текст правки без него …»)
            it["place_why"] = hint
        n_occ = int(e.get("occurrences") or (1 + len(e.get("extra") or [])))
        if n_occ > 1:
            it["occurrences"] = n_occ
        if e["mode"] in ("replace", "insert"):
            # Т13, п.7 (6.2/6.3 №5: PDF писал «БЫЛО не найдено дословно, место не подтверждено программой», а в docx
            # замена стояла): правка внесена в рабочую копию — PDF ищет место по тексту, который в томе действительно
            # заменён (found_text), и не называет внесённую правку неподтверждённой
            it["applied"] = True
        if e["mode"] == "replace" and e.get("idx", -1) >= 0:
            it["found_texts"] = [x for x in [e.get("found_text") or ""] +
                                 [y.get("found_text") or "" for y in e.get("extra") or []] if x]
            it["contexts"] = [_window_context(ix, e["idx"], e["k"])] + \
                [_window_context(ix, x["idx"], x["k"]) for x in e.get("extra") or []]
            if e.get("extra"):
                # Т9: пункт тома у каждого места — выноска пишет «ЭТО МЕСТО: п. 2.1.4», а не одно «где» из ответа
                it["place_labels"] = [e.get("section") or ""] + [x.get("section") or "" for x in e["extra"]]
                it["place_pos"] = [int(e["idx"])] + [int(x["idx"]) for x in e["extra"]]   # порядок мест в томе
        items.append(it)
    return items


def _a4_like_volume(aux, vol_doc) -> None:
    """Т8, A9: служебный документ «_РУЧНЫЕ_ПРАВКИ» — на листе A4 210×297 мм (python-docx по умолчанию даёт Letter);
    поля — как у первой секции тома, если они вменяемые (5–50 мм), иначе 20/10/20/30 мм (верх/право/низ/лево)."""
    from docx.shared import Mm
    sec = aux.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    marg = None
    try:
        s0 = vol_doc.sections[0]
        vals = (s0.top_margin, s0.right_margin, s0.bottom_margin, s0.left_margin)
        if all(v is not None and Mm(5) <= v <= Mm(50) for v in vals):
            marg = vals
    except Exception:  # noqa: BLE001
        marg = None
    if marg is None:
        marg = (Mm(20), Mm(10), Mm(20), Mm(30))
    sec.top_margin, sec.right_margin, sec.bottom_margin, sec.left_margin = marg


class _ReportNotSaved(Exception):
    """Запись перечня не удалась. Вернуть прежний комплект и показать причину."""


def _publish_volumes(dest: Path, publish: list[Path], report: dict, previous: dict,
                     project: str, failed: list) -> bool:
    """Замена комплекта с возвратом прежних файлов при ошибке на любом томе."""
    import os
    from tempfile import mkdtemp

    names = {path.name for path in publish}
    old_keys = dict(previous.get("output_keys") or {})
    if previous.get("report_docx_key"):
        old_keys[f"{_REPORT_NAME}.docx"] = previous["report_docx_key"]
    # Удалять по маске опасно. По предыдущему перечню узнаём только
    # одноимённые артефакты тех томов, которые сейчас записываем успешно.
    completed = {v["volume"] for v in report["volumes"] if v.get("output")}
    obsolete: set[str] = set()
    for old in previous.get("volumes") or []:
        if not isinstance(old, dict) or old.get("volume") not in completed:
            continue
        stem = Path(old["volume"]).stem
        declared = {old.get("output"), old.get("aux"), Path((old.get("pdf") or {}).get("output") or "").name}
        for ending in ("_КОРР.docx", "_РАБОЧАЯ_КОПИЯ.docx", "_РУЧНЫЕ_ПРАВКИ.docx", "_ПРАВКИ.pdf"):
            name = stem + ending
            if name in declared and name not in names and (dest / name).is_file():
                obsolete.add(name)
    targets = [dest / f.name for f in publish] + [dest / n for n in sorted(obsolete)]
    busy = [f.name for f in targets if file_busy(f)]
    if busy:
        raise RuntimeError(busy_text(busy))
    if any(f.is_symlink() or f.exists() and not f.is_file() for f in targets):
        raise RuntimeError("Вместо файла результата найдена ссылка или папка. Проверьте папку выгрузки.")

    # Архив живёт отдельно от временной сборки. Даже если восстановление
    # заблокировано Word, прежние файлы остаются доступны специалисту.
    backup = Path(mkdtemp(prefix="Архив_корректировок_", dir=dest))
    saved, installed, unchanged = [], [], []
    try:
        for target in targets:
            if target.exists():
                os.replace(target, backup / target.name)
                saved.append(target)
        for f in publish:
            target = dest / f.name
            f.replace(target)
            installed.append(target)
            expected = (report["report_docx_key"] if f.name == f"{_REPORT_NAME}.docx"
                        else report["output_keys"][f.name])
            if _file_key(target) != expected:
                raise RuntimeError(f"Файл «{target.name}» изменился после проверки. Повторите запись.")
        for target in saved:
            path = backup / target.name
            if target.name not in obsolete and old_keys.get(target.name) == _file_key(path):
                unchanged.append(path)
        if len(unchanged) != len(saved):
            report["archive"] = str(backup)
            report.setdefault("warnings", []).append(f"Предыдущие файлы сохранены в папке «{backup.name}».")
        # JSON служит подтверждением всего выпуска. До его атомарной замены
        # можно вернуть прежние DOCX, PDF и перечень вместе.
        if not _write_report_safe(project, report, failed):
            raise _ReportNotSaved
    except Exception as exc:
        blocked = []
        for item in reversed(installed):
            if item not in saved:
                try:
                    item.unlink(missing_ok=True)
                except OSError:
                    blocked.append(item.name)
        for item in reversed(saved):
            try:
                os.replace(backup / item.name, item)
            except OSError:
                blocked.append(item.name)
        if blocked:
            raise RuntimeError(f"Восстановлены не все файлы. Проверьте {', '.join(blocked)}. "
                               f"Прежний комплект сохранён в {backup}.") from exc
        backup.rmdir()
        if isinstance(exc, _ReportNotSaved):
            return False
        if isinstance(exc, PermissionError):
            raise RuntimeError(busy_text([target.name])) from exc
        raise
    # Убираем лишь заменённую копию с известным отпечатком. Документы с
    # ручными изменениями и более не нужные служебные файлы оставляем в архиве.
    try:
        for path in unchanged:
            path.unlink()
        if not any(backup.iterdir()):
            backup.rmdir()
    except OSError:
        report["archive"] = str(backup)
        report.setdefault("warnings", []).append(f"Предыдущие файлы сохранены в папке «{backup.name}».")
    return True


def write_corrected_volumes(project: str, sources: list, *,
                            verified_sources: dict | None = None,
                            verified_answers: tuple[int, str] | None = None) -> tuple[list[Path], list[str]]:
    """Готовим комплект отдельно. До замены файлов повторно сверяем решения и исходники."""
    from tempfile import TemporaryDirectory
    from ..pipeline.block1_answers import _ANSWERS_LOCK
    from .source_review import require_current_sources

    pp = project_paths(project)
    dest = pp["out"]
    dest.mkdir(parents=True, exist_ok=True)
    srcs = _correction_sources(sources)
    managed = pp["root"] / "corr_sources"
    local = bool(srcs) and all(src.parent == managed for src in srcs)
    original = _source_keys(srcs)
    if verified_sources is not None and verified_sources != original:
        raise RuntimeError("За время проверки изменились исходные тома. Повторите запись после проверки.")
    data = _load_answers(project)
    revision = _answers_key(data.get("answers") or [])
    if verified_answers is not None and verified_answers != revision:
        raise RuntimeError("За время проверки изменились ответы. Повторите запись после проверки.")
    approved = [a for a in data.get("answers", []) if a.get("status") in ("accepted", "edited")]
    if not approved:
        raise ValueError("Нет согласованных ответов. Проверьте и примите ответы перед записью томов.")
    _require_volume_answers(approved, project)
    require_current_sources(project, approved, manual_plan=True)
    # Сервер перепроверяет ответы перед вызовом. За время сборки (на крупных томах — минуты)
    # эксперт может снять подтверждение или исправить текст в другой вкладке.
    with TemporaryDirectory(prefix=".corr-", dir=dest) as tmp:
        stage = Path(tmp)
        outputs, failed, report = _prepare_volumes(project, srcs, data, stage, dest)
        publish = []
        for vol in report["volumes"]:
            if not vol.get("output"):
                continue
            publish.append(stage / vol["output"])
            if vol.get("aux"):
                publish.append(stage / vol["aux"])
            pdf = vol.get("pdf") or {}
            if pdf.get("error"):
                raise RuntimeError(f"Не удалось подготовить выноски PDF для «{vol['volume']}». "
                                   f"Комплект не изменён. {pdf['error']}")
            if pdf.get("output"):
                pdf_path = stage / Path(pdf["output"]).name
                publish.append(pdf_path)
                pdf["output"] = str(dest / pdf_path.name)
        if local:
            report["source_keys"] = original
        report["placement_check"] = 2
        report["word_table_check"] = 1
        report["quantity_check"] = 1
        for out in publish:
            if out.name not in report["output_keys"]:
                report["output_keys"][out.name] = _file_key(out)
        # DOCX перечня попадает в ту же операцию замены, что и сами тома.
        # Ручные пометки в прежнем перечне сохраняются в общей архивной папке.
        report_docx = dest / f"{_REPORT_NAME}.docx"
        try:
            if file_busy(report_docx):
                raise PermissionError
            prepared = _write_report(project, report, out_dir=stage)
            report["report_docx_key"] = _file_key(prepared)
            report["report_docx"] = str(report_docx)
            publish.append(prepared)
        except PermissionError:
            report["report_error"] = busy_text([report_docx.name])
        except Exception as exc:  # noqa: BLE001 — причины недоступности отчёта передадим в интерфейс
            report["report_error"] = f"«{report_docx.name}»: {str(exc)[:160]}"
        with _ANSWERS_LOCK:
            current = sorted(managed.glob("*.docx")) if local else srcs
            if _source_keys(current) != original or _answers_key(_load_answers(project).get("answers") or []) != revision:
                raise RuntimeError("За время формирования изменились исходные тома или решения по замечаниям. "
                                   "Новые файлы не записаны. Проверьте размещение и сформируйте раздел заново.")
            # Файлы индекса могут смениться без изменений в answers.json и в томах.
            require_current_sources(project, approved, manual_plan=True)
            # Убеждаемся, что для строк без выбора действительно остались
            # только ручные задания. За время сборки база могла появиться.
            from .source_review import missing_basis
            applied = {str(r["number"]) for v in report["volumes"] for r in v.get("rows", [])
                       if r.get("mode") in ("replace", "insert")}
            for a in approved:
                if str(a.get("number")) in applied and (why := missing_basis(a, project)):
                    raise RuntimeError(f"№{a['number']}. {why} Новые файлы не записаны. Повторите проверку.")
            previous = last_report(project)
            if not _publish_volumes(dest, publish, report, previous, project, failed):
                _LAST_WRITTEN[project] = dict(previous, report_error=report["report_error"])
                return [], failed
            _LAST_WRITTEN[project] = report
        return [dest / f.name for f in outputs], failed


def _prepare_volumes(project: str, srcs: list[Path], data: dict, out_dir: Path, dest: Path):
    """Рабочие файлы до проверки, по-прежнему ли эксперт согласен с этой редакцией."""
    _PLAN_PROJECT["name"] = project
    _use_pk_scheme(project)                       # v0.62 (A-10): схема пусковых комплексов объекта
    answers = [a for a in data.get("answers", [])
               if a.get("status") in ("accepted", "edited")]
    _PLAN_PROJECT["all_tv"] = (project, _all_target_tokens(data))   # R-D-07: тома-адресаты всех ответов
    akeys = {str(a.get("number")): _answers_key([a])[1] for a in answers}
    outs: list[Path] = []
    failed: list[str] = []
    plan_failed: list[str] = []                     # v0.62, D-04: тома, которые не открылись (не «файл занят»)
    report: dict = {"at": datetime.now().isoformat(timespec="seconds"), "release_id": uuid4().hex, "volumes": [],
                    "stats": {"replace": 0, "insert": 0, "manual": 0, "skip": 0,
                              "missing": 0, "reserved": 0},
                    # v0.58, Т13в, п.2: отпечаток ответов — сдаточные берут статусы перечня, только если ответы те же
                     "answers_key": _answers_key(answers)[1], "accepted_keys": akeys, "output_keys": {}}
    for si, src in enumerate(srcs):
        mine = _volume_answers(answers, srcs, si, src)
        try:
            doc, plan, ix = _plan_for(src, mine, fresh=True)
        except PermissionError:
            raise
        except Exception as e:  # noqa: BLE001
            from .volume_origin import WorkingCopyError
            from .returned_docx import PreviewOnly
            if isinstance(e, (WorkingCopyError, PreviewOnly)):
                # Пересохранение файла под новым именем не восстанавливает вёрстку.
                # Не меняем ни один документ предыдущего комплекта.
                raise
            failed.append(f"{src.name}: {e}")
            plan_failed.append(src.name)
            report["volumes"].append({"volume": src.name, "error": str(e)[:200], "rows": []})
            print(f"[m5] ПРОПУЩЕН {src.name}: {e}", flush=True)
            continue
        # v0.62, D-04: файл результата тома открыт в Word/Excel/просмотрщике PDF — том целиком пропускается (его
        # прежние файлы остаются как были, без смеси старого и нового), остальные тома и перечень пишутся
        _busy = _volume_busy_files(src, dest)
        if _busy:
            _bmsg = busy_text(_busy)
            failed.append(f"{src.name}: {_bmsg}")
            report["volumes"].append({"volume": src.name, "error": _bmsg, "rows": [], "busy": _busy,
                                      "from_pdf": (src.parent / "_orig" / f"{src.stem}.pdf").exists()})
            print(f"[m5] ПРОПУЩЕН {src.name}: {_bmsg}", flush=True)
            continue
        # ПРАВКИ ПОВЕРХ ОРИГИНАЛЬНОГО PDF — ДО записи docx: PDF-модуль находит место
        # точнее (тестировщик №4), его страницы идут в раздел ручного размещения
        pdf_rep = None
        orig_pdf = src.parent / "_orig" / f"{src.stem}.pdf"
        if orig_pdf.exists():
            try:
                from .pdf_patch import annotate_pdf
                items = _pdf_items(plan, ix)
                pdf_rep = annotate_pdf(orig_pdf, items, out_dir / f"{src.stem}_ПРАВКИ.pdf")
                by_num = {str(r.get("number")): r for r in pdf_rep.get("rows") or []}
                for e in plan:
                    r = by_num.get(str(e["number"]))
                    if r and r.get("no_icon_pages"):
                        e["pdf_note"] = r["note"]
                        if r["status"] != "сводка на стр. 1":
                            e["pdf_page"] = r["page"]
                            e["pdf_sheet"] = _sheet_note(project, src, r["page"])
                    elif r and r.get("page") and r.get("status") != "сводка на стр. 1":
                        e["pdf_page"] = r["page"]
                        e["pdf_sheet"] = _sheet_note(project, src, r["page"])      # v0.62 (A-06): и лист в штампе
                        e["pdf_note"] = ("цитата «было» подсвечена" if r.get("status") == "аннотация" else
                                         "выноска у похожего текста тома" if r.get("status") == "выноска у похожего текста"
                                         else _pdf_label_note(r.get("label")))
                    elif r and r.get("status") == "сводка на стр. 1":
                        # строка без страницы (приёмка Т7: 4 такие строки) — где её искать в PDF
                        e["pdf_note"] = "стр. 1, сводка правок без точного места"
                        if r.get("reason") and r["reason"] not in (e.get("hint") or ""):
                            e["pdf_note"] += ". " + r["reason"]
            except Exception as ex:  # noqa: BLE001
                pdf_rep = {"error": str(ex)[:200]}
                print(f"[m5] {src.name}: PDF-аннотации не удались: {ex}", flush=True)
        from docx import Document as _Doc
        aux = _Doc()
        _a4_like_volume(aux, doc)
        # Шапка и пояснение составляют один абзац. Без правок и приложений
        # файл по-прежнему не создаётся (ниже проверяем число абзацев).
        _h = _manual_paragraph(aux, follow=True)
        _manual_run(_h, f"СЛУЖЕБНЫЙ ДОКУМЕНТ К ТОМУ «{src.stem}»", label=True)
        _manual_run(_h, "В состав тома не входит. Сверьте изменения с оригиналом перед переносом.", line=True)
        if orig_pdf.exists():
            _manual_run(_h, _page_note() + ".", line=True)
        stats = _apply_plan(doc, plan, ix, aux_doc=aux)
        fixes = repair_structure(doc)
        if fixes:
            print(f"[m5] {src.name}: структура починена ({fixes}) — ячейка/рамка "
                  f"заканчивалась таблицей, Word такой файл не открыл бы", flush=True)
        from_pdf = (src.parent / "_orig" / f"{src.stem}.pdf").exists()
        # узел 2: из PDF получается конверсия без рамок и штампов — это РАБОЧАЯ КОПИЯ, а не
        # исправленный том по форме (форму хранит _ПРАВКИ.pdf); из исходного .docx — _КОРР
        out = out_dir / (f"{src.stem}_РАБОЧАЯ_КОПИЯ.docx" if from_pdf else f"{src.stem}_КОРР.docx")
        aux_path = None
        try:
            if from_pdf:
                from .working_copy import mark_pdf_copy
                mark_pdf_copy(doc, orig_pdf)
            doc.save(str(out))
            if len(aux.paragraphs) > 1:
                aux_path = out_dir / f"{src.stem}_РУЧНЫЕ_ПРАВКИ.docx"
                aux.save(str(aux_path))
        except PermissionError as e:
            # v0.62, D-04: файл открыли в Word уже во время записи — понятная ошибка у тома, остальные тома дальше
            _bname = Path(str(getattr(e, "filename", "") or out)).name
            _bmsg = busy_text([_bname])
            failed.append(f"{src.name}: {_bmsg}")
            report["volumes"].append({"volume": src.name, "error": _bmsg, "rows": [], "from_pdf": from_pdf,
                                      "busy": [_bname]})
            print(f"[m5] {src.name}: {_bmsg}", flush=True)
            continue
        outs.append(out)
        # ФИНАЛ-ПРОВЕРКА записанного тома (ТЗ 08.09)
        report["output_keys"][out.name] = _file_key(out)
        if aux_path:
            report["output_keys"][aux_path.name] = _file_key(aux_path)
        rows = _checked_rows(out, plan, aux_path)
        # ревью v0.59b (F21, п.6): отпечаток ОТВЕТА у каждой строки перечня (те же поля, что у answers_key) — чтобы
        # после любого изменения answers.json (правка, галочка, перепроверка без ИИ — она в decisions.jsonl не пишет)
        # volume_statuses_meta видел, КАКИЕ ответы менялись, а не полагался на журнал решений
        for r in rows:
            if str(r.get("number")) in akeys:
                r["answer_key"] = akeys[str(r["number"])]
        for r in rows:
            if r["status"].startswith("✗"):
                report["stats"]["missing"] += 1
        # ЗАМЕНЫ С «⚠» — предупреждение и в PDF (приёмка Т7: у 9 из 9 замен в выносках не было
        # «⚠ ПРОВЕРИТЬ», хотя 4 в перечне шли с «⚠»; эксперт по PDF видел чистую правку). Статусы
        # известны только после записи — PDF пересобирается с ними (страницы те же)
        # v0.58, Т13в, п.1: статус и примечание без повторов (6.3 №1: «та же тема в правке №4» — дважды) и без обрыва
        # посреди слова
        warn_after = {str(r.get("number")): clip_phrases(dedup_reasons(r["status"] + "; " + (r.get("note") or "")), 600)
                      for r in rows if r.get("mode") in ("replace", "insert") and str(r.get("status", "")).startswith("⚠")}
        if warn_after:
            # Т13, п.7: один источник истины — статус строки перечня; примечание Word у внесённой правки с «⚠» берёт
            # его же (было только «изм. по замечанию №N» + «было: …», а в перечне и PDF — «⚠ …»)
            try:
                _comments_status(out, rows)
            except Exception as ex:  # noqa: BLE001
                print(f"[m5] {src.name}: статус в примечания Word не добавлен: {ex}", flush=True)
            # Добавление статуса к примечанию Word пересохраняет весь том.
            # Проверяем именно ту редакцию, которая будет опубликована.
            updated_key = _file_key(out)
            if updated_key != report["output_keys"][out.name]:
                _checked_rows(out, plan, aux_path)
                report["output_keys"][out.name] = updated_key
        if warn_after and orig_pdf.exists() and isinstance(pdf_rep, dict) and not pdf_rep.get("error"):
            try:
                from .pdf_patch import annotate_pdf
                items = _pdf_items(plan, ix, warn_after)
                pdf_rep = annotate_pdf(orig_pdf, items, out_dir / f"{src.stem}_ПРАВКИ.pdf")
                pdf_rep["warned_replacements"] = len(warn_after)
            except Exception as ex:  # noqa: BLE001
                pdf_rep = {"error": str(ex)[:200] or "Не удалось записать предупреждения в PDF."}
                print(f"[m5] {src.name}: предупреждения в PDF не добавлены: {ex}", flush=True)
        for k in ("replace", "insert", "manual", "skip", "reserved"):
            report["stats"][k] += int(stats.get(k, 0))
        if stats.get("forced"):
            report["stats"]["forced"] = report["stats"].get("forced", 0) + int(stats["forced"])
        vol_rep = {"volume": src.name, "output": out.name, "rows": rows, "stats": stats,
                   "aux": (aux_path.name if aux_path else ""), "from_pdf": from_pdf}
        # ПРАВКИ ПОВЕРХ ОРИГИНАЛЬНОГО PDF (v0.55): если том загружали как PDF,
        # оригинал лежит в _orig — кладём подсветки/выноски/закладки в его копию
        if pdf_rep is not None:
            try:
                vol_rep["pdf"] = pdf_rep
                if pdf_rep.get("error"):
                    raise RuntimeError(pdf_rep["error"])
                report["stats"]["pdf_annotated"] = report["stats"].get("pdf_annotated", 0) + vol_rep["pdf"]["placed"]
                report["stats"]["pdf_at_heading"] = report["stats"].get("pdf_at_heading", 0) + vol_rep["pdf"].get("at_heading", 0)
                report["stats"]["pdf_loose"] = report["stats"].get("pdf_loose", 0) + vol_rep["pdf"].get("loose", 0)
                if pdf_rep.get("no_icons"):
                    report["stats"]["pdf_no_icons"] = report["stats"].get("pdf_no_icons", 0) + pdf_rep["no_icons"]
                print(f"[m5] {src.name}: PDF — по месту {vol_rep['pdf']['placed']}, у пункта "
                      f"{vol_rep['pdf'].get('at_heading', 0)}, в сводке {vol_rep['pdf'].get('loose', 0)} "
                      f"из {vol_rep['pdf']['total']}", flush=True)
            except Exception as e:  # noqa: BLE001
                vol_rep["pdf"] = {"error": str(e)[:200]}
                print(f"[m5] {src.name}: PDF-аннотации не удались: {e}", flush=True)
        report["volumes"].append(vol_rep)
        print(f"[m5] {src.name}: замен {stats['replace']}, вставок {stats['insert']}, "
              f"вручную {stats['manual']}, приложений зарезервировано "
              f"{stats.get('reserved', 0)} → {out.name}", flush=True)
    if plan_failed and not outs and len(plan_failed) == len(srcs):
        raise RuntimeError("Ни один том не удалось открыть: " + "; ".join(failed)
                           + ". Откройте файлы в Word и пересохраните как .docx.")
    # v0.62, D-01: тома-адресаты, которых нет среди загруженных, — строкой в ответе записи и в перечне
    report["missing_volumes"] = unloaded_volumes(answers, srcs)
    failed.extend(m["text"] for m in report["missing_volumes"])
    report["unrecognized_files"] = unrecognized_volume_files(answers, srcs)     # проверка R_D, R-D-01/02
    report["warnings"] = [m["text"] for m in report["unrecognized_files"]]
    # v0.62, D-03: перечень пишется через временный файл; сбой записи — в ответ (failed) и в report_error, а не только
    # в консоль (раньше: «✅ Готово», пустая панель и сдаточные без статусов «в томе»)
    return outs, failed, report


# ───────────── v0.62, D-01: тома-адресаты ответов, которых нет среди загруженных ─────────────
def _known_volume_tokens(answers: list[dict]) -> set[str]:
    """Номера томов объекта: тома ЦЕЛЕВОГО раздела в базе (раздел — из настроек, как у ответов: target_section) и
    тома-адресаты ВСЕХ ответов объекта (не только принятых; повторная проверка R_D, R-D-07)."""
    toks: set[str] = set()
    proj = str(_PLAN_PROJECT.get("name") or "")
    if proj:
        try:
            from ..config import load_config
            from ..pipeline.volumes import oos_volumes
            target = str(load_config().get("target_section", "OOS") or "OOS")
            toks |= {str(t) for t in oos_volumes(proj, target)}
        except Exception:  # noqa: BLE001 — без базы — только тома-адресаты ответов
            pass
        _all = _PLAN_PROJECT.get("all_tv")
        if isinstance(_all, tuple) and len(_all) == 2 and _all[0] == proj:
            toks |= set(_all[1])
    from ..pipeline.legacy_destination import effective
    for a in answers or []:
        toks.update(effective(a))
    return toks


def _all_target_tokens(data: dict) -> set[str]:
    """Тома-адресаты всех ответов объекта (принятых, предложенных, отклонённых)."""
    return {str(t).strip() for a in (data or {}).get("answers") or [] if isinstance(a, dict)
            for t in (a.get("target_volumes") or []) if str(t).strip()}


# v0.63: «\s*№?\s*» при «том» + тысячи пробелов без номера перебирал разбиения пробелов (квадратичное время) —
# второй \s* теперь только после знака «№»; находит то же самое
_EXPLICIT_VOL_RX = re.compile(r"том[аеу]?\s*(?:№\s*)?(\d+(?:\.\d+)+)")


def _file_volume_token(src, known: set) -> str:
    """Номер тома файла. Явный «том N.N» в имени засчитывается всегда (повторная проверка R_D, R-D-07); номер без
    слова «том» — только если он есть среди номеров томов объекта (иначе «»: «ООС (ред. 2.1)», «…_от_15.11.2026»)."""
    from ..pipeline.volnum import volume_numbers
    stem = Path(src).stem.lower()
    named = set(volume_numbers(stem.replace("_", " ")))
    t = _src_volume_token(Path(src))
    if named and named != {t}:
        return ""
    return t if t and (t in known or _EXPLICIT_VOL_RX.search(stem)) else ""


@lru_cache(maxsize=256)
def _named_sections(stem: str) -> frozenset[str]:
    """Только явные коды. Номер раздела ПД зависит от вида объекта и редакции."""
    from ..ingest.sections import KEYWORDS, TARGET_SECTIONS, all_sections
    tokens = {word.casefold() for word in re.findall(r"[А-Яа-яЁёA-Za-z]+", stem)
              if word.isupper() or word.casefold() not in {"во", "под", "см", "ос"}}
    codes = set()
    for code, spec in {**all_sections(), **TARGET_SECTIONS}.items():
        names = {code.casefold(), spec["short"].casefold(), *KEYWORDS.get(code, {}).get("tok", ())}
        if names & tokens:
            codes.add(code)
    if "моос" in tokens:
        codes.add("OOS")
    return frozenset(codes)


def _foreign_section(a: dict, src) -> str:
    """Совпадение номера не отменяет явный выбор раздела специалистом."""
    chosen = a.get("destination_choice")
    section = str(chosen.get("section") or "").upper() if isinstance(chosen, dict) else ""
    if not section:
        return ""
    codes = _named_sections(Path(src).stem)
    return section if codes and codes != {section} else ""


def _addr_core(a: dict, known: set) -> list[str]:
    """Тома-адресаты по замечанию: target_volumes; их нет — тома из «где править», если это тома объекта."""
    from ..pipeline.legacy_destination import adjacent_only, effective
    from ..pipeline.volnum import standalone_numbers
    if adjacent_only(a):
        return []
    toks = effective(a)
    if not toks:
        # У старых карточек без замечания и без поля «Том ООС» единственный
        # адрес находится в «Где править». Сохраняем весь перечисленный набор.
        named = standalone_numbers(a.get("edit_location") or "", location=True)
        toks = [t for t in named if t in known or not (a.get("remark") or a.get("oos_volume"))]
    return toks


def _addressed_tokens(a: dict, known: set = frozenset()) -> list[str]:
    """Ранее принятые места могут подсказать адрес только в отсутствие явных адресатов."""
    from ..pipeline.legacy_destination import adjacent_only
    toks = _addr_core(a, known)
    if toks or adjacent_only(a):
        return toks
    for k in list((a.get("placements") or {}).keys()) + list((a.get("force_apply") or {}).keys()
                                                             if isinstance(a.get("force_apply"), dict) else []):
        k = str(k).strip()
        if k and not k.startswith("_") and k != "*" and k not in toks:
            toks.append(k)
    return toks


def unrecognized_volume_files(answers: list[dict], sources: list) -> list[dict]:
    """Файлы без распознанного номера. Правки с явным адресом в них не записываются."""
    known = _known_volume_tokens(answers)
    srcs = [Path(s) for s in sources if s]
    if not known or not srcs:
        return []
    ftok = [_file_volume_token(s, known) for s in srcs]
    free = sorted(known - {t for t in ftok if t})
    out = []
    for s, t in zip(srcs, ftok):
        if t:
            continue
        if len(srcs) == 1:
            text = (f"⚠ номер тома по имени файла «{s.name}» не определён — проверьте назначение правок. "
                    "Укажите номер тома в имени файла и загрузите его повторно.")
        else:
            text = (f"⚠ номер тома не определён по имени файла «{s.name}». Правки с указанным томом в него "
                    f"не внесены. Сверьте титул и укажите номер в имени (например, «том {free[0] if free else '…'}»).")
        out.append({"file": s.name, "text": text})
    return out


def _nums_short(nums: list[str]) -> str:
    """«4, 50, 51, …, 69» → «4, 50–69» (подряд идущие целые номера — диапазоном)."""
    out: list[str] = []
    run: list[int] = []

    def _flush() -> None:
        if run:
            out.append(str(run[0]) if len(run) == 1 else (f"{run[0]}, {run[1]}" if len(run) == 2
                                                          else f"{run[0]}–{run[-1]}"))
            run.clear()
    for n in nums:
        if str(n).isdigit() and (not run or int(n) == run[-1] + 1):
            run.append(int(n))
            continue
        _flush()
        if str(n).isdigit():
            run.append(int(n))
        else:
            out.append(str(n))
    _flush()
    return ", ".join(out)


def unloaded_volumes(answers: list[dict], sources: list) -> list[dict]:
    """Для каждой неразмещённой правки сообщаем причину и действие специалиста."""
    from ..pipeline.legacy_destination import adjacent_only
    known = _known_volume_tokens(answers)
    books = [(_file_volume_token(s, known), Path(s)) for s in sources if s]
    loaded = Counter(t for t, _ in books)
    names = dict(books)
    miss: dict[tuple[str, str], list[str]] = {}
    for a in answers:
        if a.get("status") not in ("accepted", "edited"):
            continue
        toks = [""] if adjacent_only(a) else _addr_core(a, known)
        for t in toks:
            section = _foreign_section(a, names[t]) if t and loaded[t] == 1 else ""
            if t and loaded[t] == 1 and not section:
                continue
            nums = miss.setdefault((t, section), [])
            if str(a.get("number")) not in nums:
                nums.append(str(a.get("number")))

    def _key(t: str) -> tuple:
        return tuple(int(x) if x.isdigit() else 0 for x in t.split("."))
    out = []
    for t, section in sorted(miss, key=lambda pair: _key(pair[0])):
        nums = miss[t, section]
        if section:
            from ..ingest.sections import target_short
            out.append({"volume": t, "numbers": nums, "reason": "foreign_section",
                        "text": f"✗ Для тома {t} выбран раздел {target_short(section)}, а в имени "
                                f"«{names[t].name}» указан другой раздел. Правки №{_nums_short(nums)} не внесены. "
                                "Сверьте титул и загрузите исходный том выбранного раздела."})
            continue
        if not t:
            out.append({"volume": "", "numbers": nums, "reason": "adjacent",
                        "text": f"✗ №{_nums_short(nums)}. Прежний адрес ведёт в смежный раздел. "
                                "Правки не внесены. Откройте «Ответы» → «Выбрать тома» и укажите том ООС."})
            continue
        if loaded[t] > 1:
            out.append({"volume": t, "numbers": nums, "reason": "duplicate",
                        "text": f"✗ том {t} загружен в нескольких экземплярах. Правки №{_nums_short(nums)} "
                                "не внесены. Оставьте для корректировки одну проверенную редакцию тома."})
            continue
        if loaded[""]:
            out.append({"volume": t, "numbers": nums, "reason": "unrecognized",
                        "text": f"✗ том {t} не опознан среди загруженных файлов. Правки №{_nums_short(nums)} "
                                f"не внесены. Сверьте титул и загрузите исходный файл с пометкой «том {t}» в имени."})
            continue
        out.append({"volume": t, "numbers": nums,
                    "text": f"✗ том {t} не загружен — правк{'а' if len(nums) == 1 else 'и'} №{_nums_short(nums)} "
                            f"не внесен{'а' if len(nums) == 1 else 'ы'}, загрузите том; если том загружен под другим "
                            f"именем — переименуйте файл, чтобы в имени было «том {t}»"})
    return out


# ───────────── v0.62, D-03/D-04: запись перечня через временный файл, «файл открыт в другой программе» ─────────────
REPORT_BROKEN_NOTE = ("перечень корректировки томов (КОРР_финал-проверка.json) повреждён — статусы «в томе» не показаны; "
                      "нажмите «Сформировать откорректированный раздел» ещё раз")
_LAST_WRITTEN: dict[str, dict] = {}     # перечень последней записи томов в этом процессе (даже если файл не записан)


def _atomic_save(path: Path, write) -> None:
    """write(tmp) пишет во временный файл рядом, затем os.replace на место: при сбое (нет места, обрыв) прежний файл
    цел; файл открыт в Word — PermissionError, прежний файл цел, временный удаляется."""
    import os
    import tempfile
    import time
    # У параллельных операций одного процесса должны быть разные файлы.
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.stem + ".",
                                     suffix=".tmp" + path.suffix, delete=False) as f:
        tmp = Path(f.name)
    try:
        write(tmp)
        # Windows иногда запрещает замену в момент чтения файла другим
        # процессом. Повторяем только перенос уже подготовленного результата.
        for delay in (.04, .08, .16, .32, .4):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
                time.sleep(delay)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def busy_text(names: list, again: str = "нажмите «Сформировать откорректированный раздел» ещё раз") -> str:
    """Понятная причина для эколога: файл результата открыт в Word/Excel/просмотрщике PDF."""
    names = [str(n) for n in names if str(n)]
    what = ("файл «" + names[0] + "»") if len(names) == 1 else ("файлы «" + "», «".join(names) + "»")
    return (f"{what} открыт{'' if len(names) == 1 else 'ы'} в другой программе (Word, Excel или просмотр PDF) — "
            f"закройте и {again}")


def file_busy(path: Path) -> bool:
    """Файл существует и открыт другой программой без права записи (Word, Excel держат так открытый документ)."""
    try:
        if not Path(path).exists():
            return False
        with open(path, "r+b"):
            return False
    except PermissionError:
        return True
    except OSError:
        return False


def _volume_busy_files(src: Path, out_dir: Path) -> list[str]:
    """Имена файлов результата тома, которые сейчас открыты в другой программе (рабочая копия/_КОРР, ручные правки,
    PDF с правками)."""
    from_pdf = (src.parent / "_orig" / f"{src.stem}.pdf").exists()
    names = [f"{src.stem}_РАБОЧАЯ_КОПИЯ.docx" if from_pdf else f"{src.stem}_КОРР.docx",
             f"{src.stem}_РУЧНЫЕ_ПРАВКИ.docx"] + ([f"{src.stem}_ПРАВКИ.pdf"] if from_pdf else [])
    return [n for n in names if file_busy(out_dir / n)]


def _write_report_safe(project: str, report: dict, failed: list) -> bool:
    """Записать JSON после публикации комплекта. Ошибки обеих частей показать в интерфейсе."""
    errs = [report["report_error"]] if report.get("report_error") else []
    out_dir = project_paths(project)["out"]
    saved = False
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        data = json.dumps(report, ensure_ascii=False, indent=2)
        _atomic_save(out_dir / f"{_REPORT_NAME}.json", lambda t: Path(t).write_text(data, encoding="utf-8"))
        saved = True
    except Exception as e:  # noqa: BLE001
        errs.append(f"«{_REPORT_NAME}.json»: {str(e)[:160]}")
        report["report_error"] = "; ".join(errs)
    if errs:
        msg = "⚠ перечень изменений не записан: " + "; ".join(errs)
        failed.append(msg)
        print(f"[m5] {msg}", flush=True)
    return saved


def last_written_report(project: str) -> dict:
    """Перечень последней записи томов в этом процессе (с report_error, если файл не записался), иначе — с диска."""
    return _LAST_WRITTEN.get(project) or last_report(project)


# ───────────── v0.62 (аудит, C-03): цитата «было» стоит в томе дословно, а место программа не берёт ─────────────
WHOLE_WAS_MAX_LINES = 11          # окно поиска места (_Index.find): не больше 11 строк тома подряд
_TABLE_ROW_START_RX = re.compile(r"^\s*(?:[0-3]\d{3}\s+(?!год|г\.)[^\W\d_]|(?:Итого|ИТОГО|Всего|ВСЕГО)(?![^\W\d_]))")


def _table_line(t: str) -> bool:
    """Строка таблицы, которую нельзя принять за колонтитул: начинается с кода вещества и названия («0301 Азота…»), с
    «Итого» / «Всего» либо содержит код ФККО («4 61 010 01 20 5»)."""
    t = decode_garbled(t or "")
    return bool(_TABLE_ROW_START_RX.match(t) or _FKKO_RX.search(t))


def _ix_norm_joined(ix: "_Index") -> tuple[str, list[int]]:
    """Текст тома без пробелов и знаков одной строкой и начало каждой строки тома в нём (кэш на индексе)."""
    j = getattr(ix, "_norm_joined", None)
    if j is None:
        starts, pos = [], 0
        for t in ix.norm:
            starts.append(pos)
            pos += len(t)
        j = ("".join(ix.norm), starts)
        ix._norm_joined = j
    return j


def _whole_was_reason(ix: "_Index", was: str, long_only: bool = False) -> str:
    """Причина для эксперта, когда цитата «было» стоит в томе ДОСЛОВНО (подряд; без пробелов, знаков и регистра), а
    программа её место не берёт: цитата длиннее окна поиска (в томе из PDF каждая ячейка таблицы — отдельная строка,
    таблица на 40 строк в 11 не помещается) или идёт по строкам, которые повторяются в томе и приняты за колонтитул.
    «» — цитаты целиком в томе нет либо она короткая и без таких строк (тогда причина другая). Одна часть, без «; ».
    long_only — только первая причина (цитата длиннее окна): для проверки уже найденного окна (_unsafe_replace)."""
    wn = _norm(was or "")
    if len(wn) < 40:
        return ""
    joined, starts = _ix_norm_joined(ix)
    pos = joined.find(wn)
    if pos < 0:
        return ""
    import bisect
    i0 = max(0, bisect.bisect_right(starts, pos) - 1)
    i1 = max(i0, bisect.bisect_right(starts, pos + len(wn) - 1) - 1)
    rows = [j for j in range(i0, min(len(ix.norm), i1 + 1)) if ix.norm[j]]
    n = len(rows)
    if n > WHOLE_WAS_MAX_LINES:
        lines = [decode_garbled(ix.text[j]).strip() for j in rows]
        short = sum(1 for l in lines if len(l) < 28)
        numeric = sum(1 for l in lines if re.fullmatch(r"[\d\s.,%+\-–/()*]+", l))
        cells = {ix.cell[j] for j in rows} if getattr(ix, "cell", None) else set()
        if short * 2 >= n or numeric >= 2 or len(cells) > 1:
            return (f"«было» — фрагмент таблицы (ячейки по строкам, строк тома: {n}): цитата в томе есть дословно, но "
                    f"таблицы программа сама не переписывает — внести в таблицу вручную")
        return (f"«было» есть в томе дословно, но занимает строк тома подряд: {n} — программа сама заменяет фрагменты "
                f"не длиннее {WHOLE_WAS_MAX_LINES} строк: сократите «было» до изменяемого места или внесите вручную")
    if not long_only and any(j in getattr(ix, "form", ()) for j in rows):
        return ("Цитата найдена в титуле, оглавлении или поле Word. Автоматическая замена здесь отключена. "
                "Уточните место в основном тексте или внесите правку вручную.")
    if not long_only and any(j in ix.noise for j in rows):
        return ("«было» есть в томе дословно, но часть его строк повторяется в томе пять и более раз (повторяющиеся "
                "заголовки и строки) — по таким строкам программа место не определяет: внести вручную")
    return ""


# ═══════════ v0.62, аудит B (выдуманные реквизиты): номер и дата документа — одной записью; дата акта ═══════════
# B-03: «справка № 7794 от 04.12.2025» подтверждалась номером («№ 7794» есть в ИЭИ) и датой порознь — 04.12.2025 там дата
# ЗАПРОСА № АК-40/12-25 из соседней графы. Теперь номер и дата должны стоять в источнике ОДНОЙ записью («№ N от Д»,
# «от Д № N», между ними — только «от», «г.», «года», «исх.»); иначе сущность «<запись> (дата не подтверждена)»: заглушка
# только на дате, номер остаётся. B-02: у акта (приказ, постановление…) дата — из справочника; если в справочнике у записи
# этого номера даты нет (или она другая), а пары «номер + дата» нет и в источниках — «(дата акта не подтверждена)».
_B_LABEL_RX = re.compile(r"^(.*\S) \((дата не подтверждена|дата акта не подтверждена(?:; название акта не совпадает[^()]*)?"
                         r"|шифр документа не подтверждён[^()]*"
                         # v0.63 (B, п. 1): настоящий номер у другого органа; верный номер акта с чужим названием
                         r"|номер есть в источниках, но у другого органа[^()]*|название акта не совпадает[^()]*"
                         # проверка v0.63 (R63-07): акт назван целиком «нет в источниках», и у того же номера чужое название
                         r"|нет в источниках; название акта не совпадает[^()]*)\)$",
                         re.S)
_B_WS = r"[ \t  \n]*"
_B_DATE = (r"(?:\d{1,2}" + _B_WS + r"\." + _B_WS + r"\d{1,2}" + _B_WS + r"\." + _B_WS + r"(?:19|20)?\d{2}(?!\d)(?![.,]\d)|"
           r"\d{1,2}[ \t  \n]+(?:январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-яё]*"
           r"[ \t  \n]+(?:19|20)\d{2}(?!\d))")
_B_DATE_RX = re.compile(_B_DATE, re.I)
_B_N = r"(?:№|(?<![A-Za-zА-Яа-яЁё])N(?=[ \t  ]*\d))"
_B_NUM = r"[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё/.\-‐‑–]*"
_B_REC_RX = re.compile(
    _B_N + _B_WS + r"(?P<n1>" + _B_NUM + r")" + _B_WS + r"(?:," + _B_WS + r")?от" + _B_WS + r"(?P<d1>" + _B_DATE + r")|"
    r"(?<![А-Яа-яЁёA-Za-z])от" + _B_WS + r"(?P<d2>" + _B_DATE + r")" + _B_WS + r"(?:(?:г\.?|года)" + _B_WS + r")?(?:,"
    + _B_WS + r")?" + _B_N + _B_WS + r"(?P<n2>" + _B_NUM + r")", re.I)
# R_B (R-07, допроверка): предел РАЗНЫХ дорогих проверок сторожа на текст (в генерации — на подраздел): 300, а в
# длинном тексте (больше 20 тыс. знаков — у ответа это уже сбой ИИ) — 100. На примере: см. ИСПРАВЛЕНИЯ.md
_B_MAX_COSTLY, _B_MAX_COSTLY_LONG, _B_LONG_CHARS = 300, 300, 20000   # R_B (3-я проверка): один предел — настоящие длинные тексты расходуют 108–186
B_LONG_LABEL = "реквизиты в части текста не проверены — в тексте слишком много номеров и записей"
B_UNCHECKED_HINT = ("реквизиты «стало» проверены не полностью (в тексте слишком много номеров и записей) — проверить по "
                    "источникам и внести вручную")
_B_SHORTNUM_RX = re.compile(r"\s*(?:№|N(?=\s*\d))")


class _BBudget:
    """R_B (R-07): счётчик РАЗНЫХ дорогих проверок сторожа на один текст (в генерации — на подраздел): номер документа
    «№ …», запись «№ … от …», название, организация, дата и код документа, токен B-01 — каждая ищет по всей базе проекта.
    Повтор той же проверки — из памяти (memo) и в счёт не идёт; обозначения нормативов, статьи, даты законов и коды методик
    считаются без предела (cached). hit — предел сработал: часть реквизитов текста не проверена."""
    __slots__ = ("left", "hit", "memo", "ctx")

    def __init__(self, n: "int | None" = None, chars: int = 0) -> None:
        self.left = n if n is not None else (_B_MAX_COSTLY_LONG if chars > _B_LONG_CHARS else _B_MAX_COSTLY)
        self.hit = False
        self.memo: dict = {}
        self.ctx = None

    def take(self, n: int = 1) -> bool:
        if self.left >= n:
            self.left -= n
            return True
        self.hit = True
        return False

    def cached(self, key, fn) -> bool:
        """Проверка без предела; результат той же проверки — из памяти."""
        r = self.memo.get(key)
        if r is None:
            r = self.memo[key] = bool(fn())
        return r

    def costly(self, key, fn, cost: int = 1) -> "bool | None":
        """Дорогая проверка: из памяти, иначе в счёт предела (cost — за сколько идёт); None — предел исчерпан."""
        r = self.memo.get(key)
        if r is None and self.take(cost):
            r = self.memo[key] = bool(fn())
        return r

_B_HYPH_RX = re.compile(r"(?<=[0-9A-Za-zА-Яа-яЁё])[-‐‑–][ \t]*\n[ \t]*(?=[0-9A-Za-zА-Яа-яЁё])")
_B_MON_GEN = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
              "декабря")


def b_label_split(label: str) -> "tuple[str, str] | None":
    """Метка аудита B «<запись> (<что не подтверждено>)» → (запись, пометка) или None (обычная сущность)."""
    m = _B_LABEL_RX.match(label or "")
    return (m.group(1), m.group(2)) if m else None


def b_defuse_record(rec: str, note: str) -> str:
    """Запись с неподтверждённой датой → та же запись с «____ (уточнить)» вместо даты; шифр — целиком заглушкой."""
    if note.startswith("дата"):
        m = _B_DATE_RX.search(rec)
        if m:
            return rec[:m.start()] + "____ (уточнить)" + rec[m.end():]
    return "____ (уточнить)"


def b_defuse_label(t: str, bl: "tuple[str, str]") -> "str | None":
    """Все вхождения записи метки в тексте t (по границам) → с заглушкой (b_defuse_record); None — записи в тексте нет."""
    rec, note = bl
    rx = _bounded_rx(rec)
    if not rx.search(t or ""):
        return None
    return rx.sub(lambda m: b_defuse_record(m.group(0), note), t)


def _b_dehyph(s: str) -> "tuple[str, list[int]]":
    """Перенос строки после дефиса внутри записи («№ 12-\n34/5-р») снят + карта позиций нового текста в исходный."""
    parts: list[str] = []
    pos: list[int] = []
    i = 0
    for m in _B_HYPH_RX.finditer(s):
        parts.append(s[i:m.start() + 1])
        pos.extend(range(i, m.start() + 1))
        i = m.end()
    parts.append(s[i:])
    pos.extend(range(i, len(s)))
    return "".join(parts), pos


def _b_date_parts(d: str) -> "tuple[int, int, int] | None":
    t = re.sub(r"\s+", " ", (d or "").strip().lower())
    m = re.match(r"(\d{1,2}) ?\. ?(\d{1,2}) ?\. ?(\d{2,4})$", t)
    if m:
        dd, mm, yy = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        m = re.match(r"(\d{1,2}) ([а-яё]+) (\d{4})$", t)
        if not m:
            return None
        w = m.group(2)
        mm = next((i + 1 for i, st in enumerate(_MONTHS) if w.startswith(st) and (st != "ма" or w in ("мая", "май"))), 0)
        dd, yy = int(m.group(1)), m.group(3)
    if len(yy) == 3:
        return None
    y = int(yy) if len(yy) == 4 else (2000 + int(yy) if int(yy) < 50 else 1900 + int(yy))
    if not (1 <= dd <= 31 and 1 <= mm <= 12):
        return None
    return dd, mm, y


def _b_date_forms(p: "tuple[int, int, int]") -> list[str]:
    """Дата словами пула (_tok_norm): «04 12 2025», «4 12 2025», «4 декабря 2025», «04 12 25»…"""
    dd, mm, y = p
    g = _B_MON_GEN[mm - 1]
    out = {f"{dd:02d} {mm:02d} {y}", f"{dd} {mm:02d} {y}", f"{dd:02d} {mm} {y}", f"{dd} {mm} {y}", f"{dd} {g} {y}",
           f"{dd:02d} {g} {y}", f"{dd:02d} {mm:02d} {y % 100:02d}", f"{dd} {mm:02d} {y % 100:02d}"}
    return sorted(out, key=len, reverse=True)


def _b_pair_in(num_t: str, forms: list[str], pool: str, limit: int = 3000) -> bool:
    """В пуле слов (_tok_norm) номер и дата — одной записью: «N от Д», «от Д [г.|года] N» — со словом «от» (номер,
    за которым просто стоит дата, — это соседние графы таблицы-скана: в ИЭИ примера «№ 7795⏎04.12.2025»). Окна у
    каждого вхождения номера — линейно по длине пула."""
    return bool(_b_pair_pos(num_t, forms, pool, limit))    # v0.63: обход вхождений — общий с _b63_other_organ (правила те же)


def _b_reg_items(num: str, dtype: str) -> list:
    """Записи справочника нормативов с тем же номером и тем же видом акта (вид не назван — любые)."""
    try:
        from ..normatives.engine import _registry
        k = _norm_key_cmp(num)
        if not k:
            return []
        out = []
        for it in _registry().values():
            if _norm_key_cmp(str(it.get("id") or "")) != k:
                continue
            have = _doc_type_of(str(it.get("id") or "") + " " + str(it.get("title") or "")[:40])
            if dtype and have and have != dtype:
                continue
            out.append(it)
        return out
    except Exception:  # noqa: BLE001
        return []


# ─────────── v0.63, аудит B: три вида выдумки, которые сторож не называл (пробы 5a, 7c, 11i) ───────────
# (а) Настоящий номер письма/справки, приписанный другому органу: «письмо Управления С-З МТУ Росавиации № пр-05-6132 от
#     08.12.2025» — запись в базе есть, но рядом с ней стоит «Министерство природных ресурсов и экологии Псковской
#     области». Орган, названный перед записью в тексте ИИ, должен найтись рядом с той же записью в источнике (±300
#     знаков, любое её вхождение): по основам слов названия, по семейству (Минприроды = МПР = Министерство природных
#     ресурсов; ЦГМС = УГМС = Росгидромет…), а если отличительных слов нет — по названию места («Себежского»). Не
#     нашёлся, а у записи в источнике назван другой орган — сущность «<запись> (номер есть в источниках, но у другого
#     органа: <орган из источника>)». Орган в тексте не назван или у записи в источнике органа не видно — не судим.
# (б) Верный номер акта с чужим предметом: «Методические рекомендации по нормированию образования отходов (приказ
#     Минприроды России № 273)» — в справочнике приказ № 273 — «Методы расчётов рассеивания выбросов…». Название
#     документа, привязанное к акту («<Название> (… приказ … № N)», «<Название>, утверждённая приказом … № N», «приказом
#     … № N утверждена <Название>»), сверяется с названием записи справочника: ни одного общего значимого слова либо
#     другой вид документа («Методика» против «Порядка») при малом совпадении — сущность «№ N (название акта не
#     совпадает: в справочнике — «…»)». Акта в справочнике нет или название в тексте слишком короткое — не судим.
# (в) Методика без кода: «Методика расчёта выбросов от неорганизованных источников в промышленности строительных
#     материалов» в кавычках — названия нет ни в замечании и источниках ответа, ни в базе проекта, ни в томе, ни в
#     справочнике (слова названия подряд, с пропуском до двух слов; допускаются другой падеж и пропущенное слово) —
#     сущность «название документа «…»» (пометка «[⚠ нет в источниках]»).
_B63_ORG_RX = re.compile(
    r"(?:ООО|ОАО|ЗАО|ПАО|АО|ФГБУ|ФГАУ|ФГБНУ|ФБУ|ФБУЗ|ФГУП|ГУП|МУП|ГБУ|ГКУ|НИИ)[ \t]*[«\"][^»\"\n]{2,80}[»\"]"
    r"|(?<![А-Яа-яЁё])(?:Министерств|Комитет|Управлени|Департамент|Администраци|Инспекци)[а-яё]*"
    r"(?:[ \t]+(?!от[ \t])[А-Яа-яЁё][А-Яа-яЁё\-‑]*){0,8}"
    r"|(?<![А-Яа-яЁё])Федеральн[а-яё]+[ \t]+(?:агентств|служб)[а-яё]*(?:[ \t]+(?!от[ \t])[А-Яа-яЁё][А-Яа-яЁё\-‑]*){0,8}"
    r"|(?<![А-Яа-яЁё])(?:Мин(?:природы|сельхоз|стро|транс|здрав|культуры|экономразвития|промторг|энерго)[а-яё]*|МПР"
    r"|Рос(?:природнадзор|потребнадзор|технадзор|сельхознадзор|рыболовств|гидромет|недр|водресурс|лесхоз|авиаци|реестр"
    r"|имуществ|стандарт|автодор|морречфлот)[а-яё]*|Госком[а-яё]+)(?![А-Яа-яЁё])"
    r"|(?<![А-Яа-яЁёA-Za-z])(?:ЦГМС|УГМС|БВУ|МТУ|МЧС)(?![А-Яа-яЁёA-Za-z])")
_B63_ORG_FORMS = frozenset("ооо оао зао пао ао фгбу фгау фгбну фбу фбуз фгуп гуп муп гбу гку нии".split())
# слова без отличительной силы (первые пять букв): вид органа, уровень, общие слова названий
_B63_ORG_STOP = frozenset("минис комит управ депар админ инспе агент служб федер росси облас район округ город муниц "
                          "посел респу госуд терри межре главн север запад южног восто охран объек окруж среды сфере "
                          "защит надзо".split())
_B63_TOPO_RX = re.compile(r"(?:ск|цк)(?:ого|ой|ий|ая|ое|ому|им|ую|их|ими|ом|ие)$")
_B63_FAM = tuple((k, re.compile(rx)) for k, rx in (
    ("минприроды", r"минприроды|(?<![а-я])мпр(?![а-я])|министерств[а-я]* природных ресурсов"),
    ("росрыболовство", r"росрыболовств|агентств[а-я]* по рыболовству|рыбвод"),
    ("гидромет", r"росгидромет|цгмс|угмс|гидрометеоролог|гидромет"),
    ("росавиация", r"росавиац|воздушного транспорта|(?<![а-я])мту(?![а-я])"),
    ("водресурсы", r"росводресурс|агентств[а-я]* водных ресурсов|(?<![а-я])бву(?![а-я])|бассейнов[а-я]* водн[а-я]* управлени"),
    ("недра", r"роснедр|недропользовани|севзапнедр"),
    ("росприроднадзор", r"росприроднадзор|надзору в сфере природопользования"),
    ("роспотребнадзор", r"роспотребнадзор|защиты прав потребителей|гигиены и эпидемиологии|цгиэ|(?<![а-я])фбуз(?![а-я])"),
    ("окн", r"культурного наследия|(?<![а-я])окн(?![а-я])"),
    ("ветеринария", r"ветеринар"),
    ("мчс", r"(?<![а-я])мчс(?![а-я])|чрезвычайным ситуациям"),
    ("лес", r"рослесхоз|лесного хозяйства|лесничеств|лесхоз"),
    ("минсельхоз", r"минсельхоз|сельского хозяйства"),
    ("минстрой", r"минстро|министерств[а-я]* строительства"),
    ("минтранс", r"минтранс|министерств[а-я]* транспорта"),
    ("минкультуры", r"минкультуры|министерств[а-я]* культуры"),
    ("росреестр", r"росреестр|кадастров[а-я]* палат"),
    ("ростехнадзор", r"ростехнадзор|технологическому и атомному надзору"),
    ("автодор", r"росавтодор|упрдор|автодор"),
    ("минпромторг", r"минпромторг|промышленности и торговли"),
    ("минздрав", r"минздрав|министерств[а-я]* здравоохранения"),
))
# орган рядом с записью в источнике (слова пула: строчные, без знаков) — для подписи пометки
_B63_SRC_ORG_RX = re.compile(
    r"(?<![а-я])(?:(?:федеральн[а-я]+ )?(?:министерств|комитет|управлени|департамент|администраци|агентств|служб|инспекци)[а-я]*"
    r"(?: (?!от |n |г |о |об |на |для |по данным )[а-я][а-я]*){1,8}"
    r"|росгидромет|[а-я]+ цгмс|[а-я]+ [а-я]+ бву|[а-я]+ бву"
    r"|рос(?:природнадзор|потребнадзор|рыболовств|авиаци|недр|водресурс|реестр|технадзор)[а-я]*"
    r"|минприроды(?: россии| рф)?|мпр(?: россии| рф)?)")


_B63_OTHERDOC_RX = re.compile(r"(?<![А-Яа-яЁё])(?:договор|контракт|соглашени|протокол|лицензи|паспорт|свидетельств|разрешени"
                              r"|сертификат|акт(?:а|у|ом|е|ы|ов|ам|ами|ах)?(?![А-Яа-яЁё]))", re.I)


def _b63_org_stems(before: str) -> "tuple[set, set, set]":
    """Орган(ы), названные перед записью в тексте ИИ (в пределах фразы): (отличительные основы слов, названия мест,
    семейства). Пусто — орган не назван."""
    seg = re.split(r"(?<=[.;!?])[ \t]+(?=[А-ЯЁA-Z«\"(])|\n", before or "")[-1]
    mo = list(_B63_ORG_RX.finditer(seg))
    # между органом и записью назван документ другого рода («Администрация … по договору № 12 от …», «ООО «Х» по
    # лицензии № …») — запись не письмо этого органа: в источнике она стоит у сторон договора, сверять орган не с чем
    if not mo or _B63_OTHERDOC_RX.search(seg[mo[-1].end():]):
        return set(), set(), set()
    # Допроверка v0.63 (R2-02): правила «запись — номер запроса, адресат не сверяется» здесь больше нет. Оно было лишним: ложных пометок на
    # настоящих запросах ИЭИ нет и без него (их снимает правило «орган у самой записи» в _b63_other_organ), а слово «запрос /
    # обращение» между органом и записью выключало сверку и там, где запись прямо названа ответом органа («На запрос в
    # Росавиацию получен ответ № …») — из 16 оборотов одного подлога помечалось 8
    ms = [m.group(0) for m in mo]
    txt = " ".join(ms)
    abbr = {x.lower() for x in re.findall(r"(?<![А-Яа-яЁё])[А-ЯЁ]{2,6}(?![а-яё])", txt)}
    prim: set = set()
    sec: set = set()
    for w in _tok_norm(txt).split():
        if w.isdigit() or w in _B63_ORG_FORMS or (len(w) < 5 and w not in abbr):
            continue
        st = w[:5]
        if st in _B63_ORG_STOP:
            continue
        (sec if _B63_TOPO_RX.search(w) and w not in abbr else prim).add(st)
    tn = _tok_norm(txt)
    return prim, sec, {k for k, rx in _B63_FAM if rx.search(tn)}


def _b_pair_pos(num_t: str, forms: list[str], pool: str, limit: int = 3000, many: int = 0) -> list[int]:
    """Места записи «номер + дата» в пуле слов (правила — в _b_pair_in): первое (many = 0) или до many мест."""
    res: list[int] = []
    if not pool or not num_t:
        return res
    alt = "|".join(re.escape(f) for f in forms)
    # «от» бывает приклеено к дате или к номеру («№7⏎от14.11.2023г.» — 70 мест в базе примера: доп. соглашение № 7)
    rx_after = re.compile(r"(?:(?:исх|вх) )?от ?(?:" + alt + r")(?:г|года)?(?= |$)")
    # между датой и номером бывает «за», «исх.», «рег.», «вх.» («На Ваш запрос от 22.08.2022 исх. № 2387», том 3.5.1)
    rx_before = re.compile(r"(?:^| )от ?(?:" + alt + r")(?:г|года)? (?:(?:г|года|n|за|исх|рег|вх) ){0,3}$")
    for pat, glued in ((" " + num_t + " ", False), (" " + num_t + "от", True)):
        i = pool.find(pat)
        n = 0
        while i >= 0 and n < limit:
            j = i + len(pat)
            if glued:
                ok = bool(re.match(r" ?(?:" + alt + r")(?:г|года)?(?= |$)", pool[j: j + 40]))
            else:
                ok = bool(rx_after.match(pool, j) or rx_before.search(pool[max(0, i - 60): i + 1]))
            if ok:
                res.append(i)
                if len(res) >= max(1, many):
                    return res
            i = pool.find(pat, i + 1)
            n += 1
    return res


def _b63_num_pos(num_t: str, pool: str, many: int) -> list[int]:
    """До many мест номера (слова по границам) в пуле слов."""
    res: list[int] = []
    pat = " " + num_t + " "
    i = pool.find(pat) if pool and num_t else -1
    while i >= 0 and len(res) < many:
        res.append(i)
        i = pool.find(pat, i + 1)
    return res


_B63_MANY = 12        # мест записи в одном пуле, по которым судим об органе; больше — запись расхожая, не судим
_B63_GAP_BEFORE, _B63_GAP_AFTER = 200, 60     # орган «у самой записи» в источнике: знаков между ними (и ни одной цифры)


def _b63_other_organ(before: str, num_t: str, forms: "list[str] | None", pools: tuple) -> str:
    """(а) Запись «номер + дата» (forms = None — номер без даты) в источниках есть. Орган, названный перед ней в тексте
    ИИ (before), рядом с записью в источнике не назван, а назван другой → этот другой орган (словами пула); иначе «»
    (орган в тексте не назван, совпадает, у записи в источнике органа не видно или запись расхожая)."""
    prim, sec, fam = _b63_org_stems(before)
    if not (prim or sec or fam):
        return ""
    wins: list[tuple[str, str]] = []
    for pl in pools:
        if not pl:
            continue
        ps = _b_pair_pos(num_t, forms, pl, many=_B63_MANY + 1) if forms is not None else _b63_num_pos(num_t, pl, _B63_MANY + 1)
        if len(ps) > _B63_MANY:
            return ""                         # запись встречается слишком часто — все места не просмотреть: не судим
        for i in ps:
            wins.append((pl[max(0, i - 300): i + 1], pl[i: i + len(num_t) + 160]))
    if not wins:
        return ""
    fam_rx = [rx for k, rx in _B63_FAM if k in fam]
    for wb, wa in wins:
        w = wb + wa
        if any((" " + st) in w for st in (prim or (() if fam else sec))) or any(rx.search(w) for rx in fam_rx):
            return ""                         # тот же орган (основа слова названия или то же семейство)
    # Проверка v0.63 (R63-01): другой орган называется, только если в источнике он стоит У САМОЙ записи — между ним и
    # записью нет цифр (чужого номера, даты, номера строки таблицы) и не больше 200 знаков (после записи — 60). В таблице
    # запросов ИЭИ примера («№ п/п | № запроса от даты | что запрошено | орган | № ответа») перед «№ АК-40/12-25 от
    # 04.12.2025» стоят орган и номер ответа ПРЕДЫДУЩЕЙ строки («…Управление С-З МТУ Росавиации № 13227/СЗМТУ от
    # 23.12.2025 г. 8.»), а свой адресат — дальше окна: настоящий запрос в ЦГМС помечался «у другого органа: …
    # Росавиации» (12 ложных пометок на 10 настоящих запросах). Своя дата записи («от Д № N» перед номером, «№ N от Д»
    # за ним) — часть записи. Органа у самой записи не видно — не судим: ложная пометка хуже пропуска
    alt = "|".join(re.escape(f) for f in forms) if forms else ""
    for wb, wa in wins:
        if alt:
            mo = re.search(r"(?:^| )от ?(?:" + alt + r")(?:г|года)? (?:(?:г|года|n|за|исх|рег|вх) ){0,3}$", wb[-70:])
            if mo:
                wb = wb[: len(wb) - (len(wb[-70:]) - mo.start())] + " "
        ms = [m for m in _B63_SRC_ORG_RX.finditer(wb)
              if len(wb) - m.end() <= _B63_GAP_BEFORE and not re.search(r"\d", wb[m.end():])]
        if ms:
            return re.sub(r"[()«»\"]", "", ms[-1].group(0)).strip()[:100]
        tail = wa[len(num_t) + 1:]
        if alt:
            mo = re.match(r" ?(?:(?:исх|вх) )?от ?(?:" + alt + r")(?:г(?= )| года)?", tail)
            if mo:
                tail = tail[mo.end():]
        m = _B63_SRC_ORG_RX.search(tail)
        if m and m.start() <= _B63_GAP_AFTER and not re.search(r"\d", tail[:m.start()]):
            return re.sub(r"[()«»\"]", "", m.group(0)).strip()[:100]
    return ""


# (б) название документа, привязанное к акту
_B63_NAME_HEAD = (r"(?:(?:Временн|Отраслев|Типов|Унифицированн)[а-яё]+[ \t]+)?(?:Методик[а-яё]*|Методическ[а-яё]+[ \t]+(?:рекомендаци"
                  r"|указани|пособи)[а-яё]+|Рекомендаци[а-яё]+|Руководств[а-яё]+|Инструкци[а-яё]+|Правил[а-яё]*|Порядк[а-яё]*"
                  r"|Порядок|Положени[а-яё]+|Критери[а-яё]+|Перечн[а-яё]+|Перечень)")
_B63_NAME_HEAD_RX = re.compile(r"(?<![А-Яа-яЁё])" + _B63_NAME_HEAD + r"(?![а-яё])", re.I)
_B63_UTV_RX = re.compile(r",?[ \t]*(?:утв\.|утвержд[её]нн[а-яё]+)[ \t]", re.I)
_B63_NAME_AFTER_RX = re.compile(
    r"\s*(?:от\s+\d{1,2}[.\s][\w.]{1,12}\s*\d{2,4}\s*(?:г\.?|года)?\s*)?(?:\([^()\n]{0,60}\)\s*)?"
    r"(?:утвержден[аыо]?\s+|Об\s+утверждении\s+)(" + _B63_NAME_HEAD + r"[^.;:()«»\"\n]{8,200})", re.I)
_B63_NAME_STOP = frozenset("утвер метод реком указа прави поряд полож крите переч инстр руков требо расче опред разра устан "
                           "прове росси федер приме также котор далее време отрас типов унифи пособ".split())
_B63_KINDS = (("методы", r"метод(?:ы|ов|ам|ами|ах)(?![а-я])"), ("рекомендации", r"рекомендаци"), ("указания", r"указани"),
              ("пособие", r"пособи"), ("методика", r"методик"), ("руководство", r"руководств"), ("инструкция", r"инструкци"),
              ("правила", r"правил"), ("порядок", r"поряд(?:ок|к)"), ("положение", r"положени"), ("критерии", r"критери"),
              ("перечень", r"переч(?:ень|н)"), ("нормативы", r"норматив"), ("требования", r"требовани"))


def _b63_stems(text: str) -> set:
    return {w[:5] for w in _tok_norm(text).split() if len(w) >= 5 and not w.isdigit() and w[:5] not in _B63_NAME_STOP}


def _b63_kind(text: str) -> str:
    """Вид документа по первым словам названия («Об утверждении Порядка…» → порядок; «О ставках платы…» → «»)."""
    t = re.sub(r"^\s*об утверждении\s+", "", (text or "").lower().replace("ё", "е"))[:60]
    best, pos = "", 61
    for k, rx in _B63_KINDS:
        m = re.search(r"(?<![а-я])" + rx, t)
        if m and m.start() < pos and m.start() <= 25:
            best, pos = k, m.start()
    return best


def _b63_title_differs(name: str, title: str) -> bool:
    """Название из текста и название записи справочника — о разном: значимых слов в названии из текста не меньше двух и
    ни одно не встречается в названии справочника, либо вид документа другой, а общих слов меньше половины."""
    dn, dt = _b63_stems(name), _b63_stems(title)
    if len(dn) < 2 or not dt:
        return False
    ov = len(dn & dt)
    if ov == 0:
        return True
    kn, kt = _b63_kind(name), _b63_kind(title)
    return bool(kn and kt and kn != kt and ov / len(dn) < 0.5)


def _b63_name_before(before: str) -> str:
    """«<Название> (… приказ … № N)» или «<Название>, утверждённая приказом … № N» → название (от слова «Методика /
    Рекомендации / Правила / Порядок…» до связки, без знаков конца фразы внутри) или «»."""
    region = ""
    i_par = before.rfind("(")
    if i_par >= 0 and ")" not in before[i_par:]:
        region = before[:i_par]
    else:
        mu = None
        for mu in _B63_UTV_RX.finditer(before):
            pass
        if mu is not None and not re.search(r"[;()\n]|\.[ \t]+[А-ЯЁ]", before[mu.end():]):
            region = before[:mu.start()]
    hs = list(_B63_NAME_HEAD_RX.finditer(region))
    if not hs:
        return ""
    name = region[hs[-1].start():].strip(" ,\t")
    if name[-1:] in ("»", '"') and region[max(0, hs[-1].start() - 1): hs[-1].start()] in ("«", '"'):
        name = name[:-1].strip()              # название в кавычках: «Методике …», утверждённой приказом … № N
    if re.search(r"[.;:()«»\"\n]", name) or not 12 <= len(name) <= 240:
        return ""
    return name


# название акта в кавычках сразу после номера (и даты): «приказ … № N [от Д] «Об утверждении …»»
_B63_NAME_QUOTED_RX = re.compile(
    r"[ \t]*(?:от[ \t]+\d{1,2}[.\s][\w.]{1,12}[ \t]*\d{2,4}[ \t]*(?:г\.?|года)?[ \t]*)?,?[ \t]*[«\"]([^«»\"\n]{12,300})[»\"]", re.I)


def _b63_item_num(it) -> str:
    """Номер записи справочника: «Приказ Минприроды России № 273» → «273», «Федеральный закон № 52-ФЗ «О животном
    мире»» → «52фз» (без знаков — для сравнения с номером из текста)."""
    m = re.match(r"\s*([0-9a-zа-яё/\-‐‑–]+)", str(it.get("id") or "").lower().rsplit("№", 1)[-1])
    return re.sub(r"[\W_]", "", m.group(1)) if m else ""


def _b63_title_mismatches(s: str) -> list[tuple[int, int, str, str]]:
    """(б) → [(начало «№», конец номера, название из текста, название из справочника)] — акты, у которых название,
    привязанное к ним в тексте, не совпадает с названием ни одной подходящей записи справочника."""
    res: list[tuple[int, int, str, str]] = []
    if not s or "№" not in s and "N" not in s:
        return res
    t = _cmp_chars(s)
    for m in _B_ACTNUM_RX.finditer(t):
        num = m.group(1).rstrip(".-‐‑–/")
        before = t[max(0, m.start() - 330): m.start()]
        if not _norm_type_before(before[-150:]):
            continue
        name = _b63_name_before(before)
        if not name:
            ma = _B63_NAME_AFTER_RX.match(t, m.end(), min(len(t), m.end() + 320))
            name = ma.group(1).strip(" ,") if ma else ""
        if not name:
            mq = _B63_NAME_QUOTED_RX.match(t, m.end(), min(len(t), m.end() + 420))
            name = mq.group(1).strip() if mq else ""
        if not name:
            continue
        nk = re.sub(r"[\W_]", "", num.lower())
        _same = [it for it in _b_reg_items(num, _doc_type_of(before[-150:] + " № " + num))
                 if str(it.get("title") or "").strip() and nk == _b63_item_num(it)]
        # тот же ли это акт: номера актов повторяются каждый год («№ 52-ФЗ» 1995 г. «О животном мире» и 1999 г. «О санитарно-
        # эпидемиологическом благополучии населения» — оба настоящие). Дата в тексте другого года, чем у записи
        # справочника, — другой акт (дату и номер сверяют свои проверки); закон без даты — не судим
        d = _b_act_date(before, t[m.end(): m.end() + 40])
        law = bool(re.fullmatch(r"\d{1,3}[-‐‑–]?ФЗ", num, re.I))
        # Проверка v0.63 (R63-02): номера приказов и постановлений повторяются у разных органов — акт справочника узнаётся
        # ТОЛЬКО по федеральному органу, названному перед номером (_b_act_organ: список v0.62, «Правительство» без «РФ»,
        # министерство области, территориальное управление — региональные). «Приказ № 194», «приказ директора ООО … № 273»,
        # «решение Собрания депутатов № 87», «постановление Правительства Санкт-Петербурга № 913», «приказ Министерства
        # природных ресурсов и экологии Псковской области № 273» — не акты справочника: орган не назван или не тот — не
        # судим. «Правительства от <дата записи справочника> № N» — как в п. 4. Закон узнаётся по номеру и году
        if law:
            items = _same
        else:
            okey = _b_act_organ(before)
            items = [it for it in _same if okey and _b_organ_ok(okey, it)]
            if not items and okey == "регион" and d and _B_GOV_BARE_RX.search(before[-120:]):
                items = [it for it in _same if str(it.get("date") or "") == d and _b_item_organ(it) == "правительство"]
        items = [it for it in items
                 if (d[-4:] == str(it.get("date"))[-4:] if d and it.get("date") else not law)]
        if items and all(_b63_title_differs(name, str(it.get("title"))) for it in items):
            res.append((m.start(), m.start(1) + len(num), name, str(items[0].get("title"))))
    return res


def _b63_title_note(title: str) -> str:
    tt = re.sub(r"\s+", " ", re.sub(r"[()«»\"]", "", title)).strip()
    tt = tt if len(tt) <= 110 else tt[:110].rsplit(" ", 1)[0] + "…"
    return f"название акта не совпадает: в справочнике — «{tt}»"


def _b63_titles_into(s: str, tm: list, res: list) -> list:
    """(б) Сущности «название акта не совпадает» — в список; у записи, уже названной «дата акта не подтверждена», — одной
    меткой с обеими причинами (у одной записи в тексте стоит одна пометка)."""
    out = list(res)
    for a, b, _name, title in tm:
        rec = s[a:b].strip()
        num_t = _tok_norm(rec).strip()
        note = _b63_title_note(title)
        merged = False
        for i, x in enumerate(out):
            bl = b_label_split(x)
            if bl and bl[1].startswith("дата акта не подтверждена") and (" " + num_t + " ") in _tok_norm(bl[0]):
                if bl[1] == "дата акта не подтверждена":
                    out[i] = f"{bl[0]} (дата акта не подтверждена; {note})"
                merged = True
                break
            if bl and bl[1].startswith("нет в источниках; название акта") and (" " + num_t + " ") in _tok_norm(bl[0]):
                merged = True
                break
        if not merged:
            # проверка v0.63 (R63-07): тот же акт сторож уже назвал целиком («Приказ Минприроды России от 05.09.2017
            # № 273» — нет в источниках, Пример №75): один реквизит — одна сущность с обеими причинами. Раньше их было две,
            # и карточка печатала один приказ в двух строках с противоположным смыслом («возможна выдумка ИИ» и «реквизит
            # настоящий, но приписан не тому»)
            num_rx = re.compile(r"(?:№|N)\s*" + re.escape(rec.lstrip("№N").strip()) + r"(?![0-9A-Za-zА-Яа-яЁё]|[/\-‐‑–.][0-9A-Za-zА-Яа-яЁё])")
            for i, x in enumerate(out):
                if b_label_split(x) or x.startswith(("название документа", "дата закона")):
                    continue
                mx = num_rx.search(x)
                if mx and (mx.start() == len(x) - len(x.lstrip()) or _norm_type_before(x[:mx.start()])):
                    out[i] = f"{x} (нет в источниках; {note})"
                    merged = True
                    break
        if not merged and f"{rec} ({note})" not in out:
            out.append(f"{rec} ({note})")
    return out


# (в) названная методика / рекомендации / руководство (в кавычках), которых нет в источниках
_B63_MTITLE_RX = re.compile(
    r"[«\"]((?:(?:Временн|Отраслев|Типов|Унифицированн)[а-яё]+[ \t]+)?(?:Методик[а-яё]*|Методическ[а-яё]+[ \t]+(?:рекомендаци"
    r"|указани|пособи)[а-яё]+|Рекомендаци[а-яё]+|Руководств[а-яё]+|Инструкци[а-яё]+|Пособи[а-яё]+)[ \t][^«»\"\n]{12,240})[»\"]",
    re.I)
_B63_MHEAD = frozenset("време отрас типов унифи метод реком указа пособ руков инстр".split())
# слово ссылки сразу перед кавычкой; слово-заголовок перед кавычкой (с номером: «Таблица 4.2 «…»»); выходные данные после
_B63_MREF_BEFORE_RX = re.compile(
    r"(?<![А-Яа-яЁё])(?:по|согласно|в[ \t]+соответствии[ \t]+с|на[ \t]+основании|с[ \t]+уч[её]том|руководствуясь|из|в|во|см\.?"
    r"|использован[аоы]?|использовал[аои]сь|применен[аоы]?|применён|применял[аои]сь|применя[ею]тся|приведен[аоы]?[ \t]+в"
    r"|изложен[аоы]?[ \t]+в)[ \t]*$", re.I)
_B63_MSTRUCT_BEFORE_RX = re.compile(
    r"(?<![А-Яа-яЁё])(?:(?:таблиц|раздел|подраздел|приложени|глав|рисун|граф|столб|строк|заголов|наименовани"
    r"|названи)[а-яё]*|(?:табл|разд|подразд|прил|рис)\.)[ \t]*(?:(?:№[ \t]*)?\d{1,3}(?:\.\d{1,3}){0,4}[ \t]*)?$", re.I)
# (номер — без точки в конце: «…Том 6.1, приложение 4.2. «Методическое пособие…», СПб, 2012» — точка закрыла прошлую фразу,
# кавычка — уже новая ссылка, а не название приложения)
# слово-пункт: у пункта, абзаца, статьи, формулы своего названия в кавычках не бывает — «п. 3.2 «Методики …»» — пункт
# документа (в отличие от «таблица 5 «Методики расчёта, применённые в проекте»» — название таблицы)
_B63_MCLAUSE_BEFORE_RX = re.compile(
    r"(?<![А-Яа-яЁё])(?:(?:пункт|подпункт|абзац|стать|формул)[а-яё]*|(?:пп|п|ст)\.)[ \t]*(?:(?:№[ \t]*)?\d{1,3}(?:\.\d{1,3}){0,4}[ \t]*)?$",
    re.I)
# название — подлежащее («…» применена для расчёта) и название в скобках сразу за фразой («расчётным методом («…»)»)
_B63_MREF_AFTER_RX = re.compile(
    r"[ \t]*(?:применен[аоы]?|применён|применял[аои]сь|применя[ею]тся|использован[аоы]?|использовал[аои]сь|использу[ею]тся)"
    r"(?![а-яё])", re.I)
_B63_MBIBLIO_AFTER_RX = re.compile(r"[ \t]*[,(][^«»()\n]{0,60}?(?:19|20)\d{2}(?!\d)")
# Допроверка v0.63 (R2-01): ссылку на документ от заголовка и цитаты отличает ПАДЕЖ первого слова названия.
# Именительный («Методика…», «Инструкция…», «Рекомендации…») — заголовок или цитата, пока перед кавычкой нет слова ссылки
# или слова-рода документа («по методике «Методика…»», «документ «…»», «принята «…»»), а после — выходных данных.
# Косвенный («Методического пособия…», «Методике…», «Рекомендациями…») — название встроено во фразу: это ссылка на документ
# и после «раздела 2.2.2», «п. 3.2», «таблице 5», «с использованием», «по формулам», «требованиями» — кроме цитаты («что
# «…»», двоеточие, тире) и слов о самом документе («отсутствие», «разработка»). Формы, где именительный множественного
# совпадает с родительным единственного («Методики», «Инструкции», «Руководства», «Пособия»), после слова-заголовка не
# судятся: «раздел 5 «Инструкции по …»» — и раздел документа, и заголовок раздела
_B63_MNOM_RX = re.compile(
    r"(?:(?:Временн|Отраслев|Типов|Унифицированн)(?:ая|ое|ые)[ \t]+)?(?:Методика|Методическое[ \t]+пособие"
    r"|Методические[ \t]+(?:рекомендации|указания)|Рекомендации|Руководство|Инструкция|Пособие)(?![а-яё])", re.I)
_B63_MAMBIG_RX = re.compile(r"(?:Методики|Инструкции|Руководства|Пособия)(?![а-яё])", re.I)
_B63_MDOC_BEFORE_RX = re.compile(
    r"(?<![А-Яа-яЁё])(?:методик[а-яё]*|методическ[а-яё]+[ \t]+(?:пособи|рекомендаци|указани)[а-яё]+|документ[а-яё]*"
    r"|принят[аоы]?)[ \t]*(?::[ \t]*)?$", re.I)
_B63_MQUOTE_BEFORE_RX = re.compile(
    r"(?:(?<![А-Яа-яЁё])(?:что|слов[а-яё]*|фраз[а-яё]*|текст[а-яё]*|формулировк[а-яё]*|запис[а-яё]*|отсутств[а-яё]*"
    r"|наличи[а-яё]*|разработ[а-яё]*|составлени[а-яё]*|подготовк[а-яё]*)|[:—–])[ \t]*$", re.I)


_B63_SCAN_FAST, _B63_SCAN_EXTRA = 1500, 120000
_B63_MAX_TITLES = 60      # названий методик без источника на один текст; больше — текст сбойный (круг 4, R3-03)


def _b63_title_known(content: list[str], span: int, pools: tuple, budget: "_BBudget") -> bool:
    """Название (значимые слова по порядку) есть в одном из пулов слов: вокруг вхождения одного из трёх самых длинных
    слов названия не меньше 70 % соседних пар слов названия стоят в том же порядке (между ними — до двух слов; окончания
    слов не сравниваются — другой падеж и пропущенное слово допускаются).
    Сначала первые 1500 мест каждого слова; слово встречается чаще (в базе примера «автомобильн…» — 8,7 тыс. мест,
    «строительн…» — 3,9 тыс.) — досматриваются остальные места из общего на текст запаса (120 тыс. мест). Запас исчерпан (сбойный
    текст с сотнями названий) — названия НЕ считаются выдуманными: выставляется budget.hit («реквизиты в части текста не
    проверены», правка — только вручную), ложной пометки из-за предела нет."""
    stems = [w[:max(5, len(w) - 3)] for w in content]
    pairs = [re.compile(" " + re.escape(a) + r"[0-9a-zа-я]*(?: [0-9a-zа-я]+){0,2} " + re.escape(b))
             for a, b in zip(stems, stems[1:])]
    need = max(2, int(0.7 * len(pairs) + 0.999))
    ancs = [" " + x for x in sorted(set(stems), key=len, reverse=True)[:3]]
    # проверка v0.63 (R63-06): конец названия отличает одну методику от другой — последняя пара слов должна найтись
    # обязательно («Методика расчёта выбросов загрязняющих веществ в атмосферу при бурении» — начало настоящее, 4 пары из
    # 5 есть в базе у других методик, а «…атмосферу при бурении» нет нигде: раньше порог 70 % пропускал такую выдумку)
    last = pairs[-1]

    def scan(pl: str, pat: str, i: int, limit: int) -> "tuple[bool, int, int]":
        n = 0
        while i >= 0 and n < limit:
            w = pl[max(0, i - span): i + span]
            if last.search(w) and sum(1 for rx in pairs if rx.search(w)) >= need:
                return True, i, n
            i = pl.find(pat, i + 1)
            n += 1
        return False, i, n

    rest: list = []
    for pl in pools:
        if not pl:
            continue
        for pat in ancs:
            ok, i, _n = scan(pl, pat, pl.find(pat), _B63_SCAN_FAST)
            if ok:
                return True
            if i >= 0:
                rest.append((pl, pat, i))
    for pl, pat, i in rest:
        left = budget.memo.get("_b63_scan", _B63_SCAN_EXTRA)
        ok, i, n = scan(pl, pat, i, left)
        budget.memo["_b63_scan"] = left - n
        if ok:
            return True
        if i >= 0:
            budget.hit = True                 # всех мест не просмотреть — не судим, текст проверен не полностью
            return True
    return False


def _b63_method_titles(s: str, pools: tuple, out: list, budget: "_BBudget") -> list:
    """(в) Названия методик / рекомендаций / руководств в кавычках, которых нет ни в одном из пулов (замечание и
    источники, база проекта, том, справочник), → «название документа «…»»."""
    res = list(out)
    for m in _B63_MTITLE_RX.finditer(s or ""):
        # проверка v0.63 (R63-06): судим только ССЫЛКУ на документ — кавычки после предлога или слова ссылки («по
        # «Методике…»», «согласно «Методическим рекомендациям…»», «использовано «Методическое пособие…»») либо с выходными
        # данными после («…» (М., 1999)). Заголовок («Таблица «Методика и результаты расчёта выбросов»», «подраздел
        # «Инструкция по действиям персонала…»») и цитата («указано: «Методика расчёта … не приведена»») — не название
        # документа: раньше они получали «[⚠ нет в источниках]» и уводили правку вручную
        before = s[max(0, m.start() - 60): m.start()]
        # Допроверка v0.63 (R2-01): правило круга 2 («только после слова ссылки») пропускало обычные обороты: из 30
        # оборотов ссылки на выдуманную методику помечалось 9, а в ответах примера 11 ссылок из 16 — «в соответствии с
        # разделом 2.2.2 «Методического пособия…»» — шли как заголовок и с базой не сверялись. Теперь — по падежу (см. выше)
        struct = _B63_MSTRUCT_BEFORE_RX.search(before)
        clause = _B63_MCLAUSE_BEFORE_RX.search(before)
        ref = _B63_MREF_BEFORE_RX.search(before) or _B63_MBIBLIO_AFTER_RX.match(s, m.end(), m.end() + 80) \
            or (_B63_MREF_AFTER_RX.match(s, m.end(), m.end() + 30) and not _B63_MQUOTE_BEFORE_RX.search(before)) \
            or (before.rstrip()[-1:] in ("(", "[") and s[m.end(): m.end() + 1] in (")", "]"))
        if _B63_MNOM_RX.match(m.group(1)) or (struct and _B63_MAMBIG_RX.match(m.group(1))):
            if struct or clause or not (ref or _B63_MDOC_BEFORE_RX.search(before)):
                continue                      # заголовок или цитата в именительном падеже
        elif not ref and _B63_MQUOTE_BEFORE_RX.search(before):
            continue                          # цитата с косвенного падежа («написал, что «Инструкции по … в томе нет»»)
        title = m.group(1).strip()
        words = _tok_norm(title).split()
        k = 0
        while k < len(words) and k < 3 and words[k][:5] in _B63_MHEAD:
            k += 1
        content = [w for w in words[k:] if len(w) >= 4 and not w.isdigit()]
        lab = f"название документа «{title[:70]}»"
        if len(content) < 3 or lab in res:
            continue
        if budget.memo.get("_b63_scan", 1) <= 0:
            budget.hit = True                 # запас досмотра исчерпан (сбойный текст): остальные названия не проверяются,
            break                             # текст помечается «реквизиты в части текста не проверены» — правка вручную
        span = len(" ".join(words)) + 80
        if budget.costly(("mtitle", " ".join(content)), lambda: _b63_title_known(content, span, pools, budget)) is False:
            res.append(lab)
            # круг 4 (R3-03): названия, которые отличаются только цифрами («…пособия … номер 17», «… номер 18»), сверяются
            # одной проверкой (ключ — слова без цифр), и предел дорогих проверок их не ограничивал: сбойный текст в 240
            # тыс. знаков давал 1098 сущностей, а карточка и сдаточные растут как «сущности × длина текста». Больше
            # _B63_MAX_TITLES названий без источника в одном тексте — текст сбойный: «реквизиты в части текста не
            # проверены», правка только вручную (как при любом другом пределе сторожа)
            if len(res) - len(out) >= _B63_MAX_TITLES:
                budget.hit = True
                break
    return res


_B63_DOCNUM_RX = re.compile(_B_N + _B_WS + r"(" + _B_NUM + r")")      # «№ пр-05-6132», «№ 13227/СЗМТУ» — как в записи с датой


def _b63_bare_numbers(s: str, s2: str, pos: list, res: list, rec_spans: list, pools_d: tuple, budget: "_BBudget") -> list:
    """(а) Номер документа проекта БЕЗ даты («письмо Росавиации № пр-05-6132»), который в источниках есть: тот же вопрос
    об органе, что у записи с датой. Только отличимые номера (от 5 знаков, с буквой или составные «60/01/179»): короткий
    номер из одних цифр стоит в базе у многих документов. Номер акта и номер, уже названный сторожем, не берутся."""
    out = list(res)
    covered = " " + " ".join(_tok_norm(x).strip() for x in out) + " "
    seen: set = set()
    for m in _B63_DOCNUM_RX.finditer(s2):
        if any(a <= m.start() < b for a, b in rec_spans):
            continue                             # запись с датой — проверена выше
        num = m.group(1).rstrip(".-‐‑–/")
        if len(re.sub(r"[\W_]", "", num)) < 5 or not re.search(r"\d", num) \
                or not re.search(r"[A-Za-zА-Яа-яЁё]|\d[/\-‐‑–]\d", num) or re.fullmatch(r"\d{1,3}[-‐‑–]?ФЗ", num, re.I):
            continue
        before = s2[max(0, m.start() - 170): m.start()]
        num_t = _tok_norm(num).strip()
        if not num_t or num_t in seen or " " + num_t + " " in covered or _norm_type_before(before[-90:]):
            continue
        if not any(_b63_org_stems(before)):
            continue                             # орган перед номером не назван — сверять нечего
        if not budget.take():
            break
        seen.add(num_t)
        org = _b63_other_organ(before, num_t, None, pools_d)
        if org:
            rec = s[pos[m.start()]: pos[m.start(1) + len(num) - 1] + 1].strip()
            lab = f"{rec} (номер есть в источниках, но у другого органа: {org})"
            if lab not in out:
                out.append(lab)
    return out


def _b_more(s: str, pools: tuple, pools_req: tuple, out: list, raws_req: tuple = (),
            budget: "_BBudget | None" = None) -> list:
    """Дополнительные сущности аудита B к списку сторожа новизны (_novel_entities): записи «номер + дата» (B-02, B-03),
    затем реквизиты, которых прежние правила не видели (B-01, _b_tokens)."""
    if not s:
        return out
    s2, pos = _b_dehyph(s)
    # небольшой исходный текст источников (замечание, переданный текст базы) — тоже словами: пул и текст бывают разные
    _raw_t = tuple(_tok_norm(r) for r in (raws_req or ()) if r and len(r) < 200000)
    pools_a = pools + _raw_t[:2]
    pools_d = pools_req + _raw_t
    budget = budget if budget is not None else _BBudget(chars=len(s))
    out = _b_tokens(s, s2, pos, pools, pools_req, out, budget, raws_req)
    out = _b_famtitles(s, pools_req, out)                  # B-08: «СП 51.13330.2011 «Строительная климатология»»
    out = _b_shifr(s, pools, pools_req, out)               # B-07: шифр документа = имя файла базы, а в документе другой
    # v0.63 (B, п. 1в): методика / рекомендации в кавычках, которых нет в источниках, базе, томе и справочнике
    out = _b63_method_titles(s, pools_req + _raw_t + (_b_reg_pool(),), out, budget)
    _tm = _b63_title_mismatches(s)                         # v0.63 (B, п. 1б): верный номер акта с чужим названием
    if not re.search(r"от", s, re.I):
        return _b63_titles_into(s, _tm, _b63_bare_numbers(s, s2, pos, out, [], pools_d, budget))
    covered = " " + " ".join(_tok_norm(x).strip() for x in out) + " "
    res = list(out)
    seen: set = set()
    rec_spans: list = []                      # места записей «номер + дата» — номера без даты проверяются после них
    for m in _B_REC_RX.finditer(s2):
        rec_spans.append((m.start(), m.end()))
        # R_B (R-07): сбойный ответ ИИ с тысячами записей — повторы один раз, разные — из общего счётчика дорогих проверок
        rk = (m.group("n1") or m.group("n2") or "", m.group("d1") or m.group("d2") or "")
        if rk in seen:
            continue
        if not budget.take():
            break
        seen.add(rk)
        num = (m.group("n1") or m.group("n2") or "").rstrip(".-‐‑–/")
        dt = m.group("d1") or m.group("d2") or ""
        if not num or not re.search(r"\d", num) or re.fullmatch(r"\d{1,3}[-‐‑–]ФЗ", num, re.I):
            continue                         # закон — своя проверка («дата закона …», _DATE_LAW_RX)
        p = _b_date_parts(dt)
        if not p:
            continue
        num_t = _tok_norm(num).strip()
        forms = _b_date_forms(p)
        if " " + num_t + " " in covered:
            # номер записи уже назван сторожем. v0.63 (B, п. 1): номер документа проекта из коротких групп цифр при записи
            # «от Д № N» («письмо от 09.12.2025 № 60/01/179» — так в ИЭИ примера) сторож называл, хотя запись «номер + дата»
            # целиком стоит в источниках: такая запись — настоящая, отдельная сущность «№ N» снимается
            _bare = [x for x in res if _tok_norm(x).strip() == num_t and x.lstrip().startswith(("№", "N"))]
            if not _bare or _norm_type_before(s2[max(0, m.start() - 90): m.start()]) \
                    or not any(_b_pair_in(num_t, forms, pl) for pl in pools_d):
                continue
            res = [x for x in res if x not in _bare]
            covered = " " + " ".join(_tok_norm(x).strip() for x in res) + " "
        date_cov = any(" " + f + " " in covered for f in forms)
        end = m.start("n2") + len(num) if m.group("n2") else m.end()     # без точки конца фразы после номера
        rec = s[pos[m.start()]: pos[end - 1] + 1].strip()
        before = s2[max(0, m.start() - 90): m.start()]
        if _norm_type_before(before):
            # АКТ: пара «номер + дата» в замечании/источниках/базе проекта (том — не свидетель) или дата из справочника
            if any(_b_pair_in(num_t, forms, pl) for pl in pools_a):
                continue
            items = _b_reg_items(num, _doc_type_of(before + " № " + num))
            dn = f"{p[0]:02d}.{p[1]:02d}.{p[2]}"
            if any(str(it.get("date") or "") == dn for it in items):
                continue
            lab = f"{rec} (дата акта не подтверждена)"
        else:
            # ДОКУМЕНТ ПРОЕКТА (письмо, справка, ответ…): пара — в источниках, базе проекта или томе
            if any(_b_pair_in(num_t, forms, pl) for pl in pools_d):
                # v0.63 (B, п. 1а): запись настоящая — но у того ли органа, который назван перед ней в тексте
                _org = _b63_other_organ(s2[max(0, m.start() - 170): m.start()], num_t, forms, pools_d)
                if not _org:
                    continue
                lab = f"{rec} (номер есть в источниках, но у другого органа: {_org})"
            elif not _ref_confirmed("№ " + num, s2, m.start(), pools_req, requisite=True, raws=raws_req):
                lab = rec                     # и номера нигде нет — выдуман весь реквизит
            else:
                lab = f"{rec} (дата не подтверждена)"
        if lab != rec and date_cov and "у другого органа" not in lab:
            continue                         # дата уже названа сторожем — заглушка на ней и так
        if lab == rec:
            res = [x for x in res if x not in rec]     # дата/часть записи — внутри целой записи
        if lab not in res:
            res.append(lab)
            covered += num_t + " "
    # v0.63 (B, п. 1а): номер документа проекта без даты — тот же вопрос об органе
    return _b63_titles_into(s, _tm, _b63_bare_numbers(s, s2, pos, res, rec_spans, pools_d, budget))


# B-01: реквизиты, которых прежние правила не видели — общий подход вместо перечня форматов: похожий на реквизит токен
# должен ДОСЛОВНО (по словам, _tok_norm) найтись в замечании/источниках ответа, базе проекта, томе или справочнике.
# Виды: код «буквы + номер с разделителями» (МУК 4.3.2194-07, СТО …, ТУ …, ПНД Ф …, МРР-3.2.04.02-00, Л020-00113-60/…);
# дата документа «от …» без номера (в том числе словами, с годом из двух цифр, с переносом строки); кадастровый номер;
# код ФККО; код вещества; организация без кавычек («АО Экопромсервис», «ИП Кузнецов А.В.»); закон «5-ФЗ»; номер после
# «сертификат/лицензия/свидетельство/паспорт/реестр». Обычные обозначения нормативов (ГОСТ, СП, СНиП, СанПиН, РД…) —
# прежние правила (_REF_RX и справочник).
_B_CODE_RX = re.compile(
    r"(?<![0-9A-Za-zА-Яа-яЁё./\-‐‑–])(?P<fam>[А-ЯЁA-Z]{1,6}(?:[ \t][А-ЯЁA-Z]{1,2}(?![0-9A-Za-zА-Яа-яЁё]))?)(?:[-‐‑–]|[ \t])?"
    r"(?P<num>\d[0-9A-Za-zА-Яа-яЁё]*(?:[./:\-‐‑–][0-9A-Za-zА-Яа-яЁё]+)+)(?![0-9A-Za-zА-Яа-яЁё]|[./:\-‐‑–][0-9A-Za-zА-Яа-яЁё])")
_B_CODE_SKIP = {"ГОСТ", "ГОСТ Р", "СП", "СНИП", "РД", "ОДМ", "ВСН", "МУ", "ГН", "ISO", "ИСО", "IEC", "МЭК", "РФ", "N"}
_B_KAD_RX = re.compile(r"(?<![\d:])\d{2}:\d{2}:\d{6,7}:\d{1,7}(?![\d:])")
_B_FKKO_RX = re.compile(r"(?i:фкко|(?<![а-яё])код\w*)[^\d\n]{0,25}?(?P<c>\d[  ]?\d{2}[  ]?\d{3}[  ]?\d{2}[  ]?\d{2}"
                        r"[  ]?\d)(?![\d.,])")
_B_SUBST_RX = re.compile(r"(?<![А-Яа-яЁё])(?i:код\w*)[ \t]+(?:(?i:вещества|зв)[ \t]+)?(?P<c>\d{4})(?![\d.,/\-])")
# v0.63, круг 5: название после формы собственности — ЦЕЛИКОМ: слитное с заглавными внутри («ЭкоТранс»), через дефис и с
# цифрами («ЭкоТранс-Сервис», «Эко-2000»), до двух следующих слов с заглавной («Чистый Город»). Раньше бралось только
# начало («ООО Эко» из «ООО ЭкоТранс-Сервис»): такую сущность заглушка заменить не могла (за ней — буквы названия), и
# правка с выдуманной организацией шла по отметке «внести» как «ссылка без источника», минуя «реквизит верен».
# Третья допроверка (R4-01): название подтверждается ЦЕЛИКОМ (_unq_org_known), а не первым словом правила (круг 5
# подтверждал его началом первого слова — «Эко» из «ЭкоТранс-Сервис»: на базе примера не называлось 10 выдумок из 19)
_B_ORG_W = r"[А-ЯЁA-Z][0-9A-Za-zА-Яа-яЁё]+(?:[-‐‑–][0-9A-Za-zА-Яа-яЁё]+){0,3}"
# третья допроверка (R4-01): между формой и названием и между словами названия — пробел ЛЮБОГО вида («ООО ЭкоТранс-Сервис»
# с U+00A0 или U+202F: так набирают Word и модели; организация в кавычках с таким пробелом и раньше была видна — _ORG_RX
# берёт «\s*»). Круг 6: название прописными («ООО ВЕКТОР», «ООО ЭКОТРАНС-СЕРВИС») и латиницей («ООО EcoTrans Service») —
# тоже название (прописными — от трёх букв: две прописные после формы — обычно регион или вид, «ГБУ ПО «…»», «ООО ТК «…»»);
# реквизитное слово после названия («ИНН», «ОГРН», «КПП»…) — не его часть (и не название само: «ООО ИНН …»);
# между формой и названием — и один перенос строки («ООО\nЭкоТранс-Сервис»: у названия в кавычках так было всегда)
_B_SP = "[ \t\u00a0\u202f\u2009\u2007]"
_B_ORG_STOP = r"(?:Согласно|Договор|Письмо|Справка|Приложение|Таблица|Том|Раздел)(?![а-яё])"
_B_ORG_REQW = r"(?:ИНН|ОГРН|ОГРНИП|КПП|ОКПО|ОКАТО|ОКТМО|ОКВЭД|БИК|ФИО|ЕГРЮЛ|ЕГРИП|РФ)(?![0-9A-Za-zА-Яа-яЁё])"
_B_ORG_RX = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])(?:ООО|ОАО|ЗАО|ПАО|НАО|АО|ИП|ФГБУ|ФГАУ|ФГБНУ|ФБУЗ|ФБУ|ФГУП|ГУП|МУП|ГБУ|ГКУ)(?:" + _B_SP + r"+|" + _B_SP + r"*\n" + _B_SP + r"*)"
    r"(?:[ТУС]К" + _B_SP + r"+)?"
    r"(?P<name>(?P<head>[А-ЯЁ][а-яё]{2,}(?:-[А-ЯЁа-яё][а-яё]+)?|(?!" + _B_ORG_REQW + r")[А-ЯЁ]{3,}|[A-Z][A-Za-z]{2,})"
    r"(?P<rest>[0-9A-Za-zА-Яа-яЁё]*(?:[-‐‑–][0-9A-Za-zА-Яа-яЁё]+){0,3}"
    r"(?:" + _B_SP + r"(?!" + _B_ORG_STOP + r")(?!" + _B_ORG_REQW + r")" + _B_ORG_W + r"(?![0-9A-Za-zА-Яа-яЁё])"
    r"(?!" + _B_SP + r"+(?:области|района|края|округа|республики)(?![а-яё]))){0,2})"
    r"(?:" + _B_SP + r"+[А-ЯЁ]\." + _B_SP + r"?[А-ЯЁ]\.)?)")
_B_LAW1_RX = re.compile(r"(?<![\d\-‐‑–./])(?P<n>\d)[ \t]*[-‐‑–][ \t]*ФЗ(?![А-Яа-яЁё])")
_B_IDW_RX = re.compile(r"(?<![а-яё])(?:сертификат|лицензи|свидетельств|паспорт|аттестат|реестр|регистрационн)[а-яё]*", re.I)
_B_IDTOK_RX = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])(?=[0-9A-Za-zА-Яа-яЁё]*\d)[0-9A-Za-zА-Яа-яЁё]{2,}(?:[./:\-‐‑–][0-9A-Za-zА-Яа-яЁё]+)+")
_B_DOCW_RX = re.compile(r"(?<![а-яё])(?:письм|справк|ответ|заключени|договор|лиценз|сертификат|протокол|разрешени|выписк|"
                        r"свидетельств|аттестат|уведомлени|запрос|соглашени|(?<![а-яё])акт(?:а|у|ом|ы|ов|е)?(?![а-яё]))", re.I)
_B_LONE_DATE_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])от" + _B_WS + r"(?P<d>" + _B_DATE + r")", re.I)


def _b_in_pools(tok: str, pools: tuple) -> bool:
    """Слова tok (_tok_norm без краёв) — по границам слов в одном из пулов; к последнему слову может быть приклеено «г»
    («2025г» в тексте скана)."""
    if not tok:
        return True
    for pl in pools:
        if not pl:
            continue
        if _tok_near(pl, tok):
            return True
        ws = _pool_words(pl)                  # R_B (R-07): в большом пуле нет слова «<последнее>г/года» — формы нет
        if ws is not None:
            parts = tok.split()
            if parts and (not all(w in ws for w in parts[:-1]) or
                          not (parts[-1] + "г" in ws or parts[-1] + "года" in ws)):
                continue
        i = pl.find(" " + tok)
        n = 0
        while i >= 0 and n < 200:
            j = i + 1 + len(tok)
            if pl[j:j + 2] == "г " or pl[j:j + 5] == "года ":
                return True
            i = pl.find(" " + tok, i + 1)
            n += 1
    return False


_B_ORG_LOW_RX = re.compile(_B_SP + r"+[а-яёa-z]")
_B_ORG_TAIL_RX = re.compile(r"(?:" + _B_SP + r"+[А-ЯЁA-Z]{2,12}(?![0-9A-Za-zА-Яа-яЁё]))+$")


def _unq_org_known(tok: str, core: str, pools: tuple, raws: tuple = (), name: str = "", after: str = "") -> bool:
    """Организация БЕЗ кавычек («ООО ЭкоТранс-Сервис», слова tok) есть в источниках: название целиком (либо core — оно же
    без слов прописными в хвосте: «мостострой» из «Мостострой СРО») стоит в одном из пулов как название организации —
    сразу после формы собственности (volumes._org_name_state: «ооо экотранс сервис», «общество с ограниченной
    ответственностью …») и ЦЕЛИКОМ. Название из двух и более слов («кузнецов а в», «экотранс сервис») — и просто дословно,
    если источники не пишут его началом более длинного названия; в замечании, «было» и источниках самого ответа
    (pools[0]) — дословно любое. Одно расхожее слово («мост», «гранит», «вектор») где-то в базе проекта или в томе
    названием организации не считается — как у организации в кавычках (R63-03); начало чужого названия («Чистый» из
    «ООО «Чистый город»» для «ООО Чистый» и «ООО Чистый Регион») — тоже (круг 6: raws — исходный текст пулов, по нему
    видно, где название кончается; name — название, как оно написано в тексте; after — текст сразу за ним: «ООО Чистый
    город по договору» — то же название, что «ООО «Чистый город»», хотя правило взяло только «Чистый»)."""
    if not tok:
        return True
    from ..pipeline.volumes import _org_name_state

    def one(t: str, aft: str) -> bool:
        if _b_in_pools(t, pools[:1]):
            return True
        st = _org_name_state(t, pools, raws, name, aft)
        return st == "whole" or (st == "none" and " " in t and _b_in_pools(t, pools[1:]))
    return one(tok, after) or (bool(core) and core != tok and one(core, ""))


def _b_reg_pool() -> str:
    """Справочник нормативов словами (_tok_norm) — тот же кэш, что у _code_in_registry."""
    _code_in_registry("")
    return _REG_TOKENS.get("t") or ""


def _b_tokens(s: str, s2: str, pos: list, pools: tuple, pools_req: tuple, out: list,
              budget: "_BBudget | None" = None, raws_req: tuple = ()) -> list:
    """B-01: токены-реквизиты, которые не нашлись дословно ни в источниках, ни в базе, ни в томе, ни в справочнике."""
    res = list(out)
    covered = " " + " ".join(_tok_norm(x).strip() for x in res) + " "
    every = pools_req + (_b_reg_pool(),)

    def span(a: int, b: int) -> str:
        return s[pos[a]: pos[b - 1] + 1].strip()

    budget = budget if budget is not None else _BBudget(chars=len(s))   # R_B (R-07): общий счётчик дорогих проверок

    def add(lab: str, tok: str) -> None:
        nonlocal covered
        if not lab or " " + tok + " " in covered or lab in res:
            return
        res.append(lab)
        covered += tok + " "
    for m in _B_CODE_RX.finditer(s2):
        fam = re.sub(r"\s+", " ", m.group("fam")).upper()
        if fam in _B_CODE_SKIP or (fam.split(" ")[0] in _CODE_NOT_DOC and fam != "СН") \
                or len(re.sub(r"\D", "", m.group("num"))) < 3 \
                or re.fullmatch(r"\d+[.,]\d+", m.group("num")):
            continue                          # «ПОС 3.397 км» — значение, а не код документа
        lab = span(m.start(), m.end())
        if fam == "PDF" and re.fullmatch(r"PDF\s+\d{1,5}(?:[-‐–—‑]\d{1,5})?", lab, re.I):
            continue                          # адрес страницы, не шифр договора «PDF-…»
        if _METH_CODE_RX.fullmatch(lab):
            continue                          # «МРР-2017» — прежняя проверка кода методики
        tok = _tok_norm(lab).strip()
        if " " + tok + " " in covered:
            continue
        if budget.costly(("b01e", tok), lambda: _b_in_pools(tok, every)) is False:
            add(lab, tok)
    for rx, grp in ((_B_KAD_RX, 0), (_B_FKKO_RX, "c"), (_B_SUBST_RX, "c")):
        for m in rx.finditer(s2):
            a, b = m.span(grp)
            lab = span(a, b)
            tok = _tok_norm(lab).strip()
            if " " + tok + " " in covered:
                continue
            if budget.costly(("b01q2", tok), lambda: _b_in_pools(tok, pools_req)
                             or _b_in_pools(tok.replace(" ", ""), pools_req)) is False:
                add(lab, tok)
    for m in _B_ORG_RX.finditer(s2):
        # У «ГБУ Псковской области „…“» и «АО НПП „…“» название уже сверено по кавычкам.
        # Не выдавать регион или вид организации за второе самостоятельное название.
        if re.match(r"(?:\s+(?:области|края|округа|района))?\s*[«\"]", s2[m.end():m.end() + 40]):
            continue
        tok = _tok_norm(m.group("name")).strip()
        if " " + tok + " " in covered:
            continue
        # круг 5: сущность — всё название (его заменит заглушка, хвост в тексте не останется).
        # Третья допроверка (R4-01): подтверждение — по названию ЦЕЛИКОМ (без слов прописными в хвосте, которые правило
        # захватило следом: «Мостострой ИНН», «Ромашка ОГРН»), и там, где база пишет его как название организации, — после
        # формы собственности и ЦЕЛИКОМ (_unq_org_known). Раньше хватало НАЧАЛА первого слова до первой заглавной буквы или цифры
        # (group «head» — «Эко» из «ЭкоТранс-Сервис», «Техно» из «ТехноСтройИнвест», «Гранит» из «Гранит-2000») либо
        # одного первого слова («Чистый» из «Чистый Регион») где угодно в базе: слово «эко» в базе примера стоит 8 раз, и
        # выдуманная «ООО ЭкоТранс-Сервис» не называлась вовсе — ни сторожем, ни первичным детектором (он без кавычек
        # организацию не видит); в «ёлочках» она же называется
        # у названия прописными («ООО ВЕКТОР ПЛЮС») слова прописными в хвосте — само название, а не захваченное следом
        core = tok if m.group("head").isupper() else _tok_norm(_B_ORG_TAIL_RX.sub("", m.group("name"))).strip()
        if core and " " + core + " " in covered:
            continue
        _nm = m.group("name")
        known = budget.costly(("b01q", tok), lambda: _unq_org_known(tok, core, pools_req, raws_req, _nm))
        if known is False:
            # круг 6: за названием — слово со строчной («ООО Чистый город по договору»): правило взяло «Чистый», а база
            # пишет «ООО «Чистый город»» — то же название целиком, не начало чужого
            _aft = s2[m.end(): m.end() + 160]
            _a3 = " ".join(_tok_norm(_aft).split()[:3])
            if _a3 and _B_ORG_LOW_RX.match(_aft):
                known = budget.costly(("b01q+", tok, _a3), lambda: _unq_org_known(tok, core, pools_req, raws_req, _nm, _aft))
        if known is False:
            add(span(m.start(), m.end()), tok)
    for m in _B_LAW1_RX.finditer(s2):
        tok = m.group("n") + " фз"
        if " " + tok + " " in covered:
            continue
        if not budget.cached(("b01l", tok), lambda: _b_in_pools(tok, pools + (_b_reg_pool(),))):   # закон — без предела
            add(span(m.start(), m.end()), tok)
    for w in _B_IDW_RX.finditer(s2):
        for m in _B_IDTOK_RX.finditer(s2, w.end(), min(len(s2), w.end() + 60)):
            tok = _tok_norm(m.group(0)).strip()
            if len(re.sub(r"[^0-9a-zа-я]", "", tok)) < 5 or " " + tok + " " in covered:
                continue
            if budget.costly(("b01e", tok), lambda: _b_in_pools(tok, every)) is False:
                add(span(m.start(), m.end()), tok)
    _rec_at = bytearray(len(s2) + 1)        # знак текста внутри записи «№ … от …»
    for mr in _B_REC_RX.finditer(s2):
        _rec_at[mr.start(): mr.end()] = b"\x01" * (mr.end() - mr.start())
    for m in _B_LONE_DATE_RX.finditer(s2):
        if _rec_at[m.start()]:
            continue                          # дата записи «№ … от …» — проверка записи (_b_more)
        win = s2[max(0, m.start() - 80): m.start()]
        dws = list(_B_DOCW_RX.finditer(win))
        if not dws or "№" in win[dws[-1].end():] or _norm_type_before(win):
            continue                          # дата не документа проекта (у актов — дата акта, у записи — запись)
        p = _b_date_parts(m.group("d"))
        if not p:
            continue
        forms = _b_date_forms(p)
        if any(" " + f + " " in covered for f in forms):
            continue
        # дата без номера ищется в нескольких написаниях (словами, с нулями и без) — в счёт предела идёт за две
        if budget.costly(("b01d", forms[0]), lambda: any(_b_in_pools(f, pools_req) for f in forms), 2) is False:
            add(span(m.start("d"), m.end("d")), forms[0])
    return res


# B-08: справочник нормативов подтверждает акт только своего вида, органа и обозначения. Орган — по ключу и из краткого
# («Минсельхоз»), и из полного имени («Министерства сельского хозяйства»); вышестоящее министерство совместимо только со
# своим ведомством (том 6.2 примера: «Приказом Минсельхоза РФ от 06.05.2020 № 238» — в справочнике приказ Росрыболовства).
_B_ORGANS = (
    ("минсельхоз", r"минсельхоз|министерств\w*\s+сельского\s+хозяйства"),
    ("минприроды", r"минприроды|(?<![а-яё])мпр(?![а-яё])|министерств\w*\s+природных\s+ресурсов"),
    ("росрыболовство", r"росрыболовств|федеральн\w+\s+агентств\w+\s+по\s+рыболовству"),
    ("росприроднадзор", r"росприроднадзор|федеральн\w+\s+служб\w+\s+по\s+надзору\s+в\s+сфере\s+природопользования"),
    ("росгидромет", r"росгидромет"),
    ("минстрой", r"минстро|министерств\w*\s+строительства"),
    ("минздрав", r"минздрав|министерств\w*\s+здравоохранения"),
    ("минтранс", r"минтранс|министерств\w*\s+транспорта"),
    ("правительство", r"правительств"),
    ("госкомэкологии", r"госкомэколог"),
    ("главсанврач", r"главн\w+\s+государственн\w+\s+санитарн\w+\s+врач|роспотребнадзор"),
)
_B_ORGAN_RXS = [(k, re.compile(r"(?<![а-яё])(?:" + rx + r")", re.I)) for k, rx in _B_ORGANS]
# R_B (R-02, допроверка): орган перед номером для B-09 (stale_normatives) — «Правительство» = Правительство РФ только с
# «РФ / Российской Федерации / России» рядом (и «ПП РФ»); иначе — региональный орган («Правительства Санкт-Петербурга
# № 274», «Правительства Москвы», «Правительства Псковской области»), как и «Администрация …», губернатор; МЧС — свой ключ.
# Только здесь: в сверке справочника (B-08, _registry_conflict) «ПП РФ № 881 от …» по-прежнему сверяет _known_actual.
_B_GOV_RF = r"(?:рф|российской\s+федерации|россии)(?![а-яё])"
_B_ORGAN_RXS_B09 = [(k, re.compile(r"(?<![а-яё])(?:" + rx + r")", re.I)) for k, rx in (
    (("правительство", r"правительств[а-яё]*\s+" + _B_GOV_RF + r"|пп\s*рф(?![а-яё])"),
     ("регион", r"правительств[а-яё]*(?![а-яё])(?!\s+" + _B_GOV_RF + r")|администраци|губернатор"))
    + tuple(x for x in _B_ORGANS if x[0] != "правительство") + (("мчс", r"мчс(?![а-яё])"),))]
_B_PARENT = {"росрыболовство": "минсельхоз", "росприроднадзор": "минприроды", "росгидромет": "минприроды"}


def _b_organ_key(text: str, rxs: "list | None" = None) -> str:
    """Орган, названный в тексте ПОСЛЕДНИМ (ближе к номеру): ключ из _B_ORGANS (rxs — свой список) или «»."""
    best, pos = "", -1
    for k, rx in rxs or _B_ORGAN_RXS:
        for m in rx.finditer(text or ""):
            if m.start() > pos:
                best, pos = k, m.start()
    return best


# Проверка v0.63 (R63-02): орган АКТА СПРАВОЧНИКА (федеральный), названный перед номером. Министерство или ведомство с
# названием региона после него («Министерства природных ресурсов и экологии Псковской области», «Минздрава Республики
# Карелия», «Росприроднадзора по Псковской области») и территориальное подразделение («Управления Росприроднадзора»,
# «Балтийско-Арктического межрегионального управления Росприроднадзора») издают свои акты с теми же номерами — «регион»
_B_REGIONAL_RX = re.compile(r"(?<![а-яё])(?:област[ьи]|кра[яюе]|краем|республик[иаеу]|округ[ауе]?|район[ауе]?|город[ауе]?"
                            r"|санкт-петербург[ауе]?|москв[ыеу]|севастопол[яюе]|муниципальн[а-яё]+|поселени[яюе])(?![а-яё])", re.I)
_B_TERR_RX = re.compile(r"(?<![а-яё])(?:управлени|департамент|территориальн|межрегиональн|филиал|отдел)[а-яё]*(?![а-яё])", re.I)
# Допроверка v0.63 (R2-04): «регион» — только орган, который САМ ИЗДАЛ акт: его название стоит между видом акта и номером
# («приказ Управления Росприроднадзора по Псковской области № 913», «приказом Балтийско-Арктического межрегионального
# управления Росприроднадзора № 542», «приказ Министерства природных ресурсов и экологии Псковской области от … № 273»).
# Слово «управление / территориальный / отдел» или название региона РЯДОМ, но не в названии издавшего органа, акт
# федеральным быть не мешает: «Управление Росприроднадзора руководствуется приказом Минприроды России № 999», «для
# территориальных органов приказом Минприроды России № 999», «На территории Псковской области применяется приказ
# Минприроды России № 999» — раньше у первых двух пометка «заменён» пропадала (слово стояло не дальше трёх слов до органа)
_B_ACTTYPE_RX = re.compile(r"(?<![а-яё])(?:приказ|постановлени|распоряжени|решени|указ|закон|письм|положени)[а-яё]*(?![а-яё])", re.I)
_B_ORGNAME_GAP_RX = re.compile(r"[ \t]*(?:[А-ЯЁа-яё\-‑]+[ \t]+){0,8}")       # слова названия органа — без знаков и цифр


def _b_act_organ(before: str) -> str:
    """Орган, названный перед номером акта ПОСЛЕДНИМ: ключ списка v0.62 (_B_ORGAN_RXS_B09: «правительство» — только с «РФ»),
    «регион» — акт издал региональный или территориальный орган (см. выше), «» — орган не назван."""
    seg = (before or "")[-120:]
    best, pos, end = "", -1, -1
    for k, rx in _B_ORGAN_RXS_B09:
        for m in rx.finditer(seg):
            if m.start() > pos:
                best, pos, end = k, m.start(), m.end()
    if not best or best == "регион":
        return best
    # название региона — в названии самого органа: сразу за ним, до «от» / «№» и до первого знака («Минприроды России,
    # действующий на территории области, № …» — не оно)
    if _B_REGIONAL_RX.search(re.split(r"[,;:()«»\"]", seg[end:], 1)[0]):
        return "регион"
    # слово территориального подразделения — в названии издавшего органа: между видом акта и органом одни слова
    # (вида акта в окне нет — слово должно стоять вплотную к органу, не дальше одного слова)
    ts = [m for m in _B_ACTTYPE_RX.finditer(seg) if m.end() <= pos]
    head = seg[ts[-1].end(): pos] if ts else ""
    if ts:
        if _B_ORGNAME_GAP_RX.fullmatch(head) and _B_TERR_RX.search(head):
            return "регион"
    elif not re.match(r"пп\s*рф", seg[pos:end], re.I) \
            and re.search(_B_TERR_RX.pattern + r"(?:[ \t]+[А-ЯЁа-яё\-‑]+){0,1}[ \t]+$", seg[:pos], re.I):
        # («ПП РФ» — сокращение с видом акта внутри: издал Правительство, слово перед ним — не часть названия органа:
        # «…для территориальных органов ПП РФ № N…»)
        return "регион"
    return best


def _b_item_organ(it) -> str:
    idt = str(it.get("id") or "") + " " + str(it.get("title") or "")[:60]
    k = _b_organ_key(str(it.get("id") or "")) or _b_organ_key(idt)
    if not k and _doc_type_of(idt) in ("пп", "распоряжение"):
        k = "правительство"
    return k


def _b_organ_ok(okey: str, it) -> bool:
    """Орган текста совместим с органом записи справочника: тот же, не назван, или вышестоящее министерство ведомства."""
    ik = _b_item_organ(it)
    return not okey or not ik or okey == ik or _B_PARENT.get(ik) == okey or _B_PARENT.get(okey) == ik


def _b_num_date_organ(pool: str, num: str, d_rx: "re.Pattern", okey: str, limit: int = 3000) -> bool:
    """Номер с той же датой рядом (±150 знаков) в пуле — и орган перед ним (≤ 200 знаков) совместим с okey или не назван."""
    pat = " " + num + " "
    i = pool.find(pat) if pool else -1
    n = 0
    while i >= 0 and n < limit:
        if d_rx.search(pool[max(0, i - 150): i + 1]) or d_rx.search(pool[i + len(pat) - 1: i + len(pat) + 150]):
            k = _b_organ_key(pool[max(0, i - 200): i])
            if not k or k == okey or _B_PARENT.get(k) == okey or _B_PARENT.get(okey) == k:
                return True
        i = pool.find(pat, i + 1)
        n += 1
    return False


def _b_family(ref: str) -> str:
    """Обозначение стандарта/свода правил в ссылке («гостр», «гост», «сп», «снип», «санпин»…) или «» (акт по номеру)."""
    try:
        from ..normatives.engine import _canon, _EDITION_DOCS
        doc = _canon(ref)[0]
        return doc if doc in _EDITION_DOCS else ""
    except Exception:  # noqa: BLE001
        return ""


# название в кавычках после обозначения стандарта/свода правил («СП 51.13330.2011 «Строительная климатология»»): номер
# есть в справочнике — название должно совпасть с названием его записи; нет — название должно найтись в источниках
_B_FAMTITLE_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?P<ref>(?:ГОСТ(?:[ \t]?Р)?|СП|СНиП|СанПиН|РД|ГН|ОДМ|ВСН|МУ)[ \t]*"
                            r"\d[\d./\-–‑]*\d)\*?[ \t]*[«\"](?P<t>[^»\"\n]{8,160})[»\"]")


def _b_famtitles(s: str, pools_req: tuple, out: list) -> list:
    try:
        from ..normatives.engine import _registry, _canon
        reg = list(_registry().values())
    except Exception:  # noqa: BLE001
        return out
    res = list(out)
    for m in _B_FAMTITLE_RX.finditer(s or ""):
        title = m.group("t").strip()
        key = _alnum_key(title)[:30]
        c = _canon(_cmp_chars(m.group("ref")))
        same = [it for it in reg if _canon(_cmp_chars(str(it.get("id") or ""))) == c]
        if same:
            ok = any(key and (key in _alnum_key(str(it.get("title") or ""))
                              or _alnum_key(str(it.get("title") or ""))[:30] in _alnum_key(title)) for it in same)
        else:
            ok = _b_in_pools(_tok_norm(title).strip(), pools_req)
        lab = f"название документа «{title[:70]}»"
        if not ok and lab not in res:
            res.append(lab)
    return res


# B-07: шифр документа из имени файла базы. ИИ видит источники под именами файлов и пишет имя файла как шифр («технический
# отчёт 001-20С-ИЭИ» — так назван файл, а в штампах самого отчёта примера «002-20/С-ИЭИ»; «001-20С» в тексте базы нет).
# Шифр, совпавший только с именем файла (в тексте базы и тома его нет), — «<шифр> (шифр документа не подтверждён;
# в самом документе — <шифр со штампа/титула>)». Ссылка на файл с расширением («001-20С-ИЭИ.pdf, стр. 38») — не шифр.
_B_SHIFR_CACHE: dict = {}


def _b_project_rec(tokens: str):
    """Кэш базы проекта (volumes._project_corpus) по её пулу слов — как _raw_of_tokens."""
    if not tokens:
        return None
    try:
        from ..pipeline import volumes as _V
        for _mt, rec in list(_V._PROJECT_KEYS.values()):
            if rec.get("tokens") is tokens:
                return rec
    except Exception:  # noqa: BLE001
        pass
    return None


def _b_stamp_code(rec: dict, fname: str, suffix: str) -> str:
    """Самый частый шифр «<цифры…>-<suffix>» на первых 5 страницах файла (штамп, титул): «002-20/С -ИЭИ.ТЧ» → «002-20/С-ИЭИ»."""
    key = (id(rec), fname, suffix)
    if key in _B_SHIFR_CACHE:
        return _B_SHIFR_CACHE[key]
    from collections import Counter
    rx = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])(\d[0-9A-Za-zА-Яа-яЁё/\-‐‑–]{2,20}?)[ 	]*[-‐‑–][ 	]*" + re.escape(suffix)
                    + r"(?![А-Яа-яЁёA-Za-z])")
    cnt: Counter = Counter()
    pages = rec.get("pages") or {}
    for (f, pg), parts in pages.items():
        if f == fname and isinstance(pg, int) and pg <= 5:
            for m in rx.finditer(decode_garbled(" ".join(parts) if isinstance(parts, list) else str(parts))):
                cnt[re.sub(r"\s+", "", m.group(1)) + "-" + suffix] += 1
    code = cnt.most_common(1)[0][0] if cnt else ""
    if len(_B_SHIFR_CACHE) > 200:
        _B_SHIFR_CACHE.clear()
    _B_SHIFR_CACHE[key] = code
    return code


def _b_shifr(s: str, pools: tuple, pools_req: tuple, out: list) -> list:
    rec = _b_project_rec(pools[1] if len(pools) > 1 else "")
    if not rec or not s:
        return out
    files = {f for f, _p in (rec.get("pages") or {})}
    res = list(out)
    for f in sorted(files):
        stem = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", f)
        if (" " in stem or "_" in stem or len(stem) < 6 or not re.search(r"\d", stem)
                or not re.search(r"[А-Яа-яЁёA-Za-z]", stem) or stem not in s):
            continue
        rx = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё\-/])" + re.escape(stem) + r"(?![0-9A-Za-zА-Яа-яЁё]|\.[A-Za-z]{2,4}\b)")
        if not rx.search(s):
            continue
        tok = _tok_norm(stem).strip()
        if any(_tok_near(pl, tok) for pl in pools_req):
            continue                          # шифр есть в тексте базы/тома — настоящий
        suf = re.split(r"[-‐‑–]", stem)[-1]
        code = _b_stamp_code(rec, f, suf) if re.fullmatch(r"[А-ЯЁA-Z]{2,6}", suf) else ""
        if _tok_norm(code).strip() == tok:
            continue
        lab = f"{stem} (шифр документа не подтверждён" + (f"; в самом документе — {code})" if code else ")")
        if lab not in res:
            res.append(lab)
    return res


# B-09: норматив, который справочник программы числит заменённым или утратившим силу, — мягкая пометка «по справочнику
# программы … заменён на … — проверить» (в ответах и в сгенерированном разделе; правку не блокирует, в том не пишется).
# Обозначения стандартов и сводов правил — движок справочника (normatives.engine.check_text); акты по номеру («постановлением
# Правительства РФ от 13 сентября 2016 г. № 913», «ПП РФ № 274») — тот же вид акта, номер и дата (если названа).
_B_ACTNUM_RX = re.compile(r"(?:№|(?<![A-Za-zА-Яа-яЁё])N(?=[ \t]*\d))[ \t]*(\d[0-9A-Za-zА-Яа-яЁё/\-‐‑–]*)")


def _b_stale_note(it) -> str:
    rb = re.sub(r"\s+", " ", str(it.get("replaced_by") or "")).strip()
    rb = rb if len(rb) <= 140 else rb[:140].rsplit(" ", 1)[0] + " …"
    name = str(it.get("id") or "")
    if str(it.get("status")) == "replaced":
        return f"{name} заменён" + (f" на {rb}" if rb else "") + " — проверить"
    return f"{name} утратил силу" + (f" (замена: {rb})" if rb else "") + " — проверить"


def stale_normatives(text: str) -> list[tuple[str, str]]:
    """[(ссылка, как в тексте; «<запись справочника> заменён на … — проверить»)] — без повторов, в порядке текста."""
    out: list[tuple[str, str]] = []
    for _a, _b, ref, note in stale_normatives_at(text):
        if all(n != note for _r, n in out):
            out.append((ref, note))
    return out


# R_B (допроверка, п. 3): упоминание старого норматива как истории — «(ранее СНиП 2.07.01-89)», «взамен …», «вместо …»,
# «бывш. …» перед ссылкой или «… (заменён …)», «…, утративший силу» после неё — не устаревшая ссылка текста
_B_HIST_WORD_RX = re.compile(r"(?<![а-яё])(?:ранее|взамен|вместо|бывш[а-яё]*\.?|актуализированн[а-яё]*\s+редакци[а-яё]*)"
                             r"(?![а-яё])", re.I)
_B_HIST_AFTER_RX = re.compile(r"\s*[(,–—-]?\s*(?:заменён|заменен|утратил|утративш|отменён|отменен|недействующ)", re.I)


def _b_history(s: str, a: int, b: int) -> bool:
    """Вхождение s[a:b] — упоминание-история: слово «ранее/взамен/вместо/бывш.» перед ним в той же части фразы (без
    «;», «,», скобки-конца, кавычек и начала нового предложения между) или «заменён/утратил силу» сразу после."""
    tail = s[max(0, a - 80): a]
    ms = list(_B_HIST_WORD_RX.finditer(tail))
    # R_B (3-я проверка): история — только ссылка СРАЗУ после слова (между ними не больше двух слов и нет цифр): «Вместо
    # СП 42.13330.2011 применён СП 42.13330.2016», «Ранее расчёт был выполнен по СП …» — вторая ссылка не история
    if ms and re.fullmatch(r"[\s:—–-]*(?:[А-Яа-яЁё]+[\s:—–-]+){0,2}", tail[ms[-1].end():]):
        return True
    return bool(_B_HIST_AFTER_RX.match(s, b))


# v0.63 (B, п. 4): «Правительства» без названия — сразу за словом «от <дата>», дата или «№» (не «Правительства Москвы»,
# «Правительства Псковской области»); последнее упоминание правительства перед номером
_B_GOV_BARE_RX = re.compile(r"(?<![а-яё])правительств[а-яё]*\s+(?:от\s*)?(?:\d[^№]{0,40})?№?\s*$", re.I)
_B_ACT_DATE = r"(\d{1,2}\.\d{1,2}\.(?:19|20)\d{2}|\d{1,2}\s+[а-яё]+\s+(?:19|20)\d{2})"


def _b_act_date(before: str, after: str) -> str:
    """Дата акта у номера: «от Д [г.] № N» вплотную перед номером, иначе «№ N от Д» сразу после → ДД.ММ.ГГГГ или «»
    (те же правила, что в stale_normatives_at)."""
    mm_ = re.search(r"от\s*" + _B_ACT_DATE + r"\s*(?:г\.?|года)?\s*$", (before or "")[-60:], re.I) or \
        re.match(r"\s*от\s*" + _B_ACT_DATE, (after or "")[:40], re.I)
    return _date_norm(_DATE_ANY_RX.match(mm_.group(1))) if mm_ else ""


def stale_normatives_at(text: str) -> list[tuple[int, int, str, str]]:
    """R_B (допроверка, п. 3–4): найденные вхождения [(начало, конец, ссылка, пометка)]: сначала стандарты и своды
    правил по движку справочника — каждое вхождение обозначения ((-1, -1) — дословно в тексте не найдено), затем акты по
    номеру — только вхождение, прошедшее сверку вида, органа, номера и даты («ответ Росприроднадзора № 274» рядом с
    «постановлением Правительства РФ … № 274» пометки не получает). Упоминание-история (_b_history) не берётся."""
    if not text:
        return []
    res: list[tuple[int, int, str, str]] = []
    s = _cmp_chars(text)
    try:
        from ..normatives.engine import check_text, _registry, _canon, _key, _canon_index
        if not re.search(r"\d", text):
            return res                         # без цифр ни обозначения, ни номера акта нет
        reg = _registry()
        idx = _canon_index()
        for p in check_text(text).get("problems") or []:
            if p.get("status") not in ("replaced", "cancelled"):
                continue
            # Ссылку на акт с номером ниже проверяем по каждому вхождению
            # с датой и органом. Не ставим вторую пометку на всю ссылку.
            kind = _canon(p["ref"])[0]
            if (kind in ("пп", "распоряжение") or kind.startswith("приказ ")) and _B_ACTNUM_RX.search(p["ref"]):
                continue
            it = reg.get(_key(p["ref"])) or idx.get(_canon(p["ref"]))
            if it is None:
                continue
            note = _b_stale_note(it)
            rx = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])" + re.escape(p["ref"]) + r"(?![0-9A-Za-zА-Яа-яЁё]|[./\-]\d)")
            occ = list(rx.finditer(text))
            if not occ:
                res.append((-1, -1, p["ref"], note))
                continue
            res += [(m.start(), m.end(), p["ref"], note) for m in occ if not _b_history(s, m.start(), m.end())]
    except Exception:  # noqa: BLE001 — справочник недоступен: без пометок
        return res
    for m in _B_ACTNUM_RX.finditer(s):
        num = m.group(1).rstrip(".-‐‑–/")
        before = s[max(0, m.start() - 150): m.start()]
        if not _norm_type_before(before):
            continue
        items = [it for it in _b_reg_items(num, _doc_type_of(before + " № " + num))
                 if str(it.get("status")) in ("replaced", "cancelled")]
        # R_B: тот же номер целиком («№ 536/пр» Минстроя — не «№ 536» Минприроды) и тот же орган, названный перед номером
        # (приказ МЧС № 50, постановление Администрации района № 17 — не акты справочника); орган не назван — не судим
        # (проверка v0.63, R63-02: министерство области и территориальное управление — тоже не орган акта справочника)
        okey = _b_act_organ(before)
        _same_num = [it for it in items
                     if re.sub(r"[\W_]", "", num.lower()) == re.sub(r"[\W_]", "", str(it.get("id") or "").lower().rsplit("№", 1)[-1])]
        items = [it for it in _same_num if okey and _b_organ_ok(okey, it)]
        if not items and okey == "регион" and _B_GOV_BARE_RX.search(before[-120:]):
            # v0.63 (B, п. 4): «постановление Правительства от 13.09.2016 № 913» — «РФ» не названо и региона нет, а дата
            # та же, что у записи справочника об акте Правительства РФ: это он (без даты или с другой датой — не судим)
            _d = _b_act_date(before, s[m.end(): m.end() + 40])
            items = [it for it in _same_num if _d and str(it.get("date") or "") == _d and _b_item_organ(it) == "правительство"]
        if not items:
            continue
        # дата этого акта: «от Д [г.] № N» вплотную перед номером, иначе «№ N от Д» сразу после (в перечне «№ 913, от 29 июня
        # 2018 г. № 758» дата после запятой — уже следующего акта)
        mb = re.search(r"от\s*(\d{1,2}\.\d{1,2}\.(?:19|20)\d{2}|\d{1,2}\s+[а-яё]+\s+(?:19|20)\d{2})\s*(?:г\.?|года)?\s*$",
                       before[-60:], re.I)
        ma = re.match(r"\s*от\s*(\d{1,2}\.\d{1,2}\.(?:19|20)\d{2}|\d{1,2}\s+[а-яё]+\s+(?:19|20)\d{2})", s[m.end(): m.end() + 40],
                      re.I)
        mm_ = mb or ma
        date = _date_norm(_DATE_ANY_RX.match(mm_.group(1))) if mm_ else ""
        items = [it for it in items if not date or not str(it.get("date") or "") or str(it.get("date")) == date]
        end = m.start(1) + len(num)
        if items and not _b_history(s, m.start(), end):
            res.append((m.start(), end, m.group(0), _b_stale_note(items[0])))
    return res


# B-12: посторонние письменности в тексте ИИ (Пример №63: «СНиП 2.04.01-85* «بناء и реконструкция автомобильных дорог»»).
# В генерации их вычищает section_gen._strip_foreign; в ответах — нет. Теперь: пометка у такого текста во всех сдаточных
# (answers_table.mark_text), причина «правка не завершена», если они в «стало», и в том — ни обычным путём, ни по отметке.
_B_FOREIGN = (("\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFC", "арабское письмо"),  # R-06: до U+FEFC — U+FEFF (BOM) невидим, не письмо
              ("\u0590-\u05FF", "иврит"), ("\u3400-\u4DBF\u4E00-\u9FFF", "китайские иероглифы"),
              ("\u3040-\u30FF", "японское письмо"), ("\u1100-\u11FF\uAC00-\uD7AF", "корейское письмо"),
              ("\u0900-\u097F", "деванагари"), ("\u0E00-\u0E7F", "тайское письмо"),
              ("\u10A0-\u10FF", "грузинское письмо"), ("\u0530-\u058F", "армянское письмо"))
_B_FOREIGN_CLS = "[" + "".join(r for r, _n in _B_FOREIGN) + "]"
B_FOREIGN_RX = re.compile(_B_FOREIGN_CLS + "+(?:[ \t]+" + _B_FOREIGN_CLS + "+)*")


def foreign_script(text: str) -> list[str]:
    """Посторонние письменности в тексте: [«арабское письмо: «بناء»», …] — без повторов; нет — []."""
    out: list[str] = []
    for m in B_FOREIGN_RX.finditer(text or ""):
        ch = m.group(0)[0]
        name = next((n for r, n in _B_FOREIGN if re.match("[" + r + "]", ch)), "посторонние символы")
        lab = f"{name}: «{m.group(0)[:30]}»"
        if lab not in out:
            out.append(lab)
    return out


# ───────────── проверка R_C, п. 2: «было» длиннее найденного окна (не дословно) — хвост старого текста ─────────────
def _was_runs_past_window(ix: "_Index", i: int, k: int, was: str) -> str:
    """«было» заметно длиннее окна [i, i+k), и ближайшая непустая строка тома за окном (или перед ним) почти целиком
    входит в «было» — цитата продолжается за окном: замена окна оставила бы в томе остаток старого текста. Заголовок
    пункта перед окном, штамп и номер листа (их окно и так не трогает) не считаются. → причина или «»."""
    wn = _norm(was or "")
    rest = len(wn) - len("".join(ix.norm[i:i + k]))        # сколько знаков «было» не вошло в окно
    if rest < 30:
        return ""
    wg = _grams(wn)

    def inside(j: int) -> bool:                             # строка тома почти целиком входит в «было»
        g = _grams(ix.norm[j])
        return bool(g) and len(g & wg) / len(g) >= 0.6

    def service(j: int) -> bool:                            # заголовок/штамп/номер листа: _trim_window их не заменяет
        t = decode_garbled(ix.text[j])
        return bool(_HEAD_LINE_RX.match(t) or j in ix.caps_head_lines or _stamp_line(ix.text[j])
                    or _page_num_line(ix.text[j]))

    jb = i - 1
    for h in range(i - 1, max(-1, i - 4), -1):
        # заголовок пункта перед окном (_trim_window оставляет его строкой, kept: в т. ч. вторая строка заголовка)
        if (_HEAD_LINE_RX.match(decode_garbled(ix.text[h])) or h in ix.caps_head_lines) and ix.heading_end(h) >= i - 1:
            rest -= len("".join(ix.norm[h:i]))
            jb = h - 1
            break
    for j, step in ((i + k, 1), (jb, -1)):
        while 0 <= j < len(ix.norm) and (not ix.norm[j] or (service(j) and inside(j))):
            rest -= len(ix.norm[j])                         # такие строки «было» остаются в томе по правилу окна
            j += step
        if rest < 30 or not (0 <= j < len(ix.norm)) or len(ix.norm[j]) < 15 or j in ix.noise or j in ix.holders:
            continue
        if inside(j) and rest >= 0.5 * len(ix.norm[j]):
            return ("«было» длиннее найденного места: цитата продолжается в соседних строках тома — замена оставила бы "
                    "в томе часть старого текста рядом с новым: сократите «было» до изменяемого места или внесите вручную")
    return ""


# ───────────── v0.62 (проверка R_D, R-D-03): тома, не записанные при последней корректировке ─────────────
def unwritten_volumes(project: str, *, meta: dict | None = None) -> dict[str, str]:
    """{номер тома: статус для ТАБЛИЦЫ изменений} — тома последней записи, которые не записаны (файл был открыт в
    другой программе, том не читается) или не загружены (missing_volumes): у их правок нет статуса из перечня, и
    строка не должна ни пропадать, ни получать статус другого тома."""
    if meta is None:
        meta = volume_statuses_meta(project)
    rep = meta.get("report") or {}
    out: dict[str, str] = {}
    for v in rep.get("volumes") or []:
        if isinstance(v, dict) and v.get("error") and not v.get("rows"):
            t = _src_volume_token(Path(str(v.get("volume") or "")))
            if t:
                out[t] = f"в томе: ✗ том не записан — {v['error']}"
    for m in rep.get("missing_volumes") or []:
        t = str((m or {}).get("volume") or "") if isinstance(m, dict) else ""
        if t:
            why = {"duplicate": "загружен в нескольких редакциях", "unrecognized": "не опознан",
                   "foreign_section": "относится к другому разделу"}.get(m.get("reason"), "не загружен")
            out.setdefault(t, f"в томе: ✗ том {t} {why} — правка не внесена")
    return out
