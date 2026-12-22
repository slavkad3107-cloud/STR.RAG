# -*- coding: utf-8 -*-
"""Итоговая проверка сведённой версии v0.63 (ИТОГ_v063): Н-2 — обработчик сбоя проверки не зависит от текста ошибки;
Н-3 — окно генерации не теряет признак неполной таблицы и называет обрыв; Н-4 (стык частей A и C) — ссылку ИИ на место
таблицы сетки, идущей на нескольких страницах, подтверждает любая страница этой таблицы."""
import json
import pickle

import pytest

F62 = "Раздел ПД №6_ООС_том 6.2.pdf"
FILL = " Текст страницы тома с описанием проектных решений и мероприятий по охране окружающей среды." * 3


# ───────────────────────────── Н-2 ─────────────────────────────
def test_h2_check_fail_handler_survives_unwritable_error_text(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import volumes as V
    bad = json.loads('"\\ud83d"')                     # оборванный значок из ответа ИИ — одиночный суррогат
    V.check_fail_log("7", V.CHECK_ENTITIES, ValueError(f"не разобрано: «{bad}»"))      # раньше — UnicodeEncodeError
    log = (tmp_path / "gui_server.log").read_text(encoding="utf-8")
    assert V.CHECK_FAIL_PREFIX in log and "ответ №7" in log and "\\ud83d" in log
    real = DW._novel_entities

    def boom(t, *a, **k):
        if "Ромашка" in t:
            raise ValueError(f"не разобрано: «{t[:12]} {bad}»")
        return real(t, *a, **k)
    monkeypatch.setattr(DW, "_novel_entities", boom)
    answers = [{"number": str(n), "status": "accepted", "target_volumes": ["6.1"], "remark": "Уточнить.",
                "answer": "Уточнено.", "edit_was": "Отходы вывозятся по договору.",
                "edit_shall": f"Отходы вывозит ООО «{name}» по договору."}
               for n, name in ((1, "Ромашка"), (2, "Лютик-Транс"))]
    V._reflag("НЕТ", answers, {"6.1": "Отходы вывозятся по договору. Иной текст тома."})   # раньше падала целиком
    assert V.CHECK_ENTITIES in V.checks_failed(answers[0])                 # ответ со сбоем помечен
    assert not V.checks_failed(answers[1])                                 # остальные проверены
    assert any("Лютик-Транс" in x for x in answers[1]["unsupported_entities_shall"])


# ───────────────────────────── Н-3 ─────────────────────────────
def _long_grid_hit(off_row: int):
    from pmoos.retrieval import hybrid as H
    note = H._grid_part_note([109, 110, 111], 1)
    rows = "\n".join(f"{i} | Отход вида {i} | 4 06 110 01 31 3 | {i},5 | Передача на размещение" for i in range(1, 121))
    text = "Таблица 5.3. Отходы, образующиеся при реконструкции\n№ | Наименование | Код | т | Способ\n" + rows + "\n" + note
    off = text.find(f"{off_row} | Отход") if off_row else 0
    return {"text": text, "hit_offset": off, "payload": {"table_src": "grid", "text": text[off:off + 400]}}, note


@pytest.mark.parametrize("off_row", [0, 60])
def test_h3_generation_window_keeps_partial_table_note_and_names_the_cut(off_row):
    from pmoos.pipeline import section_gen as G
    h, note = _long_grid_hit(off_row)
    w = G._hit_window(h, 1500, 3500)
    assert len(w) <= 3500
    assert w.endswith(note)                                 # признак поиска «приведена не целиком» не срезан окном
    assert G._GRID_CUT_NOTE.strip() in w                    # обрыв окна назван
    assert w.startswith("Таблица 5.3.")                     # название и шапка — как раньше
    if off_row:
        assert f"{off_row} | Отход вида {off_row} |" in w   # строки с найденного места — как раньше


def test_h3_short_grid_table_and_text_fragment_unchanged():
    from pmoos.pipeline import section_gen as G
    t = "Таблица 1. Малая\nА | Б\n1 | 2"
    assert G._hit_window({"text": t, "payload": {"table_src": "grid", "text": t}}, 1500, 3500) == "Таблица 1. Малая А | Б 1 | 2"
    plain = "Обычный текст страницы. " * 400
    w = G._hit_window({"text": plain, "payload": {"text": plain[:200]}}, 1500, 3500)
    assert len(w) == 1500 and G._GRID_CUT_NOTE.strip() not in w


# ───────────────────────────── Н-4 ─────────────────────────────
@pytest.fixture
def proj_grid(tmp_path, monkeypatch):
    """Том 6.2: таблица 5.11 на стр. 82–85 (сетка: начало на стр. 82 и три продолжения); 276,8 т стоит на стр. 85,
    расход воды 81,5 м3 — на стр. 90 (вне таблицы)."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.pipeline import volumes as V
    name = "СЕТКА"
    pages = {82: "Таблица 5.11. Характеристика мест накопления отходов. Грунт 10,3 т." + FILL,
             83: "Отходы бетона 16,48 т." + FILL, 84: "Лом асфальта 22,6 т." + FILL,
             85: "Отходы корчевания пней 276,8 т." + FILL, 88: "Схема движения транспорта по площадке." + FILL,
             90: "Расход воды на мойку колёс 81,5 м3." + FILL}
    pp = project_paths(name)
    pp["index_state"].write_text(json.dumps({"files": {F62: {"section": "OOS"}}}, ensure_ascii=False), encoding="utf-8")
    texts, pls = [], []
    for ci, (pg, t) in enumerate(sorted(pages.items())):
        texts.append(t)
        pls.append({"file": F62, "loc": f"стр. {pg}", "page_number": pg, "chunk_index": ci, "is_table": False})
    cap = "Таблица 5.11. Характеристика мест накопления отходов"
    for pg, row in ((82, "Грунт | 10,3"), (83, "Бетон | 16,48"), (84, "Асфальт | 22,6"), (85, "Пни | 276,8")):
        head = cap if pg == 82 else f"Продолжение таблицы (начало на стр. 82): {cap}"
        texts.append(f"{head}\nОтход | т\n{row}")
        pls.append({"file": F62, "loc": f"стр. {pg} (таблица)", "page_number": pg, "chunk_index": 100 + pg,
                    "is_table": True, "table_src": "grid"})
    with (pp["root"] / "bm25_corpus.pkl").open("wb") as fh:
        pickle.dump({"count": len(texts), "ids": [str(i) for i in range(len(texts))], "texts": texts, "payloads": pls,
                     "tokens": None}, fh)
    V._PROJECT_KEYS.clear()
    yield name
    getattr(V, "use_project", lambda p: None)(None)


def _ans(text):
    return {"number": "1", "status": "accepted", "target_volumes": ["6.2"], "remark": "Том 6.2, п. 5. Уточнить отходы.",
            "answer": text, "edit_shall": "Текст правки.", "edit_location": "Том 6.2, п. 5"}


def test_h4_page_ref_into_multipage_grid_table_is_confirmed_by_any_its_page(proj_grid):
    from pmoos.pipeline import volumes as V
    # место фрагмента — стр. 82 (так его видит ИИ), значение — в строке со стр. 85 той же таблицы
    assert V.page_refs_unconfirmed(proj_grid, _ans("Отходы корчевания пней составят 276,8 т (том 6.2, стр. 82).")) == []
    assert V.page_refs_unconfirmed(proj_grid, _ans("Отходы корчевания пней составят 276,8 т (том 6.2, стр. 84).")) == []


def test_h4_values_outside_the_table_are_still_marked(proj_grid):
    from pmoos.pipeline import volumes as V
    # значение со стр. 90 (вне таблицы) при ссылке на место таблицы — по-прежнему помечено
    assert V.page_refs_unconfirmed(proj_grid, _ans("Расход воды на мойку колёс составит 81,5 м3 (том 6.2, стр. 82)."))
    # ссылка вне страниц таблицы её страницами не расширяется: 276,8 т со стр. 85 при ссылке на стр. 88
    assert V.page_refs_unconfirmed(proj_grid, _ans("Отходы корчевания пней составят 276,8 т (том 6.2, стр. 88)."))


# ───────────────────────────── настройки поиска: бесконечность и «не число» ─────────────────────────────
@pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan"), "1e400", ".inf", "nan", "да", None, [1]])
def test_search_setting_not_a_finite_number_falls_back_to_default(bad):
    from pmoos.retrieval import hybrid as H
    H._BAD_SETTINGS.discard("retrieval.table_snippet_chars")
    assert H._num_setting({"retrieval.table_snippet_chars": bad}, "retrieval.table_snippet_chars", 6000, int) == 6000
    assert H._num_setting({"k": bad}, "k", 0.1) == 0.1          # раньше inf и «1e400» роняли каждый поиск (OverflowError)


def test_search_setting_ordinary_values_as_before():
    from pmoos.retrieval import hybrid as H
    assert H._num_setting({"k": "0,25"}, "k", 0.1) == 0.25
    assert H._num_setting({"k": " 4000 "}, "k", 6000, int) == 4000
    assert H._num_setting({}, "k", 6000, int) == 6000


# ───────────────────────────── Н-6 ─────────────────────────────
def test_h6_bracket_opened_inside_a_cut_quote_does_not_glue_the_rest():
    from pmoos.output import docx_writer as DW
    was = "«было» в томе: «Лом и отходы, содержащие незагрязненные черные металлы в виде изделий, несортированные (4 61»"
    pref = ("в «стало» ссылка на страницу не подтверждена: том 6.1, стр. 30 — значения 63,08 т на этих страницах "
            "(и соседних) нет; по базе 63,08 т — том 6.1, стр. 80: проверьте ссылку и внесите вручную")
    fvol = "в «стало» ссылка на другой том ООС (том 6.2), а правка — в том 6.1: проверьте ссылку и внесите вручную"
    assert DW._top_parts(was + "; " + fvol) == [was, fvol]                 # раньше — одна часть
    w = DW._forced_warn_text("; ".join((was, pref, fvol)))                 # раньше — пустая строка
    assert "ссылка на страницу не подтверждена: том 6.1, стр. 30" in w and "ссылка на другой том ООС (том 6.2)" in w
    assert "«было» в томе" not in w and "внесите вручную" not in w         # место и совет по-прежнему убираются


def test_h6_top_parts_as_before_for_balanced_text():
    from pmoos.output import docx_writer as DW
    one = "данные зависят от ПК («I пусковой комплекс»; «ПК 0+00»; «ПК 73+00») — составьте правку для каждого тома"
    assert DW._top_parts(one) == [one]                                     # «; » в скобках и кавычках — не граница
    assert DW._top_parts("первая причина (стр. 5; 6); вторая «а; б»; третья") == [
        "первая причина (стр. 5; 6)", "вторая «а; б»", "третья"]
    assert DW._top_parts("скобка не закрыта (вне цитаты; дальше одна часть") == [
        "скобка не закрыта (вне цитаты; дальше одна часть"]              # вне цитаты — как раньше
