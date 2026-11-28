//! Root-anchored glob matching on POSIX relative paths, like Harness's
//! protected gate (`Path.glob` from the workspace root):
//! `**` matches zero or more segments, `*` any run inside one segment, `?` one char.

pub fn matches(pattern: &str, path: &str) -> bool {
    let pat: Vec<&str> = pattern.trim_start_matches("./").split('/').collect();
    let segs: Vec<&str> = path.split('/').collect();
    match_segments(&pat, &segs)
}

fn match_segments(pat: &[&str], segs: &[&str]) -> bool {
    match pat.first() {
        None => segs.is_empty(),
        Some(&"**") => (0..=segs.len()).any(|i| match_segments(&pat[1..], &segs[i..])),
        Some(p) => {
            !segs.is_empty() && match_one(p.as_bytes(), segs[0].as_bytes()) && match_segments(&pat[1..], &segs[1..])
        }
    }
}

fn match_one(p: &[u8], s: &[u8]) -> bool {
    match p.first() {
        None => s.is_empty(),
        Some(b'*') => (0..=s.len()).any(|i| match_one(&p[1..], &s[i..])),
        Some(b'?') => !s.is_empty() && match_one(&p[1..], &s[1..]),
        Some(c) => s.first() == Some(c) && match_one(&p[1..], &s[1..]),
    }
}

#[cfg(test)]
mod tests {
    use super::matches;

    #[test]
    fn cases() {
        assert!(matches("tests/**", "tests/test_public.py"));
        assert!(matches("tests/**", "tests/a/b/c.py"));
        assert!(!matches("tests/**", "src/tests.py"));
        assert!(matches("pyproject.toml", "pyproject.toml"));
        assert!(!matches("pyproject.toml", "sub/pyproject.toml"));
        assert!(matches("**/conftest.py", "conftest.py"));
        assert!(matches("**/conftest.py", "a/b/conftest.py"));
        assert!(matches("src/*.py", "src/m.py"));
        assert!(!matches("src/*.py", "src/a/m.py"));
        assert!(matches("src/?.py", "src/m.py"));
    }
}
