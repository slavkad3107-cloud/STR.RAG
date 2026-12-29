"""Проверка состава отдельного профиля при запуске и во время работы."""
import hashlib
import json
import os
from pathlib import Path
import re


def read_object(data: bytes, name: str) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"{name}: повторяется запись «{key}».")
            result[key] = value
        return result

    try:
        value = json.loads(data, object_pairs_hook=unique)
    except (ValueError, RecursionError) as err:
        raise ValueError(f"Проверьте {name}. Не удалось прочитать данные однозначно.") from err
    if not isinstance(value, dict):
        raise ValueError(f"Проверьте формат {name}.")
    return value


def review_check(profile: Path, spec: dict) -> str:
    """Сверяем исходные материалы отдельно от изменяемого текста и решений."""
    project = spec.get("project")
    if (not isinstance(project, str) or not re.fullmatch(r"[\w-]{1,120}", project)
            or Path(project).is_reserved()):
        raise ValueError("Неверное имя объекта для сверки.")
    raw = (profile / "Сверка.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != spec.get("manifest"):
        raise ValueError("Изменилась опись проверочной копии. Проверьте Сверка.json.")
    manifest = read_object(raw, "Сверка.json")
    registry = read_object((profile / "projects.json").read_bytes(), "projects.json")
    folders = profile / "projects"
    if (manifest.get("project") != project or registry != {project: project}
            or {p.name for p in folders.iterdir() if p.is_dir()} != {project}):
        raise ValueError("Реестр и папка проверочной копии относятся к разным объектам.")
    root = folders / project
    if root.resolve() != profile.resolve() / "projects" / project:
        raise ValueError("Папка объекта перенаправлена. Выберите отдельную копию.")

    def read(name):
        return read_object((root / name).read_bytes(), name)

    for name in ("inventory.json", "versions.json", "registry.json"):
        if read(name).get("project") != project:
            raise ValueError(f"В {name} указан другой объект.")
    data = read("answers.json")
    validate_answers(project, manifest, data)
    files = manifest.get("files")
    indexed = read("index_state.json").get("files")
    if not isinstance(files, dict) or not isinstance(indexed, dict) or not indexed:
        raise ValueError("Нет сведений о документах базы.")
    if (not {"bm25_corpus.pkl", "versions.json"}.issubset(files)
            or {k for k in files if k.startswith("tmp_uploads/")} != {"tmp_uploads/" + n for n in indexed}):
        raise ValueError("Состав документов в описи и поисковом индексе различается.")
    for name, row in indexed.items():
        if not isinstance(row, dict) or row.get("raw_sha") != files["tmp_uploads/" + name]:
            raise ValueError(f"В базе другая редакция файла {name}.")
    if {p.name for p in (root / "tmp_uploads").iterdir()} != set(indexed):
        raise ValueError("Папка исходных томов не совпадает с описью. Проверьте лишние и недостающие файлы.")
    resolved = root.resolve()
    for key, digest in files.items():
        path = root / key
        if (path.resolve() != resolved / key or "\\" in key or ":" in key
                or any(s in ("", ".", "..") for s in key.split("/"))):
            raise ValueError("Путь из описи выходит за пределы проверочной копии.")
        try:
            with path.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError as err:
            raise ValueError(f"Недоступен файл {key}. Проверьте папку профиля и права на чтение.") from err
        if actual != digest:
            raise ValueError(f"Файл {key} отличается от описи. Проверьте редакцию и синхронизацию.")
    return project


def validate_answers(project: str, manifest: dict, data: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError("Нет объекта в файле ответов.")
    copy_id = manifest.get("review_copy_id")
    if (not isinstance(copy_id, str) or not re.fullmatch(r"[a-f0-9]{32}", copy_id)
            or data.get("review_copy_id") != copy_id):
        raise ValueError("Ответы из другой копии или прежнего архива. Проверьте answers.json.")
    if data.get("project") != project:
        raise ValueError("В answers.json указан другой объект.")
    rows, expected = data.get("answers"), manifest.get("numbers")
    if not isinstance(rows, list) or not isinstance(expected, list) or not expected or not all(
            isinstance(n, str) and n.strip() for n in expected):
        raise ValueError("Нет перечня замечаний проверочной копии.")
    ids = [str(a.get("number", "")).strip() for a in rows if isinstance(a, dict)]
    if (len(rows) != len(expected) or len(set(ids)) != len(rows) or "" in ids
            or sorted(ids) != sorted(expected) or data.get("partial")):
        raise ValueError("Набор замечаний неполный или номера повторяются. Проверьте answers.json.")

    remarks = manifest.get("remarks")
    if not isinstance(remarks, dict) or set(remarks) != set(ids):
        raise ValueError("В описи нет исходных текстов замечаний.")
    for row, number in zip(rows, ids):
        text = row.get("remark")
        if (not isinstance(text, str) or not text.strip()
                or hashlib.sha256(text.encode("utf8")).hexdigest() != remarks[number]):
            raise ValueError(f"Замечание №{number} отличается от исходного текста. Проверьте копию.")


def live_manifest(profile: Path, project: str) -> dict:
    raw = (profile / "Сверка.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != os.environ.get("STRRAG_REVIEW_MANIFEST"):
        raise ValueError("Изменилась опись копии для сверки. Проверьте синхронизацию.")
    result = read_object(raw, "Сверка.json")
    if result.get("project") != project or project != os.environ.get("STRRAG_REVIEW_PROJECT"):
        raise ValueError("Изменился объект проверочной копии.")
    return result
