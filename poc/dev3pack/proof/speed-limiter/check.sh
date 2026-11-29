#!/usr/bin/env bash
# Checks the proof and the three cases that must fail, with `bend --verdict`.
# Needs Bend 2.0.40 and Lean 4.34.0 (elan) on PATH. Linux, macOS or WSL.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
fails=0
verdict() {  # <name> <expected exit> <dir>
  out=$(cd "$3" && bend PROOF.bend --verdict 2>&1); code=$?
  if [ "$code" = "$2" ] && { [ "$2" != 0 ] || grep -qx 'ALL PROOFS CHECK' <<< "$out"; }; then
    echo "ok    $1 (exit $code)"
  else
    echo "FAIL  $1 (exit $code, expected $2)"; fails=$((fails + 1))
  fi
}
verdict candidate 0 "$here"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
for case in planted swapped; do
  mkdir "$tmp/$case"; cp "$here"/{SPEC,LAWS,PROOF}.bend "$tmp/$case/"
  cp "$here/cases/$case.bend" "$tmp/$case/CANDIDATE.bend"
  verdict "$case" 1 "$tmp/$case"
done
mkdir "$tmp/open"; cp "$here"/{SPEC,LAWS,CANDIDATE}.bend "$tmp/open/"
sed '/^def Laws.closest_below/,$d' "$here/PROOF.bend" > "$tmp/open/PROOF.bend"
verdict open-law 1 "$tmp/open"
echo "witness (0, -2, 1, 1): $(cd "$here" && bend RUN.bend 2>&1 | tail -1)"
exit $fails
