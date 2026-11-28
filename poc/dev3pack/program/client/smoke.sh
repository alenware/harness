#!/usr/bin/env bash
# End-to-end smoke test of the TypeScript client against a local
# solana-test-validator. Meant to run INSIDE the solanafoundation/anchor
# container, with the program dir mounted at /work and `anchor build` done.
# Everything (keys, ledger, node_modules) lives in /tmp of the container and
# disappears with it. No devnet, no faucet: the throwaway authority key is the
# validator's mint and funds the others.
#
# NOT RUN YET: under Docker Desktop's default seccomp profile the validator
# (Agave 3.1.10) panics with `assertion failed: io_uring_supported()`. It
# probably needs `docker run --security-opt seccomp=unconfined ...`; see README.
set -euo pipefail

PROGRAM_ID=$(grep -oP 'declare_id!\("\K[^"]+' /work/programs/harness_attest/src/lib.rs)
K=/tmp/keys
mkdir -p "$K"
for n in authority runner reviewer author stranger; do
  solana-keygen new --no-bip39-passphrase --silent --force -o "$K/$n.json" >/dev/null
done
pk() { solana-keygen pubkey "$K/$1.json"; }

solana-test-validator --reset --quiet --ledger /tmp/test-ledger \
  --mint "$(pk authority)" \
  --bpf-program "$PROGRAM_ID" /work/target/deploy/harness_attest.so >/tmp/validator.log 2>&1 &
for _ in $(seq 60); do solana -u localhost cluster-version >/dev/null 2>&1 && break; sleep 1; done

for n in runner reviewer stranger; do
  solana -u localhost -k "$K/authority.json" transfer --allow-unfunded-recipient \
    "$(pk $n)" 10 >/dev/null
done

cp -r /work/client /tmp/client
cd /tmp/client
npm install --silent --no-audit --no-fund
npm run build --silent

export POLICY_AUTHORITY=$(pk authority)
EX=/tmp/client/examples
run() { local who=$1; shift; KEYPAIR="$K/$who.json" node dist/attest.js "$@"; }
expect_fail() { if "$@"; then echo "UNEXPECTED SUCCESS: $*"; exit 1; else echo "(failed as expected)"; fi; }

echo "== setup";   run authority init-policy "$EX/round1/evidence.json" "$(pk runner)" "$(pk reviewer)"
echo "== scene 1"; run runner attest "$EX/round1/evidence.json" "$(pk author)"
expect_fail run reviewer approve "$EX/round1/evidence.json"
expect_fail run stranger verify "$EX/round1/evidence.json"
echo "== scene 2"; run runner attest "$EX/round2/evidence.json" "$(pk author)"
run reviewer approve "$EX/round2/evidence.json"
run stranger verify "$EX/round2/evidence.json"
echo "== scene 3"; expect_fail run stranger verify "$EX/tampered/evidence.json"
echo "== unauthorised"; expect_fail run stranger attest "$EX/tampered/evidence.json" "$(pk author)"
echo "SMOKE OK"
