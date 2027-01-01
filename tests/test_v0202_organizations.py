"""Одинаковое слово в описании сооружения и в названии организации."""

import pytest
from pmoos.output import docx_writer as writer
from pmoos.pipeline import volumes


@pytest.mark.parametrize(
    "org",
    [
        "ООО «Дорога»",
        "АО «Мост»",
        'ООО "Мост"',
        "ООО «Новая\nлиния»",
        "ООО «А»",
        "АО «Б»",
        'ООО "Б"',
        "МБУ «Дорога»",
        "ФКУ «Направление»",
        "ГБУ Республики Коми «Эколог»",
        "ООО УК «Синяя Лента»",
        "общество с ограниченной ответственностью «ЭКО»",
    ],
)
def test_only_named_organization_can_confirm(org):
    text = f"Вывоз материалов выполняет {org}."
    generic = "Мост через реку. Дорога. Направление движения. Новая линия. Эколог. Синяя лента. А. Б. Эко."
    real = "Работы выполняет " + org.replace("\n", " ") + "."
    assert volumes.unsupported_requisites(text, generic)
    assert writer._novel_entities(text, generic)
    assert not writer._novel_entities(text, real)
    assert not volumes.unsupported_requisites(text, real)


@pytest.mark.parametrize("key", ["Трасса", "Мост", "Полигон"])
def test_no_short_name_from_longer_organization(key):
    full = f"Ведомость предоставило ООО «{key} Север»."
    assert writer._novel_entities(f"Передать ООО «{key}».", full)
    assert not writer._novel_entities(f"Передать ООО «{key} Север».", full)


@pytest.mark.parametrize(
    "company,evidence",
    [
        ("АО «Мост»", "ПАО «Мост»"),
        ("ООО «Мост»", "АО «Мост»"),
        ("ООО «Мост»", "карьер «Мост»"),
        ("ООО «Мост»", "филиал «Мост»"),
        ("ООО «Мост»", "ООО «мОсТ дороги»"),
        ("ООО «Мост»", "ООО «Мост» на объекте не работает, договор не заключался."),
        ("ООО «Мост»", "Подтвердите участие ООО «Мост»."),
        ("ООО «Мост»", "Паспорт получен от ООО «Мост»."),
        ("ООО «Мост»", "Получали предложения от ООО «Мост» и АО «Мост»."),
        ("ООО «Мост»", "ООО «Мост»?"),
        ("ООО «А+Б»", "ООО «А-Б»"),
        ("ООО «+»", "плюс"),
        ("ООО НТЦ «Мост»", "Новый мост через реку"),
        ("ООО НИИ «Мост»", "ООО «Мост»"),
        ("ООО НПП «Мост»", "АО НПП «Мост»"),
        ("ООО «Мост»", "ООО «Мост дороги» и АО «Мост»"),
        ("АО «Мост»", "ООО «Мост» и АО «Мост-Сервис»"),
        ("ООО «Мост» и АО «Мост»", "ООО «Мост»"),
    ],
)
def test_check_identity_at_one_place(company, evidence):
    proposed = f"Исполнитель {company}."
    assert volumes.unsupported_requisites(proposed, evidence)
    assert writer._novel_entities(proposed, evidence)


@pytest.mark.parametrize(
    "company,evidence",
    [
        ("АО «Мост»", "Акционерное общество «Мост»"),
        ("ООО «Мост»", "Обществом с ограниченной ответственностью «Мост»"),
        ("ПАО «Мост»", "Публичное акционерное общество «Мост»"),
        ("ООО НТЦ «Мост»", "ООО НТЦ «Мост»"),
        ("ООО «А+Б»", "ООО «А+Б»"),
        ("ООО «Мост»", "АО «Мост» и ООО «Мост»"),
    ],
)
def test_confirm_exact_company(company, evidence):
    assert not volumes.unsupported_requisites(company, evidence)
    assert not writer._novel_entities(company, evidence)


@pytest.mark.parametrize(
    "org",
    [
        "МП г. Пскова «Горводоканал»",
        "ГБУ ПО «Псковавтодор»",
        "КГУП «Леспром»",
        "филиал «Северный»",
        "крестьянское (фермерское) хозяйство «Нива»",
    ],
)
def test_local_forms_confirmed(org):
    assert not volumes.unsupported_requisites(org, "", (volumes.tok_norm(org),))
    assert not writer._novel_entities(org, org)
