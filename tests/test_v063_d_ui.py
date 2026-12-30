# -*- coding: utf-8 -*-
"""v0.63, исполнитель D («тихие падения»): страница интерфейса. Проверка — настоящим JS страницы в node с заглушками
браузера (без node — пропуск), как в test_v062_E_ui.py.

П. 2 волны: карточка обрезала задание расчётчику на 600 знаках без пометки (и «было» ИИ — на 300)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "app" / "gui" / "index.html"

_STUBS = r"""
const _els = {};
function _el(id) {
  if (!_els[id]) _els[id] = {id, innerHTML: "", textContent: "", value: "", disabled: false, dataset: {}, hidden: false,
    style: {}, classList: {toggle(){ return false; }, contains(){ return false; }, add(){}, remove(){}},
    appendChild(){}, after(){}, click(){}, focus(){}, scrollIntoView(){}, addEventListener(){},
    querySelectorAll(){ return []; }, querySelector(){ return null; }, isConnected: true};
  return _els[id];
}
globalThis.document = {
  getElementById: _el,
  createElement: () => _el("tmp" + Math.random()),
  querySelectorAll: () => [],
  querySelector: () => null,
  addEventListener(){},
};
globalThis.localStorage = {getItem: () => null, setItem(){}};
globalThis.setInterval = () => 0;
globalThis.confirm = () => true;
globalThis.window = globalThis;
globalThis._fetchLog = [];
globalThis._replies = {};
globalThis._fail = {};
globalThis.fetch = async (url, opt) => {
  _fetchLog.push(url + (opt && opt.body && typeof opt.body === "string" ? " " + opt.body : ""));
  const name = /\/api\/([a-z_]+)/.exec(url)[1];
  if (_fail[name] === "net") throw new TypeError("Failed to fetch");
  if (_fail[name]) return {json: async () => ({error: _fail[name]})};
  const r = _replies[name];
  return {json: async () => (typeof r === "function" ? r(url, opt) : (r === undefined ? {} : r))};
};
_fail.meta = "заглушка: страница в проверке не загружается целиком";   // boot() останавливается сразу
_replies.index_state = {status: "done", total_files: 0, done_files: 0, problems: [], duplicates: []};
_replies.answers_state = {status: "done", total: 0, done: 0};
_replies.registry = {rows: [], job: {}, scanned_chunks: 0};
_replies.ai_state = {};
_replies.ai_task = {value: ""};
"""


def _run(tmp_path: Path, check: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    js = re.search(r"<script>\s*(.*?)\s*</script>", HTML.read_text(encoding="utf-8"), re.S).group(1)
    f = tmp_path / "page.js"
    body = "(async () => {\n  const out = {};\n  await new Promise(r => setTimeout(r, 30));\n" + check + \
           "\n  console.log(JSON.stringify(out));\n})().catch(e => { console.error(e && e.stack || e); process.exit(1); });\n"
    f.write_text(_STUBS + "\n" + js + "\n" + body, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:1500]
    return json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])


# ─────────────────────────── п. 2: карточка не обрезает текст молча ───────────────────────────
def test_p2_calc_task_and_ai_was_shown_in_full(tmp_path):
    task = "Пересчитать выбросы от сварочного поста. " * 30 + "ХВОСТ-ЗАДАНИЯ <b>"          # 1247 знаков
    was = "В томе указано иное значение. " * 20 + "ХВОСТ-БЫЛО"                             # 610 знаков
    out = _run(tmp_path, f"""
  P = "ОБ";
  const task = {json.dumps(task, ensure_ascii=False)}, was = {json.dumps(was, ensure_ascii=False)};
  window._ans = [{{number: "7", remark: "з", answer: "о", status: "proposed", calc_task: task,
                   edit_was_unverified: was, edit_was: "", edit_shall: "стало", sources: [],
                   volume_edits: {{"6.1": {{edit_location: "п. 1", edit_was: "", edit_shall: "с", edit_was_unverified: was}}}},
                   filled_values: [{{placeholder: "п".repeat(70), value: "з".repeat(80), how: "из «было»", source: "том 6.1", page: 5}}]}}];
  showAns(0);
  out.html = _el("ansDetail").innerHTML;
  out.short = longText("короткий <текст>", 600);
  out.long = longText("а".repeat(700), 600);
  out.pair = longText("я".repeat(599) + "\\u{{1F600}}" + "хвост", 600);
""")
    html = out["html"]
    assert "ХВОСТ-ЗАДАНИЯ &lt;b&gt;" in html                      # раньше текст обрывался на 600-м знаке без пометки
    # В редакторе текст доступен полностью, включая конец строки и спецсимволы.
    from html import unescape
    box = re.search(r'<textarea id="calcReview"[^>]*>\n(.*?)</textarea>', html, re.S)
    assert box and unescape(box[1]) == task
    assert 'id="calcExpand"' in html and "Развернуть поле" in html
    assert html.count("ХВОСТ-БЫЛО") == 2                          # общее «было» ИИ и «было» правки по тому
    assert f"показать полностью (ещё {len(was) - 300} зн.)" in html
    assert "п" * 50 + "…»" in html and "з" * 60 + "…»" in html     # выдержка подставленного значения — с «…»
    assert out["short"] == "короткий &lt;текст&gt;"               # короткий текст — как был, без ссылки
    assert out["long"].startswith("а" * 600 + "<span hidden>" + "а" * 100 + "</span>")
    assert "ещё 100 зн." in out["long"]
    assert "я" * 599 + "<span hidden>" in out["pair"] and "ещё 7 зн." in out["pair"]   # знак из двух половин не разрезан


def test_p2_uprza_table_not_cut_and_load_failure_visible(tmp_path):
    rows = [{"code": f"{i:04d}", "name": f"Вещество {i}", "max_pdk": 0.1} for i in range(1, 76)]
    out = _run(tmp_path, f"""
  P = "ОБ";
  _replies.uprza = {{rows: {json.dumps(rows, ensure_ascii=False)}, exceedances: [], format_help: ""}};
  await renderUprza();
  out.html = _el("tab5").innerHTML;
  _fail.uprza = "boom";
  await renderUprza();
  out.fail = _el("tab5").innerHTML;
  delete _fail.uprza;
  _replies.uprza_import = {{rows: 75, exceedances: new Array(10).fill({{code: "1", max_pdk: 2}}), exceedances_total: 14}};
  _replies.uprza = {{rows: [], exceedances: []}};
  await upUprza({{name: "r.csv"}});
  out.toast = _el("toast").textContent;
""")
    assert "Вещество 75" in out["html"] and "Веществ в результатах: 75" in out["html"]   # раньше — первые 60 молча
    assert "Результаты УПРЗА не прочитаны: boom" in out["fail"]           # раньше — «результаты не импортированы»
    assert "превышений: 14" in out["toast"]                               # раньше — «превышений: 10»


def test_p2_draft_table_and_uprza_api_not_cut(tmp_path):
    import app.gui.server as S
    from pmoos.output import uprza_import as U
    from pmoos.paths import project_paths
    rows = [{"code": f"{i:04d}", "name": f"Вещество {i}", "max_pdk": 1.5 if i <= 14 else 0.2} for i in range(1, 41)]
    U.results_path("УП").write_text(json.dumps({"rows": rows, "exceedances": rows[:14], "file": "r.csv"},
                                               ensure_ascii=False), encoding="utf-8")
    src = tmp_path / "r.csv"
    src.write_text("x", encoding="utf-8")
    orig = U.import_uprza_results
    try:
        U.import_uprza_results = lambda project, path: {"rows": rows, "exceedances": rows[:14]}
        r = S.api_uprza_import({"project": "УП", "name": "r.csv"}, b"x")
    finally:
        U.import_uprza_results = orig
    assert r["rows"] == 40 and r["exceedances_total"] == 14
    # повреждённый файл результатов — сообщение, а не «результаты не импортированы»
    U.results_path("УП2").write_text('{"rows": [', encoding="utf-8")
    d = S.api_uprza({"project": "УП2"}, {})
    assert d["rows"] == [] and "повреждён" in d["load_error"]
    assert "load_error" not in S.api_uprza({"project": "УП"}, {})
    assert "load_error" not in S.api_uprza({"project": "Пусто"}, {})
    # каркас раздела: все вещества и все превышения
    from docx import Document
    from pmoos.output.section_draft import build_section_draft
    out = build_section_draft("УП", "OOS")
    doc = Document(str(out))
    cells = "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Вещество 40" in cells                                 # раньше таблица обрывалась на 30-м веществе
    assert "0014 — 1.50 ПДК" in text                              # раньше — первые 10 превышений
    assert project_paths("УП")["out"].exists()



# ─────────────────────────── D-18: кнопка «Восстановить из резервной копии» ───────────────────────────
def test_d18_restore_button_on_answers_tab(tmp_path):
    out = _run(tmp_path, """
  P = "ОБ";
  _fail.answers = "файл ответов answers.json повреждён (Expecting value)";
  _replies.answers_backup = {broken: true, why: "x", backup: true, count: 5, when: "20.11.2026 10:00", restorable: true};
  await renderAnswers();
  await new Promise(r => setTimeout(r, 20));
  out.broken = _el("tab3").innerHTML + _el("ansRestore").innerHTML;
  delete _fail.answers;
  _replies.answers = {answers: []};
  _replies.answers_restore = {ok: true, count: 5, when: "20.11.2026 10:00", kept: "answers_повреждён_1.json"};
  await answersRestore();
  out.toast = _el("toast").textContent;
  out.posted = _fetchLog.filter(u => u.includes("answers_restore")).length;
  // копии нет — кнопки нет, есть объяснение
  _fail.answers = "файл ответов answers.json повреждён";
  _replies.answers_backup = {broken: true, backup: false, count: 0, when: "", restorable: false};
  await renderAnswers();
  await new Promise(r => setTimeout(r, 20));
  out.nobak = _el("tab3").innerHTML + _el("ansRestore").innerHTML;
  // другая ошибка (файл цел) — кнопки нет
  _fail.answers = "не выбран объект";
  _replies.answers_backup = {broken: false, backup: true, count: 5, answers: 3, when: "20.11.2026 10:00", restorable: false};
  await renderAnswers();
  await new Promise(r => setTimeout(r, 20));
  out.other = _el("tab3").innerHTML + _el("ansRestore").innerHTML;
""")
    assert "повреждён" in out["broken"]
    assert "Восстановить из резервной копии от 20.11.2026 10:00 (ответов: 5)" in out["broken"]   # раньше — только текст
    assert "answersRestore()" in out["broken"]
    assert out["posted"] == 1 and "Ответы восстановлены: 5" in out["toast"]
    assert "answersRestore()" not in out["nobak"] and "Резервной копии ответов нет" in out["nobak"]
    assert "answersRestore()" not in out["other"] and "Резервной копии" not in out["other"]


# ─────────────────────────── D-08: «Журнал» на вкладках ДАННЫЕ, ВЫГРУЗКА, УПРЗА ───────────────────────────
def test_d08_journal_buttons_and_collect_error_stays(tmp_path):
    out = _run(tmp_path, """
  P = "ОБ";
  _replies.registry = {rows: [], job: {running: false, error: "диск недоступен"}, scanned_chunks: 120};
  await renderData();
  out.data = _el("tab2").innerHTML;
  _replies.corr_list = {volumes: []};
  _replies.corr_report = {};
  await renderExport();
  out.exp = _el("tab4").innerHTML;
  _replies.uprza = {rows: [], exceedances: []};
  await renderUprza();
  out.upr = _el("tab5").innerHTML;
  _replies.log_tail = {path: "C:/д/gui_server.log", exists: true, lines: ["20.11.2026 10:00:00 ОШИБКА · сбор показателей: диск"]};
  _fetchLog.length = 0;
  await showLog("server", "collLog");
  out.req = _fetchLog.join(" ");
  out.box = _el("collLog").innerHTML;
""")
    assert "Последний сбор показателей не удался: диск недоступен" in out["data"]   # раньше — только всплывающее на 7 с
    assert "showLog('server', 'collLog')" in out["data"]
    assert "showLog('server', 'corrLog')" in out["exp"] and "showLog('server', 'expLog')" in out["exp"]
    assert "showLog('gen', 'genLog')" in out["exp"]                                 # журнал генерации — как был
    assert "showLog('server', 'uprLog')" in out["upr"]
    assert "kind=server" in out["req"] and "ОШИБКА · сбор показателей: диск" in out["box"]


# ─────────────────────────── D-14: остатки базы удалённого объекта — постоянной строкой ───────────────────────────
def test_d14_leftover_warning_stays_on_base_tab(tmp_path):
    out = _run(tmp_path, """
  P = "ОБ";
  _replies.index_state = {status: "idle", total_files: 0, done_files: 0, problems: [], duplicates: [],
                          leftover: "в базе поиска остались данные удалённого объекта с таким же именем «ОБ». Запустите индексацию"};
  await pollStates();
  out.box = _el("idxProblems").innerHTML;
  _replies.index_state = {status: "done", total_files: 1, done_files: 1, duplicates: [], leftover: "",
                          problems: [{file: "Скан.pdf", status: "empty", error: "текст не извлечён"}]};
  await pollStates();
  out.after = _el("idxProblems").innerHTML;
""")
    assert "В базе поиска остались данные удалённого объекта" in out["box"] and 'class="warn"' in out["box"]
    assert "удалённого объекта" not in out["after"] and "Скан.pdf — без текста" in out["after"]


# ─────────────────────────── D-17 (остаток): страница не молчит, когда программа не отвечает ───────────────────────────
def test_d17_poll_failure_banner_and_corr_list_error(tmp_path):
    out = _run(tmp_path, """
  P = "ОБ";
  window._startupDone = true;
  await pollStates();
  out.ok0 = _el("pollWarn").style.display;
  _fail.index_state = "net";                       // программа закрыта: запрос не доходит
  await pollStates();
  out.one = _el("pollWarn").style.display;          // один сбой — ещё не показываем
  await pollStates();
  out.two = [_el("pollWarn").style.display, _el("pollWarn").textContent];
  delete _fail.index_state;
  await pollStates();
  out.back = [_el("pollWarn").style.display, _el("pollWarn").textContent];
  _fail.answers_state = "файл состояния повреждён";  // сервер отвечает ошибкой
  await pollStates(); await pollStates();
  out.err = _el("pollWarn").textContent;
  delete _fail.answers_state;
  _fail.corr_list = "нет доступа к папке";
  _replies.corr_report = {};
  await renderExport();
  out.exp = _el("tab4").innerHTML;
""")
    assert out["ok0"] in ("", "none") and out["one"] in ("", "none")
    assert out["two"][0] == "block" and "Программа не отвечает" in out["two"][1] and "СТРОЙРАГ.bat" in out["two"][1]
    assert out["back"] == ["none", ""]                     # опрос ожил — строка убрана
    assert "не обновляется: файл состояния повреждён" in out["err"]
    assert "Список загруженных томов не получен: нет доступа к папке" in out["exp"]   # раньше — «тома не загружены»
    assert "исходные тома не загружены" not in out["exp"]


# ─────────────────────────── круг 2, R-D63-01: подтверждение потерь перед переиндексацией ───────────────────────────
def test_reindex_confirmation_block_on_base_tab(tmp_path):
    out = _run(tmp_path, """
  P = "ОБ";
  const asked = [];
  globalThis.confirm = t => { asked.push(t); return true; };
  const blk = {in_base: 2, in_uploads: 1, lost: ["Том 6.1.pdf", "папка\Том 6.2.pdf"], sig: "abcabcabcabc",
               message: "В базе 2 документа, в загрузках 1 файл. После переиндексации из поиска пропадут 2: «Том 6.1.pdf», «Том 6.2.pdf»."};
  _replies.index = (url, opt) => JSON.parse(opt.body).confirm_lost === "abcabcabcabc" ? {pid: 5} : {need_confirm: blk};
  idxReindex();                                     // кнопка «♻ Переиндексировать заново»
  await new Promise(r => setTimeout(r, 20));
  out.firstConfirm = asked[0];
  out.box = _el("reidxBox").innerHTML;
  out.toast1 = _el("toast").textContent;
  out.sent1 = _fetchLog.filter(u => u.includes("/api/index ")).map(u => u.slice(u.indexOf("{")));
  reindexConfirm();                                 // второе, явное подтверждение — кнопка в блоке
  await new Promise(r => setTimeout(r, 20));
  out.sent2 = _fetchLog.filter(u => u.includes("/api/index ")).map(u => u.slice(u.indexOf("{")));
  out.boxAfterConfirm = _el("reidxBox").innerHTML;
  out.toast2 = _el("toast").textContent;
  // отказ, записанный процессом индексации, приходит с опросом состояния; «Отмена» убирает его
  _replies.index_state = {status: "paused", total_files: 1, done_files: 0, problems: [], duplicates: [], reindex_blocked: blk};
  window._startupDone = true;
  await pollStates();
  out.fromPoll = _el("reidxBox").innerHTML;
  _replies.index = {ok: true};
  await reindexCancel();
  out.afterCancel = _el("reidxBox").innerHTML;
  out.cancelSent = _fetchLog.some(u => u.includes('"action":"reindex_cancel"'));
  // большой перечень: все имена доступны в раскрывающемся списке
  reindexAsk({lost: Array.from({length: 14}, (_, i) => "Том " + (i + 1) + ".pdf"), sig: "s", message: "…"});
  out.big = _el("reidxBox").innerHTML;
  // удаление объекта: данные поиска удаляются насовсем
  _replies.project_delete = {ok: true, trashed: "x"};
  _replies.meta = {projects: [], targets: [], target: "OOS"};
  asked.length = 0;
  try { await delProject(); } catch (e) {}
  out.delConfirm = asked[0] || "";
""")
    assert "В поиске останутся только документы, файлы которых сейчас лежат в загрузках" in out["firstConfirm"]
    assert "Переиндексация не начата — база не тронута" in out["box"] and "пропадут 2: «Том 6.1.pdf»" in out["box"]
    assert "reindexConfirm()" in out["box"] and "reindexCancel()" in out["box"] and "пропадёт: 2" in out["box"]
    assert "нужно подтверждение" in out["toast1"]
    assert len(out["sent1"]) == 1 and "confirm_lost" not in out["sent1"][0]          # первый запрос — без подтверждения
    assert len(out["sent2"]) == 2 and '"confirm_lost":"abcabcabcabc"' in out["sent2"][1]
    assert out["boxAfterConfirm"] == "" and "Команда отправлена" in out["toast2"]
    assert "reindexConfirm()" in out["fromPoll"]
    assert out["afterCancel"] == "" and out["cancelSent"] is True
    assert "Все документы, которые пропадут из поиска (14)" in out["big"] and "Том 14.pdf" in out["big"]
    assert "НАСОВСЕМ" in out["delConfirm"] and "проиндексировать заново" in out["delConfirm"]


# ─────────────────────────── круг 2, R-D63-07: кнопка при пропавшем или пустом файле ответов ───────────────────────────
def test_r7_restore_offer_when_answers_are_gone_but_backup_has_them(tmp_path):
    out = _run(tmp_path, """
  P = "ОБ";
  _replies.answers = {answers: []};
  _replies.answers_backup = {broken: false, missing: true, empty: false, answers: 0, backup: true, count: 75,
                             when: "20.11.2026 10:00", restorable: true};
  await renderAnswers();
  await new Promise(r => setTimeout(r, 20));
  out.missing = _el("ansRestore").innerHTML;
  _replies.answers_backup = {broken: false, missing: false, empty: true, answers: 0, backup: true, count: 75,
                             when: "20.11.2026 10:00", restorable: true};
  await renderAnswers();
  await new Promise(r => setTimeout(r, 20));
  out.empty = _el("ansRestore").innerHTML;
  // новый объект: ответов нет и восстанавливать нечего — блока нет
  _replies.answers_backup = {broken: false, missing: true, empty: false, answers: 0, backup: false, count: 0, when: "", restorable: false};
  await renderAnswers();
  await new Promise(r => setTimeout(r, 20));
  out.fresh = _el("ansRestore").innerHTML;
  // ответы есть — сервер о копии даже не спрашивается
  _fetchLog.length = 0;
  _replies.answers = {answers: [{number: "1", remark: "з", answer: "о", status: "accepted"}]};
  await renderAnswers();
  await new Promise(r => setTimeout(r, 20));
  out.askedWhenFull = _fetchLog.some(u => u.includes("answers_backup"));
""")
    assert "Файла ответов нет, а в резервной копии от 20.11.2026 10:00 их 75" in out["missing"]
    assert "answersRestore()" in out["missing"] and "(ответов: 75)" in out["missing"]
    assert "В файле ответов нет ни одного ответа" in out["empty"] and "answers_пустой_" in out["empty"]
    assert out["fresh"] == "" and out["askedWhenFull"] is False


# ─────────────────────────── круг 3: отказ переиндексации остаётся на вкладке ───────────────────────────
def test_r3_reindex_refusal_stays_on_base_tab(tmp_path):
    out = _run(tmp_path, """
  P = "ОБ";
  globalThis.confirm = () => true;
  window._reidx = {lost: ["Том 6.1.pdf"], sig: "s", message: "…"};
  _fail.index = "Переиндексация не начата: в загрузках нет файлов — переиндексировать нечего, база не тронута.";
  idxReindex();
  await new Promise(r => setTimeout(r, 20));
  out.box = _el("reidxBox").innerHTML;
  out.toast = _el("toast").textContent;
  out.stale = window._reidx;
  // ошибка обычной индексации блок переиндексации не трогает
  _el("reidxBox").innerHTML = "прежнее";
  _fail.index = "идёт сбор показателей";
  await idx("start");
  out.afterStart = _el("reidxBox").innerHTML;
""")
    assert "в загрузках нет файлов — переиндексировать нечего, база не тронута" in out["box"]   # раньше — только всплывающее
    assert "reindexConfirm()" not in out["box"] and out["stale"] is None                          # кнопки «стереть» нет
    assert "в загрузках нет файлов" in out["toast"] and out["afterStart"] == "прежнее"
