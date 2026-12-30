# -*- coding: utf-8 -*-
"""v0.62, исполнитель E: доработка по независимой проверке R_E (пп. 1–10)."""
from __future__ import annotations

import io
import json
import re
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest


# ───────────── п. 1 (D-13): одна копия, место на диске, служебные папки ─────────────
@pytest.fixture
def tr(tmp_path, monkeypatch):
    root = tmp_path / "данные"
    root.mkdir()
    monkeypatch.setenv("PMOOS_DATA_DIR", str(root))
    monkeypatch.setenv("COMPUTERNAME", "PK1")
    from pmoos.core import transfer as T
    monkeypatch.setattr(T, "_acquire_qdrant", lambda: (type("L", (), {"close": lambda s: None})(), ""))

    def w(rel, text, base=root):
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    w("projects.json", json.dumps({"A": "A"}))
    w("projects/A/answers.json", '{"a": "v1"}')
    return T, root, tmp_path / "облако" / "STR.RAG_BASE", w


def test_r1_service_dirs_not_transferred_backed_up_or_deleted(tr):
    T, root, cloud, w = tr
    w("_trash/старый объект/answers.json", "удалённый")
    w("_проверка_ОПОЧКА/скрипт.py", "print(1)")
    w("_wt_v062/код.py", "x = 1")
    ok, msg = T.sync_out(str(cloud))
    assert ok, msg
    assert not any(p.name.startswith("_") and p.is_dir() for p in cloud.iterdir())   # в облако не ушли
    ok, msg = T.sync_in(str(cloud), force=True)
    assert ok, msg
    bdir = T._backup_dir()
    assert (bdir / "projects").exists() and not (bdir / "_проверка_ОПОЧКА").exists()  # в копию не ушли
    assert (root / "_проверка_ОПОЧКА" / "скрипт.py").exists()                         # /MIR их не удалил
    assert (root / "_trash" / "старый объект" / "answers.json").exists()


def test_r1_no_space_for_backup_refuses_and_says_how_much(tr, monkeypatch):
    import shutil
    T, root, cloud, w = tr
    assert T.sync_out(str(cloud))[0]
    monkeypatch.setattr(shutil, "disk_usage", lambda p: type("U", (), {"free": 512 * 1024 ** 2})())
    ok, msg = T.sync_in(str(cloud), force=True)
    assert not ok and "Мало места на диске" in msg and "нужно 2.0 ГБ" in msg and "свободно 0.5 ГБ" in msg
    assert not (root.parent / (root.name + ".backups")).exists()


def test_r1_legacy_backup_removed_after_first_dated(tr):
    T, root, cloud, w = tr
    legacy = root.parent / (root.name + ".backup")
    (legacy / "projects").mkdir(parents=True)
    assert T.sync_out(str(cloud))[0]
    ok, msg = T.sync_in(str(cloud), force=True)
    assert ok, msg
    assert not legacy.exists() and T._backup_dir().parent.name.endswith(".backups")


def test_r1_old_manifest_counting_service_dirs_still_accepted(tr):
    """Выгрузка версии до v0.62 считала в манифесте и папки «_*» — «Забрать» её принимает."""
    T, root, cloud, w = tr
    assert T.sync_out(str(cloud))[0]
    w("_trash/x.json", "{}", cloud)
    n, b = T._measure(cloud, legacy=True)
    man = json.loads((cloud / T.MANIFEST_NAME).read_text(encoding="utf-8"))
    man.pop("schema", None)
    man.pop("id", None)
    man.pop("content_sha256", None)
    man.update(version="0.61.0", files=n, bytes=b)
    (cloud / T.MANIFEST_NAME).write_text(json.dumps(man), encoding="utf-8")
    ok, msg = T.sync_in(str(cloud), force=True)
    assert ok, msg


# ───────────── пп. 2, 4, 5 (D-15): ссылки ИИ, повторы, пометка внутри строки ─────────────
@pytest.fixture
def G():
    from pmoos.pipeline import section_gen
    return section_gen


def test_r2_no_refs_decided_by_ai_text_not_program_caption(G):
    ai = "Плата за размещение отходов рассчитывается по постановлению с коэффициентом 1,19."
    final = ai + "\nТаблица — Плата за отходы ПК 1 (по табл. 7.5 тома [Раздел ПД №6_ООС_том 6.1.pdf, стр. 109–110])"
    assert G.mark_no_refs(final, ai_text=ai).startswith(G.NO_REFS_MARK)
    assert G.mark_no_refs(final) == final                              # по готовому тексту — подпись «спасала»
    ai2 = ai + " [ПЗ.pdf, стр. 4]"
    assert G.mark_no_refs(final, ai_text=ai2) == final


S28 = ("Атмосферный воздух. Воздействие оценивается как допустимое по расчёту [ПЗ.pdf, с. 3].\n"
       "Поверхностные воды. Воздействие оценивается как допустимое по расчёту [ПЗ.pdf, с. 4].\n"
       "Почвы. Воздействие оценивается как допустимое по расчёту [ПЗ.pdf, с. 5].\n"
       "Растительность. Воздействие оценивается как допустимое по расчёту [ПЗ.pdf, с. 6].\n"
       "Животный мир. Воздействие оценивается как допустимое по расчёту [ПЗ.pdf, с. 7].\n"
       "Недра. Воздействие оценивается как допустимое по расчёту [ПЗ.pdf, с. 8].")


def test_r4_legit_list_with_same_phrase_is_not_repeats(G):
    assert G._incoherent(S28) == "" and G._incoherent(S28, strict=True) == ""
    loop = "Выбросы в период эксплуатации не нормируются. " * 20
    assert "повторена" in G._incoherent(loop)
    assert "повторена" in G._incoherent("Участок расположен в Опочецком округе Псковской области у дороги. " * 12)


S24 = ("### Шум\nУровни шума от техники ◈ ВНЕСТИ: уровни шума по ПК 2 [Шум.pdf, с. 3]; "
       "по ПК 1 — 65 дБА [Шум.pdf, с. 2].")


def test_r5_inline_mark_cuts_only_the_mark(G):
    assert G._incoherent(S24) == ""
    # перепроверка R-E-14: пометка кончается перед ссылкой — ссылка на источник остаётся
    assert G._unmark("Уровни шума ◈ ВНЕСТИ: по ПК 2 [Шум.pdf, с. 3]; по ПК 1 — 65 дБА.") == \
        "Уровни шума [Шум.pdf, с. 3]; по ПК 1 — 65 дБА."
    assert G._unmark("◈ ВНЕСТИ: данные о фоне; ещё данные.") == ""
    assert G._unmark("Фон ◈ ВНЕСТИ: данные о фоне [ИЭИ.pdf, с. 5]. Рельеф равнинный.") == \
        "Фон [ИЭИ.pdf, с. 5]. Рельеф равнинный."
    assert G.mark_no_refs(S24, ai_text=S24) == S24                    # ссылка вне пометки — есть


# ───────────── пп. 6, 7 (D-15): сбой поиска по томам раздела; один счёт ─────────────
GOOD = ("СТАТУС: ДОСТАТОЧНО\nУчасток расположен в Опочецком округе Псковской области вне населённых пунктов "
        "[ИЭИ.pdf, стр. 38]. Рельеф участка равнинный [ИЭИ.pdf, стр. 38].")
FRAG = "Участок расположен в Опочецком округе Псковской области вне населённых пунктов. Рельеф участка равнинный."


def _hit(q):
    return [{"text": FRAG, "payload": {"file": "ИЭИ.pdf", "loc": "стр. 38", "page_number": 38, "text": FRAG}}]


def _unit(msgs) -> str:
    u = next((m["content"] for m in msgs if m["role"] == "user"), "")
    m = re.search(r"ПОДРАЗДЕЛ (\d+(?:\.\d+)?):", u)
    return m.group(1) if m else "?"


def _doc_text(path) -> str:
    from docx import Document
    d = Document(str(path))
    return "\n".join(p.text for p in d.paragraphs) + "\n" + "\n".join(
        c.text for t in d.tables for row in t.rows for c in row.cells)


def _gen_env(tmp_path, monkeypatch, name):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    register_project(name)


def test_r6_target_search_failure_is_search_failure(G, tmp_path, monkeypatch):
    _gen_env(tmp_path, monkeypatch, "ТОМА")

    def retrieve(q):
        return _hit(q)

    def target(q):
        target.last_error = "Локальная база Qdrant занята другим процессом"
        return []
    retrieve.target = target

    def chat(cfg, msgs, **kw):
        return "СТАТУС: НЕДОСТАТОЧНО — нужно: расчёт выбросов из тома ООС" if _unit(msgs) == "5.1" else GOOD
    out = G.run_section_gen("ТОМА", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    txt = _doc_text(out)
    i = txt.index("5.1.")
    assert "сбой поиска по базе проекта (поиск по томам раздела: Локальная база Qdrant занята" in txt[i:i + 400]
    st = G.read_state("ТОМА")
    assert st["status"] == "partial" and "5.1" in st["message"]


def test_r7_one_count_everywhere(G, tmp_path, monkeypatch):
    """2.1: 2-й заход сорвался, повтор дал текст — СФОРМИРОВАН, помечен «повторить»; 5.1 — ИИ недоступен (не
    сформирован). Счёт «30 из 31» — в состоянии, имени файла и строке документа; повтор переспросит 2.1 и 5.1."""
    _gen_env(tmp_path, monkeypatch, "СЧЁТ")

    def retrieve(q):
        return _hit(q)
    retrieve.target = lambda q: _hit(q)
    n21 = {"k": 0}
    partial = ("СТАТУС: ЧАСТИЧНО\nРельеф участка равнинный, отметки изменяются незначительно [ИЭИ.pdf, стр. 38]. "
               "Участок расположен вне границ населённых пунктов [ИЭИ.pdf, стр. 38].")

    def chat(cfg, msgs, **kw):
        u = _unit(msgs)
        if u == "5.1":
            raise RuntimeError("Request timed out")
        if u == "2.1":
            n21["k"] += 1
            if n21["k"] == 1:
                return "СТАТУС: НЕДОСТАТОЧНО — нужно: отметки рельефа"
            if n21["k"] == 2:
                raise RuntimeError("Connection error")
            return partial
        return GOOD
    out = G.run_section_gen("СЧЁТ", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    st = G.read_state("СЧЁТ")
    assert out.name == "ГЕНЕРАЦИЯ_OOS_СЧЁТ_НЕПОЛНЫЙ_30-из-31.docx"
    assert st["message"].startswith("Сформировано 30 из 31; 1 — сбой ИИ/поиска (5.1); 1 — с текстом, но часть")
    txt = _doc_text(out)
    assert "сформировано 30 из 31 подразделов" in txt and "Не сформированы из-за сбоя ИИ или поиска: 5.1" in txt
    assert "Сформированы, но часть запросов сорвалась (пометка «◈ ПРОВЕРИТЬ» в подразделе): 2.1" in txt
    assert "Рельеф участка равнинный, отметки изменяются незначительно" in txt
    assert "при формировании подраздела сбой ИИ на одном из запросов" in txt
    calls = []
    G.run_section_gen("СЧЁТ", "OOS", retrieve=retrieve, chat=lambda c, m, **k: calls.append(_unit(m)) or GOOD,
                      object_type="линейный")
    assert sorted(set(calls)) == ["2.1", "5.1"]
    assert G.read_state("СЧЁТ")["status"] == "done"


# ───────────── пп. 3, 8, 9 (D-06): таймаут, Word, понятные причины, X.doc рядом с X.docx ─────────────
def test_r3_soffice_timeout_kills_its_process_tree(tmp_path, monkeypatch):
    from pmoos.ingest import convert
    pidf = tmp_path / "grandchild.pid"
    helper = tmp_path / "fake_soffice.py"           # как soffice.exe: запускает «soffice.bin» и висит
    helper.write_text("import os, subprocess, sys, time\n"
                      "subprocess.Popen([sys.executable, '-c', 'import os, sys, time; "
                      "open(sys.argv[1], \"w\").write(str(os.getpid())); time.sleep(120)', sys.argv[1]])\n"
                      "time.sleep(120)\n", encoding="utf-8")
    fake = tmp_path / "fake_soffice.cmd"
    py = sys.executable.replace("pythonw.exe", "python.exe")
    fake.write_text(f'@"{py}" "{helper}" "{pidf}"\r\n', encoding="cp866")
    monkeypatch.setattr(convert, "soffice_path", lambda: str(fake))
    src = tmp_path / "Письмо.doc"
    src.write_bytes(b"DOC")
    t0 = time.time()
    with pytest.raises(TimeoutError):
        convert._convert_via_soffice(src, tmp_path / "out", timeout=4)
    assert time.time() - t0 < 30
    for _ in range(50):
        if pidf.exists() and pidf.read_text().strip():
            break
        time.sleep(0.1)
    gpid = pidf.read_text().strip()
    time.sleep(1.0)
    alive = subprocess.run(["tasklist", "/FI", f"PID eq {gpid}", "/FO", "CSV", "/NH"], capture_output=True,
                           text=True).stdout
    assert gpid not in alive                                           # и «внук» (как soffice.bin) снят


@pytest.fixture
def up(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    from pmoos.projects import register_project
    register_project("ЗАГР")
    from pmoos.ingest import convert, uploads
    calls = []

    def to_docx(src, dst_dir, prefer=None, timeout=900):
        calls.append((Path(src).name, prefer, timeout))
        if Path(src).name.startswith("завис"):
            raise RuntimeError("не удалось привести — soffice: LibreOffice не ответил за 120 с")
        dst_dir = Path(dst_dir)
        dst_dir.mkdir(parents=True, exist_ok=True)
        out = dst_dir / (Path(src).stem + ".docx")
        out.write_bytes(b"CONVERTED")
        return {"path": out, "method": "soffice", "note": "сконвертировано LibreOffice"}
    monkeypatch.setattr(convert, "to_docx", to_docx)
    monkeypatch.setattr(uploads, "_WORD_OK", False)
    return uploads, convert, calls


def test_r9_no_converter_clear_reason_and_word_not_tried(up, monkeypatch):
    uploads, convert, calls = up
    monkeypatch.setattr(convert, "soffice_path", lambda: None)
    r = uploads.save_bytes("ЗАГР", "Справка ЦГМС.doc", b"DOC")
    assert list(r) == [] and not calls                                 # Word 2003 — даже не запускался
    why = r.skipped[0][1]
    assert why.startswith("для перевода .doc в .docx нужен LibreOffice") and "Word" in why
    assert "soffice" not in why and "Word 11" not in why and "(нуж" not in why


def test_r3_timeout_reason_and_120s(up, monkeypatch):
    uploads, convert, calls = up
    monkeypatch.setattr(convert, "soffice_path", lambda: "soffice")
    r = uploads.save_bytes("ЗАГР", "зависший.doc", b"DOC")
    assert calls == [("зависший.doc", ("soffice",), 120)]
    assert "LibreOffice не ответил за 2 минуты" in r.skipped[0][1] and "soffice" not in r.skipped[0][1]


def test_r8_doc_next_to_docx_in_same_zip_keeps_both(up, monkeypatch):
    uploads, convert, calls = up
    monkeypatch.setattr(convert, "soffice_path", lambda: "soffice")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Пояснительная.docx", b"USER-DOCX")
        z.writestr("Пояснительная.doc", b"DOC")
    r = uploads.save_bytes("ЗАГР", "a.zip", buf.getvalue())
    assert sorted(r) == ["Пояснительная (из doc).docx", "Пояснительная.docx"]
    from pmoos.paths import project_paths
    assert (project_paths("ЗАГР")["uploads"] / "Пояснительная.docx").read_bytes() == b"USER-DOCX"


def test_r3_page_says_converting(tmp_path):
    html = (Path(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    body = html[html.index("async function upFiles("):]
    body = body[:body.index("\n}\n")]
    assert "upBusy(f)" in body and "Перевожу ${f.name} в .docx" in html


# ───────────── п. 10 (D-10): молчащий порт — не дольше ~5 с, подсказка сразу ─────────────
def test_r10_silent_port_wait_is_short_and_user_is_told(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import app.gui.server as S
    hold = socket.socket()
    hold.bind(("127.0.0.1", 0))
    hold.listen(5)
    port = hold.getsockname()[1]
    waits = []

    class _Op:
        def open(self, url, timeout=0):
            waits.append(timeout)
            raise TimeoutError("timed out")
    created, killed = [], []

    class _Dummy:
        def __init__(self, addr, handler):
            created.append(addr[1])

        def serve_forever(self):
            return
    monkeypatch.setattr(S, "_no_proxy_opener", lambda: _Op())
    monkeypatch.setattr(S, "_pid_on_port", lambda p: 999999)
    monkeypatch.setattr(S, "_owner_is_ours", lambda pid: True)
    monkeypatch.setattr(S, "_kill_pid", lambda pid: killed.append(pid))
    monkeypatch.setattr(S, "_prev_instance_port", lambda me: None)
    monkeypatch.setattr(S, "ThreadingHTTPServer", _Dummy)
    monkeypatch.setattr(S, "startup_background", lambda: None)
    monkeypatch.setattr(S, "_START_MSG", None)
    monkeypatch.setattr(sys, "argv", ["server.py", "--port", str(port), "--no-browser"])
    try:
        S.main(open_browser=False)
    finally:
        hold.close()
    assert sum(waits) <= 5 and not killed and not created
    log = (tmp_path / "gui_server.log").read_text(encoding="utf-8")
    assert "Программа уже запущена или порт" in log and "проверяю" in log
    assert S._START_MSG and "занят" in S._START_MSG[0]
