//! evidence.json: the small canonical record whose sha256 (`report_hash`)
//! is what goes on chain, and `verify` against a presented tree.

use std::fs;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::canonical::{sha256_hex, to_canonical};
use crate::digest::compute_manifest;
use crate::model::GateStatus;
use crate::{Result, GATE_ORDER};

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct Evidence {
    pub version: u32,
    pub task_id: String,
    pub round: u32,
    pub base_digest: String,
    pub candidate_digest: String,
    pub hidden_tests_digest: String,
    pub runner_image: String,
    pub policy_id: String,
    pub verdict_sha256: String,
    pub gates: Vec<GateStatus>,
    pub gates_passed_mask: u8,
    pub blocking_findings: u32,
    pub review_sha256: String,
    /// "approvable" | "blocked"
    pub decision: String,
}

impl Evidence {
    pub fn canonical_bytes(&self) -> Result<Vec<u8>> {
        to_canonical(self)
    }
    pub fn report_hash(&self) -> Result<String> {
        Ok(sha256_hex(&self.canonical_bytes()?))
    }
}

/// Bit i set when gate GATE_ORDER[i] has status "pass".
pub fn gates_passed_mask(gates: &[GateStatus]) -> u8 {
    GATE_ORDER.iter().enumerate().fold(0u8, |mask, (i, name)| {
        if gates.iter().any(|g| g.gate == *name && g.status == "pass") {
            mask | (1 << i)
        } else {
            mask
        }
    })
}

#[derive(Debug, PartialEq, Eq)]
pub enum VerifyOutcome {
    Match { digest: String, report_hash: String },
    CandidateMismatch { expected: String, actual: String },
}

/// Recomputes the digest of `tree` and compares it with the evidence's
/// candidate digest. The evidence file must be in canonical form, so the
/// report hash printed here is the hash of the exact bytes on disk.
pub fn verify(evidence_path: &Path, tree: &Path) -> Result<VerifyOutcome> {
    let raw = fs::read(evidence_path).map_err(|e| format!("read {}: {e}", evidence_path.display()))?;
    let ev: Evidence = serde_json::from_slice(&raw).map_err(|e| format!("parse evidence: {e}"))?;
    if ev.canonical_bytes()? != raw {
        return Err("evidence.json is not in canonical form (or has unknown fields)".into());
    }
    let actual = compute_manifest(tree)?.digest;
    if actual != ev.candidate_digest {
        return Ok(VerifyOutcome::CandidateMismatch { expected: ev.candidate_digest, actual });
    }
    Ok(VerifyOutcome::Match { digest: actual, report_hash: sha256_hex(&raw) })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::review::testutil::{temp_dir, write_tree};

    pub fn sample() -> Evidence {
        Evidence {
            version: 1,
            task_id: "02-rle-codec".into(),
            round: 2,
            base_digest: "aa".repeat(32),
            candidate_digest: "bb".repeat(32),
            hidden_tests_digest: "cc".repeat(32),
            runner_image: "harness-gates:latest".into(),
            policy_id: "dd".repeat(32),
            verdict_sha256: "ee".repeat(32),
            gates: GATE_ORDER.iter().map(|g| GateStatus { gate: g.to_string(), status: "pass".into() }).collect(),
            gates_passed_mask: 0b11111,
            blocking_findings: 0,
            review_sha256: "ff".repeat(32),
            decision: "approvable".into(),
        }
    }

    #[test]
    fn canonical_is_stable_and_sorted() {
        let e = sample();
        let a = e.canonical_bytes().unwrap();
        assert_eq!(a, e.clone().canonical_bytes().unwrap());
        let s = String::from_utf8(a).unwrap();
        assert!(s.starts_with("{\"base_digest\":"));
        assert!(s.ends_with("\"version\":1}"));
        assert!(!s.contains(": ") && !s.contains(", ")); // compact
        assert!(!s.ends_with('\n'));
        // Pinned: cross-checked with Python json.dumps(sort_keys, compact) + hashlib.
        assert_eq!(e.report_hash().unwrap(), SAMPLE_REPORT_HASH);
    }

    pub const SAMPLE_REPORT_HASH: &str = "7a6533b058a9be789db2b1ea9b506a24a0588d2d593c3b85527e6ec4dba861d1";

    #[test]
    fn mask_bits_follow_gate_order() {
        let g = |n: &str, s: &str| GateStatus { gate: n.into(), status: s.into() };
        assert_eq!(gates_passed_mask(&[g("protected", "pass"), g("tests", "pass"), g("types", "pass"), g("properties", "fail")]), 0b00111);
        assert_eq!(gates_passed_mask(&[g("fuzz", "pass")]), 0b10000);
        assert_eq!(gates_passed_mask(&[]), 0);
    }

    #[test]
    fn verify_match_and_mismatch() {
        let tree = temp_dir("ver-tree");
        write_tree(&tree, &[("src/m.py", "x = 1\n")]);
        let mut e = sample();
        e.candidate_digest = compute_manifest(&tree).unwrap().digest;
        let dir = temp_dir("ver-ev");
        let p = dir.join("evidence.json");
        fs::write(&p, e.canonical_bytes().unwrap()).unwrap();
        assert!(matches!(verify(&p, &tree).unwrap(), VerifyOutcome::Match { .. }));
        write_tree(&tree, &[("src/m.py", "x = 2\n")]);
        assert!(matches!(verify(&p, &tree).unwrap(), VerifyOutcome::CandidateMismatch { .. }));
        // non-canonical evidence is refused
        fs::write(&p, serde_json::to_vec_pretty(&e).unwrap()).unwrap();
        assert!(verify(&p, &tree).is_err());
    }
}
