#!/usr/bin/env node
// UserPromptSubmit: tiny auto-route only (no ledger dump — that refilled the window).
const fs = require("fs");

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

const prompt = String(
  payload.prompt || payload.user_prompt || payload.message || ""
).toLowerCase();

(function resetTurnReads() {
  try {
    const path = require("path");
    const cwd = String(payload.cwd || process.cwd() || "");
    const root = fs.existsSync(path.join(cwd, "model.json")) ? cwd : process.cwd();
    const id = String(payload.session_id || payload.sessionId || "anon").replace(
      /[^a-zA-Z0-9._-]/g,
      "_"
    );
    const file = path.join(root, "runtime", "read-hygiene", (id || "anon") + ".json");
    if (!fs.existsSync(file)) return;
    const state = JSON.parse(fs.readFileSync(file, "utf8"));
    state.turnReads = 0;
    fs.writeFileSync(file, JSON.stringify(state));
  } catch {
    // Turn reset must not block the prompt.
  }
})();

if (!prompt) process.exit(0);

const surveyRe =
  /(весь\s+проект|посмотри\s+проект|разбер\w*\s+проект|проанализ\w*|модерниз\w*|оптимиз\w*|перепис\w*\s+(драйвер|движок)|как\s+устроен|moderniz\w*|look\s+at\s+(the\s+)?project|analyze\s+(the\s+)?(codebase|project)|survey|движок|драйвер)/i;

const continueRe =
  /(продолж\w*|следующ\w*\s+шаг|continue|next\s+step|resume)/i;

let msg;
if (surveyRe.test(prompt)) {
  msg =
    "AUTO: cloudcode-survey. bin\\ledger.cmd status --compact → one survey zone (graphify query → few files → note → done). No tree dump. Do not ask skill name.";
} else if (continueRe.test(prompt)) {
  msg =
    "AUTO: continue. bin\\ledger.cmd status --compact → first next id → done/add.";
} else {
  msg =
    "AUTO: bin\\ledger.cmd status --compact first. Broad project intent → survey. Never ask skill name.";
}

process.stdout.write(
  JSON.stringify({
    hookSpecificOutput: {
      hookEventName: "UserPromptSubmit",
      additionalContext: msg,
    },
  })
);
