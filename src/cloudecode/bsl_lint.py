from __future__ import annotations

import re

OPENERS = {
    "процедура": "процедура",
    "функция": "функция",
    "если": "если",
    "пока": "цикл",
    "для": "цикл",
    "попытка": "попытка",
}
CLOSERS = {
    "конецпроцедуры": "процедура",
    "конецфункции": "функция",
    "конецесли": "если",
    "конеццикла": "цикл",
    "конецпопытки": "попытка",
}
WORD = re.compile(r"[0-9A-Za-zА-Яа-яЁё_]+")


def _strip(line: str) -> str:
    if "//" in line:
        line = line.split("//", 1)[0]
    return re.sub(r'"[^"]*"', '""', line)


def lint_text(text: str, name: str = "module") -> list[str]:
    stack: list[tuple[str, int]] = []
    issues = []
    for number, raw in enumerate(text.splitlines(), 1):
        for token in WORD.findall(_strip(raw).casefold()):
            if token in OPENERS:
                stack.append((OPENERS[token], number))
            elif token in CLOSERS:
                expected = CLOSERS[token]
                if not stack or stack[-1][0] != expected:
                    issues.append(f"{name}:{number}: лишнее «{token}»")
                else:
                    stack.pop()
    for kind, number in stack:
        issues.append(f"{name}:{number}: не закрыт блок «{kind}»")
    return issues
