# opencode v2: what is known and what is not

Collected on 2026-11-22 from the official documentation and from `opencode run --help`
on a local install (v2.0.5), then verified by the Phase 6 spike on 2026-11-25 against
`opencode v2.0.5` on Windows (latest published on npm: `@opencode/cli` 2.4.1; model
used for the spike: `openrouter/deepseek/deepseek-v4.1-flash-1017`).

Sources: <https://opencode.ai/docs> (v2), <https://opencode.ai/v1/docs> (v1),
<https://github.com/anomalyco/opencode>, and scrubbed Phase 6 spike recordings under
`tests/fixtures/opencode/`.

## Checked against the documentation

**Command line.** `opencode run [message]` with `--standalone`, `--auto`,
`--format default|json`, `--model provider/model#variant`, `--agent`,
`--session <id>`, `--continue`, `--fork`, `--file`, `--title`, `--thinking`.
Other subcommands: `session list|delete|export|import`, `mcp`, `plugin`, `serve`,
`api`, `acp`. `opencode session export` accepts `--standalone`, `--server`, and
`--sanitize`.

**Renames from v1 to v2.** A v1 config does not work unchanged.

| v1 | v2 |
|---|---|
| `permission` | `permissions`: ordered list of `{action, resource, effect}`; the last match wins; default `ask` |
| tools `bash`, `task`, `write`/`patch` | actions `shell`, `subagent`, `edit` |
| `agent`, `mode` | `agents` |
| `prompt`, `disable`, `maxSteps` | `system`, `disabled`, `steps` |
| `command`, `plugin`, `provider` | `commands`, `plugins`, `providers` |
| `mcp.<name>`, `enabled` | `mcp.servers.<name>`, `disabled` |

**Permissions.** `effect` is `allow`, `ask` or `deny`. A `deny` rule in the
configuration is final. Per-agent rules go in `agents.<id>.permissions`.

**Agents.** `.opencode/agents/<name>.md`. Frontmatter: `description`, `mode`
(`primary`, `subagent`, `all`), `model`, `permissions`, `steps`, `hidden`,
`color`, `disabled`. The body is the system prompt.

```markdown
---
description: Builds the task and may not edit protected files.
mode: primary
steps: 40
permissions:
  - action: edit
    resource: "tests/*"
    effect: deny
---
You are solving one task in this directory. ...
```

**Instructions.** `AGENTS.md` is loaded from the global config and from each
directory up to the project root. With no `AGENTS.md`, `CLAUDE.md` is used.
Skills are read from `.opencode/skills`, `.claude/skills` and `.agents/skills`.

**MCP.**

```jsonc
{
  "mcp": {
    "timeout": { "startup": 45000, "catalog": 30000, "execution": 600000 },
    "servers": {
      "gates": {
        "type": "local",
        "command": ["python", "-m", "harness.mcp_server"],
        "cwd": ".",
        "environment": { "HARNESS_IMAGE": "{env:HARNESS_IMAGE}" },
        "disabled": false
      }
    }
  }
}
```

The permission action for an MCP tool is `<server>_<tool>`, for example
`gates_run_gates`. Set `codemode: false` to list the tools directly. Raise
`timeout.execution` for anything that fuzzes.

**Plugins.** In `.opencode/plugins/` or `~/.config/opencode/plugins/`.
Hooks: `ctx.tool.hook("execute.before" | "execute.after")`,
`ctx.permission.hook("evaluate")`, `ctx.shell.hook("create.before")`,
`ctx.session.hook(...)`. Events: `ctx.event.subscribe({ types, signal })`, for
example `session.idle`. Plugins written for the v1 package `@opencode-ai/plugin`
do not run in v2. Custom tools are added inside a plugin with
`ctx.tool.transform(editor => editor.add({ name, input, execute }))`; there is
no `.opencode/tool/` directory in v2. See item 6 below for the v2.0.5 import caveat.

**Limits that shape the design.**

- There is no documented way for a plugin to stop a turn from ending. A plugin
  can only send a follow-up with `ctx.session.prompt({ sessionID, text })` after
  `session.idle`. So the gate loop runs outside opencode.
- opencode has no sandbox of its own. Official image: `ghcr.io/anomalyco/opencode:<version>`.
- Since v2.2.6 `opencode run` waits without limit for background jobs. The
  caller must enforce a timeout. SIGTERM exits with 143.
- No official Python SDK. HTTP API of `opencode serve`: `POST /api/session`,
  `POST /api/session/{id}/prompt`, `GET /api/session/{id}/message`,
  `GET /api/session/{id}/diff`.

## Checked by Phase 6 spike (opencode v2.0.5, 2026-11-25)

1. **Event schema of `--format json`.** NDJSON (one JSON object per line). Every
   observed line has top-level `type`, `timestamp` (epoch ms), and `sessionID`
   (`ses_...`). Observed event types:
   - `step_start`: `part.{id, sessionID, messageID, type: "step-start"}`.
   - `tool_use`: `part.{partID, sessionID, messageID, type: "tool", id, tool, state}`
     where `state` has `status` (`"completed"` or `"error"`), `input`, `output` or
     `error`, `title`, `metadata`, and `time.{start, end}`.
   - `step_finish`: `part.{id, sessionID, messageID, type: "step-finish", reason, cost, tokens}`
     where `tokens` has `input`, `output`, `reasoning`, and `cache.{read, write}`,
     and `cost` is USD float.
   - `text`: `part.{id, sessionID, messageID, type: "text", text, time.{start, end}}`.
   - `error`: top-level `error.{type, message}` (no `part`), e.g. `provider.no-route`.
   - **End of turn:** intermediate tool steps emit `step_start -> tool_use... -> step_finish`
     (`reason: "tool-calls"`), while the final text-only step emits `step_start -> text`
     with **no** `step_finish`. Consequently, the `--format json` stream omits token/cost
     usage for that final text step; `session export` includes every message plus
     cumulative totals in `info.tokens` and `info.cost`. Recordings:
     `tests/fixtures/opencode/run.jsonl`, `resume.jsonl`.
2. **Exit codes of `opencode run` other than 143.**
   - Invalid/unavailable model (`--model nonexistent-provider/nonexistent-model`):
     exit `1`, stderr empty, emits `{"type":"error","error":{"type":"provider.no-route",...}}`
     on stdout (`tests/fixtures/opencode/bad_model.jsonl`).
   - Step limit (agent with `steps: 1`): exit `0`, stderr empty, makes no tool calls,
     emits `step_start` followed by a `text` event containing
     `CRITICAL - MAXIMUM STEPS REACHED` (`tests/fixtures/opencode/step_limit.jsonl`).
   - Denied permission: exit `0`, stderr empty, the denied `tool_use` has
     `state.status == "error"` and `state.error == "Permission denied: edit"`,
     and the agent continues (`tests/fixtures/opencode/denied_perm.jsonl`).
3. **File format of `opencode session export`.** `opencode session export --standalone <id>`
   prints a single JSON object with `info` (`id`, `projectID`, `model`, `cost`, `tokens`,
   `outcome`, `time`, `title`, `location.directory`) and `messages` (array of `user`,
   `assistant`, and `idle` entries; assistant entries hold `content`, `finish`,
   `rawFinish`, `cost`, and `tokens`). Passing `--sanitize` keeps the same schema and
   replaces titles, directory paths, text, reasoning, and tool inputs/outputs with
   `[redacted:...]` placeholders. Recording: `tests/fixtures/opencode/session_export.json`.
4. **Refusing a tool call in `tool.hook("execute.before")`.** Confirmed: throwing
   `new Error("...")` in `ctx.tool.hook("execute.before", ...)` prevents the tool
   from executing. The `tool_use` event records `state.status == "error"` with the
   thrown message, and the model receives `{"error":{"type":"unknown","message":"..."},"content":[]}`.
5. **Mutating `e.result` in `tool.hook("execute.after")`.** Confirmed that mutating
   `e.result` affects what the model sees, **but `e.result` is not a plain string**:
   assigning a string replaced the tool output with `"undefined"` for the model and in
   the JSON stream. The exact structured object shape of `e.result` was not probed
   further because Phase 6 does not rewrite tool outputs.
6. **Plugin runtime and build step.** `.opencode/plugins/*.ts` files are loaded directly
   by **Bun 1.4.2** with **no build step**. However, on `opencode v2.0.5`, writing
   `import { Plugin } from "@opencode/plugin"` caused the plugin to silently fail to
   load (the module was not resolvable in a bare workspace). Exporting a plain object
   `export default { id: "...", async setup(ctx) { ... } }` without that import loaded
   cleanly and received `ctx` with `tool`, `permission`, `session`, `shell`, `location`,
   etc.
7. **`--auto` with `ask` and `deny`.** Confirmed: under `--auto`, an `ask` rule on
   `edit` (`asked.txt`) was auto-approved and succeeded, while a `deny` rule on `edit`
   (`protected.txt`) held (`Permission denied: edit`, file stayed `ORIGINAL`). Also
   confirmed by `opencode run --help`: `--auto` auto-approves permissions that are not
   explicitly denied.
8. **Version comparison (v2.0.5 local vs latest v2.4.1).** Local install is `opencode v2.0.5`;
   latest published on npm on 2026-11-25 is `@opencode/cli` `2.4.1`. All flags used by
   the harness (`run`, `--standalone`, `--auto`, `--format json`, `--model`, `--agent`,
   `--session`, and `session export --standalone`) exist in `v2.0.5` and succeeded in the
   spike. Differences in newer `2.x` releases (such as waiting without limit for
   background jobs since v2.2.6, and desktop/automation additions in v2.4.x) were not
   tested directly against a local v2.4.1 binary; the harness always enforces a timeout
   and kills the process tree to stay safe across versions.
9. **Workspace confinement outside the workspace (`external_directory` & `read` vs `shell`).**
   Adding `{"action": "external_directory", "resource": "*", "effect": "deny"}` (and
   explicit `read` deny rules) **blocked** the built-in `read` tool from reading a file
   outside the workspace (`Permission denied: external_directory`; marker did not leak).
   The same configuration **did not block** the `shell` tool: `Get-Content` read and
   printed the outside file verbatim. No opencode v2 permission rule confines arbitrary
   `shell` commands to the workspace when `shell` is allowed on the host.

## Not verified

None — all nine Phase 6 spike items were probed against `opencode v2.0.5` on 2026-11-25.
(Items 5's exact `e.result` object schema and item 8's direct execution on `v2.4.1` are
noted above as not needed / not tested locally.)
