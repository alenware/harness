from __future__ import annotations

import sys

import atheris

with atheris.instrument_imports():
    from truncate_pkg import truncate  # noqa: F401 - imported here so Atheris instruments it
from test_props import test_fits_budget

if __name__ == "__main__":
    atheris.Setup(sys.argv, test_fits_budget.hypothesis.fuzz_one_input)
    atheris.Fuzz()
