//! Input files of a trial (verdict, binding, policy) and the finding type.

use std::fs;
use std::path::Path;

use serde::de::DeserializeOwned;
use serde::{Deserialize, Serialize};

use crate::Result;

/// `gates/round-N.json`, as written by Harness. `detail` and `duration_s` are
/// ignored on purpose: `detail` holds full logs that may include hidden test
/// output, and floats are kept out of canonical outputs.
#[derive(Deserialize, Clone, Debug)]
pub struct Verdict {
    pub passed: bool,
    pub infra_error: bool,
    pub results: Vec<GateResultIn>,
}

#[derive(Deserialize, Clone, Debug)]
pub struct GateResultIn {
    pub gate: String,
    /// One of Harness `Status`: "pass" | "fail" | "error".
    pub status: String,
    #[serde(default)]
    pub summary: String,
    #[serde(default)]
    pub feedback: Option<String>,
    #[serde(default)]
    pub counterexample: Option<String>,
}

/// The agent-visible part of a gate result, copied into review.json.
#[derive(Serialize, Clone, Debug)]
pub struct GateResultOut {
    pub gate: String,
    pub status: String,
    pub summary: String,
    pub feedback: Option<String>,
    pub counterexample: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct GateStatus {
    pub gate: String,
    pub status: String,
}

/// `bindings/round-N.json`.
#[derive(Deserialize, Clone, Debug)]
pub struct Binding {
    pub version: u32,
    pub task_id: String,
    pub round: u32,
    pub base_digest: String,
    pub candidate_digest: String,
    pub verdict_sha256: String,
    pub hidden_tests_digest: String,
    /// The Python side writes `{"name": ..., "id": "sha256:..."}`; a plain string is also accepted.
    pub runner_image: serde_json::Value,
    pub gates: Vec<GateStatus>,
}

impl Binding {
    /// Runner image as one string for evidence.json: `name@id` for the object
    /// form, the string itself otherwise, canonical JSON for anything else.
    pub fn runner_image_ref(&self) -> String {
        match &self.runner_image {
            serde_json::Value::String(s) => s.clone(),
            serde_json::Value::Object(o) => match (o.get("name").and_then(|v| v.as_str()), o.get("id").and_then(|v| v.as_str())) {
                (Some(n), Some(i)) => format!("{n}@{i}"),
                _ => serde_json::to_string(&self.runner_image).unwrap_or_default(),
            },
            other => serde_json::to_string(other).unwrap_or_default(),
        }
    }
}

#[derive(Deserialize, Clone, Debug)]
pub struct Policy {
    pub required_gates: Vec<String>,
    pub protected: Vec<String>,
    #[serde(default = "one")]
    pub required_approvals: u32,
}

fn one() -> u32 {
    1
}

#[derive(Serialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Severity {
    Block,
    Warn,
    Info,
}

#[derive(Serialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum FindingStatus {
    Pass,
    Fail,
}

#[derive(Serialize, Clone, Debug)]
pub struct Finding {
    pub rule: String,
    pub severity: Severity,
    pub status: FindingStatus,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub file: Option<String>,
    pub evidence: String,
}

impl Finding {
    pub fn pass(rule: &str, severity: Severity, evidence: impl Into<String>) -> Self {
        Finding { rule: rule.into(), severity, status: FindingStatus::Pass, file: None, evidence: evidence.into() }
    }
    pub fn fail(rule: &str, severity: Severity, file: Option<&str>, evidence: impl Into<String>) -> Self {
        Finding {
            rule: rule.into(),
            severity,
            status: FindingStatus::Fail,
            file: file.map(str::to_string),
            evidence: evidence.into(),
        }
    }
    pub fn is_blocking(&self) -> bool {
        self.severity == Severity::Block && self.status == FindingStatus::Fail
    }
}

pub fn read_json<T: DeserializeOwned>(path: &Path) -> Result<(T, Vec<u8>)> {
    let raw = fs::read(path).map_err(|e| format!("read {}: {e}", path.display()))?;
    let v = serde_json::from_slice(&raw).map_err(|e| format!("parse {}: {e}", path.display()))?;
    Ok((v, raw))
}
