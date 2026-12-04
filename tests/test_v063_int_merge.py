"""v0.63, сведение веток: то, что появляется только на стыке частей A (ссылки), B (реквизиты) и D (журнал).

Сбой защитной проверки (круг 7 части B) пишется не только в консоль, но и в журнал программы gui_server.log (часть D):
перепроверка и запись томов идут и в процессе сервера, где консоль пользователю не видна. Проверка ссылок на страницы
томов (часть A) получила ту же обработку сбоя — её случай добавлен в общий перебор tests/test_v063_b_round7.py."""
from pathlib import Path


def test_check_fail_goes_to_program_journal(capsys):
    from pmoos.paths import data_root
    from pmoos.pipeline import volumes as V
    V.check_fail_log("7", V.CHECK_PAGE_REFS, RuntimeError("упало"), where="перепроверка")
    line = f"{V.CHECK_FAIL_PREFIX} перепроверка, ответ №7: проверка «{V.CHECK_PAGE_REFS}» не выполнена — RuntimeError: упало"
    assert line in capsys.readouterr().out
    log = (data_root() / "gui_server.log").read_text(encoding="utf-8").splitlines()
    assert len(log) == 1 and log[0].endswith(line) and log[0][:2].isdigit(), log


def test_check_fail_survives_unwritable_journal(monkeypatch, tmp_path, capsys):
    """Журнал недоступен (каталога данных нет) — сбой проверки всё равно назван в консоли, исключения нет."""
    import pmoos.paths as paths
    from pmoos.pipeline import volumes as V
    monkeypatch.setattr(paths, "data_root", lambda: Path(tmp_path) / "нет" / "такой" / "папки")
    V.check_fail_log("3", V.CHECK_ENTITIES, ValueError("x"))
    assert V.CHECK_FAIL_PREFIX in capsys.readouterr().out


def test_page_refs_check_is_one_of_reverify_checks():
    from pmoos.pipeline import volumes as V
    assert V.CHECK_PAGE_REFS in V.REVERIFY_CHECKS
    assert V.checks_failed_hint([V.CHECK_PAGE_REFS]) == (
        "проверка «ссылки на страницы томов» не выполнена из-за сбоя программы — запустите перепроверку ещё раз; "
        "если повторится — см. Журнал")
