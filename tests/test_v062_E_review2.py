# -*- coding: utf-8 -*-
"""v0.62, исполнитель E: перепроверка доработки R_E (R-E-11…17)."""
from __future__ import annotations

import ctypes
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def G():
    from pmoos.pipeline import section_gen
    return section_gen


# ───────────── R-E-11: имя переведённого файла и ссылки генерации ─────────────
def test_r11_converted_name_without_dot_and_refs_survive(G, tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    from pmoos.projects import register_project
    from pmoos.ingest import convert, uploads
    register_project("ИМЯ")

    def to_docx(src, dst_dir, prefer=None, timeout=900):
        out = Path(dst_dir) / (Path(src).stem + ".docx")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"DOCX")
        return {"path": out, "method": "soffice", "note": ""}
    monkeypatch.setattr(convert, "to_docx", to_docx)
    monkeypatch.setattr(convert, "soffice_path", lambda: "soffice")
    monkeypatch.setattr(uploads, "_WORD_OK", False)
    assert list(uploads.save_bytes("ИМЯ", "Справка ЦГМС.doc", b"DOC")) == ["Справка ЦГМС (из doc).docx"]
    assert list(uploads.save_bytes("ИМЯ", "Письмо.rtf", b"RTF")) == ["Письмо (из rtf).docx"]
    nm = "Справка ЦГМС (из doc).docx"
    ref = f"Фоновая концентрация диоксида азота — 0,054 мг/м³ [{nm}, стр. 1]."
    assert G._fix_refs(ref, {nm, "116-25С-ИЭИ.pdf"}) == ref                 # ссылка не ломается
    assert G._parse_refs(f"{nm}, стр. 1") == [(nm, [1])]
    assert G._pages_by_file([f"{nm} стр. 1", f"{nm} стр. 2"]) == f"{nm} — стр. 1, 2"
    # сверка страниц — по верному имени: ссылка на стр. 2 (значения там нет) исправляется на стр. 1
    pages = {(nm, "1"): ["Фоновая концентрация диоксида азота составляет 0,054 мг/м3."],
             (nm, "2"): ["Сведения о климате района."]}
    ctx = f"[{nm}, стр. 2] Сведения о климате района.\n\n[{nm}, стр. 1] Фоновая концентрация диоксида азота составляет 0,054 мг/м3."
    out = G.finalize_unit_text(f"Фоновая концентрация диоксида азота — 0,054 мг/м³ [{nm}, стр. 2].", "2.2", "Климат",
                               context=ctx, pages=pages, valid_pks=set(), files={nm})
    assert f"[{nm}, стр. 1]" in out and "не найден" not in out
    from pmoos.pipeline.volumes import volume_token
    assert volume_token("Раздел ПД №6_ООС_том 6.1 (из doc).docx") == "6.1"


# ───────────── R-E-12, R-E-14: пометка внутри строки — один проход, ссылка остаётся ─────────────
def test_r12_unmark_is_linear_on_100k(G):
    for line in ("текст ◈;" * 12500, "◈" * 100000, "а ◈ ВНЕСТИ: т. е. " * 5500, "x ◈ [" * 20000):
        t0 = time.time()
        G._unmark(line)
        G._incoherent(line, strict=True)
        G.mark_no_refs(line)
        assert time.time() - t0 < 1.0, (line[:20], time.time() - t0)


S23 = ("Расстояние до жилой застройки составляет ◈ ВНЕСТИ: расстояние [ПЗ.pdf, с. 5].\n"
       "Ближайший водный объект — ◈ ВНЕСТИ: название и расстояние [ИГМИ.pdf, с. 3].")


def test_r14_inline_mark_keeps_following_ref(G):
    assert G._unmark("Расстояние составляет ◈ ВНЕСТИ: расстояние [ПЗ.pdf, с. 5].") == "Расстояние составляет [ПЗ.pdf, с. 5]."
    assert G._unmark("Уровни шума ◈ ВНЕСТИ: по ПК 2; по ПК 1 — 65 дБА.") == "Уровни шума  по ПК 1 — 65 дБА."
    assert G._unmark("◈ ВНЕСТИ: данные о фоне [ИЭИ.pdf, с. 5].") == ""            # пометка строкой — вся строка
    assert G._incoherent(S23) == ""                                             # законный ответ — не заглушка
    assert G.mark_no_refs(S23, ai_text=S23) == S23                               # ссылки на источник есть


# ───────────── R-E-13: повторы — по тексту без ссылок ─────────────
def test_r13_loop_with_refs_is_caught_legit_list_is_not(G):
    loop_refs = "\n".join(["Воздействие на атмосферный воздух допустимое [ПЗ.pdf, с. 3]."] * 12)
    assert "повторена 12 раз" in G._incoherent(loop_refs)
    s28 = "\n".join(f"{h}. Воздействие оценивается как допустимое по расчёту [ПЗ.pdf, с. {i}]."
                    for i, h in enumerate(("Атмосферный воздух", "Поверхностные воды", "Почвы", "Растительность",
                                           "Животный мир", "Недра"), start=3))
    assert G._incoherent(s28) == ""


# ───────────── R-E-15: окно «проверяю…» закрывается всегда ─────────────
def test_r15_note_closes_even_if_window_appears_late(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STRRAG_NO_MSGBOX", raising=False)
    import app.gui.server as S
    monkeypatch.setattr(S, "_UI_NOTES", True)
    st = {"shown": False, "closed": threading.Event(), "box_calls": 0}
    user32 = ctypes.windll.user32

    def fake_box(h, text, title, flags):          # окно появляется с опозданием 0,8 с и ждёт закрытия
        st["box_calls"] += 1
        time.sleep(0.8)
        st["shown"] = True
        st["closed"].wait(10)
        return 1

    def fake_enum(tid, proc, lparam):
        if st["shown"]:
            proc(4242, 0)
        return True

    def fake_post(hwnd, msg, wp, lp):
        if hwnd == 4242 and msg == 0x0010:
            st["closed"].set()
        return True
    monkeypatch.setattr(user32, "MessageBoxW", fake_box)
    monkeypatch.setattr(user32, "EnumThreadWindows", fake_enum)
    monkeypatch.setattr(user32, "PostMessageW", fake_post)
    close = S._start_note("Программа уже запущена или порт занят — проверяю…")
    time.sleep(0.1)
    t0 = time.time()
    close()                                       # проверка кончилась раньше, чем окно появилось
    assert st["closed"].is_set() and time.time() - t0 < 5   # окно всё равно закрыто


# ───────────── R-E-16: перечень «Забрать» — файлы настроек, справочника, выгрузок ─────────────
def test_r16_preview_names_own_files(tmp_path, monkeypatch):
    root = tmp_path / "данные"
    root.mkdir()
    monkeypatch.setenv("PMOOS_DATA_DIR", str(root))
    monkeypatch.setenv("COMPUTERNAME", "PK1")
    from pmoos.core import transfer as T
    monkeypatch.setattr(T, "_acquire_qdrant", lambda: (type("L", (), {"close": lambda s: None})(), ""))
    (root / "projects" / "A").mkdir(parents=True)
    (root / "projects.json").write_text(json.dumps({"A": "A"}), encoding="utf-8")
    (root / "projects" / "A" / "answers.json").write_text("{}", encoding="utf-8")
    (root / "config.yaml").write_text("ai: pk1\n", encoding="utf-8")
    cloud = tmp_path / "облако" / "STR.RAG_BASE"
    assert T.sync_out(str(cloud))[0]
    (root / "normatives_user.yaml").write_text("- свой норматив\n", encoding="utf-8")   # после выгрузки — только тут
    (root / "exports").mkdir()
    (root / "exports" / "A.zip").write_bytes(b"zip")
    (cloud / "config.yaml").write_text("ai: pk2-другой\n", encoding="utf-8")            # в облаке — другой
    pv = T.sync_in_preview(str(cloud))
    assert "normatives_user.yaml (свой справочник нормативов)" in pv["text"]
    assert "exports\\ (выгрузки объектов)" in pv["text"]
    assert "Будут заменены облачными: config.yaml (настройки программы)" in pv["text"]
    assert pv["needs_confirm"]


# ───────────── R-E-17: страница генерации — один счёт ─────────────
_STUBS = r"""
const _els = {};
function _el(id) {
  if (!_els[id]) _els[id] = {id, innerHTML: "", textContent: "", value: "", disabled: false, dataset: {},
    style: {}, classList: {toggle(){}, contains(){ return false; }, add(){}, remove(){}}, appendChild(){}, after(){}};
  return _els[id];
}
globalThis.document = {getElementById: _el, createElement: () => _el("tmp"), querySelectorAll: () => []};
globalThis.localStorage = {getItem: () => null, setItem(){}};
globalThis.setInterval = () => 0;
globalThis.window = globalThis;
globalThis._state = {error: "старт страницы в проверке не нужен"};
globalThis.fetch = async (url) => ({json: async () => _state});
"""
_CHECK = r"""
(async () => {
  await new Promise(r => setTimeout(r, 30));
  P = "ОБ";
  _el("genBox");
  _state = {status: "partial", done: 31, total: 31, message: "Сформировано 26 из 31; 5 — сбой ИИ/поиска (2.3); повторный запуск сделает только их → Г.docx", output: "x"};
  await pollGen();
  const partial = _el("genBox").innerHTML;
  _state = {status: "running", done: 7, total: 31, message: "Подраздел 2.7"};
  await pollGen();
  console.log(JSON.stringify({partial, running: _el("genBox").innerHTML}));
})();
"""


def test_r17_gen_page_one_count(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
    f = tmp_path / "page.js"
    f.write_text(_STUBS + "\n" + js + "\n" + _CHECK, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:600]
    out = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    assert "31/31" not in out["partial"] and "Сформировано 26 из 31" in out["partial"]
    assert "7/31 глав" in out["running"]                       # во время работы — ход, как раньше
