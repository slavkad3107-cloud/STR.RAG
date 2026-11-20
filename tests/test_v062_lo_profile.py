# -*- coding: utf-8 -*-
"""v0.62: перевод через LibreOffice не падает, когда LibreOffice уже занят (открыт у пользователя / идёт второй перевод).

С общим профилем пользователя два из четырёх одновременных переводов молча не создавали .docx («LibreOffice не создал
.docx») — так же срывался перевод тома, если у пользователя открыт LibreOffice. Теперь у программы свой профиль."""
import subprocess
import sys
from pathlib import Path

import pytest

from pmoos.ingest import convert as C

ROOT = Path(__file__).resolve().parent.parent
ONE = (
    "import sys; sys.path.insert(0, sys.argv[1])\n"
    "from pathlib import Path\n"
    "from pmoos.ingest.convert import to_docx\n"
    "r = to_docx(Path(sys.argv[2]), Path(sys.argv[3]), prefer=('soffice',), timeout=180)\n"
    "print('OK' if Path(r['path']).exists() else 'FAIL')\n"
)


def test_own_profile_is_used_and_separate_on_retry():
    a, b = C._lo_profile(), C._lo_profile()
    assert a == b and "strrag_lo_" in a.name                 # один профиль на процесс
    assert C._lo_profile(fresh=True) != a                     # повтор после сбоя — с новым
    assert a.as_uri().startswith("file:///")


@pytest.mark.skipif(not C.soffice_path(), reason="нужен LibreOffice")
def test_concurrent_conversions_all_succeed(tmp_path):
    procs = []
    for i in range(3):
        d = tmp_path / f"p{i}"
        d.mkdir()
        src = d / f"Том {i} проверка.rtf"
        src.write_text(r"{\rtf1\ansi Proverka " + str(i) + r"\par}", encoding="ascii")
        procs.append(subprocess.Popen([sys.executable, "-c", ONE, str(ROOT), str(src), str(d / "out")],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    outs = [p.communicate(timeout=600) for p in procs]
    assert [o[0].strip().splitlines()[-1:] for o in outs] == [["OK"]] * 3, [o[1][-300:] for o in outs]
