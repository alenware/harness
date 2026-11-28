//! harness-review: rebuilds the diff of a Harness trial round, applies
//! deterministic review rules and packages the evidence whose hash goes on chain.

pub mod canonical;
pub mod diff;
pub mod digest;
pub mod evidence;
pub mod glob;
pub mod model;
pub mod review;
pub mod rules;

pub type Result<T> = std::result::Result<T, String>;

/// Gate order fixed by Harness; bit i of `gates_passed_mask` is gate i here.
pub const GATE_ORDER: [&str; 5] = ["protected", "tests", "types", "properties", "fuzz"];
