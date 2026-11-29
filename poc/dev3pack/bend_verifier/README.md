# Two-verifier Bend escrow

The buyer publishes the bounty policy. The author signs the digests of their code and proof against that policy. Two authorized verifiers independently check the exact files with BendTT and sign the same receipt message. A relayer can register both signatures using only public data.

## Replay without keys

Use Node.js and the checker and BendTT kernel selected by the buyer. Obtain `bounty-policy.json`, or its expected digest, from the buyer or funding record. The policy fixes the network, program, bounty ID, laws, checker, two distinct Ed25519 keys in `verifiers`, and `threshold: 2`. A delivery exported by `demo.mjs` contains `bundle/submission.json` and four exact source files. Keep the files in their original encoding.

The four files are `CANDIDATE.bend`, `PROOF.bend`, `LAWS.bend`, and exactly one specification module named `DOMAIN.bend` or `SPEC.bend`. Imports must use the selected module's actual filename. The buyer's laws digest binds that filename and its bytes along with `LAWS.bend`.

```sh
node verify.mjs replay --policy replay/bounty-policy.json --bundle replay/bundle \
  --receipt replay/receipt.json --receipt replay/receipt-2.json \
  --bend /path/to/bend/bin/bend --bendtt /path/to/bendtt \
  --bubblewrap /usr/bin/bwrap
```

Replay checks the signed delivery, enforces the policy digests and runs `PROOF.bend --verdict`. With two `--receipt` flags, it also verifies both signatures over that delivery and requires two distinct authorized keys. Pass the files in either order or omit both flags for proof-only replay. It prints the policy and submission digests, the Borsh message in base64, and `ALL PROOFS CHECK`. For untrusted artifacts use `--bubblewrap /usr/bin/bwrap` on Linux. To issue a receipt, use `attest` with `--bubblewrap /usr/bin/bwrap --signer /secure/path/to/ed25519.pem` in place of the receipt flags. The CLI loads that key only after the checker passes. The author can create `submission.json` with `signSubmission(policy, artifacts, privateKey)` in `protocol.mjs`.

The checker digest pins the launcher, Base, Bend source files when using Bun, the kernel, the wrapper modules and the verdict command arguments. To replay the trusted Windows evidence, use Bun 1.4.4 with the original Bend v2.0.40 source plus `windows-import-paths.patch`. Use `--trusted-local-fixtures` in place of `--bubblewrap` with `--bend /path/to/bun.exe --bend-entry /path/to/bend2/main.ts --bendtt /path/to/bendtt.exe` and the kernel built from the official same-tag `bendtt.lean` with Lean 4.34.0. The trust flag is available only for replay. A new policy can commit to a Linux toolchain. Use the earlier commit for archived v1 policies and receipts.

The Linux Bubblewrap path uses separate namespaces and an empty filesystem root with read-only toolchain and system library mounts. It mounts the staged submission and a temporary home. Use a trusted, dedicated toolchain directory and a host with unprivileged user namespaces enabled. The CLI bounds input size, checker time and output.

The checker digest includes `verify.mjs`. To replay a policy issued with an earlier checker, use the pinned revision that matches that policy's digest.

## Solana receipt v2

The buyer opens the bounty with the policy digest, laws and checker digests, two distinct verifier keys, threshold 2 and a future `deadline_slot`. The policy digest uses the domain `dev3pack/bend-policy/2of2` and binds the ordered two-key array and the numeric threshold. The author signs `submit` on Solana as well as the off-chain manifest. The submission PDA includes both candidate and proof digests, allowing a revised proof before the deadline.

The signed message is the ASCII prefix `dev3pack/bend-receipt/v2` followed by a fixed-width Borsh struct. In order it contains the program ID, funder public key, bounty ID, policy digest, author public key, laws digest, checker digest, candidate digest, proof digest, and an unsigned 64-bit little-endian deadline slot. Keys and digests occupy 32 bytes each. The program reconstructs these bytes from its accounts.

Each JSON receipt carries its verifier key and signature. The relayer places a native Ed25519 instruction immediately before `record_verification` with a two-offset header, two public-key/signature pairs and one shared 320-byte message. The escrow accepts either signer order and requires both authorized keys. Any relayer can then call `finalize_and_pay` to pay the recorded author once. At expiry, the funder can refund an unverified bounty and a recorded winner can still claim. For archived single-verifier policies and receipts, use the PR #24 revision.

## Local acceptance

From this directory, run the verifier controls with no JavaScript package install.

```sh
node --test checker.test.mjs protocol.test.mjs
```

Build the isolated escrow with Agave 3.1.10 and platform-tools v1.52. Its simulation address is distinct from the shared Harness escrow. Use the audited isolated `Cargo.lock`.

The LiteSVM dev dependency enables the native Agave precompiles. On Windows MSVC, OpenSSL builds from the locked source and needs a Windows-native Perl. Set `OPENSSL_SRC_PERL` to its executable if the default Perl on PATH is the copy bundled with Git.

```sh
cd escrow
cargo build-sbf --manifest-path Cargo.toml --tools-version v1.52 --sbf-out-dir target/deploy -- --locked
cargo test --locked --test payout -- --nocapture
```

**Trusted local fixtures only.** `demo.mjs` runs Bend and signs receipts without a sandbox, using ephemeral test keys. Use `verify.mjs attest` with Bubblewrap to sign receipts for submissions from external authors.

Run `demo.mjs` with a new `--out` directory, the same toolchain options as replay, and `--litesvm-test` pointing to the `payout` executable. Use `--fixtures DIR --rejected-candidate FILE` to test the exact #23 submission and its alternate candidate. The LiteSVM process gets the signature and message while the verifier's private key stays in the JavaScript process. It uses the native Solana Ed25519 precompile to register the receipt with a distinct fee payer and checks payout, rejection of another author or proof, and replays. Separate tests cover expiry and the buyer's refund.

## Desplegado en Solana devnet

| Qué | Dirección |
|---|---|
| Programa del escrow | [`3FQMnB4LHxqPQPd53bpsUQo8gNgdZ9Ea8NjJ4CTA56cQ`](https://explorer.solana.com/address/3FQMnB4LHxqPQPd53bpsUQo8gNgdZ9Ea8NjJ4CTA56cQ?cluster=devnet) |
| Bounty pagado | [`8ixvt7jwNDBUC6Er6Af45r7NHd3DzyozcPcaeySNfa9z`](https://explorer.solana.com/address/8ixvt7jwNDBUC6Er6Af45r7NHd3DzyozcPcaeySNfa9z?cluster=devnet) |

Transacciones del bounty, en orden:

1. `open`: [`2THECpJMfvP5noZX…`](https://explorer.solana.com/tx/2THECpJMfvP5noZXzndowHKRCNHgRYX1sRHXCBuvs8WppxhKuQffmEPrmnxCiX8VLgpooXiCjpjtsjH1ddcTbVUm?cluster=devnet)
2. `submit`: [`pFVDjnXwyWT2RWEZ…`](https://explorer.solana.com/tx/pFVDjnXwyWT2RWEZRFcxVb2SxDqqHVbqS7AAkPgaE2ftUBEvZGbyYLf1DAZ2jukqq6GGo8qSUKGiaw8WFUxMseh?cluster=devnet)
3. `record_verification` y `finalize_and_pay`: [`2K3H9vTKbGjdZocg…`](https://explorer.solana.com/tx/2K3H9vTKbGjdZocgbmtEizQnefLMUj2txVewZSQhVSRva4aLRa2HXsxaBvZdMRUwX6gdKdzNXioD8A2xSVhHJ4in?cluster=devnet)
