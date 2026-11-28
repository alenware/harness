//! Cross-check against the golden vector written by the Python snapshot code
//! (poc/dev3pack/snapshot/golden.json). Fails if the file is missing, so a
//! silent skip cannot hide a divergence.

use std::fs;
use std::path::Path;

use harness_review::digest::{compute_manifest, FileEntry};
use harness_review::review::testutil::temp_dir;
use serde_json::Value;

#[test]
fn digest_matches_python_golden_vector() {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../snapshot/golden.json");
    let golden: Value = serde_json::from_slice(&fs::read(&path).expect("golden.json missing")).unwrap();
    let root = temp_dir("golden");
    for key in ["included", "excluded"] {
        for (p, content) in golden[key].as_object().unwrap() {
            let f = root.join(p);
            fs::create_dir_all(f.parent().unwrap()).unwrap();
            fs::write(f, content.as_str().unwrap().as_bytes()).unwrap();
        }
    }
    let m = compute_manifest(&root).unwrap();
    let expected: Vec<FileEntry> = serde_json::from_value(golden["files"].clone()).unwrap();
    assert_eq!(m.files, expected);
    assert_eq!(m.digest, golden["digest"].as_str().unwrap());
}
