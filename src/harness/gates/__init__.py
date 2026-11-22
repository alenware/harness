"""Deterministic verification gates and execution pipeline."""

from __future__ import annotations

from harness.gates.hidden_tests import HiddenTestsGate
from harness.gates.pipeline import REGISTRY, build_gates, run_gates
from harness.gates.protected import ProtectedGate
from harness.gates.typecheck import TypecheckGate

__all__ = [
    "REGISTRY",
    "HiddenTestsGate",
    "ProtectedGate",
    "TypecheckGate",
    "build_gates",
    "run_gates",
]
