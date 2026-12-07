from __future__ import annotations

from pathlib import Path

from cloudecode.paths import root


def clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n…[обрезано]"


def parse_document(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for line in parts[1].splitlines():
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip()
            body = parts[2]
    meta["body"] = body.strip()
    meta["id"] = meta.get("id") or path.parent.name
    meta["title"] = meta.get("title") or meta["id"]
    return meta


def load_agents() -> dict[str, dict]:
    found = {}
    base = root() / "agents"
    if not base.exists():
        return found
    for path in base.glob("*/AGENT.md"):
        item = parse_document(path)
        found[item["id"]] = item
    return found


def load_skills() -> dict[str, dict]:
    found = {}
    base = root() / "skills"
    if not base.exists():
        return found
    for path in base.glob("*/SKILL.md"):
        item = parse_document(path)
        found[item["id"]] = item
    return found


def skill_text(skills: dict[str, dict], names: list[str], limit: int = 1500) -> str:
    parts = []
    for name in names:
        item = skills.get(name)
        if not item:
            continue
        parts.append(f"## {item['title']}\n{clip(item['body'], limit)}")
    return "\n\n".join(parts)
