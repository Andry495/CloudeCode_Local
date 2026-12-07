from __future__ import annotations


def ok(text: str = "", **extra: object) -> dict:
    data = {"ok": True, "skipped": False, "code": 0, "text": text}
    data.update(extra)
    return data


def fail(text: str, code: int = 1) -> dict:
    return {"ok": False, "skipped": False, "code": code, "text": text}


def skip(text: str) -> dict:
    return {"ok": True, "skipped": True, "code": 0, "text": text}
