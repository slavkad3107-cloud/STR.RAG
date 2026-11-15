# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки): A-06 (страница PDF и лист в штампе), A-08 (повтор номера таблицы, у чего выноска),
A-09 (выноска у приложения), A-11 (формы адреса: «с. 29», «лист 29», «п. 5.7, 5.8», «Приложение А», «табл. 3.8а»)."""
import pytest

F61 = "Раздел ПД №6_ООС_том 6.1.pdf"


def _stamp(sheet: int) -> str:
    return f"717/14/15-П-1/ООС \nЛист \n \n \n \n \n \n \n{sheet} \nИзм \nКол.уч Лист № док. \nПодп. \nДата \n"


@pytest.fixture
def corpus(monkeypatch):
    from pmoos.pipeline import volumes as V
    pages = {(F61, p): [_stamp(p - 1) + "Текст страницы тома."] for p in range(10, 40)}
    rec = {"pages": pages, "key": "", "tokens": "", "text": ""}
    monkeypatch.setattr(V, "_project_corpus", lambda project: rec if project == "СИНТ" else {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.1": F61})
    return rec


# ───────────── A-06 ─────────────
def test_a06_sheet_offset_only_when_reliable(corpus):
    from pmoos.pipeline import volumes as V
    assert V.sheet_offset("СИНТ", F61) == 1
    assert V.sheet_note("СИНТ", F61, 29) == " (лист 28)"
    assert V.volume_sheet_offsets("СИНТ") == {"6.1": 1}
    # мало страниц со штампом / разнобой — сдвига нет
    corpus["pages"] = {(F61, p): [_stamp(p - (1 if p % 2 else 3))] for p in range(10, 40)}
    corpus.pop("_sheet_offset", None)
    assert V.sheet_offset("СИНТ", F61) is None and V.sheet_note("СИНТ", F61, 29) == ""
    corpus["pages"] = {(F61, p): [_stamp(p - 1)] for p in range(10, 15)}
    corpus.pop("_sheet_offset", None)
    assert V.sheet_offset("СИНТ", F61) is None


def test_a06_remark_sheet_converted_to_pdf_page():
    """«лист 63» замечания = стр. 64 при сдвиге 1; «где править» — стр. 64 → совпадает, стр. 90 → причина."""
    from pmoos.pipeline import volumes as V
    a = {"remark": "Уточнить расчёт. Том 6.1, лист 63.", "edit_location": "Том 6.1 (стр. 64)", "target_volumes": ["6.1"]}
    assert V.location_check(a, {}, {"6.1": 1}) == ""
    b = dict(a, edit_location="Том 6.1 (стр. 90)")
    why = V.location_check(b, {}, {"6.1": 1})
    assert "не та страница, что в замечании (лист 63 = стр. 64)" in why
    assert V.location_check(b, {}) == ""                             # сдвиг неизвестен — лист не сверяется


def test_a06_headers_explain_pages():
    from pmoos.output import answers_table as AT
    from pmoos.output.docx_writer import _page_note
    assert "номер страницы PDF-файла" in AT.LEGEND and "не номер листа в штампе" in AT.LEGEND
    assert _page_note().startswith("«стр. N» — номер страницы PDF-файла")


# ───────────── A-11 ─────────────
def test_a11_address_forms():
    from pmoos.pipeline import volumes as V
    r = V.address_refs("п. 5.7, 5.8; с. 29; лист 63")
    assert r["items"] == {"5.7", "5.8"} and r["pages"] == {29} and r["sheets"] == {63}
    assert V.address_refs("пп. 3.1 и 3.2")["items"] == {"3.1", "3.2"}
    assert V.address_refs("подпункт 3.3.1")["items"] == {"3.3.1"}
    assert V.address_refs("Приложение А; прил. Б.1")["apps"] == {"А", "Б.1"}
    assert V.address_refs("Приложения В соответствии с заданием")["apps"] == set()
    assert V.address_refs("табл. 3.8а")["tables"] == {"3.8а"}
    assert V.address_refs("таблице 3.8Описание")["tables"] == {"3.8"}
    assert "sheets" not in V.address_refs("п. 3.1 (стр. 29)")       # прежний вид результата, если листа нет
    assert V.location_from_remark("Том 6.1, приложение А; таблица 3.8а") == "табл. 3.8а; приложение А"


def test_a11_letter_appendix_ranges_only_without_numeric():
    from pmoos.pipeline.volumes import appendix_ranges
    let = [{"page": 50, "text": "Приложение А\nРасчет выбросов"}, {"page": 60, "text": "Приложение Б\nРасчет шума"},
           {"page": 70, "text": "конец"}]
    assert appendix_ranges(let) == {"А": (50, 59), "Б": (60, 70)}
    mixed = [{"page": 50, "text": "Приложение 4.2\nПараметры"}, {"page": 55, "text": "Приложение А к протоколу"},
             {"page": 70, "text": "Приложение 4.3\nРасчет"}]
    assert appendix_ranges(mixed) == {"4.2": (50, 69), "4.3": (70, 70)}   # вложенный документ не рвёт приложение 4.2


# ───────────── A-08, A-09: выноска PDF ─────────────
class _Doc:
    def __init__(self, n):
        self.page_count = n


def _lines(pages: dict[int, list[str]], n: int):
    return [[(t, (10, 10 + 20 * i, 200, 20 + 20 * i)) for i, t in enumerate(pages.get(p, ["текст страницы"]))]
            for p in range(n)]


def test_a09_location_at_appendix_heading():
    from pmoos.output import pdf_patch as PP
    lines = _lines({9: ["Приложения", "Приложение 4.1. Справка ЦГМС"], 12: ["Приложение 4.2", "Параметры источников"]}, 20)
    got = PP.find_location(_Doc(20), "Том 6.1, Приложение 4.2, Таблица параметров источников выбросов", lines)
    assert got[0] == 12 and got[2] == "приложение 4.2"


def test_a08_repeated_table_number_picks_table_in_named_item():
    from pmoos.output import pdf_patch as PP
    lines = _lines({5: ["5.1. Виды и количество отходов в период реконструкции"],
                    8: ["Таблица 5.11. Лом кирпичной кладки от сноса"],
                    9: ["5.3. Характеристика временного накопления отходов"],
                    11: ["1 Земли населенных пунктов и прочие"],
                    12: ["Таблица 5.11. Характеристика мест временного накопления"],
                    15: ["5.4. Мониторинг окружающей среды"]}, 20)
    got = PP.find_location(_Doc(20), "Том 6.2, п. 5.1, п. 5.2, п. 5.3, Таблица 5.11", lines)
    assert got[0] == 12 and got[2] == "таблица 5.11 (в томе их 2 — выбрана в п. 5.3)"
    got = PP.find_location(_Doc(20), "Том 6.2, Таблица 5.11", lines)
    assert got[0] == 8 and "выбрана первая (стр. 9), проверьте" in got[2]
    one = _lines({8: ["Таблица 3.8. Описание расчетной точки"]}, 20)
    assert PP.find_location(_Doc(20), "Том 6.1, Таблица 3.8", one)[2] == "таблица 3.8"   # одна — как раньше


def test_a08_manual_note_says_what_the_note_is_at():
    from pmoos.output.docx_writer import _pdf_label_note
    assert _pdf_label_note("таблица 5.11") == "выноска у таблицы 5.11"
    assert _pdf_label_note("п. 4.3") == "выноска у п. 4.3"
    assert _pdf_label_note("приложение 4.2") == "выноска у приложения 4.2"
    assert _pdf_label_note(None) == "выноска у пункта"                 # отчёт PDF прежней версии
