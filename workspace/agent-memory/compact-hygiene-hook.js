#!/usr/bin/env node
// PreCompact / SessionStart: keep the seen-Read set, reset the per-turn counter.
const fs = require("fs");
const path = require("path");

let raw = "";
try {
  raw = fs.readFileSync(0, "utf8");
} catch {
  raw = "";
}

let payload = {};
try {
  payload = raw ? JSON.parse(raw) : {};
} catch {
  process.exit(0);
}

const event = String(payload.hook_event_name || payload.hookEventName || "");
const cwd = String(payload.cwd || process.cwd() || "");
const root = fs.existsSync(path.join(cwd, "model.json")) ? cwd : process.cwd();
const id = String(payload.session_id || payload.sessionId || "anon").replace(
  /[^a-zA-Z0-9._-]/g,
  "_"
);
const dir = path.join(root, "runtime", "read-hygiene");
const file = path.join(dir, (id || "anon") + ".json");

try {
  fs.mkdirSync(dir, { recursive: true });
  if (/SessionStart/i.test(event)) {
    if (fs.existsSync(file)) fs.unlinkSync(file);
  } else {
    let state = { seen: [], turnReads: 0, compacted: false };
    try {
      state = JSON.parse(fs.readFileSync(file, "utf8"));
    } catch {
      state = { seen: [], turnReads: 0, compacted: false };
    }
    state.turnReads = 0;
    state.compacted = true;
    fs.writeFileSync(file, JSON.stringify(state));
  }
} catch {
  // Compact bookkeeping must not block Claude.
}

if (/PreCompact/i.test(event)) {
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: "PreCompact",
        additionalContext:
          "After this compact, continue from the summary. Do not re-read the same file chunk. Read only a new offset, at most 4 files, limit<=120.",
      },
    })
  );
}

process.exit(0);
