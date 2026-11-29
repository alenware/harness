# Single-signer Bend verifier

The buyer publishes the bounty policy. The author signs the digests of their code and proof against that policy. BendTT checks the exact files. The authorized verifier signs a receipt only after the checker accepts. This component is the proof-gated Dev3pack path in the Harness repository. The shared contract is under discussion after [PR #22](https://github.com/alenware/harness/pull/22) reverted [PR #16](https://github.com/alenware/harness/pull/16).

## Replay without keys

Use Node.js and the checker and BendTT kernel selected by the buyer. Obtain `bounty-policy.json`, or its expected policy digest, directly from the buyer or the funding record. The policy fixes the network, program, bounty ID, laws, checker, and authorized Ed25519 public key. A delivery exported by `demo.mjs` contains `bundle/submission.json` and four exact source files. Keep the files in their original encoding.

The four files are `CANDIDATE.bend`, `PROOF.bend`, `LAWS.bend`, and exactly one specification module named `DOMAIN.bend` or `SPEC.bend`. Imports must use the selected module's actual filename. The buyer's laws digest binds that filename and its bytes along with `LAWS.bend`.

```sh
node verify.mjs replay --policy replay/bounty-policy.json --bundle replay/bundle \
  --receipt replay/receipt.json --bend /path/to/bend/bin/bend --bendtt /path/to/bendtt
```

The replay checks the signed delivery, enforces the policy digests, runs `PROOF.bend --verdict`, and checks the receipt when supplied. It prints the same policy and submission digests and `ALL PROOFS CHECK`. To issue a receipt, replace `replay` with `attest` and `--receipt` with `--signer /secure/path/to/ed25519.pem`. The key must correspond to the buyer’s authorized public key. The author can create `submission.json` with `signSubmission(policy, artifacts, privateKey)` in `protocol.mjs`.

Toolchain policies pin the actual bytes, including the Bend executable or Bun and its Bend source files, Base, and the compiled kernel. To replay the Windows evidence, use Bun 1.4.4 with the original Bend v2.0.40 source plus `windows-import-paths.patch`. Supply `--bend /path/to/bun.exe --bend-entry /path/to/bend2/main.ts --bendtt /path/to/bendtt.exe` and use the checked kernel built from the official same-tag `bendtt.lean` with Lean 4.34.0. Match the policy's checker digest. A Linux binary is suitable for a new policy that commits to that Linux toolchain.

Execute submissions from external authors in a worker isolated from credentials and the network. The CLI limits artifact size, admits the fixed four-file import graph, stages a private copy, bounds checker output and time, and avoids giving the checker the private signing key. The CLI itself provides file and import validation. Host process isolation is an operator responsibility.

## Local acceptance

From this directory, run the verifier controls with no JavaScript package install.

```sh
node --test checker.test.mjs protocol.test.mjs
```

Build the isolated escrow with Agave 3.1.10 and platform-tools v1.52. Its simulation address is distinct from the shared Harness escrow. Use the audited isolated `Cargo.lock`.

```sh
cd escrow
cargo build-sbf --manifest-path Cargo.toml --tools-version v1.52 --sbf-out-dir target/deploy -- --locked
cargo test --locked --test payout -- --nocapture
```

Then run `demo.mjs` from this component with `--out` pointing to a new directory, the same checker options as replay, and `--litesvm-test` pointing to the `payout` executable printed by Cargo. It creates an ephemeral author and verifier, attests a real proof, and runs the public replay twice in separate processes. It rejects changed bytes with the old signature and rejects a newly signed mutated candidate with the old proof. It submits both candidates to the same simulated bounty using the same author. LiteSVM authenticates the authorized verifier's transaction and checks the exact delivery fields before one payment. The detached JSON receipt is for independent verification. The demo sends ephemeral test seeds through a pipe to the test process and writes only public evidence.
