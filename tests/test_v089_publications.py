"""Год издания, место в документе и год события не взаимозаменяемы."""
import pytest

from pmoos.pipeline.source_context import _measures, _value_text, check_values
from pmoos.pipeline.source_dates import check_dates
from pmoos.pipeline.source_publications import mask_note_numbers


BOOK = ("«Рекомендации по учету требований по охране окружающей среды при проектировании "
        "автомобильных дорог и мостовых переходов», Москва, 1995 г., табл.4.4.1, примечание 1.")
QUESTION = "Требуется пересчёт по " + BOOK.replace("Рекомендации ", "Рекомендациями ")
MANUAL = ("«Методического пособия по расчету, нормированию и контролю загрязняющих веществ "
          "в атмосферный воздух», С.-Петербург, НИИ Атмосфера, 2012 г. Том 6.2, приложение 4.3.")


def issues(claim, snippet, remark=QUESTION, **flags):
    return check_values([dict(file="Книга.pdf", loc="стр. 1", snippet=snippet, **flags)],
                        claim, "", "", {}, remark=remark)


@pytest.mark.parametrize("year", ["1995", "1995 г.", "1995г.", "1995 года"])
def test_origin_and_content_are_different(year):
    claim = BOOK.replace("1995 г.", year)
    problems = issues(claim, "Установлен 1 насос. Письмо от 14.03.1995.")
    assert len(problems) == 1
    msg = problems[0]
    assert "В замечании" in msg and "1995" in msg and "таблица 4.4.1" in msg and "примечание 1" in msg
    assert "выдержку" in msg and "события" not in msg and "значения 1" not in msg
    assert not list(_measures(_value_text(BOOK)))
    assert not check_dates([BOOK], claim)


@pytest.mark.parametrize("before,after", [
    ("1995", "1996"), ("мостовых переходов", "трубопроводов"),
    ("4.4.1", "4.4.2"), ("примечание 1", "примечание 2")])
def test_one_detail_changes_whole_reference(before, after):
    claim = BOOK.replace(before, after)
    msg = " ".join(issues(claim, BOOK + "\n2 насоса. Письмо от 14.03.1996."))
    assert "Сверьте" in msg and "выберите выдержку из самого издания" not in msg


@pytest.mark.parametrize("flag", [
    {"verified": False}, {"source_conflict": True}, {"inactive": True}, {"error": "пусто"},
    {"status": "deleted"}, {"status": "skipped"}])
def test_inactive_or_broken_record_does_not_confirm_year(flag):
    assert issues(BOOK, BOOK, **flag)


def test_no_combining_unrelated_documents():
    claim = BOOK
    name = BOOK.split("табл.")[0]
    assert check_dates([name, "табл. 4.4.1, примечание 1."], claim)
    assert check_dates([name + "Другой текст. Табл. 4.4.1, примечание 1."], claim)
    assert check_dates([name + " | Табл. 4.4.1, примечание 1."], claim)
    assert check_dates(["Справка от 14.03.1995"], "М., 1995, таблица 4.4.1")


@pytest.mark.parametrize("title", [MANUAL, MANUAL.replace("контролю ", "контролю выбросов ")])
def test_foreign_volume_with_and_without_suffix(title):
    claim = title.replace("2012 г. Том 6.2", "2012, Том 6.1")
    message = " ".join(issues(claim, "Указано в письме от 12.02.2012", remark=MANUAL))
    assert "том 6.1" in message and "том 6.2" in message and "приложение 4.3" in message
    assert "год по выдержке" not in message
    assert not check_dates([MANUAL], MANUAL)


@pytest.mark.parametrize("text", ["Примечание 1 л/с.", "Примечание 1,5 м.", "Примечание 1 мг/л.",
                                  "Примечание 1 200 м.", "Примечание 1.2.3", "Примечание 1–3"])
def test_do_not_hide_measurements(text):
    assert mask_note_numbers(text) == text


@pytest.mark.parametrize("claim,wrong", [
    ("Изыскания проведены в 1995 году.", BOOK),
    ("Изыскания завершены 14.03.1995.", "Письмо от 14.03.1995 № НТ-11"),
    ("Работы начаты в 1995 году.", "Работы завершены в 1995 году."),
    ("Работы начаты в 1995 году.", "Изыскания проведены в 1995 г."),
    ("Работы начаты в 1995 году.", "Закон от 12.03.1995."),
    ("Письмо от 14.03.1995 №34", "Письмо №33 от 14.03.1995"),
    ("Заключение от 14.03.1995", "Закон от 14.03.1995"),
    ("Запрос №3 от 14.03.1995", "Письмо №3 от 14.03.1995"),
    ("Измерения проведены в 1995 году.", "ГОСТ 1234-1995"),
])
def test_events_and_dates_stay_together(claim, wrong):
    assert check_dates([wrong], claim)
    assert not check_dates([claim], claim)


def test_no_duplicate_full_date_and_year_or_loss_of_calendar_checks():
    assert len(check_dates([], "Справка от 4 декабря 2025 года №7795.")) == 1
    correct = "Справка №7795 от 04.12.2025."
    assert not check_dates([correct], "Справка от 4 декабря 2025 года №7795.")
    assert check_dates([correct], "Справка №7794 от 04.12.2025.")
    assert check_dates(["Письмо от 31.02.2025."], "Письмо от 31.02.2025.")


def test_issue_year_and_event_year_in_same_answer():
    assert check_dates([BOOK], BOOK + " Работы начаты в 1995 году.")
    assert check_dates(["Работы начаты в 1995 году."], BOOK + " Работы начаты в 1995 году.")
    assert not check_dates([BOOK, "Работы начаты в 1995 г."], BOOK + " Работы начаты в 1995 году.")


@pytest.mark.parametrize("prefix", ["", BOOK + " "])
def test_rain_and_melt_are_not_substitutes(prefix):
    rain = "Взвешенные вещества в дождевом стоке 1620 мг/л."
    melt = "Взвешенные вещества в талом стоке 1620 мг/л."
    messages = " ".join(issues(prefix + rain, melt))
    assert "дождевой сток" in messages and "талый сток" in messages and "1620" in messages
    assert not issues(rain, rain)
    assert not issues(melt, melt)


def test_different_pollutants_are_not_conflicting_values_of_one_parameter():
    sentence = "В дождевом стоке взвешенные вещества 1000 мг/л, нефтепродукты 20 мг/л."
    assert not issues(sentence, sentence)
    assert issues("В дождевом стоке нефтепродукты 1000 мг/л.", sentence)
    assert issues("1620 мг/л в дождевом стоке.", "В талом стоке 1620 мг/л.")
    assert issues("В талом стоке 1620 мг/л.", "1620 мг/л в дождевом стоке.")



@pytest.mark.parametrize("line", [
    "Таблица 4.4.1, примечание 2.", "Согласно примечанию 2 к таблице 4.4.1.",
    "Таблица 4.4.1, прим. 2.", BOOK[:-1] + ", примечание 2.",
])
def test_incomplete_or_repeated_note_cannot_be_confirmed_by_matching_count(line):
    msg = " ".join(issues(line, BOOK + "\n2 насоса."))
    assert "примечание 2" in msg


def test_short_reference_supported_by_excerpt_only():
    short = "Таблица 4.4.1, примечание 1."
    assert not issues(short, BOOK)
    assert issues(short, "1 насос.")
    assert issues(short, BOOK.replace("1995", "1997"))
    assert issues(short, BOOK.replace("мостовых переходов", "трубопроводов"))


def test_wrong_edition_cannot_override_remark_even_with_a_citation():
    other = BOOK.replace("1995", "1996")
    assert "замечанием" in " ".join(issues(other, other))


@pytest.mark.parametrize("old,new", [("Москва", "Санкт-Петербург"), ("мостовых переходов", "трубопроводов")])
def test_wrong_city_or_title_never_overrides_question(old, new):
    other = BOOK.replace(old, new)
    assert issues(other, other)
    assert issues(other, BOOK)
    assert not check_dates([BOOK], BOOK.replace("Москва", "М."))


@pytest.mark.parametrize("detail", ["Казань", "Псков", "ООО Другое издательство", "Москва, Минприроды"])
def test_added_publication_details_require_evidence(detail):
    claim = BOOK.replace("Москва", detail)
    assert check_dates([BOOK], claim)
    assert issues(claim, claim)
    assert not check_dates([claim], claim)
    assert not check_dates([MANUAL], MANUAL.replace("С.-Петербург", "СПб."))


@pytest.mark.parametrize("source,claim", [
    ("Запрос № АК-41 от 04.12.2025.", "Справка №7795 датирована 04.12.2025."),
    ("Запрос № АК-41 от 04.12.2025.", "Справка №7795, 04.12.2025."),
    ("Запрос о выдаче справки №7795 от 04.12.2025.", "Справка №7795 от 04.12.2025."),
    ("Справка от 14.03.1995 № НТ-11.", "14.03.1995 завершены изыскания."),
    ("Изыскания начаты в 2025 году.", "В 2025 году завершены изыскания."),
    ("Начало работ 12.06.2025.", "Окончание работ 12.06.2025."),
    ("Запрос на справку №7795 от 04.12.2025.", "Справка №7795 от 04.12.2025."),
    ("Запрос №7795 от 04.12.2025.", "Справка №7795 (04.12.2025)."),
    ("Акт №7795 от 04.12.2025.", "Распоряжение Правительства РФ от 04.12.2025 №7795."),
])
def test_short_forms_and_reordered_dates(source, claim):
    assert check_dates([source], claim)
    assert not check_dates([claim], claim)
