# -*- coding: utf-8 -*-
"""v0.62, исполнитель E, D-17: страница не молчит при ошибке сервера на старте; долгие действия
не запускаются дважды (кнопка выключена на время запроса). Проверка — настоящим JS страницы в node
с заглушками браузера (без node — пропуск)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

_STUBS = r"""
const _els = {};
function _el(id) {
  if (!_els[id]) _els[id] = {id, innerHTML: "", textContent: "", value: "", disabled: false, dataset: {},
    style: {}, classList: {toggle(){}, contains(){ return false; }, add(){}, remove(){}},
    appendChild(){}, after(){}, click(){}, isConnected: true};
  return _els[id];
}
const _btns = [];
globalThis.document = {
  getElementById: _el,
  createElement: () => _el("tmp" + Math.random()),
  querySelectorAll: sel => {
    const m = /onclick\^="([^"]+)"/.exec(sel);
    return m ? _btns.filter(b => b.onclickAttr.startsWith(m[1])) : [];
  },
};
globalThis.localStorage = {getItem: () => null, setItem(){}};
globalThis.setInterval = () => 0;
globalThis.confirm = () => true;
globalThis.window = globalThis;
globalThis._fetchLog = [];
globalThis._fetchImpl = async (url) => ({json: async () => ({error: "boom 500: projects.json не того вида"})});
globalThis.fetch = (url, opt) => { _fetchLog.push(url); return _fetchImpl(url, opt); };
"""

_CHECK = r"""
(async () => {
  const out = {};
  await new Promise(r => setTimeout(r, 30));            // boot() уже вызван скриптом страницы
  out.bootMain = _el("main").innerHTML;
  out.toast = _el("toast").textContent;
  // двойное нажатие «Сформировать откорректированный раздел»
  P = "ОБ";
  _btns.push({onclickAttr: "corrWrite()", disabled: false});
  let release;
  _fetchLog.length = 0;
  _fetchImpl = async (url) => {
    await new Promise(r => { release = r; });
    return {json: async () => ({names: ["6.1_КОРР.docx"], failed: [], outputs: [], report: {}})};
  };
  const p1 = corrWrite();
  out.disabledDuring = _btns[0].disabled;
  const p2 = corrWrite();                                // второе нажатие во время первого
  await p2;
  out.secondToast = _el("toast").textContent;
  await new Promise(r => setTimeout(r, 10));
  release();
  await p1;
  out.corrRequests = _fetchLog.filter(u => u.includes("corr_write")).length;
  out.enabledAfter = !_btns[0].disabled;
  // ошибка сервера при записи — кнопка всё равно включается
  _fetchImpl = async () => ({json: async () => ({error: "занят"})});
  await corrWrite();
  out.enabledAfterError = !_btns[0].disabled;
  console.log(JSON.stringify(out));
})();
"""


def test_d17_boot_error_and_busy_buttons(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
    f = tmp_path / "page.js"
    f.write_text(_STUBS + "\n" + js + "\n" + _CHECK, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:800]
    out = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    assert "Сервер ответил ошибкой" in out["bootMain"] and "СТРОЙРАГ.bat" in out["bootMain"]
    assert "boom 500" in out["bootMain"]
    assert out["disabledDuring"] is True
    assert "Уже выполняется" in out["secondToast"]
    assert out["corrRequests"] == 1
    assert out["enabledAfter"] is True and out["enabledAfterError"] is True


def test_d17_long_actions_use_busy_lock():
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    for fn, key in (("corrWrite", "corrWrite("), ("doExport", "doExport("), ("checkPlacement", "checkPlacement(")):
        body = html[html.index(f"async function {fn}("):]
        body = body[:body.index("\n}\n")]
        assert f'busyStart("{fn}", "{key}")' in body and "finally { unlock(); }" in body, fn
