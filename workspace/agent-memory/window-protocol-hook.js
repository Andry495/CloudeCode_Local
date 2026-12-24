#!/usr/bin/env node
// SessionStart / UserPromptSubmit: read LiteLLM /v1/models and align agent window.
"use strict";

const fs = require("fs");
const { syncFromProtocol, formatHint } = require("./litellm-window.js");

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
  payload = {};
}

const eventName = String(
  payload.hook_event_name || payload.hookEventName || "SessionStart"
);

(async () => {
  const live = await syncFromProtocol({
    cwd: payload.cwd || process.cwd(),
    recycle: true,
  });
  const hint = formatHint(live);
  if (!hint) process.exit(0);

  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: eventName,
        additionalContext: hint,
      },
    })
  );
})().catch(() => process.exit(0));
