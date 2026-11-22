## Phase

<!-- Number and name, with a link to the spec in docs/phases/. One phase per pull request. -->

## Report

```
goal:        one sentence, from the spec
acceptance:  each acceptance item: pass / fail / pending-manual, with the evidence
claim:       what is true now, and how you checked it
deviations:  what you did differently from the spec, and why (or "none")
model:       the model and tool that built this
```

## Evidence

<!-- Paste the output of the five commands from AGENTS.md and of each [CI] acceptance check. -->

## Checklist

- [ ] Only paths under "Allowed paths" of the spec are changed
- [ ] No guarded file is changed (or the reason is given above and a human is asked for the label)
- [ ] No check was weakened (`type: ignore`, `noqa`, `skip`, `xfail`, threshold), or each one is listed under deviations
- [ ] `docs/phases/STATUS.md` is updated, with handoff notes
- [ ] `[manual]` items are listed as pending, not claimed
- [ ] Reviewed by a different model from the builder: <!-- which one -->
