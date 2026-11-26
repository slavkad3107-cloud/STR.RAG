# -*- coding: utf-8 -*-
"""v0.63, линза A (ссылки): пусковой комплекс тома, чей титул — скан.

Распознанный (OCR) текст первых страниц лежит в базе как обычный текст страницы — он и читается. Но распознавание
(Tesseract, rus+eng — как у индексатора) на настоящих титулах томов Опочки читает римские «II» и «III» как русские «П» и
«Ш»: «Часть 2. П пусковой комплекс», «Книга 3. Ш пусковой комплекс» (30 томов из 48; «I» — верно; неверного ПК не было).
Ниже — дословные строки распознавания настоящих титулов (A_ссылки\\v063\\o01_ocr_cache.json)."""
import json
import pickle

import pytest

OCR_HEAD = ("ООО “Научно-исследовательский и MAD «бок Conmtereptypee\nпроектно-изыскательский институт кис Ne 3010183\n\n"
            "Регистрационный номер в государственном реестре\nсаморегулируемых организаций\nСРО-И-028-13052010\n\n"
            "Заказчик: Государственный комитет Псковской области по транспорту.\n\nПРОЕКТНАЯ ДОКУМЕНТАЦИЯ\n\n")


def _title(body: str, tom: str) -> str:
    return OCR_HEAD + body + f"\n\n717/14/15-П-2/ПОС1\n\nТом {tom}\n"


@pytest.mark.parametrize("line,pk", [
    ("Часть 2. П пусковой комплекс", "2"),
    ("Часть 3. Ш пусковой комплекс", "3"),
    ("Книга 2. П пусковой комплекс", "2"),
    ("Книга 3. Ш пусковой комплекс", "3"),
    ("Часть 1. Книга 1. I пусковой комплекс.", "1"),
    ("Переустройство железнодорожного переезда на ПК 145-35. Ш пусковой комплекс", "3"),
    ("Мероприятия по охране окружающей среды (П пусковой комплекс)", "2"),
])
def test_ocr_title_roman_numerals(line, pk):
    from pmoos.pipeline import volumes as V
    page = _title("Раздел 5. Проект организации строительства\n\n" + line, "5.1.2")
    assert V._is_title_page(page)
    assert V._title_pk_of({1: page}) == (pk, 1)


def test_ocr_letters_only_on_title_page_and_only_as_separate_capital():
    """«П» / «Ш» читаются как II / III только на титульной странице, отдельной заглавной буквой прямо перед «пусковой
    комплекс» в именительном падеже; в тексте тома, в списке состава проекта и в других падежах — нет."""
    from pmoos.pipeline import volumes as V
    assert V.title_pks("Часть 2. П пусковой комплекс") == set()                        # не титульная страница
    assert V.title_pks("Часть 2. П пусковой комплекс", title_page=True) == {"2"}
    for s in ("работы по п пусковой комплекс", "Объёмы П пускового комплекса", "ППО пусковой комплекс",
              "СП пусковой комплекс", "Ш. пусковой комплекс", "П  пусковые комплексы"):
        assert V.title_pks(s, title_page=True) <= {"*"}, s
    # состав проекта (все три ПК на странице) — не титул: ПК не берётся
    lst = _title("717/14/15-П-/ППО Часть 1. I пусковой комплекс _\n717/14/15-П-2ЛПО Часть 2. П пусковой комплекс _\n"
                 "717/14/15-П-ЗЛШО Часть 3. Ш пусковой комплекс _", "2.2")
    assert V.title_pks(lst, title_page=True) == {"1", "2", "3"} and V._title_pk_of({1: lst}) == (None, None)
    body = "Изм. Кол.уч Лист №док Подп. Дата\nЧасть 2. П пусковой комплекс\nТом 5.1.2"
    assert V._title_pk_of({2: body}) == (None, None)                                   # лист текста со штампом


def test_scanned_titles_give_pk_scheme_from_ocr_text(tmp_path, monkeypatch):
    """Объект, у которого титулы томов — сканы: распознанный текст титулов в базе → ПК томов определяются (II и III —
    по «П» и «Ш»); том, у которого распознанного текста титула нет, — как раньше: ПК нет и предупреждение."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.pipeline import volumes as V
    name = "СКАНЫ"
    body = "Текст раздела с описанием мероприятий по охране окружающей среды, достаточно длинный для страницы тома."
    files = {
        "Раздел ПД №6_ООС_том 6.1.pdf": {1: _title("Часть 1. I пусковой комплекс", "6.1"), 9: body},
        "Раздел ПД №6_ООС_том 6.2.pdf": {1: _title("Часть 2. П пусковой комплекс", "6.2"), 9: body},
        "Раздел ПД №6_ООС_том 6.3.pdf": {1: _title("Часть 3. Ш пусковой комплекс", "6.3"), 9: body},
        "Раздел ПД №6_ООС_том 6.4.pdf": {5: body},                                     # титул — скан без текста
    }
    pp = project_paths(name)
    pp["index_state"].write_text(json.dumps({"files": {f: {"section": "OOS"} for f in files}}, ensure_ascii=False),
                                 encoding="utf-8")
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
    try:
        sc = V.pk_scheme(name)
        assert sc["volumes"] == {"6.1": "1", "6.2": "2", "6.3": "3"}
        assert sc["note"].startswith("у тома 6.4 пусковой комплекс по титулу не определён")
        hits = [{"id": f, "payload": {"file": f}} for f in files]
        kept = [h["id"] for h in V.pk_filter(hits, V.pk_of("6.2", name), set(files), name)]
        assert kept == ["Раздел ПД №6_ООС_том 6.2.pdf", "Раздел ПД №6_ООС_том 6.4.pdf"]   # чужие ПК убраны, том без ПК — нет
    finally:
        V.use_project(None)
