"""Разбор таблиц, журналов и снимков Windows и Ubuntu. Только стандартная библиотека."""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import statistics
import subprocess
import time
from collections import Counter
from pathlib import Path

from cloudecode.paths import root, safe_join
from cloudecode.results import fail, ok

MAX_TABLE_BYTES = 8_000_000
MAX_ROWS = 20_000
LEVELS = ("FATAL", "CRITICAL", "ERROR", "ERR", "WARN", "WARNING")


def project_file(relative: str) -> Path:
    return safe_join(root(), relative)


def human_bytes(value: int | float) -> str:
    number = float(value)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if abs(number) < 1024 or unit == "ТБ":
            if unit == "Б":
                return f"{int(number)} {unit}"
            return f"{number:.1f} {unit}"
        number /= 1024
    return f"{number:.1f} ТБ"


def _pct(part: int | float, whole: int | float) -> str:
    if not whole:
        return "н/д"
    return f"{(100.0 * part / whole):.0f}%"


def summarize_host(snapshot: dict) -> dict:
    if snapshot.get("schema") != "cloudecode.host.v1":
        return fail("нужен снимок cloudecode.host.v1")
    family = snapshot.get("os_family")
    if family not in {"windows", "ubuntu"}:
        return fail("os_family должен быть windows или ubuntu")
    host = snapshot.get("host") or {}
    memory = snapshot.get("memory") or {}
    cpu = snapshot.get("cpu") or {}
    services = snapshot.get("services") or {}
    findings: list[str] = []
    total = int(memory.get("total_bytes") or 0)
    available = int(memory.get("available_bytes") or 0)
    if total and available / total < 0.10:
        findings.append(f"критично мало памяти: свободно {_pct(available, total)}")
    elif total and available / total < 0.20:
        findings.append(f"мало свободной памяти: {_pct(available, total)}")
    for disk in snapshot.get("disks") or []:
        disk_total = int(disk.get("total_bytes") or 0)
        disk_free = int(disk.get("free_bytes") or 0)
        if not disk_total:
            continue
        if disk_free / disk_total < 0.05:
            findings.append(f"критично мало места на {disk.get('mount')} — свободно {_pct(disk_free, disk_total)}")
        elif disk_free / disk_total < 0.15:
            findings.append(f"мало места на {disk.get('mount')} — свободно {_pct(disk_free, disk_total)}")
    logical = int(cpu.get("logical") or 0)
    load = snapshot.get("load") or []
    if logical and load and float(load[0]) > logical * 1.5:
        findings.append(f"высокая нагрузка: load1 {load[0]} при {logical} потоках")
    for item in services.get("failed") or []:
        findings.append(f"служба не в работе: {item.get('name')} ({item.get('detail', '')})")
    if not findings:
        findings.append("критичных замечаний по памяти, диску, нагрузке и службам нет")
    error_counts = Counter((item.get("source") or "журнал") for item in (snapshot.get("errors") or []))
    lines = [
        "# Разбор хоста",
        "",
        f"- Система: {family}",
        f"- Роль: {host.get('role') or 'не указана'}",
        f"- Имя: {host.get('name') or 'не указано'}",
        f"- ОС: {host.get('os') or ''} {host.get('version') or ''}".rstrip(),
        f"- Архитектура: {host.get('arch') or ''}",
        f"- Снято: {snapshot.get('collected_at') or ''}",
        f"- CPU: {cpu.get('model') or 'н/д'}, ядер {cpu.get('physical') or 'н/д'}, потоков {logical or 'н/д'}",
        f"- Память: свободно {human_bytes(available)} из {human_bytes(total)}",
        f"- Аптайм: {int(snapshot.get('uptime_sec') or 0)} с",
        "",
        "## Замечания",
        "",
    ]
    lines.extend(f"- {item}" for item in findings)
    lines.extend(["", "## Диски", ""])
    for disk in snapshot.get("disks") or []:
        lines.append(
            f"- {disk.get('mount')} — свободно {human_bytes(int(disk.get('free_bytes') or 0))} из {human_bytes(int(disk.get('total_bytes') or 0))}"
        )
    if not snapshot.get("disks"):
        lines.append("- нет данных")
    lines.extend(
        [
            "",
            "## Службы",
            "",
            f"- запущено {int(services.get('running') or 0)}, остановлено {int(services.get('stopped') or 0)}, автозапуск не в работе: {len(services.get('failed') or [])}",
            "",
            "## Журнал ошибок",
            "",
        ]
    )
    if error_counts:
        for source, count in error_counts.most_common(8):
            lines.append(f"- {source}: {count}")
    else:
        lines.append("- за окно сбора ошибок нет")
    lines.extend(["", "## Крупные процессы", ""])
    processes = snapshot.get("processes") or []
    if not processes:
        lines.append("- нет данных")
    for item in processes[:8]:
        lines.append(f"- {item.get('name')} pid {item.get('pid')}: {human_bytes(int(item.get('rss_bytes') or 0))}")
    lines.extend(["", "## Сеть", ""])
    network = snapshot.get("network") or []
    if not network:
        lines.append("- нет данных")
    for item in network:
        addresses = ", ".join(item.get("addresses") or []) or "без IPv4"
        lines.append(f"- {item.get('name')}: {item.get('state')} {addresses}")
    return ok("\n".join(lines).strip() + "\n", findings=findings)


def _as_number(value: str) -> float | None:
    text = value.strip().replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _rows_from_path(path: Path) -> tuple[list[str], list[dict]]:
    if path.stat().st_size > MAX_TABLE_BYTES:
        raise ValueError("таблица больше 8 МБ, для этой машины нужен более узкий файл")
    if path.suffix.lower() == ".jsonl":
        rows = []
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if isinstance(item, dict):
                rows.append({str(key): "" if value is None else str(value) for key, value in item.items()})
            if len(rows) >= MAX_ROWS:
                break
        fields = list(dict.fromkeys(key for row in rows for key in row))
        return fields, rows
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
        if isinstance(payload, dict):
            payload = payload.get("rows") or payload.get("data") or [payload]
        if not isinstance(payload, list):
            raise ValueError("JSON должен быть списком объектов")
        rows = []
        for item in payload[:MAX_ROWS]:
            if isinstance(item, dict):
                rows.append({str(key): "" if value is None else str(value) for key, value in item.items()})
        fields = list(dict.fromkeys(key for row in rows for key in row))
        return fields, rows
    sample = path.read_text(encoding="utf-8-sig", errors="replace")[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.DictReader(handle, dialect=dialect)
        fields = list(reader.fieldnames or [])
        rows = []
        for row in reader:
            rows.append({key: (row.get(key) or "") for key in fields})
            if len(rows) >= MAX_ROWS:
                break
    return fields, rows


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def summarize_table(path: Path) -> dict:
    if not path.is_file():
        return fail("таблица не найдена")
    try:
        fields, rows = _rows_from_path(path)
    except Exception as exc:
        return fail(str(exc))
    if not rows:
        return fail("в таблице нет строк")
    lines = [
        "# Таблица",
        "",
        f"- Файл: {path.name}",
        f"- Строк: {len(rows)}",
        f"- Колонок: {len(fields)}",
        "",
    ]
    for field in fields[:30]:
        raw = [row.get(field, "") for row in rows]
        empty = sum(1 for value in raw if not str(value).strip())
        numbers = [number for number in (_as_number(str(value)) for value in raw) if number is not None]
        if numbers and len(numbers) >= max(1, int(0.7 * (len(raw) - empty))):
            lines.append(
                f"- {field}: чисел {len(numbers)}, пустых {empty}, min {min(numbers):.4g}, "
                f"медиана {statistics.median(numbers):.4g}, среднее {statistics.fmean(numbers):.4g}, "
                f"p95 {_percentile(numbers, 0.95):.4g}, max {max(numbers):.4g}"
            )
        else:
            filled = [str(value).strip() for value in raw if str(value).strip()]
            top = ", ".join(f"{name} ({count})" for name, count in Counter(filled).most_common(3))
            lines.append(f"- {field}: пустых {empty}; частые значения: {top or 'нет'}")
    if len(fields) > 30:
        lines.append(f"- остальные колонки скрыты: {len(fields) - 30}")
    return ok("\n".join(lines).strip() + "\n")


def summarize_log(path: Path) -> dict:
    if not path.is_file():
        return fail("журнал не найден")
    if path.stat().st_size > MAX_TABLE_BYTES:
        return fail("журнал больше 8 МБ, отрежьте окно по времени")
    counts: Counter[str] = Counter()
    repeats: Counter[str] = Counter()
    kept = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        kept += 1
        if kept > 50_000:
            break
        upper = line.upper()
        for level in LEVELS:
            if re.search(rf"\b{level}\b", upper):
                counts[level] += 1
                break
        folded = re.sub(r"\d+", "N", line.strip())
        folded = re.sub(r"\s+", " ", folded)[:180]
        if folded:
            repeats[folded] += 1
    lines = [
        "# Журнал",
        "",
        f"- Файл: {path.name}",
        f"- Строк просмотрено: {kept}",
        "",
        "## Уровни",
        "",
    ]
    if counts:
        lines.extend(f"- {level}: {counts[level]}" for level in LEVELS if counts[level])
    else:
        lines.append("- уровней ERROR и WARN в тексте нет")
    lines.extend(["", "## Повторы", ""])
    for text, count in repeats.most_common(8):
        lines.append(f"- {count}× {text}")
    return ok("\n".join(lines).strip() + "\n")


def collect_windows(dest: Path) -> dict:
    script = root() / "collectors" / "windows" / "collect.ps1"
    if not script.is_file():
        raise RuntimeError("нет collectors\\windows\\collect.ps1")
    dest.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-OutFile",
            str(dest),
        ],
        capture_output=True,
        timeout=90,
        check=False,
    )
    if completed.returncode != 0 or not dest.is_file():
        detail = completed.stderr.decode("utf-8", "replace")[-500:].strip()
        raise RuntimeError(detail or "сбор Windows не удался")
    return json.loads(dest.read_text(encoding="utf-8-sig"))


def _read_meminfo() -> tuple[int, int]:
    total = available = 0
    text = Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            total = int(line.split()[1]) * 1024
        elif line.startswith("MemAvailable:"):
            available = int(line.split()[1]) * 1024
    return total, available


def _linux_processes() -> list[dict]:
    found = []
    proc = Path("/proc")
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        status = entry / "status"
        if not status.is_file():
            continue
        name = ""
        rss = 0
        try:
            for line in status.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Name:"):
                    name = line.split(":", 1)[1].strip()
                elif line.startswith("VmRSS:"):
                    rss = int(line.split()[1]) * 1024
        except OSError:
            continue
        if name:
            found.append({"name": name, "pid": int(entry.name), "rss_bytes": rss})
    found.sort(key=lambda item: item["rss_bytes"], reverse=True)
    return found[:12]


def _linux_disks() -> list[dict]:
    disks = []
    seen = set()
    mounts = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mount, fstype = parts[1], parts[2]
        if fstype not in {"ext4", "ext3", "xfs", "btrfs"} or mount in seen:
            continue
        seen.add(mount)
        usage = shutil.disk_usage(mount)
        disks.append({"mount": mount, "total_bytes": usage.total, "free_bytes": usage.free})
    return disks


def _linux_command(args: list[str], timeout: int = 15) -> str:
    if shutil.which(args[0]) is None:
        return ""
    completed = subprocess.run(args, capture_output=True, timeout=timeout, check=False, text=True)
    return completed.stdout if completed.returncode == 0 else ""


def collect_linux(dest: Path) -> dict:
    os_release = {}
    release = Path("/etc/os-release")
    if release.is_file():
        for line in release.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                os_release[key] = value.strip().strip('"')
    identity = f"{os_release.get('ID', '')} {os_release.get('ID_LIKE', '')}".lower()
    if identity.strip() and "ubuntu" not in identity:
        raise RuntimeError("этот сборщик рассчитан на Ubuntu")
    family = "ubuntu"
    model = ""
    logical = os.cpu_count() or 0
    if Path("/proc/cpuinfo").is_file():
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
    total, available = _read_meminfo()
    uptime = 0
    load: list[float] = []
    if Path("/proc/uptime").is_file():
        uptime = int(float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0]))
    if Path("/proc/loadavg").is_file():
        load = [float(part) for part in Path("/proc/loadavg").read_text(encoding="utf-8").split()[:3]]
    failed = []
    running = stopped = 0
    systemctl = _linux_command(["systemctl", "list-units", "--type=service", "--all", "--no-pager", "--no-legend"])
    for line in systemctl.splitlines():
        if " running " in f" {line} ":
            running += 1
        elif " failed " in f" {line} " or " dead " in f" {line} ":
            stopped += 1
    for line in _linux_command(["systemctl", "--failed", "--no-pager", "--no-legend"]).splitlines():
        name = line.split()[0] if line.split() else ""
        if name and name != "0":
            failed.append({"name": name, "detail": "failed"})
        if len(failed) >= 15:
            break
    errors = []
    journal = _linux_command(["journalctl", "-p", "err", "-n", "20", "--no-pager", "-o", "short-iso"], timeout=20)
    for line in journal.splitlines():
        errors.append({"time": "", "source": "journal", "message": line[:220]})
    network = []
    for line in _linux_command(["ip", "-4", "-br", "addr"]).splitlines():
        parts = line.split()
        if len(parts) >= 3:
            network.append({"name": parts[0], "state": parts[1], "addresses": [parts[2].split("/")[0]]})
    role = "server"
    if os_release.get("VARIANT_ID", "") in {"desktop", "ubuntu-desktop"} or Path("/usr/share/xsessions").exists():
        role = "workstation"
    snapshot = {
        "schema": "cloudecode.host.v1",
        "os_family": family,
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "host": {
            "name": Path("/etc/hostname").read_text(encoding="utf-8").strip() if Path("/etc/hostname").is_file() else os.uname().nodename,
            "os": os_release.get("PRETTY_NAME") or os_release.get("NAME") or "Linux",
            "version": os_release.get("VERSION_ID", ""),
            "arch": os.uname().machine,
            "role": role,
        },
        "cpu": {"model": model, "logical": logical, "physical": logical},
        "memory": {"total_bytes": total, "available_bytes": available},
        "uptime_sec": uptime,
        "load": load,
        "disks": _linux_disks(),
        "processes": _linux_processes(),
        "services": {"running": running, "stopped": stopped, "failed": failed},
        "errors": errors,
        "network": network,
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot


def collect_local(dest: Path) -> dict:
    if os.name == "nt":
        return collect_windows(dest)
    return collect_linux(dest)


def default_inventory_path() -> Path:
    name = os.environ.get("COMPUTERNAME") or "host"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return root() / "data" / "inventory" / f"{name}-{stamp}.json"


def write_report(text: str, name: str) -> Path:
    folder = root() / "data" / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8", newline="\n")
    return path
