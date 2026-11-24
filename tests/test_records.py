"""Tests for lossless JSON serialization of RunRecord and Verdict."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.contracts import GateResult, Outcome, RunRecord, Status, Usage, Verdict
from harness.records import (
    RecordError,
    gate_result_from_dict,
    gate_result_to_dict,
    read_record,
    read_verdict,
    record_from_dict,
    record_to_dict,
    usage_from_dict,
    usage_to_dict,
    verdict_from_dict,
    verdict_to_dict,
    write_record,
    write_verdict,
)


def _sample_record(out_dir: Path) -> RunRecord:
    round1 = Verdict(
        results=(
            GateResult(
                gate="protected",
                status=Status.PASS,
                summary="2 protected file(s) intact",
                duration_s=0.02,
            ),
            GateResult(
                gate="tests",
                status=Status.PASS,
                summary="5 hidden test(s) passed",
                duration_s=0.41,
                detail="5 passed in 0.41s",
            ),
            GateResult(
                gate="properties",
                status=Status.FAIL,
                summary="1 property test(s) failed",
                feedback="AssertionError: encoded length 2 exceeds budget 1",
                counterexample="Falsifying example: test_fits_budget(text='é', max_bytes=1)",
                duration_s=1.23,
                detail="full pytest detail with unicode: café",
            ),
        )
    )
    round2 = Verdict(
        results=(
            GateResult(
                gate="protected",
                status=Status.PASS,
                summary="2 protected file(s) intact",
                duration_s=0.01,
            ),
            GateResult(
                gate="tests",
                status=Status.PASS,
                summary="5 hidden test(s) passed",
                duration_s=0.35,
            ),
            GateResult(
                gate="properties",
                status=Status.PASS,
                summary="3 property test(s) passed",
                duration_s=0.88,
            ),
        )
    )
    return RunRecord(
        task_id="01-truncate-utf8",
        backend="scripted",
        model="fake-model-1",
        trial=2,
        outcome=Outcome.RESOLVED,
        round_verdicts=(round1, round2),
        usage=Usage(steps=4, input_tokens=1200, output_tokens=340, cost_usd=0.0125, known=True),
        duration_s=5.75,
        out_dir=out_dir,
    )


def test_write_and_read_record_roundtrip_default_path(tmp_path: Path) -> None:
    record = _sample_record(tmp_path / "trial-2")
    written = write_record(record)
    assert written == record.out_dir / "record.json"
    assert read_record(written) == record


def test_write_and_read_lone_surrogates_roundtrip(tmp_path: Path) -> None:
    verdict = Verdict(
        results=(
            GateResult(
                gate="fuzz",
                status=Status.FAIL,
                summary="bad surrogate \ud800 in output",
                feedback="counterexample with \udfff",
                counterexample="\ud800",
                duration_s=0.5,
                detail="raw log \ud800 and \udfff",
            ),
        )
    )
    record = RunRecord(
        task_id="01-truncate-utf8",
        backend="scripted",
        model="model-\ud800",
        trial=0,
        outcome=Outcome.FAILED,
        round_verdicts=(verdict,),
        usage=Usage(steps=1),
        duration_s=1.0,
        out_dir=tmp_path / "trial-surrogate",
    )
    verdict_path = write_verdict(verdict, tmp_path / "gates" / "round-1.json")
    assert read_verdict(verdict_path) == verdict

    record_path = write_record(record, error="error with \ud800")
    assert read_record(record_path) == record
    raw = json.loads(record_path.read_text(encoding="utf-8"))
    assert raw["error"] == "error with \ud800"


def test_write_and_read_record_roundtrip_explicit_path_and_error(tmp_path: Path) -> None:
    record = _sample_record(tmp_path / "trial-0")
    custom_path = tmp_path / "nested" / "custom.json"
    written = write_record(record, custom_path, error="backend crashed")
    assert written == custom_path
    raw = json.loads(custom_path.read_text(encoding="utf-8"))
    assert raw["error"] == "backend crashed"
    assert raw["outcome"] == "resolved"
    assert raw["out_dir"] == str(record.out_dir)
    assert read_record(custom_path) == record


def test_write_and_read_verdict_roundtrip(tmp_path: Path) -> None:
    record = _sample_record(tmp_path)
    verdict = record.round_verdicts[0]
    target = tmp_path / "gates" / "round-1.json"
    assert write_verdict(verdict, target) == target
    assert read_verdict(target) == verdict


def test_dict_helpers_roundtrip() -> None:
    res = GateResult(
        gate="fuzz",
        status=Status.ERROR,
        summary="timed out",
        feedback="",
        counterexample=None,
        duration_s=30.0,
        detail="stderr log",
    )
    assert gate_result_from_dict(gate_result_to_dict(res)) == res

    verdict = Verdict(results=(res,))
    assert verdict_from_dict(verdict_to_dict(verdict)) == verdict

    usage = Usage(steps=0, input_tokens=0, output_tokens=0, cost_usd=0.0, known=False)
    assert usage_from_dict(usage_to_dict(usage)) == usage

    record = RunRecord(
        task_id="01-sample",
        backend="scripted",
        model="",
        trial=0,
        outcome=Outcome.INFRA_ERROR,
        round_verdicts=(verdict,),
        usage=usage,
        duration_s=1.5,
        out_dir=Path("runs/demo"),
    )
    assert record_from_dict(record_to_dict(record)) == record


def test_invalid_inputs_raise_record_error(tmp_path: Path) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(RecordError):
        read_record(bad_json)
    with pytest.raises(RecordError):
        read_verdict(bad_json)
    with pytest.raises(RecordError):
        read_record(tmp_path / "missing.json")
    with pytest.raises(RecordError):
        read_verdict(tmp_path / "missing.json")

    with pytest.raises(RecordError):
        gate_result_from_dict({"gate": "tests", "status": "bogus", "summary": "x"})
    with pytest.raises(RecordError):
        verdict_from_dict({"results": "not-a-list"})
    with pytest.raises(RecordError):
        usage_from_dict(
            {"steps": True, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "known": True}
        )
    with pytest.raises(RecordError):
        record_from_dict({"outcome": "nope"})
    with pytest.raises(RecordError):
        record_from_dict(
            {
                "task_id": "t",
                "backend": "b",
                "model": "m",
                "trial": 0,
                "outcome": "failed",
                "round_verdicts": [],
                "usage": usage_to_dict(Usage()),
                "duration_s": True,
                "out_dir": "x",
            }
        )
