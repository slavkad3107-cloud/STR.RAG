"""Просмотр конкретной страницы PDF из той же редакции, что и в индексе."""
from __future__ import annotations

import base64
from copy import deepcopy
from contextlib import closing
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import stat
import threading

from ..paths import check_directory, is_link_like, project_slug
from .issue_sources import _editions, _relative, _root, _sha

MAX_PDF_BYTES = 256 * 1024**2
_MAX_INDEX_BYTES = 32 * 1024**2
_MAX_EDGE = 3072
# PDFium не допускает параллельных обращений даже к разным документам.
# Берём замок до чтения больших файлов, чтобы не держать несколько копий.
_PDF_LOCK = threading.Lock()
# Только данные последнего расчёта, его состава ПД и последней таблицы ПОС.
# При просмотре вход под _PDF_LOCK после чтения и хеширования файла.
# Повторный выбор редакции и проверка байтов обязательны и при попадании.
_WASH_LAST = {}


def _wash_analysis(kind, analyze, raw, page, digest, *, prepare=None):
    key = (analyze, page, digest)
    saved = _WASH_LAST.get(kind)
    if saved and saved[0] == key:
        return deepcopy(saved[1])
    result = prepare() if prepare is not None else analyze(raw, page)
    _WASH_LAST[kind] = (key, deepcopy(result))
    return result


def _wash_result(raw, page, digest, *, link, payment):
    from . import wash_review, wash_link_review, wash_fee
    # Отдельный вызов просмотра состава без предшествующего расчёта
    # сохраняет собственную проверку без таблиц 4.1 и 5.2.
    if link:
        basis = _WASH_LAST.get("basis")
        prepare = None
        if basis and basis[0] == (wash_review._verified, page, digest):
            prepare = lambda: wash_link_review.present(raw, deepcopy(basis[1]))
        return _wash_analysis("oos", wash_link_review.analyze, raw, page, digest, prepare=prepare)
    if payment:
        return wash_fee.analyze(raw, page)
    from .wash_documents import links
    result = wash_review.analyze(raw, page)
    result["documents"] = links(raw, result)
    return result


_CHANGED = "Источник изменился во время проверки. Откройте страницу ещё раз."
_BAD_INDEX = "Не удалось подтвердить документ в индексе. Проверьте объект и завершите индексацию."
_BAD_SHA = "Контрольная сумма PDF не совпадает с индексом. Выберите ту же редакцию документа."


def check_size(n: int) -> None:
    """Ноль допустим в HTTP-запросе на просмотр локального файла."""
    if type(n) is not int or not 0 <= n <= MAX_PDF_BYTES:
        raise ValueError("Для просмотра выберите PDF размером до 256 МБ.")


def _signature(info):
    if not stat.S_ISREG(info.st_mode) or is_link_like(info) or info.st_nlink != 1:
        raise ValueError("Для просмотра нужен обычный файл без ссылок.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _inspect(root: Path, relative: str):
    """Проверяем каждую папку, включая промежуточные каталоги внутри загрузки."""
    parts = relative.split("/")
    folder = root
    for part in parts[:-1]:
        folder /= part
        check_directory(folder)
    path = folder / parts[-1]
    try:
        return _signature(path.lstat())
    except FileNotFoundError:
        return None


def _read(root: Path, relative: str, stamp) -> bytes:
    """PDFium получит те же байты, что и SHA-256. Ограничиваем чтение и при росте файла."""
    path = root / relative
    size = stamp[2]
    with path.open("rb") as stream:
        if stamp != _signature(os.fstat(stream.fileno())):
            raise ValueError(_CHANGED)
        data = stream.read(size + 1)
        if len(data) != size or stamp != _signature(os.fstat(stream.fileno())):
            raise ValueError(_CHANGED)
    if stamp != _inspect(root, relative):
        raise ValueError(_CHANGED)
    return data


def _unchanged(root, relative, stamp, digest):
    """Повторно сверяем PDF после долгого разбора. Размер и время не определяют редакцию."""
    if _inspect(root, relative) != stamp:
        raise ValueError(_CHANGED)
    remaining = stamp[2]
    h = hashlib.sha256()
    with (root / relative).open("rb") as stream:
        if _signature(os.fstat(stream.fileno())) != stamp:
            raise ValueError(_CHANGED)
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ValueError(_CHANGED)
            remaining -= len(chunk)
            h.update(chunk)
        if stream.read(1) or _signature(os.fstat(stream.fileno())) != stamp:
            raise ValueError(_CHANGED)
    if h.hexdigest() != digest or _inspect(root, relative) != stamp:
        raise ValueError(_CHANGED)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError(_BAD_INDEX)
    return result


def _index_state(project):
    try:
        # _root проверяет владельца по реестру либо описи. До их открытия
        # исключаем перенаправление метаданных за пределы профиля.
        env = os.environ.get("PMOOS_DATA_DIR", "").strip()
        base = Path(env).expanduser() if env else Path.home() / ".pmoos-rag"
        check_directory(base)
        _inspect(base, "projects.json")
        _inspect(base, f"projects/{project_slug(project)}/inventory.json")
        root = _root(project)
        _inspect(root, "versions.json")
        stamp = _inspect(root, "index_state.json")
        if not stamp or stamp[2] > _MAX_INDEX_BYTES:
            raise ValueError(_BAD_INDEX)
        data = _read(root, "index_state.json", stamp)
        state = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique)
        if state.get("status") != "done" or state.get("error"):
            raise ValueError(_BAD_INDEX)
        if not isinstance(state.get("files"), dict) or not state["files"]:
            raise ValueError(_BAD_INDEX)
        return root, state
    except Exception as exc:
        raise ValueError(_BAD_INDEX) from exc


def _index_entry(project, name, *, registered=False):
    root, state = _index_state(project)
    try:
        matches = [(_relative(k), v) for k, v in state["files"].items()
                   if k.replace("\\", "/").casefold() == name.casefold()]
        if len(matches) != 1 or matches[0][0] != name:
            raise ValueError(_BAD_INDEX)
        info = matches[0][1]
        if info.get("status") != "done" or info.get("error"):
            raise ValueError(_BAD_INDEX)
        disabled = _editions(root, (), [name] if registered else (), exact=registered, project=project)
    except Exception as exc:
        raise ValueError(_BAD_INDEX) from exc
    if name.casefold() in disabled or name.rsplit("/", 1)[-1].casefold() in disabled:
        raise ValueError("Эта редакция отключена. Проверьте текущий источник.")
    return root, state.get("index_generation"), _sha(info.get("raw_sha"))


def _indexed(project, name, digest):
    root, generation, actual = _index_entry(project, name)
    if not digest or digest != actual:
        raise ValueError(_BAD_SHA)
    return root, generation


def _render(data, number, *, details=None, binary=False):
    """Один растр для просмотра PDF и быстрого листа. Обе точки входа держат _PDF_LOCK."""
    try:
        import pypdfium2 as pdfium
    except (ImportError, OSError) as exc:
        raise ValueError("Для просмотра PDF восстановите установку программы (pypdfium2).") from exc
    try:
        with closing(pdfium.PdfDocument(data)) as doc:
            pages = len(doc)
            if number <= pages:
                with closing(doc[number - 1]) as page:
                    width, height = page.get_size()
                    if not all(math.isfinite(x) and 0 < x <= 14400 for x in (width, height)):
                        raise ValueError("Недопустимый размер листа PDF.")
                    scale = min(3, _MAX_EDGE / max(width, height))
                    with closing(page.render(scale=scale)) as bitmap, bitmap.to_pil() as image:
                        buf = BytesIO()
                        image.save(buf, format="PNG")
                        if details is not None:
                            from .pdf_signs import for_display
                            details.update(for_display(page, image))
                        png = buf.getvalue()
                        if binary:
                            return pages, png
                        return pages, "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    except Exception as exc:
        raise ValueError("Не удалось показать страницу. Проверьте целостность PDF, размер листа и защиту паролем.") from exc
    raise ValueError(f"Укажите номер страницы PDF от 1 до {pages}.")


def read_page(project: str, name: str, sha256: str, page: int, raw: bytes | None = None,
              *, noise: bool = False, waste: bool = False, staff: bool = False,
              staff_pos: bool = False, staff_waste: bool = False, mass: bool = False,
              tkr: bool = False, diesel: bool = False, fee: bool = False, wash: bool = False,
              wash_fee: bool = False, fee_summary: bool = False, navigation=None, mass_guard=None,
              noise_guard=None, wash_link: bool = False, wash_pos: bool = False, duration: bool = False,
              signs: bool = False) -> dict:
    """Номер физической страницы начинается с 1. Копия из браузера остаётся в памяти."""
    if sum(map(bool, (noise, waste, mass, tkr, staff, staff_pos, staff_waste, diesel,
                      fee, wash, wash_fee, fee_summary, navigation, wash_link, wash_pos, duration))) > 1:
        raise ValueError("Выберите один вид проверки страницы.")
    name = _relative(name)
    if not name.lower().endswith(".pdf"):
        raise ValueError("Просмотр страниц доступен для PDF.")
    if type(page) is not int or page < 1:
        raise ValueError("Укажите целый номер страницы PDF, начиная с 1.")
    digest = _sha(sha256)
    if raw is not None:
        if not isinstance(raw, bytes) or not raw:
            raise ValueError("Выберите непустой файл PDF.")
        check_size(len(raw))
    with _PDF_LOCK:
        root, generation = _indexed(project, name, digest)
        origin = "Выбранная копия без сохранения"
        local = None
        if raw is None:
            try:
                for folder, origin in (("tmp_uploads", "Загрузки проекта"),
                                       ("corr_sources/_orig", "Оригинал для корректировки")):
                    relative = f"{folder}/{name}"
                    local = _inspect(root, relative)
                    if local is not None:
                        check_size(local[2])
                        raw = _read(root, relative, local)
                        break
            except OSError as exc:
                raise ValueError("Исходный PDF недоступен. Проверьте права доступа и состояние файла.") from exc
            if raw is None:
                return dict(missing=True, reason="PDF в объекте не сохранён. Выберите исходный файл для сверки.")
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(_BAD_SHA)
        if not raw.startswith(b"%PDF-"):
            raise ValueError("В выбранном файле не найден заголовок PDF.")
        if duration:
            from .duration_review import analyze
            result = analyze(raw, page)
        elif tkr:
            from .tkr_review import analyze
            result = analyze(raw, page, name)
        elif wash or wash_fee or wash_link:
            result = _wash_result(raw, page, digest, link=wash_link, payment=wash_fee)
        elif noise or waste or mass or staff or staff_pos or staff_waste or diesel or fee or fee_summary or wash_pos:
            if wash_pos:
                from .wash_pos_review import analyze
            elif fee_summary:
                from .cost_review import analyze
            elif fee:
                from .fee_review import analyze
            elif diesel:
                from .diesel_review import analyze
            elif mass:
                from .mass_review import analyze
            elif staff_waste:
                from .staff_waste_review import analyze
            elif staff_pos:
                from .staff_pos_review import analyze
            elif staff:
                from .staff_review import analyze
            elif waste:
                from .waste_review import analyze
            else:
                from .noise_review import analyze
            if wash_pos:
                result = _wash_analysis("pos", analyze, raw, page, digest)
            else:
                result = analyze(raw, page)
            if noise and noise_guard is not None:
                result = noise_guard(result, raw)
            if mass and mass_guard is not None:
                # Тот же проверенный буфер под блокировкой PDF, без повторного чтения файла.
                result = mass_guard(result, raw)
        else:
            details = {}
            pages, image = _render(raw, page, details=details) if signs else _render(raw, page)
            result = dict(pages=pages, image=image, **details)
            # Составление списка листов может занять время. Перепроверяем
            # подлинник и редакцию только после завершения этой работы.
            if navigation is not None:
                result["navigation"] = navigation(pages, raw)
        try:
            if local is not None:
                _unchanged(root, relative, local, digest)
        except OSError as exc:
            raise ValueError(_CHANGED) from exc
        if _indexed(project, name, digest) != (root, generation):
            raise ValueError(_CHANGED)
        return dict(file=name, sha256=digest, page=page, origin=origin, **result)
