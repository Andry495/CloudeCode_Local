from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass


class MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


@dataclass
class Profile:
    context: int
    threads: int
    batch: int
    free_gb: float
    total_gb: float
    note: str


def memory_gb() -> tuple[float, float]:
    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0.0, 0.0
    gigabyte = 1024**3
    return status.ullTotalPhys / gigabyte, status.ullAvailPhys / gigabyte


def inference_profile(cfg: dict, params_b: int | None = None) -> Profile:
    total, free = memory_gb()
    model = cfg["model"]
    if params_b is None:
        from cloudecode.model_select import choose_model

        params_b = int(choose_model().entry.get("params_b", 3))
    logical = os.cpu_count() or 4
    threads = max(2, min(int(model.get("threads", 8)), max(2, logical // 2)))
    context = int(model.get("context", 32768))
    note = "контекст как у модели, чтобы запрос Claude Code поместился целиком"
    if free < float(model.get("low_ram_free_gb", 4.0)):
        threads = min(threads, int(model.get("low_ram_threads", 3)))
        if params_b <= 7 and free >= 3:
            note = "контекст 32768 для Claude Code, потоки уменьшены: памяти мало"
        else:
            context = int(model.get("low_ram_context", 16384))
            note = "мало свободной памяти: контекст и число потоков уменьшены"
    return Profile(
        context=context,
        threads=threads,
        batch=int(model.get("batch", 128)),
        free_gb=free,
        total_gb=total,
        note=note,
    )


def can_load_model(cfg: dict, force: bool = False, choice=None) -> tuple[bool, str]:
    from cloudecode.model_select import choose_model, gib, runtime_bytes

    picked = choice or choose_model()
    _total, free = memory_gb()
    if picked.device == "gpu":
        if free < 2 and not force:
            return False, f"Свободно {free:.1f} ГБ. Даже с видеокартой оставьте системе хотя бы 2 ГБ."
        return True, ""
    need = runtime_bytes(picked.entry) / (1024**3) + 0.5
    floor = float(cfg["model"].get("min_free_gb", 3.0))
    own = picked.entry.get("min_free_gb")
    if own is not None:
        # MoE-модель читается через mmap: рабочий набор меньше файла, берём порог из описания модели.
        need = float(own)
    else:
        need = max(need, floor if picked.entry["params_b"] <= 3 else need)
    if free < need and not force:
        return False, (
            f"Свободно {free:.1f} ГБ, для {picked.entry['id']} нужно около {need:.1f} ГБ "
            f"(файл {gib(picked.entry['bytes'])}). "
            "Иначе модель вытеснит браузер, SolidWorks или редактор в файл подкачки. "
            "Закройте тяжёлую программу или запустите с --force."
        )
    return True, ""
