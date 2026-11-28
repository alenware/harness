"""Digest tests: no Docker, no network.

Run with: uv run pytest poc/dev3pack/snapshot
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from candidate_snapshot import (
    SnapshotRecorder,
    build_manifest,
    take_snapshot,
    tree_digest,
    write_bindings,
)

from harness.contracts import GateResult, Status, Task, Verdict
from harness.records import write_verdict

GOLDEN = json.loads((Path(__file__).parent / "golden.json").read_text(encoding="utf-8"))


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root.joinpath(*rel.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))


class DigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _tree(self, name: str, files: dict[str, str]) -> Path:
        root = self.tmp / name
        root.mkdir()
        _write_tree(root, files)
        return root

    def test_golden_vector(self) -> None:
        root = self._tree("golden", {**GOLDEN["included"], **GOLDEN["excluded"]})
        manifest = build_manifest(root)
        self.assertEqual(manifest.digest, GOLDEN["digest"])
        self.assertEqual(manifest.to_dict()["files"], GOLDEN["files"])

    def test_golden_vector_matches_spec_computed_by_hand(self) -> None:
        # Recompute from the JSON alone, without walking a tree.
        digest = hashlib.sha256()
        for path, content in sorted(GOLDEN["included"].items(), key=lambda kv: kv[0].encode()):
            file_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            digest.update(f"{path}\0{file_hash}\n".encode())
        self.assertEqual(digest.hexdigest(), GOLDEN["digest"])

    def test_deterministic_across_copies(self) -> None:
        one = self._tree("one", GOLDEN["included"])
        two = self._tree("two", dict(reversed(list(GOLDEN["included"].items()))))
        self.assertEqual(tree_digest(one), tree_digest(one))
        self.assertEqual(tree_digest(one), tree_digest(two))

    def test_excluded_paths_do_not_count(self) -> None:
        clean = self._tree("clean", GOLDEN["included"])
        dirty = self._tree("dirty", {**GOLDEN["included"], **GOLDEN["excluded"]})
        self.assertEqual(tree_digest(clean), tree_digest(dirty))
        paths = [f.path for f in build_manifest(dirty).files]
        self.assertEqual(sorted(paths), sorted(GOLDEN["included"]))

    def test_empty_directories_do_not_count(self) -> None:
        root = self._tree("empty", {"a.txt": "a"})
        before = tree_digest(root)
        (root / "empty" / "nested").mkdir(parents=True)
        self.assertEqual(tree_digest(root), before)

    def test_one_byte_change(self) -> None:
        root = self._tree("byte", {"src/x.py": "x = 1\n"})
        before = tree_digest(root)
        (root / "src" / "x.py").write_bytes(b"x = 2\n")
        self.assertNotEqual(tree_digest(root), before)

    def test_newlines_are_not_normalised(self) -> None:
        lf = self._tree("lf", {"x.txt": "a\nb\n"})
        crlf = self._tree("crlf", {"x.txt": "a\r\nb\r\n"})
        self.assertNotEqual(tree_digest(lf), tree_digest(crlf))

    def test_rename(self) -> None:
        root = self._tree("rename", {"src/a.py": "same\n"})
        before = tree_digest(root)
        (root / "src" / "a.py").rename(root / "src" / "b.py")
        self.assertNotEqual(tree_digest(root), before)

    def test_snapshot_copies_only_included_files(self) -> None:
        source = self._tree("source", {**GOLDEN["included"], **GOLDEN["excluded"]})
        manifest = take_snapshot(source, self.tmp / "snap")
        self.assertEqual(manifest.digest, GOLDEN["digest"])
        copied = sorted(
            p.relative_to(self.tmp / "snap" / "tree").as_posix()
            for p in (self.tmp / "snap" / "tree").rglob("*")
            if p.is_file()
        )
        self.assertEqual(copied, sorted(GOLDEN["included"]))
        written = json.loads((self.tmp / "snap" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(written, {"version": 1, **manifest.to_dict()})

    def test_bindings_tie_digest_to_verdict_bytes(self) -> None:
        task_root = self.tmp / "task"
        _write_tree(task_root, {"hidden/tests/test_h.py": "def test(): pass\n"})
        workspace = self._tree("ws", {"src/m.py": "v = 1\n"})
        out = self.tmp / "out"
        recorder = SnapshotRecorder(out)
        recorder.snapshot_base(workspace)
        recorder.snapshot_round(workspace)
        verdict = Verdict(results=(GateResult(gate="tests", status=Status.PASS, summary="ok"),))
        verdict_path = write_verdict(verdict, out / "gates" / "round-1.json")
        task = Task(id="t", root=task_root, instruction="")

        (binding,) = write_bindings(recorder, task, {"name": "img"})

        self.assertEqual(binding["candidate_digest"], tree_digest(workspace))
        self.assertEqual(binding["base_digest"], tree_digest(workspace))
        self.assertEqual(
            binding["verdict_sha256"], hashlib.sha256(verdict_path.read_bytes()).hexdigest()
        )
        self.assertEqual(binding["hidden_tests_digest"], tree_digest(task_root / "hidden"))
        self.assertEqual(binding["gates"], [{"gate": "tests", "status": "pass"}])
        on_disk = json.loads((out / "bindings" / "round-1.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk, binding)


if __name__ == "__main__":
    unittest.main()
