import json
from pathlib import Path

import fitz
import pytest

from app.gui import server
from pmoos.paths import project_paths
from pmoos.projects import register_project


def test_preview_is_linked_to_release_and_remark():
    register_project("Просмотр")
    out = project_paths("Просмотр")["out"]
    out.mkdir(exist_ok=True,parents=True)
    file = out/"Том 6.1_ПРАВКИ.pdf"
    with fitz.open() as pdf:
        pdf.new_page()
        pdf.save(file)
    meta = {"at":"t1","volumes":[{"pdf":{"output":str(file),"rows":[{"number":"5","page":1}]}}]}
    (out/"КОРР_финал-проверка.json").write_text(json.dumps(meta,ensure_ascii=False),encoding="utf-8")
    q = dict(project="Просмотр",v=0,r=0,number="5",at="t1")
    kind,data=server.api_correction_page(q,None)
    assert kind=="image/png" and data[1:4]==b"PNG"
    for bad in [{"number":"8"},{"v":-1},{"r":1},{"at":"older"}]:
        with pytest.raises(ValueError):
            server.api_correction_page(q|bad,None)


def test_new_profile_keeps_sources_and_no_paid_by_default():
    from pmoos.config import load_config
    server._initialize_profile()
    cfg=load_config()
    assert cfg.get("storage.keep_sources")
    assert cfg.get("ai.allow_paid") is False
    assert cfg.default_provider()=="ovh"
    cfg.set("ai.auto_pick", False)
    cfg.save()
    server._initialize_profile()
    assert load_config().get("ai.auto_pick") is False
