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

The page requests no transaction signatures. The Bend two-verifier transaction
flow depends on the separately deployed devnet escrow and its IDL.

## Open questions

- The page says "rules"; issue #13 also uses "laws". Pick one word.
- The Billing and Sales rules are examples written for the mock, in the
  "never X" form a single-input dispute needs. They need a review.
