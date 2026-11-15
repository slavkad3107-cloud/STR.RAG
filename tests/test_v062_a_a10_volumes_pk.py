# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки), A-10: привязки к нумерации томов Опочки. Доработка по проверке R_A (R-A-01…R-A-05, R-A-09):
пусковой комплекс тома — по его ТИТУЛУ, для всех томов корпуса, одной функцией (volumes.pk_of — ответы, перепроверка,
корректировка, генерация); последняя цифра номера тома ПК не считается; схема — в файле проекта pk_scheme.json.

Синтетические объекты проверяющего (R_A\\scripts\\a10_scen.py): один том «том 8»; книги 8.1/8.2 без ПК; книги одного ПК,
у второй книги титула нет или он ПК не называет; титулы ЗАГЛАВНЫМИ, «Первый пусковой комплекс», «Пусковой комплекс 1»;
ПК в титуле не совпадает с номером тома; тома 6.1.1/6.1.2/6.2.1; тома «6-1»/«6-2»; фраза «1 пускового комплекса» на
стр. 2 тома без ПК; повреждённый pk_scheme.json."""
import json
import pickle
import threading
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _reset_current_project():
    """«Текущий проект» (use_project) — снять после теста, чтобы не влиять на другие тесты."""
    yield
    from pmoos.pipeline import volumes as V
    getattr(V, "use_project", lambda project: None)(None)


def _project(tmp_path, monkeypatch, name, files: dict[str, dict[int, str]], sections: dict[str, str] | None = None):
    """Проект с томами (index_state) и кэшем страниц (bm25_corpus.pkl): files = {имя файла: {страница: текст}}."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.pipeline import volumes as V
    pp = project_paths(name)
    pp["index_state"].write_text(json.dumps({"files": {f: {"section": (sections or {}).get(f, "OOS")} for f in files}},
                                            ensure_ascii=False), encoding="utf-8")
    texts, pls = [], []
    for f, pages in files.items():
        for ci, (pg, t) in enumerate(sorted(pages.items())):
            texts.append(t)
            pls.append({"file": f, "loc": f"стр. {pg}", "page_number": pg, "chunk_index": ci, "is_table": False})
    with (pp["root"] / "bm25_corpus.pkl").open("wb") as fh:
        pickle.dump({"count": len(texts), "ids": [str(i) for i in range(len(texts))], "texts": texts, "payloads": pls,
                     "tokens": None}, fh)
    V._PROJECT_KEYS.clear()
    V._PK_CACHE.clear()
    return pp


BODY = "Текст раздела с описанием мероприятий по охране окружающей среды, достаточно длинный для страницы тома."
F = lambda t: f"Раздел ПД №8_ООС_том {t}.pdf"          # noqa: E731
F5 = lambda t: f"Раздел ПД №5_ООС_том {t}.pdf"         # noqa: E731


def _kept(V, files, tok, om, project):
    hits = [{"id": f, "payload": {"file": f}} for f in files]
    return [h["id"] for h in V.pk_filter(hits, V.pk_of(tok, project), set(om.values()), project)]


# ───────────── один разборщик номера тома ─────────────
def test_a10_volume_numbers_parser():
    from pmoos.pipeline.volnum import volume_numbers, file_volume_token
    assert volume_numbers("Том 8, п. 3.1") == ["8"]
    assert volume_numbers("Тома 6.1–6.3, п. 2.1.4") == ["6.1", "6.2", "6.3"]
    assert volume_numbers("в томах 6.1 и 6.2; томом 3.1.2") == ["6.1", "6.2", "3.1.2"]
    assert volume_numbers("Том 6.1, 6.2, 6.3, п. 4.4") == ["6.1", "6.2", "6.3"]
    assert volume_numbers("Раздел ПД №3_ТКР.АД_том 3.1.3.pdf, стр. 24") == ["3.1.3"]
    assert volume_numbers("потом 6.1 и автоматом 2") == []           # «том» внутри слова — не том
    assert volume_numbers("толщина том 8,5 м") == []                  # дробь — не номер тома
    assert volume_numbers("Том 8, 5 мест") == ["8"]                   # в перечне — только номера с точками
    assert volume_numbers("том № 6.2") == ["6.2"]
    assert file_volume_token("Раздел ПД №8_ООС_том 8.pdf") == "8"
    assert file_volume_token("ООС_Том_8.pdf") == "8"
    assert file_volume_token("Раздел ПД №6_ООС_том 6.1.pdf") == "6.1"
    assert file_volume_token("Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf") == "5.1.1.1"
    assert file_volume_token("Раздел ПД №5_ПОС3.1_том 5.3.1.2.pdf") == "5.3.1.2"
    assert file_volume_token("ООС 8.1 от 12.03.2025.pdf") == "8.1"


def test_a10_hyphen_volume_numbers_are_not_merged(tmp_path, monkeypatch):
    """R-A-05: «6-1» и «6-2» склеивались в один том «6» (в списке томов ООС — один из двух, «дубли»)."""
    from pmoos.pipeline.volnum import volume_numbers, file_volume_token
    assert volume_numbers("Том 6-1, п. 3") == [] and volume_numbers("тома 1-3") == []   # в тексте — не номер «6»
    assert file_volume_token("Раздел ПД №6_ООС_том 6-1.pdf") == "6.1"                  # в имени файла — «6.1»
    assert file_volume_token("Раздел ПД №6_ООС_том 6-2.pdf") == "6.2"
    f1, f2 = "Раздел ПД №6_ООС_том 6-1.pdf", "Раздел ПД №6_ООС_том 6-2.pdf"
    _project(tmp_path, monkeypatch, "ДЕФИС", {f1: {1: "ООС. I пусковой комплекс. Том 6-1", 9: BODY},
                                              f2: {1: "ООС. II пусковой комплекс. Том 6-2", 9: BODY}})
    from pmoos.pipeline import volumes as V
    assert V.oos_volumes("ДЕФИС") == {"6.1": f1, "6.2": f2}
    assert V.duplicate_volumes("ДЕФИС") == []
    assert V.pk_of("6.1", "ДЕФИС") == "1" and V.pk_of("6.2", "ДЕФИС") == "2"


# ───────────── один том ООС «том 8» без точки ─────────────
def test_a10_single_volume_without_dot(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, "ОДИН-ТОМ", {F("8"): {1: "Раздел 8. Мероприятия по охране окружающей среды. Том 8",
                                                         5: BODY}})
    from pmoos.pipeline import volumes as V
    from pmoos.output import docx_writer as DW
    om = V.oos_volumes("ОДИН-ТОМ")
    assert om == {"8": F("8")}                                       # раньше {} — том не попадал в список томов ООС
    assert V.target_volumes("Уточнить. Том 8, п. 3.1.", om) == ["8"]
    assert DW._volume_tokens("Том 8, п. 3.1") == {"8"}
    assert DW._src_volume_token(Path("Раздел ПД №8_ООС_том 8.docx")) == "8"
    a = {"remark": "Уточнить. Том 8, п. 3.1.", "edit_location": "Том 8, п. 3.1", "target_volumes": ["8"]}
    assert V.location_check(a, {}) == ""
    assert V.pk_of("8", "ОДИН-ТОМ") is None and V.pk_note("ОДИН-ТОМ") == V.PK_NONE_NOTE


# ───────────── книги 8.1 / 8.2 одного объекта ─────────────
def test_a10_books_without_pk_are_not_launch_complexes(tmp_path, monkeypatch, capsys):
    _project(tmp_path, monkeypatch, "КНИГИ", {F("8.1"): {1: "Раздел 8. ООС. Книга 1. Текстовая часть. Том 8.1", 9: BODY},
                                              F("8.2"): {1: "Раздел 8. ООС. Книга 2. Приложения. Том 8.2", 7: BODY}})
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline import section_gen as G
    from pmoos.output import docx_writer as DW
    om = V.oos_volumes("КНИГИ")
    sc = V.use_project("КНИГИ")
    assert sc["volumes"] == {} and sc["note"] == V.PK_NONE_NOTE
    assert V.PK_NONE_NOTE in capsys.readouterr().out                 # строка в журнале
    assert V.pk_of("8.1") is None and V.pk_of("8.2") is None         # раньше: ПК 1 и ПК 2 (последняя цифра)
    assert _kept(V, [F("8.1"), F("8.2")], "8.1", om, "КНИГИ") == [F("8.1"), F("8.2")]   # приложения не выброшены
    assert DW._own_pk("8.2") == "" and G._pk_from_token("8.1", G._valid_pks("КНИГИ")) is None
    saved = json.loads((tmp_path / "projects" / "КНИГИ" / "pk_scheme.json").read_text(encoding="utf-8"))
    assert saved["mode"] == "auto" and saved["detected"]["volumes"] == {}   # итог — в файле проекта


@pytest.mark.parametrize("p82", [{4: BODY, 7: BODY},                                         # скан: титула нет
                                 {1: "Раздел 8. ООС. Книга 2. Приложения. Том 8.2", 7: BODY}])  # титул ПК не называет
def test_a10_books_of_one_pk_second_title_without_pk(tmp_path, monkeypatch, p82):
    """R-A-01: ПК назван в титуле книги 8.1, а у 8.2 титула нет или он ПК не называет — 8.2 не «чужой ПК»."""
    _project(tmp_path, monkeypatch, "КНИГИ-ПК", {
        F("8.1"): {1: "Раздел 8. ООС. Реконструкция. I пусковой комплекс. Книга 1. Том 8.1", 9: BODY}, F("8.2"): p82})
    from pmoos.pipeline import volumes as V
    om = V.oos_volumes("КНИГИ-ПК")
    assert V.pk_of("8.1", "КНИГИ-ПК") == "1" and V.pk_of("8.2", "КНИГИ-ПК") is None
    assert _kept(V, [F("8.1"), F("8.2")], "8.1", om, "КНИГИ-ПК") == [F("8.1"), F("8.2")]
    assert _kept(V, [F("8.1"), F("8.2")], "8.2", om, "КНИГИ-ПК") == [F("8.1"), F("8.2")]
    # R2-01: у части томов ООС ПК есть, у 8.2 нет — подсказка задать его вручную
    assert V.pk_note("КНИГИ-ПК").startswith("у тома 8.2 пусковой комплекс по титулу не определён")


def test_a10_phrase_on_page_two_is_not_a_title(tmp_path, monkeypatch):
    """R-A-01: «Сроки строительства 1 пускового комплекса…» на стр. 2 тома без ПК — не титул: ПК у объекта нет."""
    _project(tmp_path, monkeypatch, "ФРАЗА", {
        F("8.1"): {1: "Раздел 8. ООС. Книга 1. Том 8.1",
                   2: "Сроки строительства 1 пускового комплекса автодороги приняты по ПОС.", 9: BODY},
        F("8.2"): {1: "Раздел 8. ООС. Книга 2. Приложения. Том 8.2", 7: BODY}})
    from pmoos.pipeline import volumes as V
    om = V.oos_volumes("ФРАЗА")
    assert V.pk_scheme("ФРАЗА")["volumes"] == {} and V.pk_note("ФРАЗА") == V.PK_NONE_NOTE
    assert _kept(V, [F("8.1"), F("8.2")], "8.1", om, "ФРАЗА") == [F("8.1"), F("8.2")]


# ───────────── ПК по титулу: формы записи ─────────────
@pytest.mark.parametrize("t1,t2", [
    ("ПЕРЕЧЕНЬ МЕРОПРИЯТИЙ ПО ОХРАНЕ ОКРУЖАЮЩЕЙ СРЕДЫ. I ПУСКОВОЙ КОМПЛЕКС. ТОМ 5.1",
     "ПЕРЕЧЕНЬ МЕРОПРИЯТИЙ ПО ОХРАНЕ ОКРУЖАЮЩЕЙ СРЕДЫ. II ПУСКОВОЙ КОМПЛЕКС. ТОМ 5.2"),         # заглавными
    ("Мероприятия по ООС. Первый пусковой комплекс. Том 5.1",
     "Мероприятия по ООС. Второй пусковой комплекс. Том 5.2"),                                 # словом
    ("Мероприятия по ООС. Пусковой комплекс 1. Том 5.1", "Мероприятия по ООС. Пусковой комплекс 2. Том 5.2"),
    ("Мероприятия по ООС. Пусковой комплекс № 1. Том 5.1", "Мероприятия по ООС. ПК-2. Том 5.2"),
])
def test_a10_two_launch_complexes_title_forms(tmp_path, monkeypatch, t1, t2):
    """R-A-02: заглавные, порядковое слово, «Пусковой комплекс 1» — раньше не распознавались (схема «none», фильтр чужого
    ПК выключался); теперь ПК по титулу, фильтр работает, генерация берёт тот же ПК."""
    _project(tmp_path, monkeypatch, "ДВА-ПК", {F5("5.1"): {1: t1, 9: BODY}, F5("5.2"): {1: t2, 9: BODY}})
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline import section_gen as G
    from pmoos.output import docx_writer as DW
    om = V.oos_volumes("ДВА-ПК")
    assert V.pk_scheme("ДВА-ПК")["volumes"] == {"5.1": "1", "5.2": "2"}
    assert _kept(V, [F5("5.1"), F5("5.2")], "5.2", om, "ДВА-ПК") == [F5("5.2")]
    V.use_project("ДВА-ПК")
    assert G._pk_from_token("5.2", G._valid_pks("ДВА-ПК")) == "2" and DW._own_pk("5.1") == "1"


def test_a10_title_pk_differs_from_volume_number(tmp_path, monkeypatch):
    """R-A-02: титул называет ПК, не совпадающий с последней цифрой номера, — ПК по титулу (раньше схема «none»)."""
    _project(tmp_path, monkeypatch, "НЕ-ТОТ", {F("8.1"): {1: "Часть 2. II пусковой комплекс. Том 8.1", 5: BODY},
                                               F("8.2"): {1: "Часть 1. I пусковой комплекс. Том 8.2", 5: BODY}})
    from pmoos.pipeline import volumes as V
    om = V.oos_volumes("НЕ-ТОТ")
    assert V.pk_of("8.1", "НЕ-ТОТ") == "2" and V.pk_of("8.2", "НЕ-ТОТ") == "1"
    assert _kept(V, [F("8.1"), F("8.2")], "8.1", om, "НЕ-ТОТ") == [F("8.1")]


def test_a10_three_component_books(tmp_path, monkeypatch):
    """R-A-02: тома 6.1.1 / 6.1.2 (I ПК) и 6.2.1 (II ПК) — по номеру были бы ПК 1, 2, 1."""
    F6 = lambda t: f"Раздел ПД №6_ООС_том {t}.pdf"     # noqa: E731
    _project(tmp_path, monkeypatch, "ТРИ", {F6("6.1.1"): {1: "ООС. I пусковой комплекс. Книга 1. Том 6.1.1", 9: BODY},
                                            F6("6.1.2"): {1: "ООС. I пусковой комплекс. Книга 2. Том 6.1.2", 9: BODY},
                                            F6("6.2.1"): {1: "ООС. II пусковой комплекс. Книга 1. Том 6.2.1", 9: BODY}})
    from pmoos.pipeline import volumes as V
    om = V.oos_volumes("ТРИ")
    files = [F6("6.1.1"), F6("6.1.2"), F6("6.2.1")]
    assert _kept(V, files, "6.1.2", om, "ТРИ") == [F6("6.1.1"), F6("6.1.2")]
    assert _kept(V, files, "6.2.1", om, "ТРИ") == [F6("6.2.1")]


def test_a10_title_pks_forms():
    from pmoos.pipeline.volumes import title_pks
    assert title_pks("Часть 1. Книга 2. I пусковой комплекс") == {"1"}
    assert title_pks("Часть 3. III пусковой комплекс") == {"3"}
    assert title_pks("II ПУСКОВОЙ КОМПЛЕКС") == {"2"}
    assert title_pks("2-й пусковой комплекс") == {"2"}
    assert title_pks("Третий пусковой комплекс") == {"3"}
    assert title_pks("Пусковой комплекс № 4") == {"4"} and title_pks("Пусковой комплекс 1.") == {"1"}
    assert title_pks("Пусковой комплекс II") == {"2"}
    assert title_pks("ПК-1") == {"1"} and title_pks("1 ПК") == {"1"}
    assert title_pks("Строительство 1-го пускового комплекса") == {"1"}
    assert title_pks("I и II пусковые комплексы") == {"*"}                     # том на несколько ПК
    assert title_pks("Переустройство железнодорожного переезда на ПК 145-35.") == set()   # пикет
    assert title_pks("Участок ПК 14+50") == set()
    assert title_pks("Сроки строительства 1 пускового комплекса автодороги приняты по ПОС.") == set()
    assert title_pks("Книга 1. Текстовая часть") == set()


# ───────────── ПК по номеру тома не угадывается ─────────────
def test_a10_no_titles_no_last_digit(tmp_path, monkeypatch):
    """Кэша страниц нет / проект не указан — ПК неизвестен (раньше — последняя цифра номера), фильтр ничего не выбрасывает."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import volumes as V
    V._PK_CACHE.clear()
    assert V.pk_of("6.2", "БЕЗ-КЭША") is None and V.pk_of("6.2") is None
    assert not (tmp_path / "projects" / "БЕЗ-КЭША" / "pk_scheme.json").exists()
    hits = [{"id": "a", "payload": {"file": "Раздел ПД №6_ООС_том 6.1.pdf"}}]
    assert V.pk_filter(hits, "2", {"Раздел ПД №6_ООС_том 6.1.pdf"}, "БЕЗ-КЭША") == hits


# ───────────── файл схемы проекта: ручная настройка и ошибки ─────────────
def test_a10_scheme_file_manual_and_broken(tmp_path, monkeypatch, capsys):
    """R-A-09: файл с ошибкой (лишняя запятая, неизвестный режим) не перезаписывается — причина в журнале, ПК по титулам;
    «нет» отключает ПК; «manual» задаёт ПК тома вручную."""
    pp = _project(tmp_path, monkeypatch, "СХЕМА", {F("8.1"): {1: "Книга 1. I пусковой комплекс. Том 8.1", 9: BODY},
                                                   F("8.2"): {1: "Книга 2. Том 8.2", 7: BODY}})
    from pmoos.pipeline import volumes as V
    fp = pp["root"] / "pk_scheme.json"
    for txt in ('{"mode": "by_number",}', '{"mode": "по номеру"}', '{"mode": "auto", "manual": {"8.2": "пять"}}'):
        fp.write_text(txt, encoding="utf-8")
        V._PK_CACHE.clear()
        sc = V.pk_scheme("СХЕМА")
        assert sc["volumes"] == {"8.1": "1"} and sc["problem"]
        assert fp.read_text(encoding="utf-8") == txt                       # ручная настройка не затёрта
        assert "pk_scheme.json" in capsys.readouterr().out                  # причина — в журнале
    fp.write_text('{"mode": "нет"}', encoding="utf-8")
    V._PK_CACHE.clear()
    assert V.pk_scheme("СХЕМА")["volumes"] == {} and V.pk_note("СХЕМА") == V.PK_OFF_NOTE
    assert json.loads(fp.read_text(encoding="utf-8"))["mode"] == "нет"       # режим эксперта сохранён
    fp.write_text('{"mode": "auto", "manual": {"8.2": "I", "8.1": ""}}', encoding="utf-8")
    V._PK_CACHE.clear()
    assert V.pk_scheme("СХЕМА")["volumes"] == {"8.2": "1"}


# ───────────── путь интерфейса: та же схема, что у перепроверки ─────────────
POS1 = "Раздел ПД №5_ПОС3.1_том 5.3.1.2.pdf"        # по титулу I ПК, хотя номер кончается на 2 (как на Опочке)
POS2 = "Раздел ПД №5_ПОС2_том 5.2.2.pdf"


def _pk_project(tmp_path, monkeypatch, name, titled: bool):
    pg = (lambda t: {1: t, 5: "Максимальное количество работающих 82 чел. " + BODY}) if titled else \
        (lambda t: {1: "Проект организации строительства. Том", 5: "Максимальное количество работающих 82 чел. " + BODY})
    pp = _project(tmp_path, monkeypatch, name, {
        F5("5.1"): {1: "ООС. Часть 1. I пусковой комплекс. Том 5.1" if titled else "ООС. Книга 1. Том 5.1", 9: BODY},
        F5("5.2"): {1: "ООС. Часть 2. II пусковой комплекс. Том 5.2" if titled else "ООС. Книга 2. Том 5.2", 9: BODY},
        POS1: pg("ПОС. Часть 1. Книга 2. I пусковой комплекс. Том 5.3.1.2"),
        POS2: pg("ПОС. Часть 2. II пусковой комплекс. Том 5.2.2")}, sections={POS1: "POS", POS2: "POS"})
    pp["root"].joinpath("registry.json").write_text(json.dumps({"indicators": {"workers": {"unit": "чел.", "variants": [
        {"value": "82", "unit": "чел.", "count": 3, "sources": [{"file": POS1, "section": "POS", "loc": "стр. 5"}]},
        {"value": "40", "unit": "чел.", "count": 2, "sources": [{"file": POS2, "section": "POS", "loc": "стр. 5"}]}]}}},
        ensure_ascii=False), encoding="utf-8")
    return pp


@pytest.mark.parametrize("titled", [True, False])
def test_a10_ui_thread_uses_same_scheme_as_reverify(tmp_path, monkeypatch, titled):
    """R-A-04: правка эксперта (_edit_answer) и отметка в интерфейсе (server._recheck_answer_flags) вызывают _reflag в
    потоке запроса — ПК там те же, что в перепроверке. R-A-03: ПОС3.1 «том 5.3.1.2» по титулу — I ПК (по номеру было
    бы 2): его «82 чел.» в томе II ПК — показатель чужого ПК."""
    name = "ПК-ПОТОК" + ("" if titled else "-БЕЗ")
    _pk_project(tmp_path, monkeypatch, name, titled)
    from pmoos.pipeline import volumes as V
    import app.gui.server as S
    texts = {"5.1": BODY, "5.2": BODY}
    mk = lambda: {"number": "1", "status": "accepted", "target_volumes": ["5.2"],      # noqa: E731
                  "remark": "Том 5.2. Уточнить численность работающих.", "edit_location": "Том 5.2, п. 3",
                  "edit_shall": "Максимальная численность работающих 82 чел."}
    a = mk()
    V.use_project(name)
    V._reflag(name, [a], texts)                                         # перепроверка
    V.use_project(None)
    res = {}

    def _ui():                                                           # новый поток запроса, «текущего проекта» нет
        b = mk()
        monkeypatch.setattr(V, "volume_texts", lambda project: texts)
        S._recheck_answer_flags(name, b)
        res["ui"] = b.get("foreign_pk_values") or []
    th = threading.Thread(target=_ui)
    th.start()
    th.join()
    assert res["ui"] == (a.get("foreign_pk_values") or [])
    if titled:
        assert any("ПК 1" in x for x in res["ui"])                     # 82 чел. — показатель I ПК
        rec = V._project_corpus(name)
        assert V._corpus_pks(name, rec) == ["1", "1", "2", "2"]          # ПК фрагментов базы — по титулам
    else:
        assert res["ui"] == []                                           # ПК у объекта нет — пометок нет
