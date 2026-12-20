#!/usr/bin/env node
// Tiny SessionStart/Stop — must not refill context after /clear.
const { spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const event = process.argv[2] || "SessionStart";
const root = process.env.CLAUDE_PROJECT_DIR || process.cwd();
const py = path.join(root, "runtime", "python", "python.exe");
const ledger = path.join(root, "workspace", "agent-memory", "ledger.py");

function emit(hookEventName, additionalContext) {
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName,
        additionalContext,
      },
    })
  );
}

if (event === "Stop") {
  emit("Stop", "bin\\ledger.cmd done <id> / add next before ending.");
  process.exit(0);
}

let nextLine = "bin\\ledger.cmd status --compact";
try {
  if (fs.existsSync(py) && fs.existsSync(ledger)) {
    const r = spawnSync(py, [ledger, "status", "--compact"], {
      encoding: "utf8",
      cwd: root,
      windowsHide: true,
      timeout: 5000,
      maxBuffer: 64 * 1024,
    });
    if (r.status === 0 && r.stdout) {
      const lines = r.stdout.split(/\r?\n/).filter((l) => /^\d+\./.test(l.trim()));
      if (lines[0]) nextLine = lines.slice(0, 3).join(" | ");
    }
  }
} catch (_) {}

emit(
  "SessionStart",
  `LEAN CloudCode. Auto survey on broad asks. Next: ${nextLine.slice(0, 400)}`
);
