"""МОДУЛЬ 6 — выгрузка данных о выбросах для УПРЗА «Эколог» / ИНТЕГРАЛ.

Формирует таблицы источников и загрязняющих веществ + задание на ввод данных
для расчёта рассеивания и построения карт.

Пример:
  python modules/module6_uprza.py --project "X"
"""
from __future__ import annotations

import argparse

from _common import banner, kv  # type: ignore


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Модуль 6: выгрузка для УПРЗА Эколог/ИНТЕГРАЛ")
    ap.add_argument("--project", required=True)
    args = ap.parse_args(argv)

    from pmoos.output.uprza_export import build_uprza_export

    project = args.project
    banner(f"Выгрузка для УПРЗА: {project}")

    try:
        paths = build_uprza_export(project)
    except ValueError as exc:
        print(str(exc))
        return 1
    report = paths["report"]
    print(report["title"], *report["lines"], sep="\n")
    kv("Кодов ЗВ из таблиц", report["codes"])
    for key, path in paths.items():
        if key.startswith("vybrosy_"):
            kv("Том и период", path)
    for name in paths["busy"] + paths["left"]:
        kv("Остался прежний файл", name)
    print()
    kv("Источники (CSV)", paths["istochniki"])
    kv("Вещества (CSV)", paths["vybrosy"])
    kv("Задание (TXT)", paths["zadanie"])
    print("\nГеометрию источников и привязку значений заполняет инженер по данным проекта.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
