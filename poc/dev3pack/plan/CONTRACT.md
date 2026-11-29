# Dev3pack contract (phase 0)

**Status: proposal, version 1.** Nothing here is built. This is the interface between the off-chain side (Python preparer, re-execution
command, TypeScript client) and the on-chain side (the Solana program); each builds against it without asking the other. Changes are
agreed by both humans and recorded in [issue #13](https://github.com/alenware/harness/issues/13) first. Background: [BRIEF.md](BRIEF.md).

## 1. Conventions

| Topic | Rule | Taken from |
|---|---|---|
| Account data | Anchor account: 8-byte discriminator, then the fields in Borsh, in the order listed. All integers little-endian. An enum is one `u8` (variant index). `space = 8 + INIT_SPACE` | `program/programs/harness_attest/src/lib.rs:237,357-377` |
| Digests | On chain `[u8; 32]`, the raw SHA-256 bytes. Off chain 64 lowercase hex characters | `lib.rs:341-343`, `program/client/attest.ts:15-16` |
| Gate mask | `u8`; bits `protected`=1, `tests`=2, `types`=4, `properties`=8, `fuzz`=16 | `program/crates/attest_logic/src/lib.rs:9-15` |
| Money and time | Lamports, `u64`; slots (`Clock::slot`), `u64` (open question Q4). A bounty and a bond are held in their own account, on top of its rent. Rent stays in the account (there is no close instruction) | `program/README.md:49,86-88` |

## 2. Accounts

Offsets include the discriminator. Existing names are kept where the meaning is the same. There is no dispute
account: a dispute that succeeds is written to the verdict, and one that fails leaves nothing.

### Bounty: seeds `["bounty", funder, env_digest]`, 335 bytes

| Offset | Field | Type | Meaning |
|---|---|---|---|
| 8 | `funder` | `Pubkey` | Signer of `open_bounty` (the brief's "comprador"); receives a refund |
| 40 | `amount` | `u64` | Lamports locked for the author; must be > 0 |
| 48 | `min_bond` | `u64` | Smallest bond a verdict may carry; must be > 0 |
| 56 | `window_slots` | `u64` | Length of the dispute window; must be > 0 |
| 64 | `refund_after_slot` | `u64` | No new verdict from this slot on; the funder may refund |
| 72 | `base_digest` | `[u8; 32]` | Starting workspace (§6) |
| 104 | `instruction_digest` | `[u8; 32]` | Task statement (§6) |
| 136 | `hidden_tests_digest` | `[u8; 32]` | Everything under `hidden/` (§6) |
| 168 | `properties_digest` | `[u8; 32]` | `hidden/properties` alone (§6) |
| 200 | `image_digest` | `[u8; 32]` | Gates image (§6) |
| 232 | `rule_set_digest` | `[u8; 32]` | Rule set (§4) |
| 264 | `env_digest` | `[u8; 32]` | Computed by the program from the six digests and the mask (§6) |
| 296 | `required_gates_mask` | `u8` | Gates a verdict must claim |
| 297 | `status` | `u8` | `Open`=0, `Paid`=1, `Refunded`=2 |
| 298 | `open_verdicts` | `u32` | Verdicts of this bounty in status `Open` |
| 302 | `paid_candidate` | `[u8; 32]` | Zero until paid |
| 334 | `bump` | `u8` | |

### Submission: seeds `["submission", bounty, candidate_digest]`, 138 bytes

| Offset | Field | Type | Meaning |
|---|---|---|---|
| 8 | `bounty` | `Pubkey` | The bounty account passed to `submit_candidate`; never changes. The link every later instruction checks |
| 40 | `author` | `Pubkey` | Signer of `submit_candidate`; the only account that can be paid |
| 72 | `candidate_digest` | `[u8; 32]` | Workspace tree the gates judge (§6) |
| 104 | `candidate_ref` | `[u8; 32]` | Where the executable candidate is. Depends on the variant (§7) |
| 136 | `status` | `u8` | `Submitted`=0, `Voided`=1, `Paid`=2 |
| 137 | `bump` | `u8` | |

### Verdict: seeds `["verdict", submission]`, 228 bytes

| Offset | Field | Type | Meaning |
|---|---|---|---|
| 8 | `submission` | `Pubkey` | One verdict per submission |
| 40 | `bounty` | `Pubkey` | `submission.bounty`, copied by `post_verdict` |
| 72 | `runner` | `Pubkey` | Signer of `post_verdict`; any key. The only account the bond can return to |
| 104 | `bond` | `u64` | Lamports held in this account; `>= bounty.min_bond` |
| 112 | `report_hash` | `[u8; 32]` | SHA-256 of the runner's evidence file (§6) |
| 144 | `gates_passed_mask` | `u8` | Claimed result; must include every bit of `required_gates_mask`. A "fails" claim cannot be posted: one input cannot disprove it |
| 145 | `posted_slot` | `u64` | |
| 153 | `window_end_slot` | `u64` | `posted_slot + bounty.window_slots` |
| 161 | `status` | `u8` | `Open`=0, `Final`=1, `Void`=2 |
| 162 | `challenger` | `Pubkey` | Zero unless `Void` |
| 194 | `rule_index` | `u8` | Rule that was broken; 0 unless `Void` |
| 195 | `counterexample_hash` | `[u8; 32]` | SHA-256 of the counterexample bytes (§5); zero unless `Void` |
| 227 | `bump` | `u8` | |

### Instructions and transitions

`now` is the current slot. A failed check aborts the transaction. Errors in *italics* are new; the rest exist in `lib.rs:462-492`. State machine: the only transitions
are those in the Effect column (Bounty `Open → Paid | Refunded`; Submission `Submitted → Voided | Paid`; Verdict `Open → Void | Final`). A status never goes back.
Accounts correspond when `submission.bounty == bounty` (*`WrongBounty`*) and, if a verdict is passed, `verdict.submission == submission`
and `verdict.bounty == bounty` (*`WrongSubmission`*), compared by address. Each instruction that takes these accounts checks it, even where a seed already implies it.

| Instruction | Signer | Requires | Effect |
|---|---|---|---|
| `open_bounty(amount, min_bond, window_slots, refund_after_slot, base_digest, instruction_digest, hidden_tests_digest, properties_digest, image_digest, rule_set_digest, required_gates_mask)` | funder | amounts and window > 0 (`InvalidAmount`); mask within the five gates (`InvalidMask`) | Creates the bounty `Open`, moves `amount` into it, stores `env_digest` |
| `submit_candidate(candidate_digest, candidate_ref)` | author | bounty `Open` (`BountyClosed`); `candidate_ref` valid for the variant (*`UnknownCandidate`*) | Creates the submission `Submitted` |
| `post_verdict(env_digest, gates_passed_mask, report_hash, bond)` | runner | `submission.bounty == bounty` (*`WrongBounty`*); bounty `Open`; `now < refund_after_slot` (*`BountyExpired`*); submission `Submitted` (*`SubmissionClosed`*); `env_digest == bounty.env_digest` (*`EnvMismatch`*); mask covers the required one (`PolicyNotMet`); `bond >= min_bond` (*`BondTooLow`*) | Creates the verdict `Open` with `submission`, `bounty = submission.bounty` and `runner` = signer; moves `bond` into it, `open_verdicts += 1` |
| `challenge_counterexample(counterexample: Vec<u8>)` | challenger | verdict `Open` (*`VerdictClosed`*); `now < window_end_slot` (*`WindowClosed`*); the checks of §5 | Verdict → `Void`, whole bond → challenger, submission → `Voided`, `open_verdicts -= 1`. The bounty is not touched |
| `finalize_and_pay()` | anyone | verdict, submission and bounty correspond (*`WrongSubmission`*, *`WrongBounty`*); verdict `Open`; `now >= window_end_slot` (*`WindowOpen`*); recipient is `submission.author` (`WrongAuthor`); runner account is `verdict.runner` (*`WrongRunner`*), whatever the caller passes | Verdict → `Final`, bond → `verdict.runner`, `open_verdicts -= 1`. If the bounty is `Open`: `amount` → author, bounty → `Paid`, `paid_candidate` set, submission → `Paid`. If it is already `Paid`, only the bond moves |
| `refund_bounty()` | funder | bounty `Open`; `now >= refund_after_slot` (`BountyNotExpired`); `open_verdicts == 0` (*`VerdictPending`*); `WrongFunder` | `amount` → funder, bounty → `Refunded` |

### The six scenes

| Scene | Calls | Expected |
|---|---|---|
| 1 Honest path | `open_bounty`, `submit_candidate` (oracle), `post_verdict`, wait `window_slots`, `finalize_and_pay` | Author +`amount`, runner gets `bond` back, bounty `Paid`, verdict `Final` |
| 2 The runner lies | same with planted, then `challenge_counterexample` with the bytes of §5 inside the window | Challenger +`bond`, verdict `Void`, submission `Voided`, bounty still `Open` with `amount` in it |
| 3 False dispute | `challenge_counterexample` against the oracle's verdict | Fails with *`RuleNotViolated`*. No account of the program changes. The challenger still pays the network fee |
| 4 Early claim | `finalize_and_pay` with `now < window_end_slot` | Fails with *`WindowOpen`* |
| 5 Different rules | `post_verdict` with an `env_digest` built from other tests or another image | Fails with *`EnvMismatch`*; no verdict, no bond moved |
| 6 Rule to payment | Digests of `open_bounty` come from the generated environment; scene 2 on planted; then `submit_candidate` (oracle), `post_verdict`, `finalize_and_pay` | Planted `Voided`, oracle's author paid from the same bounty |

## 3. Candidate interface

A candidate is one pure function. For `speed-limiter` (`robotics/speed-limiter/instruction.md`):

```rust
pub struct Rejected; // what the Python task reports as ValueError
pub fn limit_speed(current: i32, target: i32, max_speed: i32, max_step: i32) -> Result<i32, Rejected>;
pub fn run(input: &[u8]) -> [u8; 5]; // decode, call limit_speed, encode
```

| Topic | Rule |
|---|---|
| Units | Millimetres per second, whole numbers, negative is reverse. No fixed point: the task already uses integers |
| Integer type | `i32`, range −2 147 483 648 to 2 147 483 647. A Python value outside it cannot be encoded and so cannot be disputed in this layer |
| Input bytes | The arguments in declaration order, each `i32` little-endian, no padding: `current`, `target`, `max_speed`, `max_step` = 16 bytes (`INPUT_LEN`) |
| Output bytes | 5 bytes (`OUTPUT_LEN`): `tag: u8` then `value: i32` little-endian. `tag` 0 = a result. `tag` 1 = rejected, and `value` must be 0 |
| Overflow | Arithmetic must not wrap. Compute in `i64`: every intermediate of the reference solution fits, and a correct result fits `i32` because `abs(result) <= max_speed` |
| Purity | No accounts, no clock, no state: same input, same output. On a wrong input length `run` returns rejected (`01 00 00 00 00`) |
| Malformed output | Wrong length, or `tag` above 1, or `tag` 1 with a non-zero value: the rule functions treat it as rejected |
| Abort | A panic or running out of compute aborts the whole transaction. See open question Q1 |

## 4. Rule format

A rule says "this never happens" about the input and the output of one call. The preparer generates the rules and the program compiles
them in. Per task the preparer writes `rule_set.rs` (the Rust), `rule_set.json` (the manifest below) and `rule_set.sha256`
(`rule_set_digest`, 64 hex characters, no newline, like `evidence.sha256`). The Rust interface is the same for every task:

```rust
#[repr(u8)]
// NotApplicable: wrong input length or preconditions not met. Violated: they are met and the
// forbidden thing happened. Holds: they are met and it did not.
pub enum Outcome { NotApplicable = 0, Holds = 1, Violated = 2 }
pub type RuleFn = fn(input: &[u8], output: &[u8]) -> Outcome;
pub const INPUT_LEN: usize = 16;
pub const OUTPUT_LEN: usize = 5;
pub const RULES: &[RuleFn] = &[never_moves_away]; // position = rule_index
```

Limits on `rule_set.rs`, so a rule is cheap and cannot abort: no dependencies, allocation, loops, recursion,
`unwrap`, division or indexing that can panic. Values are widened to `i64` first; only `+`, `-`, `abs`,
comparisons and boolean operators are used. Manifest (indented here; hashed in canonical form, §6):

```json
{"version": 1, "task_id": "speed-limiter", "function": "limit_speed",
 "inputs": [["current", "i32"], ["target", "i32"], ["max_speed", "i32"], ["max_step", "i32"]],
 "output": "result_i32", "input_len": 16, "output_len": 5,
 "rules": [{"index": 0, "id": "never-moves-away", "fn": "never_moves_away", "never": "the command moves away from the target"}],
 "source_sha256": "<sha256 of the bytes of rule_set.rs>"}
```

Binding: `rule_set_digest = sha256(canonical rule_set.json)` goes into the bounty, and the program keeps a
compiled-in table `rule_set_digest → RULES`. A rule is named by `rule_index` inside the rule set of its bounty.
`rule_set.rs` is UTF-8, LF line endings, no BOM, so `source_sha256` is the same on every machine. Whoever
builds the program is trusted to compile the file that matches; a program test must recompute both hashes.

### Worked example: rule 0, `never-moves-away`

Same check as `test_robot_never_moves_away_from_the_target` in `robotics/speed-limiter/hidden/properties/test_props.py:24-35`.
A rejected or malformed output on a valid input also breaks it (in Python, an exception fails the test). `decode_input` gives
four `i64` values, or `None` unless `input` is 16 bytes; `decode_result` gives `None` unless `output` is `00` and an `i32`.

```rust
pub fn never_moves_away(input: &[u8], output: &[u8]) -> Outcome {
    let Some([current, target, max_speed, max_step]) = decode_input(input) else { return Outcome::NotApplicable };
    if max_speed <= 0 || max_step <= 0 || current.abs() > max_speed { return Outcome::NotApplicable; }
    let Some(result) = decode_result(output) else { return Outcome::Violated };
    let away = (target <= current && result > current) || (target >= current && result < current);
    if away { Outcome::Violated } else { Outcome::Holds }
}
```

## 5. Counterexample encoding

The content of the `counterexample` argument (Borsh puts its own 4-byte little-endian length in front of it).

| Offset | Size | Field | Value |
|---|---|---|---|
| 0 | 1 | `version` | `0x01` |
| 1 | 1 | `rule_index` | `u8`, position in `RULES` |
| 2 | 2 | `input_len` | `u16` little-endian; must equal `INPUT_LEN` of the rule set |
| 4 | `input_len` | `input` | The candidate input bytes of §3 |

Maximum length 68 bytes (`input_len <= 64`); for `speed-limiter` always 20. The known input `current=0, target=-2, max_speed=1, max_step=1` against rule 0:

```
01 00 1000 00000000 feffffff 01000000 01000000
hex:    0100100000000000feffffff0100000001000000
sha256: caa2a6af648e9ce84b0bb70fae0ed0945c8a29229bd81e48357a2295785a0432
planted returns 00 01000000 (1):  Violated, asked to reverse and moved forward
oracle  returns 00 ffffffff (-1): Holds
```

The dispute succeeds only if every check below passes, in this order. If one fails (scene 3) the transaction aborts: no lamports move between bounty,
verdict, runner, author and challenger and no account data changes. The network still charges the fee of the failed transaction to its payer.

| # | Check | Error if not |
|---|---|---|
| 1 | Verdict `Open`, `now < window_end_slot`, and verdict, submission and bounty correspond (§2) | *`VerdictClosed`*, *`WindowClosed`*, *`WrongSubmission`*, *`WrongBounty`* |
| 2 | `version == 1`, total length `== 4 + input_len`, `input_len == INPUT_LEN` | *`BadCounterexample`* |
| 3 | `bounty.rule_set_digest` is in the compiled table and `rule_index` is inside `RULES` | *`UnknownRule`* |
| 4 | The candidate of `submission.candidate_ref` is the one that runs (§7) | `CandidateMismatch` |
| 5 | `output = run(input)`; `RULES[rule_index](input, output)` is not `NotApplicable` | *`PreconditionFailed`* |
| 6 | That outcome is `Violated` | *`RuleNotViolated`* |

## 6. Digests

| Digest | Input | Canonical form | Reused from |
|---|---|---|---|
| Tree digest | A directory | Regular files only, symlinks skipped. Skip paths with a component `.harness`, `.git`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.hypothesis` or `.venv`, and `*.pyc`. Relative POSIX paths in UTF-8, sorted by bytes. Hash `path + "\0" + sha256_hex(file) + "\n"` for each, in order | `snapshot/candidate_snapshot.py:3-9`, `review/src/digest.rs:1-3,13-22` |
| Canonical JSON | A JSON value | Keys sorted, separators `,` and `:`, raw UTF-8, no trailing newline, no floats: `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` | `review/src/canonical.rs:1-5` |
| `base_digest` | Workspace before the agent edits it | Tree digest | `base_digest` in `bindings/round-N.json` |
| `candidate_digest` | Workspace the gates judged | Tree digest | `candidate_digest` in the same file |
| `instruction_digest` | `instruction.md` | Raw file bytes | new |
| `hidden_tests_digest` | The task's `hidden/` directory (tests, properties and fuzz) | Tree digest | `snapshot/candidate_snapshot.py:225` |
| `properties_digest` | `hidden/properties`. Already inside `hidden_tests_digest`; separate so it can be published on its own | Tree digest | new |
| `image_digest` | The string `name@id` of the gates image | UTF-8 bytes of the string | `review/README.md:118-119` |
| `rule_set_digest` | `rule_set.json` | Canonical JSON | new (§4) |
| `report_hash` | `evidence.json` | Raw file bytes | `review/README.md:114-116` |
| `env_digest` | See below | Raw bytes, 207 in total | new |

`env_digest = sha256("harness-env-v1" ‖ base_digest ‖ instruction_digest ‖ hidden_tests_digest ‖ properties_digest ‖
image_digest ‖ rule_set_digest ‖ required_gates_mask)`: 14 ASCII bytes, six times 32 bytes, one byte.

## 7. What differs between the two variants

**Chosen: CPI, provisionally.** The phase 0 measurement ([#18](https://github.com/alenware/harness/pull/18)) gave about 2,530 CU for a minimal CPI dispute, 1.27% of 200,000; it is re-measured on the full `challenge_counterexample` in phase 1. Sections 3, 4 and 5 and all layouts are the same in both.

| Topic | Candidate as a separate program (CPI) | Candidate compiled into the escrow program |
|---|---|---|
| `candidate_ref` | Program id of the candidate program | 32 zero bytes; the program finds the candidate by `candidate_digest` in a compiled-in table |
| Check in `submit_candidate` | The account is executable and can no longer be upgraded | `candidate_digest` is in the table |
| How `run` is called | One CPI with no accounts; instruction data is the input bytes, with no discriminator | Direct function call |
| How the output comes back | Return data: set by that program id, exactly `OUTPUT_LEN` bytes. Missing or set by another program counts as malformed output | Return value |
| Extra account in `challenge_counterexample` | The candidate program, with address `== candidate_ref` | None |

## 8. Open questions

| # | Question | Proposed default |
|---|---|---|
| Q1 | A candidate that panics or burns all the compute on one input aborts the transaction, so that input cannot be used in a dispute. An author could do this on purpose | Accept it for the hackathon and say so. Such a candidate must be caught off-chain by the gates; the second layer (re-run and jury) is the real answer |
| Q2 | The gates judge a Python workspace (`candidate_digest`); the dispute runs a Rust port. Nothing proves they are the same code, and a runner can lose its bond on a port that differs from what it tested | The author vouches for both by signing the submission. The re-execution command must also run the Rust candidate on its inputs before the runner posts a bond |
| Q3 | `harness-gates:local` is built on each machine, so its image id differs between honest runners and scene 5 would reject them | Publish one build and use its id everywhere. `image_digest` stays `sha256("name@id")` |
| Q4 | Slots or unix time for the window and the refund. The existing bounty uses unix time (`lib.rs:365`) | Slots: exact and easy to advance in LiteSVM. On devnet a slot is about 0.4 s |
| Q5 | The redesign plan keeps a `Policy` account with the bond and the window (`rediseno.html`, "Qué cambia") | Put both in the bounty and use no policy in this flow, since any key can be a runner. What happens to the old instructions is the program owner's call |
| Q6 | Anyone can register a candidate digest first and become its author | First submitter wins. Commit and reveal is later work |
| Q7 | Which `speed-limiter` properties become rules. Only `never-moves-away` is needed for the scenes | Version 1 of the rule set has that one rule. Adding a rule changes `rule_set_digest`, never the format |
