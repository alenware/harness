"""Dynamic backend loader.

Each backend lives in ``harness.backends.<name>`` and exposes ``create(**options)``.
"""

from __future__ import annotations

import importlib
import re
from typing import Any

from harness.contracts import Backend

_VALID_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


class BackendError(ValueError):
    """Raised when a backend cannot be loaded or constructed."""


def load_backend(name: str, **options: Any) -> Backend:
    """Import ``harness.backends.<name>`` and call its ``create(**options)``."""
    if not isinstance(name, str) or not _VALID_NAME_RE.match(name):
        raise BackendError(f"Invalid backend name: {name!r}")

    module_name = f"harness.backends.{name}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name:
            raise BackendError(f"Unknown backend: {name!r}") from exc
        raise

    factory = getattr(module, "create", None)
    if not callable(factory):
        raise BackendError(f"Backend module {module_name!r} does not define callable 'create'")

    try:
        backend = factory(**options)
    except BackendError:
        raise
    except (TypeError, ValueError) as exc:
        raise BackendError(f"Failed to create backend {name!r}: {exc}") from exc

    if not isinstance(backend, Backend):
        raise BackendError(
            f"Backend {name!r} factory returned {type(backend).__name__}, expected a Backend"
        )
    return backend
