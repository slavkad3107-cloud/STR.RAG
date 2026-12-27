"""Одна и та же редакция замечаний для интерфейса, обработки и выдачи."""
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from ..paths import check_directory, is_link_like, valid_component


def versions(directory: Path) -> list[Path]:
    check_directory(directory)
    if not directory.exists():
        return []
    found = []
    for path in directory.iterdir():
        if path.name.startswith("~$"):
            continue
        if path.name.lower().endswith(".converted.docx"):
            stem = path.name[:-len(".converted.docx")]
            if (directory / (stem + ".doc")).is_file():
                continue  # служебная копия, оставленная прежним конвертером
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or is_link_like(info):
            raise ValueError(f"Файл «{path.name}» недоступен. Проверьте папку замечаний.")
        suffix = re.search(r" \((\d{1,5})\)$", path.stem)
        revision = int(suffix[1]) if suffix else 1
        found.append((info.st_mtime_ns, revision, path.name, path))
    return [item[-1] for item in sorted(found, reverse=True)]


def current_file(directory: Path, selected=None) -> Path | None:
    files = versions(directory)
    current = files[0] if files else None
    if selected and Path(selected) != current:
        raise ValueError("Файл замечаний не относится к текущему объекту или появилась "
                         "другая редакция. Откройте «Ответы» заново и проверьте имя файла.")
    return current


def save_version(directory: Path, name: str, data: bytes) -> Path:
    if not valid_component(name) or name.startswith("~$") or not data:
        raise ValueError("Выберите непустой файл замечаний. Проверьте имя файла.")
    check_directory(directory)
    directory.mkdir(parents=True, exist_ok=True)
    file = Path(name)
    # Не показывать незавершённую запись фоновому поиску или выдаче.
    with NamedTemporaryFile(dir=directory, prefix="~$", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        for i in range(1, 10001):
            out = directory / (name if i == 1 else f"{file.stem} ({i}){file.suffix}")
            try:
                if os.name == "nt":
                    temp.rename(out)  # в Windows не заменяет существующий файл
                else:
                    os.link(temp, out)
                    temp.unlink()
            except FileExistsError:
                continue
            return out
        raise ValueError("Слишком много одноимённых файлов. Выберите другое имя.")
    finally:
        temp.unlink(missing_ok=True)
