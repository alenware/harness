//! Tree diff from two manifests plus the files on disk: per-file change kind,
//! line stats and a git-style unified patch for text files.

use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

use serde::Serialize;
use similar::{ChangeTag, TextDiff};

use crate::canonical::sha256_hex;
use crate::digest::Manifest;
use crate::Result;

#[derive(Serialize, Clone, Debug, PartialEq, Eq)]
pub struct FileChange {
    pub path: String,
    /// "added" | "removed" | "modified"
    pub change: String,
    pub binary: bool,
    pub lines_added: u64,
    pub lines_removed: u64,
    /// Added lines, kept for rules; not serialized.
    #[serde(skip)]
    pub added: Vec<String>,
}

#[derive(Serialize, Clone, Debug)]
pub struct DiffSummary {
    pub files: Vec<FileChange>,
    pub files_added: u64,
    pub files_removed: u64,
    pub files_modified: u64,
    pub lines_added: u64,
    pub lines_removed: u64,
    pub patch_sha256: String,
}

pub struct TreeDiff {
    pub summary: DiffSummary,
    pub patch: String,
}

fn text_of(bytes: &[u8]) -> Option<&str> {
    if bytes.contains(&0) {
        return None;
    }
    std::str::from_utf8(bytes).ok()
}

pub fn diff_trees(old_root: &Path, old: &Manifest, new_root: &Path, new: &Manifest) -> Result<TreeDiff> {
    let old_map: BTreeMap<&str, &str> = old.files.iter().map(|f| (f.path.as_str(), f.sha256.as_str())).collect();
    let new_map: BTreeMap<&str, &str> = new.files.iter().map(|f| (f.path.as_str(), f.sha256.as_str())).collect();
    let mut paths: Vec<&str> = old_map.keys().chain(new_map.keys()).copied().collect();
    paths.sort();
    paths.dedup();

    let mut files = Vec::new();
    let mut patch = String::new();
    for path in paths {
        let (o, n) = (old_map.get(path), new_map.get(path));
        let change = match (o, n) {
            (Some(a), Some(b)) if a == b => continue,
            (Some(_), Some(_)) => "modified",
            (None, Some(_)) => "added",
            (Some(_), None) => "removed",
            (None, None) => unreachable!(),
        };
        let old_bytes = if o.is_some() { read(old_root, path)? } else { Vec::new() };
        let new_bytes = if n.is_some() { read(new_root, path)? } else { Vec::new() };
        files.push(file_patch(path, change, &old_bytes, &new_bytes, &mut patch));
    }

    let count = |k: &str| files.iter().filter(|f| f.change == k).count() as u64;
    let summary = DiffSummary {
        files_added: count("added"),
        files_removed: count("removed"),
        files_modified: count("modified"),
        lines_added: files.iter().map(|f| f.lines_added).sum(),
        lines_removed: files.iter().map(|f| f.lines_removed).sum(),
        patch_sha256: sha256_hex(patch.as_bytes()),
        files,
    };
    Ok(TreeDiff { summary, patch })
}

fn read(root: &Path, rel: &str) -> Result<Vec<u8>> {
    fs::read(root.join(rel)).map_err(|e| format!("read {rel}: {e}"))
}

fn file_patch(path: &str, change: &str, old: &[u8], new: &[u8], patch: &mut String) -> FileChange {
    patch.push_str(&format!("diff --git a/{path} b/{path}\n"));
    match change {
        "added" => patch.push_str("new file mode 100644\n"),
        "removed" => patch.push_str("deleted file mode 100644\n"),
        _ => {}
    }
    let a = if change == "added" { "/dev/null".to_string() } else { format!("a/{path}") };
    let b = if change == "removed" { "/dev/null".to_string() } else { format!("b/{path}") };
    let mut fc = FileChange {
        path: path.into(),
        change: change.into(),
        binary: false,
        lines_added: 0,
        lines_removed: 0,
        added: Vec::new(),
    };
    match (text_of(old), text_of(new)) {
        (Some(ot), Some(nt)) => {
            let d = TextDiff::from_lines(ot, nt);
            for c in d.iter_all_changes() {
                match c.tag() {
                    ChangeTag::Insert => {
                        fc.lines_added += 1;
                        fc.added.push(c.value().trim_end_matches(['\n', '\r']).to_string());
                    }
                    ChangeTag::Delete => fc.lines_removed += 1,
                    ChangeTag::Equal => {}
                }
            }
            if fc.lines_added + fc.lines_removed > 0 {
                patch.push_str(&d.unified_diff().context_radius(3).header(&a, &b).to_string());
            }
        }
        _ => {
            fc.binary = true;
            patch.push_str(&format!("Binary files {a} and {b} differ\n"));
        }
    }
    fc
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::digest::compute_manifest;
    use crate::review::testutil::{temp_dir, write_tree};

    #[test]
    fn added_removed_modified_and_binary() {
        let a = temp_dir("diff-a");
        let b = temp_dir("diff-b");
        write_tree(&a, &[("keep.txt", "same\n"), ("mod.py", "x = 1\ny = 2\n"), ("gone.py", "z\n")]);
        write_tree(&b, &[("keep.txt", "same\n"), ("mod.py", "x = 1\ny = 3\nw = 4\n"), ("new.py", "n\n")]);
        std::fs::write(b.join("blob.bin"), [0u8, 1, 2]).unwrap();
        let d = diff_trees(&a, &compute_manifest(&a).unwrap(), &b, &compute_manifest(&b).unwrap()).unwrap();
        let s = &d.summary;
        let by: BTreeMap<_, _> = s.files.iter().map(|f| (f.path.as_str(), f)).collect();
        assert_eq!(by["mod.py"].change, "modified");
        assert_eq!((by["mod.py"].lines_added, by["mod.py"].lines_removed), (2, 1));
        assert_eq!(by["gone.py"].change, "removed");
        assert_eq!(by["new.py"].change, "added");
        assert!(by["blob.bin"].binary);
        assert!(!by.contains_key("keep.txt"));
        assert_eq!((s.files_added, s.files_removed, s.files_modified), (2, 1, 1));
        assert!(d.patch.contains("--- a/mod.py\n+++ b/mod.py\n"));
        assert!(d.patch.contains("-y = 2\n+y = 3\n+w = 4\n"));
        assert!(d.patch.contains("--- /dev/null\n+++ b/new.py\n"));
        assert!(d.patch.contains("Binary files /dev/null and b/blob.bin differ"));
    }
}
