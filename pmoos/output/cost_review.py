"""Проверка итогов 7.6 без подстановки новых сумм или выбора применимых ставок."""
from __future__ import annotations

from contextlib import closing
import hashlib
import re
import sys

from . import cost_page as cp, fee_page as grid, fee_review as fee, page_review
from . import air_payment_page, source_page, staff_review, table_image, wash_fee, wash_review
from ..pipeline import fee_review as arithmetic


def _review(raw):
    import fitz
    with fitz.open(filetype="pdf", stream=raw) as doc:
        title = staff_review._title(doc)
        result = grid.extract(doc, title["pk"])
        result.update(page_count=len(doc), digest=hashlib.sha256(raw).hexdigest())
        hits = cp.extract(doc, result)
        try:
            air = cp.extract_air(doc, result)
        except (ValueError, TypeError, AttributeError, RuntimeError, KeyError, IndexError, ArithmeticError):
            air = None
        try:
            note = air_payment_page.extract_note(doc, air) if air else None
        except (ValueError, TypeError, AttributeError, RuntimeError, KeyError, IndexError, ArithmeticError):
            note = None
    return dict(fee=result, hits=hits, air=air, note=note)


def validate(result, raw):
    charge = fee.validate(result["fee"], raw)
    cp.require(set(result) == {"fee", "hits", "air", "note"})
    hits = result["hits"]
    summary = cp.unpack(hits, charge)
    cp.require(hits[0]["size"] == charge["hits"][1]["size"])
    cp.require(hits[0]["lines"][4] == charge["hits"][1]["lines"][3]
               and hits[0]["boxes"][4] == charge["hits"][1]["boxes"][3])
    source = wash_fee._totals(charge["table"]["items"])[0]
    mark = charge["marks"][source["index"]]
    cp.require(mark["page"] == hits[0]["page"])
    summary["waste_source"] = cp._loc(hits[0], mark["rect"], value=source["value"], text=source["label"])
    summary["waste_match"] = arithmetic._value(summary["waste"]["value"]) == arithmetic._value(source["value"])
    try:
        air = cp.unpack_air(result["air"], charge, summary)
    except (TypeError, ValueError, AttributeError, IndexError, KeyError, ArithmeticError):
        air = None
    return dict(result, summary=dict(summary, source_air=air))


def _same_text(value, actual):
    if wash_review._same_text(value, actual):
        return True
    # В шрифте сводки знак * имеет код 13. Пару CRLF оставляем переносом.
    if value.count("*") != 1 or len(re.findall(r"\r(?!\n)", actual)) != 1:
        return False
    return fee._same_text(value.replace("*", "†"), re.sub(r"\r(?!\n)", "†", actual))


def _images(raw, charge, hits, *, air=False):
    import pypdfium2 as pdfium
    fee._verify(raw, dict(title=charge["title"], page_count=charge["page_count"], hits=hits),
                _same_text)
    result = []
    with closing(pdfium.PdfDocument(raw)) as pdf:
        for hit in hits:
            if hit["page"] == charge["hits"][-1]["page"]:
                image = charge["hits"][-1]["image"]
            else:
                pages, image = source_page._render(raw, hit["page"])
                cp.require(pages == charge["page_count"])
            table_image.verify(pdf, hit, image, air=air)
            if hit["page"] != charge["hits"][-1]["page"]:
                result.append(dict(page=hit["page"], sheet=hit["sheet"], size=hit["size"], image=image))
    return result


def analyze(raw, page=1):
    report = page_review.run(raw, page, "cost", cp.ERROR)
    charge, summary = report["fee"], report["summary"]
    try:
        fee._verify(raw, charge)
        view = fee._present(raw, charge)
        summary["hits"] = _images(raw, charge, report["hits"])
    except Exception as exc:
        raise ValueError(cp.ERROR) from exc
    if summary["source_air"]:
        try:
            summary["hits"].extend(_images(raw, charge, [report["air"]], air=True))
        except Exception:
            # При неподтверждённом листе 7.4 сохраняется перенос из 7.5 и сумма двух строк 7.6.
            summary["source_air"] = None
        else:
            air_payment_page.attach(raw, charge, report["air"], report["note"], summary["source_air"],
                                    summary["hits"][-1]["image"], _same_text)
    return dict(view, summary=summary)


def inspect(project, answer, shown_sha):
    if not isinstance(shown_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", shown_sha):
        raise ValueError(fee._CHANGED)
    result = fee._inspect_volume(project, answer, wash_review.requested(answer), shown_sha=shown_sha, fee_summary=True)
    if result.get("sha256") != shown_sha:
        raise ValueError(fee._CHANGED)
    return result


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read()))
