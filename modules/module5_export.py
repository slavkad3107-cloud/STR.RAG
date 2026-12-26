"""МОДУЛЬ 5 — корректировка ПМООС (DOCX) и таблица ответов на замечания.

Формирует:
  • рабочий перечень решений ПМООС (.docx) по принятым ответам;
  • таблицу ответов на ВСЕ замечания со столбцами «ОТВЕТ» и «ИСТОЧНИК»
    (раздел/файл/страница) — в .docx и .xlsx.

Примеры:
  python modules/module5_export.py --project "X"
  python modules/module5_export.py --project "X" --oos "Раздел ПМООС.docx"
  python modules/module5_export.py --project "X" --what table
"""
from __future__ import annotations

import argparse

from _common import banner, kv  # type: ignore


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Модуль 5. Рабочий перечень решений и таблица ответов")
    ap.add_argument("--project", required=True)
    ap.add_argument("--oos", help="Путь к исходному файлу раздела ПМООС (для приложения-сверки)")
    ap.add_argument("--what", choices=["corrected", "table", "all"], default="all",
                    help="corrected — перечень принятых решений, table — все ответы со статусами, all — оба результата")
    ap.add_argument("--triples", action="store_true",
                    help="Также выгрузить обучающие тройки (anchor/positive/negative) в out/")
    args = ap.parse_args(argv)

    project = args.project
    banner(f"Формирование результатов ПМООС: {project}")
    made: list[str] = []

    try:
        if args.what in ("table", "all"):
            from pmoos.output.answers_table import build_answers_table_docx, build_answers_table_xlsx, unreviewed_stats
            stats = unreviewed_stats(project)
            kv("Рабочая таблица", f"всего {stats['всего']}, непроверенных {stats['не проверено всего']}, "
                                  f"из них черновиков {stats['черновиков']}, отклонено {stats['отклонено']}")
            d = build_answers_table_docx(project)
            kv("Таблица ответов (DOCX)", d)
            x = build_answers_table_xlsx(project)
            kv("Таблица ответов (XLSX)", x)
            made += [str(d), str(x)]

        if args.what in ("corrected", "all"):
            from pmoos.output.docx_writer import build_corrected_oos_docx
            p = build_corrected_oos_docx(project, original_oos_path=args.oos)
            kv("Рабочий перечень решений без изменения томов", p)
            made.append(str(p))

        if args.triples:
            from pmoos.output.training_export import export_triples
            r = export_triples(project)
            kv("Обучающие тройки", f"{r['count']} → {r['path']}")
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Выгрузка не завершена. {exc}")
        return 2

    print("\nГотово. Файлы сохранены в папке out проекта.")
    return 0 if made else 1


if __name__ == "__main__":
    raise SystemExit(main())
