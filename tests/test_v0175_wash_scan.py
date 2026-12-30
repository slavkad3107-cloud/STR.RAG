"""Один полный проход по ООС, независимость дополнительных таблиц и привязка к байтам."""
from copy import deepcopy
import hashlib

import pytest

from pmoos.output import source_page as viewer, wash_review as review, wash_page as wp
from pmoos.output import wash_ledger, wash_water, wash_link_review as link
from tests.test_v0174_wash_pair import sample


@pytest.fixture(autouse=True)
def empty(monkeypatch):
    monkeypatch.setattr(viewer, "_WASH_LAST", {})


class Page:
    def __init__(self, number, value):
        self.number = number
        self.value = value
        self.reads = 0

    def get_text(self):
        self.reads += 1
        return self.value


@pytest.mark.parametrize("size", [2, 35, 101, 401, 1499])
@pytest.mark.parametrize("name,needle", [
    ("calculation", wp._PERIOD),
    ("ledger", wash_ledger._SECTION),
    ("water", "4.1\n"+wash_water._LABEL),
    ("composition", "Обозначение\nНаименование"),
])
def test_one_pass_keeps_late_duplicates(size, name, needle):
    doc = [Page(i, needle if i in (0, size-1) else "ничего") for i in range(size)]
    result = wp.scan(doc)
    assert result[name] == [1, size] and all(p.reads == 1 for p in doc)
    assert all(not values for k, values in result.items() if k != name)


def test_one_page_several_sections():
    text = "\n".join((wp._PERIOD, wash_ledger._SECTION, "4.1", wash_water._LABEL, "Обозначение", "Наименование"))
    page = Page(0, text)
    assert all(hit == [1] for hit in wp.scan([page]).values())
    assert page.reads == 1


def test_large_final_page_not_ignored():
    with pytest.raises(ValueError):
        wp.scan([Page(0, wp._PERIOD), Page(1, "а"*250000)])


def test_missing_original_message_applies_to_both_checks(tmp_path):
    from pmoos.output import staff_pos_review
    with pytest.raises(ValueError, match="расчёт в ООС") as err:
        staff_pos_review._files(tmp_path, [("Книга.pdf", "a"*64)], verify=True)
    assert "численность" not in str(err.value)


def call(raw, link_page=False):
    return viewer._wash_result(raw, 1, hashlib.sha256(raw).hexdigest(), link=link_page, payment=False)


def test_worker_and_rendered_results_stay_separate(monkeypatch):
    raw = sample()
    worker = review.page_review.run
    jobs = []
    def observe(data, page, kind, message):
        jobs.append(kind)
        return worker(data, page, kind, message)
    monkeypatch.setattr(review.page_review, "run", observe)
    first = call(raw)
    assert "composition" not in repr(first["inputs"])
    assert not any(k in first for k in ("_composition", "composition", "mapped", "data_request"))
    clean = deepcopy(first)
    first["title"]["pk"] = "9"
    first["hits"][0]["areas"].clear()
    mapped = call(raw, True)
    assert mapped["title"]["pk"] == "2" and mapped["mapped"]["token"] == "5.1.2"
    assert not any(k in mapped["inputs"] for k in ("_composition", "composition", "documents", "data_request"))
    assert jobs == ["wash"]
    standalone = link.analyze(raw)
    assert standalone == mapped
    mapped["mapped"]["token"] = "5.2.2"
    assert call(raw, True) == standalone
    assert call(raw) == clean
    assert jobs == ["wash", "wash_link"]


@pytest.mark.parametrize("problem", ["duplicate", "missing", "next", "mask", "white", "fragment", "second",
                                     "nostamp", "foreign", "covered", "changed", "drawing", "raster"])
def test_unconfirmed_composition_preserves_calculation(problem, monkeypatch):
    raw = sample(problem)
    # Дочерний процесс проверяем отдельно. Здесь его ответ передаём без запуска второго интерпретатора.
    def run(data, page, kind, message):
        assert kind == "wash"
        return review.validate(review._review(data), data)
    monkeypatch.setattr(review.page_review, "run", run)
    got = call(raw)
    assert got["inputs"]["units"] == 1
    assert len(got["hits"]) == 2 and got["hits"][0]["image"].startswith("data:image/png")
    with pytest.raises(ValueError, match="связать"):
        call(raw, True)


@pytest.mark.parametrize("part", ["pos", "oos"])
def test_pdfium_still_rechecks_composition(monkeypatch, part):
    raw = sample()
    data = review._review(raw)
    data["composition"][part]["records"][6][1][0] = 196
    monkeypatch.setattr(review.page_review, "run", lambda *args: review.validate(deepcopy(data), raw))
    assert call(raw)["inputs"]["units"] == 1
    with pytest.raises(ValueError, match="связать"):
        call(raw, True)


def test_stale_basis_must_not_serve_another_digest(monkeypatch):
    raw, changed = sample(), sample("covered")
    assert hashlib.sha256(raw).digest() != hashlib.sha256(changed).digest()
    call(raw)
    first = call(raw, True)
    with pytest.raises(ValueError):
        call(changed, True)
    call(changed)
    with pytest.raises(ValueError):
        call(changed, True)
    assert call(raw, True) == first
    assert len(viewer._WASH_LAST) <= 4


def test_failed_analysis_does_not_replace_previous_basis(monkeypatch):
    raw = sample()
    assert call(raw)["inputs"]["units"] == 1
    def stop(*args):
        raise ValueError("Разбор остановлен")
    monkeypatch.setattr(review.page_review, "run", stop)
    with pytest.raises(ValueError, match="остановлен"):
        call(raw+b"\n")
    assert call(raw, True)["mapped"]["token"] == "5.1.2"


def test_fee_uses_same_verified_ledger(monkeypatch):
    fitz = pytest.importorskip("fitz")
    from tests.test_v0138_wash_fee import sample_wash, sample_fee
    fees = sample_fee(stamp_code="122-П-2/ООС", first_sheet=24, pk="II", office="Отходы грунта")
    with fitz.open(filetype="pdf", stream=sample_wash(split=True)) as pdf, fitz.open(filetype="pdf", stream=fees) as payment:
        pdf.insert_pdf(payment, from_page=2)
        raw = pdf.tobytes()
    jobs = []
    real = review.page_review.run
    def observe(data, page, kind, message):
        jobs.append(kind)
        return real(data, page, kind, message)
    monkeypatch.setattr(review.page_review, "run", observe)
    initial = call(raw)
    assert initial["ledger"] and initial["ledger"]["table"] == "5.19"
    result = viewer._wash_result(raw, 1, hashlib.sha256(raw).hexdigest(), link=False, payment=True)
    assert result["transfer"]["table"] == "5.19" and jobs == ["wash", "fee"]
    assert call(raw) == initial
    assert jobs == ["wash", "fee"]


@pytest.mark.parametrize("module,attribute", [(wash_water, "extract"), (wash_ledger, "extract"), (link, "_extract")])
def test_optional_exception_only_affects_one_feature(monkeypatch, module, attribute):
    def fail(*args):
        raise RuntimeError("Нечитаемая таблица")
    monkeypatch.setattr(module, attribute, fail)
    raw = sample()
    result = review._review(raw)
    assert result["units"] == 1 and len(result["hits"]) == 2
    assert bool(result["composition"]) == (module is not link)
