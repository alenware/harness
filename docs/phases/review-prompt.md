# Review prompt

Paste this into a model that did **not** build the phase. Replace `<N>` and `<PR>`.

```text
You are reviewing pull request <PR> of the repository `harness`. It implements
phase <N>. You did not write it. Your job is to find out whether the phase is
really done, not to agree with the author.

Read AGENTS.md, docs/ARCHITECTURE.md, the spec docs/phases/<N>-*.md and
src/harness/contracts.py. Then check out the PR branch.

Do this, in order:

1. Run the five commands under "Commands" in AGENTS.md. Report each result.
2. For every item under "Acceptance" in the spec, run the check yourself and
   record pass or fail with the output. Do not accept the author's claim as
   evidence. Mark [manual] items as "pending, human".
3. List the files the PR changes. Flag any file outside the spec's "Allowed
   paths" and any guarded file.
4. Look for checks that were weakened: `type: ignore`, `noqa`, `skip`, `xfail`,
   deleted or loosened tests, lowered thresholds, broad `except`. Each one needs
   a stated reason.
5. Read the tests. For each acceptance item, say whether a test would fail if
   the feature were broken. Name any test that cannot fail.
6. Try to break it: three inputs or situations the author probably did not
   consider (empty input, timeout, Windows paths, a hidden-test leak into
   feedback, a file outside the workspace). Report what happened.

Write findings as a list. Start each with [blocker], [should-fix] or [note],
give the file and line, and say how you checked. End with one line:
`verdict: approve` or `verdict: changes needed`. Do not fix the code yourself.
```
