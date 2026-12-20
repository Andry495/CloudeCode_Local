#!/usr/bin/env node
// PreToolUse Read|Glob: stop context thrashing — cap every Read, deny dump globs,
// deny a repeated chunk, and cap Reads per user turn.
const fs = require("fs");
const path = require("path");

const MAX_LINES = 120;
const HARD_BYTES = 80 * 1024;
const MAX_READS_PER_TURN = 4;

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
const isReadLike = /^(Read|read_file|readFile|Glob|glob)$/i.test(tool.trim());
if (!isReadLike) process.exit(0);

const candidates = [
  input.file_path,
  input.path,
  input.filePath,
  input.pattern,
  input.glob,
]
  .concat(Array.isArray(input.files) ? input.files : [])
  .filter(Boolean)
  .map(String);

function emit(output) {
  process.stdout.write(
    JSON.stringify({
      hookSpecificOutput: Object.assign(
        { hookEventName: "PreToolUse" },
        output
      ),
    })
  );
  process.exit(0);
}

function deny(reason) {
  emit({
    permissionDecision: "deny",
    permissionDecisionReason: reason,
  });
}

function allowCapped(updated) {
  emit({
    permissionDecision: "allow",
    permissionDecisionReason:
      "CloudCode capped Read to " + MAX_LINES + " lines for the local window.",
    updatedInput: updated,
  });
}

function projectRoot() {
  const cwd = String(payload.cwd || process.cwd() || "");
  if (cwd && fs.existsSync(path.join(cwd, "model.json"))) return cwd;
  if (fs.existsSync(path.join(process.cwd(), "model.json"))) return process.cwd();
  return cwd || process.cwd();
}

function sessionId() {
  const id = String(payload.session_id || payload.sessionId || "anon").replace(
    /[^a-zA-Z0-9._-]/g,
    "_"
  );
  return id || "anon";
}

function statePath() {
  const dir = path.join(projectRoot(), "runtime", "read-hygiene");
  fs.mkdirSync(dir, { recursive: true });
  return path.join(dir, sessionId() + ".json");
}

function loadState() {
  try {
    return JSON.parse(fs.readFileSync(statePath(), "utf8"));
  } catch {
    return { seen: [], turnReads: 0, compacted: false };
  }
}

function saveState(state) {
  fs.writeFileSync(statePath(), JSON.stringify(state));
}

function normPath(filePath) {
  let abs = String(filePath || "");
  try {
    if (!path.isAbsolute(abs) && payload.cwd) {
      abs = path.resolve(String(payload.cwd), abs);
    } else if (!path.isAbsolute(abs)) {
      abs = path.resolve(process.cwd(), abs);
    }
  } catch {
    abs = String(filePath || "");
  }
  return abs.replace(/\\/g, "/").toLowerCase();
}

if (
  candidates.some(
    (p) =>
      /rules[\\/]+ecc[\\/]+common[\\/]/i.test(p) ||
      /rules-archive[\\/]+ecc-common/i.test(p) ||
      /claude-home[\\/]+rules[\\/]+ecc[\\/]/i.test(p)
  )
) {
  deny(
    [
      "Blocked: ECC common rule packs blow the local window.",
      "Use CLAUDE.md, AGENTS.md, docs/, bin\\ledger.cmd, cloudcode-survey.",
    ].join("\n")
  );
}

if (
  candidates.some(
    (p) =>
      /graphify-out[\\/]+(graph\.json|GRAPH_REPORT\.md|graph\.html)$/i.test(p) ||
      /\.min\.(js|css)$/i.test(p)
  )
) {
  deny(
    [
      "Blocked: do not Read graphify-out dumps or minified bundles into chat.",
      "Use: bin\\graphify.cmd query|path|explain --budget 800",
    ].join("\n")
  );
}

if (/Glob|glob/i.test(tool)) {
  const pattern = String(input.pattern || input.glob || input.path || "");
  if (pattern.includes("**")) {
    deny(
      [
        "Blocked: recursive Glob " + pattern + " dumps the tree into the local window.",
        "Glob one directory, for example Unity/Assets/Modularis/Runtime/*.cs.",
      ].join("\n")
    );
  }
  process.exit(0);
}

const filePath = String(
  input.file_path || input.path || input.filePath || ""
).trim();
if (!filePath) process.exit(0);

const limitRaw = input.limit ?? input.n ?? input.max_lines ?? input.maxLines;
const offsetRaw = input.offset ?? input.start_line ?? input.startLine;
const limit =
  limitRaw === undefined || limitRaw === null || limitRaw === ""
    ? null
    : Number(limitRaw);
const offset =
  offsetRaw === undefined || offsetRaw === null || offsetRaw === ""
    ? null
    : Number(offsetRaw);

let abs = filePath;
try {
  if (!path.isAbsolute(abs) && payload.cwd) {
    abs = path.resolve(String(payload.cwd), filePath);
  } else if (!path.isAbsolute(abs)) {
    abs = path.resolve(process.cwd(), filePath);
  }
} catch {
  abs = filePath;
}

let size = null;
try {
  if (fs.existsSync(abs) && fs.statSync(abs).isFile()) {
    size = fs.statSync(abs).size;
  }
} catch {
  size = null;
}

const isMainRs =
  /ecc[\\/]+ecc2[\\/]+src[\\/]+main\.rs$/i.test(filePath.replace(/\//g, "\\")) ||
  /ecc[\\/]+ecc2[\\/]+src[\\/]+main\.rs$/i.test(filePath);

const needsChunk =
  limit === null ||
  !Number.isFinite(limit) ||
  limit <= 0 ||
  limit > MAX_LINES;

if (isMainRs && needsChunk) {
  deny(
    [
      "Blocked: ecc/ecc2/src/main.rs is ~450KB — whole-file Read causes Autocompact thrashing.",
      "For CloudCode GPU/driver work use: workspace/model-profile.ps1, serve-model.ps1, docs/model.md — not ecc2.",
      "If you must inspect ecc2: Read with offset+limit<=" + MAX_LINES + ", or graphify query/explain a symbol.",
    ].join("\n")
  );
}

if (size !== null && size >= HARD_BYTES && needsChunk && (offset === null || !Number.isFinite(offset))) {
  deny(
    [
      "Blocked: file is " + (size / 1024).toFixed(0) + "KB — whole Read refills context (Autocompact thrashing).",
      "Retry: Read path with offset and limit<=" + MAX_LINES + " (one chunk).",
      "Or use bin\\graphify.cmd query/explain for symbols instead of dumping the file.",
    ].join("\n")
  );
}

const effectiveLimit = needsChunk ? MAX_LINES : limit;
const effectiveOffset =
  offset === null || !Number.isFinite(offset) ? 1 : offset;
const key = normPath(filePath) + "|" + effectiveOffset + "|" + effectiveLimit;
const state = loadState();
const seen = Array.isArray(state.seen) ? state.seen : [];

if (seen.includes(key)) {
  deny(
    [
      "Blocked: this Read chunk was already returned in this session (" +
        filePath +
        " offset " +
        effectiveOffset +
        " limit " +
        effectiveLimit +
        ").",
      state.compacted
        ? "After autocompact, continue from the summary. Do not re-read the same chunk."
        : "Use the previous result, or Read the next offset.",
      "Next chunk: offset " + (effectiveOffset + effectiveLimit) + " limit " + MAX_LINES + ".",
    ].join("\n")
  );
}

const turnReads = Number(state.turnReads) || 0;
if (turnReads >= MAX_READS_PER_TURN) {
  deny(
    [
      "Blocked: already " + MAX_READS_PER_TURN + " Reads this turn. Extra Reads refill the 32k window and force autocompact.",
      "Continue next turn, or use graphify query/explain instead of opening another file.",
    ].join("\n")
  );
}

state.seen = seen.concat([key]).slice(-80);
state.turnReads = turnReads + 1;
saveState(state);

if (needsChunk) {
  const updated = Object.assign({}, input, { limit: MAX_LINES });
  if (offset === null || !Number.isFinite(offset)) {
    updated.offset = 1;
  }
  allowCapped(updated);
}

process.exit(0);
