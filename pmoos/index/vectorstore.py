"""Векторная база (Qdrant). Исправления:

  * размерность берётся из модели (embedder.dim), а не зашита EMBEDDING_DIM=1024
    — иначе при смене модели Qdrant получает векторы другой длины;
  * стабильные ID чанков (приходят из chunking.build_chunks);
  * корректное закрытие клиента через atexit — это убирает ошибку при выходе
    «Exception ignored in QdrantClient.__del__ … sys.meta_path is None»;
  * два режима: embedded (path, по умолчанию) и server (url, Docker) — для
    больших баз рекомендуется server.

База лежит в каталоге данных (qdrant_dir()), отдельно от приложения.
"""
from __future__ import annotations

import atexit
import time

from ..config import Config
from ..paths import qdrant_dir, slugify

_CLIENTS: list = []


def _register_close(client) -> None:
    _CLIENTS.append(client)


@atexit.register
def _close_all() -> None:  # вызывается при нормальном завершении процесса
    for c in _CLIENTS:
        try:
            c.close()
        except Exception:
            pass
    _CLIENTS.clear()


def release_leaked_clients() -> int:
    """СБРОС «база занята» внутри ЭТОГО процесса: закрыть клиенты, которых
    не отпустил упавший на середине поиск (частая причина «already accessed»
    без всякой индексации — просьба пользователя «сброс при поиске ответов»).
    Возвращает число закрытых. Чужие процессы не трогаем — это опасно."""
    n = 0
    for c in list(_CLIENTS):
        try:
            c.close()
            n += 1
        except Exception:  # noqa: BLE001
            pass
    _CLIENTS.clear()
    return n


def collection_name(project: str) -> str:
    return f"pmoos_{slugify(project)}"


# ─────────── v0.63, D-14: настоящее удаление данных коллекции во встроенной базе ───────────
# qdrant-client (local) при delete_collection убирает коллекцию из списка и делает rmtree(..., ignore_errors=True), не
# закрыв её storage.sqlite. В Windows открытый файл не удаляется: папка с данными остаётся, а create_collection с тем же
# именем читает из неё все старые точки. Итог до v0.63: «♻ Переиндексировать заново» ничего не стирало (старые
# фрагменты оставались рядом с новыми), а новый объект с именем удалённого получал его фрагменты.
def _local_collection_dir(client, name: str):
    """Папка данных коллекции встроенной базы; None — серверный режим (там файлами управляет сервер)."""
    from pathlib import Path
    loc = getattr(client, "_client", None)
    if not isinstance(getattr(loc, "collections", None), dict):
        return None
    try:
        p = loc._collection_path(name)          # noqa: SLF001 — тот же путь, что использует сама база
        if p:
            return Path(p)
    except Exception:  # noqa: BLE001
        pass
    return Path(qdrant_dir()) / "collection" / name


def _close_local_storage(client, name: str) -> None:
    col = (getattr(getattr(client, "_client", None), "collections", None) or {}).get(name)
    if col is not None:
        try:
            col.close()
        except Exception as e:  # noqa: BLE001
            print(f"[vectorstore] файл коллекции {name} не закрыт перед удалением: {e}", flush=True)


def unsafe_name(name: str) -> bool:
    """Круг 2 (R-D63-04): имя, которое Windows считает ДРУГИМ именем папки — точки и пробелы в конце отбрасываются
    («pmoos_X.» открывает папку «pmoos_X»). С такими именами программа ничего не удаляет."""
    s = str(name)
    return s != s.rstrip(". ") or not s.strip(". ")


def real_collection_entry(root, name: str):
    """Настоящая запись каталога root с этим именем (без учёта регистра) или None. Сверяются ИМЕНА ЗАПИСЕЙ, а не «открывается
    ли путь»: путь с точкой в конце, коротким именем 8.3 или иным двойником открывает ЧУЖУЮ папку."""
    import os
    if unsafe_name(name):
        return None
    try:
        with os.scandir(root) as it:
            for e in it:
                if e.name.casefold() == str(name).casefold():
                    return e
    except OSError:
        return None
    return None


def _is_link(entry) -> bool:
    """Запись каталога — связь (symlink / junction), а не настоящая папка. Не узнали — считаем связью (не трогаем)."""
    try:
        if entry.is_symlink():
            return True
        return bool(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400)   # REPARSE_POINT
    except OSError:
        return True


def _purge_local_dir(client, name: str) -> bool:
    """Удалить папку данных коллекции, если она осталась. → True — папка была и удалена; False — её не было (или это
    папка другой коллекции). Удалить не удалось (файл держит другая программа, папка — связь) — RuntimeError: иначе
    «удалено» сообщалось бы при живых данных."""
    import gc
    import os
    import shutil
    from pathlib import Path
    d = _local_collection_dir(client, name)
    if d is None:
        return False
    entry = real_collection_entry(d.parent, name)
    if entry is None:                           # настоящей папки с таким именем нет (в т. ч. имя-двойник чужой папки)
        return False
    # Windows не различает регистр букв в именах папок: «папка есть» может означать папку ЖИВОЙ коллекции объекта,
    # имя которого отличается только регистром («ОПОЧКА» и «Опочка»), — её не трогаем
    live = getattr(getattr(client, "_client", None), "collections", None) or {}
    if any(str(n).casefold() == name.casefold() for n in live):
        return False
    try:
        inside = os.path.samefile(os.path.dirname(os.path.realpath(entry.path)), os.path.realpath(d.parent))
    except OSError:
        inside = False
    if _is_link(entry) or not inside:
        raise RuntimeError(f"данные поиска не удалены: папка «{entry.name}» в базе — связь (ссылка) на другое место; "
                           f"такие папки программа не удаляет. Удалите связь вручную и повторите")
    target = Path(entry.path)
    err: Exception | None = None
    for i in range(4):
        try:
            shutil.rmtree(target)
        except OSError as e:
            err = e
            gc.collect()                        # отпустить незакрытые подключения к файлу в этом процессе
            time.sleep(0.3 * (i + 1))
        if not target.exists():
            print(f"[vectorstore] папка данных коллекции {name} удалена", flush=True)
            return True
    why = str(getattr(err, "strerror", "") or type(err).__name__).rstrip(". ")
    fn = Path(str(getattr(err, "filename", "") or "")).name
    raise RuntimeError(f"данные поиска не удалены — файл базы занят другой программой ({why}"
                       f"{': ' + fn if fn else ''}). Закройте второе окно программы и повторите")


class VectorStore:
    def __init__(self, cfg: Config, dim):
        """dim: int ЛИБО callable() -> int (ленивое разрешение).

        dim нужен только ensure_collection (создание коллекции). Callable
        позволяет HybridRetriever НЕ грузить эмбеддер ~2.3 ГБ при создании —
        в поисковом пути коллекция уже существует и dim не запрашивается."""
        self.cfg = cfg
        self._dim = dim
        self._client = None

    @property
    def dim(self) -> int:
        if callable(self._dim):
            self._dim = int(self._dim())
        return self._dim

    def client(self):
        if self._client is not None:
            return self._client
        from qdrant_client import QdrantClient
        mode = self.cfg.get("qdrant.mode", "embedded")
        if mode == "server":
            url = self.cfg.get("qdrant.url", "http://localhost:6333")
            self._client = QdrantClient(url=url, timeout=60)
        else:
            last_err = None
            import warnings as _w
            for attempt in range(3):
                try:
                    with _w.catch_warnings():
                        # штатный режим: >20k точек в embedded работает нормально
                        # для нашего объёма; предупреждение лишь пугает в консоли
                        _w.filterwarnings("ignore", message="Local mode is not recommended")
                        from .safe_reindex import recover_pending, switch_lock
                        with switch_lock():
                            recover_pending()
                            self._client = QdrantClient(path=str(qdrant_dir()))
                    break
                except RuntimeError as e:
                    if "already accessed" in str(e):
                        last_err = e
                        # АВТОСБРОС: замок мог остаться от нашего же упавшего
                        # поиска — закрываем неотпущенные клиенты этого процесса
                        # и пробуем снова (чужие процессы не трогаем)
                        if attempt == 0:
                            freed = release_leaked_clients()
                            if freed:
                                print(f"[vectorstore] сброшено неотпущенных "
                                      f"подключений: {freed}", flush=True)
                        time.sleep(1.5)
                        continue
                    raise
            else:
                raise RuntimeError(
                    "Локальная база Qdrant занята другим процессом. Частые причины: "
                    "1) открыто ВТОРОЕ окно приложения — два СТРОЙРАГ.bat, например старая "
                    "и новая папка релиза: закройте лишнее окно; 2) идёт фоновая "
                    "индексация (Модуль 2) — дождитесь окончания или нажмите «⏹ Стоп»; "
                    "3) если ничего из этого — перезапустите приложение (СТРОЙРАГ.bat)."
                ) from last_err
        _register_close(self._client)
        return self._client

    def close(self) -> None:
        """Освободить локальную базу: embedded-Qdrant пускает только ОДИН процесс,
        поэтому после поиска (М4) клиент нужно закрывать — иначе индексация (М2)
        не сможет открыть хранилище («already accessed»)."""
        if self._client is None:
            return
        try:
            self._client.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            _CLIENTS.remove(self._client)
        except ValueError:
            pass
        self._client = None

    def drop_collection(self, project: str) -> bool:
        """Полностью удалить коллекцию проекта (для переиндексации «с нуля» —
        напр. при смене режима чанкинга). Возвращает True, если была удалена."""
        name = collection_name(project)
        if self.cfg.get("qdrant.mode", "embedded") != "server" and unsafe_name(name):
            # круг 2 (R-D63-04): сама встроенная база удалила бы папку по этому пути — а это папка ДРУГОЙ коллекции
            raise RuntimeError(f"данные поиска не удалены: название объекта «{project}» заканчивается точкой или "
                               f"пробелом — Windows не отличает его папку от папки объекта без них")
        c = self.client()
        existing = {col.name for col in c.get_collections().collections}
        if name not in existing:
            # v0.63, D-14: в списке базы коллекции нет, а папка с её данными осталась (так «удаляли» прежние версии) —
            # убрать папку, иначе при создании коллекции с тем же именем старые фрагменты вернутся
            return _purge_local_dir(c, name)
        try:
            _close_local_storage(c, name)       # v0.63, D-14: иначе Windows не даёт удалить открытый storage.sqlite
            c.delete_collection(collection_name=name)
        except Exception:  # noqa: BLE001
            return False
        _purge_local_dir(c, name)               # не удалилась — исключение: «удалено» при живых данных не сообщаем
        return True

    def ensure_collection(self, project: str) -> None:
        from qdrant_client.http import models as qm
        c = self.client()
        name = collection_name(project)
        existing = {col.name for col in c.get_collections().collections}
        if name not in existing:
            c.create_collection(
                collection_name=name,
                vectors_config=qm.VectorParams(size=self.dim, distance=qm.Distance.COSINE),
            )
            # payload-индексы нужны только server-Qdrant (ускоряют фильтрацию).
            # Встроенный (embedded) Qdrant их игнорирует и засоряет журнал
            # предупреждением UserWarning — поэтому в локальном режиме пропускаем.
            if self.cfg.get("qdrant.mode", "embedded") == "server":
                for field in ("project", "section", "file", "doc_sha"):
                    try:
                        c.create_payload_index(
                            collection_name=name, field_name=field,
                            field_schema=qm.PayloadSchemaType.KEYWORD,
                        )
                    except Exception:
                        pass
            else:
                print("[vectorstore] локальный Qdrant: payload-индексы не нужны — пропущены",
                      flush=True)

    def existing_doc_shas(self, project: str) -> set[str]:
        """Список уже проиндексированных отпечатков документов (для дедупликации)."""
        from qdrant_client.http import models as qm
        c = self.client()
        name = collection_name(project)
        existing = {col.name for col in c.get_collections().collections}
        if name not in existing:
            return set()
        shas: set[str] = set()
        offset = None
        while True:
            points, offset = c.scroll(
                collection_name=name, with_payload=["doc_sha"],
                with_vectors=False, limit=1000, offset=offset,
            )
            for p in points:
                sha = (p.payload or {}).get("doc_sha")
                if sha:
                    shas.add(sha)
            if offset is None:
                break
        return shas

    def upsert_chunks(self, project: str, chunks: list[dict], vectors) -> None:
        from qdrant_client.http import models as qm
        c = self.client()
        name = collection_name(project)
        # точки строим ЛЕНИВО по батчам: материализация всего файла разом давала
        # сотни МБ пикового RAM на больших томах (тысячи чанков × вектор 1024)
        for i in range(0, len(chunks), 128):
            batch = [
                qm.PointStruct(id=ch["id"], vector=vectors[j].tolist(),
                               payload={**ch["payload"], "text": ch["text"]})
                for j, ch in enumerate(chunks[i:i + 128], start=i)
            ]
            c.upsert(collection_name=name, points=batch)

    def existing_files(self, project: str) -> set[str]:
        """v0.63 (круг 2): относительные пути документов, чьи фрагменты лежат в базе объекта (поле file точек) — для
        сверки перед «♻ Переиндексировать заново». Коллекции нет — пустое множество."""
        c = self.client()
        name = collection_name(project)
        existing = {col.name for col in c.get_collections().collections}
        if name not in existing:
            return set()
        files: set[str] = set()
        offset = None
        while True:
            points, offset = c.scroll(
                collection_name=name, with_payload=["file"],
                with_vectors=False, limit=1000, offset=offset,
            )
            for p in points:
                f = (p.payload or {}).get("file")
                if f:
                    files.add(str(f))
            if offset is None:
                break
        return files

    def delete_by_file(self, project: str, file_rel: str) -> None:
        from qdrant_client.http import models as qm
        c = self.client()
        c.delete(
            collection_name=collection_name(project),
            points_selector=qm.FilterSelector(filter=qm.Filter(
                must=[qm.FieldCondition(key="file", match=qm.MatchValue(value=file_rel))]
            )),
        )

    def search(self, project: str, query_vector, *, top: int = 8,
               sections: list[str] | None = None,
               exclude_sections: list[str] | None = None) -> list[dict]:
        from qdrant_client.http import models as qm
        c = self.client()
        must = []
        if sections:
            must.append(qm.FieldCondition(key="section", match=qm.MatchAny(any=list(sections))))
        must_not = []
        if exclude_sections:
            must_not.append(qm.FieldCondition(key="section", match=qm.MatchAny(any=list(exclude_sections))))
        flt = qm.Filter(must=must or None, must_not=must_not or None) if (must or must_not) else None
        if hasattr(c, "query_points"):
            # qdrant-client >= 1.13: метод search удалён — используем query_points
            res = c.query_points(
                collection_name=collection_name(project), query=query_vector.tolist(),
                limit=top, query_filter=flt, with_payload=True,
            )
            hits = list(res.points)
        else:  # старые версии qdrant-client
            hits = c.search(
                collection_name=collection_name(project), query_vector=query_vector.tolist(),
                limit=top, query_filter=flt, with_payload=True,
            )
        return [{"id": h.id, "score": float(h.score), "text": (h.payload or {}).get("text", ""),
                 "payload": h.payload or {}} for h in hits]

    def count(self, project: str) -> int:
        c = self.client()
        try:
            return int(c.count(collection_name=collection_name(project)).count)
        except Exception:
            return 0
