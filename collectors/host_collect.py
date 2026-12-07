"""Сбор снимка хоста стандартной библиотекой. Windows и Ubuntu."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cloudecode.inventory import collect_local  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("использование: python3 collectors/host_collect.py data/inventory/host.json", file=sys.stderr)
        return 2
    dest = Path(argv[0])
    if not dest.is_absolute():
        dest = Path(__file__).resolve().parents[1] / dest
    snapshot = collect_local(dest)
    print(f"{snapshot.get('os_family')} {snapshot.get('host', {}).get('name')} -> {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
