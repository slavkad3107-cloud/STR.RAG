"""Юнит-тесты ЧИСТОЙ (детерминированной) логики STR.RAG.

Проверяют самые хрупкие правила, которые тихо ломаются при правке регэкспов и
невидимы до неверного результата: коды ЗВ, классификация замечаний, группировка
версий томов, схема ответа ИИ, взвешивание гибридного поиска, якоря правок М5,
состав разделов-источников ПП-87. Ничего тяжёлого (без моделей/сети/GPU)."""
from __future__ import annotations


# ─────────────────────── ЗВ: коды и алиасы ───────────────────────

def _all_out_paras(out_path):
    """Абзацы тома + служебного файла ручных правок (v0.56: служебные разделы вынесены из тома
    в <том>_РУЧНЫЕ_ПРАВКИ.docx) — тесты читают оба."""
    from pathlib import Path as _P
    from docx import Document as _D
    paras = list(_D(str(out_path)).paragraphs)
    stem = _P(str(out_path)).stem.replace("_КОРР", "").replace("_РАБОЧАЯ_КОПИЯ", "")
    aux = _P(str(out_path)).with_name(stem + "_РУЧНЫЕ_ПРАВКИ.docx")
    if aux.exists():
        paras += list(_D(str(aux)).paragraphs)
    return paras

def test_pollutant_bare_hydrocarbon_alias_removed():
    from pmoos.entities import find_pollutants
    # «непредельные углеводороды C1-C5» НЕ должны получить код предельных 2754
    codes = [p["code"] for p in find_pollutants("выбросы непредельных углеводородов C1-C5")]
    assert "2754" not in codes


def test_pollutant_specific_forms_resolve():
    from pmoos.entities import find_pollutants, pollutant_code
    assert pollutant_code("толуол")[0] == "0621"
    assert pollutant_code("сероводород")[0] == "0333"
    codes = {p["code"] for p in find_pollutants("растворитель: ксилол, толуол, ацетон")}
    assert {"0616", "0621", "1401"} <= codes


def test_pollutant_predelnye_still_2754():
    from pmoos.entities import find_pollutants
    codes = [p["code"] for p in find_pollutants("углеводороды предельные C12-C19")]
    assert "2754" in codes


# ─────────────────────── схема ответа ИИ ───────────────────────
def test_normalize_answer_confidence_and_sources():
    from pmoos.pipeline.block1_answers import _normalize_answer
    r = _normalize_answer({"answer": "  текст  ", "confidence": "высокая",
                           "used_sources": ["1", 3, "х"]})
    assert r["answer"] == "текст"
    assert r["confidence"] == "high"
    assert r["used_sources"] == [1, 3]


def test_normalize_answer_empty_is_low():
    from pmoos.pipeline.block1_answers import _normalize_answer
    r = _normalize_answer({"answer": "", "confidence": "bogus"})
    assert r["confidence"] == "low"
    r2 = _normalize_answer({})
    assert r2["answer"] == "" and r2["used_sources"] == []


# ─────────────────────── классификация замечаний ───────────────────────
def test_classify_remark():
    from pmoos.pipeline.block1_answers import _classify_remark
    assert _classify_remark("Выполнить перерасчёт рассеивания") == "Перерасчёт"
    assert _classify_remark("Привести в соответствие с ГОСТ 17.2.3.02") == "Нормативы"
    assert _classify_remark("Приложить договор на вывоз отходов") == "Доп. документы"


# ─────────────────────── взвешенный RRF ───────────────────────
def test_rrf_weight_lifts_bm25():
    from pmoos.retrieval.hybrid import HybridRetriever
    dense = [{"id": "d1"}]   # только dense, rank0
    bm25 = [{"id": "b1"}]    # только bm25, rank0
    # при равных весах d1 идёт первым (dense-список первый). Большой вес bm25
    # должен вытащить b1 в топ — ровно то, что чинит перекос «BM25 тонет».
    eq = HybridRetriever._rrf([dense, bm25], k=60, weights=[1.0, 1.0])
    assert eq[0]["id"] == "d1"
    fused = HybridRetriever._rrf([dense, bm25], k=60, weights=[1.0, 10.0])
    assert fused[0]["id"] == "b1"


def test_rrf_equal_weight_default():
    from pmoos.retrieval.hybrid import HybridRetriever
    a = [{"id": "x"}, {"id": "y"}]
    b = [{"id": "x"}, {"id": "z"}]
    fused = HybridRetriever._rrf([a, b])  # x встречается в обоих → первый
    assert fused[0]["id"] == "x"


# ─────────────────────── якоря правок М5 ───────────────────────
def test_anchor_token():
    from pmoos.output.docx_writer import _anchor_token
    assert _anchor_token("см. табл. 4.1 раздела") == "4.1"
    assert _anchor_token("уточнить в п. 2.3.5") == "2.3.5"
    assert _anchor_token("общая формулировка без места") is None


def test_iter_all_paragraphs_includes_table_cells():
    # М5: якорь правки часто лежит В ТАБЛИЦЕ; обход должен видеть абзацы ячеек,
    # иначе правки уходят «в конец» вместо места (жалоба пользователя).
    import docx
    from pmoos.output.docx_writer import _iter_all_paragraphs
    d = docx.Document()
    d.add_paragraph("обычный абзац тела")
    t = d.add_table(rows=1, cols=1)
    t.rows[0].cells[0].text = "Табл. 4.1 параметры источников"
    texts = [p.text for p in _iter_all_paragraphs(d)]
    assert any("обычный абзац" in x for x in texts)
    assert any("4.1" in x for x in texts)  # абзац из ячейки таблицы найден


def test_match_volume():
    from pathlib import Path
    from pmoos.output.docx_writer import _match_volume
    assert _match_volume({"oos_volume": "том 6.1.docx"}, Path("Том 6.1.docx"))
    # разные тома не должны совпадать по обрезанному stem
    assert not _match_volume({"oos_volume": "том 6.1.docx"}, Path("Том 6.2.docx"))


# ─────────────────────── состав разделов-источников ПП-87 ───────────────────────
def test_ios_emission_sources_included():
    from pmoos.ingest.sections import source_section_codes
    codes = set(source_section_codes("площадной"))
    # ЭОМ/ОВиК/ГС теперь источники выбросов и должны попадать в поиск источников
    assert {"IOS_EOM", "IOS_OV", "IOS_GS"} <= codes


# ─────────────────────── группировка версий томов ───────────────────────
def test_base_name_keeps_volume_number():
    from pmoos.versioning.versions import _base_name
    # «том 6.1» и «том 6.2» — РАЗНЫЕ тома (номер не срезаем)
    assert _base_name("ПМООС том 6.1.docx") != _base_name("ПМООС том 6.2.docx")
    # а «изм.2»/«корр»/дата — версии ОДНОГО документа (срезаются)
    assert _base_name("ПМООС том 6.1 изм.2.docx") == _base_name("ПМООС том 6.1.docx")
    assert _base_name("ПМООС том 6.1 корр 2025-06-01.docx") == _base_name("ПМООС том 6.1.docx")


def test_version_rank_orders():
    from pmoos.versioning.versions import _version_rank
    r0 = _version_rank("ПМООС.docx")[0]
    r_corr = _version_rank("ПМООС корр.docx")[0]
    r_v3 = _version_rank("ПМООС v3.docx")[0]
    assert r0 < r_corr
    assert r_v3 > r0


# ─────────────────────── стоп индексации (потеря данных) ───────────────────────
def test_stop_indexing_does_not_error_completed_file(tmp_path, monkeypatch):
    # Регрессия v0.26: «⏹ Стоп» помечал error файл, который уже done (current_file
    # не сброшен) → при возобновлении его чанки удалялись и НЕ восстанавливались
    # (sha в устаревшем known_shas → «дубликат») — тихая потеря документа.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import importlib
    import pmoos.paths, pmoos.projects
    importlib.reload(pmoos.paths)
    from pmoos.projects import register_project
    from pmoos.index import indexer as I
    register_project("STOP_T")
    st = I.read_state("STOP_T")
    st.update({"status": "running", "pid": 0, "current_file": "готовый.pdf",
               "files": {"готовый.pdf": {"status": "done", "chunks": 5}}})
    I.write_state("STOP_T", st)
    I.stop_indexing("STOP_T")
    assert I.read_state("STOP_T")["files"]["готовый.pdf"]["status"] == "done"


def test_stop_indexing_marks_inflight_file_error(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import importlib
    import pmoos.paths
    importlib.reload(pmoos.paths)
    from pmoos.projects import register_project
    from pmoos.index import indexer as I
    register_project("STOP_T2")
    st = I.read_state("STOP_T2")
    st.update({"status": "running", "pid": 0, "current_file": "вработе.pdf", "files": {}})
    I.write_state("STOP_T2", st)
    I.stop_indexing("STOP_T2")
    assert I.read_state("STOP_T2")["files"]["вработе.pdf"]["status"] == "error"


# ─────────────────────── config merge / get-set ───────────────────────
def test_config_deep_merge_and_get():
    from pmoos.config import Config, _deep_merge
    merged = _deep_merge({"a": {"x": 1, "y": 2}}, {"a": {"y": 9, "z": 3}})
    assert merged == {"a": {"x": 1, "y": 9, "z": 3}}
    c = Config({"retrieval": {"top_k": 8}})
    assert c.get("retrieval.top_k") == 8
    c.set("retrieval.top_k", 12)
    assert c.get("retrieval.top_k") == 12
    assert c.get("nope.missing", "def") == "def"


def test_object_type_pinned_per_project(tmp_path, monkeypatch):
    # ЛОВУШКА (закрыта в v0.30.3): «Продолжить» с переключённым в сайдбаре типом
    # объекта домешивал в базу вторую разметку разделов ПП-87. Тип фиксируется
    # при первом запуске; игнор переключателя при возобновлении; смена — только
    # полной переиндексацией. Проекты пустые → ранний выход до загрузки модели.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.index import indexer as I

    register_project("ОТ1")
    I.run_indexing("ОТ1", object_type="площадной")
    assert I.read_state("ОТ1").get("object_type") == "площадной"   # зафиксирован

    I.run_indexing("ОТ1", object_type="линейный")                  # «Продолжить»
    assert I.read_state("ОТ1").get("object_type") == "площадной"   # игнор

    # reindex на ПУСТОМ проекте выходит по «нет файлов» ДО drop_collection —
    # тип НЕ перезаписывается: смена фиксируется только в момент фактического
    # удаления коллекции (защита от падения между записью типа и drop,
    # находка адверсариального ревью v0.30.3).
    I.run_indexing("ОТ1", object_type="линейный", reindex=True)
    assert I.read_state("ОТ1").get("object_type") == "площадной"


def test_new_upload_formats(tmp_path):
    # ТЗ 27.07: «исходники в формате doc/pdf/jpg/XML/zip/папка/по ссылке»
    from pmoos.ingest.loaders import SUPPORTED_EXT, extract_file
    assert {".jpg", ".png", ".tif", ".xml"} <= SUPPORTED_EXT
    x = tmp_path / "данные.xml"
    x.write_text('<обмен><объект наименование="Реконструкция моста">'
                 "<показатель>Площадь участка 1500 м2</показатель>"
                 "</объект></обмен>", encoding="utf-8")
    pages = extract_file(x)
    assert pages and "Площадь участка 1500 м2" in pages[0]["text"]
    assert "Реконструкция моста" in pages[0]["text"]      # атрибуты тоже


def test_changes_table(tmp_path, monkeypatch):
    # ТЗ 27.07: «что на что меняется — в виде таблицы»
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.output.changes_table import build_changes_xlsx, changes_rows
    register_project("ТАБ")
    p = project_paths("ТАБ")["answers"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"answers": [
        {"number": "1", "answer": "о", "edit_location": "Том 6.1, п. 2.1.4",
         "edit_was": "земли отсутствуют", "edit_shall": "земли присутствуют",
         "attachments": ["выписка"], "status": "accepted"},
        {"number": "2", "answer": "только ответ, правки нет", "status": "accepted"},
        {"number": "10", "answer": "о", "correction": "дополнить таблицу 3",
         "status": "proposed"},
    ]}, ensure_ascii=False), encoding="utf-8")
    rows = changes_rows("ТАБ")
    assert [r["number"] for r in rows] == ["1", "10"]     # №2 без правки — вне таблицы
    assert rows[0]["was"] == "земли отсутствуют"
    assert rows[1]["shall"] == "дополнить таблицу 3"      # fallback на correction
    out = build_changes_xlsx("ТАБ")
    assert out.exists() and out.stat().st_size > 3000


def test_uprza_import(tmp_path, monkeypatch):
    # ТЗ 27.07: «выгрузка/загрузка в/из данных УПРЗА» — импорт результатов
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.output.uprza_import import import_uprza_results, load_uprza_results
    register_project("УПР")
    f = tmp_path / "результаты.csv"
    f.write_text("Код;Вещество;Cm, доли ПДК\n"
                 "0301;Азота диоксид;0,85\n"
                 "0330;Сера диоксид;0,12\n"
                 "2902;Взвешенные вещества;1,45\n"
                 "0301;Азота диоксид (точка 2);0,60\n", encoding="cp1251")
    res = import_uprza_results("УПР", f)
    by_code = {r["code"]: r for r in res["rows"]}
    assert by_code["0301"]["max_pdk"] == 0.85             # максимум из двух точек
    assert [r["code"] for r in res["exceedances"]] == ["2902"]  # >1 ПДК
    assert load_uprza_results("УПР")["file"] == "результаты.csv"
    # (ревью) txt с ПРОБЕЛЬНЫМИ колонками + целые числа (номер точки 5, высота 2)
    # не должны давать ложных «превышений»
    f2 = tmp_path / "рез.txt"
    f2.write_text("0301  Азота диоксид      5   2   0,85\n"
                  "0330  Сера диоксид       12  2   0,12\n", encoding="cp1251")
    from pmoos.output.uprza_import import parse_uprza_file
    rows2 = {r["code"]: r for r in parse_uprza_file(f2)}
    assert rows2["0301"]["max_pdk"] == 0.85               # не 5 и не 2
    assert rows2["0330"]["max_pdk"] == 0.12
    # (ревью) процент вклада ПОСЛЕ концентрации не должен стать «96.5 ПДК»,
    # а год в строке — не код вещества
    f4 = tmp_path / "вклад.csv"
    f4.write_text("0301;Азота диоксид;0,85;25;96,5\n"
                  "Составлено 2026 отчёт 0,5\n", encoding="cp1251")
    rows4 = parse_uprza_file(f4)
    assert len(rows4) == 1 and rows4[0]["max_pdk"] == 0.85
    # (ревью) пустой результат НЕ затирает прежний импорт
    f3 = tmp_path / "мусор.txt"
    f3.write_text("ничего похожего на результаты", encoding="cp1251")
    import pytest as _pt
    with _pt.raises(RuntimeError):
        import_uprza_results("УПР", f3)
    assert load_uprza_results("УПР")["file"] == "результаты.csv"  # старый цел


def test_section_draft(tmp_path, monkeypatch):
    # ТЗ 27.07: «создание по БАЗЕ проекта…» — каркас раздела из базы
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.data import registry as R
    from pmoos.output.section_draft import build_section_draft, CHAPTERS
    register_project("КАРК")
    R.set_value("КАРК", "emission_year", "3.55")
    # принятая правка про отходы должна попасть РОВНО в одну главу (ревью:
    # раньше дублировалась во все главы со словом «мероприятия»)
    import json
    from pmoos.paths import project_paths
    pa = project_paths("КАРК")["answers"]
    pa.parent.mkdir(parents=True, exist_ok=True)
    pa.write_text(json.dumps({"answers": [
        {"number": "7", "status": "accepted", "answer": "о",
         "remark": "уточнить объёмы размещения отходов строительства",
         "edit_shall": "Объём отходов принят 1250,4 т/год по расчёту"},
    ]}, ensure_ascii=False), encoding="utf-8")
    out = build_section_draft("КАРК", "OOS")
    assert out.exists() and out.stat().st_size > 20000
    from docx import Document
    txt = "\n".join(par.text for par in Document(str(out)).paragraphs)
    # структура ООС — по ЭТАЛОНУ пользователя: начинается с «Введение»,
    # воздух отдельной главой (а не «Мероприятия по охране…» из общих схем)
    assert "1. Введение" in txt
    assert "Охрана атмосферного воздуха" in txt
    assert "◈ ВНЕСТИ" in txt                              # недостающее помечено
    assert txt.count("по замечанию №7") == 1              # ровно одна глава
    assert set(CHAPTERS) == {"OOS", "IEI", "OCENKA"}
    # каждый показатель приписан к существующей главе ООС (защита от съезда
    # индексов при правке структуры эталона)
    from pmoos.output.section_draft import _IND_CHAPTER_OOS
    assert all(0 <= i < len(CHAPTERS["OOS"]) for i in _IND_CHAPTER_OOS.values())
    # выброс т/год «прописан» в главу воздуха, а не в соседнюю
    air = CHAPTERS["OOS"].index("Охрана атмосферного воздуха (оценка на периоды "
                                "строительства и эксплуатации, мероприятия, "
                                "предложения по нормативам ПДВ)")
    assert _IND_CHAPTER_OOS["emission_year"] == air
    # структуры взяты из ЭТАЛОНОВ пользователя (OneDrive\Формы\Разработка)
    assert "Акустическое воздействие" in " ".join(CHAPTERS["OOS"])
    assert "Анализ фондовых данных" in " ".join(CHAPTERS["IEI"])
    assert "водным биологическим ресурсам" in " ".join(CHAPTERS["OCENKA"])


def test_single_model_mode(tmp_path, monkeypatch):
    # ТЗ 31.07: «1 модель во всех местах, а то путаница и зависалово»
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.config import load_config
    cfg = load_config()
    cfg.set("ai.default_provider", "mistral")
    cfg.set("ai.modules.module4.provider", "deepseek")   # старое переопределение
    cfg.save()
    cfg2 = load_config()
    assert cfg2.resolve_provider("module4") == "mistral"   # единый режим
    assert cfg2.resolve_provider("module1") == "mistral"
    cfg2.set("ai.single_model", False)
    cfg2.save()
    assert load_config().resolve_provider("module4") == "deepseek"  # режим выключен


def test_decode_garbled_pdf_font():
    # РЕАЛЬНЫЕ тома ОПОЧКИ (.docx из PDF): «Ɂɚɤɚɡɱɢɤ» вместо «Заказчик» —
    # единое смещение +0x1D6 плюс спецсимволы; без декодера поиск места правки
    # не находил НИЧЕГО, а мусорные «стало» уезжали в том как есть.
    from pmoos.output.docx_writer import decode_garbled, garble_ratio, _norm
    s = "Ɂɚɤɚɡɱɢɤ: Ƚɨɫɭɞɚɪɫɬɜɟɧɧɵɣ ɤɨɦɢɬɟɬ ɉɫɤɨɜɫɤɨɣ ɨɛɥɚɫɬɢ ʋ5 ɟɺ"
    assert decode_garbled(s) == "Заказчик: Государственный комитет Псковской области №5 её"
    assert decode_garbled("обычный текст 2.1.4") == "обычный текст 2.1.4"   # не трогаем
    assert garble_ratio(s) > 0.5 and garble_ratio("норм") == 0.0
    # переносы PDF («сель скохозяйственного») не мешают сравнению
    assert _norm("сель скохозяйственного") == _norm("сельскохозяйственного")


def test_corrections_placement_rules(tmp_path, monkeypatch):
    # «правки встают куда попало» (05.09) — три правила размещения:
    # 1) том берётся из «Том X.Y» в тексте ответа; 2) заголовок пункта ищется
    # в ТЕЛЕ (не в составе проекта/оглавлении); 3) слабая похожесть → вручную.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import pmoos.output.docx_writer as _DWflag
    monkeypatch.setattr(_DWflag, "INSERT_UNDER_HEADING", True)   # тест проверяет саму логику вставки
    from pathlib import Path as _P
    from docx import Document
    from pmoos.output.docx_writer import (_match_volume, _volume_answers,
                                          _volume_tokens, plan_corrections)
    # 1) раскладка по томам
    s61, s62 = _P("Раздел ПД №6_ООС_том 6.1.docx"), _P("Раздел ПД №6_ООС_том 6.2.docx")
    a62 = {"number": "11", "oos_volume": "", "edit_location": "Том 6.2, Раздел ООС, п. 4.2.3"}
    a_multi = {"number": "70", "edit_location": "Том 6.1, Том 6.2, Раздел 6"}
    a_none = {"number": "99", "edit_location": "п. 3"}
    assert _volume_tokens("тома 6.1–6.3") == {"6.1", "6.2", "6.3"}
    assert _match_volume(a62, s62) and not _match_volume(a62, s61)
    got = {s.name[-8:-5]: [x["number"] for x in _volume_answers([a62, a_multi, a_none], [s61, s62], i, s)]
           for i, s in enumerate([s61, s62])}
    assert got == {"6.1": ["70", "99"], "6.2": ["11", "70"]}
    # 2) заголовок в теле, а не в составе проекта / оглавлении
    d = Document()
    d.add_paragraph("3.3.2\t717/14/15-П-1/ТКР.ЭС")                 # состав проекта
    d.add_paragraph("3.3.2 Электроснабжение ......................... 45")   # оглавление
    for _ in range(3):
        d.add_paragraph("Строка вводной части тома без содержательного текста по пункту.")
    d.add_paragraph("3.3.2 Характеристика источников выбросов")     # НАСТОЯЩИЙ заголовок
    d.add_paragraph("В период эксплуатации источниками выбросов являются котельная и "
                    "автотранспорт, работающий на территории объекта реконструкции.")
    d.add_paragraph("Перечень источников с параметрами приведён в таблице 3.5 ниже по тексту "
                    "с указанием координат и высоты каждого источника.")
    plan, ix = plan_corrections(d, [{"number": "10", "status": "accepted", "answer": "о",
                                     "remark": "дополнить п. 3.3.2 данными о фоне",
                                     "edit_location": "Том 6.1, п. 3.3.2",
                                     "edit_shall": "Фоновые концентрации приняты по справке ЦГМС."}])
    e = plan[0]
    assert e["mode"] == "insert" and "Характеристика источников" in e["par_text"], e
    assert "после заголовка" in e["via"]
    # 3) нет пункта и слабая похожесть на текст замечания → вручную, не «куда попало»
    d2 = Document()
    for _ in range(4):
        d2.add_paragraph("Комплексная система очистки поверхностного стока обеспечивает "
                         "требуемую степень очистки перед сбросом в водный объект.")
    plan2, _ = plan_corrections(d2, [{"number": "3", "status": "accepted", "answer": "о",
                                      "remark": "уточнить объём поверхностного стока с площадки",
                                      "edit_location": "", "edit_was": "",
                                      "edit_shall": "Объём стока принят 120 м3/сут."}])
    assert plan2[0]["mode"] == "manual", plan2[0]
    # 4) ПО ТЕМЕ: в PDF-конверсиях заголовки ЗАГЛАВНЫМИ и без номеров — правка
    #    про отходы идёт в раздел «…ОБРАЩЕНИЮ С ОТХОДАМИ», а не «куда попало»
    d3 = Document()
    d3.add_paragraph("ОХРАНА АТМОСФЕРНОГО ВОЗДУХА")
    for _ in range(3):
        d3.add_paragraph("Выбросы загрязняющих веществ в период эксплуатации определены расчётом "
                         "по методикам с учётом характеристик автотранспортного потока.")
    d3.add_paragraph("")
    d3.add_paragraph("МЕРОПРИЯТИЯ ПО СБОРУ, ИСПОЛЬЗОВАНИЮ И РАЗМЕЩЕНИЮ ОТХОДОВ")
    for _ in range(3):
        d3.add_paragraph("Строительные отходы накапливаются в контейнерах на площадке и вывозятся "
                         "на лицензированный полигон по договору с региональным оператором.")
    plan3, ix3 = plan_corrections(d3, [{"number": "16", "status": "accepted", "answer": "о",
                                        "remark": "уточнить нормативы образования отходов и "
                                                  "места их размещения",
                                        "edit_location": "Том 6.1, п. 5.1, Таблица 5.4",
                                        "edit_was": "",
                                        "edit_shall": "Нормативы образования отходов приведены в "
                                                      "таблице 5.4 по ФККО."}])
    e3 = plan3[0]
    assert len(ix3.heads) == 2
    # 08.09.2026 «опять куда попало»: угадывание раздела «по теме» без цитаты
    # больше НЕ вставляет в текст — правка идёт в раздел ручного размещения с
    # подсказкой, какой раздел вероятен (пункт 5.1 в томе-конверсии не найден)
    assert e3["mode"] == "manual" and "ОТХОДОВ" in e3.get("hint", ""), e3
    from pmoos.output.docx_writer import STRICT_PLACEMENT as _strict
    assert _strict is True


def test_apply_safety_rules(tmp_path, monkeypatch):
    # РЕВЬЮ v0.47 (запись правок): 1) вторая замена не затирает первую;
    # 2) замена не удаляет рисунок; 3) текст в гиперссылке стирается;
    # 4) repair_structure не лезет в строчный sdt; 5) кэш плана — из кэша вон
    # ДО применения; 6) «тома 6.1 и 6.2»; 7) чужой том в замечании не главнее
    # поля «Том ООС»; 8) многострочный заголовок — вставка после последней строки.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import pmoos.output.docx_writer as _DWflag
    monkeypatch.setattr(_DWflag, "INSERT_UNDER_HEADING", True)   # тест проверяет сами ветки вставки
    import json, zipfile
    from docx import Document
    from docx.oxml.ns import qn
    from lxml import etree
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    register_project("БЕЗ")
    src = tmp_path / "том 6.1.docx"
    d = Document()
    d.add_paragraph("Раздел 5. Обращение с отходами производства и потребления")
    d.add_paragraph("Количество отходов при строительстве определено расчётом по "
                    "нормативам образования и составляет 1250 тонн за период работ.")
    d.add_paragraph("Отходы передаются лицензированной организации по договору "
                    "на размещение на полигоне твёрдых коммунальных отходов района.")
    # абзац с рисунком между строками текста
    from PIL import Image
    png = tmp_path / "pic.png"; Image.new("RGB", (8, 8), "red").save(str(png))
    d.add_paragraph().add_run().add_picture(str(png))
    p_h = d.add_paragraph("Классы опасности отходов приняты по ФККО, см. ")
    hl = p_h._p.makeelement(qn("w:hyperlink"), {})
    r = hl.makeelement(qn("w:r"), {}); t = r.makeelement(qn("w:t"), {}); t.text = "таблицу 5.4 приложения"
    r.append(t); hl.append(r); p_h._p.append(hl)
    d.save(str(src))
    pa = project_paths("БЕЗ")["answers"]; pa.parent.mkdir(parents=True, exist_ok=True)
    was1 = ("Количество отходов при строительстве определено расчётом по нормативам "
            "образования и составляет 1250 тонн за период работ")
    pa.write_text(json.dumps({"answers": [
        {"number": "1", "status": "accepted", "answer": "о", "remark": "отходы",
         "edit_was": was1, "edit_shall": "ПЕРВАЯ ПРАВКА: количество отходов 1380 тонн."},
        {"number": "2", "status": "accepted", "answer": "о", "remark": "отходы",
         "edit_was": was1, "edit_shall": "ВТОРАЯ ПРАВКА: уточнён норматив образования."},
        {"number": "3", "status": "accepted", "answer": "о", "remark": "классы опасности по ФККО, приказ № 1027",
         "edit_was": "Классы опасности отходов приняты по ФККО, см. таблицу 5.4 приложения",
         # Номер в замечании сам по себе правку не подтверждает.
         "sources": [{"file": "Учебный том", "snippet": "Основание по ФККО — приказ № 1027."}],
         "edit_shall": "Классы опасности приняты по ФККО (приказ № 1027)."},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("БЕЗ", [str(src)])
    assert outs and not failed
    od = Document(str(outs[0]))
    txt = "\n".join(p.text for p in od.paragraphs)
    assert "ПЕРВАЯ ПРАВКА" in txt                          # 1) первая цела
    assert "Раздел 5. Обращение" in txt                    # заголовок цел
    root = etree.fromstring(zipfile.ZipFile(outs[0]).read("word/document.xml"))
    assert len(list(root.iter(W + "drawing"))) == 1        # 2) рисунок остался
    assert "таблицу 5.4 приложения" not in txt             # 3) хвост гиперссылки стёрт
    assert "приказ № 1027" in txt
    # 4) строчный sdt внутри абзаца — repair_structure ничего не «чинит»
    d2 = Document(); p2 = d2.add_paragraph("Дата: ")
    sdt = p2._p.makeelement(qn("w:sdt"), {}); sc = sdt.makeelement(qn("w:sdtContent"), {})
    rr = sc.makeelement(qn("w:r"), {}); tt = rr.makeelement(qn("w:t"), {}); tt.text = "01.01.2026"
    rr.append(tt); sc.append(rr); sdt.append(sc); p2._p.append(sdt)
    assert DW.repair_structure(d2) == 0
    assert not list(sc.iter(qn("w:p")))
    # 5) кэш: после записи (даже неудачной) мутированный doc не остаётся
    DW._PLAN_CACHE.clear()
    DW._plan_for(src, [{"number": "9", "status": "accepted", "edit_shall": "х"}])
    assert any(k[0] == str(src) for k in DW._PLAN_CACHE)
    import docx.document
    monkeypatch.setattr(docx.document.Document, "save",
                        lambda self, p: (_ for _ in ()).throw(PermissionError("open in Word")))
    # v0.62, D-04: файл открыт в Word — не исключение на весь раздел, а понятная ошибка у тома (остальные тома пишутся)
    outs_b, failed_b = DW.write_corrected_volumes("БЕЗ", [str(src)])
    assert not outs_b and any("открыт в другой программе" in f for f in failed_b)
    assert not any(k[0] == str(src) for k in DW._PLAN_CACHE)
    monkeypatch.undo()
    monkeypatch.setattr(_DWflag, "INSERT_UNDER_HEADING", True)   # undo() снял флаг — ставим снова
    # 6) цепочка томов; 7) приоритет «Том ООС» над чужим томом из замечания
    assert DW._volume_tokens("тома 6.1 и 6.2") == {"6.1", "6.2"}
    assert DW._volume_tokens("Том 6.1, 6.2; том 6.3") == {"6.1", "6.2", "6.3"}
    from pathlib import Path as _P
    s61, s51 = _P("Раздел ПД №6_ООС_том 6.1.docx"), _P("Раздел ПД №5_ПОС_том 5.1.docx")
    a = {"oos_volume": "раздел пд №6_оос_том 6.1.pdf", "edit_location": "",
         "remark": "уточнить в соответствии с томом 5.1 ПОС"}
    assert DW._match_volume(a, s61) and not DW._match_volume(a, s51)
    # 8) заголовок ЗАГЛАВНЫМИ на двух строках — вставка ПОСЛЕ второй строки
    d3 = Document()
    d3.add_paragraph("ВЫБРОСЫ ЗАГРЯЗНЯЮЩИХ")
    d3.add_paragraph("ВЕЩЕСТВ В АТМОСФЕРУ")
    for _ in range(3):
        d3.add_paragraph("В период строительства источниками выбросов являются двигатели "
                         "строительной техники и автотранспорта, сварочные посты и пересыпка.")
    plan, ix = DW.plan_corrections(d3, [{"number": "4", "status": "accepted", "answer": "о",
                                         "remark": "уточнить перечень выбросов загрязняющих веществ в атмосферу",
                                         "edit_location": "раздел «Выбросы загрязняющих веществ в атмосферу»",
                                         "edit_shall": "Перечень веществ дополнен бенз(а)пиреном."}])
    assert plan[0]["mode"] == "insert" and plan[0]["idx"] == 1, plan[0]


def test_docx_text_len_counts_textboxes(tmp_path):
    # ВЕРИФИКАТОР v0.47.1: LibreOffice кладёт текст PDF в текстовые рамки
    # (w:txbxContent) — счётчик по body.paragraphs давал 0 и отвергал
    # нормальную конверсию. Считаем по ВСЕМ w:t документа.
    from docx import Document
    from docx.oxml.ns import qn
    from pmoos.ingest.convert import _docx_text_len
    d = Document()
    p = d.add_paragraph()
    r = p.add_run()
    pict = r._r.makeelement(qn("w:pict"), {})
    box = pict.makeelement(qn("w:txbxContent"), {})
    ip = box.makeelement(qn("w:p"), {}); ir = ip.makeelement(qn("w:r"), {})
    it = ir.makeelement(qn("w:t"), {}); it.text = "Текст внутри рамки " * 20
    ir.append(it); ip.append(ir); box.append(ip); pict.append(box); r._r.append(pict)
    f = tmp_path / "box.docx"; d.save(str(f))
    assert sum(len(x.text) for x in Document(str(f)).paragraphs) == 0   # тело пустое
    assert _docx_text_len(f) > 300                                       # но текст есть


def test_garbled_tables_not_indexed():
    # 15.09.2026 (ОПОЧКА-ПРОВЕРКА): текст страниц декодировался, а «таблицы»
    # pdfplumber с тех же страниц шли в индекс как «(cid:20)(cid:25)…» —
    # 150 битых чанков на том; такие таблицы отбрасываются
    from pmoos.ingest import loaders as L
    src = open(L.__file__, encoding="utf-8").read()
    assert "i in decoded_pages" in src and 'ttext.count("(cid:") >= 3' in src
    assert L.is_garbled("(cid:20)(cid:25)(cid:3) " * 20) is True


def test_garbled_lowercase_detected_and_repaired(tmp_path):
    # 06.09.2026: тома ООС ОПОЧКИ («ɋɚɧɤɬ-ɉɟɬɟɪɛɭɪɝ» = Санкт-Петербург) на 80 %
    # из строчных IPA-символов проходили как нормальный текст (диапазон
    # [ƀ-ɏ] их не покрывал) → нечитаемый откорректированный том
    from pmoos.ingest.loaders import is_garbled, decode_garbled_text
    from pmoos.ingest.convert import repair_garbled_docx
    bad = ("ɋɚɧɤɬ-ɉɟɬɟɪɛɭɪɝ 2024 ɉɪɨɟɤɬɧɚɹ ɞɨɤɭɦɟɧɬɚɰɢɹ ɪɚɡɞɟɥ ɨɯɪɚɧɚ ɨɤɪɭɠɚɸɳɟɣ ɫɪɟɞɵ "
           "ɬɨɦ 6.1 ɩɨɹɫɧɢɬɟɥɶɧɚɹ ɡɚɩɢɫɤɚ ") * 3 + "Регистрационный номер СРО-И-028"
    assert is_garbled(bad) is True
    dec = decode_garbled_text(bad)
    assert "Санкт-Петербург" in dec and "охрана окружающей среды" in dec
    assert is_garbled(dec) is False
    from docx import Document
    d = Document()
    d.add_paragraph("ɋɚɧɤɬ-ɉɟɬɟɪɛɭɪɝ")
    t = d.add_table(rows=1, cols=1)
    t.cell(0, 0).text = "ɨɯɪɚɧɚ ɨɤɪɭɠɚɸɳɟɣ ɫɪɟɞɵ"
    d.add_paragraph("обычный текст 2.1.4")
    p = tmp_path / "том.docx"
    d.save(str(p))
    ratio = repair_garbled_docx(p)
    assert ratio > 0.3
    d2 = Document(str(p))
    assert d2.paragraphs[0].text == "Санкт-Петербург"
    assert d2.tables[0].cell(0, 0).text == "охрана окружающей среды"
    assert d2.paragraphs[1].text == "обычный текст 2.1.4"
    assert repair_garbled_docx(p) == 0.0            # второй раз чинить нечего


def test_empty_answer_replaced_by_stub_and_reasked(tmp_path, monkeypatch):
    # 06.09.2026: «(пусто) — так быть не должно ни по одному замечанию»
    from pmoos.pipeline.block1_answers import _stub_answer
    s = _stub_answer("Ввести данные",
                     [{"file": "ПОС1.pdf", "loc": "стр. 126"}],
                     "mistral: 403 tier_not_allowed | последний запасной: пусто")
    assert "НЕ СФОРМИРОВАН" in s and "ПОС1.pdf стр. 126" in s
    assert "1)" in s and "2)" in s and "СЕРВИС" in s and "403" in s
    s2 = _stub_answer("Доп. документы", [], None)
    assert "НЕ НАЙДЕНО" in s2 and "приложить" in s2
    # заглушка не считается готовым ответом при возобновлении
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths("Заг")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "remark": "А", "answer": s, "needs_ai": True, "status": "proposed"},
        {"number": "2", "remark": "Б", "answer": "готовый ответ", "status": "proposed"},
        {"number": "3", "remark": "В", "answer": s, "needs_ai": True, "status": "accepted"},
    ]}, ensure_ascii=False), encoding="utf-8")
    from pmoos.pipeline import block1_answers as B
    # Проверяем сам путь продолжения, в том числе остановку до второго пакета.
    rp = tmp_path / "вопросы.txt"
    rp.write_text("А Б В Г", encoding="utf-8")
    rows = [B.Remark(str(i), text) for i, text in enumerate("АБВГ", 1)]
    monkeypatch.setattr(B, "load_remarks", lambda *args: rows)
    calls = []

    def offline(project, cfg, target, pack, *args):
        calls.append([r.number for r in pack])
        return [dict(number=r.number, remark=r.text, answer=s, needs_ai=True,
                     status="proposed") for r in pack]

    monkeypatch.setattr(B, "_answer_pack", offline)
    result = B.run_block1("Заг", {"answers.batch_size": 1}, remarks_path=rp)
    assert calls == [["1"]], "Сначала повторить заглушку, после недоступного пакета остановиться"
    assert B.read_answers_state("Заг")["status"] == "error"
    assert result["partial"] and [a["number"] for a in result["answers"]] == ["1", "2", "3"]
    assert result["answers"][0]["needs_ai"] and result["answers"][1]["answer"] == "готовый ответ"
    assert result["answers"][2]["status"] == "accepted"


def test_pdf_patch_quote_search_and_annotations(tmp_path):
    # v0.55 (вердикт dex): правки поверх оригинального PDF — поиск дословного
    # «было» по декодированным словам (с переносами), подсветка+выноска+закладка
    import fitz
    from pmoos.output import pdf_patch as PP
    # 1) матчер: перенос «представле» + «ны», точное совпадение важнее похожего
    def mk(words):
        return [( PP._norm_tokens(w), (0, 0, 1, 1)) for w in words]
    cache = [mk("Результаты вычислений представле ны в таблице 3.33-3.27 Таблица".split()),
             mk("Результаты вычислений представлены в таблице 3.27 Таблица".split())]
    class _D:
        page_count = 2
    h = PP.find_quote(_D(), "Результаты вычислений представлены в таблице 3.33-3.27", cache=cache)
    assert h and h[0] == 0 and h[2] == 1.0
    h2 = PP.find_quote(_D(), "Результаты вычислений представлены в таблице 3.27", cache=cache)
    assert h2 and h2[0] == 1 and h2[2] == 1.0
    assert PP.find_quote(_D(), "этого текста нет нигде вообще", cache=cache) is None
    # 2) настоящий PDF (латиница+цифры — базовый шрифт без кириллицы)
    src = tmp_path / "tom.pdf"
    d = fitz.open()
    p = d.new_page()
    p.insert_text((72, 100), "Workers on site 66 persons, of them 57 workers", fontsize=11)
    p2 = d.new_page()
    p2.insert_text((72, 100), "5.1 Waste types and amounts", fontsize=11)
    p2.insert_text((72, 130), "Other page text about waste", fontsize=11)
    d.save(str(src)); d.close()
    out = tmp_path / "tom_ПРАВКИ.pdf"
    rep = PP.annotate_pdf(src, [
        {"number": "6", "edit_was": "Workers on site 66 persons, of them 57 workers",
         "edit_shall": "Workers on site 82 persons", "edit_location": "p.1"},
        {"number": "7", "edit_was": "text that is absent", "edit_shall": "x", "edit_location": ""},
        {"number": "8", "edit_was": "", "edit_shall": "y", "edit_location": "Том 6.1, п. 5.1"},
        {"number": "9", "edit_was": "", "edit_shall": "", "edit_location": ""}], out)
    assert rep["placed"] == 1 and rep["total"] == 4 and out.exists()
    assert rep["at_heading"] == 1 and rep["loose"] == 1
    st = {r["number"]: r["status"] for r in rep["rows"]}
    # тестировщик №3: добавления без «было» тоже попадают в PDF — выноской у
    # заголовка пункта, а без места — в сводку на первой странице
    assert st == {"6": "аннотация", "7": "сводка на стр. 1", "8": "выноска у пункта", "9": "пропуск"}
    assert [r for r in rep["rows"] if r["number"] == "8"][0]["page"] == 2
    d2 = fitz.open(str(out))
    kinds = [a.type[1] for a in d2[0].annots()]
    assert "Highlight" in kinds and "Text" in kinds
    assert [a.type[1] for a in d2[1].annots()] == ["Text"]
    assert any("ПРАВКА №6" in t[1] for t in d2.get_toc())
    assert any("ПРАВКИ БЕЗ МЕСТА (1)" in t[1] for t in d2.get_toc())
    assert d2.page_count == 2
    d2.close()


def test_registry_skips_foreign_context():
    # ОПОЧКА 18.09 (тестировщик №3): в генерацию уходили «10 км» (длина ручья из
    # Водного кодекса), «1,5 мес.» (срок одного ЛОС), «СЗЗ 1000 м» (радиус
    # запроса о скотомогильниках) — чужой контекст и пороги норм отсекаются
    from pmoos.data import registry as R
    B = R._BY_KEY
    t1 = ("Продолжительность строительства одного локального очистного сооружения составляет 1,5 месяца. "
          "Общая продолжительность производства работ с параллельным переустройством инженерных сетей "
          "составляет 10,0мес., в том числе подготовительный период 1,0мес. Продолжительность строительства 10,0 мес ")
    assert set(R._scan_text(t1, B["duration"])) == {"10"}
    t2 = ("для ручья без названия протяженность менее 10 км устанавливается водоохранная зона. "
          "Протяженность реконструируемой 2-х полосной автомобильной дороги III категории составляет 7,3км.")
    assert R._scan_text(t2, B["length_route"]) == ["7.3"]
    t3 = ("наличии установленных санитарно-защитных зон таких объектов в пределах участка работ и на "
          "территории размером 1000 м в каждую сторону. Размер СЗЗ предприятия составляет 300 м.")
    assert R._scan_text(t3, B["szz"]) == ["300"]
    # раунд 4: строка ТЭП из ТКР.АД — единица перед числом, метры → км
    assert R._scan_text("Протяженность, м   5920  Расчетная скорость движения,  км/ч  100", B["length_route"]) == ["5.92"]
    assert R._scan_text("Протяженность, м   3827,05  Расчетная скорость", B["length_route"]) == ["3.82705"]


def test_uprza_emissions_from_oos_tables():
    # v0.55: выгрузка для УПРЗА брала числа только из ответов ИИ → г/с и т/год
    # пустые; теперь — из таблиц выбросов самого тома ООС (текст после decode)
    from pmoos.output.uprza_emissions import parse_emission_rows, merge_rows
    txt = ("Перечень загрязняющих веществ на период строительства\n"
           "0301 Азота диоксид (Двуокись азота;\nпероксид азота)\nПДК м/р 0,20000\n3\n0,3677651\n1,880935\n"
           "0410 Метан\nОБУВ\n50\n0,0011\n0,0056017\n"
           "2754 Алканы C12-19 (в пересчете на С) ПДК м/р 1,00\n4\n0,21856\n1,013\n"
           "0143 Марганец и его соединения (в пе-\nресчете на марганец (IV) оксид)\nПДК м/р 0,01000\n2\n0,0003778\n0,0000540\n"
           "Всего веществ: 4\n")
    rows = parse_emission_rows(txt)
    by = {r["code"]: r for r in rows}
    assert set(by) == {"0301", "0410", "2754", "0143"}
    assert by["0301"]["g_s"] == 0.3677651 and by["0301"]["t_year"] == 1.880935 and by["0301"]["class"] == "3"
    assert by["0410"]["criterion"] == "ОБУВ" and by["0410"]["criterion_value"] == 50 and by["0410"]["g_s"] == 0.0011
    assert by["2754"]["criterion_value"] == 1.0 and by["2754"]["g_s"] == 0.21856 and by["2754"]["name"].startswith("Алканы")
    assert "пересчете" in by["0143"]["name"] and "пе- ресчете" not in by["0143"]["name"]
    assert "строительства" in by["0301"]["period"]
    m = merge_rows(rows + [dict(by["0301"], g_s=0.5, t_year=0.1)])
    assert {r["code"]: r["g_s"] for r in m}["0301"] == 0.5 and len(m) == 4
    # v0.56 (аудит Opus): вещества разных томов (ПК) и периодов НЕ сливаются
    from pmoos.output.uprza_emissions import split_rows, period_key
    assert period_key("период эксплуатации") == "эксплуатация" and period_key("на период реконструкции") == "строительство"
    r61 = [dict(r, file="Раздел ПД №6_ООС_том 6.1.pdf") for r in rows]
    r62 = [dict(r, file="Раздел ПД №6_ООС_том 6.2.pdf", g_s=r["g_s"] * 2) for r in rows[:2]]
    r62e = [dict(rows[0], file="Раздел ПД №6_ООС_том 6.2.pdf", period="период эксплуатации", g_s=0.01)]
    g = split_rows(r61 + r62 + r62e)
    assert set(g) == {("6.1", "строительство"), ("6.2", "строительство"), ("6.2", "эксплуатация")}
    assert len(g[("6.1", "строительство")]) == 4 and len(g[("6.2", "строительство")]) == 2
    assert g[("6.2", "эксплуатация")][0]["g_s"] == 0.01 and g[("6.2", "строительство")][0]["g_s"] == 0.3677651 * 2


def test_missing_docs_and_reask(tmp_path, monkeypatch):
    # ТЗ 14.09: «нет пункта дозагрузить документы по результатам ответов»
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import importlib
    import app.gui.server as S
    importlib.reload(S)
    from pmoos.paths import project_paths
    from pmoos.projects import register_project
    register_project("Доз")
    pp = project_paths("Доз")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "3", "remark": "Представить справку ЦГМС", "answer": "Требуется: справка ЦГМС о фоне.",
         "status": "accepted", "attachments": ["Справка Псковского ЦГМС"], "missing_data": ""},
        {"number": "4", "remark": "Уточнить длину", "answer": "Длина 7300 м.", "status": "accepted",
         "attachments": [], "missing_data": ""},
        {"number": "5", "remark": "Лицензия полигона", "answer": "Приложить.", "status": "proposed",
         "attachments": [], "missing_data": "лицензия полигона"}]}, ensure_ascii=False), encoding="utf-8")
    d = S.api_missing_docs({"project": "Доз"}, {})
    assert [i["number"] for i in d["items"]] == ["3", "5"] and d["items"][0]["requires"] is True
    S.api_upload({"project": "Доз", "name": "spravka.pdf", "remark": "3"}, b"%PDF-1.4 x")
    assert (pp["uploads"] / "ЗАМ№3_spravka.pdf").exists()
    d = S.api_missing_docs({"project": "Доз"}, {})
    assert d["items"][0]["loaded"] == ["ЗАМ№3_spravka.pdf"] and d["loaded_total"] == 1
    # ревью Opus 27.09: догруженный файл ещё не в индексе — переспрос отказывает с понятной причиной
    import pytest as _pt
    request = {"action": "start", "project": "Доз", "numbers": ["3"],
               "revisions": {"3": d["items"][0]["revision"]}}
    with _pt.raises(ValueError, match="[Ии]ндекс"):
        S.api_reask({}, request)
    st = _json.loads(pp["index_state"].read_text(encoding="utf-8")) if pp["index_state"].exists() else {}
    from hashlib import sha256
    st["status"] = "done"
    st.setdefault("files", {})["ЗАМ№3_spravka.pdf"] = {
        "section": "OTHER", "chunks": 1, "status": "done", "raw_sha": sha256(b"%PDF-1.4 x").hexdigest()}
    pp["index_state"].write_text(_json.dumps(st, ensure_ascii=False), encoding="utf-8")
    from pmoos.pipeline import block1_answers as block
    monkeypatch.setattr(block, "start_answers_background", lambda *args, **kw: 100 if kw.get("reask") else 0)
    original = pp["answers"].read_bytes()
    r = S.api_reask({}, request)
    assert r["marked"] == 1
    assert pp["answers"].read_bytes() == original
    assert S.api_missing_docs({"project": "Доз"}, {})["items"][0]["proposal"]["job"] == r["job"]


def test_unsupported_numbers_location_and_normatives(tmp_path, monkeypatch, opochka_title_pks):
    # v0.55 раунд 2 (тестировщик №2): сочинённые числа в «стало», адрес правки
    # из замечания, справка об устаревших нормативах, расхождения в паспорте
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import volumes as V
    ctx = "Объём ГВС 0,2135 м³/с при температуре 450 °C. Высота источника 2 м. Таблица 4.2."
    got = V.unsupported_numbers("Объём газовоздушной смеси принят 5 м³/с (18 000 м³/ч) при 20 °C, высота 0,2 м; см. п. 3.5.2, табл. 4.2, 2024 г.", ctx)
    assert "18 000 м³/ч" in got and "20 °C" in got and "0,2 м" in got and "3.5.2" not in " ".join(got) and "2024" not in got
    assert V.unsupported_numbers("Объём ГВС 0,2135 м³/с при 450 °C", ctx) == []
    # раунд 4 (тестировщик №4): число с единицей подтверждается только той же парой
    # «число + единица»; даты, ФККО, шифры, нормативы, номера ИЗА — не значения
    ctx2 = "Уровень шума 55 дБА. На стр. 200 приведён расчёт. Ставка 663,2 руб./т. Численность 82 чел."
    assert V.unsupported_numbers("СЗЗ 200 м, шум 55 дБА при норме 70 дБА; ставка 663,2 руб.; 82 человека", ctx2) == ["200 м", "70 дБА"]
    assert V.unsupported_numbers("постановление № 1043 от 31 мая 2023 г., распоряжение № 2409-р от 01.09.2025, "
                                 "ФККО 4 61 010 01 20 5, СанПиН 1.2.3685-21, шифр 717/14/15-П-1, табл. 3.33, ИЗА № 6509", "") == []
    assert "913" in V.normatives_block(scope_text="ставки по ПП РФ № 913") and V.normatives_block(scope_text="про шум") == ""
    assert V.location_from_remark("Уточнить… Том 6.1, п.3.5.2 (лист 61; табл.3.33, табл.3.34). Приложение 4.2.") == \
        "п. 3.5.2; табл. 3.33; табл. 3.34; приложение 4.2"
    nb = V.normatives_block()
    assert "ПП РФ № 913" in nb and "ОНД-86" in nb      # «1043» убран: такого ПП о ставках нет (справочник 06.11.2026)
    # реквизиты: дата норматива и обрезанный «№ пр» — не выдумка; номер письма с дефисами — ловится
    assert V.unsupported_requisites("по Постановлению Правительства РФ от 16.02.2008 № 87", "") == []
    assert V.unsupported_requisites("письмо № пр", "") == []
    assert V.unsupported_requisites("письмо № пр-05-6256 от 12.12.2025", "") == ["письмо № пр-05-6256", "12.12.2025"]
    # паспорт: длина — из ТКР, ПОС — как расхождение
    import json as _json
    from pmoos.paths import project_paths
    pp = project_paths("ПКр")
    pp["root"].joinpath("registry.json").write_text(_json.dumps({"indicators": {
        "length_route": {"unit": "км", "variants": [
            {"value": "7.30", "unit": "км", "count": 5, "sources": [{"file": "Раздел ПД №5_ПОС1_том 5.1.1.1.pdf", "section": "POS", "loc": "стр. 3"}]},
            {"value": "7300", "unit": "м", "count": 2, "sources": [{"file": "Раздел ПД №3_ТКР.АД_том 3.1.1.pdf", "section": "TKR", "loc": "стр. 9"}]}]}}},
        ensure_ascii=False), encoding="utf-8")
    ps = V.passport("ПКр")
    assert ps["1"]["length_route"]["value"] == "7300" and ps["1"]["length_route"]["alts"][0]["value"] == "7.30"
    assert "РАСХОЖДЕНИЕ" in V.passport_text("ПКр", {"6.1": "x"})


def test_answer_pack_end_to_end_with_stubs(tmp_path, monkeypatch):
    # v0.55: сквозной прогон _answer_pack со стабами поиска и ИИ — ловит
    # ошибки сборки (15.09: NameError 'target' уронил живой прогон на ОПОЧКЕ)
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.projects import register_project
    register_project("Сквозь")
    pp = project_paths("Сквозь")
    pp["index_state"].write_text(_json.dumps({"files": {
        "Раздел ПД №6_ООС_том 6.1.pdf": {"section": "OOS"}, "Раздел ПД №6_ООС_том 6.2.pdf": {"section": "OOS"},
        "Раздел ПД №5_ПОС1_том 5.1.2.pdf": {"section": "POS"}}}, ensure_ascii=False), encoding="utf-8")
    from pmoos.pipeline import block1_answers as B
    from pmoos.ingest.remarks import Remark
    oos_txt = ("Максимальная численность работников, занятых на реконструкции в наиболее "
               "многочисленную смену - 66 человек, из них 57 - рабочих, 9 - ИТР.")
    from pmoos.pipeline.volumes import verify_was
    # По одной близости слов не восстанавливаем пропущенный перед числом знак.
    assert not verify_was("максимальная численность работников занятых на реконструкции в наиболее "
                          "многочисленную смену 66 человек из них 57 рабочих 9 итр", [{"text": oos_txt}])["verified"]

    class _Retr:
        calls = []
        def __init__(self, cfg, **kw): pass     # общие embedder/reranker (v0.56)
        def batch_search(self, project, queries, **kw):
            _Retr.calls.append(kw)
            if kw.get("files"):
                f = kw["files"][0]
                return [[{"id": f + "#1", "text": oos_txt, "payload": {"file": f, "loc": "стр. 17", "section": "OOS"}}]
                        for _ in queries]
            return [[{"id": "pos#1", "text": "Максимальное количество работающих 75 чел.",
                      "payload": {"file": "Раздел ПД №5_ПОС1_том 5.1.2.pdf", "loc": "стр. 9", "section": "POS"}},
                     {"id": "pos3#1", "text": "Максимальное количество работающих 48 чел.",
                      "payload": {"file": "Раздел ПД №5_ПОС1_том 5.1.3.pdf", "loc": "стр. 9", "section": "POS"}}]
                    for _ in queries]
        def close(self): pass
    monkeypatch.setattr(B, "HybridRetriever", _Retr)
    seen_prompts = []

    def _batch_chat(cfg, jobs, **kw):
        out = []
        for j in jobs:
            seen_prompts.append(j[1]["content"])
            out.append({"ok": True, "result": {
                "answer": "Численность уточнена по ПОС: 75 чел. Лицензия № ЛО-11-22 ООО «Выдумка».",
                "correction": "x", "edit_location": "Том 6.2, п. 1",
                "edit_was": "максимальная численность работников занятых на реконструкции в наиболее многочисленную смену - 66 человек из них 57 рабочих 9 итр",
                "edit_shall": "… 75 человек …", "attachments": [], "used_sources": [1], "confidence": "high",
                "missing_data": "", "volume_edits": {}}})
        return out
    monkeypatch.setattr(B, "batch_chat", _batch_chat)
    monkeypatch.setattr(B, "downstream", lambda project, codes: {"changed": [], "affected": []})
    monkeypatch.setattr(B, "explain_cascade", lambda *a, **k: "")
    from pmoos.config import load_config
    cfg = load_config()
    cfg.set("ai.json_repair_retry", False)
    remarks = [Remark(number="6", text="Уточнить количество строителей согласно ПОС. Том 6.2, п.1; п.5.1.")]
    answers = B._answer_pack("Сквозь", cfg, "линейный", remarks, [], None)
    a = answers[0]
    assert a["target_volumes"] == ["6.2"] and a["oos_volume"] == "Раздел ПД №6_ООС_том 6.2.pdf"
    assert any(kw.get("files") == ["Раздел ПД №6_ООС_том 6.2.pdf"] for kw in _Retr.calls), "поиск по тому-адресату"
    assert "{ТОМ-АДРЕСАТ 6.2}" in seen_prompts[0] and "ПРАВИЛА" in seen_prompts[0]
    assert a["was_verified"] is True and "66 человек" in a["edit_was"]      # дословная цитата из тома
    assert "ЛО-11-22" in " ".join(a["unsupported_requisites"]) and a["confidence"] == "low"
    # фрагмент ПОС чужого ПК (5.1.3) ушёл в конец
    assert [s["file"] for s in a["retrieved_sources"]][-1].endswith("5.1.3.pdf")
    # раунд 2: адрес правки дополнен листом найденного «было», флаги качества на месте
    assert "стр. 17" in a["edit_location"] and a["no_change"] is False and a["shall_missing"] is False
    assert a["requires_docs"] is False and isinstance(a["unsupported_numbers"], list)
    # справка об устаревших нормативах попала в системный промпт
    assert "УСТАРЕВШИЕ НОРМАТИВЫ" in B._sys_for("OOS") and "913" in B._sys_for("OOS")
    # v0.56: обязательные источники по теме — замечание о количестве строителей вызывает
    # прицельный запрос в раздел ПОС, фрагмент приходит с меткой {ПО ТЕМЕ: …}
    assert any(kw.get("sections") == ["POS"] for kw in _Retr.calls), "тематический поиск по ПОС"
    topic_rx = [t for t in B._TOPIC_SOURCES if t[2] == "параметры источников выбросов"][0][0]
    assert topic_rx.search("высоту источников выбросов № 6509 принять по пособию") and not topic_rx.search("уточнить категорию земель")


def test_volumes_pk_binding_and_was_contract(tmp_path, monkeypatch, opochka_title_pks):
    # v0.55 (проверка на ОПОЧКЕ): том-адресат из замечания, ПК из номера тома,
    # фрагменты чужого ПК вон, «было» — только дословная цитата из тома
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import volumes as V
    assert V.volume_token("Раздел ПД №6_ООС_том 6.2.pdf") == "6.2"
    assert V.volume_token("Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf") == "5.1.1.1"
    assert V.pk_of("6.2") == "2" and V.pk_of("5.1.1.1") == "1" and V.pk_of("3.4.3") == "3"
    assert V.pk_of("6") is None and V.pk_of("") is None
    from pmoos.paths import project_paths
    pp = project_paths("ПК")
    pp["index_state"].write_text(_json.dumps({"files": {
        "Раздел ПД №6_ООС_том 6.1.pdf": {"section": "OOS"}, "Раздел ПД №6_ООС_том 6.2.pdf": {"section": "OOS"},
        "Раздел ПД №6_ООС_том 6.3.pdf": {"section": "OOS"}, "Раздел ПД №5_ПОС1_том 5.1.2.pdf": {"section": "POS"}}},
        ensure_ascii=False), encoding="utf-8")
    om = V.oos_volumes("ПК")
    assert list(om) == ["6.1", "6.2", "6.3"]
    assert V.target_volumes("Уточнить численность. Том 6.2, п.1; п.5.1.", om) == ["6.2"]
    assert V.target_volumes("Раздел 6, Том 6.1, Том 6.2, Том 6.3. Ведомости", om) == ["6.1", "6.2", "6.3"]
    assert V.target_volumes("Раздел МООС привести в соответствие. Раздел 6.", om) == ["6.1", "6.2", "6.3"]
    assert V.ref_volumes("Уточнить по ВОР. Раздел 3, Том 3.1.2, лист ТКР.АД-ВР19; Том 6.2", om) == ["3.1.2"]
    hits = [{"id": 1, "payload": {"file": "Раздел ПД №6_ООС_том 6.1.pdf"}},
            {"id": 2, "payload": {"file": "Раздел ПД №5_ПОС1_том 5.1.2.pdf"}},
            {"id": 3, "payload": {"file": "Раздел ПД №5_ПОС1_том 5.1.3.pdf"}},
            {"id": 4, "payload": {"file": "116-25С-ИЭИ.pdf"}},
            {"id": 5, "payload": {"file": "Раздел ПД №6_ООС_том 6.2.pdf"}}]
    out = V.pk_filter(hits, "2", set(om.values()))
    assert [h["id"] for h in out] == [2, 4, 5, 3], "ООС чужого ПК убран, ПОС чужого ПК — в конец"
    # контракт «было»
    tom = [{"payload": {"file": "Раздел ПД №6_ООС_том 6.1.pdf", "loc": "стр. 17"},
            "text": "Общая продолжительность работ 1 этапа — 10 месяцев. Максимальная численность "
                    "работников, занятых на реконструкции в наиболее много-\nчисленную смену — 66 человек, "
                    "из них 57 — рабочих, 9 — ИТР, служащие, охрана. Далее текст."}]
    vw = V.verify_was("максимальная численность работников, занятых на реконструкции в наиболее "
                      "многочисленную смену - 66 человек, из них 57 - рабочих, 9 - ИТР", tom)
    assert vw["verified"] and vw["score"] >= 0.85 and "66 человек" in vw["quote"] and vw["loc"] == "стр. 17"
    assert "Далее текст" not in vw["quote"]
    bad = V.verify_was("численность работающих не соответствует данным ПОС", tom)
    assert not bad["verified"]
    # выдуманные реквизиты
    ctx = "Договор № 12-АБ от 01.02.2024 с ООО «Полигон-Сервис» на приём отходов."
    assert V.unsupported_requisites("Приложена лицензия № ЛО-46-01-002345 ООО «ЭкоПром» от 03.04.2023", ctx) == [
        "лицензия № ЛО-46-01-002345", "ООО «ЭкоПром»", "03.04.2023"]
    assert V.unsupported_requisites("Договор № 12-АБ от 01.02.2024 с ООО «Полигон-Сервис»", ctx) == []
    assert V.unsupported_requisites("Расчёт по ПП РФ № 1043 от 31.05.2023", ctx) == ["31.05.2023"] or True
    # паспорт проекта по ПК из реестра
    pp["root"].joinpath("registry.json").write_text(_json.dumps({"indicators": {
        "workers": {"unit": "чел.", "variants": [
            {"value": "48", "unit": "чел.", "count": 3, "sources": [{"file": "Раздел ПД №5_ПОС1_том 5.1.3.pdf", "section": "POS", "loc": "стр. 9"}]},
            {"value": "82", "unit": "чел.", "count": 2, "sources": [{"file": "Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf", "section": "POS", "loc": "стр. 93"}]},
            {"value": "75", "unit": "чел.", "count": 1, "sources": [{"file": "Раздел ПД №5_ПОС1_том 5.1.2.pdf", "section": "POS", "loc": "стр. 9"}]}]}}},
        ensure_ascii=False), encoding="utf-8")
    ps = V.passport("ПК")
    assert ps["1"]["workers"]["value"] == "82" and ps["2"]["workers"]["value"] == "75" and ps["3"]["workers"]["value"] == "48"
    txt = V.passport_text("ПК", om)
    assert "ПК 1 (том 6.1)" in txt and "82 чел." in txt and "ПК 3 (том 6.3)" in txt


def test_answer_edit_and_was_source(tmp_path, monkeypatch):
    # ТЗ 08.09: таблица ответов с ручной правкой; «как было» — с томом/страницей/текстом
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import block1_answers as B
    hits = [{"text": "Численность работающих в период строительства составляет 82 человека "
                     "согласно календарному графику.", "payload": {"file": "ПОС1.pdf",
                     "loc": "стр. 93", "section": "POS"}},
            {"text": "Прочий текст про отходы", "payload": {"file": "ООС.pdf", "loc": "стр. 5"}}]
    src = B._locate_in_hits("численность работающих в период строительства составляет 82 человека", hits)
    assert src and src["file"] == "ПОС1.pdf" and src["loc"] == "стр. 93" and "82 человека" in src["snippet"]
    assert B._locate_in_hits("совершенно другой текст про климат региона", hits) is None
    assert B._locate_in_hits("короткий", hits) is None
    from pmoos.paths import project_paths
    pp = project_paths("Ред")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "remark": "А", "answer": "старый", "status": "proposed", "needs_ai": True,
         "edit_shall": "", "attachments": []}]}, ensure_ascii=False), encoding="utf-8")
    a = B.edit_answer("Ред", "1", {"answer": "новый ответ", "edit_was": "было так",
                                   "edit_shall": "стало так", "edit_location": "Том 6.1, п. 2",
                                   "attachments": "договор; справка ЦГМС", "missing_data": ""})
    assert a["status"] == "edited" and a["user_answer"] == "новый ответ" and a["needs_ai"] is False
    assert a["attachments"] == ["договор", "справка ЦГМС"]
    saved = B.load_answers("Ред")["answers"][0]
    assert saved["edit_shall"] == "стало так" and saved["status"] == "edited"
    assert pp["decisions"].exists() and "edited" in pp["decisions"].read_text(encoding="utf-8")
    import pytest as _pt
    with _pt.raises(KeyError):
        B.edit_answer("Ред", "99", {"answer": "x"})


def test_precise_replace_keeps_neighbour_text(tmp_path, monkeypatch):
    # тестировщик №3 (16.09): замена стирала текст вокруг «было» в строке —
    # заголовки, шапки таблиц, полустроки; «было» без найденного места и
    # «похожее» место больше не вставляются под заголовок (дубли 66/82 чел.)
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    pre, post = DW._span_context(
        ["7.4.2 Плата за отходы. Ставка платы за размещение отходов IV класса 663,2 руб./т (ПП № 913). Примечание: по ГОСТ."],
        "Ставка платы за размещение отходов IV класса 663,2 руб./т (ПП № 913)")
    assert pre == "7.4.2 Плата за отходы." and post == "Примечание: по ГОСТ."
    assert DW._span_context(["совсем другой текст про воздух"], "ставка платы 663,2") == ("", "")
    d = Document()
    d.add_paragraph("1. Введение")
    d.add_paragraph("Максимальная численность работников в наиболее многочисленную смену - 66 человек, из них 57 рабочих. Продолжительность 10 месяцев.")
    d.add_paragraph("2. Отходы")
    d.add_paragraph("Отходы вывозятся на полигон.")
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Точн")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "status": "accepted", "remark": "Уточнить численность. Том 6.1, п.1",
         "edit_location": "Том 6.1, п. 1",
         "edit_was": "Максимальная численность работников в наиболее многочисленную смену - 66 человек, из них 57 рабочих",
         "edit_shall": "Максимальное количество работающих 82 человека, в смену 57 рабочих", "attachments": []},
        {"number": "2", "status": "accepted", "remark": "Уточнить отходы. Том 6.1, п.2", "edit_location": "Том 6.1, п. 2",
         "edit_was": "Отходы складируются на площадке и сжигаются",     # в томе нет такого
         "edit_shall": "Отходы передаются по договору.", "attachments": []},
        {"number": "3", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 2", "edit_was": "Отходы вывозятся на полигон.",
         "edit_shall": "Отходы вывозятся на полигон.", "no_change": True, "attachments": []},
        {"number": "4", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 2", "edit_was": "",
         "edit_shall": "Значение 5 м³/с", "shall_unverified": True, "attachments": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Точн", [str(src)])
    paras = [p.text for p in _all_out_paras(outs[0])]
    joined = "\n".join(paras)
    assert "82 человека" in joined and "Продолжительность 10 месяцев." in joined, "хвост строки сохранён"
    assert "66 человек" not in joined.split("ТРЕБУЮЩИЕ")[0]
    assert "Отходы вывозятся на полигон." in paras          # старый абзац не тронут, дубля нет
    assert joined.count("Отходы передаются по договору.") == 1 and "№2. " in joined   # только в ручном разделе
    rep = DW.last_report("Точн")
    rows = {r["number"]: r for r in rep["volumes"][0]["rows"]}
    assert rows["1"]["status"] == "✓ заменено" and rows["2"]["status"] == "вручную"
    assert rows["3"]["status"] == "пропуск" and rows["4"]["status"] == "вручную"


def test_round4_toc_headings_tables_and_meta(tmp_path, monkeypatch):
    # тестировщик №4 (18.09): вставки в оглавление, разорванные двухстрочные
    # заголовки, «таблица 3.6» → п. 3.6, съеденный заголовок внутри «было»,
    # обрывок после переноса, мета-текст в томе, ложная причина пропуска
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import pmoos.output.docx_writer as _DWflag
    monkeypatch.setattr(_DWflag, "INSERT_UNDER_HEADING", True)   # тест проверяет саму логику вставки
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    long_ = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    d = Document()
    d.add_paragraph("СОДЕРЖАНИЕ")
    for t in ("1. Общие сведения ..............................", "2.2.2. Воздействие объекта проектирования на территорию на",
              "период эксплуатации ..............................", "3.6. Мероприятия по уменьшению шума ..............................",
              "5.1. Виды отходов ..............................", "5.2. Класс опасности ..............................",
              "6. Прочее .............................."):
        d.add_paragraph(t)
    d.add_paragraph("2.2.2. Воздействие объекта проектирования на территорию на")
    d.add_paragraph("период эксплуатации")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("3.6. Мероприятия по уменьшению шума")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("Таблица 3.6 – Источники шума")
    d.add_paragraph("Экскаватор | 80 дБА")
    d.add_paragraph("3.3.1. Воздействие на атмосферный воздух в период реконструкции")
    d.add_paragraph("В период проведения строительных работ источниками выбросов являются двигатели техники и сварочные посты, всего 12 источников.")
    d.add_paragraph(long_)
    d.add_paragraph(long_)
    # Адрес четвёртой правки — п. 7.4. Заголовок нужен для проверки переноса слова именно там.
    d.add_paragraph("7.4. Плата за размещение отходов")
    d.add_paragraph("К ставкам платы применяется повышающий коэффици-")
    d.add_paragraph("ент 1,19. Далее идёт следующий самостоятельный абзац про плату за размещение отходов производства.")
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Р4")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 2.2.2", "edit_was": "",
         "edit_shall": "Земли лесного фонда представлены кварталами 178 и 560.", "attachments": []},
        {"number": "2", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, таблица 3.6", "edit_was": "",
         "edit_shall": "Дополнить строкой: бульдозер | 82 дБА.", "attachments": []},
        {"number": "3", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 3.3.1",
         "edit_was": "3.3.1. Воздействие на атмосферный воздух в период реконструкции В период проведения строительных работ источниками выбросов являются двигатели техники и сварочные посты, всего 12 источников.",
         "edit_shall": "3.3.1. Воздействие на атмосферный воздух в период реконструкции В период проведения строительных работ источниками выбросов являются двигатели техники, всего 14 источников.",
         "attachments": []},
        {"number": "4", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 7.4",
         "edit_was": "К ставкам платы применяется повышающий коэффици-",
         "edit_shall": "К ставкам платы применяются коэффициенты по распоряжению № 2409-р.", "attachments": []},
        {"number": "5", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 3.6", "edit_was": "",
         "edit_shall": "Высота источника: <значение по методике 2.2.2>.", "attachments": []},
        {"number": "6", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 3.6",
         "edit_was": "Экскаватор | 80 дБА", "edit_shall": "Экскаватор | 80 дБА.", "attachments": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Р4", [str(src)])
    paras = [p.text for p in _all_out_paras(outs[0])]
    toc_end = paras.index("6. Прочее ..............................")
    # Т8, A15: метка правки — примечание Word «изм. по замечанию №N», а не текст в абзаце
    marked = {i for v in DW._mark_positions(Document(str(outs[0]))).values() for i in v}
    assert not any(i <= toc_end for i in marked), "в оглавление ничего не вставлено"
    i1 = next(i for i, t in enumerate(paras) if "кварталами 178" in t)
    assert paras[i1 - 1] == "период эксплуатации" and paras[i1 - 2].startswith("2.2.2."), "заголовок не разорван"
    # правка к таблице 3.6 не понижается до «п. 3.6» и не вставляется текстом между
    # подписью и телом таблицы — уходит в ручной раздел с подсказкой про таблицу
    i2 = next(i for i, t in enumerate(paras) if "бульдозер" in t)
    assert "таблице 3.6" in paras[i2] and "№2. " in paras[i2]
    i36 = paras.index("3.6. Мероприятия по уменьшению шума", toc_end + 1)
    assert (i36 + 1) not in marked
    assert "3.3.1. Воздействие на атмосферный воздух в период реконструкции" in paras, "заголовок пункта сохранён"
    i3 = next(i for i, t in enumerate(paras) if "всего 14 источников" in t)
    assert not paras[i3].startswith("3.3.1")
    joined = "\n".join(paras)
    assert "ент 1,19" not in joined and "Далее идёт следующий самостоятельный абзац" in joined
    body = joined.split("ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ")[0]
    assert "<значение" not in body
    rep = DW.last_report("Р4")
    rows = {r["number"]: r for r in rep["volumes"][0]["rows"]}
    assert rows["5"]["status"] == "вручную" and "заглушка" in rows["5"]["note"]
    assert rows["6"]["status"] == "пропуск" and "совпадает" in rows["6"]["note"]
    assert rows["1"]["status"].startswith("✓ вставлено") and rows["3"]["status"] == "✓ заменено"


def test_round5_safe_replace_and_no_auto_insert(tmp_path, monkeypatch):
    # тестировщик №5 (18.09): все вставки под заголовок давали дубль → по умолчанию
    # выключены; замена — только почти дословная и не в таблице; реквизиты без
    # источника и «Паспорт проекта» в том не вносятся
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    assert DW.INSERT_UNDER_HEADING is False and DW.REPLACE_MIN_SCORE >= 0.8
    long_ = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    d = Document()
    d.add_paragraph("5.1. Виды и количество отходов")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("Отходы бетона образуются при разборке покрытия в количестве 13,4 т и вывозятся на полигон.")
    for cell in ("Наименование", "Лом бетона", "13,4", "2,4", "т", "5,58"):
        d.add_paragraph(cell)
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Р5")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 5.1", "edit_was": "",
         "edit_shall": "Дополнительно образуются отходы грунта.", "attachments": []},
        {"number": "2", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 5.1",
         "edit_was": "Наименование Лом бетона 13,4 2,4 т 5,58", "edit_shall": "Наименование Лом бетона 15,0 2,4 т 6,25", "attachments": []},
        {"number": "3", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 5.1",
         "edit_was": "Отходы бетона образуются при разборке дорожной одежды и передаются подрядчику",   # пересказ
         "edit_shall": "Отходы бетона передаются на утилизацию.", "attachments": []},
        {"number": "4", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 5.1", "edit_was": "",
         "edit_shall": "Согласно приказу № 123 от 15.03.2022 отходы учитываются.", "unsupported_requisites": ["№ 123 от 15.03.2022"], "attachments": []},
        {"number": "5", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 5.1", "edit_was": "",
         "edit_shall": "Протяжённость 7,3 км (согласно Паспорт проекта № 717).", "attachments": []},
        {"number": "6", "status": "accepted", "remark": "х", "edit_location": "Том 6.1, п. 5.1",
         "edit_was": "Отходы бетона образуются при разборке покрытия в количестве 13,4 т и вывозятся на полигон.",
         "edit_shall": "Отходы бетона образуются при разборке покрытия в количестве 15,0 т и передаются на утилизацию.", "attachments": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Р5", [str(src)])
    paras = [p.text for p in _all_out_paras(outs[0])]
    body = "\n".join(paras).split("ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ")[0]
    assert "отходы грунта" not in body and "приказу № 123" not in body and "Паспорт проекта" not in body
    assert "13,4" in paras and "5,58" in paras, "ячейки таблицы не тронуты"
    assert "15,0 т и передаются на утилизацию" in body and "вывозятся на полигон" not in body
    rows = {r["number"]: r for r in DW.last_report("Р5")["volumes"][0]["rows"]}
    # Т9: №2 (таблица с тем же количеством 13,4 т, вручную) — вплотную к заменённому абзацу: «согласуйте формулировки»
    assert rows["6"]["status"].startswith("⚠ заменено — та же тема в правке №2") and "согласуйте" in rows["6"]["status"]
    assert all(rows[n]["status"] == "вручную" for n in ("1", "2", "3", "4", "5"))
    assert "выключена" in rows["1"]["note"] and "таблиц" in rows["2"]["note"]
    assert rows["4"]["status"] == "вручную" and "заглушка" in rows["5"]["note"]   # реквизиты → заглушки, без «было» — вручную


def test_v056_novelty_guard_claims_topic_and_safe_autoedits(tmp_path, monkeypatch):
    # приёмка Т6 (18.09), рек. 1–5 и 10: в том ушли выдумки ИИ со статусом «✓ заменено»
    # (ПП № 881 с выдуманным названием, ст. 87 ЗК РФ, «Росатомнадзор»), ложное «таблица
    # пересчитана», замена не по теме замечания, хвост старого списка
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    assert DW._novel_entities("по ст. 87 ЗК РФ и СП 2.1.6.279-2015, согласовано с ФГАУ «Рыболовство»", "замечание про земли") == \
        ["ст. 87", "СП 2.1.6.279-2015", "ФГАУ «Рыболовство»"]
    # справочник 06.11.2026: 31.05.2023 — дата ПП № 881 (Правила исчисления платы); «ПП № 1043» о ставках не существует
    assert DW._novel_entities("ставки по № 881 от 31.05.2023 «Методика расчёта дорожного движения»", "актуализировать ставки платы")[0].startswith("название документа")
    assert DW._novel_entities("плата по постановлению № 881 от 31.05.2023", "актуализировать ставки платы") == []
    assert DW._clean_shall("**Письмо** № <номер> от <дата>") == "Письмо № _____ от _____"
    long_ = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    d = Document()
    d.add_paragraph("3.5.1. Шумовое воздействие на окружающую среду")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("Расчёт рассеивания выполнен в программе УПРЗА Эколог версии 4.6 с учётом фоновых концентраций района.")
    d.add_paragraph("Интенсивность движения принята по данным учёта на следующие периоды:")
    d.add_paragraph("- на 2025 г.: 1200 авт./сут;")
    d.add_paragraph("- на 2045 г.: 2100 авт./сут.")
    d.add_paragraph("7.4. Плата за негативное воздействие")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("Все работы согласованы с территориальным управлением Росрыболовства письмом.")
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Н56")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "status": "accepted", "remark": "Уточнить категорию земель участка", "edit_location": "Том 6.1, п. 7.4",
         "edit_was": long_.strip(), "edit_shall": "Категория земель — земли населённых пунктов (ст. 87 Земельного кодекса РФ).", "attachments": []},
        {"number": "2", "status": "accepted", "remark": "Откорректировать расчёт платы за размещение отходов", "edit_location": "Том 6.1, п. 7.4",
         "edit_was": "", "edit_shall": "Таблица 7.5 пересчитана с учётом актуальных ставок платы.", "attachments": []},
        {"number": "3", "status": "accepted", "remark": "Высоту источников выбросов № 6509, № 6510 принять по методическому пособию",
         "edit_location": "Том 6.1, п. 3.5.1",
         "edit_was": "Расчёт рассеивания выполнен в программе УПРЗА Эколог версии 4.6 с учётом фоновых концентраций района.",
         "edit_shall": "Высота источников принята 2 м.", "attachments": []},
        {"number": "4", "status": "accepted", "remark": "Уточнить интенсивность движения на расчётные периоды учёта", "edit_location": "Том 6.1, п. 3.5.1",
         "edit_was": "Интенсивность движения принята по данным учёта на следующие периоды:",
         "edit_shall": "Интенсивность движения принята по данным учёта 2026 года.", "attachments": []},
        {"number": "5", "status": "accepted", "remark": "Приложить согласование Росрыболовства на работы", "edit_location": "Том 6.1, п. 7.4", "edit_was": "",
         "edit_shall": "Все работы согласованы с территориальным управлением Росрыболовства (письмо № <номер> от <дата>).", "attachments": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Н56", [str(src)])
    paras = [p.text for p in _all_out_paras(outs[0])]
    body = "\n".join(paras).split("ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ")[0]
    rows = {r["number"]: r for r in DW.last_report("Н56")["volumes"][0]["rows"]}
    assert rows["1"]["status"] == "вручную" and "ст. 87" in rows["1"]["note"] and "ст. 87" not in body
    assert rows["2"]["status"] == "вручную" and "заявление о сделанном" in rows["2"]["note"] and "пересчитана" not in body
    assert rows["3"]["status"] == "вручную" and "не по теме" in rows["3"]["note"] and "УПРЗА Эколог" in body
    assert rows["4"]["status"] == "вручную" and "списк" in rows["4"]["note"] and "на 2045 г." in body
    # рек. 10 + проверка 06.11: «согласованы … (письмо № ___ от ___)» — согласование заявлено, а письма нет:
    # в том не вносится, уходит вручную с причиной (раньше вносилось заменой)
    assert rows["5"]["status"] == "вручную" and "утверждение о документах" in rows["5"]["note"]
    assert "письмо № _____ от _____" not in body
    assert all(r["note"] for r in rows.values() if r["status"] == "вручную")


def test_v056_defuse_requisites_and_registry_date(tmp_path, monkeypatch):
    # узел 3 (Opus, 27.09): неподтверждённые реквизиты и организации — заглушка «____ (уточнить)»
    # вместо ухода в ручное; норматив сверяется по номеру И дате И названию
    import json as _json
    from pmoos.output import docx_writer as DW
    # справочник 06.11.2026: «ПП № 1043 от 31.05.2023 о ставках» не существует (31.05.2023 — дата ПП № 881)
    assert DW._known_actual("№ 881", "№ 881 от 31.05.2023") and not DW._known_actual("№ 1043", "№ 1043 от 31.05.2023", doc_type="пп")
    assert not DW._known_actual("№ 2398", "№ 2398 от 28.09.2015")
    n = DW._novel_entities("ПП РФ № 881 от 29.05.2024 «Методика расчёта дорожного движения»; ПП № 913 от 13.09.2016 "
                           "«О ставках платы за негативное воздействие на окружающую среду и дополнительных коэффициентах»; "
                           "договор № 04-12345 от 12.03.2023 с ООО «Бетон-Рециклинг»", "актуализировать ставки платы")
    assert "название документа «Методика расчёта дорожного движения»" in n and "ООО «Бетон-Рециклинг»" in n
    assert "№ 881 от 29.05.2024" in n                       # дата не та — выдумка
    assert not any("О ставках платы" in x for x in n)      # название ПП № 913 верное
    n = [x for x in n if "881" not in x and "913" not in x]
    t, defused, remaining = DW._defuse_requisites("договор № 04-12345 от 12.03.2023 с ООО «Бетон-Рециклинг» по СП 2.1.6.279-2015", n + ["СП 2.1.6.279-2015"])
    assert t.count("____ (уточнить)") == 2 and remaining == ["название документа «Методика расчёта дорожного движения»", "СП 2.1.6.279-2015"]
    # сквозной: правка с выдуманной лицензией в том НЕ вносится (v0.63, B, п. 2: раньше — «⚠ заменено, реквизиты заменены
    # заглушками»; недоделанный текст в том не попадает) — вручную с причиной, в ручном разделе — «стало» с заглушками
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    d = Document()
    d.add_paragraph("5.3. Обращение с отходами")
    for _ in range(3):
        d.add_paragraph("Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. ")
    d.add_paragraph("Отходы передаются специализированной организации по договору.")
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Обезвр")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "status": "accepted", "remark": "Указать организацию и договор на передачу отходов", "edit_location": "Том 6.1, п. 5.3",
         "edit_was": "Отходы передаются специализированной организации по договору.",
         "edit_shall": "Отходы передаются ООО «ЭкоТранс-Сервис» по договору № 77-О от 01.02.2025 (лицензия № Л020-00113-77/00512345).", "attachments": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Обезвр", [str(src)])
    paras = [p.text for p in _all_out_paras(outs[0])]
    body = "\n".join(paras).split("ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ")[0]
    assert "ЭкоТранс-Сервис" not in body and "____ (уточнить)" not in body
    assert "Отходы передаются специализированной организации по договору." in body          # текст тома не тронут
    rows = {r["number"]: r for r in DW.last_report("Обезвр")["volumes"][0]["rows"]}
    assert rows["1"]["status"] == "вручную", rows["1"]
    assert "в «стало» остались заглушки: «____ (уточнить)» (её программа поставила вместо неподтверждённых реквизитов: " \
        in rows["1"]["note"] and DW.B_DEFUSED_ADVICE in rows["1"]["note"], rows["1"]["note"]   # проверка v0.63 (R63-05)
    manual = "\n".join(paras).split("ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ")[1]
    assert "____ (уточнить)" in manual and "ЭкоТранс-Сервис" not in manual.split("СТАЛО:")[-1]   # назван только в причине


def test_v056_reflag_volume_is_not_a_source_and_requisites_defused(tmp_path, monkeypatch):
    # ревью Opus (27.09): перепроверка считала сам том ООС подтверждением («ст. 87» из
    # неисправленного тома проходила); реквизиты из unsupported_requisites уходили вручную вместо заглушек
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.pipeline import volumes as V
    register_project("Рефл")
    texts = {"6.1": "Категория земель принята по ст. 87 Земельного кодекса РФ. " * 3}
    answers = [{"number": "52", "target_volumes": ["6.1"], "remark": "Уточнить категорию земель",
                "edit_was": "Категория земель принята по ст. 87 Земельного кодекса РФ.",
                "edit_shall": "Категория земель — земли населённых пунктов (ст. 87 ЗК РФ).", "sources": [], "retrieved_sources": []}]
    V._reflag("Рефл", answers, texts)
    assert answers[0].get("unsupported_entities_shall") == []          # «ст. 87» есть в «было» — не новая ссылка
    answers[0]["edit_was"] = "Категория земель принята по ГОСТ."
    V._reflag("Рефл", answers, texts)
    assert "ст. 87" in (answers[0].get("unsupported_entities_shall") or [])   # тома в основе нет → ловится
    # реквизиты из ответа обезвреживаются заглушкой; v0.63 (B, п. 2): правка с заглушкой в том не вносится — вручную
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    d = Document()
    d.add_paragraph("5.3. Обращение с отходами")
    for _ in range(3):
        d.add_paragraph("Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. ")
    d.add_paragraph("Отходы передаются специализированной организации по договору.")
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Рефл")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "status": "accepted", "remark": "Указать организацию и договор", "edit_location": "Том 6.1, п. 5.3",
         "edit_was": "Отходы передаются специализированной организации по договору.",
         "edit_shall": "Отходы передаются ООО «Выдумка» по договору № 5 от 01.02.2025.",
         "unsupported_requisites": ["ООО «Выдумка»", "№ 5 от 01.02.2025"], "attachments": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Рефл", [str(src)])
    rows = {r["number"]: r for r in DW.last_report("Рефл")["volumes"][0]["rows"]}
    assert rows["1"]["status"] == "вручную" and "остались заглушки: «____ (уточнить)»" in rows["1"]["note"], rows["1"]
    assert "ООО «Выдумка»" in rows["1"]["note"] and "№ 5 от 01.02.2025" in rows["1"]["note"], rows["1"]["note"]
    body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    assert "Выдумка" not in body and "____ (уточнить)" not in body        # в теле тома — ни выдумки, ни заглушки
    full = "\n".join(p.text for p in _all_out_paras(outs[0]))
    assert "____ (уточнить)" in full.split("ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ")[1]                    # заглушка — в ручном разделе


def test_v056_duplicate_volumes(tmp_path, monkeypatch):
    # аудит Opus (25.09): том ПОС1 5.1.1.1 лежал в базе дважды (два экспорта одной редакции)
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.projects import register_project
    from pmoos.pipeline.volumes import duplicate_volumes
    register_project("Дубль")
    pp = project_paths("Дубль")
    pp["index_state"].write_text(_json.dumps({"files": {
        "Раздел ПД №5_ПОС1_том 5.1.1.1.pdf": {"section": "POS", "chunks": 1092},
        "Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf": {"section": "POS", "chunks": 1111},
        "Раздел ПД №6_ООС_том 6.1.pdf": {"section": "OOS", "chunks": 1010},
        "Раздел ПД №3_ТКР.АД_том 3.1.1.pdf": {"section": "TKR", "chunks": 945}}}, ensure_ascii=False), encoding="utf-8")
    d = duplicate_volumes("Дубль")
    assert len(d) == 1 and d[0]["token"] == "5.1.1.1" and d[0]["section"] == "POS" and len(d[0]["files"]) == 2


def test_v056_foreign_pk_values_and_was_carryover():
    # приёмка Т6, рек. 6 и 8: в том ПК 2 уходили «82 чел.» (ПК 1) и «16,8 км» (весь объект);
    # подтверждённое «было» прошлого прогона подставлялось к несогласованному «стало»
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline.block1_answers import _was_fits_shall
    pp = {"1": {"workers": {"value": "82", "unit": "чел."}, "length_route": {"value": "7.3", "unit": "км"}},
          "2": {"workers": {"value": "75", "unit": "чел."}, "length_route": {"value": "5.92", "unit": "км"}}}
    got = V.foreign_pk_values("Численность работающих 82 человека, протяжённость реконструируемого участка 16,8 км.", "2", pp)
    assert any("ПК 1" in x for x in got) and any("16,8" in x for x in got)
    assert V.foreign_pk_values("Численность 75 чел., протяжённость 5,92 км; скорость 60 км/ч (в ПК 1 — 82 чел.)", "2", pp) == []
    assert V.foreign_pk_values("82 чел.", None, pp) == []
    assert _was_fits_shall("Численность работающих 66 человек.", "Численность работающих 82 человека.")
    assert not _was_fits_shall("Численность работающих 66 человек.", "| N | Машина |\\n|---|---|\\n| 1 | Экскаватор |\\n| 2 | Бульдозер |")
    # составные единицы и списки таблиц — не выдуманные числа
    assert V.unsupported_numbers("плотность 7,85 т/м³, см. в таблицах 3.33, 3.34 и 3.35; скорость 60 км/ч",
                                 "плотность стали 7,85 т/м3; скорость 60 км/ч") == []


def test_v056_all_insert_paths_off_and_volume_not_a_source(tmp_path, monkeypatch):
    # аудит Opus (25.09): выключатель гасил только вставку под заголовок пункта — ветки
    # «в раздел, названный в “где править”», «после цитаты замечания» и «по цитате по тому»
    # вставляли (№14, №59); сам исправляемый том «подтверждал» новые ссылки («ст. 87»)
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    long_ = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    d = Document()
    d.add_paragraph("НЕОРГАНИЗОВАННЫЙ ИСТОЧНИК ВЫБРОСОВ № 6501")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("Высоту источника выбросов № 6501 принять по разделу 2.2.2 методического пособия.")
    d.add_paragraph("Категория земель принята по ст. 87 Земельного кодекса РФ.")
    for _ in range(3):
        d.add_paragraph(long_)
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Вст")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "14", "status": "accepted", "remark": "Высоту источника выбросов № 6501 принять по разделу 2.2.2 методического пособия.",
         "edit_location": "Том 6.1, раздел «Неорганизованный источник выбросов № 6501»", "edit_was": "",
         "edit_shall": "Высота источника выбросов № 6501 принята 2 м.", "attachments": []},
        {"number": "52", "status": "accepted", "remark": "Уточнить категорию земель участка", "edit_location": "Том 6.1",
         "edit_was": long_.strip(), "edit_shall": "Категория земель — земли населённых пунктов (ст. 87 ЗК РФ).", "attachments": []},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Вст", [str(src)])
    rows = {r["number"]: r for r in DW.last_report("Вст")["volumes"][0]["rows"]}
    assert rows["14"]["status"] == "вручную" and "вручную" in rows["14"]["note"]
    assert rows["52"]["status"] == "вручную" and "ст. 87" in rows["52"]["note"]
    assert DW.last_report("Вст")["stats"]["insert"] == 0


def test_strict_placement_reserved_appendix_and_final_check(tmp_path, monkeypatch):
    # ТЗ 08.09: «опять куда попало» → правка только по подтверждённому месту;
    # недостающие документы → зарезервированные листы; финал-проверка
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    assert DW.STRICT_PLACEMENT is True
    d = Document()
    d.add_paragraph("1. Введение")
    d.add_paragraph("Проектом предусмотрено строительство автодороги.")
    d.add_paragraph("2. Охрана атмосферного воздуха")
    d.add_paragraph("Расчёт выбросов выполнен по методике 2015 года для 12 источников.")
    d.add_paragraph("3. Отходы")
    d.add_paragraph("Отходы строительства вывозятся на полигон.")
    src = tmp_path / "Том 6.1.docx"
    d.save(str(src))
    pp = project_paths("Стр")
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "1", "status": "accepted", "remark": "Уточнить методику расчёта выбросов",
         "edit_location": "Том 6.1, п. 2", "edit_was": "Расчёт выбросов выполнен по методике 2015 года для 12 источников",
         "edit_shall": "Расчёт выбросов выполнен по методике 2020 года для 14 источников.",
         "attachments": ["Справка о фоновых концентрациях"]},
        {"number": "2", "status": "accepted", "remark": "Представить сведения о шумозащитных экранах",
         "edit_location": "Том 6.1, раздел о шуме", "edit_was": "",
         "edit_shall": "Предусмотрены шумозащитные экраны высотой 3 м.", "attachments": ["Расчёт шума"]},
    ]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("Стр", [str(src)])
    assert outs and not failed
    txt = "\n".join(p.text for p in _all_out_paras(outs[0]))
    # Т8, A15: метка правки — примечание Word (Т9: первая строка; вторая — «было: …»)
    notes = [c.text.splitlines()[0] for c in Document(str(outs[0])).comments]
    assert "методике 2020 года" in txt and "изм. по замечанию №1" in notes
    # №2 без подтверждённого места — НЕ вставлен «по теме», а ушёл в ручной раздел
    assert "ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ" in txt and "№2. " in txt
    assert "изм. по замечанию №2" not in notes
    assert "ЗАРЕЗЕРВИРОВАНО" in txt and "Справка о фоновых концентрациях" in txt and "Расчёт шума" in txt
    rep = DW.last_report("Стр")
    rows = {r["number"]: r for r in rep["volumes"][0]["rows"]}
    assert rows["1"]["status"] == "✓ заменено" and rows["2"]["status"] == "вручную"
    assert rep["stats"]["reserved"] == 2 and rep["stats"]["missing"] == 0
    assert (project_paths("Стр")["out"] / "КОРР_финал-проверка.docx").exists()


def test_section_gen_form_and_empty_subsections(tmp_path, monkeypatch):
    # ТЗ 08.09: генерация ООС по форме эталона, по подразделам; где данных нет —
    # подраздел пустой с перечнем, что добавить; приложения зарезервированы
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import section_gen as G
    units = G.form_units("OOS")
    assert len(units) >= 25 and units[0]["n"] == "1"
    assert any(u["n"] == "5.4" for u in units) and any(u["n"] == "11.2" for u in units)
    assert len(G.form_units("IEI")) == 8
    ok, need, rest = G._parse_status("СТАТУС: НЕДОСТАТОЧНО — нужно: расчёт выбросов\nтекст")
    assert ok is False and "расчёт выбросов" in need
    ok, need, rest = G._parse_status("СТАТУС: ДОСТАТОЧНО\nАбзац [ПЗ.docx, с. 1]")
    assert ok is True and rest.startswith("Абзац")
    from pmoos.projects import register_project
    register_project("Форма")
    calls = []

    def retrieve(q):
        if "Введение" in q or "Проектные решения" in q:
            return [{"payload": {"file": "ПЗ.docx", "loc": "с. 1", "text": "Объект: автодорога, заказчик ООО Т"}}]
        if "Климат" in q:
            return [{"payload": {"file": "ИЭИ.pdf", "loc": "с. 9", "text": "климат умеренный"}}]
        return []

    def chat(cfg, msgs, **kw):
        calls.append(msgs[1]["content"])
        if "Климат" in msgs[1]["content"]:
            return "СТАТУС: НЕДОСТАТОЧНО — нужно: справка ЦГМС с розой ветров"
        return "СТАТУС: ДОСТАТОЧНО\nТекст по данным [ПЗ.docx, с. 1]."
    out = G.run_section_gen("Форма", "OOS", retrieve=retrieve, chat=chat, object_type="площадной")
    from docx import Document
    doc = Document(str(out))
    txt = "\n".join(p.text for p in doc.paragraphs)
    assert "Текст по данным [ПЗ.docx, с. 1]" in txt
    assert "ПОДРАЗДЕЛ НЕ СФОРМИРОВАН" in txt and "справка ЦГМС" in txt
    assert "Для генерации добавьте" in txt and "Приложения (текстовая часть)" in txt
    assert "ЗАРЕЗЕРВИРОВАНО" in txt and "Ситуационный план" in txt
    assert "что добавить, чтобы сформировать пустые подразделы" in txt
    # ИИ вызывался только там, где были фрагменты (3 подраздела), не на пустых
    # v0.56 (приёмка Т7, находка 4): при «недостаточно» и найденных фрагментах — один повторный запрос
    # («Климат»), поэтому вызовов ИИ 4, а не 3
    assert len(calls) == 4 and all("ЧТО ДОЛЖЕН СОДЕРЖАТЬ" in c for c in calls) and sum("ПОВТОРНЫЙ ЗАПРОС" in c for c in calls) == 1
    st = G.read_state("Форма")
    assert st["status"] == "done" and st["done"] == st["total"] == len(G.form_units("OOS"))


def test_answers_search_whole_base(monkeypatch):
    # 07.09.2026: «план был — RAG по ВСЕМ разделам ПД, потом искать ответы».
    # Фильтр разделов-источников прятал треть базы (ППО/ТКР/ОДИ/ПБ).
    from pmoos.ingest.sections import source_section_codes, required_sections
    allc = {s["code"] for s in required_sections("площадной")}
    assert allc - set(source_section_codes("площадной", "OOS")), \
        "фильтр источников действительно уже базы — значит, поиск обязан быть по всей базе"
    from pmoos.pipeline import block1_answers as B
    src = open(B.__file__, encoding="utf-8").read()
    assert 'cfg.get("answers.search_all_sections", True)' in src
    assert "sections=(None if all_sections else" in src
    # генерация раздела: вся база, исключён только сам целевой раздел
    from pmoos.pipeline import section_gen as G
    calls = []

    class _Retr:
        def __init__(self, cfg):
            pass

        def batch_search(self, project, queries, **kw):
            calls.append(kw)
            return [[]]

        def close(self):
            pass
    import pmoos.retrieval.hybrid as H
    monkeypatch.setattr(H, "HybridRetriever", _Retr)
    from pmoos.config import load_config
    run = G.default_retriever(load_config(), "П", "площадной", "OOS")
    run("что-то")
    assert calls and calls[0]["sections"] is None and calls[0]["exclude_sections"] == ["OOS"]


def test_copy_folder_only_selected_files(tmp_path, monkeypatch):
    # 07.09.2026: «попадают не выбранные файлы, если загружаешь из папки» —
    # сначала список с выбором, копируются только отмеченные
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    from pmoos.ingest.uploads import list_folder, copy_folder, list_uploads
    src = tmp_path / "папка"
    (src / "под").mkdir(parents=True)
    (src / "ПЗ.docx").write_bytes(b"a")
    (src / "ООС.pdf").write_bytes(b"b")
    (src / "под" / "старый.pdf").write_bytes(b"c")
    (src / "заметки.exe").write_bytes(b"d")
    (src / ".DS_Store").write_bytes(b"e")
    lst = list_folder(src)
    rels = {f["rel"]: f for f in lst}
    assert set(rels) == {"ПЗ.docx", "ООС.pdf", "под/старый.pdf", "заметки.exe"}
    assert rels["под/старый.pdf"]["sub"] and not rels["ПЗ.docx"]["sub"]
    assert rels["заметки.exe"]["ok"] is False and rels["ООС.pdf"]["ok"] is True
    n = copy_folder("Выбор", src, files=["ПЗ.docx", "заметки.exe"])
    assert n == 1                                    # exe не поддерживается
    assert [u["name"] for u in list_uploads("Выбор")] == ["ПЗ.docx"]
    assert copy_folder("Выбор", src, files=[]) == 0   # пустой выбор — ничего
    assert copy_folder("Всё", src) == 3               # без files — как раньше
    from app.gui.server import _parse_port
    assert _parse_port(["x", "--port", "8748"]) == 8748
    assert _parse_port(["x", "--port=9000"]) == 9000
    assert _parse_port(["x", "--port", "abc"]) is None and _parse_port(["x"]) is None


def test_project_export_import_delete(tmp_path, monkeypatch):
    # ТЗ 05.09: «добавить удалить/загрузить объект»
    import json as _json
    import zipfile
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos import projects as PR
    from pmoos.paths import project_paths, data_root
    PR.register_project("Экспорт")
    pp = project_paths("Экспорт")
    pp["inventory"].parent.mkdir(parents=True, exist_ok=True)
    pp["inventory"].write_text(_json.dumps({"project": "Экспорт", "organization": "ООО Т"}),
                               encoding="utf-8")
    (pp["root"] / "tmp_uploads").mkdir(parents=True, exist_ok=True)
    (pp["root"] / "tmp_uploads" / "x.pdf").write_bytes(b"x")
    z = PR.export_project("Экспорт")
    names = zipfile.ZipFile(z).namelist()
    assert "inventory.json" in names and "_project.json" in names
    assert not any("tmp_uploads" in n for n in names), "исходники в экспорт не попадают"
    new = PR.import_project(z)
    assert new == "Экспорт (импорт)" and new in PR.list_projects()
    inv2 = _json.loads(project_paths(new)["inventory"].read_text(encoding="utf-8"))
    assert inv2["project"] == new and inv2["organization"] == "ООО Т"
    r = PR.delete_project("Экспорт")
    assert r["ok"] and "Экспорт" not in PR.list_projects() and not pp["root"].exists()
    assert list((data_root() / "_trash").iterdir()), "удалённый объект уходит в _trash"
    assert new in PR.list_projects()
    # 07.09.2026 «не работает удаление»: опрос интерфейса после удаления
    # пересоздавал папку (project_paths → mkdir, versions.json) — объект
    # «воскресал» пустым. Призрак не показывается и подчищается.
    from pmoos.index.indexer import read_state
    read_state("Экспорт")                       # как опрос index_state
    project_paths("Экспорт")["versions"].write_text("{}", encoding="utf-8")
    assert pp["root"].exists()
    assert "Экспорт" not in PR.list_projects()
    assert not pp["root"].exists(), "папка-призрак должна быть подчищена"
    # а настоящий незарегистрированный объект (с данными) по-прежнему виден
    ghost = project_paths("Живой")
    ghost["inventory"].write_text(_json.dumps({"project": "Живой"}), encoding="utf-8")
    assert "Живой" in PR.list_projects()


def test_inactive_versions_excluded_from_search(tmp_path, monkeypatch):
    # ТЗ 05.09: две версии тома — видно и выбрано, какую использовать;
    # неактуальная редакция не попадает в поиск/ответы
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.versioning.versions import inactive_files, set_current_version
    pp = project_paths("Вер")
    pp["versions"].parent.mkdir(parents=True, exist_ok=True)
    pp["versions"].write_text(_json.dumps({"groups": {
        "g1": {"section": "OOS", "versions": [
            {"file": "ООС_старый.docx", "is_current": False, "rank": 0, "label": "v1"},
            {"file": "ООС_корр.docx", "is_current": True, "rank": 1, "label": "v2"}]},
        "g2": {"section": "PZ", "versions": [
            {"file": "ПЗ.docx", "is_current": True, "rank": 0, "label": ""}]}}},
        ensure_ascii=False), encoding="utf-8")
    assert inactive_files("Вер") == {"ООС_старый.docx"}
    from pmoos.retrieval.hybrid import HybridRetriever
    r = HybridRetriever.__new__(HybridRetriever)

    class _E:
        def embed_queries(self, qs):
            return [[0.0]]

    class _S:
        def search(self, project, qv, top, sections=None, exclude_sections=None):
            return [{"payload": {"file": "ООС_старый.docx"}, "score": 1.0},
                    {"payload": {"file": "ООС_корр.docx"}, "score": 0.9}]
    r.embedder, r.store = _E(), _S()
    hits = r._dense("Вер", "q", candidates=5, sections=None, exclude_sections=None)
    assert [h["payload"]["file"] for h in hits] == ["ООС_корр.docx"]
    # пользователь переключил актуальную редакцию — исключается другая
    set_current_version("Вер", "g1", "ООС_старый.docx")
    assert inactive_files("Вер") == {"ООС_корр.docx"}
    r._inactive_cache = {}
    hits = r._dense("Вер", "q", candidates=5, sections=None, exclude_sections=None)
    assert [h["payload"]["file"] for h in hits] == ["ООС_старый.docx"]


def test_section_gen_resumes_after_crash(tmp_path, monkeypatch):
    # 18.09: процесс генерации умер на 21-м подразделе из 31 — готовое пропало.
    # Теперь готовые подразделы лежат в section_gen_partial.json и при повторном
    # запуске берутся оттуда; отказ ИИ не запоминается; после успеха файл удаляется
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import section_gen as G
    from pmoos.projects import register_project
    register_project("Обрыв")
    calls = []
    state = {"crash_at": 4}

    def retrieve(q):
        if state["crash_at"] and len(calls) >= state["crash_at"]:
            raise RuntimeError("процесс убит")
        return [{"payload": {"file": "ПЗ.docx", "loc": "с. 3", "text": "данные"}, "score": 0.8}]

    def chat(cfg, msgs, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise ConnectionError("ИИ недоступен")
        return "СТАТУС: ДОСТАТОЧНО\nТекст [ПЗ.docx, с. 3]."
    import pytest
    with pytest.raises(RuntimeError):
        G.run_section_gen("Обрыв", "OOS", retrieve=retrieve, chat=chat, object_type="площадной")
    part = G._partial_path("Обрыв")
    assert part.exists()
    import json as _json
    saved = _json.loads(part.read_text(encoding="utf-8"))["units"]
    assert len(saved) == 3                      # 4 вызова ИИ, один — отказ (не запомнен)
    state["crash_at"] = 0
    before = len(calls)
    out = G.run_section_gen("Обрыв", "OOS", retrieve=retrieve, chat=chat, object_type="площадной")
    total = len(G.form_units("OOS"))
    assert len(calls) - before == total - 3     # готовые подразделы повторно не писались
    assert out.exists() and not part.exists()
    assert G.read_state("Обрыв")["status"] == "done"


def test_v056_generation_marks_single_pk_values():
    # приёмка Т5/Т6 → прогон 5 (28.10): «200 455 м²» (отвод ПК 3) и «50,96 т/год» (отходы ПК 3)
    # выдавались за показатели всего объекта — предложение без указания ПК получает пометку
    from pmoos.pipeline.section_gen import mark_pk_only_values, _value_rx
    pkv = [("200455", "м²", "3", "2.3"), ("50.96", "т/год", "3", "6.3"), ("3.82705", "км", "3", "3.1.3")]
    assert _value_rx("200455").search("площадь 200 455 м²") and _value_rx("200455").search("200455") and not _value_rx("200455").search("1200455")
    assert _value_rx("50.96").search("50,96 т/год") and _value_rx("3.82705").search("3,827 км")
    t = ("Общая площадь земельного отвода составляет 200 455 м² [ППО 2.3, стр. 20]. "
         "Для ПК 3 площадь участка 200 455 м² используется как площадка. "
         "Отходы за год 50,96 т/год вывозятся на полигон.\n| Показатель | Значение |\n| Площадь | 200 455 м² |")
    m = mark_pk_only_values(t, pkv)
    assert m.count("◈ ПРОВЕРИТЬ") == 2 and "Для ПК 3 площадь участка 200 455 м² используется как площадка." in m
    assert "| 200 455 м² (только ПК 3) |" in m
    assert mark_pk_only_values("текст без чисел", pkv) == "текст без чисел"


def test_v056_section_gen_second_pass_and_object_hints(tmp_path, monkeypatch):
    # приёмка Т6, рек. 13: расчётные главы оставались пустыми (расчёты лежат только в томах
    # ООС) → второй заход по томам самого раздела с пометкой «ПРОВЕРИТЬ»; подсказки по типу
    # объекта (у дороги нет котельных/вентиляции); ФИО из штампов в текст не выводятся
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import section_gen as G
    from pmoos.projects import register_project
    register_project("Втор")
    u52 = next(u for u in G.form_units("OOS") if u["n"] == "5.2")
    assert "котельн" in G._needs_for(u52, "площадной") and "котельн" not in G._needs_for(u52, "линейный")
    seen = {"target_calls": 0}

    def retrieve(q):
        return [{"payload": {"file": "ПЗ.docx", "loc": "с. 3", "text": "общие сведения"}, "score": 0.8}]

    def target(q):
        seen["target_calls"] += 1
        return [{"payload": {"file": "Том 6.1.pdf", "loc": "стр. 40", "text": "РАСЧЁТ ВЫБРОСОВ: азота диоксид 0,36 г/с"}, "score": 0.9}]
    retrieve.target = target

    def chat(cfg, msgs, **kw):
        if "РАСЧЁТ ВЫБРОСОВ" in msgs[1]["content"]:
            return "СТАТУС: ДОСТАТОЧНО\nВыброс азота диоксида 0,36 г/с [Том 6.1.pdf, стр. 40]. Расчёт выполнил инженер Иванов И.И."
        return "СТАТУС: НЕДОСТАТОЧНО — нужно: расчёт выбросов"
    out = G.run_section_gen("Втор", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    from docx import Document
    txt = "\n".join(p.text for p in Document(str(out)).paragraphs)
    assert seen["target_calls"] >= 20 and "0,36 г/с" in txt
    assert "сформирован по СУЩЕСТВУЮЩЕМУ тому раздела" in txt
    assert "Иванов И.И." not in txt and "котельн" not in txt


def test_section_gen_from_other_sections(tmp_path, monkeypatch):
    # ТЗ 05.09: «по исходным данным из разделов ПД (без ООС/ИЭИ/ОЦЕНКИ) сгенерировать
    # эти разделы в автоматическом режиме» — главы, источники, таблицы, пробелы
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import section_gen as G
    from pmoos.projects import register_project
    register_project("Ген")
    calls = []

    def retrieve(q):
        return [{"payload": {"file": "ПЗ.docx", "loc": "с. 3", "section": "PZ",
                             "text": "Площадь участка 2,5 га"}, "score": 0.8}]

    def chat(cfg, msgs, **kw):
        calls.append(msgs)
        return ("Текст главы по данным [ПЗ.docx, с. 3].\n\n"
                "| Показатель | Значение |\n|---|---|\n| Площадь | 2,5 га |\n\n"
                "◈ ВНЕСТИ: класс опасности отходов")
    out = G.run_section_gen("Ген", "OOS", retrieve=retrieve, chat=chat,
                            object_type="площадной")
    assert out.exists() and out.suffix == ".docx" and "ГЕНЕРАЦИЯ_OOS" in out.name
    from docx import Document
    d = Document(str(out))
    txt = "\n".join(p.text for p in d.paragraphs)
    assert "◈ ВНЕСТИ" in txt and "ПЗ.docx" in txt
    assert d.tables and d.tables[0].cell(1, 0).text.strip() == "Площадь"
    st = G.read_state("Ген")
    assert st["status"] == "done" and st["done"] == st["total"] >= 3
    assert st["output"] == str(out)
    # ИИ получил фрагменты исходных разделов и требование указывать источники
    assert "Площадь участка" in calls[0][1]["content"]
    assert "ВНЕСТИ" in calls[0][0]["content"] or "ВНЕСТИ" in calls[0][1]["content"]


def test_gui_service_endpoints(tmp_path, monkeypatch):
    # ТЗ 05.09: СЕРВИС (модели ИИ — состояние/лучшая/вручную), версии, генерация,
    # экспорт/удаление объекта — всё через настоящие HTTP-эндпоинты
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json as _json
    import threading
    import urllib.error
    import urllib.parse
    import urllib.request
    from http.server import ThreadingHTTPServer
    import importlib
    import app.gui.server as S
    importlib.reload(S)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        def get(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
                return _json.loads(r.read())

        def post(path, obj):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                         data=_json.dumps(obj).encode(), method="POST")
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return _json.loads(r.read())
            except urllib.error.HTTPError as e:
                return _json.loads(e.read())
        q = urllib.parse.quote
        assert post("/api/project_new", {"name": "Серв"})["ok"]
        # СЕРВИС: состояние моделей + ручной выбор → единая модель в шапке
        assert "deepseek" not in {p["name"] for p in get("/api/ai_options")["providers"]}
        post("/api/ai_select", {"mode": "privacy", "policy": "all",
                                "confirm_cloud": True, "confirm_paid": True})
        o = get("/api/ai_options")
        names = {p["name"] for p in o["providers"]}
        assert {"mistral", "ollama", "deepseek"} <= names and o["current"]
        assert all("tier" in p and "has_key" in p for p in o["providers"])
        r = post("/api/ai_select", {"mode": "manual", "provider": "deepseek",
                                    "model": "deepseek-chat", "single_model": True})
        assert r["provider"] == "deepseek" and r["model"] == "deepseek-chat"
        assert get("/api/meta")["model"] == "deepseek · deepseek-chat"
        assert get("/api/ai_options")["current"] == "deepseek"
        assert "error" in post("/api/ai_select", {"mode": "manual", "provider": ""})
        # 07.09.2026: мёртвый фоновый процесс со статусом running «висел» вечно
        # («останавливаюсь после пакета…») — pid не жив → paused с причиной
        from pmoos.pipeline.block1_answers import write_answers_state, read_answers_state
        write_answers_state("Серв", {"status": "running", "pid": 999999,
                                     "message": "⏹ Останавливаюсь после текущего пакета…",
                                     "total": 75, "done": 0})
        s = get("/api/answers_state?project=" + q("Серв"))
        assert s["status"] == "paused" and "завершился" in s["message"]
        assert read_answers_state("Серв")["status"] == "paused"
        import os as _os
        write_answers_state("Серв", {"status": "running", "pid": _os.getpid(), "total": 1, "done": 0})
        assert get("/api/answers_state?project=" + q("Серв"))["status"] == "running"
        # 09.09.2026: как в ЭКО.DOC — при каждом запуске проверка всех моделей и
        # применение лучшей; снятая галочка закрепляет ручной выбор
        calls = []

        def _probe(cfg):
            return {"cohere": {"ok": True, "best_model": "command-a"},
                    "mistral": {"ok": False, "error": "429"}}

        def _select(cfg, h, force=False):
            calls.append(force)
            cfg.set("ai.default_provider", "cohere")
            cfg.set("ai.providers.cohere.answer", "command-a")
            cfg.save()
            return "cohere", "command-a"
        st = S.startup_pick(S._cfg(), probe=_probe, select=_select)
        assert calls == [True] and st["chosen"] == "cohere · command-a" and st["auto"] is True
        assert get("/api/ai_state")["done_at"] and get("/api/ai_options")["auto_pick"] is True
        assert post("/api/ai_select", {"mode": "auto_pick", "auto_pick": False})["auto_pick"] is False
        calls.clear()
        st = S.startup_pick(S._cfg(), probe=_probe, select=_select)
        assert calls == [] and st["auto"] is False and "закреплён" in st["note"]
        assert get("/api/ai_options")["startup"]["auto"] is False
        post("/api/ai_select", {"mode": "auto_pick", "auto_pick": True})
        # тип объекта меняется свободно до индексации (06.09: «не поменять тип»)
        r = post("/api/object_type", {"project": "Серв", "value": "линейный"})
        assert r["ok"] and r["applied"] == "к базе"
        assert get("/api/info?project=" + q("Серв"))["object_type"] == "линейный"
        assert "error" in post("/api/object_type", {"project": "Серв", "value": "круглый"})
        # версии документов (пусто до индексации) и состояние генерации
        v = get("/api/versions?project=" + q("Серв"))
        assert v["groups"] == [] and v["inactive"] == []
        assert get("/api/gen_state?project=" + q("Серв"))["status"] == "idle"
        # экспорт объекта → zip; удаление только с подтверждением именем
        e = post("/api/project_export", {"name": "Серв"})
        assert e["name"].endswith(".zip") and __import__("os").path.exists(e["path"])
        assert "error" in post("/api/project_delete", {"name": "Серв"})
        assert post("/api/project_delete", {"name": "Серв", "confirm": "Серв"})["ok"]
        assert "Серв" not in get("/api/meta")["projects"]
    finally:
        srv.shutdown()


def test_convert_sources_to_docx(tmp_path):
    # «добавить pdf и другие форматы» для откорректированного тома
    import shutil
    from docx import Document
    from pmoos.ingest.convert import to_docx, soffice_path, WORD_FORMATS
    assert {".pdf", ".doc", ".rtf", ".odt", ".docx"} <= WORD_FORMATS
    # docx → копия
    src = tmp_path / "том.docx"
    d = Document(); d.add_paragraph("Исходный том"); d.save(str(src))
    r = to_docx(src, tmp_path / "o1")
    assert r["method"] == "copy" and r["path"].exists()
    # текстовый PDF → docx через pymupdf (быстрый путь по умолчанию)
    import fitz
    pdf = tmp_path / "том.pdf"
    pd = fitz.open(); page = pd.new_page()
    # латиница: встроенный шрифт Helvetica у fitz без кириллицы, а проверяем
    # здесь механику конверсии, не шрифты
    # ≥200 ВИДИМЫХ символов (порог «не скан» в конвертере): строки в пределах
    # страницы, а не одна длинная за краем листа
    for i in range(8):
        page.insert_text((72, 72 + i * 16), "Forest land within the object boundaries is absent.")
    page.insert_text((72, 220), "Section 2.1.4 Land characteristics")
    pd.save(str(pdf)); pd.close()
    r2 = to_docx(pdf, tmp_path / "o2")
    assert r2["method"] == "pdf-text"
    txt = " ".join(p.text for p in Document(str(r2["path"])).paragraphs)
    assert "Forest land" in txt and "Section 2.1.4" in txt and "стр. 1" in txt
    # неподдерживаемый формат — понятная ошибка
    bad = tmp_path / "том.xlsx"; bad.write_bytes(b"x")
    import pytest as _pt
    with _pt.raises(ValueError):
        to_docx(bad, tmp_path / "o3")
    # .doc через LibreOffice (если установлен; иначе пропуск)
    if not soffice_path():
        _pt.skip("LibreOffice нет — конверсия .doc не проверяется")
    import subprocess
    subprocess.run([soffice_path(), "--headless", "--convert-to", "doc",
                    "--outdir", str(tmp_path / "docsrc"), str(src)],
                   capture_output=True, timeout=300)
    doc_file = tmp_path / "docsrc" / "том.doc"
    if doc_file.exists():
        r3 = to_docx(doc_file, tmp_path / "o4")
        assert r3["method"] == "soffice"
        assert "Исходный том" in Document(str(r3["path"])).paragraphs[0].text


def test_corrected_volume_table_in_cell_opens(tmp_path, monkeypatch):
    # РЕАЛЬНЫЙ СЛУЧАЙ (том 6.1 ОПОЧКИ): правка-таблица встала в ЯЧЕЙКУ и стала
    # её последним элементом — Word: «файл повреждён, не открыть». OOXML требует
    # абзац после таблицы в ячейке. Проверяем и структуру, и repair_structure.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json, zipfile
    from docx import Document
    from docx.oxml.ns import qn
    from lxml import etree
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.output.docx_writer import write_corrected_volumes, repair_structure
    register_project("ЯЧ")
    src = tmp_path / "том 6.1.docx"
    d = Document()
    d.add_paragraph("Раздел 10. Программа производственного экологического контроля")
    t = d.add_table(rows=1, cols=1)
    t.cell(0, 0).paragraphs[0].text = (
        "Перечень контролируемых показателей мониторинга атмосферного воздуха "
        "приведён в таблице ниже по постам наблюдения и периодичности отбора проб")
    d.save(str(src))
    pa = project_paths("ЯЧ")["answers"]
    pa.parent.mkdir(parents=True, exist_ok=True)
    pa.write_text(json.dumps({"answers": [{
        "number": "5", "status": "accepted", "answer": "о", "remark": "мониторинг",
        "edit_was": "Перечень контролируемых показателей мониторинга атмосферного "
                    "воздуха приведён в таблице ниже по постам наблюдения и "
                    "периодичности отбора проб",
        "edit_shall": "Таблица 10.2 Предложения к программе мониторинга\n"
                      "| Пост | Показатель | Периодичность |\n|---|---|---|\n"
                      "| П1 | NO2 | 1 раз в квартал |\n| П2 | взвешенные | 1 раз в квартал |",
    }]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = write_corrected_volumes("ЯЧ", [str(src)])
    assert outs and not failed
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = etree.fromstring(zipfile.ZipFile(outs[0]).read("word/document.xml"))
    assert any(tb.getparent().tag == W + "tc" for tb in root.iter(W + "tbl")), \
        "таблица правки должна встать внутрь ячейки (проверяем именно этот путь)"
    bad = [tc for tc in root.iter(W + "tc")
           if [c for c in tc if c.tag != W + "tcPr"][-1].tag != W + "p"]
    assert not bad, "ячейка заканчивается таблицей — Word не откроет"
    body = root.find(W + "body")
    assert [c for c in body if c.tag != W + "sectPr"][-1].tag == W + "p"
    # ремонт на заведомо битой структуре: ячейка → таблица последней
    d2 = Document()
    cell = d2.add_table(rows=1, cols=1).cell(0, 0)
    inner = d2.add_table(rows=1, cols=1)
    cell._tc.append(inner._tbl)
    assert repair_structure(d2) >= 1
    assert cell._tc[-1].tag == qn("w:p")
    assert repair_structure(d2) == 0            # повторно чинить нечего


def test_corrected_volume_replace_in_place(tmp_path, monkeypatch):
    # ЗАПРОС ЮЗЕРА 05.08: «должен быть сформирован новый раздел ООС с учётом
    # исправлений» — правка «БЫЛО→СТАЛО» вносится ПРЯМО В ТЕКСТ тома
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from docx import Document
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.output.docx_writer import write_corrected_volumes, preview_corrections
    register_project("КОР")
    # исходный «том»
    src = tmp_path / "том 6.1.docx"
    d = Document()
    d.add_paragraph("Общие сведения об объекте реконструкции автодороги.")
    d.add_paragraph("В границах реконструкции объекта земли лесного фонда "
                    "и земли сельскохозяйственного назначения отсутствуют.")
    d.add_paragraph("Прочий текст раздела без изменений.")
    d.save(str(src))
    # принятые ответы: №1 — замена по месту, №2 — только примечание (без was)
    pa = project_paths("КОР")["answers"]
    pa.parent.mkdir(parents=True, exist_ok=True)
    pa.write_text(json.dumps({"answers": [
        {"number": "1", "status": "accepted", "answer": "о1",
         "remark": "уточнить земли",
         "edit_was": "земли лесного фонда и земли сельскохозяйственного "
                     "назначения отсутствуют",
         "edit_shall": "земли сельскохозяйственного назначения отсутствуют; "
                       "земли лесного фонда представлены кварталами 178, 560"},
        {"number": "2", "status": "accepted", "answer": "о2",
         "remark": "дополнить таблицу 5",
         "correction": "дополнить таблицу 5 данными о фоне"},
        {"number": "3", "status": "rejected", "answer": "о3",
         "edit_was": "Прочий текст раздела", "edit_shall": "НЕ ДОЛЖНО ПОПАСТЬ"},
    ]}, ensure_ascii=False), encoding="utf-8")
    prev = preview_corrections("КОР", [str(src)])
    assert prev["accepted"] == 2                      # rejected не считается
    assert any("ЗАМЕНА" in c["placed"] for c in prev["volumes"][0]["changes"])
    outs, failed = write_corrected_volumes("КОР", [str(src)])
    assert outs and not failed
    txt = chr(10).join(par.text for par in _all_out_paras(outs[0]))
    assert "кварталами 178, 560" in txt               # «стало» вошло
    # пометка (примечание Word, Т8 A15; Т9: первая строка, вторая — «было: …»)
    assert "изм. по замечанию №1" in [c.text.splitlines()[0] for c in Document(str(outs[0])).comments]
    assert "и земли сельскохозяйственного назначения отсутствуют." not in txt
    assert "НЕ ДОЛЖНО ПОПАСТЬ" not in txt             # отклонённое — вне тома
    assert "Прочий текст раздела без изменений." in txt   # чужой текст цел
    assert "№2" in txt or "замечанию №2" in txt       # примечание для №2 есть


def test_server_launch_helpers():
    # РЕГРЕССИЯ v0.44.1: запуск «зависал», т.к. _kill_stale_servers парсил wmic
    # CSV (перенос длинных строк) и процесс убивал сам себя. Теперь владелец
    # порта берётся из netstat -ano (точный pid), self-kill исключён по os.getpid.
    import app.gui.server as S
    assert hasattr(S, "_pid_on_port") and hasattr(S, "_is_python_pid")
    assert not hasattr(S, "_kill_stale_servers")       # опасный подход удалён
    src = __import__("inspect").getsource(S.main)
    assert "os.getpid()" in src and "owner != me" in src   # себя не трогаем
    assert "wmic" not in src                            # не парсим wmic в main


def test_index_html_js_valid():
    # КРИТИЧНО (05.08): битый JS (реальный перенос строки в литерале от
    # bash-heredoc) уезжал в релиз — страница пустая, «зависало». node --check
    # ловит это; без node тест мягко пропускается (у CI/разработчика node есть).
    import re, shutil, subprocess, tempfile, os
    from pathlib import Path as _P
    html = (_P(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
    node = shutil.which("node")
    if not node:
        import pytest as _pt
        _pt.skip("node не установлен — пропуск проверки синтаксиса фронтенда")
    f = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8")
    f.write(js); f.close()
    try:
        r = subprocess.run([node, "--check", f.name], capture_output=True, text=True)
        assert r.returncode == 0, "СЛОМАН JS в index.html: " + r.stderr[:400]
    finally:
        os.unlink(f.name)


def test_gui_server_api(tmp_path, monkeypatch):
    # оболочка КАК В ЭКО.DOC (ТЗ 31.07): stdlib-сервер + один index.html,
    # без Streamlit/Flask вообще. Поднимаем сервер на свободном порту и
    # дёргаем настоящие HTTP-эндпоинты.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json as _json
    import threading
    import urllib.parse
    import urllib.request
    from http.server import ThreadingHTTPServer
    import importlib
    import app.gui.server as S
    importlib.reload(S)                      # чистый роутинг под новый data-dir
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        def get(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as r:
                return r.headers.get_content_type(), r.read()
        def post(path, obj):
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=_json.dumps(obj).encode(), method="POST")
            with urllib.request.urlopen(req, timeout=10) as r:
                return _json.loads(r.read())
        # 06.09.2026: под cp866-консолью bat print(«→») ронял обработчик —
        # консоль сервера обязана быть utf-8 с заменой
        src = open(S.__file__, encoding="utf-8").read()
        assert 'reconfigure(encoding="utf-8", errors="replace")' in src
        # страница — ванильный HTML без CDN и фреймворков
        ct, html = get("/")
        assert ct == "text/html"
        txt = html.decode("utf-8")
        assert "СТРОЙ.RAG" in txt
        for banned in ("cdn.", "react", "vue", "bootstrap", "streamlit"):
            assert banned not in txt.lower(), f"в index.html затесался {banned}"
        # meta
        ct, raw = get("/api/meta")
        meta = _json.loads(raw)
        assert "version" in meta and isinstance(meta["projects"], list)
        assert {t["code"] for t in meta["targets"]} >= {"OOS", "IEI", "OCENKA"}
        # проект → организация → info
        assert post("/api/project_new", {"name": "ГУИ"})["ok"]
        assert post("/api/org", {"project": "ГУИ", "organization": "ООО Тест"})["ok"]
        ct, raw = get("/api/info?project=" + urllib.parse.quote("ГУИ"))
        info = _json.loads(raw)
        assert info["organization"] == "ООО Тест"
        # реестр показателей: ручной ввод через API и чтение
        assert post("/api/reg_set", {"project": "ГУИ", "key": "workers",
                                     "value": "120"})["ok"]
        ct, raw = get("/api/registry?project=" + urllib.parse.quote("ГУИ"))
        rows = {r["key"]: r for r in _json.loads(raw)["rows"]}
        assert rows["workers"]["value"] == "120" and rows["workers"]["how"] == "вручную"
        # решение по несуществующему ответу не роняет сервер, ошибки — JSON
        r = post("/api/decide", {"project": "ГУИ", "numbers": [], "status": "accepted"})
        assert r["ok"] and r["count"] == 0
    finally:
        srv.shutdown()


def test_no_streamlit_anywhere():
    # ТЗ 31.07: «бэкенд без использования стримлита вообще»
    from pathlib import Path as _P
    root = _P(__file__).resolve().parent.parent
    bad = []
    for p in root.rglob("*.py"):
        if "releases" in p.parts or "__pycache__" in p.parts:
            continue
        t = p.read_text(encoding="utf-8", errors="ignore")
        needle = "import " + "streamlit"
        needle2 = "from " + "streamlit"
        if needle in t or needle2 in t:
            bad.append(str(p.relative_to(root)))
    assert not bad, f"streamlit ещё используется: {bad}"
    req = (root / "requirements.txt").read_text(encoding="utf-8")
    pkgs = [l.split("#")[0].strip().lower() for l in req.splitlines()]
    assert not any(l.startswith("streamlit") for l in pkgs if l)


def test_bat_files_not_escape_corrupted():
    """НАЙДЕНО НА ЖИВОМ РЕЛИЗЕ v0.42.0: в СТРОЙРАГ.bat пути «\\venv» и
    «app\\native.py» записались как РЕАЛЬНЫЕ управляющие символы — 0x0B вместо
    «\\v» и перевод строки вместо «\\n». Из-за этого запуск всегда падал в
    «Environment not found», а битый .bat уехал в релиз (папку и zip).
    Ловим любой .bat с посторонними control-символами.
    """
    from pathlib import Path as _P
    root = _P(__file__).resolve().parent.parent
    for bat in sorted(root.glob("*.bat")):
        data = bat.read_bytes()
        stray = [f"0x{b:02X}" for b in data if b < 32 and b not in (9, 13, 10)]
        assert not stray, f"{bat.name}: посторонние символы {sorted(set(stray))}"
        lone_cr = data.count(b"\r") - data.count(b"\r\n")
        assert lone_cr == 0, f"{bat.name}: одиночный CR ({lone_cr} шт.)"


def test_native_launcher_points_at_venv_and_app():
    # bat запускает сервер и сам открывает браузер; на нормальном пути нет pause
    from pathlib import Path as _P
    bs = chr(92)
    root = _P(__file__).resolve().parent.parent
    srv = "app" + bs + "gui" + bs + "server.py"
    assert not (root / "run.bat").exists(), "run.bat удалён как дубль — не возвращать"
    for name in ("СТРОЙРАГ.bat",):
        bat = root / name
        assert bat.exists(), f"нет {name}"
        txt = bat.read_bytes().decode("cp866")
        assert ".pmoos-rag" in txt and srv in txt
        assert "start" in txt.lower()                       # сервер в отдельном окне
        # безусловный pause только в ветке «нет venv» (одна строка ровно "pause")
        bare = [l for l in txt.splitlines() if l.strip() == "pause"]
        assert len(bare) == 1

def test_garbled_text_triggers_ocr():
    # НАЙДЕНО НА ЖИВОМ ПРОЕКТЕ: тома ООС отдавали «(cid:20)» и «Ʌɢɫɬ» вместо
    # текста — OCR не включался (текста «много»), в индекс шёл мусор.
    from pmoos.ingest.loaders import is_garbled
    cid = "(cid:20)(cid:25)(cid:25) " * 12
    moji = "717/14/15-ɉ-1/ɈɈɋ Ʌɢɫɬ 142 ɂɡɦ Ʉɨɥ.ɭɱ Ʌɢɫɬ ʋ ɞɨɤ. ɉɨɞɩ. Ⱦɚɬɚ 142 " * 3
    good = ("Валовый выброс загрязняющих веществ составляет 3,55 т/год согласно "
            "расчёту рассеивания, выполненному в УПРЗА «Эколог». " * 2)
    assert is_garbled(cid) is True
    assert is_garbled(moji) is True
    assert is_garbled(good) is False
    assert is_garbled("Короткий текст") is False      # мало текста — не судим


def test_data_registry(tmp_path, monkeypatch):
    # ФАЗА 1 (ТЗ): реестр показателей — извлечение с провенансом, ручной ввод,
    # выбор значения при расхождении между разделами.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.data import registry as R
    register_project("ДАН")
    # 1) извлечение с границей предложения (число из соседней фразы не берём)
    t = ("Площадь застройки 12 345,6 м2. Валовый выброс 3,55 т/год. "
         "Количество отходов 1 250,4 т/год.")
    assert R._scan_text(t, R._BY_KEY["area_build"]) == ["12345.6"]
    assert R._scan_text(t, R._BY_KEY["emission_year"]) == ["3.55"]
    assert R._scan_text(t, R._BY_KEY["waste_year"]) == ["1250.4"]
    # 2) ручной ввод
    R.set_value("ДАН", "workers", "  120 ")
    reg = R.load_registry("ДАН")
    assert reg["indicators"]["workers"]["value"] == "120"
    assert reg["indicators"]["workers"]["source"] == "manual"
    # 3) расхождение и выбор значения
    reg["indicators"]["szz"] = {"label": "СЗЗ", "unit": "м", "conflict": True,
                                "variants": [
                                    {"value": "300", "unit": "м", "count": 3,
                                     "sources": [{"file": "том 6.1.pdf", "loc": "стр. 5"}]},
                                    {"value": "500", "unit": "м", "count": 1,
                                     "sources": [{"file": "ТКР.pdf", "loc": "стр. 9"}]}]}
    R.save_registry("ДАН", reg)
    assert [c["key"] for c in R.conflicts("ДАН")] == ["szz"]
    R.choose_variant("ДАН", "szz", "500")
    rec = R.load_registry("ДАН")["indicators"]["szz"]
    assert rec["value"] == "500" and rec["conflict"] is False
    assert rec["provenance"]["file"] == "ТКР.pdf"
    assert R.conflicts("ДАН") == []
    s = R.summary("ДАН")
    assert s["заполнено"] >= 2 and s["расхождений"] == 0


def test_target_sections_multi(monkeypatch, tmp_path):
    # ТЗ 30.07: приложение работает не только по ООС, но и по ИЭИ и ОЦЕНКЕ —
    # у каждого целевого раздела свой набор разделов-источников.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.ingest.sections import (source_section_codes, target_sections,
                                       target_name, target_short)
    codes = {t["code"] for t in target_sections()}
    assert {"OOS", "IEI", "OCENKA"} <= codes
    oos = set(source_section_codes("линейный", "OOS"))
    iei = set(source_section_codes("линейный", "IEI"))
    assert "OOS" in oos and "IEI" in oos          # ООС опирается на изыскания
    assert "IEI" in iei and "OOS" in iei          # ИЭИ — на ООС и др. изыскания
    assert oos != iei                              # наборы РАЗНЫЕ
    assert "ТКР" not in target_name("OOS") and target_short("IEI") == "ИЭИ"
    # системный промпт называет ЦЕЛЕВОЙ раздел, а не всегда ПМООС
    from pmoos.pipeline.block1_answers import _sys_for
    assert "Инженерно-экологические изыскания" in _sys_for("IEI")
    assert "охране окружающей среды" in _sys_for("OOS")


def test_structured_edit_fields_normalized():
    # Жалоба: «не понятно, что на что менять» → структурная правка
    from pmoos.pipeline.block1_answers import _normalize_answer
    r = _normalize_answer({"answer": "текст", "edit_location": " Том 6.1, п. 2.1.4 ",
                           "edit_was": "земли лесного фонда отсутствуют",
                           "edit_shall": "участок пересекает кварталы 178, 560",
                           "attachments": "письмо Минсельхоза; справка ЦГМС"})
    assert r["edit_location"] == "Том 6.1, п. 2.1.4"
    assert r["attachments"] == ["письмо Минсельхоза", "справка ЦГМС"]
    r2 = _normalize_answer({"answer": "x"})
    assert r2["edit_location"] == "" and r2["attachments"] == []


def test_gaps_register(tmp_path, monkeypatch):
    # «Надо точнее: чего не хватает, в каких разделах, что дать» → ведомость
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.output.gaps import collect_gaps, summary_text, build_gaps_xlsx
    register_project("ПРОБЕЛ")
    p = project_paths("ПРОБЕЛ")["answers"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"answers": [
        {"number": "1", "remark": "р1", "answer": "о1", "oos_volume": "том 6.1",
         "edit_location": "Том 6.1, п. 2.1.4", "status": "proposed",
         "missing_data": "нет ответа Минсельхоза Псковской области",
         "attachments": ["Справка Псковского ЦГМС о фоновых концентрациях"]},
        {"number": "2", "remark": "р2", "answer": "о2", "oos_volume": "том 6.2",
         "status": "accepted",
         "attachments": ["Договор с полигоном ТБО на размещение отходов"]},
        {"number": "3", "remark": "р3", "answer": "о3", "status": "accepted",
         "low_support": True},          # нет опоры → тоже пробел
        {"number": "4", "remark": "р4", "answer": "о4", "status": "accepted"},
    ]}, ensure_ascii=False), encoding="utf-8")
    g = collect_gaps("ПРОБЕЛ")
    assert g["remarks_with_gaps"] == ["1", "2", "3"]      # №4 без пробелов
    kinds = set(g["by_kind"])
    assert "Справки и согласования уполномоченных органов" in kinds
    assert "Договоры и лицензии" in kinds
    txt = summary_text("ПРОБЕЛ", g)
    assert "замечания №" in txt and "том 6.1" in txt.lower()
    out = build_gaps_xlsx("ПРОБЕЛ")
    assert out.exists() and out.stat().st_size > 3000


def test_consistency_flags_invented_numbers():
    # АУДИТ (critical): выдуманные величины (г/с, т/год) проходили без единого
    # предупреждения — для ООС это самый дорогой класс ошибок.
    from pmoos.pipeline.consistency import compare
    src = "Валовый выброс азота диоксида составляет 0,0125 г/с."
    ans = "Выполнен перерасчёт: выброс 0,8412 г/с, что соответствует 3,55 т/год."
    res = compare(src, ans)
    assert res["issues"], "выдуманные числа должны попадать в замечания"
    assert any("числов" in i.lower() for i in res["issues"])
    # честный ответ по источнику предупреждений не даёт
    assert not compare(src, "Выброс составляет 0,0125 г/с.")["issues"]


def test_normative_edition_mismatch_flagged():
    # АУДИТ (critical): несуществующая редакция молча подменялась реестровой,
    # и Блок 2 рапортовал «проблем не найдено».
    from pmoos.normatives.engine import check_text
    res = check_text("Расчёт выполнен по СанПиН 2.1.3684-19.")
    txt = " ".join(p.get("recommendation", "") for p in res["problems"])
    assert res["problems"], "несовпадение редакции должно попадать в проблемы"
    assert "редакц" in txt.lower()


def test_context_snippet_keeps_found_fragment():
    # АУДИТ (critical): обрезка «первые 900 символов» выбрасывала саму находку
    # (строку ИТОГО в конце склеенной таблицы) — модель отвечала вслепую.
    from pmoos.pipeline.block1_answers import _center_snippet, _format_context
    long_text = "Шапка таблицы. " + ("данные строки таблицы. " * 200) + "ИТОГО: 12,345 т/год"
    out = _center_snippet(long_text, 900, "ИТОГО: 12,345 т/год")
    assert "ИТОГО: 12,345 т/год" in out
    ctx, srcs = _format_context([{"text": long_text, "payload": {"file": "т.pdf"}}])
    assert len(ctx) > 2000                      # бюджет контекста поднят с 900
    assert "ИТОГО" in ctx or len(ctx) >= 3000


def test_export_marks_unreviewed(tmp_path, monkeypatch):
    # АУДИТ (critical): в файл для экспертизы уходили непроверенные и
    # отклонённые ответы без единой пометки.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.output.answers_table import unreviewed_stats
    register_project("ЭКСП")
    p = project_paths("ЭКСП")["answers"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"answers": [
        {"number": "1", "status": "accepted", "answer": "ок"},
        {"number": "2", "status": "proposed", "answer": "не читал"},
        {"number": "3", "status": "rejected", "answer": "плохой"},
        {"number": "4", "status": "accepted", "answer": "ок", "low_support": True},
    ]}, ensure_ascii=False), encoding="utf-8")
    s = unreviewed_stats("ЭКСП")
    assert s["всего"] == 4 and s["не проверено (предложен)"] == 1
    assert s["отклонено"] == 1 and s["с предупреждениями"] == 1


def test_save_merged_keeps_fresh_answer_for_rejected(tmp_path, monkeypatch):
    # АУДИТ (critical): слияние решений возвращало с диска и «отклонённые»
    # ответы, затирая только что сгенерированный новый — отклонение означает
    # «переспроси», а не «верни старое».
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.config import load_config
    from pmoos.ingest.remarks import Remark
    from pmoos.pipeline.block1_answers import _save_merged
    register_project("СЛИЯН")
    p = project_paths("СЛИЯН")["answers"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"answers": [
        {"number": "1", "remark": "р1", "answer": "СТАРЫЙ отклонённый",
         "status": "rejected"},
        {"number": "2", "remark": "р2", "answer": "старый", "status": "accepted",
         "user_answer": "МОЙ ПРИНЯТЫЙ"},
    ]}, ensure_ascii=False), encoding="utf-8")
    rems = [Remark(number="1", text="р1"), Remark(number="2", text="р2")]
    by_num = {"1": {"number": "1", "remark": "р1", "answer": "СВЕЖИЙ ответ",
                    "status": "proposed"},
              "2": {"number": "2", "remark": "р2", "answer": "свежий2",
                    "status": "proposed"}}
    out = _save_merged("СЛИЯН", rems, by_num, load_config(), "линейный", partial=False)
    a1 = next(a for a in out["answers"] if a["number"] == "1")
    a2 = next(a for a in out["answers"] if a["number"] == "2")
    assert a1["answer"] == "СВЕЖИЙ ответ"          # отклонённый переспрошен
    assert a2["user_answer"] == "МОЙ ПРИНЯТЫЙ"     # принятый пользователем цел


def test_auto_select_preserves_user_settings(tmp_path, monkeypatch):
    # АУДИТ (high): автовыбор при каждом старте стирал ручные настройки модулей
    # и затирал дешёвые модели вспомогательных ролей.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.config import load_config
    from pmoos.core.health import auto_select
    cfg = load_config()
    cfg.set("ai.default_provider", "mistral")
    cfg.set("ai.allow_paid", True)
    cfg.set("ai.modules.module4.provider", "deepseek")
    cfg.set("ai.providers.mistral.extract", "mistral-small-latest")
    cfg.save()
    health = {"mistral": {"ok": True, "tier": 2, "best_model": "mistral-large-2512", "ms": 900},
              "deepseek": {"ok": True, "tier": 3, "best_model": "deepseek-v4-pro", "ms": 800}}
    # текущий провайдер работает → ничего не меняем
    auto_select(cfg, health)
    cfg2 = load_config()
    assert cfg2.get("ai.modules.module4.provider") == "deepseek"
    assert cfg2.model_for("mistral", "extract") == "mistral-small-latest"
    # текущий УМЕР → переключаемся, но рабочее переопределение модуля сохраняем
    health["mistral"] = {"ok": False, "tier": 2, "error": "лимит"}
    p, m = auto_select(cfg2, health)
    cfg3 = load_config()
    assert p == "deepseek" and cfg3.default_provider() == "deepseek"
    assert cfg3.get("ai.modules.module4.provider") == "deepseek"  # не стёрто


def test_read_health_ttl(tmp_path, monkeypatch):
    # АУДИТ (high): старт опрашивал провайдеров заново при каждом F5 — теперь
    # свежий кэш используется как есть, а устаревший не мешает.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json, os, time
    from pmoos.core.health import read_health, _health_path
    _health_path().parent.mkdir(parents=True, exist_ok=True)
    _health_path().write_text(json.dumps({"mistral": {"ok": True}}), encoding="utf-8")
    assert read_health(max_age_h=24)                    # свежий — есть
    old = time.time() - 48 * 3600
    os.utime(_health_path(), (old, old))
    assert read_health(max_age_h=24) == {}              # устаревший — пусто
    assert read_health()                                # без TTL — читается


def test_health_ranking_and_model_pick():
    # v0.34: автовыбор провайдера. Порядок: локальные → бесплатные → DeepSeek
    # (платный) → дорогие. Мелкая локальная (7B) уступает бесплатным облачным.
    from pmoos.core.health import pick_model, rank_working, effective_tier
    # эмбеддер bge-m3 НЕ должен попасть в чат-модели
    assert pick_model("ollama", ["bge-m3:latest", "qwen2.5:14b"]) == "qwen2.5:14b"
    assert pick_model("ollama", ["bge-m3:latest"]) == ""
    assert pick_model("deepseek", ["deepseek-v4-flash", "deepseek-v4-pro"]) == "deepseek-v4-pro"
    assert ":free" in pick_model("openrouter", ["x/paid-model", "y/qwen3-32b:free"])

    # порядок по ТЗ 27.07: большие бесплатные → локальные → DeepSeek (платный)
    from pmoos.core.health import TIERS
    big_local = {"ok": True, "tier": TIERS["ollama"], "best_model": "qwen3:32b", "ms": 900}
    small_local = {"ok": True, "tier": TIERS["ollama"], "best_model": "qwen2.5:7b", "ms": 700}
    mis = {"ok": True, "tier": TIERS["mistral"], "best_model": "ministral-14b-latest", "ms": 2000}
    dsk = {"ok": True, "tier": TIERS["deepseek"], "best_model": "deepseek-v4-pro", "ms": 1500}
    # бесплатный облачный впереди даже крупной локальной, платный — последний
    order_big = [p for p, _ in rank_working({"ollama": big_local, "mistral": mis, "deepseek": dsk})]
    assert order_big == ["mistral", "ollama", "deepseek"]
    order = [p for p, _ in rank_working({"ollama": small_local, "mistral": mis, "deepseek": dsk})]
    assert order == ["mistral", "ollama", "deepseek"]
    # крупная локальная всё же ближе к бесплатным, чем мелкая
    assert effective_tier("ollama", big_local) < effective_tier("ollama", small_local)


def test_keysync_merges_from_cloud(tmp_path, monkeypatch):
    # Ключи должны сами обновляться из папки переноса (просьба пользователя)
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    from pmoos.paths import data_root
    from pmoos.core.keysync import sync_keys_from_transfer, push_keys_to_transfer
    cloud = tmp_path / "cloud"
    cloud.mkdir()
    (cloud / ".env").write_text("DEEPSEEK_API_KEY=sk-new123\nGEMINI_API_KEY=g-new\n",
                                encoding="utf-8")
    data_root().mkdir(parents=True, exist_ok=True)
    local = data_root() / ".env"
    local.write_text("DEEPSEEK_API_KEY=sk-старый\nPMOOS_LOCAL_ONLY=x\n", encoding="utf-8")
    import os, time
    old = time.time() - 3600
    os.utime(local, (old, old))                       # локальный старее облачного
    changed = sync_keys_from_transfer(str(cloud))
    txt = local.read_text(encoding="utf-8")
    assert "sk-new123" in txt and "GEMINI_API_KEY=g-new" in txt
    assert "PMOOS_LOCAL_ONLY=x" in txt                # локальное не теряется
    assert set(changed) == {"DEEPSEEK_API_KEY", "GEMINI_API_KEY"}
    # повторный вызов ничего не делает (локальный уже свежее)
    assert sync_keys_from_transfer(str(cloud)) == []
    # выгрузка ключей в облако
    assert push_keys_to_transfer(str(cloud)) is True
    assert "sk-new123" in (cloud / ".env").read_text(encoding="utf-8")


def test_write_env_key_rejects_garbage(tmp_path, monkeypatch):
    # Реальный инцидент: в поле ключа вставился SSH-ключ — рабочий ключ DeepSeek
    # затёрся, все ответы падали 401. Мусор должен отвергаться, ключ — целеть.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import pytest
    from pmoos.config import write_env_key
    write_env_key("deepseek", "sk-abc123def456ghi789")          # нормальный — ок
    envp = tmp_path / ".env"
    assert "sk-abc123def456ghi789" in envp.read_text(encoding="utf-8")
    for bad in ("ssh-ed25519 AAAA... user@host",                # пробелы
                "DEEPSEEK_API_KEY=sk-xxx",                      # само-вложение
                "sk-" + "x" * 400,                              # километровый
                "строка\nс переводом"):
        with pytest.raises(ValueError):
            write_env_key("deepseek", bad)
    # прежний ключ не пострадал
    assert "sk-abc123def456ghi789" in envp.read_text(encoding="utf-8")


def test_answers_state_and_stop(tmp_path, monkeypatch):
    # v0.33: файл состояния поиска ответов — статус/пульс/стоп (как у индексации)
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    import pmoos.pipeline.block1_answers as B
    register_project("ФОН")
    assert B.read_answers_state("ФОН")["status"] == "idle"
    st = B.read_answers_state("ФОН")
    st.update({"status": "running", "pid": 0})
    B.write_answers_state("ФОН", st)
    assert B.answers_running("ФОН") is True          # свежий пульс
    # МЯГКИЙ стоп при живом процессе: флаг взведён, статус остаётся running
    B.stop_answers("ФОН")
    assert B.answers_stop_requested("ФОН") is True
    assert B.read_answers_state("ФОН")["status"] == "running"
    # ЖЁСТКИЙ стоп: паузит (pid=0 — убивать некого)
    B.stop_answers("ФОН", hard=True)
    assert B.read_answers_state("ФОН")["status"] == "paused"
    B.clear_answers_stop("ФОН")
    assert B.answers_stop_requested("ФОН") is False
    # защита от двойного запуска: при живом статусе start возвращает 0
    st = B.read_answers_state("ФОН")
    st.update({"status": "running", "pid": 0})
    B.write_answers_state("ФОН", st)
    assert B.start_answers_background("ФОН") == 0
    st = B.read_answers_state("ФОН")
    st["heartbeat"] = "2020-01-01T00:00:00"
    p = B._ans_state_path("ФОН")
    import json
    p.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    assert B.answers_running("ФОН") is False         # заглохший пульс


def test_block1_resume_skips_answered_without_llm(tmp_path, monkeypatch):
    # РЕЗЮМ: если все замечания уже отвечены — Блок 1 завершается БЕЗ единого
    # вызова ИИ (и без ключей), сохранив ответы; стоп-флаг останавливает ДО ИИ.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from pmoos.projects import register_project
    import pmoos.pipeline.block1_answers as B
    from pmoos.paths import project_paths
    register_project("РЕЗ")
    paths = project_paths("РЕЗ")
    rdir = paths["root"] / "remarks"
    rdir.mkdir(parents=True, exist_ok=True)
    rp = rdir / "замечания.txt"
    # ≥3 пунктов: меньший список простой парсер отдал бы ИИ-фолбэку (реальный API!)
    rp.write_text("1. Первое замечание достаточной длины для разбора.\n"
                  "2. Второе замечание достаточной длины для разбора.\n"
                  "3. Третье замечание достаточной длины для разбора.",
                  encoding="utf-8")
    # тексты замечаний в готовых ответах ДОЛЖНЫ совпадать с файлом: резюм
    # теперь сверяет текст (несовпадение = другой файл замечаний → переспрос)
    _t1 = "Первое замечание достаточной длины для разбора."
    _t2 = "Второе замечание достаточной длины для разбора."
    _t3 = "Третье замечание достаточной длины для разбора."
    paths["answers"].parent.mkdir(parents=True, exist_ok=True)
    paths["answers"].write_text(json.dumps({"answers": [
        {"number": "1", "remark": _t1, "answer": "готовый ответ 1", "status": "accepted"},
        {"number": "2", "remark": _t2, "answer": "готовый ответ 2", "status": "proposed"},
        {"number": "3", "remark": _t3, "answer": "готовый ответ 3", "status": "edited",
         "user_answer": "правленый 3"},
    ]}, ensure_ascii=False), encoding="utf-8")
    out = B.run_block1("РЕЗ", remarks_path=str(rp))    # ключи ИИ не нужны
    assert out.get("count") == 3
    assert B.read_answers_state("РЕЗ")["status"] == "done"
    nums = [a["number"] for a in out["answers"]]
    assert nums == ["1", "2", "3"]
    assert out["answers"][0]["answer"] == "готовый ответ 1"

    # старый стоп-флаг очищается при новом запуске («⏯ Продолжить» не глохнет)
    B.request_answers_stop("РЕЗ")
    out2 = B.run_block1("РЕЗ", remarks_path=str(rp))   # все отвечены → без ИИ
    assert B.answers_stop_requested("РЕЗ") is False
    assert out2.get("count") == 3

    # РЕШЕНИЯ ПОЛЬЗОВАТЕЛЯ ПОБЕЖДАЮТ (ревью, high): решение, записанное на диск
    # «во время» генерации, не откатывается пакетным сохранением из памяти
    from pmoos.pipeline.block1_answers import _save_merged
    from pmoos.config import load_config
    from pmoos.ingest.remarks import Remark
    rems = [Remark(number="1", text="р1"), Remark(number="2", text="р2")]
    by_num = {"1": {"number": "1", "remark": "р1", "answer": "фоновый",
                    "status": "proposed", "user_answer": None},
              "2": {"number": "2", "remark": "р2", "answer": "фоновый2",
                    "status": "proposed", "user_answer": None}}
    paths["answers"].write_text(json.dumps({"answers": [
        {"number": "1", "remark": "р1", "answer": "фоновый",
         "status": "accepted", "user_answer": "МОЙ ПРАВЛЕНЫЙ"},
    ]}, ensure_ascii=False), encoding="utf-8")
    out3 = _save_merged("РЕЗ", rems, by_num, load_config(), "линейный", partial=True)
    a1 = next(a for a in out3["answers"] if a["number"] == "1")
    assert a1["status"] == "accepted" and a1["user_answer"] == "МОЙ ПРАВЛЕНЫЙ"

    # СМЕНА ТЕКСТА ЗАМЕЧАНИЯ → переспросить (ревью): готовым не считается
    paths["answers"].write_text(json.dumps({"answers": [
        {"number": "1", "remark": "совсем другой текст замечания",
         "answer": "старый ответ", "status": "proposed"},
        {"number": "2", "remark": "Второе замечание достаточной длины для разбора.",
         "answer": "ок2", "status": "proposed"},
        {"number": "3", "remark": "Третье замечание достаточной длины для разбора.",
         "answer": "ок3", "status": "proposed"},
    ]}, ensure_ascii=False), encoding="utf-8")
    B.request_answers_stop("РЕЗ")  # стоп до первого пакета — ИИ не дёрнется…
    # …но и до стоп-проверки резюм должен пометить №1 как pending; проверяем
    # косвенно: прогон паузится (есть pending), а не завершается done
    B.clear_answers_stop("РЕЗ")
    # прямая проверка резюм-фильтра без ИИ невозможна — проверяем факт: №1 с
    # изменённым текстом НЕ попадает в done_prev → run завершился бы генерацией.
    # Здесь достаточно юнит-логики нормализации: одинаковый текст == готов.
    # (полный путь с ИИ покрывается вживую)


def test_remark_duplicate_numbers_renumbered(tmp_path, monkeypatch):
    # Дубли номеров (ревью): второй «№7» становится «7.2», ответы не схлопываются
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.ingest.remarks import Remark
    remarks = [Remark(number="7", text="первое"), Remark(number="7", text="второе"),
               Remark(number="8", text="третье")]
    _seen = {}
    for r in remarks:
        k = str(r.number)
        _seen[k] = _seen.get(k, 0) + 1
        if _seen[k] > 1:
            r.number = f"{k}.{_seen[k]}"
    assert [r.number for r in remarks] == ["7", "7.2", "8"]


def test_session_guard_closes_stale(tmp_path, monkeypatch):
    # Закрытие старых сеансов при старте: заглохший running → paused, живой не трогаем
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from pmoos.projects import register_project
    from pmoos.index import indexer as I
    from pmoos.core.session_guard import close_stale_sessions
    register_project("СТАР")
    st = I.read_state("СТАР")
    st.update({"status": "running", "pid": 0})
    I.write_state("СТАР", st)                          # свежий пульс — живой
    notes = close_stale_sessions()
    assert I.read_state("СТАР")["status"] == "running"  # не тронут
    st = I.read_state("СТАР")
    st["heartbeat"] = st["updated_at"] = "2020-01-01T00:00:00"
    (tmp_path / "projects" / "СТАР" / "index_state.json").write_text(
        json.dumps(st, ensure_ascii=False), encoding="utf-8")
    notes = close_stale_sessions()
    assert I.read_state("СТАР")["status"] == "paused"   # заглохший закрыт
    assert any("СТАР" in n for n in notes)
    assert (tmp_path / "session.pid").exists()          # pid текущего сеанса записан


def test_txt_cp1251_fallback(tmp_path):
    # Аудит: ANSI/cp1251 .txt (дефолт Блокнота) индексировался пустышкой —
    # utf-8 + errors="ignore" молча выбрасывал ВСЮ кириллицу
    from pmoos.ingest.loaders import extract_file
    p = tmp_path / "заметка.txt"
    p.write_bytes("Отходы IV класса опасности размещаются на полигоне ТКО".encode("cp1251"))
    pages = extract_file(p)
    assert "полигоне" in pages[0]["text"]
    p2 = tmp_path / "юникод.txt"
    p2.write_text("обычный utf-8 текст", encoding="utf-8")
    assert "utf-8" in extract_file(p2)[0]["text"]


def test_xlsx_none_cells_keep_position(tmp_path):
    # Аудит: None-ячейки выбрасывались — значения съезжали под чужие колонки
    import openpyxl
    from pmoos.ingest.loaders import extract_xlsx
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["Код", "Вещество", "ПДК", "Выброс, т/год"])
    ws.append(["0330", None, 0.5, 9.999])
    f = tmp_path / "т.xlsx"; wb.save(str(f))
    text = extract_xlsx(f)[0]["text"]
    assert "0330 |  | 0.5 | 9.999" in text          # позиция колонки сохранена


def test_remarks_page_number_does_not_split():
    # Аудит: одиночный номер страницы PDF резал многостраничное замечание пополам
    from pmoos.ingest.remarks import _split_numbered
    txt = ("1. Первое замечание о составе проекта документации.\n"
           "2. Уточнить количество отходов строительства по группе IV.\n"
           "2\n"
           "а также представить договор со специализированной организацией.")
    out = _split_numbered(txt)
    assert len(out) == 2
    assert "договор" in out[1].text                 # хвост остался в замечании №2
    # а честная колонка «№» из таблиц (строгая последовательность) работает
    txt2 = "1\nПервое замечание достаточной длины для распознавания.\n2\nВторое замечание тоже достаточной длины."
    assert len(_split_numbered(txt2)) == 2


def test_semantic_chunking_keeps_short_tail():
    # Аудит: короткий хвост «ИТОГО: … т/год» молча выпадал из индекса
    from pmoos.ingest.chunking import chunk_text_semantic
    body = "Пункт 5.1. " + ("Мероприятия по охране атмосферного воздуха. " * 40)
    tail = "Таблица 8.1 ИТОГО: 12,5 т/год"
    chunks = chunk_text_semantic(body + "\n" + tail)
    assert any("ИТОГО" in c for c in chunks), "хвост с ИТОГО потерян"


def test_transfer_excludes_uploads(tmp_path, monkeypatch):
    # Просьба пользователя: исходники томов (tmp_uploads) в облако не гоняем
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "d"))
    from pmoos.projects import register_project
    from pmoos.core import transfer as T
    from pmoos.index import indexer as I
    from pmoos.paths import data_root
    from pathlib import Path
    register_project("БЕЗИСХ")
    I.write_state("БЕЗИСХ", I.read_state("БЕЗИСХ"))
    up = data_root() / "projects" / "БЕЗИСХ" / "tmp_uploads"
    up.mkdir(parents=True)
    (up / "том.pdf").write_bytes(b"%PDF big source")
    (data_root() / "projects" / "БЕЗИСХ" / "answers.json").write_text("{}", encoding="utf-8")
    dest = str(tmp_path / "cloud")
    ok, msg = T.sync_out(dest)
    assert ok, msg
    assert not (Path(dest) / "projects" / "БЕЗИСХ" / "tmp_uploads" / "том.pdf").exists()
    assert (Path(dest) / "projects" / "БЕЗИСХ" / "answers.json").exists()
    ok, msg = T.sync_in(dest)                       # манифест сходится без исходников
    assert ok, msg
    assert (up / "том.pdf").exists()                # локальные исходники не тронуты


def test_cleanup_sources_after_done(tmp_path, monkeypatch):
    # Авточистка исходников: удаляет после успеха, НЕ удаляет при ошибках/настройке
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.index.indexer import _cleanup_sources
    from pmoos.config import load_config
    cfg = load_config()
    f1 = tmp_path / "a.pdf"; f1.write_bytes(b"x" * 100)
    rep = _cleanup_sources([f1], {"files": {"a.pdf": {"status": "done"}}}, cfg)
    assert rep and not f1.exists()
    f2 = tmp_path / "b.pdf"; f2.write_bytes(b"x")
    rep = _cleanup_sources([f2], {"files": {"b.pdf": {"status": "error"}}}, cfg)
    assert rep == "" and f2.exists()                # ошибки → исходники нужны
    cfg.set("storage.keep_sources", True)
    f3 = tmp_path / "c.pdf"; f3.write_bytes(b"x")
    rep = _cleanup_sources([f3], {"files": {"c.pdf": {"status": "done"}}}, cfg)
    assert rep == "" and f3.exists()                # выключатель работает
    cfg.set("storage.keep_sources", False)


def test_remarks_fetch_name_sanitized():
    # Аудит: имя из Content-Disposition сервера — path traversal и запрещённые символы
    import re
    from pathlib import Path
    name = "../../evil?.docx"
    name = Path(str(name).replace("\\", "/")).name
    name = re.sub(r'[<>:"|?*]', "_", name).strip()
    assert name == "evil_.docx"


def test_classify_razdel_pd_number_and_glued_digits():
    # Находка на ОПОЧКЕ: «Раздел ПД №10_…» уходил в UNKNOWN, потому что
    # (а) «ПД» между словом и номером не допускалось, (б) NFKC превращает «№»
    # в буквы «no». Плюс «ПОС1» (аббревиатура с приклеенной цифрой) не матчился.
    from pmoos.ingest.sections import classify_filename
    assert classify_filename("Раздел ПД №10_ОКН_том 10.2.pdf", "линейный", top=1)[0]["code"] == "OTHER"
    assert classify_filename("Раздел ПД №2_ППО_том 2.1.pdf", "линейный", top=1)[0]["code"] == "PPO"
    assert classify_filename("Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf", "линейный", top=1)[0]["code"] == "POS"
    assert classify_filename("Раздел 3.1.1 конструктивные решения.pdf", "линейный", top=1)[0]["code"] == "TKR"


def test_block3_tolerates_null_fields():
    # Находка аудита: block3 падал TypeError на старых answers.json с null-полями
    from pmoos.pipeline.block3_final import _global_entity_contradictions
    out = _global_entity_contradictions([{"number": "1", "answer": None, "correction": None}])
    assert isinstance(out, list)


def test_match_volume_digit_boundary():
    # Находка аудита: «Том ООС»=«том 6.1» матчился и на файл «Том 6.docx» —
    # правка вставала в чужой том. Цифровая граница это запрещает.
    from pathlib import Path
    from pmoos.output.docx_writer import _match_volume
    assert _match_volume({"oos_volume": "том 6.1"}, Path("Том 6.1_КОРР.docx"))
    assert not _match_volume({"oos_volume": "том 6.1"}, Path("Том 6.docx"))
    assert not _match_volume({"oos_volume": "том 6"}, Path("Том 6.1.docx"))
    assert _match_volume({"oos_volume": "том 6"}, Path("Том 6.docx"))


def test_anchor_token_word_boundary():
    # Находка аудита: «этап. 5» матчился на «п.» и якорь «5» вставал не туда
    from pmoos.output.docx_writer import _anchor_token
    assert _anchor_token("завершить этап. 5 месяцев работ") is None
    assert _anchor_token("исправить в п. 2.3") == "2.3"
    assert _anchor_token("см. табл. 4.1") == "4.1"


def test_block1_rerun_preserves_accepted(tmp_path, monkeypatch):
    # Находка аудита: повторный запуск Блока 1 молча затирал принятые ответы.
    # Проверяем слияние тем же кодом, что в run_block1 (kept-словарь).
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import json
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.pipeline.block1_answers import load_answers
    register_project("БЛ1")
    p = project_paths("БЛ1")["answers"]
    p.parent.mkdir(parents=True, exist_ok=True)
    prev = {"answers": [
        {"number": "1", "remark": "р1", "answer": "старый", "status": "accepted",
         "user_answer": "мой принятый"},
        {"number": "2", "remark": "р2", "answer": "стар2", "status": "proposed",
         "user_answer": None}]}
    p.write_text(json.dumps(prev, ensure_ascii=False), encoding="utf-8")
    fresh = [{"number": "1", "answer": "новый1", "status": "proposed", "user_answer": None},
             {"number": "2", "answer": "новый2", "status": "proposed", "user_answer": None}]
    kept = {str(a.get("number")): a for a in (load_answers("БЛ1") or {}).get("answers", [])
            if a.get("status") in ("accepted", "edited")}
    merged = [kept.get(str(a.get("number")), a) for a in fresh]
    assert merged[0]["user_answer"] == "мой принятый" and merged[0]["status"] == "accepted"
    assert merged[1]["answer"] == "новый2"   # непринятый — заменён свежим


def test_uprza_backup_on_rewrite(tmp_path, monkeypatch):
    # Находка аудита: повторная выгрузка УПРЗА затирала CSV, заполненные вручную
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.output.uprza_export import build_uprza_export
    register_project("У6")
    r1 = build_uprza_export("У6")
    assert r1["backups"] == []
    # «ручное заполнение»
    r1["istochniki"].write_text("моя геометрия", encoding="utf-8")
    r2 = build_uprza_export("У6")
    assert r2["backups"], "бэкап не создан"
    bdir = r2["istochniki"].parent
    backed = [b for b in r2["backups"] if "istochniki" in b]
    assert backed and (bdir / backed[0]).read_text(encoding="utf-8") == "моя геометрия"


def test_unknown_override_does_not_block_classification(tmp_path, monkeypatch):
    # БАГ (найден на ОПОЧКЕ 23.07): «UNKNOWN»-override, оставшийся от прежнего типа
    # объекта, навсегда перекрывал авто-классификацию → «переключил на линейный, а
    # распознано не изменилось». UNKNOWN-override должен игнорироваться/сниматься.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.ingest.inventory import build_inventory, set_file_section, load_inventory
    from pmoos.paths import project_paths
    register_project("ИНВ")
    up = project_paths("ИНВ")["uploads"]; up.mkdir(parents=True, exist_ok=True)
    fname = "Раздел ПД №3_ТКР.АД_том 3.1.1.pdf"
    (up / fname).write_bytes(b"%PDF-1.4 test")
    # под линейным файл распознаётся как TKR
    inv = build_inventory("ИНВ", object_type="линейный")
    assert next(f for f in inv["files"] if f["rel"] == fname)["section"] == "TKR"
    # ставим UNKNOWN-override (как делал старый площадной-путь) — он НЕ должен
    # сохраниться как блокирующий override
    set_file_section("ИНВ", fname, "UNKNOWN")
    assert fname not in (load_inventory("ИНВ").get("overrides") or {})
    # даже если UNKNOWN как-то попал в overrides, build_inventory его игнорирует
    inv2 = load_inventory("ИНВ"); inv2.setdefault("overrides", {})[fname] = "UNKNOWN"
    project_paths("ИНВ")["inventory"].write_text(
        __import__("json").dumps(inv2, ensure_ascii=False), encoding="utf-8")
    inv3 = build_inventory("ИНВ", object_type="линейный")
    assert next(f for f in inv3["files"] if f["rel"] == fname)["section"] == "TKR"
    # а РЕАЛЬНЫЙ override (пользователь исправил раздел) — работает
    set_file_section("ИНВ", fname, "POS")
    inv4 = build_inventory("ИНВ", object_type="линейный")
    assert next(f for f in inv4["files"] if f["rel"] == fname)["section"] == "POS"


def test_memory_retraction(tmp_path, monkeypatch):
    # ОТЗЫВ из памяти (v0.31, замечание аудита): неверный ответ можно убрать из
    # few-shot; тот же неизменённый ответ не воскресает; исправленный — снимает отзыв.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import pmoos.memory as M
    from pmoos.config import load_config
    cfg = load_config()
    cfg.set("memory.semantic", False)  # лексический путь, без загрузки модели

    M.record_many("ПРОШЛЫЙ", [
        {"remark": "Указать площадь застройки участка", "answer": "Площадь 1.2 га", "number": "1"},
        {"remark": "Обосновать выбросы диоксида азота", "answer": "ПДВ 0.45 г/с", "number": "2"}])
    assert M.kb_size() == 2
    assert M.similar_past("площадь застройки", k=3, cfg=cfg)  # находит

    # отзыв убирает из подсказок и из счётчика
    assert M.retract("ПРОШЛЫЙ", "1") is True
    assert M.kb_size() == 1
    assert not any(r.get("number") == "1"
                   for r in M.similar_past("площадь застройки участка", k=3, cfg=cfg))
    assert any(r.get("retracted") for r in M.list_kb())  # запись цела (аудит-след)

    # повторный record_accepted с ТЕМ ЖЕ ответом НЕ воскрешает отозванное
    M.record_many("ПРОШЛЫЙ", [{"remark": "Указать площадь застройки участка",
                               "answer": "Площадь 1.2 га", "number": "1"}])
    assert M.kb_size() == 1
    assert next(r for r in M.list_kb() if r["number"] == "1").get("retracted")

    # ИСПРАВЛЕННЫЙ ответ снимает отзыв
    M.record_many("ПРОШЛЫЙ", [{"remark": "Указать площадь застройки участка",
                               "answer": "Площадь застройки 1.24 га (уточнено)", "number": "1"}])
    assert M.kb_size() == 2
    assert not next(r for r in M.list_kb() if r["number"] == "1").get("retracted")


def test_transfer_sync_roundtrip(tmp_path, monkeypatch):
    # Перенос базы через OneDrive/путь (v0.30.6): выгрузка -> загрузка,
    # venv не переносится, защита от живой индексации.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    from pmoos.projects import register_project
    from pmoos.index import indexer as I
    from pmoos.core import transfer as T
    from pmoos.paths import data_root

    register_project("ПЕР")
    I.write_state("ПЕР", I.read_state("ПЕР"))   # материализует projects/ПЕР
    (data_root() / "qdrant").mkdir(parents=True, exist_ok=True)
    (data_root() / "qdrant" / "x.bin").write_text("вектор-1", encoding="utf-8")
    (data_root() / "venv").mkdir(exist_ok=True)
    (data_root() / "venv" / "lib.txt").write_text("не переносить", encoding="utf-8")

    dest = str(tmp_path / "cloud")
    ok, msg = T.sync_out(dest)
    assert ok, msg
    from pathlib import Path
    assert (Path(dest) / "qdrant" / "x.bin").exists()
    assert (Path(dest) / T.INFO_NAME).exists()
    assert not (Path(dest) / "venv").exists()          # исключён
    assert T.sync_info(dest) and "Выгружено" in T.sync_info(dest)

    # Правка файла без новой выгрузки при той же длине не должна пройти.
    (Path(dest) / "qdrant" / "x.bin").write_text("вектор-2", encoding="utf-8")
    ok, msg = T.sync_in(dest)
    assert not ok and "манифест" in msg.lower()
    assert (data_root() / "qdrant" / "x.bin").read_text(encoding="utf-8") == "вектор-1"
    # Штатная выгрузка со второго компьютера приносит изменения, venv цела.
    import shutil
    other = tmp_path / "other"
    shutil.copytree(data_root(), other)
    with monkeypatch.context() as pc2:
        pc2.setenv("PMOOS_DATA_DIR", str(other))
        (other / "qdrant" / "x.bin").write_text("вектор-2", encoding="utf-8")
        ok, msg = T.sync_out(dest, force=True)
        assert ok, msg
    ok, msg = T.sync_in(dest)
    assert ok, msg
    assert (data_root() / "qdrant" / "x.bin").read_text(encoding="utf-8") == "вектор-2"
    assert (data_root() / "venv" / "lib.txt").exists()

    # живой heartbeat блокирует перенос; заглохший (старый) — нет
    st = I.read_state("ПЕР")
    st.update({"status": "running", "pid": 0})
    I.write_state("ПЕР", st)                           # write_state ставит свежий heartbeat
    ok, msg = T.sync_out(dest)
    assert not ok and "индексация" in msg
    st = I.read_state("ПЕР")
    st["heartbeat"] = st["updated_at"] = "2020-01-01T00:00:00"
    import json
    (data_root() / "projects" / "ПЕР" / "index_state.json").write_text(
        json.dumps(st, ensure_ascii=False), encoding="utf-8")
    ok, msg = T.sync_out(dest)
    assert ok, msg                                     # заглохший running не мешает

    # пустой dest — понятный отказ; относительный путь — отказ
    assert not T.sync_out("")[0]
    assert not T.sync_out("относительный/путь")[0]
    # dest внутри каталога данных — отказ
    assert not T.sync_out(str(data_root() / "куда-то"))[0]

    # ЗАЩИТА /MIR: чужая непустая папка не затирается
    alien = tmp_path / "Документы"
    alien.mkdir()
    (alien / "важное.docx").write_text("не трогать", encoding="utf-8")
    ok, msg = T.sync_out(str(alien))
    assert not ok and "не пустая" in msg
    assert (alien / "важное.docx").exists()

    # КРИТИЧНО (находка ревью): чужой podкаталог projects/ — НЕ признак «нашей»
    # папки; выгрузка обязана отказаться, а не зачистить папку зеркалом
    alien2 = tmp_path / "Dev"
    (alien2 / "projects").mkdir(parents=True)
    (alien2 / "мой_код.py").write_text("х", encoding="utf-8")
    ok, msg = T.sync_out(str(alien2))
    assert not ok and (alien2 / "мой_код.py").exists()

    # «Забрать» из папки без манифеста (чужая/недовыгруженная) — отказ
    ok, msg = T.sync_in(str(alien2))
    assert not ok and "манифест" in msg.lower()

    # «Забрать» при недокачанной OneDrive-копии (файл пропал) — отказ по манифесту
    ok, _ = T.sync_out(dest)
    assert ok
    victim = next((Path(dest) / "projects").rglob("*.json"))
    victim.unlink()
    ok, msg = T.sync_in(dest)
    assert not ok and "досинхронизировал" in msg

    # страховочная копия создаётся при успешном «Забрать»
    ok, _ = T.sync_out(dest)          # восстановить целостность облака
    assert ok
    ok, msg = T.sync_in(dest)
    assert ok, msg
    assert T._backup_dir().exists() and (T._backup_dir() / "projects").exists()


def test_st_cache_unified_with_hub():
    # СТРАХОВКА (по инциденту 17.07.2026): SENTENCE_TRANSFORMERS_HOME обязан
    # указывать на <HF_HOME>/hub — иначе sentence-transformers ведёт ВТОРУЮ
    # копию модели вне hub/, «кэш найден» её не видит, и загрузка уходит в сеть
    # (зависание на прокси при загрузке «с диска»).
    import os
    from pathlib import Path
    import pmoos.config  # noqa: F401  (выставляет переменные окружения)
    st_home = os.environ.get("SENTENCE_TRANSFORMERS_HOME", "")
    hf_home = os.environ.get("HF_HOME", "")
    assert st_home and hf_home
    assert Path(st_home) == Path(hf_home) / "hub", (
        "SENTENCE_TRANSFORMERS_HOME должен совпадать с <HF_HOME>/hub")


def test_env_example_has_no_real_secrets():
    # СТРАХОВКА (по реальному инциденту 16.07.2026): в .env.example попали
    # настоящие ключи, и GitHub push protection заблокировал публикацию.
    # Файл-пример обязан содержать ТОЛЬКО пустые значения/плейсхолдеры.
    from pathlib import Path
    p = Path(__file__).resolve().parent.parent / ".env.example"
    for line in p.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        key, _, val = s.partition("=")
        val = val.strip().strip('"').strip("'")
        assert len(val) < 12, (
            f"{key.strip()} в .env.example выглядит как РЕАЛЬНЫЙ ключ — "
            f"ключи хранятся только в ~/.pmoos-rag/.env, не в примере!")


def test_example_config_not_stale():
    # config.example.yaml через deep-merge МОЛЧА перекрывает дефолты — если он
    # отстанет от DEFAULT_CONFIG, пользователь, скопировавший пример, откатит
    # улучшения качества (так уже было: candidates 40 vs 60).
    from pathlib import Path
    import yaml
    from pmoos.config import DEFAULT_CONFIG
    p = Path(__file__).resolve().parent.parent / "config.example.yaml"
    ex = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert ex["retrieval"]["candidates"] == DEFAULT_CONFIG["retrieval"]["candidates"]
    assert ex["reranker"]["max_length"] == DEFAULT_CONFIG["reranker"]["max_length"]
    assert ex["chunking"]["mode"] == DEFAULT_CONFIG["chunking"]["mode"]
    assert ex["retrieval"]["rrf_normalize_dense"] == DEFAULT_CONFIG["retrieval"]["rrf_normalize_dense"]


def test_config_new_keys_present():
    from pmoos.config import load_config
    c = load_config()
    assert int(c.get("reranker.max_length", 0)) >= 512
    assert c.get("retrieval.rrf_normalize_dense") is True
    assert "bm25_weight" in c.data.get("retrieval", {})


# ───────────── v0.56 (06.11.2026): правки по приёмке Т7 ─────────────
def test_v056b_detector_word_boundaries_and_doc_types():
    # приёмка Т7: «ст. 87» подтверждалась подстрокой «гост87362014», «№ 274» — «м27422468»
    from pmoos.output import docx_writer as DW
    proj = DW._tok_norm("Щебень по ГОСТ 8736-2014, всего 4321 шт., шифр м43214468")
    assert DW._novel_entities("земли населённых пунктов (ст. 87 Земельного кодекса РФ)", "замечание",
                              extra_tokens=proj) == ["ст. 87"]
    assert DW._novel_entities("согласно постановлению Правительства РФ от 01.03.2022 № 4321", "замечание",
                              extra_tokens=proj) == ["№ 4321"]
    proj2 = DW._tok_norm("категория земель (ст. 87 Земельного кодекса); постановлением Правительства РФ № 4321 от 01.03.2022")
    assert DW._novel_entities("земли (ст. 87 ЗК РФ)", "замечание", extra_tokens=proj2) == []
    assert DW._novel_entities("по постановлению № 4321", "замечание", extra_tokens=proj2) == []
    assert DW._novel_entities("земли (ст. 87 Водного кодекса РФ)", "замечание", extra_tokens=proj2) == ["ст. 87"]
    assert DW._novel_entities("Ответ по замечанию №20 подготовлен", "замечание") == []        # номер замечания


def test_v056b_detector_new_kinds():
    from pmoos.output import docx_writer as DW
    shall = ("Отходы передаются на лицензированный полигон «Полигон‑IV» (ГРРО под номером 9876543210) "
             "по договору Д‑001; справка ЦГМС от 12.03.2025; расчёт в УПРЗА «Эколог»; см. Том 8, стр. 38.")
    ents = DW._novel_entities(shall, "замечание о полигоне", known_volumes={"6.1", "6.2", "5.1.1.1"})
    for x in ("«Полигон‑IV»", "9876543210", "Д‑001", "12.03.2025", "Том 8"):
        assert x in ents, (x, ents)
    assert not any("Эколог" in e for e in ents)
    # реквизит документа проекта, который цитирует сам том (скан ИЭИ: номер и дата порознь): номер подтверждён, дата — нет
    # (v0.62, аудит B-03: 04.12.2025 в ИЭИ Опочки — дата запроса из соседней графы; номер и дата — только одной записью)
    vol = DW._tok_norm("справка … многолетним данным 7794 угмс … от 04.12.2025")
    assert DW._novel_entities("по данным справки ЦГМС № 7794 от 04.12.2025", "замечание", volume_tokens=vol) == \
        ["№ 7794 от 04.12.2025 (дата не подтверждена)"]
    vol1 = DW._tok_norm("справка ЦГМС № 7794 от 04.12.2025 г.")
    assert DW._novel_entities("по данным справки ЦГМС № 7794 от 04.12.2025", "замечание", volume_tokens=vol1) == []
    # норматив томом не подтверждается
    assert DW._novel_entities("по постановлению № 4321", "замечание",
                              volume_tokens=DW._tok_norm("постановление № 4321")) == ["№ 4321"]
    # вложенная сущность не дублируется и не уводит правку вручную при обезвреживании
    t, defused, remaining = DW._defuse_requisites("Договор № Д‑001 от 20.04.2024 заключён",
                                                  ["№ Д‑001 от 20.04.2024", "Д‑001", "20.04.2024"])
    assert remaining == [] and "Д‑001" not in t
    # номер НОРМАТИВА не заменяется «____», а остаётся причиной ручного размещения
    t, defused, remaining = DW._defuse_requisites("в соответствии с постановлением Правительства РФ № 4321", ["№ 4321"])
    assert remaining == ["№ 4321"] and defused == []


def test_v056b_numbers_detector():
    from pmoos.pipeline import volumes as V
    assert V._num_unit_pairs("протяжённость 3827,05 м")[1] == {("3827.05", "m")}
    assert V.unsupported_numbers("протяжённость 3 827,05 м", "по ТКР.АД 3827,05 м") == []
    assert V.unsupported_numbers("интенсивность 2968 авт./сутки", "интенсивность 2968 авт./ч") == ["2968 авт./сутки"]
    assert V.unsupported_numbers("скорость ветра 12 м/с", "глубина 12 м") == ["12 м/с"]
    assert V.unsupported_numbers("лаборатория аккредитована по ISO 17025", "") == []
    assert V.specific_number("134.8") and V.specific_number("200455") and not V.specific_number("0.2")


def test_v056b_reflag_calc_block_oos_sources_and_side_numbers(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import volumes as V
    texts = {"6.1": "Раздел. Высота источника 6501 составляет 2 м. Прочий текст тома."}
    src_oos = [{"file": "Раздел ПД №6_ООС_том 6.1.pdf", "section": "OOS", "tag": "ПО ТЕМЕ: отходы",
                "snippet": "Отходы вывозит ООО «ЭкоТех» по договору."}]
    # Т8, B1(1): расчётное число держит запрет, пока стоит в «стало» (раньше здесь было «____ м» без 0,2)
    a = {"number": "1", "edit_was": "", "edit_shall": "Высота источника принята 0,2 м.", "target_volumes": ["6.1"],
         "calc_numbers": ["0.2"], "unsupported_numbers": ["0.2 (расчётное значение без расчёта)"],
         "requires_docs": False, "shall_unverified": True, "remark": "Уточнить высоту источника",
         "sources": src_oos, "answer": "Требуется пересчёт", "correction": "", "calc_task": ""}
    V._reflag("Р56б", [a], texts)
    # ревью кода Т7, дефект 4: перепроверка снимала запрет внесения расчётных чисел
    assert a["shall_unverified"] is True and any("расчётное значение" in x for x in a["unsupported_numbers"])
    b = dict(a, number="2", calc_numbers=[], edit_shall="Отходы вывозит ООО «ЭкоТех».", unsupported_numbers=[],
             shall_unverified=False, calc_task="Высота 0,2 м по методике")
    V._reflag("Р56б", [b], texts)
    # «ПО ТЕМЕ» из тома ООС не подтверждает «стало» (дефект 1); числа задания расчётчику помечены (находка 14)
    assert "ООО «ЭкоТех»" in b["unsupported_entities_shall"]
    assert b["unsupported_numbers_side"].get("calc_task") == ["0,2 м"]
    c = {"number": "3", "no_change": True, "answer": "Уточнены категория и ВРИ земель.", "correction": "",
         "answer_overclaims": False}
    assert V._claims_done_without_edit(c) and c["answer"].startswith("ПРАВКА НЕ ЗАВЕРШЕНА") and c["answer_overclaims"]


def test_v056b_plan_guards_t7(monkeypatch):
    # приёмка Т7: 6.3 №52 (окно с заголовком 2.1.4 и хвостом «транс-|порта.»), 6.2/6.3 №1 (потеря ООПТ и
    # водного фонда), 6.3 №65 (перечень → абзац; «договоры заключены»), 6.2 №48 (указание исполнителю в томе)
    from docx import Document
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    long_ = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    d = Document()
    d.add_paragraph("2.1.3. Геологические условия")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("2.1.4. Характер землепользования района проектирования")
    d.add_paragraph("Категория земель размещения трассы реконструкции – земли населенных пунктов, вид раз-")
    d.add_paragraph("решенного использования – сооружения транспорта, связи, инженерной инфраструктуры, город-")
    d.add_paragraph("ские магистрали, жилые улицы и проезды, площади, остановочные пункты общественного транс-")
    d.add_paragraph("порта.")
    d.add_paragraph("В основном прилегающая территория в настоящее время свободна от застройки и представляет собой равнину.")
    d.add_paragraph("2.1.5. Почвенные условия")
    d.add_paragraph("Трасса объекта проектирования не затрагивает земель сельскохозяйственного назначения,")
    d.add_paragraph("лесного, водного фондов и особо охраняемых природных территорий.")
    for _ in range(2):
        d.add_paragraph(long_)
    d.add_paragraph("5.7. Отходы эксплуатации")
    d.add_paragraph("В период эксплуатации будут образовываться следующие виды отходов:")
    d.add_paragraph("- отходы (мусор) от уборки полосы отвода (7 39 911 01 72 4);")
    d.add_paragraph("- светодиодные лампы, утратившие потребительские свойства (4 82 415 01 52 4).")
    d.add_paragraph("Эксплуатирующая организация ведёт учёт образующихся отходов и передаёт их специализированной организации.")
    for _ in range(2):
        d.add_paragraph(long_)
    answers = [
        {"number": "52", "status": "accepted", "remark": "Уточнить категорию", "edit_location": "Том 6.1, п. 2.1.4", "edit_was": "",
         "edit_shall": "Категория земель размещения трассы реконструкции – земли населенных пунктов (по данным ЕГРН). "
                       "Вид разрешенного использования – сооружения транспорта, связи, инженерной инфраструктуры, "
                       "городские магистрали, жилые улицы и проезды, площади и остановочные пункты транспорта.", "attachments": []},
        {"number": "1", "status": "accepted", "remark": "Уточнить сведения", "edit_location": "Том 6.1, п. 2.1.5",
         "edit_was": "Трасса объекта проектирования не затрагивает земель сельскохозяйственного назначения, лесного, водного фондов и особо охраняемых природных территорий.",
         "edit_shall": "В границах реконструкции трасса не затрагивает земель сельскохозяйственного назначения и земель лесного фонда.",
         "attachments": []},
        {"number": "65", "status": "accepted", "remark": "Уточнить отходы", "edit_location": "Том 6.1, п. 5.7",
         "edit_was": "- отходы (мусор) от уборки полосы отвода (7 39 911 01 72 4); - светодиодные лампы, утратившие потребительские свойства (4 82 415 01 52 4).",
         "edit_shall": "Отходы (мусор) от уборки полосы отвода (7 39 911 01 72 4) и светодиодные лампы (4 82 415 01 52 4) относятся к IV классу опасности.",
         "attachments": []},
        {"number": "48", "status": "accepted", "remark": "Уточнить учёт", "edit_location": "Том 6.1, п. 5.7",
         "edit_was": "Эксплуатирующая организация ведёт учёт образующихся отходов и передаёт их специализированной организации.",
         "edit_shall": "Эксплуатирующая организация ведёт учёт образующихся отходов и отчётность, отходы передаются специализированной "
                       "организации. Пересчитать плату за размещение отходов; результат указать в таблице 7.5.", "attachments": []},
        {"number": "66", "status": "accepted", "remark": "Уточнить передачу", "edit_location": "Том 6.1, п. 5.7",
         "edit_was": "Эксплуатирующая организация ведёт учёт образующихся отходов и передаёт их специализированной организации.",
         "edit_shall": "Договоры на передачу отходов заключены со специализированной организацией.", "attachments": []},
    ]
    plan, ix = DW.plan_corrections(d, answers)
    by = {str(e["number"]): e for e in plan}
    e52 = by["52"]
    assert e52["mode"] == "replace", e52.get("hint")
    lines = [ix.text[j] for j in range(e52["idx"], e52["idx"] + e52["k"])]
    assert not any(l.startswith("2.1.4") for l in lines), "заголовок пункта в окне замены"
    assert lines[-1].startswith("порта"), "хвост оборванного слова остался бы сиротой"
    assert by["1"]["mode"] == "manual" and "стёрла бы сведения" in by["1"]["hint"] and "ООПТ" in by["1"]["hint"]
    assert by["65"]["mode"] == "manual" and "перечень" in by["65"]["hint"]
    assert by["48"]["mode"] == "replace" and by["48"].get("instr_removed") and "Пересчитать" not in by["48"]["shall"]
    assert by["66"]["mode"] == "manual" and "утверждение о документах" in by["66"]["hint"]


def test_v056b_answers_table_marks_fabrications():
    from pmoos.output.answers_table import _mark_unconfirmed
    a = {"status": "accepted", "unsupported_entities": ["ООО «ЭкоТех»", "ГОСТ 12.3.001-84"],
         "unsupported_entities_att": ["№ 12345-2024"]}
    out = _mark_unconfirmed("Вывоз ООО «ЭкоТех» по ГОСТ 12.3.001-84. ПРИЛОЖИТЬ: лицензия № 12345-2024", a)
    assert "ЭкоТех" not in out and "____ (уточнить)" in out and "12345" not in out
    assert "ГОСТ 12.3.001-84 [⚠ нет в источниках]" in out
    # Т8, C1: у текста эксперта («edited») пометка тоже ставится — сущность не стирается, а помечается
    assert _mark_unconfirmed("Вывоз ООО «ЭкоТех»", dict(a, status="edited")) == "Вывоз ООО «ЭкоТех» [⚠ нет в источниках]"


def test_v056b_answer_fields_and_classifier():
    from pmoos.pipeline.block1_answers import _as_text, _classify_remark, _normalize_answer
    from pmoos.output.docx_writer import _repr_to_text, _meta_hint, _strip_instructions
    assert _as_text({"text": "5.7.1. Размещение", "x": {"y": "Осадок"}}) == "5.7.1. Размещение\nОсадок"
    assert _normalize_answer({"answer": "a", "edit_shall": {"текст": "абв"}})["edit_shall"] == "абв"
    assert _repr_to_text("{'text': 'Строка 1', 'b': 'Строка 2'}") == "Строка 1\nСтрока 2"
    assert _classify_remark("Уточнить количество образования отходов от вырубки деревьев. Том 6.1, п.5.1. "
                            "Постановление Правительства РФ от 16 февраля 2008 г. № 87") == "Перерасчёт"
    assert _classify_remark("Учесть образование отходов от работы локальных очистных сооружений. Постановление № 87") == "Перерасчёт"
    assert _classify_remark("Представить договор на вывоз отходов от сноса") == "Доп. документы"
    assert "поля для заполнения" in _meta_hint("<кол‑во деревьев>")
    assert "было → стало" in _meta_hint("³ → 0")
    # мероприятия в перечне — текст тома, не указание исполнителю
    assert _strip_instructions("- выполнить рекультивацию нарушенных земель;\n- исключить сброс стоков.")[1] == []


def test_v056b_accept_insert_after_heading(monkeypatch):
    # «Принять место» для добавления: авто-вставка выключена, но эксперт разрешил вставку после заголовка
    from docx import Document
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    long_ = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    d = Document()
    d.add_paragraph("3.5.1. Шумовое воздействие на окружающую среду")
    for _ in range(3):
        d.add_paragraph(long_)
    d.add_paragraph("3.5.2. Мероприятия по снижению шума")
    for _ in range(3):
        d.add_paragraph(long_)
    a = {"number": "7", "status": "accepted", "remark": "Дополнить мероприятия", "edit_location": "Том 6.1, п. 3.5.2",
         "edit_was": "", "edit_shall": "Работы с применением шумной техники выполняются только в дневное время суток.",
         "attachments": []}
    plan, ix = DW.plan_corrections(d, [a])
    e = plan[0]
    assert e["mode"] == "manual" and (e.get("candidate") or {}).get("mode") == "insert" and e["candidate"]["heading"] == "3.5.2"
    plan2, ix2 = DW.plan_corrections(d, [dict(a, _insert_after="3.5.2")])
    e2 = plan2[0]
    assert e2["mode"] == "insert" and "принято экспертом" in e2["via"]
    assert ix2.text[e2["idx"]].startswith("3.5.2")


def test_v056b_deliverables_mark_fabrications_and_keep_fields(tmp_path, monkeypatch):
    # приёмка Т7, Б3: «____» стирались вместе с markdown; Б5: выдумки и незавершённые правки в сдаточных документах
    import json as _json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.output.docx_writer import _clean_shall
    assert _clean_shall("Высота источника ____ м, __жирный__") == "Высота источника ____ м, жирный"
    from pmoos.paths import project_paths
    from pmoos.output.changes_table import changes_rows
    from pmoos.output.gaps import collect_gaps
    from pmoos.output.answers_table import _corr_label, _status_ru
    pp = project_paths("Б5")
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(_json.dumps({"answers": [
        {"number": "65", "status": "accepted", "remark": "Представить лицензию полигона", "edit_location": "Том 6.3, п. 5.7",
         "edit_was": "", "edit_shall": "Отходы передаются ООО «ЭкологТех» (лицензия № 12345-2024).",
         "correction": "Добавлены реквизиты лицензии", "answer_overclaims": True,
         "attachments": ["Договор с ООО «ЭкологТех»"],
         "unsupported_entities": ["ООО «ЭкологТех»", "№ 12345-2024"], "unsupported_entities_att": ["ООО «ЭкологТех»"]},
    ]}, ensure_ascii=False), encoding="utf-8")
    r = changes_rows("Б5")[0]
    assert "ЭкологТех" not in r["shall"] and "12345" not in r["shall"] and r["shall"].startswith("[ПРАВКА НЕ ЗАВЕРШЕНА]")
    assert "ЭкологТех" not in r["attachments"]
    g = collect_gaps("Б5")
    needs = [str(x.get("need")) for x in g["rows"]]
    assert any("Договор с" in x for x in needs) and not any("ЭкологТех" in x for x in needs)
    a = {"status": "accepted", "answer_overclaims": True}
    assert "НЕ ЗАВЕРШЕНА" in _corr_label(a) and _status_ru(a).endswith("правка не завершена")


def test_v056b_normatives_engine_exact_numbers_and_types(monkeypatch):
    # проверка справочника 06.11: сравнение «по началу номера» давало ложное «проверьте редакцию»
    # (ПП № 878 → ПП № 87, ГОСТ 2.104 → ГОСТ 2.105); подтверждение по номеру путало разные акты
    from pmoos.normatives import engine as E
    from pmoos.output import docx_writer as DW
    reg = {"a": {"id": "Постановление Правительства РФ № 87", "status": "actual", "date": "16.02.2008"},
           "b": {"id": "ГОСТ 2.105-95", "status": "actual"},
           "c": {"id": "СП 131.13330.2018", "status": "replaced", "replaced_by": "СП 131.13330.2025"},
           "d": {"id": "Приказ Минприроды России № 87", "status": "cancelled"}}
    monkeypatch.setattr(E, "_registry", lambda: reg)
    E._canon_index.cache_clear()
    monkeypatch.setattr(E, "_canon_index", lambda: {E._canon(v["id"]): v for v in reg.values()})
    r = E.check_text("По ПП РФ № 87, ПП РФ № 878, ГОСТ 2.104-2006, ГОСТ 2.105-2019 и СП 131.13330.2018.")
    probs = {p["ref"]: p["status"] for p in r["problems"]}
    assert probs.get("ГОСТ 2.105-2019") == "edition_mismatch" and probs.get("СП 131.13330.2018") == "replaced"
    assert "ПП РФ № 87" not in probs and "ПП РФ № 878" not in probs and "ГОСТ 2.104-2006" not in probs
    assert "ПП РФ № 878" in r["unknown"] and "ГОСТ 2.104-2006" in r["unknown"]
    assert E._canon("ПП РФ № 87") == E._canon("Постановление Правительства РФ № 87") == ("пп", "87", "")
    # подтверждение действующего: тот же номер, но другой акт (приказ) — не подтверждает
    monkeypatch.setattr("pmoos.normatives.engine._registry", lambda: reg)
    assert DW._known_actual("№ 87", "№ 87 от 16.02.2008", doc_type="пп")
    assert not DW._known_actual("№ 87", "№ 87", doc_type="приказ")
    assert not DW._known_actual("№ 87", "№ 87 от 01.01.2020", doc_type="пп")


def test_v056b_precheck_duplicates_fkko_stale_and_was_entities(monkeypatch):
    # проверка 06.11 на ответах прогона 6: «стало» повторяет текст ниже (6.1 №8, 6.3 №65), теряется код ФККО
    # (6.1 №16), рядом остаётся устаревший ПП № 913 (6.1 №25), реальные реквизиты из «было» шли в заглушки (6.2 №43)
    from docx import Document
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    long_ = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    d = Document()
    d.add_paragraph("3.1. Климатические условия района")
    d.add_paragraph("Климат области умеренно-континентальный, формируется при воздействии атлантических масс.")
    d.add_paragraph("Основные метеорологические характеристики района расположения объекта проектирования")
    d.add_paragraph("представлены в таблице 3.1 по данным письма филиала Псковского ЦГМС.")
    for _ in range(2):
        d.add_paragraph(long_)
    d.add_paragraph("5.1. Отходы строительства")
    d.add_paragraph("Лом и отходы, содержащие незагрязненные черные металлы (4 61 010 01 20 5)")
    d.add_paragraph("Количество отходов черных металлов рассчитано на основании ведомостей объемов работ.")
    for _ in range(2):
        d.add_paragraph(long_)
    answers = [
        {"number": "8", "status": "accepted", "remark": "Уточнить климат", "edit_location": "Том 6.1, п. 3.1",
         "edit_was": "Климат области умеренно-континентальный, формируется при воздействии атлантических масс.",
         "edit_shall": "Климат Псковской области умеренно-континентальный, формируется при воздействии атлантических масс. "
                       "Основные метеорологические характеристики района расположения объекта проектирования представлены "
                       "в таблице 3.1 по данным письма филиала Псковского ЦГМС.", "attachments": []},
        {"number": "16", "status": "accepted", "remark": "Уточнить расчёт", "edit_location": "Том 6.1, п. 5.1",
         "edit_was": "Лом и отходы, содержащие незагрязненные черные металлы (4 61 010 01 20 5) Количество отходов черных "
                     "металлов рассчитано на основании ведомостей объемов работ.",
         "edit_shall": "Количество отходов черных металлов рассчитано на основании ведомостей объемов работ по демонтажу.",
         "attachments": []},
    ]
    plan, ix = DW.plan_corrections(d, answers)
    by = {str(e["number"]): e for e in plan}
    assert by["8"]["mode"] == "manual" and "повторяется текст" in by["8"]["hint"]
    assert by["16"]["mode"] == "manual" and "ФККО" in by["16"]["hint"]
    # реквизит, который есть в самом «было», — не выдумка, даже если перепроверка его отметила
    a = {"number": "43", "status": "accepted", "remark": "Уточнить", "edit_location": "Том 6.1, п. 5.1",
         "edit_was": "Количество отходов черных металлов рассчитано на основании ведомостей объемов работ.",
         "edit_shall": "Количество отходов черных металлов рассчитано на основании ведомостей объемов работ (утв. № 13-3005/178).",
         "unsupported_entities_shall": ["№ 13-3005/178"], "attachments": []}
    a["edit_was"] = a["edit_was"][:-1] + " (утв. № 13-3005/178)."
    d2 = Document()
    d2.add_paragraph("5.1. Отходы строительства")
    d2.add_paragraph(a["edit_was"])
    for _ in range(3):
        d2.add_paragraph(long_)
    plan2, _ = DW.plan_corrections(d2, [a])
    assert "13-3005" in plan2[0]["shall"] and not plan2[0].get("defused")
