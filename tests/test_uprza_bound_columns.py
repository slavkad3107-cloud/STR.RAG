import pytest
import openpyxl
from pmoos.output.uprza_import import import_uprza_results, load_uprza_results, parse_uprza_file
from pmoos.output.uprza_emissions import _block_status
from pmoos.projects import register_project


@pytest.mark.parametrize("val,percent", [(0, .85), (1, 95.9), (2, .85), (.42, 30.0), ("2,00", .85)])
def test_excel_pdk_not_contribution(tmp_path, val, percent):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Расчёт"
    ws.append(["Вклад %", "Вещество", "Код", "Макс. доля ПДК"])
    ws.append([percent, "Азота диоксид", 301, val])
    ws["D2"].number_format = "0.00"
    wb.save(tmp_path / "рез.xlsx")
    register_project("Рассеивание")
    result = import_uprza_results("Рассеивание", tmp_path / "рез.xlsx")
    row, = result["rows"]
    assert row["source"] == "Расчёт · D2"
    assert row["code"] == "0301"
    assert row["max_pdk"] == float(str(val).replace(",", "."))
    assert bool(result["exceedances"]) == (row["max_pdk"] > 1)


@pytest.mark.parametrize("invalid", [
    "0301;Азот;2;0,85", "Код;ПДК;доли ПДК\n0301;0,85;2",
    "Код;Вклад %\n0301;96,2", "Код;Доли ПДК;Вклад %\n0301;-0,03;0,85",
    "Код;Доли ПДК;Вклад %\n0301;;0,85", "Код;Доли ПДК\n0301;1e500",
    "Код;Доли ПДК;Вклад %\n0301;1,30",
])
def test_ambiguous_never_replaces_previous(tmp_path, invalid):
    register_project("УПР-2")
    path = tmp_path / "рез.csv"
    path.write_text("Код;Вещество;Доли ПДК\n0301;Азот;2,1", encoding="utf-8")
    good = import_uprza_results("УПР-2", path)
    path.write_text(invalid, encoding="utf-8")
    with pytest.raises(RuntimeError):
        import_uprza_results("УПР-2", path)
    assert load_uprza_results("УПР-2") == good


def test_sum_outside_rounding_interval():
    rows = [{"g_s_text": "0,100"}, {"g_s_text": "0,200"}]
    assert _block_status(rows, {"g_s": "0,4"}).startswith("проверить")
    ok = _block_status(rows, {"g_s": "0,3"})
    assert ok.startswith("сверено") and "т/год в томе" in ok


@pytest.mark.parametrize("title",["ПДК, мкг/м3","Количество превышений ПДК","Вклад в долях ПДК", "ПДК"])
def test_other_columns_are_not_fractions(tmp_path,title):
    p=tmp_path/"report.csv"
    p.write_text(f"Код;{title}\n0301;8",encoding="utf-8")
    with pytest.raises(RuntimeError):
        parse_uprza_file(p,strict=True)


def test_previous_source_preserved_after_bad_reupload():
    from app.gui.server import api_uprza_import
    from pmoos.paths import project_paths
    register_project("Контроль 01")
    q={"project":"Контроль 01","name":"report.csv"}
    good="Код;Доля ПДК\n0301;0,2".encode("cp866")
    api_uprza_import(q,good)
    source=project_paths(q["project"])["out"]/load_uprza_results(q["project"])["file"]
    with pytest.raises(RuntimeError):
        api_uprza_import(q,good+"\n;2,1".encode("cp866"))
    assert source.read_bytes()==good
