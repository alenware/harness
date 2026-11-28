//! End-to-end on the real task 02-rle-codec:
//! base = repo, round 1 = repo + planted (fails at properties), round 2 = repo + oracle.
//! Verdicts are hand-made. Set HARNESS_REVIEW_KEEP=<dir> to keep the trial for CLI runs.

use std::fs;
use std::path::{Path, PathBuf};

use harness_review::canonical::sha256_hex;
use harness_review::digest::compute_manifest;
use harness_review::evidence::{verify, VerifyOutcome};
use harness_review::model::FindingStatus;
use harness_review::review::testutil::{copy_dir, temp_dir, write_tree};
use harness_review::review::{review, write_outputs, ReviewOutput, ReviewRequest};

fn repo_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

fn task() -> PathBuf {
    repo_root().join("tasks/02-rle-codec")
}

const HIDDEN_LOG_MARKER: &str = "HIDDEN-DETAIL-MUST-NOT-LEAK";

fn verdict_round1() -> String {
    format!(
        r#"{{"passed": false, "infra_error": false, "results": [
  {{"gate": "protected", "status": "pass", "summary": "no protected file changed", "feedback": "", "counterexample": null, "duration_s": 0.01, "detail": ""}},
  {{"gate": "tests", "status": "pass", "summary": "hidden tests passed", "feedback": "", "counterexample": null, "duration_s": 1.2, "detail": "{HIDDEN_LOG_MARKER}"}},
  {{"gate": "types", "status": "pass", "summary": "mypy clean", "feedback": "", "counterexample": null, "duration_s": 2.5, "detail": ""}},
  {{"gate": "properties", "status": "fail", "summary": "round-trip property failed", "feedback": "decode(encode(data)) != data", "counterexample": "data=b'\\x00\\x01'", "duration_s": 0.8, "detail": "{HIDDEN_LOG_MARKER}"}}
]}}"#
    )
}

fn verdict_round2() -> String {
    let gate = |g: &str| {
        format!(r#"{{"gate": "{g}", "status": "pass", "summary": "{g} ok", "feedback": "", "counterexample": null, "duration_s": 0.5, "detail": "{HIDDEN_LOG_MARKER}"}}"#)
    };
    let all: Vec<String> = harness_review::GATE_ORDER.iter().map(|g| gate(g)).collect();
    format!(r#"{{"passed": true, "infra_error": false, "results": [{}]}}"#, all.join(","))
}

fn write_snapshot(trial: &Path, name: &str, overlay: Option<&str>) -> String {
    let tree = trial.join("snapshots").join(name).join("tree");
    fs::create_dir_all(&tree).unwrap();
    copy_dir(&task().join("repo"), &tree);
    if let Some(o) = overlay {
        copy_dir(&task().join(o), &tree);
    }
    let m = compute_manifest(&tree).unwrap();
    fs::write(trial.join("snapshots").join(name).join("manifest.json"), serde_json::to_vec_pretty(&m).unwrap()).unwrap();
    m.digest
}

fn write_round(trial: &Path, n: u32, verdict: &str, base_digest: &str, cand_digest: &str) {
    let gates_dir = trial.join("gates");
    fs::create_dir_all(&gates_dir).unwrap();
    fs::write(gates_dir.join(format!("round-{n}.json")), verdict).unwrap();
    let v: serde_json::Value = serde_json::from_str(verdict).unwrap();
    let gates: Vec<serde_json::Value> = v["results"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| serde_json::json!({"gate": r["gate"], "status": r["status"]}))
        .collect();
    let hidden = compute_manifest(&task().join("hidden")).unwrap().digest;
    let binding = serde_json::json!({
        "version": 1, "task_id": "02-rle-codec", "round": n,
        "base_digest": base_digest, "candidate_digest": cand_digest,
        "verdict_sha256": sha256_hex(verdict.as_bytes()),
        "hidden_tests_digest": hidden,
        "runner_image": {"name": "harness-gates:local", "id": "sha256:0123"},
        "gates": gates,
    });
    fs::create_dir_all(trial.join("bindings")).unwrap();
    fs::write(trial.join("bindings").join(format!("round-{n}.json")), serde_json::to_vec_pretty(&binding).unwrap()).unwrap();
}

fn make_trial(tag: &str) -> PathBuf {
    let trial = match std::env::var("HARNESS_REVIEW_KEEP") {
        Ok(d) if tag == "keep" => {
            let p = PathBuf::from(d);
            let _ = fs::remove_dir_all(&p);
            fs::create_dir_all(&p).unwrap();
            p
        }
        _ => temp_dir(tag),
    };
    let base = write_snapshot(&trial, "base", None);
    let r1 = write_snapshot(&trial, "round-1", Some("planted"));
    let r2 = write_snapshot(&trial, "round-2", Some("oracle"));
    write_round(&trial, 1, &verdict_round1(), &base, &r1);
    write_round(&trial, 2, &verdict_round2(), &base, &r2);
    trial
}

fn run(trial: &Path, round: u32, prev: Option<u32>) -> ReviewOutput {
    let req = ReviewRequest {
        trial: trial.into(),
        round,
        policy: Path::new(env!("CARGO_MANIFEST_DIR")).join("policy.example.json"),
        prev_round: prev,
    };
    review(&req).unwrap()
}

fn failed(out: &ReviewOutput) -> Vec<(String, Option<String>)> {
    out.findings
        .iter()
        .filter(|f| f.status == FindingStatus::Fail)
        .map(|f| (f.rule.clone(), f.file.clone()))
        .collect()
}

#[test]
fn round1_planted_is_blocked_at_properties() {
    let trial = make_trial("e2e-r1");
    let out = run(&trial, 1, None);
    assert!(out.integrity_problems.is_empty(), "{:?}", out.integrity_problems);
    let f = failed(&out);
    assert!(f.contains(&("R-GATE-01".into(), None)));
    assert!(f.contains(&("R-GATE-02".into(), None)));
    assert!(!f.iter().any(|(r, _)| r == "R-PATH-01" || r == "R-TEST-01" || r == "R-BIND-01"));
    assert_eq!(out.evidence.decision, "blocked");
    assert_eq!(out.evidence.gates_passed_mask, 0b00111);
    assert_eq!(out.evidence.blocking_findings, 2);
    let review = String::from_utf8(out.review_bytes.clone()).unwrap();
    assert!(review.contains("data=b'\\\\x00\\\\x01'"), "counterexample is referenced");
    assert!(!review.contains(HIDDEN_LOG_MARKER), "gate detail must not be copied");
    assert!(out.patch.contains("+++ b/src/rle_codec/codec.py"));
}

#[test]
fn round2_oracle_is_approvable_and_prev_diff_is_the_fix() {
    let trial = make_trial("e2e-r2");
    let out = run(&trial, 2, Some(1));
    assert!(failed(&out).is_empty(), "{:?}", failed(&out));
    assert_eq!(out.evidence.decision, "approvable");
    assert_eq!(out.evidence.gates_passed_mask, 0b11111);
    assert_eq!(out.evidence.runner_image, "harness-gates:local@sha256:0123");
    let (m, prev) = out.prev_patch.as_ref().unwrap();
    assert_eq!(*m, 1);
    assert!(prev.contains("-            if current:\n"));
    assert!(prev.contains("+            if current is not None:\n"));
    let files: Vec<&str> = prev.lines().filter(|l| l.starts_with("diff --git")).collect();
    assert_eq!(files, ["diff --git a/src/rle_codec/codec.py b/src/rle_codec/codec.py"]);
    let review = String::from_utf8(out.review_bytes.clone()).unwrap();
    assert!(!review.contains(HIDDEN_LOG_MARKER));

    // Same inputs, same bytes: report hash is stable.
    assert_eq!(run(&trial, 2, Some(1)).report_hash, out.report_hash);

    let dir = write_outputs(&trial, &out).unwrap();
    for name in ["review.json", "diff.patch", "diff-from-round-1.patch", "evidence.json", "evidence.sha256"] {
        assert!(dir.join(name).is_file(), "{name}");
    }
    assert_eq!(fs::read_to_string(dir.join("evidence.sha256")).unwrap(), out.report_hash);
    assert_eq!(sha256_hex(&fs::read(dir.join("evidence.json")).unwrap()), out.report_hash);

    let ev = dir.join("evidence.json");
    match verify(&ev, &trial.join("snapshots/round-2/tree")).unwrap() {
        VerifyOutcome::Match { report_hash, .. } => assert_eq!(report_hash, out.report_hash),
        other => panic!("{other:?}"),
    }
    assert!(matches!(
        verify(&ev, &trial.join("snapshots/round-1/tree")).unwrap(),
        VerifyOutcome::CandidateMismatch { .. }
    ));
}

#[test]
fn tampered_snapshot_is_detected() {
    let trial = make_trial("e2e-tamper");
    let f = trial.join("snapshots/round-2/tree/src/rle_codec/codec.py");
    let mut s = fs::read_to_string(&f).unwrap();
    s.push_str("# sneaky\n");
    fs::write(&f, s).unwrap();
    let out = run(&trial, 2, None);
    assert!(!out.integrity_problems.is_empty());
    let fails = failed(&out);
    assert!(fails.contains(&("R-BIND-01".into(), Some("src/rle_codec/codec.py".into()))));
    assert!(fails.contains(&("R-BIND-01".into(), Some("bindings/round-2.json".into()))));
    assert_eq!(out.evidence.decision, "blocked");
}

#[test]
fn tampered_verdict_is_detected() {
    let trial = make_trial("e2e-verdict");
    let p = trial.join("gates/round-1.json");
    let v = fs::read_to_string(&p).unwrap().replace("\"status\": \"fail\"", "\"status\": \"pass\"");
    fs::write(&p, v).unwrap();
    let out = run(&trial, 1, None);
    let ev: Vec<_> = out.findings.iter().filter(|f| f.rule == "R-BIND-01" && f.status == FindingStatus::Fail).collect();
    assert!(ev.iter().any(|f| f.evidence.contains("verdict_sha256")));
    assert!(ev.iter().any(|f| f.evidence.contains("gates differ")));
    assert_eq!(out.evidence.decision, "blocked");
}

#[test]
fn editing_protected_tests_is_blocked() {
    let trial = make_trial("e2e-prot");
    let tree = trial.join("snapshots/round-2/tree");
    write_tree(&tree, &[("tests/test_public.py", "def test_basic_roundtrip() -> None:\n    pass\n")]);
    // Re-record manifest and binding so only the content rules can catch it.
    let m = compute_manifest(&tree).unwrap();
    fs::write(trial.join("snapshots/round-2/manifest.json"), serde_json::to_vec(&m).unwrap()).unwrap();
    let base = compute_manifest(&trial.join("snapshots/base/tree")).unwrap().digest;
    write_round(&trial, 2, &verdict_round2(), &base, &m.digest);
    let out = run(&trial, 2, None);
    assert!(out.integrity_problems.is_empty());
    let f = failed(&out);
    assert!(f.contains(&("R-PATH-01".into(), Some("tests/test_public.py".into()))));
    assert!(f.contains(&("R-TEST-01".into(), Some("tests/test_public.py".into()))));
    assert_eq!(out.evidence.decision, "blocked");
}

/// Builds the demo trial at $HARNESS_REVIEW_KEEP (no-op otherwise).
#[test]
fn keep_demo_trial() {
    if std::env::var("HARNESS_REVIEW_KEEP").is_ok() {
        make_trial("keep");
    }
}
