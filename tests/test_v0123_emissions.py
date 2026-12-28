"""Проверки на искусственной форме. Не используем сохранённые индексы объектов."""
from pathlib import Path
import runpy

import pytest

from pmoos.output import source_emissions as air, source_lookup_text as lookup

_context = runpy.run_path(str(Path(__file__).with_name("test_v078_lookup_text.py")))["_context"]
FILE = "Раздел ООС том 6.2.pdf"
TITLE = "Параметры источников выбросов"
HEADER = (TITLE + '\nУчет:\n"%" - источник учитывается с исключением из фона;\n'
          '"+" - источник учитывается без исключения из фона;\n'
          '"-" - источник не учитывается и его вклад исключается из фона.\n'
          'Типы источников:\n1 - Точечный;\n2 - Линейный;\n'
          'Учет при расч. № ист. Наименование источника Вар. Тип Высота ист. (м) '
          'Диаметр устья (м) Объем ГВС (куб.м/с) Скорость ГВС (м/с) Плот-\nность ГВС, '
          '(кг/куб.м) Темп. ГВС (°С) Ширина источ. (м) Отклонение выброса, град Коэф\n. рел. '
          'Координаты X1 (м) Y1 (м) X2 (м) Y2 (м) Угол Направл.\n№ пл.: 0, № цеха: 0\n')
ROW = '+ \n6123 \nДорога \n1 \n3 \n5 \n0,00 \n \n \n1,29 \n0,00 \n7,00 \n- \n- \n1 \n40,00 \n52,20 \n1,50 \n81,70'
TAIL = ' \nКод в-ва \nНаименование вещества \nВыброс, (г/с) \nВыброс, (т/г)'
PREV = 'УПРЗА\nВИД: 2, Эксплуатация 2033 \nВР: 1, Новый вариант'
Q = '6123 Дорога'


def search(query, pages, file=FILE):
    ctx = _context(**{file: pages})
    return lookup.text_lookup('Учебный', ctx, query)


@pytest.mark.parametrize('query', [Q, '6123 дорога', 'Дорога 6123', '6123', 'Дорога',
                                   '№6123', '№ 6123', '№ 6123 Дорога', 'Дорога №6123',
                                   '«6123 Дорога»', '"6123 Дорога"', '“6123 Дорога”'])
@pytest.mark.parametrize('sign', ['+', '%', '-'])
def test_whole_row_without_duplicate(query, sign):
    row = sign + ROW[1:]
    page = HEADER + row + TAIL
    result, = search(query, [(7, page), (7, page[-len(row + TAIL)-12:])])
    assert result['snippet'] == row and result['loc'] == 'стр. 7'
    assert result['chunk_index'] == 0


@pytest.mark.parametrize('query,expected', [('+ 6123 Дорога', 7), ('% 6123 Дорога', 8),
                                            ('«% 6123 Дорога»', 8), ('- 6123 Дорога', 9)])
def test_requested_sign(query, expected):
    pages = [(page, HEADER + sign + ROW[1:] + TAIL) for page, sign in enumerate('+%-', 7)]
    result, = search(query, pages)
    assert result['page_number'] == expected


@pytest.mark.parametrize('change', [
    ('Параметры источников выбросов', 'Параметры источников сбросов'),
    ('Учет при расч.', 'Отклонение'), ('Высота ист. (м)', 'Высота ист. (мм)'),
    ('№ ист.', '№ строки'), ('Скорость ГВС', 'Итоги расчётов'), ('Наименование источника', 'Цена'),
    ('"+" - источник', '"!" - источник'), ('Вар. Тип', 'Тип Вар.'), ('X1 (м)', 'X2 (м)'),
    ('Плот-\nность', 'Объем'), ('\n+ ', '\nТаблица 12.1\n+ '),
    ('\n+ ', '\nДопуск, м\n+ '), ('\n+ ', '\nИТОГИ\n+ '), ('\n+ ', '\nДлина м\n+ '),
    ('\n+ \n', '\n+'), ('\n+ \n', '\n+ '), ('3 \n5 \n', '3 \n'),
    ('1,29 \n', ''), ('81,70', '81,70 руб.'), ('40,00', '40 метров'), ('81,70', ''),
])
def test_not_a_table(change):
    original = HEADER + ROW + TAIL
    text = original.replace(*change)
    assert text != original
    assert not search(Q, [(8, text)])


@pytest.mark.parametrize('query', ['«Дорога 6123»', '«№ 6123 Дорога»', '612', '6124', '16123',
                                   '06123 Дорога', '6123,1 Дорога', '6123 Дорог', '6123 Дорога 2033'])
def test_no_guesses(query):
    assert not search(query, [(7, PREV), (8, HEADER + ROW + TAIL)])


@pytest.mark.parametrize('sign', ['+', '-', '−', '±'])
@pytest.mark.parametrize('space', ['', ' ', ' \n'])
def test_protect_number(sign, space):
    assert not search(Q, [(8, 'Сдвиг ' + sign + space + Q + ' м')])
    assert not search("42", [(8, 'Сдвиг ' + sign + space + '42 м')])


def test_same_number_same_page_other_volume_and_other_period():
    pages = [(7, HEADER + ROW + TAIL), (15, HEADER + ROW + TAIL)]
    ctx = _context(**{FILE: pages, 'Другой том 6.1.pdf': pages})
    got = lookup.text_lookup('Учебный', ctx, Q)
    assert len(got) == 4 and len({(i['file'], i['page_number']) for i in got}) == 4
    assert len(lookup.text_lookup('Учебный', ctx, Q, [FILE])) == 2


def test_id_is_not_stripped_from_name():
    row = ROW.replace("Дорога", "Участок № 1001")
    pages = [(8, HEADER + row + TAIL)]
    assert search("№ 6123 Участок № 1001", pages)[0]['snippet'] == row
    assert not search("6123 Участок 1001", pages)


def test_year_has_its_own_address():
    ctx = _context(**{FILE: [(7, PREV), (8, HEADER + ROW + TAIL)]})
    result, = lookup.text_lookup('Учебный', ctx, Q)
    note = air.note(ctx[2][FILE], result, dict(target_volumes=['6.3']), Q)
    assert 'Другой том 6.2' in note and '6.3' in note
    assert 'PDF 7' in note and 'ВИД: 2, Эксплуатация 2033' in note and '«+»' in note
    assert result['snippet'] == ROW and '2033' not in str(result)


@pytest.mark.parametrize('prior', [[], [(6, PREV)], [(7, PREV * 2)], [(7, PREV), (7, PREV)],
                                  [(7, PREV.replace('УПРЗА', 'Отчёт'))],
                                  [(7, PREV.replace('2033', '2033/34'))]])
def test_no_year_by_inference(prior):
    ctx = _context(**{FILE: prior + [(8, HEADER + ROW + TAIL)]})
    item, = lookup.text_lookup('Учебный', ctx, Q)
    assert '2033' not in air.note(ctx[2][FILE], item, {}, Q)


@pytest.mark.parametrize('gap', ['Таблица 11.2', 'Смета. Допуск', 'Параметры источников сбросов',
                                 '245\nСведения о сбросах\nУчет:', '123\nУчет:', '123\nНаименование источника',
                                 'Итоги расчётов', 'Приложение 4', 'Длина м'])
@pytest.mark.parametrize('page', [8, 9])
def test_stop_after_heading(gap, page):
    other = HEADER + ROW.replace('6123', '6128').replace('Дорога', 'Площадка') + TAIL
    assert not search(Q, [(8, other), (page, gap + '\n№ пл.: 1, № цеха: 0\n' + ROW + TAIL)])


def test_continuation_and_page_gap():
    other = HEADER + ROW.replace('6123', '6128').replace('Дорога', 'Площадка') + TAIL
    continuation = '№ пл.: 1, № цеха: 0\n' + ROW + TAIL
    assert search(Q, [(8, other), (9, continuation)])[0]['snippet'] == ROW
    assert not search(Q, [(8, other), (10, continuation)])
    assert not search(Q, [(8, other), (9, continuation)], file='Смета.docx')


@pytest.mark.parametrize("query", [Q, 'Дорога 6123', 'дорога 6123'])
def test_id_and_word_as_separate_terms(query):
    text = 'Ремонт проезда (источник 6123) + дорога (источник 6789).'
    got, = search(query, [(10, text)])
    assert 'раздельно' in air.note([], got, {}, query)
    assert not search(f'«{query}»', [(10, text)])


@pytest.mark.parametrize("query", [Q, 'Дорога 6123'])
def test_wrong_name_in_next_row(query):
    table = HEADER + '% \n6123 \nЗавод \n1 \n3 \n5 \n% \n6124 \nДорога \n1 \n3 \n5 \n0,00'
    assert not search(query, [(10, table)])
    assert search('6123 Завод', [(10, table)])
    assert search('6124 Дорога', [(10, table)])
