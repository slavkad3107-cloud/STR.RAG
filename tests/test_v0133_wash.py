"""Проверки осадка от мойки на учебном PDF и независимых числах."""
from copy import deepcopy
import pytest

from app.gui import server
from pmoos.output import wash_review as wr, wash_page as wp, source_page as viewer
from pmoos.output.pdf_reference import _font_path

fitz = pytest.importorskip("fitz")
TASK = "Уточнить количество образования отходов от установки мойки колёс автотранспорта. Том 8.2, п.5.1."
FEE = "Сверить расчёт платы за размещение отходов за период реконструкции. Том 8.2, п. 7.4."
ANSWER = dict(number="41б", remark=TASK, oos_volume="ООС_том 8.2.pdf", target_volumes=["8.2"])
BODY = dict(project="Учебный", number="41б", action="wash", revision="123")

FIRST = [
    wp._SLUDGE, wp._CODE + " (7 23 101 01 39 4)",
    "Проектными решениями для мытья колес автотранспорта, выезжающего с площадки ведения",
    "работ, принята установка «Мойдодыр», в среднем в рабочие сутки очистная установка работает",
    "суммарно 2 часа. Комплект оборудования мойки колес содержит фильтр.",
    "Q œ производительность установки, м3/сут, согласно техническим характеристикам произво-",
    "дительность очистной установки составляет 1,2 м3/час. В среднем в рабочие сутки очистная",
    "установка работает 2 часа.",
    "N œ количество рабочих суток в году, сут.,",
    "g œ влажность осадка, 25% (согласно протоколу исследования химического состава отхода",
    "строительства объекта-аналога, представлен в Приложении 12).",
    "Расчет выполнен при условии, что смываемая с автомобиля вода имеет следующие", "параметры:",
    "- взвешенные вещества в смываемой с автомобиля воде œ не более 2600 мг/л;",
    "- взвешенные вещества в очищенной воде œ не более 170 мг/л.",
    "- нефтепродукты в смываемой с автомобиля воде œ не более 110 мг/л;",
    "- нефтепродукты в очищенной воде œ не более 40 мг/л.",
]
SECOND = [
    "0,006 т/сут.", "При влажности осадка 25% его количество за сутки составит:",
    "Количество осадка за расчетный период (125 дней, 1 установка мойки колес):",
    "0,008 х 125 = 0,96 т (0,600 м3).",
    "Количество Осадок (шлам) механической очистки нефтесодержащих сточных вод, со-",
    "держащий нефтепродукты в количестве менее 15 %, обводненный составит œ 0,96 т/период",
    "(0,600 м3/ период при плотности 1,60 т/м3).",
]


@pytest.mark.parametrize("remark", [TASK, FEE, TASK.replace("ё", "е"), TASK.replace(" ", "\n")])
def test_explicit_volume(remark):
    assert wr.requested(dict(ANSWER, remark=remark, edit_location="Том 9.2, таблица 5.5")) == {"volume": "8.2"}


@pytest.mark.parametrize("change", [
    {"remark": "Не требуется " + TASK}, {"remark": TASK.replace("8.2", "8.3")},
    {"remark": TASK.replace("мойки", "производства")}, {"remark": TASK.replace("5.1.", "5.11.")},
    {"remark": TASK.replace("образования", "транспортировки")}, {"remark": TASK + FEE},
    {"remark": "Расход воды на мойку. Том 8.2"}, {"remark": 11},
    {"oos_volume": "ПОС_том 8.2.pdf"}, {"oos_volume": "ООС_том 8.2.docx"},
    {"oos_volume": "ООС_том 8.3.pdf"}, {"target_volumes": ["8.2", "8.3"]},
])
def test_no_guess(change):
    assert not wr.requested(dict(ANSWER, answer=TASK, calc_task=TASK, **change))


@pytest.mark.parametrize("i,old,new", [
    (1, "39 4", "39 5"), (2, "мытья", "очистки"), (3, "принята", "не принята"),
    (3, "Мойдодыр", "Другое"), (4, "2", "3"), (6, "м3/час", "кВт"),
    (7, "2", "25"), (8, "сут.,", "принято 80 суток"), (9, "25", "100"),
    (10, "12", ""), (13, "не более", "менее"), (14, "170", "3000"),
    (15, "нефтепродукты", "взвешенные вещества"), (16, "40", "450"),
    (17, "т/сут", "кг/сут"), (18, "25", "20"), (19, "125", "135"),
    (19, "1 установка", "2 установки"), (20, "х", "+"), (20, "125", "155"),
    (20, "т (", "кг ("), (20, "м3", "м2"), (20, "0,008", "0,00"),
    (21, "Осадок", "Грунт"), (22, "0,96", "0,9"), (23, "0,600", "0,500"),
    (23, "1,60", "0"), (23, "т/м3", "кг/м3"),
])
def test_lines_must_agree(i, old, new):
    rows = FIRST + SECOND
    assert old in rows[i]
    rows[i] = rows[i].replace(old, new)
    with pytest.raises(ValueError):
        wp._parse(rows[:17], rows[17:])


def test_decimal_and_units():
    got = wp._parse(FIRST, SECOND)
    calc = wr._calculate(got)
    assert got["units"] == 1 and got["days"] == 125
    assert calc == dict(product="1,000", different=True, delta="-0,040", dry="0,006000000",
                        wet="0,008000000", period="1,000000", m3="0,625", printed_m3="0,600",
                        period_m3="0,625")
    assert not wr._calculate(dict(got, mass="1,0"))["different"]


def test_no_rounding_before_multiplication():
    calculated = wr._calculate(dict(wp._parse(FIRST, SECOND), humidity="33", days=135))
    assert calculated["product"] == "1,080"
    assert calculated["period"] == "1,208955"
    assert calculated["period"] != calculated["product"]


def sample(pk="II", part=2, mask=False):
    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для создания PDF нужен шрифт Windows")
    with fitz.open() as pdf:
        def text(x, y, s):
            page.insert_text((x, y), s, fontname="T1", fontfile=font, fontsize=9)

        for _ in range(2):
            page = pdf.new_page(width=700, height=800)
            text(80, 60, "122-П-2/ООС")
            text(80, 95, "Том 8.2")
            text(80, 140, f"Часть {part}. {pk} пусковой комплекс")
        for sheet, lines in enumerate((FIRST, SECOND), 20):
            page = pdf.new_page(width=700, height=800)
            for x, label in [(320, "122-П-2/ООС"), (560, "Лист"), (615, str(sheet))]:
                text(x, 756, label)
            text(615, 24, str(sheet))
            for i, line in enumerate(lines):
                text(80, 92+i*18, line)
        if mask:
            page.draw_rect((80, 140, 96, 149), color=None, fill=(1, 1, 1))
        return pdf.tobytes()


@pytest.fixture(scope="module")
def original():
    raw = sample()
    return raw, wr._review(raw)


def test_two_sheets_and_viewer(original):
    raw, result = original
    got = wr.analyze(raw)
    assert got["inputs"]["pdf"] == 4 and got["inputs"]["sheet"] == 21
    assert got["hits"][1]["areas"][1] == result["box"]
    assert got["calc"]["period"] == "1,000000"
    assert all(len(hit["areas"]) == 3 and hit["image"].startswith("data:image/png") for hit in got["hits"])


@pytest.mark.parametrize("changes", [dict(pk="I"), dict(part=1), dict(mask=True)])
def test_bad_original(changes):
    with pytest.raises(ValueError):
        wr._review(sample(**changes))


@pytest.mark.parametrize("field,new", [
    ("digest", "0"*64), ("sheet", 19), ("pdf", 3), ("units", True), ("mass", "1,2"),
    ("limits", []), ("flow", "1,1"), ("hours", "1"), ("density", "1,4"), ("box", []),
])
def test_worker_result(original, field, new):
    raw, result = original
    with pytest.raises(ValueError):
        wr.validate(dict(result, **{field: new}), raw)


@pytest.mark.parametrize("field,value", [("pk", "1"), ("count", 1), ("extra", True)])
def test_independent_title(original, field, value):
    raw, result = original
    tmp = deepcopy(result)
    tmp["title"][field] = value
    with pytest.raises(ValueError):
        wr.fee._verify(raw, wr.validate(tmp, raw), wr._same_text, strict_edges=True)


def test_worker_stretched_mark(original):
    raw, result = original
    tmp = deepcopy(result)
    tmp["hits"][1]["boxes"][6][0] = tmp["box"][0] = 4
    with pytest.raises(ValueError):
        wr.fee._verify(raw, wr.validate(tmp, raw), wr._same_text, strict_edges=True)


@pytest.mark.parametrize("patch", [dict(file="Иной.pdf"), dict(days=2), dict(page=8), dict(number=41), dict(revision="")])
def test_api_extra_fields(patch):
    with pytest.raises(ValueError):
        server.api_source_review({}, dict(BODY, **patch))


def test_page_kinds_exclusive():
    with pytest.raises(ValueError):
        viewer.read_page("Учебный", "ООС.pdf", "0"*64, 1, fee=True, wash=True)
