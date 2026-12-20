#!/usr/bin/env node
// PreToolUse Bash/Shell: block recursive dumps and whole-file cats of huge sources.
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

const tool = String(payload.tool_name || payload.toolName || "");
const input = payload.tool_input || payload.toolInput || {};
const cmd = String(
  input.command || input.cmd || input.arguments || input.code || ""
);

const isShell = /Bash|bash|Shell|shell|run_commands|PowerShell/i.test(
  tool + " " + cmd
);
if (!isShell || !cmd) process.exit(0);

function deny(msg) {
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: "PreToolUse",
        permissionDecision: "deny",
        permissionDecisionReason: msg,
      },
    })
  );
  process.exit(0);
}

const recursive =
  /Get-ChildItem[\s\S]{0,240}-Recurse/i.test(cmd) ||
  /\bgci\b[\s\S]{0,240}-Recurse/i.test(cmd) ||
  /\b(dir|ls|tree)\b[\s\S]{0,120}(\/[sS]|-R|--recursive)/i.test(cmd) ||
  /\bfind\s+\S+[\s\S]{0,80}-type\s+f/i.test(cmd) ||
  /rg\s+[^\n]{0,60}--files[^\n]{0,120}(runtime|node_modules|graphify-out|models|claude-home[\\/]+plugins)/i.test(
    cmd
  ) ||
  /Get-ChildItem[\s\S]{0,80}(runtime|node_modules|graphify-out|models)[\\/]?[\s\S]{0,40}-Recurse/i.test(
    cmd
  );

if (recursive) {
  deny(
    [
      "Blocked: recursive/full-tree dump fills the local window (Autocompact thrashing).",
      "Staged survey: bin\\ledger.cmd status --compact → graphify query → few Read chunks (limit<=120) → ledger note.",
    ].join("\n")
  );
}

const hugeCat =
  /(Get-Content|gc|type|cat|less|more)\s+[^\n]*(main\.rs|GRAPH_REPORT\.md|graph\.json|\.min\.js)/i.test(
    cmd
  ) && !/(-TotalCount|-Head|-First|Select-Object[\s\S]{0,40}-First|\|)\s*/i.test(cmd);

if (hugeCat) {
  deny(
    [
      "Blocked: dumping a huge file via shell refills context.",
      "Use Read with offset+limit<=120, or bin\\graphify.cmd query/explain --budget 800.",
    ].join("\n")
  );
}

// Accidental full Get-Content of large paths without -TotalCount/-Head
if (
  /Get-Content\s+[^\n\\/]*(ecc2[\\/]+src[\\/]+main\.rs|graphify-out)/i.test(cmd) &&
  !/-TotalCount|-Head|-First| -TotalCount |Select-Object/i.test(cmd)
) {
  deny(
    "Blocked: Get-Content of huge path without -TotalCount. Use -TotalCount 120 or Read limit<=120."
  );
}

process.exit(0);
