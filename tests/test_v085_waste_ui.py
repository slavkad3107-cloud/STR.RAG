"""Окно приложения получает настоящий ответ расчёта из учебного PDF."""
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import waste_review

run = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]
pdf = runpy.run_path(str(Path(__file__).with_name("test_v085_waste_tables.py")))["_pdf"]


@pytest.fixture(scope="module")
def setup():
    raw = pdf(changes={(2, 6): "0,222"})
    t, = waste_review.analyze(raw, 1)["tables"]
    return ("const w=" + json.dumps(t, ensure_ascii=False) + ";\n"
            "w.start=61; fetchNoise=()=>reportData([w]);\n")


def test_report_and_its_original_rows(tmp_path, setup):
    run(tmp_path, setup + """
await openSource(true);await click("wasteCheck");
assert.deepEqual(log.at(-1).q,{project:P,number:"31",revision:"r31",ordinal:"0",pool:"found",page:"61",check:"waste",shown_sha:sha});
assert.match(child("reviewTitle").textContent,/отходов/);
for(const s of ["12.30","120/240=0,50","1,650","0,222","0,223","0,135","0,024","Различаются","Совпали"])
  assert.ok(result().innerHTML.includes(s),s);
await click("noiseRow0_0");
assert.equal(marker().style.left,"4%");
assert.equal(marker().style.width,"92%");
const first=marker();
await click("noiseTotal0");
assert.ok(!first.isConnected);
assert.equal(marker().style.width,"92%");
await click("noiseCopy");
assert.equal(copied.length,1);
assert.ok(copied[0].includes(filename));
assert.match(copied[0],/12\\.30, страница PDF 61/);
assert.match(copied[0],/0,222 т.*0,223 т/);
assert.match(copied[0],/ведомость/);
assert.doesNotMatch(copied[0],/дБА/);
await click("noiseBack");
assert.ok(!marker()&&!child("sourceEvidence").hidden);
assert.equal(result().innerHTML,"");
""")


def test_same_page_different_reviews(tmp_path, setup):
    run(tmp_path, setup + """
await openSource();await click("wasteCheck");await click("noiseRow0_0");
fetchNoise=()=>reportData();
await click("noiseCheck");
assert.ok(!marker());
assert.match(child("reviewTitle").textContent,/звука/);
assert.match(result().innerHTML,/3\\.33/);
await click("noiseCopy");
assert.doesNotMatch(copied[0],/ведомость/);
fetchNoise=()=>reportData([]);
await click("wasteCheck");
assert.match(result().innerHTML,/вручную/);
assert.ok(!child("noiseCopy").isConnected);
""")


@pytest.mark.parametrize("event", [
    "await click('noiseBack');", "await click('sourceNext');", "await click('sourceClose');",
    "window._ansSel=1;", "P='Другой';", "card.revision='r32';", "card.number='32';",
    "child('sourceNumber').value='62';"
])
def test_late_response_ignored(tmp_path, setup, event):
    run(tmp_path, setup + """
const waiting=deferred();fetchNoise=()=>waiting.promise;
await openSource();const pending=child("wasteCheck").onclick();
assert.ok(child("noiseCheck").disabled&&child("wasteCheck").disabled);
""" + event + """
waiting.resolve(reportData([w]));await pending;await tick();
assert.doesNotMatch(result().innerHTML,/12\\.30/);
assert.equal(copied.length,0);
""")


@pytest.mark.parametrize("change", [
    "d.sha256='b'.repeat(64)", "d.page=62", "d.pages=71", "d.file='Другой.pdf'",
    "w.start=62", "w.rows[0].people=''", "w.rows[0].M=null", "w.total=null",
    "w.checks=[]", "w.checks[0].ok=!w.checks[0].ok", "delete w.notes", "w.page_size=[]",
    "w.rows[0].people='99'", "w.rows[0].cell_boxes=w.rows[1].cell_boxes",
    "w.total.M='6,000'", "w.rows[0].role=w.rows[1].role", "w.rows.shift()",
    "w.rows[0].cell_boxes.pop()", "w.checks.pop()", "w.checks.push(w.checks.at(-1))",
    "d.tables.push(w)", "w.rows[0].K_raw='23/24'", "w.total.V_per_day='0,876'",
])
def test_mixed_or_partial_result_not_displayed(tmp_path, setup, change):
    run(tmp_path, setup + "const d=reportData([w]);fetchNoise=()=>d;" + change + """;
await openSource();await click("wasteCheck");
assert.match(result().textContent,/прервана|Неполные/);
assert.ok(!child("wasteCheck").disabled);
assert.equal(result().innerHTML,"");
""")


def test_escaped_remarks_and_page_change_before_copy(tmp_path, setup):
    run(tmp_path, setup + """
w.notes.push("<img src=test>");
await openSource();await click("wasteCheck");
assert.doesNotMatch(result().innerHTML,/<img/);
assert.match(result().innerHTML,/&lt;img/);
child("sourceNumber").value="62";
await click("noiseCopy");
assert.equal(copied.length,0);
assert.match(child("noiseNotice").textContent,/откройте/);
child("sourceNumber").value="61";
await click("noiseCopy");
assert.equal(copied.length,1);
await click("noiseRow0_1");
assert.ok(marker());
""")


def test_only_loaded_page_can_be_checked(tmp_path, setup):
    run(tmp_path, setup + """
await openSource();child("sourceNumber").value="62";
const count=log.length;
await click("wasteCheck");
assert.match(message(),/Откройте/);
assert.equal(log.length,count);
assert.ok(!child("sourceEvidence").hidden);
""")
