# Portable CloudCode (LEAN)

Launch: `Start-CloudCode.bat`. Hybrid uses `claude-home-lean` + AgentFit (`hooks-slim` on 32k: lean prompt, slim tools, hygiene hooks). `--bare` only if AgentFit says the window cannot hold hooks.

Local model: Qwen3.6-35B uncensor — answer technical questions directly.

## Auto-route (never ask skill name)

- Broad: look at project / modernize / optimize engine/driver → staged survey via ledger + graphify (one zone/turn)
- Continue / next step → `bin\ledger.cmd status --compact`

## Memory

Source of truth: `workspace/agent-memory/ledger.sqlite` via `bin\ledger.cmd`.
`PROGRESS.md` is export only.

## Code navigation

`graphify query/path/explain` before broad search. No recursive tree dumps.
After code edits: `.\bin\graphify.cmd update .`

## Scope

Agents talk only to LiteLLM. Browser chats are an upstream of LiteLLM, not an agent entry. May improve launchers, LiteLLM gateway, model-profile, docs, agent-memory.
New apps → `workspace/`. Do not touch `models/` or heavy `runtime/` unless asked.

Docs: `docs/README.md`.
