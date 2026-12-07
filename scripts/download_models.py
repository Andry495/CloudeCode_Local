# -*- coding: utf-8 -*-
"""Проверить штатную модель из models/model.json. Если файла нет и адресов нет, подсказать, откуда копировать."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from bootstrap import install_one, log  # noqa: E402
from cloudecode.model_select import load_catalog  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    catalog = load_catalog()
    total = sum(int(item["bytes"]) for item in catalog)
    log(f"моделей в каталоге: {len(catalog)}, суммарно {total / 1024**3:.1f} ГБ")
    pending = list(catalog)
    idle_rounds = 0
    while pending and idle_rounds < 2:
        log(f"осталось файлов: {len(pending)}")
        grew = False
        again = []
        for entry in pending:
            dest = ROOT / "models" / entry["file"]
            before = dest.stat().st_size if dest.exists() else 0
            if install_one(entry):
                grew = True
                continue
            after = dest.stat().st_size if dest.exists() else 0
            if after > before:
                grew = True
            again.append(entry)
        pending = again
        idle_rounds = 0 if grew else idle_rounds + 1
    if pending:
        log("не скачались: " + ", ".join(item["id"] for item in pending))
        return 1
    log("все модели каталога лежат в models")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
