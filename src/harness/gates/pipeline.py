"""Gate registry and sequential gate execution pipeline."""

from __future__ import annotations

import dataclasses
import time
import traceback
from collections.abc import Sequence

from harness.contracts import Gate, GateContext, GateResult, Status, Task, Verdict
from harness.gates.fuzz import FuzzGate
from harness.gates.hidden_tests import HiddenTestsGate
from harness.gates.properties import PropertiesGate
from harness.gates.protected import ProtectedGate
from harness.gates.typecheck import TypecheckGate

REGISTRY: dict[str, type[Gate]] = {
    "protected": ProtectedGate,
    "tests": HiddenTestsGate,
    "types": TypecheckGate,
    "properties": PropertiesGate,
    "fuzz": FuzzGate,
}


def build_gates(task: Task) -> list[Gate]:
    """Instantiate gates in ``task.gate_order`` from ``REGISTRY``."""
    gates: list[Gate] = []
    for name in task.gate_order:
        gate_cls = REGISTRY.get(name)
        if gate_cls is None:
            raise KeyError(f"Gate {name!r} is not registered")
        gates.append(gate_cls())
    return gates


def run_gates(ctx: GateContext, gates: Sequence[Gate]) -> Verdict:
    """Run ``gates`` in order, stopping at the first non-PASS result."""
    results: list[GateResult] = []
    for gate in gates:
        start = time.monotonic()
        try:
            res = gate.run(ctx)
            elapsed = time.monotonic() - start
            res = dataclasses.replace(res, duration_s=elapsed)
        except Exception as exc:
            elapsed = time.monotonic() - start
            res = GateResult(
                gate=gate.name,
                status=Status.ERROR,
                summary=f"{type(exc).__name__}: {exc}",
                duration_s=elapsed,
                detail=traceback.format_exc(),
            )
        results.append(res)
        if not res.passed:
            break
    return Verdict(results=tuple(results))
