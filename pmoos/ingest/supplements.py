"""Связь добавленного документа с замечанием и сохранение редакций при загрузке."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..paths import check_directory, is_link_like, project_paths, valid_component

_PREFIX = "ЗАМ№"


def _number_ok(number: str) -> bool:
    # '_' отделяет номер от имени. Подмена знаков или усечение свяжет файл с чужой карточкой.
    return (number == number.strip() and "_" not in number and any(c.isalnum() for c in number)
            and valid_component(_PREFIX + number + "_"))


def supplement_prefix(number: str) -> str:
    if not number:
        return ""
    if not isinstance(number, str) or not _number_ok(number):
        raise ValueError("Проверьте номер замечания. Нужен полный номер без подчёркиваний "
                         "и недопустимых в имени файла символов.")
    return _PREFIX + number + "_"


def supplement_number(rel: str) -> str:
    """Распознать только имя вложения. Подчёркивания в имени и пути внутри ZIP не часть номера."""
    if not isinstance(rel, str):
        return ""
    name = rel.replace("\\", "/").rsplit("/", 1)[-1]
    if not name.startswith(_PREFIX):
        return ""
    number, _, tail = name[len(_PREFIX):].partition("_")
    return number if tail.strip() and _number_ok(number) else ""


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


class UploadSet:
    """Снимок имён для одной загрузки. У очищенной базы остаются зарезервированными имена из индекса."""

    def __init__(self, project: str):
        paths = project_paths(project)
        self.folder = paths["uploads"]
        check_directory(self.folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._names = {p.name.casefold(): p.name for p in self.folder.iterdir()}
        self._indexed = {}
        try:
            state = json.loads(paths["index_state"].read_text("utf-8-sig"))
            files = state.get("files", {})
            if not isinstance(files, dict) or state.get("state_broken"):
                raise ValueError
        except FileNotFoundError:
            files = {}
        except (ValueError, AttributeError, OSError) as exc:
            raise ValueError("Не удалось проверить имена в индексе. Восстановите индекс перед дозагрузкой.") from exc
        for rel, info in files.items():
            name = rel.replace("\\", "/").rsplit("/", 1)[-1]
            key = name.casefold()
            self._names.setdefault(key, name)
            raw = info.get("raw_sha") if isinstance(info, dict) else None
            self._indexed[key] = (str(raw or "").lower() if rel == name and key not in self._indexed else "")

    def store(self, name: str, write) -> str:
        """Подготовить целиком вне обхода индексатора. Публиковать только под свободным именем."""
        if not valid_component(name):
            raise ValueError("Недопустимое имя файла. Переименуйте файл и загрузите снова.")
        if len(name.encode("utf-16-le")) > 510:
            raise ValueError("Слишком длинное имя. Сократите имя документа или названия папок в архиве.")
        with TemporaryDirectory(dir=self.folder.parent, prefix=".upload-") as tmp:
            stage = Path(tmp) / "data.tmp"
            write(stage)
            if not stage.stat().st_size:
                raise ValueError("Пустой файл. Выберите сохранённый документ.")
            return self._publish(name, stage)

    def _publish(self, name: str, stage: Path) -> str:
        original = Path(name)
        digest = None
        version = 1
        while True:
            key = name.casefold()
            dst = self.folder / self._names.get(key, name)
            try:
                entry = dst.lstat()
            except FileNotFoundError:
                entry = None
            if entry is not None and (is_link_like(entry) or dst.is_symlink() or not dst.is_file()):
                raise ValueError(f"Вместо файла «{name}» обнаружена ссылка или папка. Проверьте загрузки.")
            if entry is not None or key in self._indexed:
                digest = digest or _digest(stage)
                # Windows считает «31А» и «31а» одним путём, у специалиста это разные карточки.
                same_number = supplement_number(dst.name) == supplement_number(name)
                in_index = same_number and self._indexed.get(key, digest) == digest
                if in_index and entry is not None and entry.st_size == stage.stat().st_size and _digest(dst) == digest:
                    return dst.name
                if not in_index or entry is not None:
                    version += 1
                    name = f"{original.stem} ред.{version}{original.suffix}"
                    continue
            try:
                # Обе операции отказывают при совпадении имён, включая вторую одновременную загрузку.
                if os.name == "nt":
                    stage.rename(dst)
                else:
                    os.link(stage, dst)
            except FileExistsError:
                continue
            self._names[key] = dst.name
            return dst.name
