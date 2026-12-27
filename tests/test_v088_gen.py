"""Регрессии Т7. Одинаковый номер тома не разрешает перенос страницы между редакциями."""
import json
import os
from types import SimpleNamespace

import pytest

from pmoos.pipeline import section_gen as gen
from pmoos.pipeline import volumes
from pmoos.projects import register_project

OLD = "Раздел ПД №5_ПОС1_том 5.1.1.1.pdf"
ACTIVE = "Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf"
REF = f"Тома ООС 6.2 и 6.3 [{OLD}, стр. 7]"
FRAG = "Участок расположен за пределами населённого пункта на равнинной территории. "


def hit(name=ACTIVE, text=FRAG):
    return {"text": text, "payload": {"file": name, "text": text, "loc": "стр. 126"}}


@pytest.mark.parametrize("a,b", [
    (OLD, ACTIVE), ("Том 6.11.pdf", "Том 6.1.1.pdf"), ("ПОС 5.11.1.pdf", "ПОС 5.1.1.1.pdf"),
    ("Р 12 3.pdf", "Р 123.pdf"), ("АБ.docx", "А-Б.docx"), ("А-Б.pdf", "А_Б.pdf"),
    ("Том 6.1.pdf", "Том 6.1.docx"), ("архив/Том 6.pdf", "выдано/Том 6.pdf"),
])
def test_three_resolvers_use_identical_boundaries(a, b):
    pages = {(b, "7"): ["Состав проекта и перечень томов"]}
    for fs in (gen._Files({b}), gen._Src("", pages), gen._VnIndex(pages)):
        assert fs.resolve(a) is None
        assert fs.resolve(b) == b


def test_t7_three_good_addresses_and_disputed_third():
    text = (f"[ТКР.pdf, стр. 24; {ACTIVE}, стр. 126; {OLD}, стр. 93; ООС.pdf, стр. 98]")
    files = {"ТКР.pdf", "ООС.pdf", ACTIVE}
    result = gen._fix_refs(text, files)
    assert gen._line_refs(result) == [("ТКР.pdf", [24]), (ACTIVE, [126]), ("ООС.pdf", [98])]
    assert OLD + ", стр. 93" in result and gen._mark_stats(result) == {"источник": 1}
    assert gen._fix_refs(result, files) == result
    assert gen._fix_refs(text, files | {OLD}) == text
    assert gen._sources_of([hit(OLD), hit()], gen._Files(files)) == [ACTIVE + " стр. 126"]


@pytest.mark.parametrize("line,good", [
    ("[ТКР.pdf, стр. 7; НЕТ.pdf, стр. 93; стр. 126]", [7]),
    ("[НЕТ.pdf, стр. 93, ТКР.pdf, стр. 7]", [7]),
    ("[ТКР.pdf, стр. 7, НЕТ.pdf, стр. 93]", [7]),
    ("[ТКР.pdf, стр. 38, 445; стр. 7; НЕТ.pdf, стр. 93]", [7, 38, 445]),
    ("[НЕТ.pdf, стр. 93; стр. 126; ТКР.pdf, стр. 7–8]", [7, 8]),
    ("[НЕТ.pdf, стр. 93; ТКР.pdf, стр. 7 (таблица), стр. 54]", [7, 54]),
])
def test_pages_stay_with_their_source(line, good):
    result = gen.finalize_unit_text(line, "9.1", "Отходы", files={"ТКР.pdf"})
    assert gen._line_refs(result) == [("ТКР.pdf", good)]
    assert "◈ ПРОВЕРИТЬ" in result and "НЕТ.pdf" in result and "93" in result


def test_empty_index_and_missing_file_never_validate_each_other():
    assert "◈ ПРОВЕРИТЬ" in gen._fix_refs(REF, set())
    assert gen._Files(set()).resolve(OLD) is None
    assert gen._fix_refs(REF, None) == REF
    assert gen._line_refs(gen._fix_refs(REF, {ACTIVE})) == []
    long = "[" + "ТКР.pdf, стр. 7; " * 30 + "НЕТ.pdf, стр. 93]"
    assert "◈ ПРОВЕРИТЬ" in gen._fix_refs(long, {"ТКР.pdf"})


def test_same_basename_and_normalization_collision():
    for a, b, q in [("А/ПОС.pdf", "Б/ПОС.pdf", "ПОС.pdf"),
                    ("а-б.pdf", "А-Б.pdf", "А‑б.pdf")]:
        fs = gen._Files({a, b})
        assert fs.resolve(q) is None and fs.resolve(a) == a and fs.resolve(b) == b
    assert gen._Files({"А/ПОС.pdf"}).resolve("ПОС.pdf") == "А/ПОС.pdf"
    assert gen._Files({"116-25С-ИЭИ.pdf"}).resolve("116‑25С‑ИЭИ.pdf") == "116-25С-ИЭИ.pdf"


def change(project, current):
    group = {"current_file": current, "versions": [
        {"file": f, "is_current": f == current} for f in (ACTIVE, OLD)]}
    gen.project_paths(project)["versions"].write_text(json.dumps({"groups": {"POS": group}}), "utf8")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    p = "Генерация"
    register_project(p)
    gen.project_paths(p)["index_state"].write_text(json.dumps({"files": {OLD: {}, ACTIVE: {}}}), "utf8")
    change(p, ACTIVE)
    units = gen.form_units("OOS")
    monkeypatch.setattr(gen, "form_units", lambda target: units[:1])
    return p


def test_corpus_and_indicators_recheck_inactive_variants(project, monkeypatch):
    from pmoos.data import registry
    pages = gen._corpus_pages(project, SimpleNamespace(
        texts=["старый", FRAG], payloads=[hit(OLD)["payload"], hit()["payload"]]))
    assert list(pages) == [(ACTIVE, "126")]
    assert gen._corpus_pages(project) == pages
    def variant(name, val):
        return {"sources": [{"file": name, "loc": "стр. 93", "section": "POS"}],
                "count": 5 if name == OLD else 1, "value": val, "unit": "чел."}
    raw = {"workers": {"value": "57", "unit": "чел.", "provenance": {"file": OLD},
                       "variants": [variant(OLD, "57"), variant(ACTIVE, "82")]}}
    monkeypatch.setattr(registry, "load_registry", lambda p: {"indicators": raw})
    monkeypatch.setattr(volumes, "pk_of", lambda *args: "1")
    monkeypatch.setattr(volumes, "oos_volumes", lambda *args: {"6.1": "1.pdf", "6.2": "2.pdf"})
    data = gen._generation_indicators(project)
    assert data["workers"]["value"] == ""
    assert len(data["workers"]["variants"]) == 1
    assert raw["workers"]["value"] == "57" and len(raw["workers"]["variants"]) == 2
    for human in (False, True):
        txt = " ".join(gen._passport_lines(project, human=human))
        assert ACTIVE in txt and OLD not in txt and "82" in txt and "57" not in txt
    change(project, OLD)
    assert gen._base_files(project) == {OLD}
    assert (ACTIVE, "126") not in gen._corpus_pages(project)


@pytest.mark.parametrize("raw", ["{", "[]", '{"groups":{"a":{"versions":[]}}}'])
def test_unreadable_registry_does_not_restore_all_files(project, raw):
    gen.project_paths(project)["versions"].write_text(raw, "utf8")
    with pytest.raises(ValueError):
        gen._base_files(project)


def test_signature_sees_same_size_cache_change(project):
    def sig():
        return gen._partial_sig("OOS", "", [], project=project, object_type="линейный", indicators_t="")
    path = gen._partial_path(project).parent / "bm25_corpus.pkl"
    path.write_bytes(b"first")
    before, stamp = sig(), path.stat().st_mtime_ns
    path.write_bytes(b"other")
    os.utime(path, ns=(stamp, stamp))
    assert sig() != before


@pytest.mark.parametrize("reason", ["inactive", "conflict", "error"])
def test_failed_retrieval_cannot_be_cached_as_no_data(project, reason):
    h = hit(OLD if reason == "inactive" else ACTIVE, "Непроверенные сведения")
    if reason == "conflict":
        h["source_conflict"] = True
    if reason == "error":
        h["payload"]["error"] = "сбой чтения"
    assert gen._sources_of([h], gen._Files({ACTIVE})) == []
    if reason != "inactive":
        assert "Непроверенные" not in gen._fragments_text([h])
    def chat(*args, **kwargs):
        pytest.fail("Запрос по неактуальному источнику")
    gen.run_section_gen(project, "OOS", retrieve=lambda q: [h], chat=chat, object_type="линейный")
    assert gen.read_state(project)["status"] == "partial"
    assert not gen._partial_path(project).exists()


def test_write_guard_preserves_existing_word_and_context(project):
    out = gen.project_paths(project)["out"] / "Прежний.docx"
    out.parent.mkdir(exist_ok=True, parents=True)
    out.write_bytes(b"existing")
    sig = gen._source_signature(project)
    change(project, OLD)
    with pytest.raises(RuntimeError, match="редакции"):
        gen._write_docx(project, "OOS", "Раздел", [], "", out_path=out, source_sig=sig)
    assert out.read_bytes() == b"existing" and not list(out.parent.glob("*.tmp.docx"))


def test_first_retrieval_second_pass_and_real_docx(project, capsys):
    import hashlib
    from docx import Document
    before = gen.context_path(project)
    before.write_text('{"legacy":true}', "utf8")
    seen = []
    def retrieve(q):
        return [hit(OLD, "ЧУЖАЯ РЕДАКЦИЯ"), hit()]
    retrieve.target = lambda q: [hit(OLD, "ЧУЖАЯ РЕДАКЦИЯ"), hit()]
    def corpus():
        fp = gen._partial_path(project).parent / "bm25_corpus.pkl"
        if not fp.exists():
            fp.write_bytes(b"created")
        return SimpleNamespace(texts=[FRAG], payloads=[hit()["payload"]])
    retrieve.corpus = corpus
    def chat(cfg, messages, **kwargs):
        seen.append(messages[1]["content"])
        if len(seen) == 1:
            return "СТАТУС: НЕДОСТАТОЧНО — нужно: состав проекта"
        return "СТАТУС: ДОСТАТОЧНО\n" + FRAG + REF + ". Рельеф равнинный."
    out = gen.run_section_gen(project, retrieve=retrieve, chat=chat, object_type="линейный")
    assert len(seen) >= 2 and all("ЧУЖАЯ РЕДАКЦИЯ" not in p and OLD not in p and ACTIVE in p for p in seen)
    text = "\n".join(p.text for p in Document(out).paragraphs)
    assert "◈ ПРОВЕРИТЬ" in text and OLD in text and ACTIVE + ", стр. 7" not in text
    assert "Проверьте ссылки" in gen.read_state(project)["message"]
    log = capsys.readouterr().out
    assert "источник 1" in log and OLD + ", стр. 7" in log
    info = json.loads(gen.context_path(project).read_text("utf8"))
    assert info["document_sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
    assert info["source_signature"] == gen._source_signature(project)
    history = [json.loads(p.read_text("utf8")) for p in (before.parent / "section_gen_history").glob("*.json")]
    assert info in history and {"legacy": True} in history
    item = next(iter(info["units"].values()))
    assert OLD in item["raw"] and OLD not in item["fragments"]
    assert len(item["review"]) == 1 and OLD in item["review"][0]
    assert item["sources"] == [ACTIVE + " стр. 126"]



def merged():
    a, b = "Превышения отсутствуют, −8,3 дБА", "Иной контрольный показатель"
    parts = [{"id": "prev", "file": ACTIVE, "loc": "стр. 61", "start": 0, "end": len(a)},
             {"id": "own", "file": ACTIVE, "loc": "стр. 62", "start": len(a)+3, "end": len(a)+3+len(b)}]
    return {"text": a + "\n…\n" + b, "payload": {"file": ACTIVE, "loc": "стр. 62", "text": b},
            "id": "own", "parts": parts, "hit_offset": len(a)+3, "expanded_from": ["prev", "own"]}


def test_adjacent_page_not_attributed_to_central_address():
    h = merged()
    shown = []
    text = gen._fragments_text([h], addresses=shown)
    assert shown == gen._sources_of([h]) == [ACTIVE+" стр. 61", ACTIVE+" стр. 62"]
    assert gen._ctx_sources(text) == [(ACTIVE, 61, "Превышения отсутствуют, −8,3 дБА"),
                                      (ACTIVE, 62, "Иной контрольный показатель")]
    shown.clear()
    text = gen._fragments_text([h], 95, addresses=shown)
    assert "−8,3" not in text and "контрольный" in text
    assert len(text) <= 95 and shown == [ACTIVE+" стр. 62"]


@pytest.mark.parametrize("kind", ["overlap", "wrong_file", "missing", "no_address", "wrong_id"])
def test_neighbors_fail_closed(kind):
    h = merged()
    if kind == "overlap":
        h["parts"][0]["end"] += 5
    elif kind == "wrong_file":
        h["parts"][0]["file"] = OLD
    elif kind == "missing":
        h.pop("parts")
    elif kind == "no_address":
        h["parts"][0].pop("loc")
    else:
        h["id"] = "alien"
    assert "−8,3" not in gen._fragments_text([h])
    assert not any("61" in s for s in gen._sources_of([h]))


def test_same_page_keeps_original_window():
    h = merged()
    h["parts"][0]["loc"] = "стр. 62"
    assert gen._sources_of([h]) == [ACTIVE + " стр. 62"]
    assert gen._fragments_text([h]) == f"[{ACTIVE}, стр. 62] " + gen._hit_window(h, 1500)
