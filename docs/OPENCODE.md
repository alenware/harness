# opencode Backend

The `opencode` backend drives [opencode v2](https://opencode.ai/docs) non-interactively
under the same trial loop (`harness.trial.run_trial`) and Docker verification gates as
the native backend.

## How the backend works

1. **Template rendering (`start`).** Before the first turn, `OpencodeBackend.start`
   renders the workspace template from `opencode/` into the trial workspace:
   - `opencode.jsonc` (rendered from `opencode/opencode.template.jsonc`): v2
     `permissions` list with general `allow` rules for `read`, `edit`, and `shell`
     followed by `deny` rules (last match wins) for:
     - `external_directory: *` (blocks built-in file tools outside the workspace),
     - `read` and `edit` on `.harness/**`,
     - `edit` on `opencode.jsonc` and `.opencode/**` (the template itself),
     - `edit` on every glob in `task.protected`.
     - `mcp.servers.gates` is included with `"disabled": true` during trials.
   - `.opencode/agents/builder.md`: primary v2 agent configured with `steps` from the
     remaining `Budget` and the same workspace rules as the native backend.
   - `.opencode/plugins/protect.ts`: second-layer Bun plugin using
     `ctx.tool.hook("execute.before", ...)` to block workspace escapes, `.harness/`
     access, and edits to protected globs.
   - **Collision guard:** if the workspace already contains `AGENTS.md`,
     `opencode.jsonc`, or `.opencode`, `start` stops immediately with
     `StopReason.ERROR` and a clear message rather than overwriting task files.
2. **Execution (`start` and `resume`).**
   - `start` runs:
     ```text
     opencode run --standalone --auto --format json --agent builder [--model <model>] <instruction>
     ```
     with `cwd=workspace`. `model` comes from `--option model=...` or
     `HARNESS_OPENCODE_MODEL`.
   - `resume` re-renders the workspace template files with the remaining step budget
     and runs the same command with `--session <id>` and `Verdict.feedback()` as the
     message. After every turn, the backend hashes the rendered template files and
     records any modification or deletion in `warnings.jsonl` (`type: "template_tampered"`)
     without setting `Turn.error` or changing `stop_reason`.
3. **Streaming, timeouts, and process-tree cleanup.**
   - `stdout` is streamed line-by-line into `trajectory.jsonl` inside the backend output
     directory as events arrive.
   - The process runs with a wall-clock timeout from the remaining `Budget`. On
     timeout, the entire process tree is killed (`taskkill /T /F /PID` with `proc.kill()`
     fallback on Windows; `SIGTERM` followed by unconditional `SIGKILL` on the process
     group on POSIX) and the turn ends with `StopReason.TIME_LIMIT`.
4. **Event parsing and stop reasons (`harness.opencode_events`).**
   - Normal completion -> `StopReason.DONE`.
   - Step limit (`CRITICAL - MAXIMUM STEPS REACHED` banner or step-limit finish reason)
     -> `StopReason.STEP_LIMIT`.
   - Non-zero exit code, or exit `0` with no turn events -> `StopReason.ERROR` with the
     trailing `stderr` lines (and any JSON `error` event message) in `Turn.error`.
   - Unknown event types and malformed JSON lines are preserved without crashing the
     parser. Stream-only `Usage` sets `known=False` if the last `step_start` has no
     matching `step_finish` with tokens and cost.
5. **Session export and usage totals.** After a clean exit with a session id, the
   backend runs `opencode session export --standalone <id>` capped at the remaining turn
   budget (skipping with a warning if no time remains) and saves the JSON to
   `session-export.json` next to `trajectory.jsonl`. When the export contains
   `info.tokens` and `info.cost`, `Usage` tokens and cost come from the export
   (`known=True`, using per-session deltas on `resume`) while `steps` come from the
   stream. Export failures or missing fields record a warning in `warnings.jsonl` and
   fall back to stream sums without turning a completed turn into an error.

### Running a trial

```bash
HARNESS_OPENCODE_MODEL=openrouter/deepseek/deepseek-v4.1-flash-1017 \
  uv run harness run tasks/01-truncate-utf8 --backend opencode --runner docker
```

Optional `--option` flags supported by `--backend opencode`:
- `executable=<path>`: path or name of the `opencode` binary (overrides
  `HARNESS_OPENCODE_EXECUTABLE`; default: `opencode`).
- `model=<provider/model>`: overrides `HARNESS_OPENCODE_MODEL`.
- `agent=<name>`: agent name (default: `builder`).
- `template_dir=<path>`: override the `opencode/` template directory.
- `export_timeout_s=<seconds>`: timeout for `opencode session export` (default: `30`).

### Windows

npm installs `opencode` on Windows as `opencode.cmd` and `opencode.ps1` shims in
`%APPDATA%\npm`, while `CreateProcess` only resolves `.exe` binaries for a bare
command name. Before launching on Windows:

- If the configured executable is a bare name (no path separator), the backend calls
  `shutil.which`:
  - If it resolves to an `.exe`, that binary is launched directly.
  - If it resolves to a `.cmd`, `.bat`, or `.ps1` shim, the backend looks for the
    sibling native binary at `<shim dir>/node_modules/@opencode/cli/bin/<name>.exe`
    and launches that instead.
- `.cmd`, `.bat`, and `.ps1` shims are **never** launched directly because `cmd.exe`
  re-parses arguments containing newlines, quotes, and `%` characters. If no native
  `.exe` is found next to the shim, the turn fails cleanly with an error naming the
  shim and instructing you to pass `--option executable=<path to opencode.exe>` or
  set `HARNESS_OPENCODE_EXECUTABLE`.
- You can set `HARNESS_OPENCODE_EXECUTABLE` in the environment to point at
  `opencode.exe` permanently; `--option executable=...` takes precedence over it.
- On POSIX, executable lookup is left unchanged.

## Using the template interactively by hand

You can render the template into any project workspace to work interactively with
opencode while protecting test files and running visible gates via MCP:

```python
from pathlib import Path
from harness.backends.opencode import render_opencode_template

render_opencode_template(
    Path("path/to/workspace"),
    protected=("tests/**", "pyproject.toml"),
    max_steps=40,
)
```

To enable the interactive visible-gates MCP server (`harness.mcp_server`) in that
workspace:

1. In the rendered `opencode.jsonc`, change `mcp.servers.gates.disabled` from `true`
   to `false`.
2. Optionally set `HARNESS_TASK` in `mcp.servers.gates.environment` (or your shell
   environment) to the task's `task.toml` so `run_gates` also runs the `protected`
   gate.
3. Start `opencode` in that workspace. The `run_gates` tool runs only visible checks
   (`protected` when `HARNESS_TASK` is set, `mypy --strict`, and visible `tests/`). It
   never reads `hidden/`.

## Limits and caveats

- **No host sandbox for opencode's `shell` tool.** `opencode` runs on the host and
  inherits the user's environment so it can access its own login/provider config. The
  harness does **not** sandbox `opencode`'s `shell` tool (verification gates still run
  in Docker).
- **Incomplete workspace confinement (do not compare with `native` yet).** The Phase 6
  spike confirmed that `{"action": "external_directory", "resource": "*", "effect": "deny"}`
  blocks opencode's built-in file tools (such as `read`) from reading outside the
  workspace, **but no opencode v2 permission rule stops the `shell` tool from reading
  files outside the workspace**, including `tasks/<id>/hidden/` on the same disk.
  Because `native` confines its `bash` tool inside a container with only the workspace
  mounted, **opencode evaluation results must not be compared with native results until
  opencode's shell execution is confined to the workspace** (for example, by running
  opencode inside a container — out of scope for Phase 6).
- **v2.0.5 plugin import behavior.** In `opencode v2.0.5`, local `.opencode/plugins/*.ts`
  files are loaded directly by Bun with no build step, but importing `@opencode/plugin`
  causes the plugin to be silently skipped in bare workspaces without `node_modules`.
  `opencode/.opencode/plugins/protect.ts` therefore exports a plain object matching the
  v2 plugin interface (`{ id, setup }`).
- **v2.0.5 final-step usage omission.** In `opencode v2.0.5`, the final text-only step
  emits `step_start` and `text` without a `step_finish` event, so stream-only `Usage`
  marks unmatched steps as `known=False`. The backend uses `session-export.json`
  (`info.tokens` and `info.cost`) as the authoritative source of totals (`known=True`)
  and falls back to stream sums only when export fails or lacks those fields.
- **Protected template files.** `opencode.jsonc` and `.opencode/**` are protected from
  opencode edits by both `opencode.jsonc` deny rules and `protect.ts`, and sit outside
  `task.source_paths` so the `types` gate does not check them. Because `trial.py` passes
  the original `Task` to `ProtectedGate`, the backend re-renders the template files
  before every turn and verifies their hashes after every turn, recording any tampering
  in `warnings.jsonl` (`type: "template_tampered"`) without setting `Turn.error` or
  changing `stop_reason`.

## Versions tested

- **opencode:** `v2.0.5` on Windows (Bun `1.4.2` plugin runtime), tested on 2026-11-25
  with `openrouter/deepseek/deepseek-v4.1-flash-1017`.
- **Latest published on npm at test time:** `@opencode/cli` `2.4.1` (not executed
  locally; see [opencode-notes.md](opencode-notes.md)).
- **MCP SDK:** Python `mcp==2.3.0`.
