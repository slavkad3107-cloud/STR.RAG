"""Контрпримеры сверки условий черновика с одной или несколькими страницами."""
import pytest

from pmoos.pipeline import section_gen as gen


BOOK = "Отчёт ИЭИ.pdf"
WATER = "На время реконструкции проектом не предусмотрен сброс сточных вод в водные объекты."
IMPACT = "Учитывая малые сроки строительства, воздействие на поверхностные и подземные воды оценивается как допустимое"
ROAD = "Устройство временных дорог с твёрдым покрытием"
STORE = ("Высота штабеля труб не должна превышать 4 м. "
         "Площадки складирования должны быть ровными и иметь уклон не более 5º. "
         "Коэффициент использования площади (К=0,72 для склада открытого типа). "
         "Штабели плодородного грунта следует располагать на сухих местах. "
         "Высота штабелей должна составлять не более 12,0 м, а угол неукреплённого откоса — не более 28°.")
PAGES = {(BOOK, "8"): [WATER + " " + IMPACT + "."], (BOOK, "9"): ["Рекомендуется " + ROAD.lower() + ";"],
         (BOOK, "10"): [STORE], (BOOK, "11"): ["По периметру площадки устраивают канавы для отвода осадков."]}


def ref(n):
    return f"[{BOOK}, стр. {n}]"


def run(text, pages=PAGES, chapter="Охрана окружающей среды"):
    log = {}
    context = "\n".join(f"{ref(n)} {words[0]}" for (_, n), words in pages.items())
    out = gen.finalize_unit_text(text, "3", chapter, context=context, pages=pages,
                                 valid_pks=set(), files={BOOK}, vt_info=log)
    return out, log["log"]


@pytest.mark.parametrize("line,mark", [
    (WATER.replace("не ", ""), "не предусмотрен"),
    ("Сброс сточных вод в водные объекты в период реконструкции предусмотрен", "отрицание"),
    ("Сброс сточных вод в водоёмы при реконструкции не исключён", "не исключён"),
    ("При эксплуатации сброс сточных вод проектом не предусмотрен", "реконструкции"),
    ("Восстанавливается биологическая активность почвы", "биологической активности"),
    ("Воздействие на воды допустимо при любой продолжительности работ", "при малых сроках"),
    ("Воздействие на поверхностные воды отсутствует", "отсутствия"),
    (IMPACT.replace("допустимое", "недопустимое"), "противоположный"),
    (IMPACT.replace("поверхностные и подземные воды", "почву"), "для почвы"),
    (IMPACT + ". Срок работ 7 месяцев", "в месяцах"),
])
def test_conditional_claim(line, mark):
    out, log = run(f"{line} {ref(8)}.")
    assert ref(8) in out and "◈" in out and mark in out.lower()
    assert any(mark in entry.lower() for entry in log)


@pytest.mark.parametrize("claim,mark", [
    ("Уклон площадок складирования не менее 5°", "не более 5°"),
    ("Предельный уклон площадок складирования равен 28º", "не более 5°"),
    ("Уклон площадки хранения ПСП до 5 градусов", "именно для хранения"),
    ("Для складирования плодородного грунта принят коэффициент использования площади K = 0.72", "коэффициента"),
    ("Предельная высота штабеля труб 12 м", "для труб высота штабеля по источнику не более 4 м"),
    ("Предельная высота штабеля плодородного грунта 4 м", "грунта высота штабеля по источнику не более 12 м"),
    ("Предельный угол откоса штабеля плодородного грунта равен 5°", "не более 28°"),
    ("Предельная высота штабеля труб — 4 м, штабеля плодородного грунта — 4 м", "не более 12 м"),
])
def test_role_and_bound(claim, mark):
    out, _ = run(f"{claim} {ref(10)}.")
    assert mark in out.lower() and "◈" in out and ref(10) in out


@pytest.mark.parametrize("page,claim", [
    (8, WATER), (8, WATER.replace("не ", "НЕ ")), (8, IMPACT),
    (8, IMPACT.replace("Учитывая малые сроки", "С учётом непродолжительности")),
    (9, ROAD), (10, "Для открытого склада коэффициент использования площади равен 0,72"),
    (10, "Уклон площадки складирования не более 5°"),
    (10, "Предельная высота штабеля труб составляет 4 м"),
    (10, "Максимальный угол откоса штабеля плодородного грунта равен 28°"),
    (10, "Для открытого склада коэффициент 0,72. Высота штабеля плодородного грунта не должна превышать 12 м"),
    (11, "По периметру площадки устраивают канавы для отвода осадков"),
])
def test_supported_claims(page, claim):
    out, _ = run(f"{claim} {ref(page)}.")
    assert "◈" not in out and ref(page) in out


@pytest.mark.parametrize("line,page,target", [(IMPACT, 9, 8), (ROAD, 8, 9)])
def test_exact_shift_still_logged(line, page, target):
    out, log = run(f"{line} {ref(page)}.")
    assert ref(target) in out and "◈" not in out
    assert any(f"{page} → {target}" in entry for entry in log)


def test_cannot_retarget_inverted_claim():
    line = IMPACT.replace("допустимое", "недопустимое")
    out, log = run(f"{line} {ref(9)}.")
    assert "противоположен" in out and ref(9) in out and "стр. 8" in out
    assert not any(" → " in entry for entry in log)


@pytest.mark.parametrize("page", [8, 9, 11])
def test_split_paragraph(page):
    channel = "У пересечения трассы с водоёмами проектируются временные отводные каналы."
    out, log = run(f"{channel} {IMPACT} {ref(page)}.")
    assert ref(page) in out and "подтвердите каналы" in out
    assert ("проверьте вывод" in out.lower()) == (page != 8)
    assert not any(" → " in entry for entry in log)


def test_refs_apply_only_to_their_own_claim():
    out, _ = run(f"{WATER} {ref(8)}. {ROAD} {ref(9)}.")
    assert "◈" not in out
    out, _ = run(f"{WATER} {ref(8)}.\n{IMPACT.replace('допустимое', 'недопустимое')} {ref(8)}.\n{ROAD} {ref(9)}.")
    assert ["◈" in line for line in out.splitlines()] == [False, True, False]


@pytest.mark.parametrize("line,mark", [
    (IMPACT.split(", ")[1], "срок"),
    (WATER.replace("не ", ""), "отрицание"),
    (IMPACT.replace("оценивается", "не оценивается"), "противополож"),
])
def test_candidate_must_support_all_conditions_before_move(line, mark):
    out, log = run(f"{line} {ref(9)}.")
    assert ref(9) in out and "◈" in out and mark in out.lower()
    assert not any(" → " in x for x in log)


def test_safe_shift_in_another_sentence_of_blocked_line():
    out, log = run(f"{WATER.replace('не ', '')} {ref(8)}. {ROAD} {ref(8)}.")
    assert ref(9) in out and ref(8) in out and "отрицание" in out
    assert sum(" → " in x for x in log) == 1


def test_separate_reference():
    out, _ = run(f"{WATER.replace('не ', '')}\n{ref(8)}")
    assert "отрицание" in out and ref(8) in out


@pytest.mark.parametrize("separator", [" ", "\n"])
def test_prior_soil_context(separator):
    line = ("Планируется хранение ПСП на выделенных площадках." + separator +
            "Площадки складирования будут с уклоном не более 5° и коэффициентом площади K = 0,72.")
    out, _ = run(line + " " + ref(10))
    assert "коэффициента" in out and "уклон" in out


@pytest.mark.parametrize("prefix", ["", "1. ", "1.2) ", "— "])
def test_heading_and_materials(prefix):
    line = prefix + "Открытые склады формируются с учётом коэффициента площади К = 0,72 и уклона не более 5° " + ref(10)
    soil, _ = run(line, chapter="Хранение и утилизация ПСП")
    assert "коэффициента" in soil and "уклон" in soil and "◈" in soil
    material, _ = run(line, chapter="Складирование строительных материалов")
    assert "◈" not in material


def test_correct_actual_height_below_limit():
    out, _ = run("Высота штабеля плодородного грунта 7 м не превышает предельную высоту 12 м " + ref(10))
    assert "сверьте предел" not in out


@pytest.mark.parametrize("line,mark", [
    ("Минимальный уклон площадок складирования составляет 5°", "не более 5°"),
    ("Высота штабелей плодородного грунта не должна быть менее 12 м", "не более 12 м"),
    ("Минимальный угол откоса штабеля плодородного грунта 28°", "не более 28°"),
    ("Высота штабеля труб до 12 м, а высота штабеля плодородного грунта до 4 м", "не более 4 м"),
])
def test_inverted_upper_limits(line, mark):
    out, _ = run(f"{line} {ref(10)}.")
    assert mark in out and ref(10) in out


def test_dont_transfer_absence_between_subjects():
    line = ("Учитывая короткие сроки, воздействие на воды оценивается как допустимое, "
            "учитывается отсутствие прямых сбросов стоков в водоёмы.")
    out, _ = run(line + " " + ref(8))
    assert "◈" not in out


def test_failure_is_visible_in_draft(monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("skip")

    monkeypatch.setattr(gen, "_condition_notes", broken)
    out, log = run(f"{IMPACT} {ref(9)}.")
    assert "◈ ПРОВЕРИТЬ: сверка страниц и условий не завершена" in out and ref(9) in out
    assert any("не завершена" in l for l in log)


def test_each_condition_and_neighbor_highlighted_in_word(tmp_path):
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    out, _ = run(f"На пересечениях трассы с водоёмами устраивают временные каналы. {IMPACT} {ref(9)}.")
    checks = gen._checks_of({"n": "4", "text": out})
    assert len(checks) == 2 and "каналы" in checks[0] and "стр. 8" in checks[1]
    doc = Document()
    gen._add_marked(doc.add_paragraph(), out)
    doc.save(tmp_path / "marked.docx")
    par = Document(tmp_path / "marked.docx").paragraphs[0]
    assert par.text == out
    yellow = [r.text for r in par.runs if r.font.highlight_color == WD_COLOR_INDEX.YELLOW]
    highlighted = "".join(yellow)
    assert highlighted.count("◈") == 2 and "каналы" in highlighted and "стр. 8" in highlighted
    assert ref(9) not in highlighted
