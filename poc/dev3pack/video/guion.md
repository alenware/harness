# LawBounties · Dev3pack video script (2:54, English)

Video under 3 minutes for the Dev3pack submission. It opens with the problem
and then follows one bounty through the pieces that are in the repository:
the Harness gates, the laws and proof in Bend, the verifier and the Solana
escrow. It is submitted only once every claim in it has a run behind it.

Instrucciones para el usuario en español; todo lo que sale en el vídeo
(locución, rótulos, terminales) está en inglés.

## La historia, pegada al repo

| Paso | Qué cuenta | De dónde sale |
|---|---|---|
| Problema | Se genera más código del que se puede revisar; hoy se paga fiándose de quien ejecutó los tests | — |
| 1 · Leyes | El comprador congela 11 leyes en Bend; su huella va en la política del bounty | `poc/dev3pack/proof/speed-limiter/LAWS.bend` (#23) |
| 2 · Harness | Un agente programa bajo los cinco gates; Hypothesis encuentra `(0, -2, 1, 1)` en `planted`; la ronda 2 pasa los cinco | `src/harness`, tarea `robotics/speed-limiter`, ejecución del 28 nov (`gates/round-1.json`, `round-2.json`) |
| 3 · Bounty | Se abre el escrow con 2 SOL, atado a leyes, checker y clave del verificador | `bend_verifier/protocol.mjs` (campos de la política), `bend_verifier/escrow` (`open`) (#24) |
| 4 · Prueba | El autor entrega código y una prueba por ley; BendTT da `ALL PROOFS CHECK`; el autor firma | `PROOF.bend`, `check.sh` (#23); `submit` del escrow (#24) |
| 5 · Rechazos y recibo | `planted`, `swapped` y una prueba con una ley abierta salen con exit 1; el verificador repite y firma el recibo v2 de 320 bytes | `check.sh` (#23); `verify.mjs replay` / `attest` (#24) |
| 6 · Pago | El escrow comprueba la firma con el programa nativo Ed25519, rechaza otro código, autor, prueba y firma alterada, y paga 2 SOL una sola vez | `escrow/tests/payout.rs` (#24) |

Lo que **no** sale, porque el repo ya no lo usa: fianzas, retadores, ventana de
disputa y el preparador automático de entornos.

## Antes de entregar: afirmaciones y su evidencia

Cada afirmación necesita una ejecución. Las marcadas «capturar» todavía se
muestran con el texto que documenta el repo o con `<marcadores>` en los
terminales, y hay que sustituirlas por la salida real.

| Afirmación del vídeo | Estado | Qué falta |
|---|---|---|
| Los cinco gates y el contraejemplo `(0, -2, 1, 1)` | **Real** (28 nov) | Nada |
| 11 leyes; una prueba por ley; `ALL PROOFS CHECK` | Real en #23 (WSL, Bend 2.0.40, Lean 4.34) | Capturar `bend PROOF.bend --verdict` |
| `planted`, `swapped`, `open-law` con exit 1; testigo −1 | Real en #23 (salida del README) | Capturar `check.sh` |
| El verificador repite y firma; recibo v2 de 320 bytes | Real en #24 (con `--trusted-local-fixtures`) | Capturar `verify.mjs replay` y `attest` con digests reales. La ruta con Bubblewrap aún no se ha ejecutado en Linux: no decir «sandbox» hasta entonces (el guion no lo dice) |
| Ed25519 nativo; rechazos; pago de 2 SOL una vez | Real en LiteSVM (#24) | Capturar `cargo test --test payout -- --nocapture` con firmas y claves |
| «Opening the bounty locks two SOL in a Solana escrow» | Solo LiteSVM | Despliegue en devnet (TH3-64, lo hace tu compañero). Si no llega, cambiar a «in the escrow» y no enseñar `"network": "devnet"` |
| Un verificador | Hoy, un firmante | Si se fusiona el 2 de 2 antes de entregar, se puede decir «two verifiers» |

## Nombre

**LawBounties** en el vídeo. El prototipo de `app/` (PR #25) dice
«LawBounty», en singular: hay que elegir uno con tu compañero (en #13 quedaba
pendiente «rules» o «laws»). «Harness» se queda como el nombre del harness de
gates, que es lo que es.

## Voiceover (full text)

Calm, confident, technical-explainer tone, about 113 words per minute. One
paragraph per step, with a short beat between paragraphs.

> AI agents now write more code than anyone can review. Companies ship it
> anyway: into payments, infrastructure, even robots. And when it breaks,
> there's no clear record of who checked it, or how. Today you pay for code on
> someone's word: whoever ran the tests says it passed. LawBounties changes
> that. Buyers freeze laws, authors prove their code obeys them, and Solana
> pays.
>
> The buyer doesn't write tests. They freeze laws. Eleven of them, written in
> Bend: the speed limit, the step per tick, never moving away from the target.
> Their fingerprint goes into the bounty. The reward: two SOL.
>
> An AI agent writes the code under Harness, our test harness: protected
> files, hidden tests, strict types, Hypothesis properties and fuzzing.
> Hypothesis finds the bug: zero, minus two. The agent fixes it, and all five
> gates pass.
>
> Opening the bounty locks two SOL in a Solana escrow, bound to the laws, the
> checker and the verifier's key. Nobody can change them. Not even the buyer.
>
> Tests find bugs. They can't prove there are none. So the author delivers a
> proof: one proof per law, checked by BendTT, Bend's proof kernel. Eleven
> laws. All proofs check. The author signs the delivery with their own key.
>
> Bad code can't get through. The planted candidate fails: at zero, minus two,
> it answers plus one. There is no proof for it. Swapped limits fail. So does a
> proof that leaves one law open. A verifier replays the exact files, and only
> then signs a receipt: three hundred and twenty bytes naming the bounty, the
> author, the laws and the proof.
>
> On Solana, the escrow checks that signature with the native Ed25519 program.
> It rejects other code, another author, another proof and a forged signature.
> Anyone can relay the right receipt, and the author is paid two SOL. Exactly
> once.
>
> Tests find the bugs. Proofs release the payment. Frozen laws. Proven code.
> Paid on Solana. LawBounties: pay for code that proves it obeys.

**Voice:** neutral English accent. "LawBounties" as "law-BOUN-ties". "SOL" as
one word. "Ed25519" as "E-D two-five-five-one-nine". "BendTT" as "Bend T-T".

## Shot list

The 14 key images and clips in `higgsfield/` have no text; every title, tag
and terminal is drawn on top by `montar.py` and `terminales.py`. The rename
costs no credits.

| # | Time | Tag | Picture | Text drawn on top |
|---|---|---|---|---|
| 1 | 0:00 – 0:05 | THE PROBLEM | Wall of terminals | "AI WRITES MORE CODE THAN ANYONE CAN **REVIEW**." |
| 2 | 0:05 – 0:10 | THE PROBLEM | Three spaces | "PAYMENTS · INFRASTRUCTURE · **ROBOTS**" |
| 3 | 0:10 – 0:15 | THE PROBLEM | Loose chain blocks | "WHO CHECKED IT? **NO RECORD.**" |
| 4 | 0:15 – 0:21 | THE PROBLEM | One stamp | "TODAY YOU PAY ON SOMEONE'S **WORD**." |
| 5 | 0:21 – 0:27 | — | Blocks snap into a chain | Title "LAWBOUNTIES"; "FROZEN **LAWS** · PROVEN **CODE** · PAID ON **SOLANA**" |
| 6 | 0:27 – 0:46 | STEP 1/6 · THE BUYER FREEZES THE LAWS | Screen and split-flap | T1; flap "2 SOL" at 0:42 |
| 7 | 0:46 – 1:06 | STEP 2/6 · AN AGENT CODES UNDER HARNESS | Screen and three panels | T2; panels HIDDEN TESTS · PROPERTIES · FUZZ |
| 8 | 1:06 – 1:20 | STEP 3/6 · THE BOUNTY LOCKS | Vault closes | T3; "2 SOL LOCKED"; tags LAWS · SPEC · CHECKER · VERIFIER |
| 9 | 1:20 – 1:42 | STEP 4/6 · CODE PLUS PROOF | Block through five arches | T4; arches light up as VALID INPUT · SPEED · STEP · TOWARD TARGET · CLOSEST; counter "11/11 PROOFS" |
| 10 | 1:42 – 2:16 | STEP 5/6 · BAD CODE CAN'T BE PROVEN | Two screens (still image; the old clip showed a bond flying away) | T5a and T5b; "NO PROOF, **NO PAYMENT**."; "**320** BYTES, **ONE** SIGNATURE." |
| 11 | 2:16 – 2:39 | STEP 6/6 · THE ESCROW PAYS | Vault opens at 2:33 | T6; "WRONG CODE, AUTHOR OR PROOF: **REJECTED**."; counter "2 SOL → AUTHOR" |
| 12 | 2:39 – 2:44 | LAWBOUNTIES | Arches and vault | "TESTS FIND THE BUGS. PROOFS **RELEASE** THE PAYMENT." |
| 13 | 2:44 – 2:50 | LAWBOUNTIES | Wide | "FROZEN **LAWS** · PROVEN **CODE** · PAID ON **SOLANA**" |
| 14 | 2:50 – 2:54 | — | End card | Title "LAWBOUNTIES"; "PAY FOR CODE THAT **PROVES** IT OBEYS." |

## Terminal text

The source of truth is `terminales.py`; this is what it draws.
`<value>` = capture from a real run before submitting.

### T1 · The laws (0:27 – 0:46) — real file

```text
$ grep '^law' poc/dev3pack/proof/speed-limiter/LAWS.bend
law rejects_invalid:
law accepts_valid:
law speed_lo:
law speed_hi:
law step_lo:
law step_hi:
law toward_down:
law toward_up:
law closest_exact:
law closest_above:
law closest_below:
# frozen by the buyer: SPEC.bend + LAWS.bend -> lawsDigest
```

### T2 · The agent under Harness (0:46 – 1:06) — real run

Gate lines printed by `print_gates.py` from `round-1.json` and `round-2.json`.

```text
$ uv run harness run poc/dev3pack/robotics/speed-limiter --backend scripted --option steps=planted,oracle --runner docker
protected   PASS  2 protected file(s) intact
tests       PASS  5 hidden test(s) passed
types       PASS  mypy --strict passed
properties  FAIL  2 property test(s) failed

E   AssertionError: asked to go slower or reverse, but speed went from 0 to 1
E   assert 1 <= 0
E   Failing test case: test_robot_never_moves_away_from_the_target(
E       current=0,
E       target=-2,
E       max_speed=1,
E       max_step=1,
E   )

# round 2: the fixed candidate
protected   PASS  2 protected file(s) intact
tests       PASS  5 hidden test(s) passed
types       PASS  mypy --strict passed
properties  PASS  4 property test(s) passed
fuzz        PASS  fuzzing passed (50000 runs across 1 target)
```

### T3 · The bounty (1:06 – 1:20) — field names real, values to capture

```text
$ cat bounty-policy.json
{
  "network": "devnet",
  "program": <escrow program id>,
  "funder": <buyer key>,
  "bounty": <bounty id>,
  "lawsDigest": <sha256 of SPEC.bend + LAWS.bend>,
  "checkerDigest": <sha256 of the Bend toolchain>,
  "verifier": <verifier Ed25519 key>,
  "deadlineSlot": <slot>
}
open   ✓  2 SOL locked · state Open
```

### T4 · Code plus proof (1:20 – 1:42) — capture

```text
$ ls delivery/
CANDIDATE.bend  LAWS.bend  PROOF.bend  SPEC.bend
$ bend PROOF.bend --verdict
ALL PROOFS CHECK
# exit 0
# the author signs submission.json with their own key
submit   ✓  candidate + proof digests · signed by <author>
```

### T5a · Bad candidates (1:42 – 2:00) — output documented in #23

```text
$ bash poc/dev3pack/proof/speed-limiter/check.sh
ok    candidate (exit 0)
ok    planted (exit 1)
ok    swapped (exit 1)
ok    open-law (exit 1)
witness (0, -2, 1, 1): Some{SPEC.Neg{0n}}
# candidate: -1 · planted: +1
```

### T5b · The verifier (2:00 – 2:16) — keys real, values to capture

```text
$ node verify.mjs replay --policy bounty-policy.json --bundle delivery ...
{
  "policyDigest": <sha256>,
  "submissionDigest": <sha256>,
  "verdict": "ALL PROOFS CHECK",
  "receiptMessage": "ZGV2M3BhY2sv..."
}
$ node verify.mjs attest ... --signer verifier.pem
  "verdict": "accepted",
  "signature": <64-byte Ed25519 signature>
# dev3pack/bend-receipt/v2 · 320 bytes signed
```

`ZGV2M3BhY2sv` is the base64 of `dev3pack/`, the start of every receipt. The
`verdict` of `replay` is the exact stdout of `bend PROOF.bend --verdict`, which
`checker.mjs` requires to be `ALL PROOFS CHECK`.

### T6 · Payment (2:16 – 2:39) — lines printed by `payout.rs`, values to capture

```text
$ cargo test --locked --test payout -- --nocapture
BEND-REJECTED CODE    rejected swapped code, distinct author, and different proof
RECEIPT RELAYED       <signature> by <relayer>
VERIFIED SUBMISSION   2000000000 lamports paid to <author>
LITESVM PAYOUT SIGNATURE <signature>
REPLAYED CLAIM         rejected; escrow and author balances unchanged
```

## Build the cut

```powershell
python poc/dev3pack/video/montar.py --font Bahnschrift
```

Writes `montaje-v1.mp4` (no audio). The voice goes on with `mezclar_voz.py`,
whose cut points (`BLOCKS`) have to be redone for the new take; the music
with `mezclar_musica.py`.

## Timed voiceover

| Time | Voiceover |
|---|---|
| 0:00 | AI agents now write more code than anyone can review. |
| 0:05 | Companies ship it anyway: into payments, infrastructure, even robots. |
| 0:10 | And when it breaks, there's no clear record of who checked it, or how. |
| 0:15 | Today you pay for code on someone's word: whoever ran the tests says it passed. |
| 0:21 | LawBounties changes that. Buyers freeze laws, authors prove their code obeys them, and Solana pays. |
| 0:27 | The buyer doesn't write tests. They freeze laws. |
| 0:31 | Eleven of them, written in Bend: the speed limit, the step per tick, never moving away from the target. |
| 0:39 | Their fingerprint goes into the bounty. The reward: two SOL. |
| 0:46 | An AI agent writes the code under Harness, our test harness: |
| 0:50 | protected files, hidden tests, strict types, Hypothesis properties and fuzzing. |
| 0:57 | Hypothesis finds the bug: zero, minus two. The agent fixes it, and all five gates pass. |
| 1:06 | Opening the bounty locks two SOL in a Solana escrow, |
| 1:10 | bound to the laws, the checker and the verifier's key. |
| 1:15 | Nobody can change them. Not even the buyer. |
| 1:20 | Tests find bugs. They can't prove there are none. So the author delivers a proof: |
| 1:27 | one proof per law, checked by BendTT, Bend's proof kernel. |
| 1:32 | Eleven laws. All proofs check. |
| 1:36 | The author signs the delivery with their own key. |
| 1:42 | Bad code can't get through. |
| 1:45 | The planted candidate fails: at zero, minus two, it answers plus one. There is no proof for it. |
| 1:53 | Swapped limits fail. So does a proof that leaves one law open. |
| 2:00 | A verifier replays the exact files, and only then signs a receipt: |
| 2:06 | three hundred and twenty bytes naming the bounty, the author, the laws and the proof. |
| 2:16 | On Solana, the escrow checks that signature with the native Ed25519 program. |
| 2:22 | It rejects other code, another author, another proof and a forged signature. |
| 2:28 | Anyone can relay the right receipt, |
| 2:32 | and the author is paid two SOL. Exactly once. |
| 2:39 | Tests find the bugs. Proofs release the payment. |
| 2:44 | Frozen laws. Proven code. Paid on Solana. |
| 2:50 | LawBounties: pay for code that proves it obeys. |
