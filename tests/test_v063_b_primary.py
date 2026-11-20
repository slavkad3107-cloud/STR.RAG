# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — п. 3 волны: первичный детектор реквизитов (volumes.unsupported_requisites, считается
при составлении ответа) давал ложные пометки у настоящих реквизитов, которых нет во фрагментах поиска, но которые есть в
базе проекта или в томе-адресате (контрольные пробы K1, K2 аудита B: «ФГБУ «Северо-Западное УГМС»» и дата письма
«от 01.07.2016 года № 06/88» из тома; дата ответа «№ пр-05-6132 от 08.12.2025» из ИЭИ). Теперь базу проекта и том ему
передают (requisite_pools) — подтверждённый ими реквизит не называется; выдуманный — называется, как раньше."""
from __future__ import annotations

import pytest

K1 = "По данным Псковского ЦГМС – филиала ФГБУ «Северо-Западное УГМС» от 01.07.2016 года № 06/88."
K2 = "Получен ответ Министерства природных ресурсов и экологии Псковской области № пр-05-6132 от 08.12.2025 г."
VOL = ("Фоновые концентрации загрязняющих веществ в районе планируемой реконструкции автомобильной дороги по данным "
       "Псковского ЦГМС - филиала ФГБУ «Северо-Западное УГМС» от 01.07.2016 года № 06/88 (приложение 4.1) представлены в "
       "таблице 3.2. Договор № 15 от 02.02.2020 с ООО «Чистый город».")
BASE = ("Министерство природных ресурсов и экологии Псковской области № пр-05-6132 от 08.12.2025 г. Сведения о наличии "
        "(отсутствии) ООПТ. Справка № 7794 от 09.12.2025; письмо № 60/01/179 от 04.12.2025.")
CTX = "Замечание: уточнить фоновые концентрации. Фрагмент: том 6.1, стр. 25, таблица 3.2."


@pytest.fixture
def pools():
    from pmoos.pipeline import volumes as V
    return (V.tok_norm(BASE), V.tok_norm(VOL))


def test_k1_k2_flagged_without_pools_as_on_main():
    """Без базы и тома (как было всегда) настоящие реквизиты названы — это и были ложные пометки проб K1, K2."""
    from pmoos.pipeline import volumes as V
    assert V.unsupported_requisites(K1, CTX) == ["ФГБУ «Северо-Западное УГМС»", "01.07.2016"]
    assert V.unsupported_requisites(K2, CTX) == ["08.12.2025"]


def test_k1_k2_not_flagged_with_project_and_volume(pools):
    from pmoos.pipeline import volumes as V
    assert V.unsupported_requisites(K1, CTX, pools) == []
    assert V.unsupported_requisites(K2, CTX, pools) == []
    # настоящие договор и организация тома
    assert V.unsupported_requisites("Отходы передаются ООО «Чистый город» по договору № 15 от 02.02.2020.", CTX, pools) == []


def test_fabricated_still_flagged_with_pools(pools):
    """Выдумка называется и с базой: организации и номера там нет; дата настоящей записи с ЧУЖИМ номером — не свидетель."""
    from pmoos.pipeline import volumes as V
    got = V.unsupported_requisites("Отходы передаются ООО «ЭкоТранс-Сервис» по договору № 77-О от 01.02.2025.", CTX, pools)
    assert got == ["договору № 77-О", "ООО «ЭкоТранс-Сервис»", "01.02.2025"], got
    # дата 09.12.2025 в базе стоит у справки № 7794, а в тексте приписана письму № 60/01/179 (его дата — 04.12.2025)
    got = V.unsupported_requisites("По письму № 60/01/179 от 09.12.2025 пункты наблюдений отсутствуют.", CTX, pools)
    assert "09.12.2025" in got, got
    # дата без номера, которой нет ни в базе, ни в томе
    assert V.unsupported_requisites("По письму ЦГМС от 05.03.2021 фон не превышает ПДК.", CTX, pools) == ["05.03.2021"]
    # и по-прежнему: дата норматива и обрезанный номер — не реквизит документа проекта
    assert V.unsupported_requisites("по Постановлению Правительства РФ от 16.02.2008 № 87", CTX, pools) == []
    assert V.unsupported_requisites("письмо № пр", CTX, pools) == []


def test_requisite_pools_no_base_no_volumes(tmp_path, monkeypatch):
    """Нет базы проекта и томов — пулы пусты, детектор работает как раньше (только по фрагментам), без падения."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    from pmoos.pipeline import volumes as V
    register_project("ПустойВ63")
    assert V.requisite_pools("ПустойВ63", ["6.1"]) == ()
    assert V.unsupported_requisites(K2, CTX, V.requisite_pools("ПустойВ63", ["6.1"])) == ["08.12.2025"]


def test_requisite_pools_reads_volume(tmp_path, monkeypatch):
    """Том-адресат из corr_sources — свидетель реквизита; слова тома берутся из памяти, пока том тот же."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from docx import Document
    from pmoos.paths import project_paths
    from pmoos.projects import register_project
    from pmoos.pipeline import volumes as V
    register_project("ТомВ63")
    cdir = project_paths("ТомВ63")["root"] / "corr_sources"
    cdir.mkdir(parents=True, exist_ok=True)
    d = Document()
    d.add_paragraph(VOL)
    d.save(str(cdir / "Раздел ПД №6_ООС_том 6.1.docx"))
    p1 = V.requisite_pools("ТомВ63", ["6.1"])
    assert len(p1) == 1 and " 06 88 " in p1[0]
    assert V.requisite_pools("ТомВ63", ["6.1"])[0] is p1[0]
    assert V.unsupported_requisites(K1, CTX, p1) == []
    assert V.requisite_pools("ТомВ63", ["6.2"]) == ()                 # другого тома нет
