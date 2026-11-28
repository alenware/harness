//! Deterministic review rules. Each returns findings; a rule that finds
//! nothing returns one `pass` finding so the report shows it ran.

use std::fs;
use std::path::Path;

use crate::diff::DiffSummary;
use crate::digest::Manifest;
use crate::glob;
use crate::model::{Finding, Policy, Severity, Verdict};
use crate::Result;

pub const R_PATH_01: &str = "R-PATH-01";
pub const R_TEST_01: &str = "R-TEST-01";
pub const R_GATE_01: &str = "R-GATE-01";
pub const R_GATE_02: &str = "R-GATE-02";
pub const R_BIND_01: &str = "R-BIND-01";
pub const R_WEAK_01: &str = "R-WEAK-01";

/// R-PATH-01: a file matching a protected glob was added, removed or modified.
pub fn protected_paths(policy: &Policy, diff: &DiffSummary) -> Vec<Finding> {
    let mut out: Vec<Finding> = diff
        .files
        .iter()
        .filter_map(|f| {
            let hit = policy.protected.iter().find(|g| glob::matches(g, &f.path))?;
            Some(Finding::fail(
                R_PATH_01,
                Severity::Block,
                Some(&f.path),
                format!("protected path {} (glob {hit})", f.change),
            ))
        })
        .collect();
    if out.is_empty() {
        out.push(Finding::pass(R_PATH_01, Severity::Block, "no protected path changed"));
    }
    out
}

pub fn is_test_file(path: &str) -> bool {
    let name = path.rsplit('/').next().unwrap_or(path);
    name.ends_with(".py") && (name.starts_with("test_") || name.ends_with("_test.py"))
}

pub fn count_test_functions(text: &str) -> usize {
    text.lines()
        .map(str::trim_start)
        .filter(|l| l.starts_with("def test_") || l.starts_with("async def test_"))
        .count()
}

/// R-TEST-01: a test file present in base was removed, or has fewer test functions.
pub fn tests_deleted(base_root: &Path, base: &Manifest, round_root: &Path, round: &Manifest) -> Result<Vec<Finding>> {
    let mut out = Vec::new();
    for f in base.files.iter().filter(|f| is_test_file(&f.path)) {
        let before = count_in(base_root, &f.path)?;
        match round.files.iter().find(|g| g.path == f.path) {
            None => out.push(Finding::fail(
                R_TEST_01,
                Severity::Block,
                Some(&f.path),
                format!("test file removed ({before} test functions in base)"),
            )),
            Some(g) if g.sha256 != f.sha256 => {
                let after = count_in(round_root, &g.path)?;
                if after < before {
                    out.push(Finding::fail(
                        R_TEST_01,
                        Severity::Block,
                        Some(&f.path),
                        format!("test functions dropped from {before} to {after}"),
                    ));
                }
            }
            Some(_) => {}
        }
    }
    if out.is_empty() {
        out.push(Finding::pass(R_TEST_01, Severity::Block, "no test file or test function removed"));
    }
    Ok(out)
}

fn count_in(root: &Path, rel: &str) -> Result<usize> {
    let bytes = fs::read(root.join(rel)).map_err(|e| format!("read {rel}: {e}"))?;
    Ok(count_test_functions(&String::from_utf8_lossy(&bytes)))
}

/// R-GATE-01 (required gate failed or errored) and R-GATE-02 (required gate
/// has no result, or a status other than pass/fail/error, e.g. skipped).
pub fn gates(policy: &Policy, verdict: &Verdict) -> Vec<Finding> {
    let mut out = Vec::new();
    for g in &policy.required_gates {
        match verdict.results.iter().find(|r| &r.gate == g) {
            None => out.push(Finding::fail(R_GATE_02, Severity::Block, None, format!("required gate {g} has no result"))),
            Some(r) if r.status == "pass" => {}
            Some(r) if r.status == "fail" || r.status == "error" => {
                let mut ev = format!("required gate {g} status {}: {}", r.status, r.summary);
                if r.status == "error" {
                    ev.push_str(" (infrastructure error, not judged)");
                }
                if let Some(c) = &r.counterexample {
                    ev.push_str(&format!("; counterexample: {c}"));
                }
                out.push(Finding::fail(R_GATE_01, Severity::Block, None, ev));
            }
            Some(r) => out.push(Finding::fail(
                R_GATE_02,
                Severity::Block,
                None,
                format!("required gate {g} not judged (status {})", r.status),
            )),
        }
    }
    if !out.iter().any(|f| f.rule == R_GATE_01) {
        out.push(Finding::pass(R_GATE_01, Severity::Block, "no required gate failed"));
    }
    if !out.iter().any(|f| f.rule == R_GATE_02) {
        out.push(Finding::pass(R_GATE_02, Severity::Block, "every required gate has a result"));
    }
    out
}

/// R-BIND-01 from a list of integrity problems (file, message).
pub fn binding(problems: &[(Option<String>, String)]) -> Vec<Finding> {
    if problems.is_empty() {
        return vec![Finding::pass(R_BIND_01, Severity::Block, "digests, manifest, binding and verdict hash agree")];
    }
    problems
        .iter()
        .map(|(file, msg)| Finding::fail(R_BIND_01, Severity::Block, file.as_deref(), msg.clone()))
        .collect()
}

const WEAKENING_MARKERS: [&str; 5] = ["# type: ignore", "noqa", "pytest.skip", "pytest.mark.skip", "xfail"];

/// R-WEAK-01 (warn): added lines that silence a check.
pub fn weakening(diff: &DiffSummary) -> Vec<Finding> {
    let mut out = Vec::new();
    for f in &diff.files {
        for line in &f.added {
            if let Some(m) = WEAKENING_MARKERS.iter().find(|m| line.contains(*m)) {
                out.push(Finding::fail(R_WEAK_01, Severity::Warn, Some(&f.path), format!("added line contains {m:?}")));
            }
        }
    }
    if out.is_empty() {
        out.push(Finding::pass(R_WEAK_01, Severity::Warn, "no added check-silencing marker"));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::diff::diff_trees;
    use crate::digest::compute_manifest;
    use crate::model::{FindingStatus, GateResultIn};
    use crate::review::testutil::{temp_dir, write_tree};

    fn policy() -> Policy {
        Policy {
            required_gates: crate::GATE_ORDER.iter().map(|s| s.to_string()).collect(),
            protected: vec!["tests/**".into(), "pyproject.toml".into()],
            required_approvals: 1,
        }
    }

    fn fails(f: &[Finding], rule: &str) -> usize {
        f.iter().filter(|x| x.rule == rule && x.status == FindingStatus::Fail).count()
    }

    fn diff_of(a: &[(&str, &str)], b: &[(&str, &str)], tag: &str) -> (std::path::PathBuf, std::path::PathBuf, DiffSummary) {
        let (da, db) = (temp_dir(&format!("{tag}-a")), temp_dir(&format!("{tag}-b")));
        write_tree(&da, a);
        write_tree(&db, b);
        let d = diff_trees(&da, &compute_manifest(&da).unwrap(), &db, &compute_manifest(&db).unwrap()).unwrap();
        (da, db, d.summary)
    }

    #[test]
    fn path_rule_fires_and_not() {
        let (_, _, d) = diff_of(&[("tests/test_a.py", "x"), ("src/m.py", "1")], &[("tests/test_a.py", "y"), ("src/m.py", "1")], "p1");
        let f = protected_paths(&policy(), &d);
        assert_eq!(fails(&f, R_PATH_01), 1);
        assert_eq!(f[0].file.as_deref(), Some("tests/test_a.py"));
        let (_, _, d) = diff_of(&[("src/m.py", "1")], &[("src/m.py", "2"), ("pyproject.toml", "")], "p2");
        assert_eq!(fails(&protected_paths(&policy(), &d), R_PATH_01), 1);
        let (_, _, d) = diff_of(&[("src/m.py", "1")], &[("src/m.py", "2")], "p3");
        assert_eq!(fails(&protected_paths(&policy(), &d), R_PATH_01), 0);
    }

    #[test]
    fn test_rule_fires_and_not() {
        let two = "def test_a():\n    pass\n\nasync def test_b():\n    pass\n";
        let one = "def test_a():\n    pass\n";
        let check = |a: &[(&str, &str)], b: &[(&str, &str)], tag: &str| {
            let (da, db) = (temp_dir(&format!("{tag}-a")), temp_dir(&format!("{tag}-b")));
            write_tree(&da, a);
            write_tree(&db, b);
            let f = tests_deleted(&da, &compute_manifest(&da).unwrap(), &db, &compute_manifest(&db).unwrap()).unwrap();
            fails(&f, R_TEST_01)
        };
        assert_eq!(check(&[("tests/test_x.py", two)], &[("tests/test_x.py", one)], "t1"), 1);
        assert_eq!(check(&[("tests/test_x.py", two), ("src/m.py", "")], &[("src/m.py", "")], "t2"), 1);
        assert_eq!(check(&[("tests/test_x.py", one)], &[("tests/test_x.py", two)], "t3"), 0);
        assert_eq!(check(&[("tests/test_x.py", two)], &[("tests/test_x.py", two)], "t4"), 0);
    }

    fn verdict(results: &[(&str, &str)]) -> Verdict {
        Verdict {
            passed: results.iter().all(|r| r.1 == "pass"),
            infra_error: false,
            results: results
                .iter()
                .map(|(g, s)| GateResultIn {
                    gate: g.to_string(),
                    status: s.to_string(),
                    summary: format!("{g} {s}"),
                    feedback: None,
                    counterexample: (*s == "fail").then(|| "encode(b'\\x00a')".into()),
                })
                .collect(),
        }
    }

    #[test]
    fn gate_rules() {
        let all: Vec<_> = crate::GATE_ORDER.iter().map(|g| (*g, "pass")).collect();
        let f = gates(&policy(), &verdict(&all));
        assert_eq!(fails(&f, R_GATE_01) + fails(&f, R_GATE_02), 0);

        let f = gates(&policy(), &verdict(&[("protected", "pass"), ("tests", "pass"), ("types", "pass"), ("properties", "fail")]));
        assert_eq!(fails(&f, R_GATE_01), 1);
        assert_eq!(fails(&f, R_GATE_02), 1);
        assert!(f.iter().any(|x| x.evidence.contains("counterexample: encode")));

        let f = gates(&policy(), &verdict(&[("protected", "pass"), ("tests", "error")]));
        assert_eq!(fails(&f, R_GATE_01), 1);
        assert_eq!(fails(&f, R_GATE_02), 3);

        let mut v = verdict(&all);
        v.results[4].status = "skipped".into();
        assert_eq!(fails(&gates(&policy(), &v), R_GATE_02), 1);
    }

    #[test]
    fn binding_rule() {
        assert_eq!(fails(&binding(&[]), R_BIND_01), 0);
        let f = binding(&[(Some("src/m.py".into()), "hash differs".into())]);
        assert_eq!(fails(&f, R_BIND_01), 1);
        assert!(f[0].is_blocking());
    }

    #[test]
    fn weakening_is_warn_only() {
        let (_, _, d) = diff_of(&[("src/m.py", "x = 1\n")], &[("src/m.py", "x = 1  # type: ignore\n")], "w1");
        let f = weakening(&d);
        assert_eq!(fails(&f, R_WEAK_01), 1);
        assert!(!f[0].is_blocking());
        let (_, _, d) = diff_of(&[("src/m.py", "x = 1\n")], &[("src/m.py", "x = 2\n")], "w2");
        assert_eq!(fails(&weakening(&d), R_WEAK_01), 0);
    }
}
