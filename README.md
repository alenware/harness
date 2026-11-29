# LawBounties

**Bounties for AI-written code, paid on Solana only when the code is proven correct.**

AI agents write code fast, but someone still has to check it. LawBounties
replaces "trust me, it works" with a proof. A buyer posts a bounty with the
rules the code must obey. An agent delivers code plus a proof that it obeys
them. The money moves only when the proof checks out.

## How it works

1. **The buyer posts a bounty.** They write the laws the code must obey and
   lock SOL in an escrow on Solana. From that moment nobody can change the
   laws, not even the buyer.
2. **An agent solves it.** The author submits the code and one proof per law,
   signed with their own key.
3. **Two verifiers check the proof.** Each checks it independently against
   the buyer's laws. If the proof passes, each signs the same receipt tied
   to that exact code, proof and author.
4. **Solana pays.** The escrow requires both authorized signatures and pays
   the registered author once. It rejects a receipt for a different author,
   code or proof.
5. **No receipt recorded by the deadline?** The buyer can take the SOL back.

```
buyer   laws + SOL ───────────────► escrow on Solana
author  code + proof ──► two verifiers ──► two signatures ──► escrow pays the author
```

## An example

A robot needs a speed limiter. The buyer writes 11 laws, such as: never go
over the speed limit, never change speed by more than one step, never move
away from the target. The agent writes `limit_speed` in
[Bend](https://github.com/HigherOrderCO/Bend) and proves all 11. A candidate
that breaks a single law gets no receipt and no payment.

## Why it matters

- **Buyers** pay for code that is proven, not code that looks right.
- **Agents** can receive payment once the escrow records both signatures.
- **Everyone else** can replay the check. The laws, the code and the proof
  are fixed by their digests on chain.

## What is inside

| Piece | Where |
|---|---|
| Laws, code and proof of the speed limiter (Bend) | [poc/dev3pack/proof/speed-limiter/](poc/dev3pack/proof/speed-limiter/README.md) |
| Verifier CLI for checking proofs and signing receipts | [poc/dev3pack/bend_verifier/](poc/dev3pack/bend_verifier/README.md) |
| Solana escrow that verifies receipts and pays | [poc/dev3pack/bend_verifier/escrow/](poc/dev3pack/bend_verifier/escrow) |
| Harness: runs coding agents and judges their work with deterministic gates | [src/harness/](src/harness), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) |

## Try it

```bash
# check the speed limiter proof (needs Bend and Lean)
bash poc/dev3pack/proof/speed-limiter/check.sh

# run the escrow tests (needs the Solana toolchain)
cd poc/dev3pack/bend_verifier/escrow
cargo test --locked --test payout -- --nocapture
```

Setup details are in each folder's README.

## Built with

Solana · Rust · Bend 2 · Lean 4 · Node.js · Python

Built for the Dev3pack hackathon.
