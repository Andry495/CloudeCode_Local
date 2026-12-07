from __future__ import annotations

import re

FILE_BLOCK = re.compile(
    r"```(?:file|path):\s*([^\n]+)\n(.*?)```",
    re.DOTALL | re.IGNORECASE,
)
DIAGRAM_BLOCK = re.compile(r"```diagram\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_files(text: str) -> list[tuple[str, str]]:
    found = []
    for match in FILE_BLOCK.finditer(text):
        relative = match.group(1).strip().strip("`").strip()
        content = match.group(2)
        if content.startswith("\n"):
            content = content[1:]
        if content.endswith("\n"):
            content = content[:-1]
        if relative:
            found.append((relative, content))
    return found


def parse_diagram(text: str) -> dict | None:
    match = DIAGRAM_BLOCK.search(text)
    if not match:
        return None
    title = "Схема"
    nodes = []
    seen: dict[str, dict] = {}
    edges = []
    for raw in match.group(1).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("title "):
            title = line.split(" ", 1)[1].strip()
            continue
        if line.lower().startswith("box "):
            rest = line.split(" ", 1)[1].strip()
            if " " in rest:
                ident, label = rest.split(" ", 1)
                label = label.strip().strip('"')
            else:
                ident, label = rest, rest
            if ident not in seen:
                seen[ident] = {"id": ident, "label": label}
                nodes.append(seen[ident])
            continue
        if line.lower().startswith("arrow "):
            parts = line.split(" ", 1)[1].strip().split()
            if len(parts) < 2:
                continue
            label = " ".join(parts[2:]).strip().strip('"') if len(parts) > 2 else ""
            edges.append({"src": parts[0], "dst": parts[1], "label": label})
            for ident in (parts[0], parts[1]):
                if ident not in seen:
                    seen[ident] = {"id": ident, "label": ident}
                    nodes.append(seen[ident])
    if not nodes:
        return None
    return {"title": title, "nodes": nodes, "edges": edges}
