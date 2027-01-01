"""Исправляемый том. Сравнение подписей на листах без переноса их в цитату."""

from copy import deepcopy
from decimal import localcontext
import pytest

from pmoos.output import source_length_labels as labels

HEAD = """Город: Городской округ 2030
2
Магистраль:
2.6
IV пусковой комплекс реконструкции дороги
2.6.1
Данные о перегоне
Координаты
X
Y
Z (ср. ширина)
(начало)
0
0
0
(конец)
0
0
"""
ROW = "Длина участ-\nка, м \n1240,50"
TITLE = "Учебный том.pdf"


def sample(page=12, title=TITLE, prefix=HEAD, row=ROW):
    cid = f"{title}-{page}"
    data = dict(loc=f"стр. {page}", file=title, chunk_index=page - 1, page_number=page)
    return (cid, prefix + row, data), dict(data, chunk_id=cid, snippet=row)


def read(*cases):
    groups = {}
    sources = []
    for block, source in cases:
        groups.setdefault(block[2]["file"], []).append(block)
        sources.append(source)
    before = deepcopy((groups, sources))
    notes = labels.notes(groups, sources)
    assert (groups, sources) == before
    return list(notes.values())


@pytest.mark.parametrize("line", ["\n", "\r\n"])
@pytest.mark.parametrize("dash", ["-", "\u00ad", "\u2010", "\u2011"])
def test_wrapped_row_retains_own_heading(line, dash):
    row = ROW.replace("-", dash).replace("\n", line)
    (note,) = read(sample(prefix=HEAD.replace("\n", line), row=row))
    assert "IV пусковой" in note and "2030" in note and "другой комплекс" not in note


@pytest.mark.parametrize("row", [ROW, ROW.replace("1240,50", "1240.5"), "Длина участка, км 1,240500"])
@pytest.mark.parametrize("pk", ["V", "II", "2", "X"])
def test_other_page_is_a_warning_only_for_same_measurement(pk, row):
    other = sample(29, prefix=HEAD.replace("IV", pk).replace("2030", "2050"), row=row)
    with localcontext() as ctx:
        ctx.prec = 3
        first, second = read(sample(), other)
    assert all("другой комплекс" in s for s in (first, second))
    assert "стр. 29" in first and "2030" in first and f"({pk})" in first
    assert "стр. 12" in second and "2050" in second and "(IV)" in second


@pytest.mark.parametrize(
    "page,title,pk,row",
    [
        (28, TITLE, "4", ROW),
        (28, TITLE, "IV", ROW),
        (28, TITLE, "iv", ROW),
        (28, "Другой том.pdf", "VII", ROW),
        (29, TITLE, "III", ROW.replace("1240,50", "1240.51")),
        (29, TITLE, "III", ROW.replace(" м ", " км ")),
    ],
)
def test_no_crosslink_for_other_volume_value_or_same_complex(page, title, pk, row):
    pair = read(sample(), sample(page, title, HEAD.replace("IV", pk), row))
    assert len(pair) == 2 and all("Сверьте оба" not in s for s in pair)


@pytest.mark.parametrize(
    "bad",
    [
        "IV пусковой комплекс или V",
        "IV пусковой комплекс и III",
        "IV пусковой комплекс и 3 пусковых комплекса",
        "İ пусковой комплекс",
        "XI пусковой комплекс",
        "IV пусковой комплекс и III пусковой комплекс",
        "I и II пусковой комплекс",
        "пусковой комплекс",
        "IV пусковой комплекс, ПК 100",
        "IV пусковой комплекс, вариант 2",
    ],
)
def test_ambiguous_or_unsupported_label(bad):
    assert not read(sample(prefix=HEAD.replace("IV пусковой комплекс реконструкции дороги", bad)))


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        HEAD.replace("Магистраль:", "Другая запись"),
        HEAD.replace("2030", ""),
        HEAD.replace("2030", "2030/2050"),
        HEAD.replace("Данные о перегоне", "Данные другого объекта"),
        HEAD + "Параметры другой дороги\n",
        HEAD + "Город: Посёлок 2030\n",
        HEAD + "Тип дороги\n",
        HEAD + "Высота 1,2 м\n",
        HEAD + "2.6.2\n",
    ],
)
def test_no_implicit_association(prefix):
    assert not read(sample(prefix=prefix))


@pytest.mark.parametrize(
    "key,other",
    [
        ("chunk_id", "not-found"),
        ("chunk_index", 101),
        ("page_number", 99),
        ("file", "Другой том.pdf"),
        ("loc", "стр. 99"),
        ("page_number", True),
        ("snippet", ROW.replace("1240", "1241")),
    ],
)
def test_no_inheritance_from_another_chunk(key, other):
    chunk, source = sample()
    source[key] = other
    assert not read((chunk, source))


@pytest.mark.parametrize(
    "row",
    [
        ROW + "\n" + ROW,
        ROW + "\nкм",
        ROW + "\n| т/год |",
        ROW + " и 45",
        ROW + " м²",
        "Длина участка, м | 1240,50 | 1700",
        "Протяжённость, м 1,2\nДлина, м 2,7",
    ],
)
def test_label_skipped_for_multiple_or_incomplete_rows(row):
    assert not read(sample(row=row))


def test_label_does_not_require_a_road_name():
    (note,) = read(sample(prefix=HEAD.replace(" реконструкции дороги", "")))
    assert "IV пусковой" in note


def test_file_type_and_window_clipped_at_end():
    assert not read(sample(title="Таблица.xlsx"))
    chunk, source = sample()
    assert not read(((chunk[0], chunk[1] + "9", chunk[2]), source))
