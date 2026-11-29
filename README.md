# LawBounties (built on harness)

LawBounties is our entry to the Dev3pack hackathon. It is a bounty system for
code written by AI agents. A buyer locks SOL in a Solana escrow together with
the laws the code must obey. An author (usually an agent) submits code and a
proof that the code obeys those laws. A verifier checks the proof and signs a
receipt. The Solana program checks that receipt and pays the author. Nobody has
to trust the author's word that the code works: the laws are fixed before the
work starts, and the payout depends on a check anyone can replay.

Underneath is `harness`, a Python tool that gives a coding agent a task and
judges the result with deterministic checks instead of a model's opinion.

## How it works

1. The buyer writes the laws (`SPEC.bend`, `LAWS.bend`) and a bounty policy.
   The policy fixes the network, program, bounty ID, laws, checker and the
   verifier's Ed25519 public key.
2. The buyer opens the bounty on Solana with the policy digest, the laws and
   checker digests, the verifier key and a deadline slot. The SOL sits in the
   escrow account.
3. The author writes `CANDIDATE.bend` (the code) and `PROOF.bend` (one proof
   per law), signs the digests of both, and submits on Solana.
4. The verifier runs `bend PROOF.bend --verdict` on the exact files. Only if
   the checker accepts does it sign a receipt. The receipt is bound to the
   program, funder, bounty, policy, author, laws, checker, candidate, proof and
   deadline.
5. A relayer sends the receipt to the program through Solana's native Ed25519
   instruction. The program rebuilds the signed message from its own accounts,
   so a receipt for another author or another proof is rejected.
6. `finalize_and_pay` pays the recorded author once. If no receipt is accepted
   before the deadline, only the funder can take a refund, once.

```
buyer: laws + policy + SOL ──► escrow (Solana)
author: code + proof ──► verifier (Bend checker) ──► signed receipt
relayer: receipt ──► escrow checks Ed25519 signature ──► pays author
                     (no receipt by deadline ──► refund to buyer)
```

The worked example is a speed limiter for a robot: `limit_speed`, written in
Bend 2, with proofs of 11 laws (stay within the speed limit, change by at most
one step, never move away from the target, pick the closest allowed value,
reject invalid input). Wrong candidates in `cases/` are included and must fail.

### The harness underneath

For ordinary Python tasks, `harness` runs an agent (a native Python loop or
[opencode](https://opencode.ai)) on a copy of a repository and then runs five
gates in order, stopping at the first failure: protected files untouched,
hidden tests, type check, Hypothesis properties, coverage-guided fuzzing. A
failed gate sends the agent a small counterexample and it tries again.

```
task ──► agent (native loop | opencode) ──► edited workspace ──► gates ──► verdict
             ▲                                                     │
             └──────── counterexample, up to N rounds ◄────────────┘
```

## What is in the repo

| Path | Contents |
|---|---|
| [poc/dev3pack/proof/speed-limiter/](poc/dev3pack/proof/speed-limiter/README.md) | The speed limiter in Bend 2: spec, laws, candidate, proof, failing cases, `check.sh` |
| [poc/dev3pack/bend_verifier/](poc/dev3pack/bend_verifier/README.md) | Verifier in Node.js: signed submissions, checker run, receipt signing and replay (`verify.mjs`, `protocol.mjs`, `checker.mjs`, `demo.mjs`) |
| [poc/dev3pack/bend_verifier/escrow/](poc/dev3pack/bend_verifier/escrow) | Solana escrow that verifies author-bound Ed25519 receipts, with LiteSVM tests |
| [poc/dev3pack/program/](poc/dev3pack/program/README.md) | Earlier Solana program `harness_attest` (Anchor): policy, attestation, approvals and bounty for harness gate results, plus a TypeScript client |
| [poc/dev3pack/plan/BRIEF.md](poc/dev3pack/plan/BRIEF.md) | Redesign brief and plan |
| [poc/dev3pack/deck/](poc/dev3pack/deck), [pitch/](poc/dev3pack/pitch), [prototype/](poc/dev3pack/prototype) | Pitch deck and static HTML pages for the presentation |
| [src/harness/](src/harness) | The harness: gates (`gates/pipeline.py`), backends, trial loop, CLI |
| [tasks/](tasks) | Harness tasks (`01-truncate-utf8`, `02-rle-codec`, `03-query-string`) |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Design of the harness |
| [docs/phases/](docs/phases/README.md) | Build phases and their status |

## How to run the tests

Harness (needs [uv](https://docs.astral.sh/uv/); Docker for the docker-marked tests):

```bash
uv sync
uv run pytest -m "not docker"
```

Bend proof of the speed limiter (needs Bend 2.0.40 and Lean 4.34.0 on PATH;
Linux, macOS or WSL):

```bash
bash poc/dev3pack/proof/speed-limiter/check.sh
```

Verifier and escrow (Node.js; Agave 3.1.10 and platform-tools v1.52 for the
escrow), from `poc/dev3pack/bend_verifier/`:

```bash
node --test checker.test.mjs protocol.test.mjs
cd escrow
cargo build-sbf --manifest-path Cargo.toml --tools-version v1.52 --sbf-out-dir target/deploy -- --locked
cargo test --locked --test payout -- --nocapture
```

The `harness_attest` program builds and tests in Docker; the commands are in
[poc/dev3pack/program/README.md](poc/dev3pack/program/README.md).

## Status and limits

- Nothing is deployed to devnet. Both Solana programs run only in local
  LiteSVM tests. The program ID in `harness_attest` is a placeholder.
- The pieces are not wired together end to end. `demo.mjs` runs Bend, signs a
  receipt and drives the escrow's LiteSVM test on one machine, but it uses
  ephemeral test keys and no sandbox, so it is for trusted local fixtures only.
- The harness gates do not feed the Bend escrow. The two use different checks
  (Python gates versus a Bend proof).
- The web pages in `poc/dev3pack/prototype/` and `pitch/` are static. They do
  not connect to Solana or the verifier, so they show no live results. The
  front end in the submission screenshots is a prototype of this kind.
- The verifier's sandbox for untrusted submissions (Bubblewrap) is Linux only.
- The shared interface between the off-chain and on-chain parts is still under
  discussion after PR #22 reverted PR #16.
- Harness phases 0 to 6 are merged; phases 7 (eval and report) and 8 (ten
  tasks and pilot) have not started. See
  [docs/phases/STATUS.md](docs/phases/STATUS.md).

## Docs

- [Verifier and receipt format](poc/dev3pack/bend_verifier/README.md)
- [Speed limiter proof](poc/dev3pack/proof/speed-limiter/README.md)
- [harness_attest program](poc/dev3pack/program/README.md)
- [Harness architecture](docs/ARCHITECTURE.md), [CI](docs/CI.md), [rules for contributors](AGENTS.md)
