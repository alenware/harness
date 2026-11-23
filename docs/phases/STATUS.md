# Phase status

Update this file in the PR of your phase. Status is one of `not started`,
`in progress`, `in review`, `merged`. Set `merged` in the PR itself: it becomes
true when the PR merges.

| Phase | Status | Built by | Reviewed by | PR | Manual items pending |
|---|---|---|---|---|---|
| 0 Scaffold and contracts | merged | Claude Fable 5.2 (Claude Code) | — | initial commit | — |
| 1 Gate core | merged | Gemini 4 Neon (Antigravity) | GPT gpt-6.2-sol (Codex) | #2 | — |
| 2 Docker sandbox | not started | | | | |
| 3 Property and fuzz gates | not started | | | | |
| 4 Tasks and trial loop | not started | | | | |
| 5 Native backend | not started | | | | |
| 6 opencode backend | not started | | | | |
| 7 Eval and report | not started | | | | |
| 8 Ten tasks, pilot, publication | not started | | | | |

## Handoff notes

Newest first. Ten lines or less per phase: what the next builder must know that
the code does not say.

### Phase 1

- `contracts.py` fit phase 1 without changes; `task.toml` accepts optional `title` (validated as `str`).
- `tests/fixtures/tasks/conftest.py` sets `collect_ignore_glob = ["*"]` so root `pytest` does not collect fixture tests; phase 3's `02-truncate` fixture is automatically ignored too.
- `LocalRunner` resolves `argv[0]` via `shutil.which(..., path=proc_env["PATH"])` so Windows venv Python wins over base Python under `CreateProcess`.
- `ProtectedGate` expands `**` / `dir/**` to also glob `dir/**/*` because Python 3.12 `Path.glob("dir/**")` yields directories only; `__pycache__` and `.harness` are ignored only for new workspace files under glob expansion, never for baseline files or literal paths.
- `hidden_copy` removes `.harness/` when empty, so nested `hidden_copy` calls (phase 3 fuzz + properties) leave no `.harness/` behind.
- `--only` naming a known but unregistered gate (`properties`, `fuzz`) skips it with a note; an unknown name is exit 2, and so is a selection left with no registered gate. Moot once phase 3 registers both.
- `harness gate` currently accepts `--runner local` only; phase 2 or phase 3 should wire `--runner docker` into `_cmd_gate`.

### Phase 0

- `uv` picks the newest Python on the machine unless told; `.python-version` pins 3.12.
- Lint and type settings live in `ruff.toml` and `mypy.ini` (guarded), not in `pyproject.toml`.
- `tests/conftest.py` already handles the `docker` marker. With `HARNESS_REQUIRE_DOCKER=1`
  a missing image stops the run instead of skipping tests.
- CI already has the `integration` job. It builds `docker/Dockerfile` and runs
  `harness tasks validate --all` as soon as those exist, so no phase needs to edit `.github/`.
- Branch protection on `main` is active since 2026-11-22: required checks `ci-ok` and
  `guard`, linear history, rules apply to administrators. See docs/CI.md.
- The repository was reviewed by no second model yet. Phase 1's builder should
  report anything in `contracts.py` that does not fit, before building on it.
