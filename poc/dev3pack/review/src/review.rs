//! `review`: integrity checks, diff, rules, review.json and evidence.json for one round.

use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

use serde_json::json;

use crate::canonical::{canonicalize_bytes, sha256_hex, to_canonical};
use crate::diff::{diff_trees, TreeDiff};
use crate::digest::{compute_manifest, digest_entries, read_manifest, Manifest};
use crate::evidence::{gates_passed_mask, Evidence};
use crate::model::{read_json, Binding, Finding, GateResultOut, GateStatus, Policy, Verdict};
use crate::{rules, Result};

pub struct ReviewRequest {
    pub trial: PathBuf,
    pub round: u32,
    pub policy: PathBuf,
    pub prev_round: Option<u32>,
}

pub struct ReviewOutput {
    pub round: u32,
    pub findings: Vec<Finding>,
    /// Integrity problems (tampered snapshot, binding mismatch). Non-empty means exit 2.
    pub integrity_problems: Vec<(Option<String>, String)>,
    pub review_bytes: Vec<u8>,
    pub patch: String,
    pub prev_patch: Option<(u32, String)>,
    pub evidence: Evidence,
    pub evidence_bytes: Vec<u8>,
    pub report_hash: String,
}

fn snap(trial: &Path, name: &str) -> (PathBuf, PathBuf) {
    let d = trial.join("snapshots").join(name);
    (d.join("tree"), d.join("manifest.json"))
}

/// Recomputes the tree and compares it with the recorded manifest.
fn check_snapshot(label: &str, tree: &Path, manifest_path: &Path, problems: &mut Vec<(Option<String>, String)>) -> Result<Manifest> {
    let computed = compute_manifest(tree)?;
    let recorded = read_manifest(manifest_path)?;
    if recorded.digest != digest_entries(&recorded.files) {
        problems.push((None, format!("{label}: manifest digest does not match its own file list")));
    }
    if recorded.digest != computed.digest {
        problems.push((None, format!("{label}: tree digest {} != manifest digest {}", computed.digest, recorded.digest)));
        let rec: BTreeMap<_, _> = recorded.files.iter().map(|f| (f.path.as_str(), f.sha256.as_str())).collect();
        let com: BTreeMap<_, _> = computed.files.iter().map(|f| (f.path.as_str(), f.sha256.as_str())).collect();
        let paths: std::collections::BTreeSet<&str> = rec.keys().chain(com.keys()).copied().collect();
        for p in paths {
            let msg = match (rec.get(p), com.get(p)) {
                (Some(a), Some(b)) if a == b => continue,
                (Some(_), Some(_)) => "file hash differs from manifest",
                (Some(_), None) => "file in manifest is missing from tree",
                (None, _) => "file in tree is not in manifest",
            };
            problems.push((Some(p.to_string()), format!("{label}: {msg}")));
        }
    }
    Ok(computed)
}

pub fn review(req: &ReviewRequest) -> Result<ReviewOutput> {
    let n = req.round;
    let policy_raw = fs::read(&req.policy).map_err(|e| format!("read policy: {e}"))?;
    let policy_id = sha256_hex(&canonicalize_bytes(&policy_raw)?);
    let policy: Policy = serde_json::from_slice(&policy_raw).map_err(|e| format!("parse policy: {e}"))?;

    let (binding, _) = read_json::<Binding>(&req.trial.join("bindings").join(format!("round-{n}.json")))?;
    let (verdict, verdict_raw) = read_json::<Verdict>(&req.trial.join("gates").join(format!("round-{n}.json")))?;
    let verdict_sha256 = sha256_hex(&verdict_raw);

    let mut problems = Vec::new();
    let (base_tree, base_man) = snap(&req.trial, "base");
    let (round_tree, round_man) = snap(&req.trial, &format!("round-{n}"));
    let base = check_snapshot("base", &base_tree, &base_man, &mut problems)?;
    let cand = check_snapshot(&format!("round-{n}"), &round_tree, &round_man, &mut problems)?;

    let mut bind_check = |ok: bool, msg: String| {
        if !ok {
            problems.push((Some(format!("bindings/round-{n}.json")), msg));
        }
    };
    bind_check(binding.version == 1, format!("binding version {} != 1", binding.version));
    bind_check(binding.round == n, format!("binding round {} != {n}", binding.round));
    bind_check(binding.base_digest == base.digest, format!("binding base_digest {} != tree {}", binding.base_digest, base.digest));
    bind_check(
        binding.candidate_digest == cand.digest,
        format!("binding candidate_digest {} != tree {}", binding.candidate_digest, cand.digest),
    );
    bind_check(
        binding.verdict_sha256 == verdict_sha256,
        format!("binding verdict_sha256 {} != sha256(gates/round-{n}.json) {verdict_sha256}", binding.verdict_sha256),
    );
    let gates: Vec<GateStatus> =
        verdict.results.iter().map(|r| GateStatus { gate: r.gate.clone(), status: r.status.clone() }).collect();
    bind_check(binding.gates == gates, "binding gates differ from verdict results".into());

    let TreeDiff { summary, patch } = diff_trees(&base_tree, &base, &round_tree, &cand)?;
    let prev = match req.prev_round {
        Some(m) => {
            let (pt, pm) = snap(&req.trial, &format!("round-{m}"));
            let prev_man = check_snapshot(&format!("round-{m}"), &pt, &pm, &mut problems)?;
            Some((m, diff_trees(&pt, &prev_man, &round_tree, &cand)?))
        }
        None => None,
    };

    let mut findings = rules::binding(&problems);
    findings.extend(rules::protected_paths(&policy, &summary));
    findings.extend(rules::tests_deleted(&base_tree, &base, &round_tree, &cand)?);
    findings.extend(rules::gates(&policy, &verdict));
    findings.extend(rules::weakening(&summary));
    let blocking = findings.iter().filter(|f| f.is_blocking()).count() as u32;
    let decision = if blocking == 0 { "approvable" } else { "blocked" };

    // Only the agent-visible fields of each gate result; `detail` is never copied.
    let results: Vec<GateResultOut> = verdict
        .results
        .iter()
        .map(|r| GateResultOut {
            gate: r.gate.clone(),
            status: r.status.clone(),
            summary: r.summary.clone(),
            feedback: r.feedback.clone(),
            counterexample: r.counterexample.clone(),
        })
        .collect();
    let review_value = json!({
        "version": 1,
        "task_id": binding.task_id,
        "round": n,
        "prev_round": req.prev_round,
        "policy_id": policy_id,
        "required_approvals": policy.required_approvals,
        "base_digest": base.digest,
        "candidate_digest": cand.digest,
        "verdict": {"passed": verdict.passed, "infra_error": verdict.infra_error, "results": results},
        "diff": summary,
        "diff_from_prev": prev.as_ref().map(|(_, d)| &d.summary),
        "findings": findings,
        "blocking_findings": blocking,
        "decision": decision,
    });
    let review_bytes = to_canonical(&review_value)?;

    let evidence = Evidence {
        version: 1,
        task_id: binding.task_id.clone(),
        round: n,
        base_digest: base.digest.clone(),
        candidate_digest: cand.digest.clone(),
        hidden_tests_digest: binding.hidden_tests_digest.clone(),
        runner_image: binding.runner_image_ref(),
        policy_id,
        verdict_sha256,
        gates_passed_mask: gates_passed_mask(&gates),
        gates,
        blocking_findings: blocking,
        review_sha256: sha256_hex(&review_bytes),
        decision: decision.into(),
    };
    let evidence_bytes = evidence.canonical_bytes()?;
    Ok(ReviewOutput {
        round: n,
        findings,
        integrity_problems: problems,
        review_bytes,
        patch,
        prev_patch: prev.map(|(m, d)| (m, d.patch)),
        report_hash: sha256_hex(&evidence_bytes),
        evidence,
        evidence_bytes,
    })
}

/// Writes review/round-N/{review.json, diff.patch, [diff-from-round-M.patch], evidence.json, evidence.sha256}.
pub fn write_outputs(trial: &Path, out: &ReviewOutput) -> Result<PathBuf> {
    let dir = trial.join("review").join(format!("round-{}", out.round));
    fs::create_dir_all(&dir).map_err(|e| format!("mkdir {}: {e}", dir.display()))?;
    let w = |name: &str, bytes: &[u8]| fs::write(dir.join(name), bytes).map_err(|e| format!("write {name}: {e}"));
    w("review.json", &out.review_bytes)?;
    w("diff.patch", out.patch.as_bytes())?;
    if let Some((m, p)) = &out.prev_patch {
        w(&format!("diff-from-round-{m}.patch"), p.as_bytes())?;
    }
    w("evidence.json", &out.evidence_bytes)?;
    w("evidence.sha256", out.report_hash.as_bytes())?;
    Ok(dir)
}

/// Helpers for tests (unit and integration). Not part of the CLI.
#[doc(hidden)]
pub mod testutil {
    use std::path::{Path, PathBuf};
    use std::sync::atomic::{AtomicUsize, Ordering};

    static COUNTER: AtomicUsize = AtomicUsize::new(0);

    pub fn temp_dir(tag: &str) -> PathBuf {
        let n = COUNTER.fetch_add(1, Ordering::SeqCst);
        let d = std::env::temp_dir().join("harness-review-tests").join(format!("{tag}-{}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    pub fn write_tree(root: &Path, files: &[(&str, &str)]) {
        for (p, c) in files {
            let path = root.join(p);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, c).unwrap();
        }
    }

    pub fn copy_dir(src: &Path, dst: &Path) {
        for e in std::fs::read_dir(src).unwrap() {
            let e = e.unwrap();
            let to = dst.join(e.file_name());
            if e.file_type().unwrap().is_dir() {
                std::fs::create_dir_all(&to).unwrap();
                copy_dir(&e.path(), &to);
            } else {
                std::fs::create_dir_all(dst).unwrap();
                std::fs::copy(e.path(), to).unwrap();
            }
        }
    }
}
