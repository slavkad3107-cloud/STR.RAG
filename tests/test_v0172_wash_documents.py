"""Проверка переходов на искусственных листах, без документов пользователя."""
from copy import deepcopy

import pytest

from pmoos.output import wash_documents as documents


CODE = "УЧ-20/ООС"
WASH = "Сведения об установке мойки колёс (период реконструкции)"
DOCUMENTS = "Исходная, разрешительная документация"


def sample(*, extra=0, contents=None, protocol=None, equipment=None, wrong=None, thumb=False,
           image=True, next_title="", duplicate=False):
    # Создаём учебные страницы с нуля. Модуль переходов читает их только PDFium.
    fitz = pytest.importorskip("fitz")
    from pmoos.output.pdf_reference import _font_path

    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Не найден шрифт Windows для создания учебной книги.")
    if contents is None:
        contents = [f"Приложение 5. {WASH}. ........ 8",
                    "Приложение 5.1. Список запасных частей ....... 10",
                    f"Приложение 12. {DOCUMENTS}. ..... 11"]
    sections = {
        2: ["Содержание", *contents],
        4: ["Согласно протоколу исследования химического состава отхода",
            "строительства объекта-аналога, представлен в Приложении 12)."],
        5: ["Масса за расчётный период"],
        8: [equipment or f"Приложение 5. {WASH}."],
        9: [next_title],
        11: [protocol or f"Приложение 12. {DOCUMENTS}."],
    }
    if duplicate:
        sections[3] = sections[2]
    with fitz.open() as pdf:
        for _ in range(extra):
            pdf.new_page()
        for sheet in range(1, 13):
            page = pdf.new_page(width=700, height=800)

            def text(x, y, line):
                page.insert_text((x, y), line, fontname="S1", fontfile=font, fontsize=11)

            text(260, 774, "ИНОЙ/ООС" if wrong == ("code", sheet) else CODE)
            text(540, 774, "Лист")
            text(620, 774, str(sheet + int(wrong == ("stamp", sheet))))
            text(620, 22, str(sheet + int(wrong == ("corner", sheet))))
            for i, line in enumerate(sections.get(sheet, [])):
                if line:
                    text(65, 98 + 24*i, line)
            if sheet == 9 and image:
                end = 130 if thumb else 600
                page.insert_image(fitz.Rect(65, 140, end, end+80), stream=b"P6\n1 1\n255\n\x11\x22\x33")
        raw = pdf.tobytes()
    data = {"pages": 12+extra, "title": {"code": CODE}, "inputs": {"appendix": "12"},
            "hits": [{"page": sheet+extra, "sheet": sheet} for sheet in (4, 5)]}
    return raw, data


@pytest.mark.parametrize("extra", [0, 3])
def test_same_volume_and_exact_sheet_numbers(extra):
    raw, data = sample(extra=extra)
    before = deepcopy(data)
    expected = [("contents", 2), ("equipment", 8), ("scan", 9), ("protocol", 11)]
    assert documents.links(raw, data) == [dict(kind=k, page=n+extra, sheet=n) for k, n in expected]
    assert data == before


@pytest.mark.parametrize("bad,keep", [
    ({"duplicate": True}, []),
    ({"wrong": ("code", 2)}, []),
    ({"wrong": ("corner", 2)}, []),
    ({"wrong": ("stamp", 4)}, []),
    ({"wrong": ("code", 5)}, []),
    ({"wrong": ("stamp", 8)}, ["contents", "protocol"]),
    ({"wrong": ("corner", 8)}, ["contents", "protocol"]),
    ({"wrong": ("code", 8)}, ["contents", "protocol"]),
    ({"equipment": "Приложение 15. " + WASH}, ["contents", "protocol"]),
    ({"equipment": "Приложение 5. Мойка деталей."}, ["contents", "protocol"]),
    ({"protocol": "Приложение 12. Справка."}, ["contents", "equipment", "scan"]),
    ({"wrong": ("stamp", 11)}, ["contents", "equipment", "scan"]),
    ({"wrong": ("corner", 11)}, ["contents", "equipment", "scan"]),
    ({"wrong": ("code", 11)}, ["contents", "equipment", "scan"]),
    ({"next_title": "Приложение 6. Иные данные."}, ["contents", "equipment", "protocol"]),
    ({"wrong": ("corner", 9)}, ["contents", "equipment", "protocol"]),
    ({"wrong": ("stamp", 9)}, ["contents", "equipment", "protocol"]),
    ({"wrong": ("code", 9)}, ["contents", "equipment", "protocol"]),
    ({"image": False}, ["contents", "equipment", "protocol"]),
    ({"thumb": True}, ["contents", "equipment", "protocol"]),
])
def test_partial_or_manual(bad, keep):
    assert [r["kind"] for r in documents.links(*sample(**bad))] == keep


def test_contents_no_guess_and_duplicate():
    a, b = f"Приложение 5. {WASH} ..... 8", f"Приложение 12. {DOCUMENTS} ..... 11"
    assert not documents.links(*sample(contents=[a]))
    assert not documents.links(*sample(contents=[a, b, a, b]))
    assert not documents.links(*sample(contents=[a.replace(" 8", " 80"), b.replace(" 11", " 1")]))
    rows = documents.links(*sample(contents=[a, b, a.replace("5.", "7.")]))
    assert [r["kind"] for r in rows] == ["contents", "protocol"]
    rows = documents.links(*sample(contents=[a, b, "Приложение 7. Другой документ ..... 9"]))
    assert [r["kind"] for r in rows] == ["contents", "equipment", "protocol"]


def test_corrupt_source_or_stale_description():
    raw, data = sample()
    for item in [None, {}, dict(data, pages=11), dict(data, pages=True), dict(data, hits=[]),
                 dict(data, title={"code": "Код другого раздела"}),
                 dict(data, inputs={"appendix": "5"}), dict(data, inputs={"appendix": "12.1"}),
                 dict(data, inputs={"appendix": []}),
                 dict(data, hits=[data["hits"][0], dict(data["hits"][1], sheet=7)])]:
        assert not documents.links(raw, item)
    for payload in [None, b"", b"%PDF-1.6\nbroken"]:
        assert not documents.links(payload, data)


def test_pdfium_error_does_not_hide_calculation(monkeypatch):
    raw, data = sample()

    def fail(*args):
        raise RuntimeError("Страница недоступна")

    monkeypatch.setattr(documents, "_read", fail)
    assert documents.links(raw, data) == []


def test_wrapped_and_nested_labels():
    assert list(documents._entries([
        "приложение15.сведенияобустановке", "мойкиколес........18",
        "приложение15.2.такженеподходит....20", "приложение1.начало",
        "приложение19.документы.....23",
    ])) == [("15", "сведенияобустановкемойкиколес", 18), ("19", "документы", 23)]


@pytest.mark.parametrize("changed", ["", "file", "revision"])
def test_source_checks_after_links(monkeypatch, tmp_path, changed):
    import hashlib
    import os
    from pmoos.output import source_page, wash_review

    raw, data = sample(extra=1)
    digest = hashlib.sha256(raw).hexdigest()
    filename = "Учебный.pdf"
    file = tmp_path / "tmp_uploads" / filename
    file.parent.mkdir()
    file.write_bytes(raw)
    timestamp = file.stat()
    generation = 1

    def indexed(project, name, sha):
        assert (project, name, sha) == ("Тест", filename, digest)
        return tmp_path, generation

    original = documents.links
    called = []

    def during_read(buffer, result):
        nonlocal generation
        assert source_page._PDF_LOCK.locked() and buffer == raw
        links = original(buffer, result)
        called.append(len(links))
        if changed == "file":
            # Имя, размер и дата неизменны. Повторно проверяется также содержание.
            file.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            os.utime(file, ns=(timestamp.st_atime_ns, timestamp.st_mtime_ns))
        if changed == "revision":
            generation += 1
        return links

    monkeypatch.setattr(source_page, "_indexed", indexed)
    monkeypatch.setattr(wash_review, "analyze", lambda buffer, page: deepcopy(data))
    monkeypatch.setattr(documents, "links", during_read)
    if changed:
        with pytest.raises(ValueError) as error:
            source_page.read_page("Тест", filename, digest, 1, wash=True)
        assert str(error.value) == source_page._CHANGED
    else:
        response = source_page.read_page("Тест", filename, digest, 1, wash=True)
        assert response["documents"] == original(raw, data)
        assert response["sha256"] == digest
    assert called == [4]
