//! Canonical JSON: keys sorted by byte order, compact separators, UTF-8 without
//! escaping non-ASCII, no trailing newline. Equivalent to Python's
//! `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
//! for the values used here (strings, integers, booleans, null, arrays, objects;
//! no floats).

use serde::Serialize;
use sha2::{Digest, Sha256};

use crate::Result;

/// Serializes through `serde_json::Value`, whose map is a BTreeMap, so keys
/// come out sorted whatever the struct field order is.
pub fn to_canonical<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    let v = serde_json::to_value(value).map_err(|e| format!("canonical json: {e}"))?;
    serde_json::to_vec(&v).map_err(|e| format!("canonical json: {e}"))
}

/// Parses arbitrary JSON bytes and re-emits them canonically.
pub fn canonicalize_bytes(raw: &[u8]) -> Result<Vec<u8>> {
    let v: serde_json::Value =
        serde_json::from_slice(raw).map_err(|e| format!("invalid json: {e}"))?;
    if contains_float(&v) {
        return Err("canonical json does not allow floats".into());
    }
    to_canonical(&v)
}

fn contains_float(v: &serde_json::Value) -> bool {
    match v {
        serde_json::Value::Number(n) => n.is_f64(),
        serde_json::Value::Array(a) => a.iter().any(contains_float),
        serde_json::Value::Object(o) => o.values().any(contains_float),
        _ => false,
    }
}

pub fn sha256_hex(bytes: &[u8]) -> String {
    hex::encode(Sha256::digest(bytes))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keys_sorted_compact_no_newline() {
        // Input uses a JSON \u escape; output must carry the raw UTF-8 character.
        let out = canonicalize_bytes(b"{ \"b\": 1, \"a\": {\"z\": [1, 2], \"y\": \"\\u00e9\"} }").unwrap();
        assert_eq!(std::str::from_utf8(&out).unwrap(), "{\"a\":{\"y\":\"é\",\"z\":[1,2]},\"b\":1}");
    }

    #[test]
    fn floats_rejected() {
        assert!(canonicalize_bytes(br#"{"a": 1.5}"#).is_err());
    }

    #[test]
    fn sha256_known_value() {
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }
}
