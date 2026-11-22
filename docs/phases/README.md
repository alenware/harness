# Phases

The project is built in nine phases. Each phase is one pull request and can be
built by any model. A phase may start only when every phase it is preceded by is
`merged` in [STATUS.md](STATUS.md).

## Order

```mermaid
flowchart LR
    P0[0 Scaffold and contracts] --> P1[1 Gate core]
    P0 --> P2[2 Docker sandbox]
    P1 --> P3[3 Property and fuzz gates]
    P2 --> P3
    P3 --> P4[4 Tasks and trial loop]
    P4 --> P5[5 Native backend]
    P4 --> P6[6 opencode backend]
    P5 --> P7[7 Eval and report]
    P6 --> P7
    P7 --> P8[8 Ten tasks, pilot, publication]
```

| Phase | Spec | Preceded by | Can run at the same time as | Needs the human for |
|---|---|---|---|---|
| 0 Scaffold and contracts | [00](00-scaffold-and-contracts.md) | — | — | done |
| 1 Gate core | [01](01-gate-core.md) | 0 | 2 | — |
| 2 Docker sandbox | [02](02-docker-sandbox.md) | 0 | 1 | one check on Windows |
| 3 Property and fuzz gates | [03](03-property-and-fuzz-gates.md) | 1, 2 | — | — |
| 4 Tasks and trial loop | [04](04-tasks-and-trial-loop.md) | 3 | — | — |
| 5 Native backend | [05](05-native-backend.md) | 4 | 6 | one real-model run |
| 6 opencode backend | [06](06-opencode-backend.md) | 4 | 5 | the spike and one real run |
| 7 Eval and report | [07](07-eval-and-report.md) | 5, 6 | — | — |
| 8 Ten tasks, pilot, publication | [08](08-tasks-pilot-publication.md) | 7 | — | paid runs, going public |

Phases that can run at the same time touch different paths, so their PRs do not
conflict. The only shared file is `src/harness/cli.py`: each phase adds its own
subcommand function and one registration line, nothing else.

## How to use a spec

Every spec has the same sections:

- **Goal**: one sentence.
- **Preceded by**: phases that must be merged first.
- **Allowed paths**: the only paths the PR may change.
- **Spec**: what to build, with the decisions already taken.
- **Out of scope**: things that belong to another phase.
- **Acceptance**: checks that prove the phase works. `[CI]` items are commands;
  `[manual]` items need the human.
- **Prompt**: text to paste into the agent that builds the phase.

## Working with more than one model

- Any of the models can build any phase. The specs do not assume a model.
- The reviewer of a PR is a different model from its builder. Review prompt:
  [review-prompt.md](review-prompt.md).
- A builder leaves handoff notes in STATUS.md. The next builder reads them
  first. Nothing is carried in a chat.
- If two models would read a spec differently, the spec is wrong. Fix the spec
  in its own PR (it is a guarded file) before building on it.
- `[manual]` items are never claimed by an agent.
