//! Workspace digest. Must match the Python side byte for byte:
//! regular files only, excluded components, POSIX relative paths sorted by
//! UTF-8 bytes, digest = sha256 over `path \0 file_sha256_hex \n` per entry.

use std::fs;
use std::path::Path;

use serde::{Deserialize, Serialize};

use crate::canonical::sha256_hex;
use crate::Result;

pub const EXCLUDED_COMPONENTS: [&str; 8] = [
    ".harness",
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".hypothesis",
    ".venv",
];

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct FileEntry {
    pub path: String,
    pub sha256: String,
    pub size: u64,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Eq)]
pub struct Manifest {
    pub version: u32,
    pub digest: String,
    pub files: Vec<FileEntry>,
}

pub fn is_excluded(rel_posix: &str) -> bool {
    rel_posix.ends_with(".pyc")
        || rel_posix.split('/').any(|c| EXCLUDED_COMPONENTS.contains(&c))
}

/// Digest of entries already sorted by path bytes.
pub fn digest_entries(entries: &[FileEntry]) -> String {
    let mut buf = Vec::new();
    for e in entries {
        buf.extend_from_slice(e.path.as_bytes());
        buf.push(0);
        buf.extend_from_slice(e.sha256.as_bytes());
        buf.push(b'\n');
    }
    sha256_hex(&buf)
}

pub fn compute_manifest(root: &Path) -> Result<Manifest> {
    if !root.is_dir() {
        return Err(format!("tree not found: {}", root.display()));
    }
    let mut files = Vec::new();
    walk(root, "", &mut files)?;
    // String ordering is byte ordering of the UTF-8 encoding.
    files.sort_by(|a, b| a.path.cmp(&b.path));
    let digest = digest_entries(&files);
    Ok(Manifest { version: 1, digest, files })
}

fn walk(dir: &Path, prefix: &str, out: &mut Vec<FileEntry>) -> Result<()> {
    let rd = fs::read_dir(dir).map_err(|e| format!("read_dir {}: {e}", dir.display()))?;
    for entry in rd {
        let entry = entry.map_err(|e| format!("read_dir {}: {e}", dir.display()))?;
        let name = entry
            .file_name()
            .into_string()
            .map_err(|n| format!("non UTF-8 path under {}: {n:?}", dir.display()))?;
        let rel = if prefix.is_empty() { name } else { format!("{prefix}/{name}") };
        if is_excluded(&rel) {
            continue;
        }
        // symlink_metadata: symlinks are neither regular files nor dirs here, so they are skipped.
        let meta = entry
            .path()
            .symlink_metadata()
            .map_err(|e| format!("stat {rel}: {e}"))?;
        if meta.is_dir() {
            walk(&entry.path(), &rel, out)?;
        } else if meta.is_file() {
            let bytes = fs::read(entry.path()).map_err(|e| format!("read {rel}: {e}"))?;
            out.push(FileEntry { sha256: sha256_hex(&bytes), size: bytes.len() as u64, path: rel });
        }
    }
    Ok(())
}

pub fn read_manifest(path: &Path) -> Result<Manifest> {
    let raw = fs::read(path).map_err(|e| format!("read {}: {e}", path.display()))?;
    serde_json::from_slice(&raw).map_err(|e| format!("parse {}: {e}", path.display()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::review::testutil::{temp_dir, write_tree};

    #[test]
    fn deterministic_and_order_independent() {
        let a = temp_dir("dig-a");
        let b = temp_dir("dig-b");
        write_tree(&a, &[("b.txt", "2"), ("a/x.py", "1"), ("a.txt", "0")]);
        write_tree(&b, &[("a.txt", "0"), ("a/x.py", "1"), ("b.txt", "2")]);
        let ma = compute_manifest(&a).unwrap();
        let mb = compute_manifest(&b).unwrap();
        assert_eq!(ma, mb);
        let paths: Vec<_> = ma.files.iter().map(|f| f.path.as_str()).collect();
        // byte order: "a.txt" < "a/x.py" because '.' (0x2e) < '/' (0x2f)
        assert_eq!(paths, ["a.txt", "a/x.py", "b.txt"]);
    }

    #[test]
    fn exclusions_do_not_change_digest() {
        let a = temp_dir("dig-ex-a");
        write_tree(&a, &[("src/m.py", "x = 1\n")]);
        let before = compute_manifest(&a).unwrap().digest;
        write_tree(
            &a,
            &[
                (".git/HEAD", "ref"),
                ("src/__pycache__/m.cpython-312.pyc", "bin"),
                ("src/other.pyc", "bin"),
                (".harness/state.json", "{}"),
                (".venv/lib/x.py", ""),
                (".pytest_cache/v", ""),
                (".mypy_cache/v", ""),
                (".ruff_cache/v", ""),
                (".hypothesis/v", ""),
                ("deep/.git/config", ""),
            ],
        );
        assert_eq!(compute_manifest(&a).unwrap().digest, before);
        write_tree(&a, &[("src/m.py", "x = 2\n")]);
        assert_ne!(compute_manifest(&a).unwrap().digest, before);
    }

    #[test]
    fn known_vector() {
        // Cross-checked on the host with Python hashlib (see README).
        let a = temp_dir("dig-vec");
        write_tree(&a, &[("README.md", "hi\n"), ("src/pkg/__init__.py", ""), ("src/pkg/mod.py", "x = 1\n")]);
        let m = compute_manifest(&a).unwrap();
        assert_eq!(m.files[0].sha256, sha256_hex(b"hi\n"));
        assert_eq!(m.digest, KNOWN_VECTOR_DIGEST);
    }

    pub const KNOWN_VECTOR_DIGEST: &str =
        "6d4371bc6961510dea9a2eb385804917403a95698be77ad5bf46561b99d0daeb";
}
