"""Two-round snapshot demo on tasks/02-rle-codec, and a tamper check.

    uv run python poc/dev3pack/snapshot/run_demo.py            # run the trial (Docker)
    uv run python poc/dev3pack/snapshot/run_demo.py --tamper   # tamper check on that output

Same trial as ``harness run tasks/02-rle-codec --backend scripted
--option steps=planted,oracle --runner docker``, with the backend and runner
factory wrapped so every gate round's workspace is snapshotted and bound to
its verdict.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from candidate_snapshot import SnapshotRecorder, runner_image, tree_digest, write_bindings

from harness.backends import load_backend
from harness.runners.docker import DockerRunner
from harness.tasks import load_task
from harness.trial import run_trial

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
TASK_DIR = REPO / "tasks" / "02-rle-codec"
OUT_ROOT = HERE.parent / "out"
DEMO_DIR = OUT_ROOT / "demo"
TAMPER_DIR = OUT_ROOT / "tamper"
TAMPER_FILE = "src/rle_codec/codec.py"
TAMPER_OLD = "if byte == current and count < 255:"
TAMPER_NEW = "if byte == current and count < 254:"


def _reset(path: Path) -> None:
    if path.parent != OUT_ROOT:
        raise ValueError(f"refusing to remove {path}: not directly under {OUT_ROOT}")
    if path.exists():
        shutil.rmtree(path)


def run_demo() -> int:
    task = load_task(TASK_DIR)
    backend = load_backend("scripted", steps="planted,oracle")
    _reset(DEMO_DIR)
    recorder = SnapshotRecorder(DEMO_DIR)
    record = run_trial(
        task,
        recorder.wrap_backend(backend),
        recorder.wrap_runner_factory(DockerRunner),
        DEMO_DIR,
    )
    bindings = write_bindings(recorder, task, runner_image())

    print(f"outcome: {record.outcome.value}")
    print(f"rounds:  {record.rounds}")
    if recorder.base is not None:
        print(f"base:    {recorder.base.digest}")
    for binding in bindings:
        gates = binding["gates"]
        items = gates if isinstance(gates, list) else []
        statuses = " ".join(f"{g['gate']}={g['status']}" for g in items)
        print(f"round {binding['round']}: {binding['candidate_digest']}  {statuses}")
    print(f"hidden:  {bindings[0]['hidden_tests_digest'] if bindings else '-'}")
    print(f"out:     {DEMO_DIR}")
    return 0 if record.outcome.value == "resolved" else 1


def run_tamper() -> int:
    binding_path = DEMO_DIR / "bindings" / "round-2.json"
    tree = DEMO_DIR / "snapshots" / "round-2" / "tree"
    if not binding_path.is_file() or not tree.is_dir():
        print("error: run the demo first (no round-2 binding)", file=sys.stderr)
        return 2
    approved = str(json.loads(binding_path.read_text(encoding="utf-8"))["candidate_digest"])
    stored = tree_digest(tree)

    _reset(TAMPER_DIR)
    tampered_tree = TAMPER_DIR / "tree"
    shutil.copytree(tree, tampered_tree)
    target = tampered_tree / TAMPER_FILE
    text = target.read_bytes()
    if text.count(TAMPER_OLD.encode()) != 1:
        print(f"error: expected one line {TAMPER_OLD!r} in {TAMPER_FILE}", file=sys.stderr)
        return 2
    target.write_bytes(text.replace(TAMPER_OLD.encode(), TAMPER_NEW.encode()))
    tampered = tree_digest(tampered_tree)

    print(f"approved (binding round 2): {approved}")
    print(f"stored round-2 tree:        {stored}  {'match' if stored == approved else 'MISMATCH'}")
    print(f"tampered tree:              {tampered}")
    print(f"changed line in {TAMPER_FILE}: {TAMPER_OLD!r} -> {TAMPER_NEW!r}")
    if stored != approved or tampered == approved:
        print("result: FAIL", file=sys.stderr)
        return 1
    print("result: tampered digest differs from the approved one")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--tamper", action="store_true", help="tamper check on the demo output")
    args = parser.parse_args()
    return run_tamper() if args.tamper else run_demo()


if __name__ == "__main__":
    raise SystemExit(main())
