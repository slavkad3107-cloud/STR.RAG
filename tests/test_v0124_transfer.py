"""Перенос между двумя разными формами, без подключения к базе или к УПРЗА."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import uprza_emissions as emissions, uprza_transfer as transfer

helper = runpy.run_path(str(Path(__file__).with_name("test_v0123_emissions.py")))
STAMP = "ТЕСТ-2/ООС \nЛист 10 \n"
TITLE = (STAMP + "УПРЗА «ЭКОЛОГ» \nПредприятие: 13, Тестовая дорога 2 этап \nГород: 18 \n"
         "ВИД: 1, Строительство \nВР: 1, Новый вариант")
WELD = (STAMP + "Расчет произведен программой «Сварка» \nПлощадка: 1 \nЦех: 1 \nВариант: 6123 \n"
        "Название источника выбросов: №1 Город \nОперация: №1 сварка \nРезультаты расчетов \n"
        "Код \nНазвание вещества \nБез учета очистки \nОчистка (η1) \nС учетом очистки \n"
        "г/с \nт/год \n% \nг/с \nт/год \n0123 \nЖелеза оксид \n"
        "0.0012345 \n0.000456 \n0.00 \n0.0012345 \n0.000456 \nРасчетные формулы")
HEAD = (helper['HEADER'] + helper['ROW'].replace("Дорога", "Сварочные работы") + helper['TAIL']
        + "\nF\nЛето\nЗима\nCm/ПДК\nXm\nUm\nCm/ПДК\nXm\nUm\n")
VALUES = ['0,0012345', '456,000000', '1', '0,00', '1,00', '0,50', '0,00', '0,00', '0,00']
PARAMS = HEAD + "0123\nЖелеза оксид\n" + "\n".join(VALUES)
STAT = ("Вещество: 0123 \nЖелеза оксид \n№ пл. № цех. № ист. Тип F Макс. выброс (г/с) "
        "Валовый выброс (т/г) Средний выброс (г/с) \n0 0 6123 3 1 0,0012345 456,000000 0,0000000 \n"
        "Итого: 0,0012345 456,000000 0")
SUMMARY = STAMP + "Выбросы источников по веществам\n" + STAT
PAGES = {1: WELD, 5: TITLE, 6: PARAMS, 9: TITLE, 10: SUMMARY}


def units(pages):
    return [(n, v, False, f"стр. {n}") for n, v in pages.items()]


def check(changes=None):
    return transfer.check_document(units({**PAGES, **(changes or {})}))


def test_discrepancy_with_printed_values_and_independent_addresses():
    report = check()
    assert report['checked'] == 1 and not report['reasons']
    row, = report['issues']
    assert (row['source'], row['code']) == ('6123', '0123')
    assert (row['calculation_page'], row['parameter_page'], row['summary_page']) == (1, 6, 10)
    assert (row['rate'], row['calculated'], row['reported']) == ('0.0012345', '0.000456', '456,000000')
    message = '\n'.join(transfer.notices({"ООС.pdf": report}))
    for part in ('0,000456 т/год', '456,000000 т/г', 'PDF 1 ', 'PDF 6 ', 'PDF 10 ', '1/1', '0/0'):
        assert part in message


def test_same_numbers_and_different_separators():
    r = check({n: PAGES[n].replace('456,000000', '0,000456') for n in (6, 10)})
    assert r['checked'] == 1 and not r['issues']
    assert r['compared'][0]['summary_page'] == 10


def test_with_cleaning_use_right_columns():
    primary = WELD.replace("0.0012345 \n0.000456 \n0.00 ", "0.0024690 \n0.000912 \n50.00 ")
    assert check({1: primary})['issues'][0]['calculated'] == '0.000456'
    assert not check({1: primary, 6: PARAMS.replace("0,0012345", "0,0024690")})['checked']


@pytest.mark.parametrize('i', range(9))
def test_lost_cell_cannot_consume_next_substance_code(i):
    cells = VALUES.copy()
    cells.pop(i)
    text = HEAD + '0123\nЖелеза оксид\n' + '\n'.join(cells + ['0143', 'Марганец'] + VALUES)
    r = check({6: text})
    assert not r['checked'] and r['reasons']


@pytest.mark.parametrize('n,a,b', [
    (1, 'ТЕСТ-2', 'ТЕСТ-3'), (5, 'ТЕСТ-2', 'ТЕСТ-1'),
    (1, 'Расчетные формулы', 'Заголовок'), (1, 'Вариант: 6123', 'Вариант: 6223'),
    (1, 'Название вещества', 'Название материала'), (1, '0123', '0124'),
    (1, 'Железа оксид', 'Другое вещество'), (1, 'сварка', 'резка'),
    (1, 'т/год', 'кг/год'), (1, 'С учетом', 'Без учета'), (1, '0.00 \n', '150.00 \n'),
    (1, '0.00 \n', '100.00 \n'), (1, '0.00 \n', '-5.00 \n'),
    (6, 'Сварочные работы', 'Сварочные работы и резка'), (6, '0,0012345', '0,0012346'),
    (6, '456,000000', '-456,000000'), (6, '456,000000', '456e1'), (6, '456,000000', '—'),
    (6, 'Выброс, (т/г)', 'Выброс, (кг/г)'), (6, 'Железа оксид', 'Кобальта оксид'),
    (6, '№ ист.', '№ строки'), (6, 'Высота ист. (м)', 'Высота ист. (см)'),
    (5, 'Строительство', 'Эксплуатация 2045'), (5, 'ВИД:', 'Примечание: ВИД:'),
    (5, 'ВР:', 'ВР: 5, Текст ВР:'), (5, 'УПРЗА', 'Отчет'), (5, 'Предприятие:', 'Организация:'),
])
def test_do_not_guess(n, a, b):
    assert a in PAGES[n]
    r = check({n: PAGES[n].replace(a, b)})
    assert r['reasons'] and not r['issues'] and not r['checked']


@pytest.mark.parametrize('n', [1, 5, 6])
def test_absent_or_ambiguous_sheet(n):
    rows = units(PAGES)
    for probe in ([x for x in rows if x[0] != n], rows + units({n: PAGES[n]})):
        r = transfer.check_document(probe)
        assert not r['checked'] and not r['issues'] and r['reasons']


@pytest.mark.parametrize('n,a,b', [(9, 'Строительство', 'Эксплуатация 2033'), (10, 'ТЕСТ-2', 'ТЕСТ-1'),
                                   (10, 'т/г', 'кг/г'), (10, '6123', '6124'), (10, '456,000000', '0,000456'),
                                   (10, 'Макс.', 'Средний'), (10, 'Железа', 'Другой'), (10, '0 0 6123', '1 1 6123')])
def test_no_false_summary_link(n, a, b):
    row, = check({n: PAGES[n].replace(a, b)})['issues']
    assert row['summary_page'] is None


@pytest.mark.parametrize("page", [5, 9])
@pytest.mark.parametrize("old,new", [('2 этап', '1 этап'), ('ВР: 1', 'ВР: 4')])
def test_summary_conflict_does_not_hide_primary_difference(page, old, new):
    report = check({page: TITLE.replace(old, new)})
    assert report['issues'][0]['summary_page'] is None
    assert 'Сводка не привязана' in report['reasons'][0]


def test_summary_continuation_does_not_jump_across_a_gap():
    changes = {10: SUMMARY.replace('0123', '0125')}
    assert check({**changes, 11: STAMP + STAT})['issues'][0]['summary_page'] == 11
    assert check({**changes, 12: STAMP + STAT})['issues'][0]['summary_page'] is None


def chunks():
    return [dict(file="ООС.pdf", text=t, loc=loc, page_number=n, chunk_index=i, project='Пример',
                 is_table=False, doc_sha="a"*64) for i, (n, t, _, loc) in enumerate(units(PAGES))]


@pytest.mark.parametrize('field', ['project', 'doc_sha', 'raw_sha', 'version'])
def test_different_revisions(field):
    data = chunks()
    data[0][field] = 'b'*64
    report = emissions.collect_from_chunks(data)[1]['transfer']['ООС.pdf']
    assert report['reasons'] and not report['issues']


def test_missing_document_and_read_failure_do_not_change_source(monkeypatch):
    data = chunks()
    before = deepcopy(data)
    def fail(_):
        raise ValueError("Содержимое данных")
    monkeypatch.setattr(transfer, "check_document", fail)
    info = emissions.collect_from_chunks(data, ['ООС.pdf', 'Нет.pdf'])[1]
    result = '\n'.join(transfer.notices(info['transfer']))
    assert 'Ошибка разбора' in result and 'Нет.pdf' in result and 'Содержимое данных' not in result
    assert data == before
