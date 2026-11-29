# LawBounty prototype

A static mock of the bounty marketplace: a buyer locks a reward and the digests
of its rules, an author submits code, a runner posts a bonded verdict, and a
challenger can void it with one input that breaks a rule.

It is one HTML file with invented data. It does not load a wallet library, sign
anything or call the network. Every action button opens a dialog that says so.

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

## Connecting a real Solana wallet

Not done. These are the options we looked at; none of them has been run here.

- **`create-solana-dapp`** is the official generator. It creates a Next.js or
  Vite project with a working connect button and an example Anchor call. Use it
  to see a reference project outside this repository:
  `npx create-solana-dapp@latest`.
- **`@solana/wallet-adapter-react`** is the library that generator uses. It fits
  the existing client in `poc/dev3pack/program/client/`, which uses
  `@solana/web3.js` 1.x and Anchor: the adapter gives the wallet object Anchor
  expects, and covers Phantom, Solflare and Backpack.
- **`window.solana` straight from this HTML file** avoids a build step but only
  covers Phantom.

Proposed route: move this page to a Vite + React project with the wallet
adapter and keep the current design.

What that depends on:

- The existing client signs with a keypair file (`client/attest.ts`). That works
  for scripts, not for a browser page.
- Real transactions need the program deployed on devnet, which Person B does by
  hand. Until then a connected wallet could show its address and balance, and
  the actions would stay simulated.

## Open questions

- The page says "rules"; issue #13 also uses "laws". Pick one word.
- The Billing and Sales rules are examples written for the mock, in the
  "never X" form a single-input dispute needs. They need a review.
