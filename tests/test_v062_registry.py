# -*- coding: utf-8 -*-
"""v0.62: страж справочника нормативов — у акта с номером есть дата, замены названы, id не повторяются."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REG = yaml.safe_load((ROOT / "data" / "normatives.yaml").read_text(encoding="utf-8"))["normatives"]


def test_ids_unique():
    ids = [e["id"] for e in REG]
    assert sorted({i for i in ids if ids.count(i) > 1}) == []


def test_numbered_acts_have_date():
    """Без даты программа не может сверить дату акта, названную ИИ (приказ № 273 выходил с тремя разными датами)."""
    bad = [e["id"] for e in REG if "№" in str(e["id"]) and not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", str(e.get("date", "")))]
    assert bad == []


def test_replaced_and_cancelled_name_successor_or_reason():
    bad = [e["id"] for e in REG if e.get("status") in ("replaced", "cancelled")
           and not (str(e.get("replaced_by", "")).strip() or str(e.get("note", "")).strip())]
    assert bad == []
    assert {e.get("status") for e in REG} <= {"actual", "replaced", "cancelled"}


def test_known_facts_checked_2026_11():
    by = {e["id"]: e for e in REG}
    assert by["Приказ Минприроды России №273"]["date"] == "06.06.2017"
    assert by["Распоряжение Правительства РФ №2909-р"]["date"] == "20.10.2023"
    nmu = by["Приказ Минприроды России №811"]
    assert nmu["status"] == "replaced" and "651" in nmu["replaced_by"] and nmu["date"] == "28.11.2019"
    assert by["Приказ Минприроды России № 651"]["status"] == "actual"
