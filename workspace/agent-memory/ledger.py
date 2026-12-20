#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portable CloudCode work ledger — SQLite + FTS5, no pip install.

Uses runtime\\python (stdlib sqlite3 only). DB file lives next to this script.
PROGRESS.md is a generated slim view for humans/hooks — source of truth is ledger.sqlite.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "ledger.sqlite"
MD_PATH = HERE / "PROGRESS.md"
KINDS = ("goal", "done", "next", "wip", "blocker", "decision", "note")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(db: Path = DB_PATH) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def init_schema(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS items (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            kind       TEXT NOT NULL CHECK (kind IN ('goal','done','next','wip','blocker','decision','note')),
            title      TEXT NOT NULL,
            body       TEXT NOT NULL DEFAULT '',
            status     TEXT NOT NULL DEFAULT 'open'
                       CHECK (status IN ('open','done','cancelled')),
            sort       INTEGER NOT NULL DEFAULT 0,
            agent      TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            closed_at  TEXT
        );

        CREATE TABLE IF NOT EXISTS links (
            from_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            to_id   INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            rel     TEXT NOT NULL DEFAULT 'related',
            PRIMARY KEY (from_id, to_id, rel)
        );

        CREATE TABLE IF NOT EXISTS events (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER REFERENCES items(id) ON DELETE SET NULL,
            agent   TEXT NOT NULL DEFAULT '',
            action  TEXT NOT NULL,
            note    TEXT NOT NULL DEFAULT '',
            ts      TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
            title, body, kind, content='items', content_rowid='id'
        );

        CREATE TRIGGER IF NOT EXISTS items_ai AFTER INSERT ON items BEGIN
            INSERT INTO items_fts(rowid, title, body, kind)
            VALUES (new.id, new.title, new.body, new.kind);
        END;
        CREATE TRIGGER IF NOT EXISTS items_ad AFTER DELETE ON items BEGIN
            INSERT INTO items_fts(items_fts, rowid, title, body, kind)
            VALUES ('delete', old.id, old.title, old.body, old.kind);
        END;
        CREATE TRIGGER IF NOT EXISTS items_au AFTER UPDATE ON items BEGIN
            INSERT INTO items_fts(items_fts, rowid, title, body, kind)
            VALUES ('delete', old.id, old.title, old.body, old.kind);
            INSERT INTO items_fts(rowid, title, body, kind)
            VALUES (new.id, new.title, new.body, new.kind);
        END;
        """
    )
    con.commit()


def log_event(con: sqlite3.Connection, item_id: int | None, action: str, note: str = "", agent: str = "") -> None:
    con.execute(
        "INSERT INTO events(item_id, agent, action, note, ts) VALUES (?,?,?,?,?)",
        (item_id, agent, action, note, utc_now()),
    )


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def get_meta(con: sqlite3.Connection, key: str, default: str = "") -> str:
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def add_item(
    con: sqlite3.Connection,
    kind: str,
    title: str,
    body: str = "",
    status: str = "open",
    sort: int | None = None,
    agent: str = "",
) -> int:
    if kind not in KINDS:
        raise SystemExit(f"unknown kind: {kind}")
    now = utc_now()
    if sort is None:
        mx = con.execute(
            "SELECT COALESCE(MAX(sort),0)+1 AS n FROM items WHERE kind=?", (kind,)
        ).fetchone()["n"]
        sort = int(mx)
    cur = con.execute(
        """INSERT INTO items(kind, title, body, status, sort, agent, created_at, updated_at, closed_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            kind,
            title.strip(),
            body.strip(),
            status,
            sort,
            agent,
            now,
            now,
            now if status == "done" else None,
        ),
    )
    item_id = int(cur.lastrowid)
    log_event(con, item_id, "add", title, agent)
    return item_id


def close_item(con: sqlite3.Connection, item_id: int, status: str = "done", agent: str = "") -> None:
    now = utc_now()
    con.execute(
        "UPDATE items SET status=?, updated_at=?, closed_at=? WHERE id=?",
        (status, now, now, item_id),
    )
    # next/wip → done kind for history clarity when closing a next step
    row = con.execute("SELECT kind FROM items WHERE id=?", (item_id,)).fetchone()
    if row and row["kind"] in ("next", "wip") and status == "done":
        con.execute(
            "UPDATE items SET kind='done', updated_at=? WHERE id=?", (now, item_id)
        )
    log_event(con, item_id, status, "", agent)


def link_items(con: sqlite3.Connection, from_id: int, to_id: int, rel: str = "related") -> None:
    con.execute(
        "INSERT OR IGNORE INTO links(from_id, to_id, rel) VALUES (?,?,?)",
        (from_id, to_id, rel),
    )


def cmd_init(_: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    if not get_meta(con, "goal"):
        set_meta(con, "goal", "Portable CloudCode: stable local model + agents + continuity")
    con.commit()
    print(f"OK {DB_PATH}")


def rows_by_kind(con: sqlite3.Connection, kind: str, status: str | None = "open", limit: int = 50):
    if status:
        return con.execute(
            "SELECT * FROM items WHERE kind=? AND status=? ORDER BY sort, id LIMIT ?",
            (kind, status, limit),
        ).fetchall()
    return con.execute(
        "SELECT * FROM items WHERE kind=? ORDER BY sort, id LIMIT ?",
        (kind, limit),
    ).fetchall()


def format_status(con: sqlite3.Connection, compact: bool = False) -> str:
    goal = get_meta(con, "goal") or "(цель не задана)"
    lines = [
        "Ledger CloudCode (SQLite). Источник правды: workspace/agent-memory/ledger.sqlite",
        "",
        "## Цель",
        goal,
        "",
        "## Следующий шаг",
    ]
    nxt = rows_by_kind(con, "next", "open", 5)
    if not nxt:
        lines.append("- (нет открытых шагов)")
    else:
        for i, r in enumerate(nxt, 1):
            lines.append(f"{i}. [{r['id']}] {r['title']}")
            if r["body"] and not compact:
                lines.append(f"   {r['body']}")

    blockers = rows_by_kind(con, "blocker", "open", 5)
    lines += ["", "## Блокеры"]
    if not blockers:
        lines.append("- (нет)")
    else:
        for r in blockers:
            lines.append(f"- [{r['id']}] {r['title']}")

    if compact:
        return "\n".join(lines) + "\n"

    wip = rows_by_kind(con, "wip", "open", 5)
    lines += ["", "## В работе"]
    if not wip:
        lines.append("- (пусто)")
    else:
        for r in wip:
            lines.append(f"- [{r['id']}] {r['title']}")

    decisions = rows_by_kind(con, "decision", None, 8)
    lines += ["", "## Решения (последние)"]
    if not decisions:
        lines.append("- (нет)")
    else:
        for r in decisions[-8:]:
            lines.append(f"- [{r['id']}] {r['title']}")

    done = con.execute(
        "SELECT * FROM items WHERE kind='done' AND status='done' ORDER BY closed_at DESC, id DESC LIMIT 12"
    ).fetchall()
    lines += ["", "## Сделано (недавнее)"]
    if not done:
        lines.append("- (пусто)")
    else:
        for r in done:
            lines.append(f"- [x] [{r['id']}] {r['title']}")

    lines += [
        "",
        "## Как обновлять",
        "bin\\ledger.cmd add next \"текст\"",
        "bin\\ledger.cmd done <id>",
        "bin\\ledger.cmd search \"запрос\"",
        "bin\\ledger.cmd export-md",
        "",
    ]
    return "\n".join(lines)


def cmd_status(args: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    text = format_status(con, compact=bool(args.compact))
    if args.json:
        nxt = [dict(r) for r in rows_by_kind(con, "next", "open", 10)]
        print(json.dumps({"goal": get_meta(con, "goal"), "next": nxt}, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(text)


def cmd_add(args: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    kind = args.kind
    title = " ".join(args.title).strip()
    if not title:
        raise SystemExit("пустой title")
    if kind == "goal":
        set_meta(con, "goal", title)
        log_event(con, None, "goal", title, args.agent or "")
        con.commit()
        print("goal updated")
        return
    item_id = add_item(con, kind, title, args.body or "", agent=args.agent or "")
    if args.link:
        link_items(con, item_id, int(args.link), args.rel or "related")
    con.commit()
    print(f"added {kind} id={item_id}")
    if not args.no_export:
        export_md(con)


def cmd_done(args: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    close_item(con, int(args.id), "done", args.agent or "")
    con.commit()
    print(f"done id={args.id}")
    if not args.no_export:
        export_md(con)


def cmd_cancel(args: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    close_item(con, int(args.id), "cancelled", args.agent or "")
    con.commit()
    print(f"cancelled id={args.id}")
    if not args.no_export:
        export_md(con)


def cmd_search(args: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    q = " ".join(args.query).strip()
    if not q:
        raise SystemExit("пустой запрос")
    # FTS5: quote tokens simply
    tokens = re.findall(r"[\wа-яА-ЯёЁ]+", q, flags=re.UNICODE)
    if not tokens:
        raise SystemExit("нет токенов для поиска")
    fts_q = " AND ".join(f'"{t}"' for t in tokens[:12])
    try:
        rows = con.execute(
            """
            SELECT i.id, i.kind, i.title, i.status, i.updated_at,
                   snippet(items_fts, 1, '«', '»', '…', 12) AS snip
            FROM items_fts
            JOIN items i ON i.id = items_fts.rowid
            WHERE items_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (fts_q, int(args.limit)),
        ).fetchall()
    except sqlite3.OperationalError:
        # fallback LIKE
        like = f"%{q}%"
        rows = con.execute(
            """
            SELECT id, kind, title, status, updated_at, substr(body,1,80) AS snip
            FROM items
            WHERE title LIKE ? OR body LIKE ?
            ORDER BY updated_at DESC LIMIT ?
            """,
            (like, like, int(args.limit)),
        ).fetchall()
    if not rows:
        print("(ничего)")
        return
    for r in rows:
        print(f"[{r['id']}] {r['kind']}/{r['status']}: {r['title']}")
        if r["snip"]:
            print(f"    {r['snip']}")


def cmd_link(args: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    link_items(con, int(args.src), int(args.dst), args.rel or "related")
    con.commit()
    print(f"linked {args.src} -[{args.rel or 'related'}]-> {args.dst}")


def cmd_graph(args: argparse.Namespace) -> None:
    """Emit a small mermaid/graph fragment of recent links — not the code graphify."""
    con = connect()
    init_schema(con)
    links = con.execute(
        """
        SELECT l.from_id, l.to_id, l.rel, a.kind AS fk, a.title AS ft, b.kind AS tk, b.title AS tt
        FROM links l
        JOIN items a ON a.id = l.from_id
        JOIN items b ON b.id = l.to_id
        ORDER BY l.from_id DESC LIMIT ?
        """,
        (int(args.limit),),
    ).fetchall()
    if args.format == "json":
        print(json.dumps([dict(r) for r in links], ensure_ascii=False, indent=2))
        return
    print("```mermaid")
    print("graph LR")
    for r in links:
        ft = r["ft"].replace('"', "'")[:40]
        tt = r["tt"].replace('"', "'")[:40]
        print(f'  i{r["from_id"]}["{r["fk"]}:{ft}"] -->|{r["rel"]}| i{r["to_id"]}["{r["tk"]}:{tt}"]')
    if not links:
        print("  empty((no links))")
    print("```")


def export_md(con: sqlite3.Connection, path: Path = MD_PATH) -> None:
    goal = get_meta(con, "goal") or ""
    lines = [
        "# Журнал CloudCode",
        "",
        "Сгенерировано из `ledger.sqlite` (`bin\\ledger.cmd export-md`). "
        "Источник правды — SQLite; этот файл — slim-вид для хуков и людей.",
        "",
        "## Цель",
        "",
        goal,
        "",
        "## Сделано",
        "",
    ]
    done = con.execute(
        "SELECT * FROM items WHERE kind='done' AND status='done' ORDER BY COALESCE(closed_at, updated_at) DESC, id DESC LIMIT 40"
    ).fetchall()
    if not done:
        lines.append("- (пусто)")
    else:
        for r in done:
            lines.append(f"- [x] {r['title']}")

    lines += ["", "## Следующий шаг", ""]
    for i, r in enumerate(rows_by_kind(con, "next", "open", 5), 1):
        lines.append(f"{i}. {r['title']}")
    if not rows_by_kind(con, "next", "open", 1):
        lines.append("- (нет)")

    lines += ["", "## В работе", ""]
    wip = rows_by_kind(con, "wip", "open", 10)
    if not wip:
        lines.append("- (пусто)")
    else:
        for r in wip:
            lines.append(f"- {r['title']}")

    lines += ["", "## Блокеры", ""]
    blockers = rows_by_kind(con, "blocker", "open", 10)
    if not blockers:
        lines.append("- (нет)")
    else:
        for r in blockers:
            lines.append(f"- {r['title']}")

    lines += ["", "## Решения", ""]
    decisions = con.execute(
        "SELECT * FROM items WHERE kind='decision' ORDER BY id DESC LIMIT 20"
    ).fetchall()
    if not decisions:
        lines.append("- (нет)")
    else:
        for r in reversed(list(decisions)):
            lines.append(f"- {r['title']}")

    lines += [
        "",
        "## Как обновлять",
        "",
        "Не правьте этот файл вручную как единственный источник. Используйте:",
        "",
        "```bat",
        "bin\\ledger.cmd status",
        "bin\\ledger.cmd add next \"следующий пункт\"",
        "bin\\ledger.cmd done <id>",
        "bin\\ledger.cmd search \"слово\"",
        "bin\\ledger.cmd export-md",
        "```",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {path}")


def cmd_export_md(_: argparse.Namespace) -> None:
    con = connect()
    init_schema(con)
    export_md(con)


def parse_md_sections(text: str) -> dict[str, str]:
    parts = re.split(r"(?m)^## ", text)
    out: dict[str, str] = {}
    for part in parts[1:]:
        lines = part.splitlines()
        if not lines:
            continue
        title = lines[0].strip()
        out[title] = "\n".join(lines[1:]).strip()
    return out


def bullet_lines(block: str) -> list[str]:
    items = []
    for line in block.splitlines():
        m = re.match(r"^\s*(?:[-*]|\d+\.)\s+(?:\[.\]\s*)?(.*)$", line)
        if m and m.group(1).strip():
            items.append(m.group(1).strip())
    return items


def cmd_import_md(args: argparse.Namespace) -> None:
    path = Path(args.path) if args.path else MD_PATH
    if not path.is_file():
        raise SystemExit(f"нет файла {path}")
    text = path.read_text(encoding="utf-8")
    sec = parse_md_sections(text)
    con = connect()
    init_schema(con)

    # wipe open operational items if --replace
    if args.replace:
        con.execute("DELETE FROM items")
        con.execute("DELETE FROM links")
        con.execute("DELETE FROM events")
        try:
            con.execute("INSERT INTO items_fts(items_fts) VALUES('rebuild')")
        except sqlite3.OperationalError:
            pass

    goal = sec.get("Цель", "").strip()
    if goal:
        set_meta(con, "goal", goal)

    for title in bullet_lines(sec.get("Сделано", "")):
        add_item(con, "done", title, status="done")
    for title in bullet_lines(sec.get("Следующий шаг", "")):
        add_item(con, "next", title, status="open")
    for title in bullet_lines(sec.get("В работе", "")):
        if title not in ("(пусто)", "(нет)"):
            add_item(con, "wip", title, status="open")
    for title in bullet_lines(sec.get("Блокеры", "")):
        if title not in ("(пусто)", "(нет)"):
            add_item(con, "blocker", title, status="open")
    for title in bullet_lines(sec.get("Решения", "")):
        if title not in ("(пусто)", "(нет)"):
            add_item(con, "decision", title, status="open")

    con.commit()
    export_md(con)
    print(f"imported from {path}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ledger", description="Portable CloudCode SQLite ledger")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create DB schema")

    sp = sub.add_parser("status", help="slim status for agents/hooks")
    sp.add_argument("--compact", action="store_true")
    sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("add", help="add item")
    sp.add_argument("kind", choices=KINDS)
    sp.add_argument("title", nargs="+")
    sp.add_argument("--body", default="")
    sp.add_argument("--agent", default="")
    sp.add_argument("--link", type=int, default=None)
    sp.add_argument("--rel", default="related")
    sp.add_argument("--no-export", action="store_true")

    sp = sub.add_parser("done", help="mark item done")
    sp.add_argument("id")
    sp.add_argument("--agent", default="")
    sp.add_argument("--no-export", action="store_true")

    sp = sub.add_parser("cancel", help="cancel item")
    sp.add_argument("id")
    sp.add_argument("--agent", default="")
    sp.add_argument("--no-export", action="store_true")

    sp = sub.add_parser("search", help="FTS search")
    sp.add_argument("query", nargs="+")
    sp.add_argument("--limit", default=15)

    sp = sub.add_parser("link", help="link two items")
    sp.add_argument("src", type=int)
    sp.add_argument("dst", type=int)
    sp.add_argument("--rel", default="related")

    sp = sub.add_parser("graph", help="link graph snippet")
    sp.add_argument("--limit", default=30)
    sp.add_argument("--format", choices=("mermaid", "json"), default="mermaid")

    sub.add_parser("export-md", help="regenerate PROGRESS.md from DB")

    sp = sub.add_parser("import-md", help="import PROGRESS.md into DB")
    sp.add_argument("--path", default="")
    sp.add_argument("--replace", action="store_true")

    return p


def main(argv: list[str] | None = None) -> None:
    # Windows consoles
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    {
        "init": cmd_init,
        "status": cmd_status,
        "add": cmd_add,
        "done": cmd_done,
        "cancel": cmd_cancel,
        "search": cmd_search,
        "link": cmd_link,
        "graph": cmd_graph,
        "export-md": cmd_export_md,
        "import-md": cmd_import_md,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
