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
# A rerun reuses the existing policy and attestations and tolerates a duplicate
# round 2 approval. Other errors fail the run.
set -euo pipefail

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
  recipient=$(pk "$K/$n.json")
  balance=$(solana -u "$RPC_URL" balance "$recipient")
  if [ "${balance%% *}" = "0" ]; then
    solana -u "$RPC_URL" -k "$WALLET" transfer --allow-unfunded-recipient \
      "$recipient" "${pair##*:}" >/dev/null
  fi
done

rm -rf /tmp/client && cp -r /work/client /tmp/client && cd /tmp/client || exit 1
npm install --silent --no-audit --no-fund && npm run build --silent || exit 1

POLICY_AUTHORITY=$(pk "$WALLET")
export POLICY_AUTHORITY
EX=/tmp/client/examples
AUTHOR=$(pk "$K/author.json")
RUNNER=$(pk "$K/runner.json")
REVIEWER=$(pk "$K/reviewer.json")
fails=0
run() { local key=$1; shift; KEYPAIR="$key" node dist/attest.js "$@"; }
# Match Anchor's error header or an exact client diagnostic.
anchor_error='^(NOT APPROVED: )?AnchorError.*[.] Error Code:'
account_exists='^[[:space:]]+"Program 11111111111111111111111111111111 failed: custom program error: 0x0",?$'
check() {
  local outcome=$1 expected=$2 output status=0
  shift 2
  output=$("$@" 2>&1) || status=$?
  printf '%s\n' "$output"
  [[ "$status" == 0 && "$outcome" != rejected ]] && return 0
  if [[ "$status" == 1 && -n "$expected" ]] && grep -Eq -- "$expected" <<< "$output"; then
    echo "($outcome, as expected)"
    return 0
  fi
  echo "UNEXPECTED RESULT (exit $status): $*"
  fails=$((fails + 1))
}

{
  echo "program=$PROGRAM_ID cluster=$RPC_URL date=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "authority=$POLICY_AUTHORITY runner=$RUNNER reviewer=$REVIEWER author=$AUTHOR"
  echo "== setup: the authority creates the policy"
  check 'already done' "$account_exists" run "$WALLET" init-policy "$EX/round1/evidence.json" "$RUNNER" "$REVIEWER"
  echo "== scene 1: round 1 misses two gates, so it cannot be approved"
  check 'already done' "$account_exists" run "$K/runner.json" attest "$EX/round1/evidence.json" "$AUTHOR"
  check rejected "$anchor_error PolicyNotMet[.] Error Number: 6004[.]" run "$K/reviewer.json" approve "$EX/round1/evidence.json"
  check rejected "$anchor_error NotApproved[.] Error Number: 6007[.]" run "$K/stranger.json" verify "$EX/round1/evidence.json"
  echo "== scene 2: round 2 passes the five gates; the reviewer approves it"
  check 'already done' "$account_exists" run "$K/runner.json" attest "$EX/round2/evidence.json" "$AUTHOR"
  check 'already done' "$anchor_error AlreadyApproved[.] Error Number: 6005[.]" run "$K/reviewer.json" approve "$EX/round2/evidence.json"
  check passed '' run "$K/stranger.json" verify "$EX/round2/evidence.json"
  echo "== scene 3: a tampered candidate has no attestation"
  check rejected '^NOT APPROVED: no attestation for this digest under this policy$' run "$K/stranger.json" verify "$EX/tampered/evidence.json"
  echo "== unauthorised: a stranger cannot attest"
  check rejected "$anchor_error UnauthorizedRunner[.] Error Number: 6002[.]" run "$K/stranger.json" attest "$EX/tampered/evidence.json" "$AUTHOR"
  if [ "$fails" -ne 0 ]; then
    echo "DEVNET RUN FAILED: $fails unexpected results"
    exit 1
  fi
  echo "DEVNET RUN OK"
} 2>&1 | tee "$OUT"
