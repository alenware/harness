# LawBounty prototype

A static mock of the bounty marketplace: a buyer locks a reward and the digests
of its rules, an author submits code, a runner posts a bonded verdict, and a
challenger can void it with one input that breaks a rule.

The marketplace routes use sample data and simulated transactions. The Devnet
route reads the Bend escrow and prepares real devnet transactions. The wallet
dialog reads the connected account's public balance on devnet.

## Run it

```bash
uv run python -m http.server 8770 --bind 127.0.0.1 --directory poc/dev3pack/app
```

Then open <http://127.0.0.1:8770>.

## Pages

| Route | Shows |
|---|---|
| `#/bounties` | The live Devnet bounty and prototypes in one filterable list |
| `#/bounty/<id>` | Rules, candidates, escrow steps and the activity log of one bounty |
| `#/disputes` | Counterexamples, upheld and rejected |
| `#/leaderboard/challengers`, `#/leaderboard/runners` | Rankings |
| `#/devnet`, `#/devnet/<address>` | Bend escrow actions and on-chain bounty status, including a payout report for the featured completed bounty |

"Open a bounty" lets you pick a task by area (for example Billing or Sales) and
tick which rules to lock. The choice does not change any account shown.

## Connecting a Solana wallet

Enable a Solana Wallet Standard extension in the same browser. Choose
**Connect wallet**, select the extension and approve sharing the account.
The dialog shows the public address and queries its balance at
`https://api.devnet.solana.com`. Reopen the dialog or use **Refresh balance**
after an airdrop. Reloading clears the app's connection state.

The marketplace prototype keeps its sample data. Open **Devnet** to use the
separately deployed Bend escrow at
`3FQMnB4LHxqPQPd53bpsUQo8gNgdZ9Ea8NjJ4CTA56cQ`. The checked-in
`escrow.idl.json` defines its on-chain accounts and instructions.

On **Bounties**, a live buyer's count comes from finalized bounty accounts
funded by that wallet in this Devnet escrow. The paid-out percentage is the
share of those accounts in the `Paid` state.
The **Bend proof** column shows receipt verification for the live bounty and
labels the sample rows **Preview**.

## Devnet approvals

1. The buyer enters the two verifier public keys and signs **Sign and fund bounty**.
   Save the public policy JSON and the bounty address.
2. The author opens a bounty link and uploads the candidate and proof. LawBounty
   reads the policy from the escrow, hashes the files and derives the submission
   address from the connected wallet. The author approves the manifest and the
   devnet transaction. Give the verifiers the resulting `submission.json`, the
   original Bend files, and the policy from **Download public policy**.
3. Each verifier runs the pinned Bend checker on the exact artifacts and supplies
   a public receipt JSON. A connected devnet wallet approves the transaction
   registering both receipts. The receipt digest identifies the submission.
4. A connected devnet wallet approves the payout transaction. The escrow pays the
   author recorded in the submission. The funder can separately refund an expired
   bounty in the Open state.

## Preparing a submission for someone else to sign

An agent needs the Devnet bounty link, the authored `CANDIDATE.bend` and its
`PROOF.bend`. Run from the repository root:

```bash
node poc/dev3pack/app/prepare-submission.mjs '<bounty-link>' CANDIDATE.bend PROOF.bend submission-package.json
```

The package uses format `lawbounty-bend-submission/v1`. It contains `network`,
`program`, `bounty`, and base64 `candidate` and `proof` fields. Keep the exact
artifact bytes for the verifiers. The package contains only public submission
data. Upload it under **Submit the proof**. The browser checks the bounty and
derives the hashes and author identity before requesting wallet approval. The
signed `submission.json` it downloads is a separate file for the verifiers.

Serve the source files as static assets. The page loads the
`@solana/web3.js` 1.98.4 browser distribution from a versioned CDN URL
with Subresource Integrity. The asset matches
`package/lib/index.iife.min.js` from the official npm archive, with SHA-256
`09cdbea951b2ed0e11bcbe3aeb1ee9f035f9fb51ed212aca645475ae82688cc3`.
The webpage needs no build step or package installation.
`demo-proof.json` contains the exact public candidate and proof from PR #23 for
the guided demo. The client checks both digests before requesting a signature.
The paid bounty report also offers these same files to download after checking
their hashes against the recorded Devnet submission.

## Open questions

- The page says "rules"; issue #13 also uses "laws". Pick one word.
- The Billing and Sales rules are examples written for the mock, in the
  "never X" form a single-input dispute needs. They need a review.
