#!/usr/bin/env bash
# Runs the demo scenes of the TypeScript client against the program deployed on
# devnet and saves the output, with transaction signatures, in
# client/examples/devnet-run.txt.
#
# Run it by hand INSIDE the solanafoundation/anchor container, with the program
# dir mounted at /work and the deploy wallet in /root/.config/solana/id.json.
# The deploy wallet creates the policy and funds three demo keys (0.06 SOL in
# total). The demo keys live next to the wallet, in the Docker volume, so a
# second run reuses them; they never touch the repository.
#
# A second run fails at "setup" and "attest" because those accounts already
# exist on chain. That is expected: the script keeps going and the checks at the
# end still hold.
set -uo pipefail

export RPC_URL=${RPC_URL:-https://api.devnet.solana.com}
PROGRAM_ID=$(grep -oP 'declare_id!\("\K[^"]+' /work/programs/harness_attest/src/lib.rs)
WALLET=/root/.config/solana/id.json
K=/root/.config/solana/devnet-demo
OUT=/work/client/examples/devnet-run.txt
mkdir -p "$K"
for n in runner reviewer stranger author; do
  [ -f "$K/$n.json" ] || solana-keygen new --no-bip39-passphrase --silent -o "$K/$n.json" >/dev/null
done
pk() { solana-keygen pubkey "$1"; }

for pair in runner:0.03 reviewer:0.02 stranger:0.01; do
  n=${pair%%:*}
  if [ "$(solana -u "$RPC_URL" balance "$(pk "$K/$n.json")" | cut -d' ' -f1)" = "0" ]; then
    solana -u "$RPC_URL" -k "$WALLET" transfer --allow-unfunded-recipient \
      "$(pk "$K/$n.json")" "${pair##*:}" >/dev/null
  fi
done

rm -rf /tmp/client && cp -r /work/client /tmp/client && cd /tmp/client
npm install --silent --no-audit --no-fund && npm run build --silent || exit 1

export POLICY_AUTHORITY=$(pk "$WALLET")
EX=/tmp/client/examples
AUTHOR=$(pk "$K/author.json")
fails=0
run() { local key=$1; shift; KEYPAIR="$key" node dist/attest.js "$@"; }
# must_pass / must_fail check the result of the step; "try" tolerates a rerun.
must_pass() { "$@" || { echo "UNEXPECTED FAILURE: $*"; fails=$((fails + 1)); }; }
must_fail() { if "$@"; then echo "UNEXPECTED SUCCESS: $*"; fails=$((fails + 1)); else echo "(rejected, as expected)"; fi; }
try() { "$@" || echo "(already done in an earlier run)"; }

{
  echo "program=$PROGRAM_ID cluster=$RPC_URL date=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "authority=$POLICY_AUTHORITY runner=$(pk "$K/runner.json") reviewer=$(pk "$K/reviewer.json") author=$AUTHOR"
  echo "== setup: the authority creates the policy"
  try run "$WALLET" init-policy "$EX/round1/evidence.json" "$(pk "$K/runner.json")" "$(pk "$K/reviewer.json")"
  echo "== scene 1: round 1 misses two gates, so it cannot be approved"
  try run "$K/runner.json" attest "$EX/round1/evidence.json" "$AUTHOR"
  must_fail run "$K/reviewer.json" approve "$EX/round1/evidence.json"
  must_fail run "$K/stranger.json" verify "$EX/round1/evidence.json"
  echo "== scene 2: round 2 passes the five gates; the reviewer approves it"
  try run "$K/runner.json" attest "$EX/round2/evidence.json" "$AUTHOR"
  try run "$K/reviewer.json" approve "$EX/round2/evidence.json"
  must_pass run "$K/stranger.json" verify "$EX/round2/evidence.json"
  echo "== scene 3: a tampered candidate has no attestation"
  must_fail run "$K/stranger.json" verify "$EX/tampered/evidence.json"
  echo "== unauthorised: a stranger cannot attest"
  must_fail run "$K/stranger.json" attest "$EX/tampered/evidence.json" "$AUTHOR"
  if [ "$fails" -eq 0 ]; then echo "DEVNET RUN OK"; else echo "DEVNET RUN FAILED: $fails unexpected results"; fi
} 2>&1 | tee "$OUT"
