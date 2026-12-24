#!/usr/bin/env node
// Read live context window from LiteLLM protocol (GET /v1/models → max_input_tokens)
// and keep Claude/Cline declared configs aligned.
"use strict";

const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");

const PREFERRED = ["gigachat-4-708b", "gigachat-2-max", "local-qwen"];

function findRoot(cwd) {
  const start = cwd || process.cwd();
  if (fs.existsSync(path.join(start, "model.json"))) return start;
  if (fs.existsSync(path.join(process.cwd(), "model.json"))) return process.cwd();
  return start;
}

function readJson(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    return fallback;
  }
}

function writeJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(value, null, 2));
}

function routeInfo(root) {
  const route = readJson(path.join(root, "route.json"), {});
  return {
    gatewayHost: String(route.gatewayHost || "127.0.0.1"),
    remoteRoot: String(route.remoteRoot || ""),
  };
}

function authToken(root) {
  const route = routeInfo(root);
  const localKeys = readJson(path.join(root, "runtime", "litellm-agent-keys.json"), {});
  if (localKeys.claude) return String(localKeys.claude);
  if (localKeys.cline) return String(localKeys.cline);
  if (route.remoteRoot) {
    const remoteKeys = readJson(path.join(route.remoteRoot, "runtime", "litellm-agent-keys.json"), {});
    if (remoteKeys.claude) return String(remoteKeys.claude);
    if (remoteKeys.cline) return String(remoteKeys.cline);
  }
  const model = readJson(path.join(root, "model.json"), {});
  if (model.apiKey) return String(model.apiKey);
  return "";
}

function gatewayBase(root) {
  const model = readJson(path.join(root, "model.json"), {});
  const port = Number(model.port) || 8080;
  const host = routeInfo(root).gatewayHost || "127.0.0.1";
  return `http://${host}:${port}`;
}

function agentAlias(root) {
  const model = readJson(path.join(root, "model.json"), {});
  return String(model.alias || "qwen3.6-35b-a3b-uncensored");
}

function declaredFor(fit, routeId) {
  const id = String(routeId || "").toLowerCase();
  if (id.includes("gigachat-4") || (fit || 0) >= 200000) return 131072;
  if (id.includes("gigachat-2") || (fit || 0) >= 100000) {
    return Math.min(Number(fit) || 128000, 131072);
  }
  const server = Number(fit) > 0 ? Number(fit) : 32768;
  // Claude Code compact math: declared - 4096 - 13000, keep headroom under server.
  return Math.max(4096, server + 13000 - 2048);
}

function pickModelRow(rows, alias) {
  const list = Array.isArray(rows) ? rows : [];
  const byId = new Map(
    list
      .filter((m) => m && m.id)
      .map((m) => [String(m.id), m])
  );
  if (alias && byId.has(alias)) return byId.get(alias);
  for (const name of PREFERRED) {
    if (byId.has(name)) return byId.get(name);
  }
  return list.find((m) => Number(m.max_input_tokens) > 0) || list[0] || null;
}

async function fetchModels(root) {
  const token = authToken(root);
  if (!token) return null;
  const base = gatewayBase(root);
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), 4000);
  try {
    const res = await fetch(`${base}/v1/models`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: ctrl.signal,
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  } finally {
    clearTimeout(t);
  }
}

function applyConfigs(root, live) {
  const windowPath = path.join(root, "runtime", "agent-window.json");
  const appliedPath = path.join(root, "runtime", "agent-window-applied.json");
  const prev = readJson(appliedPath, {});
  writeJson(windowPath, live);

  const leanPath = path.join(root, "claude-home-lean", "settings.json");
  if (fs.existsSync(leanPath)) {
    const settings = readJson(leanPath, {});
    settings.env = settings.env || {};
    settings.env.CLAUDE_CODE_MAX_CONTEXT_TOKENS = String(live.agentContext);
    writeJson(leanPath, settings);
  }

  const clinePath = path.join(root, "workspace", "cline-openai.json");
  if (fs.existsSync(clinePath)) {
    const cline = readJson(clinePath, {});
    cline.openAiModelInfo = cline.openAiModelInfo || {};
    cline.openAiModelInfo.contextWindow = live.agentContext;
    writeJson(clinePath, cline);
  }

  const planPath = path.join(root, "runtime", "model-profile.json");
  if (fs.existsSync(planPath)) {
    const plan = readJson(planPath, {});
    plan.ClaudeContext = live.agentContext;
    plan.ClaudeDeclaredContext = live.agentContext;
    writeJson(planPath, plan);
  }

  const cloudRoute = path.join(root, "runtime", "cloud-route.json");
  if (String(live.routeTarget || "").includes("gigachat-4")) {
    writeJson(cloudRoute, {
      routeTarget: live.routeTarget,
      agentContext: live.agentContext,
      cloudMaxInput: live.fitWindow,
    });
  } else if (fs.existsSync(cloudRoute)) {
    try {
      fs.unlinkSync(cloudRoute);
    } catch {
      /* ignore */
    }
  }

  writeJson(appliedPath, live);
  return {
    changed:
      Number(prev.agentContext || 0) > 0 &&
      Number(prev.agentContext) !== Number(live.agentContext),
    prevContext: Number(prev.agentContext || 0),
  };
}

function scheduleRecycle(root) {
  const stamp = path.join(root, "runtime", "agent-window-recycle.stamp");
  try {
    if (fs.existsSync(stamp)) {
      const age = Date.now() - fs.statSync(stamp).mtimeMs;
      if (age < 20000) return false;
    }
    fs.writeFileSync(stamp, String(Date.now()));
  } catch {
    /* ignore */
  }
  const script = path.join(root, "workspace", "Sync-AgentWindow.ps1");
  if (!fs.existsSync(script)) return false;
  try {
    spawn(
      "powershell.exe",
      ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-RecycleIfChanged"],
      { cwd: root, detached: true, stdio: "ignore", windowsHide: true }
    ).unref();
    return true;
  } catch {
    return false;
  }
}

async function syncFromProtocol(opts) {
  const options = opts || {};
  const root = findRoot(options.cwd);
  const alias = agentAlias(root);
  const payload = await fetchModels(root);
  if (!payload) {
    const disk = readJson(path.join(root, "runtime", "agent-window.json"), null);
    return disk
      ? { ok: false, source: "disk-fallback", ...disk, root }
      : { ok: false, source: "unavailable", root };
  }
  const row = pickModelRow(payload.data || [], alias);
  if (!row) return { ok: false, source: "empty-models", root };
  const fit = Number(row.max_input_tokens) || 32768;
  const routeTarget = String(row.id || alias);
  const agentContext = declaredFor(fit, routeTarget);
  const live = {
    routeTarget,
    agentContext,
    fitWindow: fit,
    serverContext: fit,
    source: "v1/models",
    alias,
    updatedAt: new Date().toISOString(),
  };
  const applied = applyConfigs(root, live);
  const envTok = String(process.env.CLAUDE_CODE_MAX_CONTEXT_TOKENS || "");
  const envMismatch = Boolean(envTok) && envTok !== String(agentContext);
  let recycled = false;
  if (options.recycle && (applied.changed || envMismatch)) {
    recycled = scheduleRecycle(root);
  }
  return {
    ok: true,
    root,
    ...live,
    changed: applied.changed,
    envMismatch,
    envTok,
    recycled,
  };
}

function formatHint(live) {
  if (!live || !live.fitWindow) return "";
  let note = `LIVE_WINDOW: protocol /v1/models max_input_tokens=${live.fitWindow} declared=${live.agentContext} route=${live.routeTarget} source=${live.source || "v1/models"}.`;
  if (live.envMismatch) {
    note += ` Process env still ${live.envTok}; recycling agent to apply.`;
  }
  return note;
}

module.exports = {
  syncFromProtocol,
  formatHint,
  findRoot,
  declaredFor,
};

if (require.main === module) {
  syncFromProtocol({ recycle: process.argv.includes("--recycle") })
    .then((r) => {
      process.stdout.write(JSON.stringify(r, null, 2) + "\n");
      process.exit(r.ok ? 0 : 1);
    })
    .catch((err) => {
      process.stderr.write(String(err && err.stack ? err.stack : err) + "\n");
      process.exit(1);
    });
}
