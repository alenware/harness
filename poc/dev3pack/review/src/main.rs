//! CLI. Exit codes: 0 ok, 1 usage or I/O error, 2 integrity failure
//! (review: tampered snapshot or binding mismatch; verify: CandidateMismatch).

use std::path::PathBuf;
use std::process::ExitCode;

use harness_review::digest::compute_manifest;
use harness_review::evidence::{verify, VerifyOutcome};
use harness_review::model::FindingStatus;
use harness_review::review::{review, write_outputs, ReviewRequest};

const USAGE: &str = "usage:
  harness-review digest <tree> [--manifest]
  harness-review review --trial <dir> --round N --policy <policy.json> [--prev-round M]
  harness-review verify --evidence <evidence.json> --tree <dir>";

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(code) => code,
        Err(e) => {
            eprintln!("error: {e}");
            ExitCode::from(1)
        }
    }
}

fn flag(args: &[String], name: &str) -> Option<String> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned()
}

fn need(args: &[String], name: &str) -> Result<String, String> {
    flag(args, name).ok_or_else(|| format!("missing {name}\n{USAGE}"))
}

fn run(args: &[String]) -> Result<ExitCode, String> {
    match args.first().map(String::as_str) {
        Some("digest") => {
            let tree = args.get(1).filter(|a| !a.starts_with("--")).ok_or(USAGE)?;
            let m = compute_manifest(&PathBuf::from(tree))?;
            if args.iter().any(|a| a == "--manifest") {
                println!("{}", serde_json::to_string_pretty(&m).map_err(|e| e.to_string())?);
            } else {
                println!("{}", m.digest);
            }
            Ok(ExitCode::SUCCESS)
        }
        Some("review") => {
            let req = ReviewRequest {
                trial: need(args, "--trial")?.into(),
                round: need(args, "--round")?.parse().map_err(|_| "--round must be an integer")?,
                policy: need(args, "--policy")?.into(),
                prev_round: flag(args, "--prev-round")
                    .map(|m| m.parse().map_err(|_| "--prev-round must be an integer"))
                    .transpose()?,
            };
            let out = review(&req)?;
            let dir = write_outputs(&req.trial, &out)?;
            for f in out.findings.iter().filter(|f| f.status == FindingStatus::Fail) {
                let sev = serde_json::to_value(f.severity).unwrap();
                println!("{} {} {} {}", f.rule, sev.as_str().unwrap(), f.file.as_deref().unwrap_or("-"), f.evidence);
            }
            println!("decision: {} (blocking findings: {})", out.evidence.decision, out.evidence.blocking_findings);
            println!("candidate_digest: {}", out.evidence.candidate_digest);
            println!("gates_passed_mask: {:#07b}", out.evidence.gates_passed_mask);
            println!("report_hash: {}", out.report_hash);
            println!("written: {}", dir.display());
            if !out.integrity_problems.is_empty() {
                eprintln!("SnapshotTampered: {} integrity problem(s), see R-BIND-01 findings", out.integrity_problems.len());
                return Ok(ExitCode::from(2));
            }
            Ok(ExitCode::SUCCESS)
        }
        Some("verify") => {
            let ev = need(args, "--evidence")?;
            let tree = need(args, "--tree")?;
            match verify(&PathBuf::from(ev), &PathBuf::from(tree))? {
                VerifyOutcome::Match { digest, report_hash } => {
                    println!("ok: candidate_digest {digest}");
                    println!("report_hash: {report_hash}");
                    Ok(ExitCode::SUCCESS)
                }
                VerifyOutcome::CandidateMismatch { expected, actual } => {
                    eprintln!("CandidateMismatch: evidence candidate_digest {expected}, presented tree {actual}");
                    Ok(ExitCode::from(2))
                }
            }
        }
        _ => Err(USAGE.into()),
    }
}
