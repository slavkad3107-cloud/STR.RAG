"""Проверка предмета ответа и уместности показателей на учебных данных."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from pmoos.output import answer_topic as topic, noise_request as nr, source_page
from pmoos.output.answer_pending import pending_reason
from pmoos.output.docx_writer import _require_volume_answers
from pmoos.pipeline import block1_answers as block, volumes

BAD = "Выполнен перерасчёт выбросов загрязняющих веществ."
NOISE = "Пояснить результаты расчёта шума."
JOINT = ("Совместная работа машин, нумерация таблиц результатов. "
         "Том 4.2, п.1 (лист 17; табл.2.7, табл.2.8).")
WATER = "Обосновать очистку поверхностного стока от взвешенных веществ."
BOOK = "Раздел/ООС_Том 4.2.pdf"


def card(text=BAD, remark=NOISE, **values):
    return dict(number="7", answer=text, remark=remark, status="accepted", target_volumes=["4.2"], **values)


@pytest.mark.parametrize("text", [
    BAD, "Пересчитаны выбросы.", "Выбросы загрязняющих веществ определены расчётом.",
    "Выбросы требуют перерасчёта.", "Выбросы загрязняющих веществ пересчитаны.",
    "Расчёт шума не изменён, а выбросы пересчитаны.", "Вместо расчёта шума " + BAD,
    "Шум пересматривать не требуется, " + BAD, "Были упомянуты выбросы. " + BAD,
    "Выполнен перерасчёт выбросов без изменения графика работы машин.",
])
def test_action_blocks_old_and_new(text):
    row = card(text)
    old = deepcopy(row)
    why = topic.reason(row)
    assert "выброс" in why.lower() and "Ответ" in why
    assert "выброс" in pending_reason(row).lower()
    with pytest.raises(ValueError, match="Ответ"):
        _require_volume_answers([row])
    assert old == row


@pytest.mark.parametrize("text", [
    "Расчёт выбросов не требуется.", "Расчёт выбросов не выполнен.",
    "В расчёт выбросов изменения не внесены.", "Расчёт выбросов к вопросу отношения не имеет.",
    "Взяли график из расчёта выбросов.", "График совпадает с графиком для расчёта выбросов.",
    "Вопрос о шуме, в старой редакции стояло «Состав уточнён; " + BAD + "»",
    "Общие характеристики для расчёта шума и выбросов приведены в приложении.",
    "Уровни звука рассчитаны по данным расчёта выбросов.",
    "Для проверки шума использован перечень механизмов из перерасчёта выбросов.",
])
def test_reference_does_not_block(text):
    assert not topic.reason(card(text))


def test_present_field_not_old_draft():
    assert not topic.reason(card(remark="Сверить шум и выбросы."))
    assert topic.reason(card(remark=NOISE + " Пересчёт выбросов не требуется."))
    assert not topic.reason(card(remark=NOISE + " Пересчёт выбросов не требуется, но подтвердить массу выбросов."))
    assert not topic.reason(card(user_answer="Уровни звука представлены."))
    assert not topic.reason(card("ПРАВКА НЕ ЗАВЕРШЕНА. " + BAD + " Черновик ответа: Уровни звука проверены."))
    row = card("Пояснение.", missing_data="Данные для пересчёта выбросов.", calc_task=BAD)
    assert [(h["field"], h["required"]) for h in topic.findings(row)] == [
        ("missing_data", True), ("calc_task", False)]
    row["missing_data"] = "Данные для перерасчёта выбросов."
    assert topic.findings(row)[0]["required"]
    row["missing_data"] = "Данные для расчёта выбросов."
    assert topic.findings(row)[0]["required"]
    assert "перерасчёт" in topic.findings(card("Были выбросы. " + BAD))[0]["quote"]


def test_volume_and_context():
    phrase = "Фактор химического загрязнения атмосферного воздуха"
    row = card("Проверен объём корчевания пней.", WATER,
               volume_edits={"4.2": dict(edit_was=phrase, edit_shall=phrase + " проверен.")})
    assert [(h["field"], h["volume"], h["required"]) for h in topic.findings(row)] == [
        ("answer", "", True), ("edit_shall", "4.2", True), ("edit_was", "4.2", False)]
    row["user_answer"] = "Корчевание пней не связано с очисткой стока."
    row["no_change"] = True
    assert not topic.reason(row)


@pytest.mark.parametrize("remark", ["Проверить буквенную нумерацию приложений.",
                                    "Уточнить количество осадка от мойки колёс."])
def test_possible_useful_data(remark):
    row = card("Длина дороги увеличилась.", remark)
    assert topic.findings(row) and not topic.reason(row)
    assert not topic.findings(card("Длина дороги увеличилась.", remark + " Привести длину дороги."))


@pytest.mark.parametrize("defect", ["", "copy", "changed", "different", "repeat", "missing", "air", "late", "part"])
def test_evidence_from_current_book(monkeypatch, defect):
    row = card(remark=JOINT)
    book = dict(book="abc", file=BOOK, sha256="d" * 64, target=True, copy=defect == "copy",
                relation="other" if defect == "different" else "same")
    tables = [dict(title="Шум при совместной работе техники", number=n, repeated=False, page=p)
              for n, p in (("2.7", 18), ("2.8", 19))]
    if defect == "missing":
        tables.pop()
    elif defect == "repeat":
        tables[1]["repeated"] = True
    elif defect == "air":
        tables[1]["title"] += " и химическое загрязнение воздуха"
    elif defect == "part":
        tables[1]["partial_title"] = True
    monkeypatch.setattr(nr.source_books, "catalog", lambda *_: dict(books=[book]))
    snapshots = iter([[book], [] if defect == "late" else [book]])
    monkeypatch.setattr(nr.source_books, "_snapshot", lambda *_: (next(snapshots), {}, {}, {}))
    monkeypatch.setattr(nr.issue_sources, "_index", lambda *_: (None, None, {BOOK: {}}))
    monkeypatch.setattr(nr.issue_sources, "_document", lambda *_: None)
    monkeypatch.setattr(nr.book_tables, "hints", lambda *_: dict(tables=tables))

    def read(project, name, sha, page, navigation):
        assert name == BOOK and sha == book["sha256"]
        if defect == "changed":
            raise ValueError("Книга изменена")
        return {"navigation": navigation(25, b"")}

    monkeypatch.setattr(source_page, "read_page", read)
    assert not topic.reason(row) and topic.findings(row)
    assert ("PDF 18, 19" in topic.reason(row, "Учебный")) == (not defect)


@pytest.mark.parametrize("text, key", [
    ("Продолжительность работы экскаватора", ""), ("Площадь участка мойки", ""),
    ("Число рабочих суток мойки", ""), ("Количество работающих насосов", ""),
    ("Пусковой комплекс, проверить обозначения", ""), ("Протяжённость реки", ""),
    ("Протяжённость рассматриваемого участка реконструкции автодороги", "length_route"),
    ("Длина участка дороги", "length_route"), ("Численность работающих на строительстве", "workers"),
    ("Сколько человек занято на строительстве?", "workers"), ("Численность — 52 чел.", "workers"),
    ("Площадь участка отвода", "area_plot"), ("Отходы и срок строительства", "duration"),
])
def test_topic_key(text, key):
    assert block._indicators(text) == ({key} if key else set())


def test_independent_complexes_and_conflicts(monkeypatch):
    books = {"4.1": "A", "4.2": "B", "4.3": "C"}
    monkeypatch.setattr(volumes, "pk_of", lambda t, _: {"4.1": "1", "4.2": "2", "4.3": "3"}.get(t))
    rows = {pk: dict(length_route=dict(value=pk, file="Основной", unit="км", loc="лист 1",
                                        alts=[dict(value="4", unit="км", file="Вариант")]),
                     workers=dict(value=200, file="Состав", unit="чел", loc="лист 2"))
            for pk in "123"}
    old = deepcopy(rows)
    text = block._answer_passport("П", rows, {"length_route"}, ["4.1", "4.3"], books)
    assert "ПК 1 " in text and "ПК 3 " in text and "ПК 2 " not in text and "Состав" not in text
    assert text.count("РАСХОЖДЕНИЕ") == 2 and text.count("Вариант") == 2 and old == rows
    assert not block._answer_passport("П", rows, set(), ["4.1"], books)
    assert not block._answer_passport("П", rows, {"length_route"}, ["4.7"], books)


def test_numeric_sheet_is_not_a_second_passport():
    part = SimpleNamespace(text="Численность 120 чел. Срок строительства 15 месяцев. Расход воды 5 м³/ч.",
                           address={"file": "Расчёт", "loc": "лист 9"})
    view = block._data_sheet([(2, part)], "", fields=set())
    assert "120" not in view and "15" not in view and "5 м³/ч" in view and "лист 9" in view
    for short in ("Численность | 65 чел.", "Численность 120 человек", "Протяжённость 6,2 км",
                  "Срок работ 10 мес."):
        assert not list(block._sheet_fragments(short, set()))
    assert list(block._sheet_fragments("Шум 68 дБА | Численность рабочих 56 чел.", set())) == ["Шум 68 дБА"]


def test_versions_return_after_answer_editor_refresh(tmp_path):
    import runpy
    from pathlib import Path
    ui = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))
    result = ui["_run"](tmp_path, r"""
    P="Объект А";
    const pending=[],box=$("verBox");
    api=async name=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
    window._ansEpoch=2;
    const one=loadVersions();
    window._ansEpoch++; // После сохранения пришёл ответ о закрытии черновика.
    pending[0].resolve({groups:[{multi:false}]});await one;
    out.single=box.textContent;
    const two=loadVersions();
    window._ansEpoch++;
    pending[1].reject(new Error("Проверьте редакцию"));await two;
    out.failed=box.textContent;
    const three=loadVersions();
    P="Объект Б";resetAnswerView();P="Объект А";
    box.textContent="Новый выбор";
    pending[2].resolve({groups:[]});await three;
    out.reset=box.textContent;
    """)
    assert "томов: 1" in result["single"]
    assert result["failed"] == "Проверьте редакцию"
    assert result["reset"] == "Новый выбор"
