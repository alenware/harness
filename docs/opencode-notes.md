# opencode v2: what is known and what is not

Collected on 2026-11-22 from the official documentation and from `opencode run --help`
on a local install (v2.0.5). The latest release then was v2.3.2 (2026-11-18).
Phase 6 must re-check anything it depends on, and must settle the open items
below before writing the backend.

Sources: <https://opencode.ai/docs> (v2), <https://opencode.ai/v1/docs> (v1),
<https://github.com/anomalyco/opencode>.

## Checked against the documentation

**Command line.** `opencode run [message]` with `--standalone`, `--auto`,
`--format default|json`, `--model provider/model#variant`, `--agent`,
`--session <id>`, `--continue`, `--fork`, `--file`, `--title`, `--thinking`.
Other subcommands: `session list|delete|export|import`, `mcp`, `plugin`, `serve`,
`api`, `acp`.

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

**Plugins.** In `.opencode/plugins/` or `~/.config/opencode/plugins/`. v2 form:

```ts
import { Plugin } from "@opencode/plugin"

export default Plugin.define({
  id: "gates",
  async setup(ctx) {
    ctx.permission.hook("evaluate", (e) => {
      // e.effect = "deny"; e.message = "..."
    })
  },
})
```

Hooks: `ctx.tool.hook("execute.before" | "execute.after")`,
`ctx.permission.hook("evaluate")`, `ctx.shell.hook("create.before")`,
`ctx.session.hook(...)`. Events: `ctx.event.subscribe({ types, signal })`, for
example `session.idle`. Plugins written for the v1 package `@opencode-ai/plugin`
do not run in v2. Custom tools are added inside a plugin with
`ctx.tool.transform(editor => editor.add({ name, input, execute }))`; there is
no `.opencode/tool/` directory in v2.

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

## Inferred, not shown in the documentation

- Protecting files with `{"action": "edit", "resource": "tests/*", "effect": "deny"}`.
  The rule shape is documented; this use of it is not shown as an example.
  A `shell` command can still change the file, which is why the `protected`
  gate exists.

## Not verified: phase 6 must find out and write the answer here

1. The event schema of `--format json`: event names, where the session id is,
   where token counts and cost are, how the end of a turn is marked.
2. Exit codes of `opencode run` other than 143 (model error, step limit, denied permission).
3. The file format of `opencode session export`.
4. Whether a `tool.hook("execute.before")` handler can refuse a call by throwing.
5. Whether changing `e.result` in `execute.after` changes what the model sees.
6. The runtime that loads plugins in v2 (Bun or Node) and whether a plugin needs a build step.
7. Whether `--auto` answers `ask` rules with allow, and whether it can override a `deny` (documentation says a `deny` is final).
8. Whether v2.0.5 (local) and the latest release differ in any flag used here.
