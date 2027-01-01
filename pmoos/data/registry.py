"""Реестр ПРОЕКТНЫХ ПОКАЗАТЕЛЕЙ (фаза 1 по ТЗ 27-30.07.2026).

Смысл: «упор на данные, а не на документы». Из уже проиндексированных томов
вытаскиваются числовые показатели проекта (площади, мощности, сроки, выбросы,
отходы, водопотребление, СЗЗ…) вместе с ПРОВЕНАНСОМ — файл, раздел, страница.
Значения складываются в базу проекта (registry.json), а не в файлы; их можно
править вручную, а при расхождении значений между разделами — выбрать нужное.

Извлечение ДЕТЕРМИНИРОВАННОЕ (регулярные выражения по синонимам показателя),
без ИИ: цифра в документе экспертизы — не то место, где допустимы догадки
модели. ИИ подключается отдельно и только как подсказка (см. suggest_missing).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ..paths import check_directory, is_link_like, project_paths, valid_component
from . import duration, indicator_sources

# ── КАТАЛОГ ПОКАЗАТЕЛЕЙ ─────────────────────────────────────────────────────
# key: (человеческое имя, единица, синонимы для поиска в тексте)
# range — диапазон ПРАВДОПОДОБНЫХ значений (отсекает мусор вроде «трасса
# 100100 км», пришедший из номера/координаты); prefer — разделы, которые
# «владеют» показателем: при расхождении их значение весомее.
INDICATORS: list[dict] = [
    {"key": "area_build", "label": "Площадь застройки", "unit": "м²",
     "range": (1, 5_000_000), "prefer": ["PZU", "PZ", "POS"],
     "syn": [r"площад\w* застройки"]},
    {"key": "area_plot", "label": "Площадь участка (землеотвода)", "unit": "м²",
     "range": (1, 50_000_000), "prefer": ["PPO", "PZU", "PZ"],
     "syn": [r"площад\w* (?:земельного )?участка", r"площад\w* землеотвода",
             r"площад\w* полосы отвода"]},
    {"key": "length_route", "label": "Протяжённость трассы", "unit": "км",
     "range": (0.01, 2_000), "prefer": ["PPO", "TKR", "PZ"],
     "syn": [r"протяж[её]нност\w*", r"длина трассы"],
     # ПРИМЕР 18.09: «10 км» приходило из Водного кодекса («для ручья
     # протяжённостью менее 10 км»), «30/610 км» — длины рек из изысканий
     "skip": r"рек|руч|водоток|русл|исток|усть|водоохранн|лэп|кабел"},
    {"key": "duration", "label": "Продолжительность строительства", "unit": "мес.",
     "range": (0.5, 120), "prefer": ["POS"],
     "syn": [r"продолжительност\w* строительства", r"срок строительства",
             r"общая продолжительност\w* (?:производства )?работ"],
     # Прямые записи срока и заголовки таблицы обрабатывает duration.entries.
    },
    {"key": "workers", "label": "Численность работающих", "unit": "чел.",
     "range": (1, 5_000), "prefer": ["POS"],
     "syn": [r"численност\w* работающих", r"количество (?:рабочих|строителей|работающих)",
             r"общая численност\w*"]},
    {"key": "emission_year", "label": "Валовый выброс ЗВ", "unit": "т/год",
     "range": (0.0001, 100_000), "prefer": ["OOS"],
     "syn": [r"валов\w* выброс\w*", r"суммарн\w* выброс\w*", r"всего выброс\w*",
             r"итого .{0,25}выброс\w*", r"выброс\w* .{0,30}т/год",
             r"масса выброс\w*"]},
    {"key": "emission_sec", "label": "Максимально-разовый выброс", "unit": "г/с",
     "range": (0.000001, 10_000), "prefer": ["OOS"],
     "syn": [r"максимальн\w*[- ]разов\w* выброс\w*", r"выброс\w* .{0,30}г/с",
             r"итого .{0,25}г/с", r"всего .{0,20}г/с"]},
    {"key": "sources_count", "label": "Количество источников выбросов", "unit": "шт.",
     "range": (1, 10_000), "prefer": ["OOS"],
     "syn": [r"количество источников выброс\w*", r"источник\w* выброс\w* .{0,20}шт",
             r"всего источник\w*"]},
    {"key": "waste_year", "label": "Количество отходов", "unit": "т/год",
     "range": (0.0001, 1_000_000), "prefer": ["OOS"],
     "syn": [r"количество отходов", r"образован\w* отходов", r"объ[её]м отходов",
             r"итого .{0,20}отход\w*", r"всего отход\w*", r"масса отход\w*"]},
    {"key": "water_use", "label": "Водопотребление", "unit": "м³/сут",
     "range": (0.001, 100_000), "prefer": ["OOS", "IOS_VK", "POS"],
     "syn": [r"водопотреблени\w*", r"потребность в воде", r"расход воды"]},
    {"key": "water_drain", "label": "Водоотведение", "unit": "м³/сут",
     "range": (0.001, 100_000), "prefer": ["OOS", "IOS_VK", "POS"],
     "syn": [r"водоотведени\w*", r"сброс сточных вод", r"объ[её]м сточных вод"]},
    {"key": "szz", "label": "Размер санитарно-защитной зоны", "unit": "м",
     "range": (5, 3_000), "prefer": ["OOS", "IEI"],
     "syn": [r"санитарно[- ]защитн\w* зон\w*", r"размер сзз", r"санитарн\w* разрыв"],
     # «СЗЗ 1000 м» — радиус запроса о скотомогильниках в справке ветеринарии
     "skip": r"скотомогильн|биотермическ|захоронен|сибиреязв|кладбищ|в каждую сторону|таких объектов"},
    {"key": "noise", "label": "Уровень шума", "unit": "дБА",
     "range": (20, 140), "prefer": ["OOS"],
     "syn": [r"уровен\w* шума", r"шумов\w* воздействи\w*", r"эквивалентн\w* уровен\w*"]},
]

_BY_KEY = {i["key"]: i for i in INDICATORS}

# число с единицей рядом: «12,345 т/год», «1 234.5 м2», «45 дБА»
_NUM = r"\d[\d  ]{0,12}(?:[.,]\d+)?"
_UNIT_ALIASES = {
    "м²": [r"м2", r"м²", r"кв\.?\s*м"], "км": [r"км"], "мес.": [r"мес\w*"],
    "чел.": [r"чел\w*"], "т/год": [r"т/год", r"тонн\w*/год"], "г/с": [r"г/с"],
    "шт.": [r"шт\w*", r"ед\w*"], "м³/сут": [r"м3/сут\w*", r"м³/сут\w*", r"куб\.?\s*м/сут\w*"],
    "м": [r"м(?![²³2-9а-яё])"], "дБА": [r"дба", r"дб"],
}


_HEADER_UNIT_RX = re.compile(
    r"^\s*,\s*\(?\s*(км|м2|м²|м|мес\w*|чел\w*|т/год|г/с|шт\w*|дба)\.?\s*\)?\s*[:–-]?\s+"
    r"(\d{1,3}(?:[\u00a0\u202f ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(?![\d/])", re.I)


def _value_rx(unit: str) -> re.Pattern:
    alts = "|".join(_UNIT_ALIASES.get(unit, [re.escape(unit)]))
    return re.compile(rf"({_NUM})\s*(?:{alts})\b", re.I)


def _norm_num(s: str) -> str:
    v = re.sub(r"[   ]", "", (s or "")).replace(",", ".").rstrip(".")
    # «10.0» и «10» — одно значение (иначе ложное «расхождение» 10.0 ↔ 10 мес.)
    if re.fullmatch(r"\d+\.\d+", v):
        v = v.rstrip("0").rstrip(".")
    return v


def registry_path(project: str):
    return project_paths(project)["root"] / "registry.json"


class RegistryUnreadable(RuntimeError):
    """registry.json есть, но не прочитан — записывать поверх него нельзя (пропали бы остальные показатели)."""


def load_registry(project: str, *, strict: bool = False) -> dict:
    reg = _read_registry(project, strict=strict)
    indicator_sources.review(project, reg)
    return reg


def _read_registry(project: str, *, strict: bool = False) -> dict:
    """Реестр показателей объекта. Круг 2 (v0.63): чтение с повторами — в миг замены файла Windows отвечает читателю
    отказом, и раньше страница на этот миг получала пустой реестр. strict=True — для путей «прочитать — изменить —
    записать»: файл есть, но не читается — RegistryUnreadable вместо пустого реестра (иначе одно вписанное значение
    записалось бы поверх всех собранных)."""
    import time
    p = registry_path(project)
    if not p.exists():
        return {"project": project, "indicators": {}}
    last: Exception | None = None
    for _ in range(5):
        try:
            reg = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(reg, dict):
                raise ValueError("в файле не словарь")
            return reg
        except Exception as e:  # noqa: BLE001 — занят, обрезан или испорчен
            last = e
            time.sleep(0.1)
    if strict:
        raise RegistryUnreadable(
            f"реестр показателей не прочитан ({type(last).__name__}) — значение не записано, чтобы не стереть остальные "
            f"показатели. Повторите через несколько секунд; если повторяется — файл {p} повреждён: удалите его и "
            f"нажмите «Собрать показатели» (вписанные вручную значения придётся ввести снова)")
    return {"project": project, "indicators": {}}


def save_registry(project: str, reg: dict) -> None:
    import os
    p = registry_path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    reg["updated_at"] = datetime.now().isoformat(timespec="seconds")
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    # v0.63, D-09: в Windows замена падает PermissionError, если другой процесс в этот миг читает файл (интерфейс
    # опрашивает реестр каждые 2,5 с, а пишет его и фоновая индексация) — повторы, как у answers.json
    import time as _time
    for _ in range(8):
        try:
            tmp.replace(p)
            return
        except PermissionError:
            _time.sleep(0.15)
    tmp.replace(p)


def _scan_text(text: str, ind: dict) -> list[str]:
    """Значения показателя в тексте чанка: синоним рядом с числом+единицей."""
    if ind.get("key") == "duration":
        return [_norm_num(v) for v, _ in duration.entries(text)]
    low = (text or "").lower().replace("\u00a0", " ").replace("\u202f", " ")
    rx_val = _value_rx(ind["unit"])
    out: list[str] = []
    for syn in ind["syn"]:
        for m in re.finditer(syn, low):
            # окно после упоминания показателя: значение обычно правее. ОКНО
            # ОБРЫВАЕТСЯ НА ГРАНИЦЕ ПРЕДЛОЖЕНИЯ — иначе «выброс … т/год»
            # подхватывал число из соседней фразы про отходы (проверено).
            window = low[m.end(): m.end() + 160]
            # ЕДИНИЦА ПЕРЕД ЧИСЛОМ — строка ТЭП «Протяженность, м   5920» (ТКР.АД;
            # тестировщик №4: длины 5920 и 3827,05 м не находились, в ответы шли
            # 6,35 и 3,397 км из ПОС). Метры для показателя в км пересчитываются
            hm = _HEADER_UNIT_RX.match(window)
            if hm:
                unit_h, raw = hm.group(1).strip().lower(), hm.group(2)
                val_h = _norm_num(raw)
                ok_unit = any(re.fullmatch(a, unit_h, re.I) for a in _UNIT_ALIASES.get(ind["unit"], [re.escape(ind["unit"])]))
                try:
                    if ind["unit"] == "км" and unit_h == "м":
                        val_h = _norm_num(f"{float(val_h) / 1000:.5f}")
                        ok_unit = True
                    lo, hi = ind.get("range", (None, None))
                    before_h = re.split(r"[.;:]\s", low[max(0, m.start() - 90): m.start()])[-1]
                    if ok_unit and (lo is None or lo <= float(val_h) <= hi) and not (
                            ind.get("skip") and re.search(ind["skip"], before_h + low[m.start(): m.end()])):
                        out.append(val_h)
                        continue
                except ValueError:
                    pass
            cut = re.search(r"[.;]\s", window)
            if cut:
                window = window[: cut.start()]
            hit = rx_val.search(window)
            if hit:
                # ЧУЖОЙ КОНТЕКСТ: показатель относится не к объекту (река, одно
                # сооружение, справка о скотомогильниках) либо число — порог
                # нормы («менее 10 км», «до 50 м»), а не значение
                before = low[max(0, m.start() - 90): m.start()]
                before = re.split(r"[.;:]\s", before)[-1]      # только своё предложение
                ctx = before + low[m.start(): m.end()] + window[: hit.start()]
                if ind.get("skip") and re.search(ind["skip"], ctx):
                    continue
                if re.search(r"(?:менее|более|свыше|не более|не менее|до|от)\s*$", window[: hit.start()]):
                    continue
                val = _norm_num(hit.group(1))
                lo, hi = ind.get("range", (None, None))
                if lo is not None:          # отсекаем неправдоподобное
                    try:
                        if not (lo <= float(val) <= hi):
                            continue
                    except ValueError:
                        continue
                out.append(val)
    return out


def extract_from_index(project: str, cfg=None, *, progress=None,
                       limit_chunks: int = 0) -> dict:
    """Пройти по чанкам проекта и собрать КАНДИДАТОВ значений с провенансом."""
    from ..config import load_config
    from ..index.vectorstore import VectorStore, collection_name
    from ..index.reindex_guard import read_state_strict
    from ..ingest import workbook
    state = read_state_strict(project)
    old = workbook.old_books(state)
    if old:
        raise ValueError(workbook.update_notice(old))
    from ..versioning.versions import inactive_files
    # В индексе хранятся все редакции. Для автосбора действует тот же
    # выбор специалиста, что и при поиске источников ответа.
    inactive = inactive_files(project)
    reg = _read_registry(project, strict=True)
    excel_points = []
    cfg = cfg or load_config()
    store = VectorStore(cfg, dim=1024)
    client = store.client()
    coll = collection_name(project)
    inds = reg.setdefault("indicators", {})
    for i in INDICATORS:                       # кандидатов пересобираем заново
        rec = inds.setdefault(i["key"], {})
        rec["label"], rec["unit"] = i["label"], i["unit"]
        rec["candidates"] = []

    seen = 0
    offset = None
    # try/finally ОБЯЗАТЕЛЕН (ревью): ошибка в scroll (например, коллекции ещё
    # нет) оставляла клиент открытым — embedded-Qdrant однопроцессный, и
    # индексация из другого процесса навсегда получала «база занята»
    try:
        while True:
            pts, offset = client.scroll(collection_name=coll, with_payload=True,
                                        with_vectors=False, limit=512, offset=offset)
            for p in pts:
                pl = p.payload or {}
                name = str(pl.get("file") or "")
                if name.lower().endswith(workbook.EXTENSIONS):
                    from ..index.registry_sync import matching_points, pending
                    if pending(state) or state.get("edition_conflict") or not matching_points(state, [pl]):
                        raise ValueError(workbook.update_notice([name]))
                    excel_points.append({k: pl.get(k) for k in ("project", "file", "loc", "chunk_index",
                                                                 "raw_sha", "doc_sha", "excel_rule")})
                if pl.get("file") in inactive:
                    continue
                text = pl.get("text", "") or ""
                if not text:
                    continue
                for ind in INDICATORS:
                    if ind["key"] == "duration":
                        hits = ((_norm_num(v), quote) for v, quote in duration.entries(text))
                    else:
                        hits = ((v, "") for v in _scan_text(text, ind))
                    for val, quote in hits:
                        inds[ind["key"]]["candidates"].append({
                            "value": val, "unit": ind["unit"],
                            "file": pl.get("file", ""), "section": pl.get("section", ""),
                            "loc": pl.get("loc", ""), "chunk_id": str(p.id),
                            **(indicator_sources.point(pl, p.id) if name.lower().endswith(workbook.EXTENSIONS) else {}),
                            "quote": quote,
                        })
                seen += 1
                if progress and seen % 500 == 0:
                    progress(seen, f"Просмотрено фрагментов: {seen}")
            if offset is None or (limit_chunks and seen >= limit_chunks):
                break
    finally:
        store.close()

    if not limit_chunks:
        expected = {name for name, info in (state.get("files") or {}).items()
                    if name.lower().endswith(workbook.EXTENSIONS) and info.get("status") == "done"}
        absent = expected - {pl["file"] for pl in excel_points}
        invalid = absent | workbook.unverified(project, excel_points)
        if invalid:
            raise ValueError(workbook.update_notice(sorted(invalid)))

    # схлопываем одинаковые значения, считаем встречаемость и расхождения
    for key, rec in inds.items():
        rec.pop("excel_review", None)
        rec.pop("prior_excel_variants", None)
        rec.pop("prior_excel", None)
        agg: dict[str, dict] = {}
        for c in rec.get("candidates", []):
            a = agg.setdefault(c["value"], {"value": c["value"], "unit": c["unit"],
                                            "count": 0, "sources": []})
            a["count"] += 1
            evidence = {k: c[k] for k in ("file", "section", "loc")}
            if c["quote"]:
                evidence["quote"] = c["quote"]
            indicator_sources.proof(key, c, evidence)
            if (c["quote"] or "excel_rule" in c) and evidence in a["sources"]:
                continue
            if len(a["sources"]) < 8:
                a["sources"].append(evidence)
        if key == "duration":
            rec["direct_duration"] = True
            for candidate in agg.values():
                candidate["sources"].sort(key=lambda s: s.get("section") != "POS")
        # порядок вариантов: сначала из «профильного» раздела (ПОС владеет
        # сроками, ООС — выбросами и т.д.), затем по частоте встречаемости
        prefer = (_BY_KEY.get(key, {}).get("prefer") or [])

        def _rank(v: dict) -> tuple:
            secs = {s.get("section", "") for s in v.get("sources", [])}
            pri = min((prefer.index(s) for s in secs if s in prefer), default=99)
            return (pri, -v["count"])

        rec["variants"] = sorted(agg.values(), key=_rank)
        # ручной ввод и осознанный выбор варианта переживают пересбор, их
        # РАЗРЕШЁННЫЙ конфликт не «воскресает» (ревью: авто-сбор после каждой
        # индексации молча откатывал решение пользователя и снова ставил ⚠)
        if rec.get("source") in ("manual", "chosen"):
            rec["conflict"] = False
        else:
            if (rec.get("provenance") or {}).get("file") in inactive:
                # У новой редакции снимка листа может уже не быть.
                rec.pop("scan", None)
            rec["conflict"] = len(rec["variants"]) > 1
            if rec["variants"]:
                top = rec["variants"][0]
                rec["value"] = top["value"]
                rec["source"] = "auto"
                rec["provenance"] = top["sources"][0] if top["sources"] else {}
            elif rec.get("source") == "auto":
                # прежнее авто-значение больше ничем не подтверждено (кандидат
                # отсеян как чужой контекст) — не держим его в реестре
                rec["value"] = ""
                rec["provenance"] = {}
                rec["source"] = None
        rec.pop("candidates", None)             # в файле держим только сводку

    # СНИМКИ ЛИСТОВ-ИСТОЧНИКОВ сохраняем СЕЙЧАС: индексатор вызывает сбор до
    # удаления исходников, а без этого кнопка «Показать лист-источник» была
    # мертва в дефолтной конфигурации (ревью). ~13 PNG на проект — копейки.
    scans_dir = project_paths(project)["root"] / "scans"
    def save_page(png, evidence):
        # Выбор варианта или параллельный сбор не должен подменять
        # уже показанный лист другим из-за одинакового номера варианта.
        name = _page_identity(png, evidence) + ".png"
        check_directory(scans_dir)
        scans_dir.mkdir(parents=True, exist_ok=True)
        path = scans_dir / name
        if not path.exists():
            with path.open("xb") as f:
                f.write(png)
        return "scans/" + name

    for key, rec in inds.items():
        prov = rec.get("provenance") or {}
        try:
            png = (render_source_page(project, prov["file"], prov.get("loc", ""))
                   if prov.get("file") and rec.get("source") != "manual" and not indicator_sources.is_book(prov) else None)
            if png:
                rec["scan"] = save_page(png, prov)
            elif rec.get("source") not in ("manual", "chosen"):
                rec.pop("scan", None)
        except Exception:  # noqa: BLE001 — снимок вторичен, сбор важнее
            pass
        # СНИМКИ ДЛЯ КАЖДОГО ВАРИАНТА (ТЗ 05.09: «нужно видеть, откуда эти
        # данные, чтобы подтвердить/выбрать значение — лист/скан/документ»)
        for i, v in enumerate(rec.get("variants") or []):
            sources = v.get("sources") or []
            mixed = any(map(indicator_sources.is_book, sources))
            if not mixed and i >= 6:
                continue
            for j, src in enumerate(sources if mixed else sources[:1]):
                if not src.get("file") or indicator_sources.is_book(src):
                    continue
                try:
                    png_v = render_source_page(project, src["file"], src.get("loc", ""))
                    if png_v:
                        scan = save_page(png_v, src)
                        if mixed:
                            src["scan"] = scan
                        if j == 0:
                            v["scan"] = scan
                except Exception:  # noqa: BLE001
                    continue

    reg["scanned_chunks"] = seen
    with registry_lock(project):                # v0.62/v0.63, D-09: ввод эксперта за время сбора — поверх собранного;
        if excel_points:
            editions = indicator_sources.Editions(project)
            for key, rec in inds.items():
                for variant in rec["variants"]:
                    for source in variant["sources"]:
                        issue = editions.reason(source, key, variant["value"], variant["unit"])
                        if issue:
                            raise ValueError(issue)
        _keep_expert_values(project, inds)      # замок общий для всех процессов (сервер и фоновая индексация)
        if duration.review(inds["duration"]):
            inds["duration"]["conflict"] = True
        save_registry(project, reg)
    indicator_sources.review(project, reg)
    return reg


def _exact_file(folder: Path, file: str) -> Path | None:
    parts = str(file).replace("\\", "/").split("/")
    if not all(valid_component(part) for part in parts):
        return None
    try:
        for part in parts:
            check_directory(folder)
            folder = folder / part
        if not is_link_like(folder.lstat()) and folder.is_file():
            return folder
    except (OSError, ValueError):
        return None
    return None


def _page_identity(png: bytes, prov: dict) -> str:
    address = json.dumps([prov.get("file"), prov.get("loc")], ensure_ascii=False).encode()
    digest = hashlib.sha256(address + b"\0")
    digest.update(png)
    return digest.hexdigest()


def source_page(project: str, scan: str | None, prov: dict) -> bytes | None:
    """Старые имена сканов переиспользовались. При наличии документа сверяться с ним."""
    saved = None
    if scan and re.fullmatch(r"scans/[\w-]+\.png", str(scan)):
        path = _exact_file(project_paths(project)["root"], scan)
        if path:
            saved = path.read_bytes()
            if re.fullmatch(r"[a-f0-9]{64}", path.stem):
                if _page_identity(saved, prov) == path.stem:
                    return saved
                saved = None
    return render_source_page(project, prov.get("file", ""), prov.get("loc", "")) or saved


def render_source_page(project: str, file: str, loc: str) -> bytes | None:
    """PNG-снимок ЛИСТА-ИСТОЧНИКА (ТЗ: «файл и скан/фото листа откуда данные»).

    Работает, пока исходник лежит в tmp_uploads проекта; после «Очистить
    временные файлы» вернёт None — тогда UI честно говорит, что скан недоступен."""
    import re as _re
    if not file:
        return None
    src = _exact_file(project_paths(project)["uploads"], file)
    if not src:
        return None
    if src.suffix.lower() != ".pdf":
        if src.suffix.lower() in (".jpg", ".jpeg", ".png"):
            try:
                return src.read_bytes()
            except OSError:
                return None
        if src.suffix.lower() in (".tif", ".tiff", ".bmp"):
            # браузер не показывает tiff/bmp — конвертируем в PNG (ревью)
            try:
                import io
                from PIL import Image
                buf = io.BytesIO()
                Image.open(str(src)).convert("RGB").save(buf, format="PNG")
                return buf.getvalue()
            except Exception:  # noqa: BLE001
                return None
        return None
    m = _re.search(r"стр\.\s*(\d+)", loc or "")
    if not m:
        return None
    page_no = int(m.group(1))
    try:
        import fitz
        doc = fitz.open(str(src))
        try:
            if not (1 <= page_no <= doc.page_count):
                return None
            pix = doc[page_no - 1].get_pixmap(dpi=120)
            return pix.tobytes("png")
        finally:
            doc.close()
    except Exception:  # noqa: BLE001
        return None


def _edit_row(project, key, stamp, error):
    # Фильтрация источников меняет только видимую строку. Записи по другим
    # показателям, в том числе старые решения, при сохранении не трогаем.
    from copy import deepcopy
    reg = _read_registry(project, strict=True)
    rec = reg.setdefault("indicators", {}).setdefault(key, {})
    current = deepcopy(rec)
    indicator_sources.review(project, {"indicators": {key: current}})
    if stamp is not None and row_stamp(current) != stamp:
        raise ValueError(error)
    return reg, rec, current


def set_value(project: str, key: str, value: str, *, unit: str = "",
              note: str = "", stamp: str | None = None) -> dict:
    """Ручной ввод/правка значения (ТЗ: «возможность внесения вручную»)."""
    with registry_lock(project):                # v0.62/v0.63, D-09: чтение-изменение-запись — под общим замком
        reg, rec, _ = _edit_row(project, key, stamp,
            "Показатель изменился. Обновите данные перед ручным вводом.")
        meta = _BY_KEY.get(key, {})
        rec.setdefault("label", meta.get("label", key))
        rec["unit"] = unit or rec.get("unit") or meta.get("unit", "")
        rec["value"] = _norm_num(value)
        rec["source"] = "manual"
        rec.pop("exact_source", None)
        rec.pop("excel_review", None)
        rec.pop("scan", None)
        rec["note"] = note
        rec["provenance"] = {"file": "введено вручную", "section": "", "loc": ""}
        rec["conflict"] = False
        save_registry(project, reg)
    indicator_sources.review(project, reg)
    return reg


def row_stamp(rec: dict) -> str:
    """Версия строки, которую видел специалист перед открытием листа и выбором."""
    return hashlib.sha256(json.dumps(rec, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def choose_variant(project: str, key: str, value: str, *, stamp: str | None = None,
                   source_index: int | None = None) -> dict:
    """Выбрать, какое из расходящихся значений считать верным."""
    with registry_lock(project):                # v0.62/v0.63, D-09
        reg, rec, current = _edit_row(project, key, stamp,
            "Показатель изменился. Обновите данные и ещё раз проверьте лист.")
        if key == "duration" and duration.needs_collection(rec):
            raise ValueError("Сначала соберите показатели из базы заново и проверьте лист со сроком.")
        for v in current.get("variants", []):
            if v["value"] == value:
                sources = v.get("sources") or [{}]
                if source_index is None:
                    if len(sources) > 1 and any(map(indicator_sources.is_book, sources)):
                        raise ValueError("У значения несколько источников. Укажите нужный документ и строки.")
                    source_index = 0
                if type(source_index) is not int or not 0 <= source_index < len(sources):
                    raise ValueError("Источник изменился. Обновите варианты и проверьте документ.")
                rec["value"] = value
                rec["source"] = "chosen"
                rec.pop("excel_review", None)
                rec["unit"] = v.get("unit") or rec.get("unit", "")
                rec.pop("note", None)
                rec.pop("scan", None)
                scan = sources[source_index].get("scan") or (v.get("scan") if source_index == 0 else None)
                if scan:
                    rec["scan"] = scan
                if any(map(indicator_sources.is_book, sources)):
                    rec["exact_source"] = True
                else:
                    rec.pop("exact_source", None)
                rec["provenance"] = sources[source_index]
                rec["conflict"] = False
                break
        else:
            raise ValueError("Такого варианта больше нет. Обновите показатели и проверьте источник.")
        save_registry(project, reg)
    indicator_sources.review(project, reg)
    return reg


def conflicts(project: str) -> list[dict]:
    """Показатели, у которых разделы дают РАЗНЫЕ значения (кросс-сверка)."""
    reg = load_registry(project)
    out = []
    for key, rec in (reg.get("indicators") or {}).items():
        if rec.get("conflict") and len(rec.get("variants", [])) > 1:
            out.append({"key": key, "label": rec.get("label", key),
                        "unit": rec.get("unit", ""), "variants": rec["variants"]})
    return out


def summary(project: str) -> dict:
    reg = load_registry(project)
    inds = reg.get("indicators") or {}
    filled = [k for k, r in inds.items() if str(r.get("value", "")).strip() and not r.get("excel_blocked")]
    return {"всего показателей": len(INDICATORS),
            "заполнено": len(filled),
            "не найдено": len(INDICATORS) - len(filled),
            "расхождений": len(conflicts(project)),
            "просмотрено фрагментов": reg.get("scanned_chunks", 0)}


# ─────────── v0.62, D-09: ввод эксперта во время сбора показателей не теряется ───────────
import threading as _threading

_REG_LOCK = _threading.RLock()     # ручной ввод / выбор варианта / итог сбора — в процессе интерфейса по очереди
REG_LOCK_TIMEOUT = 20.0            # с: сколько ждать общий замок реестра (сама запись — доли секунды)


def registry_lock(project: str, timeout: "float | None" = None):
    """v0.63, D-09 (остаток): замок на чтение-слияние-запись registry.json, общий для ВСЕХ процессов — интерфейса
    (ручной ввод, выбор варианта, «Собрать показатели») и фоновой индексации (автосбор в её конце). Раньше между
    процессами действовало только «перечитать перед записью», и значение, вписанное в ту же долю секунды, могло
    пропасть. Замок — блокировка ОС на файле registry.json.lock: процесс умер — замок снят сам. Не взят за timeout
    секунд — filelock.LockBusy с понятным текстом (значение не записано — повторить)."""
    from ..core.filelock import file_lock
    p = registry_path(project)
    return file_lock(p.with_name(p.name + ".lock"), timeout=REG_LOCK_TIMEOUT if timeout is None else timeout,
                     what="реестр показателей объекта")


def _keep_expert_values(project: str, inds: dict) -> None:
    """Перед сохранением собранного: значения, которые эксперт вписал или выбрал (source manual/chosen) в файле
    реестра — в том числе ЗА ВРЕМЯ сбора (десятки секунд), — переносятся поверх собранного. Раньше сбор писал свою
    копию, прочитанную в начале, и ручное значение молча пропадало. Вызывается под registry_lock — общим замком всех
    процессов (v0.63): между этим чтением и записью никто другой реестр не меняет."""
    fresh = (_read_registry(project, strict=True).get("indicators") or {})   # не прочитан — сбор не затирает ручное
    for key, frec in fresh.items():
        if not isinstance(frec, dict) or frec.get("source") not in ("manual", "chosen"):
            continue
        rec = inds.setdefault(key, {})
        if frec.get("source") == "manual" or rec.get("provenance") != frec.get("provenance"):
            rec.pop("scan", None)
            if frec.get("source") == "chosen" and frec.get("scan"):
                rec["scan"] = frec["scan"]
        for k in ("value", "source", "provenance", "note", "unit", "exact_source"):
            if k in frec:
                rec[k] = frec[k]
            else:
                rec.pop(k, None)
        rec["conflict"] = False
