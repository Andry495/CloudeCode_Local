"""Выбор локальной модели без цензуры под память и видеокарту этой машины."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from cloudecode.config import load_config
from cloudecode.hardware import memory_gb
from cloudecode.paths import root

GIB = 1024**3
MAX_FILE = 32 * GIB
GPU_HEADROOM = int(1.5 * GIB)
CPU_HEADROOM = int(1.5 * GIB)
OS_RESERVE = 4 * GIB
OVERHEAD = {
    3: 600 * 1024**2,
    7: 900 * 1024**2,
    14: 1400 * 1024**2,
    32: 1800 * 1024**2,
}


@dataclass
class Choice:
    entry: dict
    path: Path
    present: bool
    device: str
    gpu_layers: int
    reason: str
    preferred: dict | None
    budget_bytes: int


def load_catalog() -> list[dict]:
    """В проекте одна штатная модель: models/model.json."""
    path = root() / "models" / "model.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    models = []
    for item in data["models"]:
        if item.get("restrictions", "abliterated") != "abliterated":
            continue
        if int(item["bytes"]) > MAX_FILE:
            continue
        item = dict(item)
        item["restrictions"] = "abliterated"
        models.append(item)
    return models


def runtime_bytes(entry: dict) -> int:
    overhead = entry.get("overhead_bytes")
    if overhead is None:
        overhead = OVERHEAD.get(int(entry["params_b"]), 1024**3)
    return int(entry["bytes"]) + int(overhead)


def model_urls(entry: dict) -> list[str]:
    """Прямых адресов нет: файл копируется из параллельного проекта Сloud_Code."""
    return [str(url) for url in entry.get("urls") or []]


def gib(value: int | float) -> str:
    return f"{value / GIB:.1f} ГБ"


def detect_gpu() -> tuple[str, int]:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except Exception:
        return "", 0
    if result.returncode != 0 or not result.stdout.strip():
        return "", 0
    best_name = ""
    best = 0
    for line in result.stdout.splitlines():
        if "," not in line:
            continue
        name, memory = line.split(",", 1)
        try:
            vram = int(float(memory.strip()) * 1024 * 1024)
        except ValueError:
            continue
        if vram > best:
            best = vram
            best_name = name.strip()
    return best_name, best


def cuda_server_ready() -> bool:
    return (root() / "runtime" / "llama-cuda" / "llama-server.exe").is_file()


def _ready(entry: dict, present: set[str] | None) -> bool:
    if present is not None:
        return entry["id"] in present
    path = root() / "models" / entry["file"]
    if not path.is_file() or path.stat().st_size != int(entry["bytes"]):
        return False
    with path.open("rb") as handle:
        return handle.read(4) == b"GGUF"


def _rank(entry: dict) -> tuple[int, int]:
    return int(entry["params_b"]), int(entry["quant_rank"])


def choose_model(
    memory: tuple[float, float] | None = None,
    gpu: tuple[str, int] | None = None,
    present: set[str] | None = None,
    cuda: bool | None = None,
) -> Choice:
    catalog = load_catalog()
    if not catalog:
        raise RuntimeError("В models/model.json нет модели.")
    smallest = min(catalog, key=_rank)
    total_gb, free_gb = memory if memory is not None else memory_gb()
    total = int(total_gb * GIB)
    free = int(free_gb * GIB)
    if gpu is None:
        gpu_name, vram = detect_gpu()
    else:
        gpu_name, vram = gpu
    if cuda is None:
        cuda = cuda_server_ready()
    gpu_budget = max(0, vram - GPU_HEADROOM) if vram and cuda else 0
    cpu_budget = min(max(0, free - CPU_HEADROOM), max(0, total - OS_RESERVE))
    gpu_fit = []
    cpu_fit = []
    for entry in catalog:
        need = runtime_bytes(entry)
        if gpu_budget and need <= gpu_budget:
            gpu_fit.append(entry)
        elif need <= cpu_budget:
            cpu_fit.append(entry)
    # Видеокарта, если сборка CUDA есть, важнее более крупной модели на CPU.
    if gpu_fit:
        fitting = [(entry, "gpu") for entry in gpu_fit]
    else:
        fitting = [(entry, "cpu") for entry in cpu_fit]
    fitting.sort(key=lambda item: _rank(item[0]), reverse=True)
    preferred = fitting[0][0] if fitting else smallest
    installed = [(entry, device) for entry, device in fitting if _ready(entry, present)]
    if installed:
        entry, device = installed[0]
    else:
        present_entries = [item for item in catalog if _ready(item, present)]
        entry = min(present_entries, key=_rank) if present_entries else smallest
        device = "cpu"
    pinned_id = str(load_config().get("model", {}).get("prefer") or "auto")
    if pinned_id not in {"", "auto"}:
        pinned = next((item for item in catalog if item["id"] == pinned_id), None)
        if pinned and _ready(pinned, present):
            need = runtime_bytes(pinned)
            if (gpu_budget and need <= gpu_budget) or need <= cpu_budget:
                entry = pinned
                device = "gpu" if gpu_budget and need <= gpu_budget else "cpu"
    path = root() / "models" / entry["file"]
    here = _ready(entry, present)
    parts = [
        f"Выбрана {entry['id']} ({entry['params_b']}B {entry['quant']}, файл {gib(entry['bytes'])})",
    ]
    if device == "gpu":
        parts.append(f"на видеокарте {gpu_name or 'NVIDIA'} {gib(vram)}")
    else:
        parts.append(f"на CPU, свободно {free_gb:.1f} ГБ из {total_gb:.1f} ГБ")
        if vram and not cuda:
            parts.append(f"видеокарта {gpu_name} {gib(vram)} есть, но сборка llama.cpp в папке считает на CPU")
    if not fitting:
        parts.append("сейчас в память целиком не помещается: закройте браузер или SolidWorks, либо запуск с --force")
    elif preferred["id"] != entry["id"]:
        if _ready(preferred, present):
            parts.append(f"под эту память лучше подошла бы {preferred['id']}, но выбран уже скачанный файл")
        else:
            parts.append(
                f"под эту память лучше {preferred['id']} ({gib(preferred['bytes'])}), файла нет: python scripts\\bootstrap.py"
            )
    if not here:
        parts.append("файла модели нет в models: скопируйте его из Сloud_Code")
    if len(parts) > 1:
        parts = [parts[0] + " " + parts[1], *parts[2:]]
    reason = ". ".join(part[:1].upper() + part[1:] for part in parts) + "."
    return Choice(
        entry=entry,
        path=path,
        present=here,
        device=device,
        gpu_layers=99 if device == "gpu" else 0,
        reason=reason,
        preferred=preferred if preferred["id"] != entry["id"] else None,
        budget_bytes=gpu_budget if device == "gpu" else cpu_budget,
    )


def fits_device(entry: dict, cpu_budget: int, gpu_budget: int) -> str:
    need = runtime_bytes(entry)
    if gpu_budget and need <= gpu_budget:
        return "gpu"
    if cpu_budget and need <= cpu_budget:
        return "cpu"
    return ""


def startup_report() -> list[str]:
    import platform

    total_gb, free_gb = memory_gb()
    total = int(total_gb * GIB)
    free = int(free_gb * GIB)
    gpu_name, vram = detect_gpu()
    cuda = cuda_server_ready()
    gpu_budget = max(0, vram - GPU_HEADROOM) if vram and cuda else 0
    cpu_budget = min(max(0, free - CPU_HEADROOM), max(0, total - OS_RESERVE))
    choice = choose_model(memory=(total_gb, free_gb), gpu=(gpu_name, vram), cuda=cuda)
    logical = os.cpu_count() or 0
    lines = [
        "Проверка железа:",
        f"- Процессор: {platform.processor() or platform.machine()}, потоков {logical}",
        f"- ОЗУ: всего {total_gb:.1f} ГБ, свободно {free_gb:.1f} ГБ, под модель можно отдать {gib(cpu_budget)}",
    ]
    if vram:
        cuda_text = "сборка CUDA есть" if cuda else "сборки CUDA в папке нет, считается CPU"
        lines.append(f"- Видеокарта: {gpu_name}, {gib(vram)}, {cuda_text}")
    else:
        lines.append("- Видеокарта: дискретной NVIDIA нет")
    lines.append("Что можно запустить:")
    for entry in sorted(load_catalog(), key=_rank):
        path = root() / "models" / entry["file"]
        size = path.stat().st_size if path.is_file() else 0
        ready = _ready(entry, None)
        device = fits_device(entry, cpu_budget, gpu_budget)
        if ready and device:
            state = f"запустится на {device}"
        elif ready:
            state = "файл есть, сейчас не влезет"
        elif 0 < size < int(entry["bytes"]):
            state = f"качается {gib(size)} из {gib(entry['bytes'])}"
        else:
            state = "файла нет"
        if entry["id"] == choice.entry["id"] and ready and device:
            mark = " ← выбрана"
        elif entry["id"] == choice.entry["id"] and ready:
            mark = " ← выбрана, старт после освобождения памяти"
        else:
            mark = ""
        lines.append(f"- {entry['id']}: {entry['params_b']}B {entry['quant']}, файл {gib(entry['bytes'])} — {state}{mark}")
    lines.append(choice.reason)
    report = root() / "cache" / "run" / "hardware-test.json"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(
        json.dumps(
            {
                "total_gb": round(total_gb, 2),
                "free_gb": round(free_gb, 2),
                "gpu": gpu_name,
                "vram_bytes": vram,
                "chosen": choice.entry["id"],
                "lines": lines,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return lines


def catalog_lines(choice: Choice | None = None, present: set[str] | None = None) -> list[str]:
    current = choice or choose_model()
    lines = ["Штатная модель без цензуры:"]
    for entry in sorted(load_catalog(), key=_rank):
        mark = "выбрана" if entry["id"] == current.entry["id"] else ("есть" if _ready(entry, present) else "нет файла")
        lines.append(f"- {entry['id']}: {entry['params_b']}B {entry['quant']}, {gib(entry['bytes'])}, {mark}")
    lines.append(current.reason)
    return lines
