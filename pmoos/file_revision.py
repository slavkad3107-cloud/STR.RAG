"""Метка изменения файла для сброса производных данных текущего процесса."""

import hashlib
import os

if os.name == "nt":
    import ctypes
    import msvcrt

    class _BasicInfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_longlong) for name in
                    ("created", "accessed", "written", "changed")] + [("attributes", ctypes.c_uint32)]

    _basic = ctypes.WinDLL("kernel32", use_last_error=True).GetFileInformationByHandleEx
    _basic.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(_BasicInfo), ctypes.c_uint32]
    _basic.restype = ctypes.c_int


def _change(stream, info):
    if os.name != "nt":
        return info.st_ctime_ns
    # В Windows st_ctime может означать создание. Возврат LastWriteTime
    # при переносе не отменяет изменение файла в NTFS (ChangeTime).
    basic = _BasicInfo()
    if _basic(msvcrt.get_osfhandle(stream.fileno()), 0, ctypes.byref(basic), ctypes.sizeof(basic)):
        return basic.changed or None
    return None


def file_revision(path):
    """Файл и состояние по одному дескриптору. Отсутствие обрабатывает вызывающий код."""
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        change = _change(stream, info)
        if change is None or info.st_size <= 256 * 1024:
            # Малые файлы успевают перезаписаться в пределах одного шага
            # системных часов. При восстановленной дате даже ChangeTime
            # бывает прежним. Крупный индекс читаем целиком только при
            # отсутствии системной отметки изменения.
            digest = hashlib.sha256()
            block_size = min(1024 * 1024, info.st_size + 1)
            for chunk in iter(lambda: stream.read(block_size), b""):
                digest.update(chunk)
            change = (change, digest.digest())
    return str(path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, change
