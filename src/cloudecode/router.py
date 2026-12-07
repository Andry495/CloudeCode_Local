from __future__ import annotations

from pathlib import Path

from cloudecode.catalog import load_skills

CODE_LANGS = ("php", "python", "csharp", "android", "1c", "arduino", "perl")
EXTENSIONS = {
    ".php": "php",
    ".py": "python",
    ".cs": "csharp",
    ".csproj": "csharp",
    ".kt": "android",
    ".kts": "android",
    ".bsl": "1c",
    ".os": "1c",
    ".ino": "arduino",
    ".pl": "perl",
    ".pm": "perl",
}


def detect_language(task: str, workspace: Path | None = None, override: str | None = None) -> str:
    if override:
        if override not in CODE_LANGS:
            raise ValueError(f"неизвестный язык: {override}")
        return override
    scores = {lang: 0 for lang in CODE_LANGS}
    text = task.casefold()
    for lang, skill in load_skills().items():
        if lang not in scores:
            continue
        triggers = [part.strip().casefold() for part in skill.get("triggers", "").split(",") if part.strip()]
        for trigger in triggers:
            if trigger in text:
                scores[lang] += 1
    if workspace and workspace.exists():
        for path in workspace.rglob("*"):
            if not path.is_file():
                continue
            if any(part in {".git", "bin", "obj", ".gradle"} for part in path.parts):
                continue
            lang = EXTENSIONS.get(path.suffix.lower())
            if lang:
                scores[lang] += 2
            if path.name == "AndroidManifest.xml":
                scores["android"] += 3
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return "python"
    return best
