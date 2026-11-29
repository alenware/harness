# LawBounty prototype

A static mock of the bounty marketplace: a buyer locks a reward and the digests
of its rules, an author submits code, a runner posts a bonded verdict, and a
challenger can void it with one input that breaks a rule.

It is one HTML file. Marketplace data and transaction previews are simulated.
The wallet dialog can connect to a Solana browser wallet and read its public
balance on devnet.

## Run it

```bash
uv run python -m http.server 8770 --bind 127.0.0.1 --directory poc/dev3pack/app
```

Then open <http://127.0.0.1:8770>.

## Pages

| Route | Shows |
|---|---|
| `#/bounties` | Bounty list with tags derived from each bounty, filters kept in the URL |
| `#/bounty/<id>` | Rules, candidates, escrow steps and the activity log of one bounty |
| `#/disputes` | Counterexamples, upheld and rejected |
| `#/leaderboard/challengers`, `#/leaderboard/runners` | Rankings |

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

## Devnet approvals

1. The buyer enters the two verifier public keys and signs **Sign and fund bounty**.
   Save the public policy JSON and the bounty address.
2. The author chooses the candidate and proof files, signs the public submission
   manifest and approves the submit transaction. Save the submission JSON and address.
3. Each verifier runs the pinned Bend checker on the exact artifacts and supplies
   a public receipt JSON. A connected devnet wallet approves the transaction
   registering both receipts.
4. A connected devnet wallet approves the payout transaction. The escrow pays the
   author recorded in the submission. The funder can separately refund an expired
   bounty in the Open state.

Serve the source files and the pinned `@solana/web3.js` 1.98.4 browser
distribution together. The file `solana-web3-1.98.4.iife.js` is
`package/lib/index.iife.min.js` from the official npm archive, with SHA-256
`09cdbea951b2ed0e11bcbe3aeb1ee9f035f9fb51ed212aca645475ae82688cc3`.
Serve the SDK's LICENSE with that distribution. The webpage needs no build
step or package installation.

## Open questions

- The page says "rules"; issue #13 also uses "laws". Pick one word.
- The Billing and Sales rules are examples written for the mock, in the
  "never X" form a single-input dispute needs. They need a review.
