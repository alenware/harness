# Phase status

Update this file in the PR of your phase. Status is one of `not started`,
`in progress`, `in review`, `merged`. Set `merged` in the PR itself: it becomes
true when the PR merges.

| Phase | Status | Built by | Reviewed by | PR | Manual items pending |
|---|---|---|---|---|---|
| 0 Scaffold and contracts | merged | Claude Fable 5.2 (Claude Code) | — | initial commit | — |
| 1 Gate core | not started | | | | |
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
