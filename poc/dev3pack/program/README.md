# harness_attest

Programa de Solana (Anchor 1.0.2) que guarda en la cadena el resultado de una
verificación de Harness: qué candidato se verificó, contra qué política, quién
lo atestiguó y si los revisores lo aprobaron. El código, los logs y la
evidencia se quedan fuera de la cadena; aquí solo van hashes, una máscara de
gates y la decisión.

Con eso cualquiera (por ejemplo, un check de GitHub) puede preguntar: "¿este
candidato exacto, con este digest, está aprobado?".

El mismo registro puede liberar un pago: alguien bloquea SOL para una tarea
(un bounty) y el programa solo lo entrega al autor de un candidato aprobado.

**Dirección en devnet:** todavía no desplegado. El id que hay en
`declare_id!` y en `Anchor.toml` (`Fg6PaFpoGXkYsidMpWTK6W2BeZ7FEfcYkg476zPFsLnS`)
es un marcador de posición.

## Qué prueba el registro y qué no

Prueba que:

- un runner autorizado por la política firmó una atestación para ese
  `candidate_digest`, con esa máscara de gates, ese número de hallazgos
  bloqueantes y ese `report_hash`;
- los revisores autorizados que aparecen en `approvals` firmaron su
  aprobación;
- la decisión (Blocked / Approvable / Approved) sale de aplicar las reglas de
  la política a esos datos.

No prueba que:

- los tests, los fuzzers o el resto de gates se ejecutaran de verdad o de
  forma honesta. El programa se fía de lo que declara el runner;
- el `author` sea de verdad quien escribió el candidato. Lo declara el runner
  y el autor no firma. La regla solo impide que esa clave apruebe;
- el fichero de evidencia cuyo hash es `report_hash` diga algo concreto. Hay
  que tener el fichero y comprobar su SHA-256;
- el `candidate_digest` corresponda a un árbol de ficheros concreto. Eso lo
  comprueba quien recalcula el digest sobre el código.

## Cuentas

| Cuenta | Semillas (PDA) | Campos |
|---|---|---|
| `Policy` | `["policy", authority, policy_id]` | `authority`, `policy_id` (sha256 del fichero de política), `required_gates_mask`, `required_approvals`, `runners` (≤4), `reviewers` (≤4), `bump` |
| `Attestation` | `["attestation", policy, candidate_digest]` | `policy`, `candidate_digest`, `base_digest`, `report_hash`, `gates_passed_mask`, `blocking_findings`, `runner`, `author`, `status`, `approvals` (≤4), `slot`, `unix_timestamp`, `bump` |

| `Bounty` | `["bounty", policy, funder, base_digest]` | `policy`, `funder`, `base_digest` (la tarea), `amount` (lamports), `expires_at` (unix), `status` (`Open` / `Paid` / `Refunded`), `paid_candidate`, `bump`. Los lamports del bounty están en la propia cuenta |

Bits de las máscaras, en este orden: `protected`=1, `tests`=2, `types`=4,
`properties`=8, `fuzz`=16. Las cinco juntas son 31.

## Instrucciones

| Instrucción | Firma | Qué hace | Errores |
|---|---|---|---|
| `init_policy(policy_id, required_gates_mask, required_approvals, runners, reviewers)` | authority | Crea la política | `InvalidMask`, `InvalidPolicy` |
| `attest(candidate_digest, base_digest, report_hash, gates_passed_mask, blocking_findings, author)` | un runner | Crea la atestación y guarda quién es el autor del candidato (lo declara el runner; el autor no firma). `Approvable` si pasaron todos los gates exigidos y hay 0 hallazgos bloqueantes; si no, `Blocked`. Solo una por (política, candidato): repetirla falla | `UnauthorizedRunner`, `InvalidMask` |
| `approve(candidate_digest)` | un revisor | Añade la aprobación. Con `required_approvals` aprobaciones pasa a `Approved` | `UnauthorizedReviewer`, `SelfApproval` (el revisor es el autor), `PolicyNotMet` (si está Blocked), `AlreadyApproved` |
| `verify(presented_digest)` | nadie (solo paga la comisión, o se simula) | Comprueba sin cambiar estado | `CandidateMismatch`, `NotApproved` |
| `open_bounty(base_digest, amount, expires_at)` | quien paga (funder) | Crea el bounty y mueve `amount` lamports del funder a la cuenta del bounty | `InvalidAmount` |
| `claim_bounty()` | nadie (cualquiera la envía) | Si la atestación es de la misma política, de la misma base y está `Approved`, paga `amount` al `author` de la atestación y marca el bounty como `Paid` | `BountyClosed`, `BaseMismatch`, `NotApproved`, `WrongAuthor` |
| `refund_bounty()` | el funder | Pasado `expires_at`, devuelve `amount` al funder y marca el bounty como `Refunded` | `BountyClosed`, `BountyNotExpired`, `WrongFunder` |

Eventos: `Attested`, `Approved`, `Verified`, `BountyOpened`, `BountyPaid`,
`BountyRefunded`.

### Qué garantiza el bounty y qué no

Garantiza que:

- el dinero solo sale hacia el `author` de una atestación `Approved` de esa
  política y esa base, o de vuelta al funder cuando vence el plazo;
- quien envía `claim_bounty` no puede cambiar el destinatario;
- se paga una sola vez.

No garantiza que:

- el trabajo sea bueno. El funder se fía del runner y de los revisores de la
  política: si se ponen de acuerdo, pueden aprobar cualquier cosa y cobrar;
- cobre el mejor candidato. Cobra el primero aprobado sobre esa base que
  alguien reclame;
- el autor sea quien dice el runner (misma limitación que arriba).

Detalles: la renta de la cuenta del bounty se queda en ella (no hay
instrucción para cerrarla), y pagar a un autor sin fondos una cantidad menor
que el mínimo de renta puede fallar.

### Dos formas de verificar

1. **La normal:** el cliente deriva la PDA de la atestación a partir del
   digest que le presentan. Si no hay cuenta en esa dirección, el candidato no
   está aprobado. Si la hay, llama a `verify` (simulado, sin comisión) o lee
   `status`.
2. **Contra una cuenta concreta:** se pasa una atestación existente y un
   digest. Si no coinciden, `verify` devuelve `CandidateMismatch`. Por eso
   `verify` no tiene restricción de semillas sobre la cuenta, solo
   `has_one = policy`.

## Estructura

```
crates/attest_logic/        reglas puras, sin dependencias, con tests
programs/harness_attest/    programa Anchor y tests con LiteSVM (tests/scenes.rs)
client/                     cliente TypeScript, IDL generada y ejemplos de evidencia
```

Las reglas (máscara, conteo de aprobaciones, transiciones de estado,
comparación de digests) están en `attest_logic`. El programa solo maneja
cuentas alrededor de esas funciones.

## Compilar y probar con Docker

No hace falta instalar Rust ni Solana. Imagen usada:
`solanafoundation/anchor:v1.0.2` (anchor-cli 1.0.2, solana-cli 3.1.10 Agave,
platform-tools v1.52, rustc 1.95.0 en el host del contenedor). `target/` va a
un volumen de Docker para no llenar la carpeta del proyecto.

Desde esta carpeta, en Git Bash:

```bash
# Solo las reglas puras (imagen oficial de Rust)
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W)/crates/attest_logic:/work" \
  -v harness-attest-logic-target:/work/target -w /work rust:1.91-slim cargo test

# Compilar el programa (.so e IDL)
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W):/work" \
  -v harness-attest-target:/work/target -v harness-cargo-registry:/root/.cargo/registry \
  -w /work solanafoundation/anchor:v1.0.2 anchor build --ignore-keys

# Todos los tests: reglas + escenas sobre LiteSVM con el .so compilado
MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W):/work" \
  -v harness-attest-target:/work/target -v harness-cargo-registry:/root/.cargo/registry \
  -w /work solanafoundation/anchor:v1.0.2 cargo test
```

En PowerShell es lo mismo cambiando `$(pwd -W)` por `${PWD}` y quitando
`MSYS_NO_PATHCONV=1`.

`--ignore-keys` hace falta mientras el id sea el marcador de posición: Anchor
1.0 se niega a compilar si `declare_id!` no coincide con
`target/deploy/harness_attest-keypair.json`.

Los tests de `tests/scenes.rs` cargan el `.so` en LiteSVM (una VM en proceso,
sin validador ni red) y repiten las escenas de la demo:

1. Ronda 1: sin `properties` ni `fuzz` → `Blocked`; `approve` da
   `PolicyNotMet` y `verify` da `NotApproved`.
2. Ronda 2: los cinco gates y 0 hallazgos → `Approvable`; el revisor aprueba →
   `Approved`; `verify` pasa y emite el evento.
3. Manipulación: `verify` con otro digest → `CandidateMismatch`; y por la vía
   normal, no existe cuenta para ese digest.

Además: runner y revisor no autorizados, aprobación duplicada, atestación
repetida y autoaprobación (el autor figura como revisor y aun así `approve`
da `SelfApproval`).

Bounty (5 escenas): se paga al autor tras la aprobación y no se puede cobrar
dos veces ni devolver después; sigue bloqueado mientras el candidato está
`Blocked` o `Approvable`; no se puede desviar a otra cuenta (`WrongAuthor`);
un candidato aprobado de otra tarea no cobra (`BaseMismatch`); la devolución
solo funciona vencido el plazo y solo para el funder.

Resultado actual: 18 tests de reglas y 11 escenas, 29 en total.

## Cliente

`client/attest.ts` lee un `evidence.json` del revisor (`candidate_digest`,
`base_digest`, `policy_id` en hex de 64 caracteres, `gates_passed_mask`,
`blocking_findings`) y el `report_hash` del fichero vecino `evidence.sha256`, y
manda `init-policy`, `attest`, `approve` o `verify`. `attest` recibe además
la clave pública del autor como argumento. Ver la cabecera del
fichero para el uso y las variables de entorno.

El cliente todavía no tiene comandos para el bounty.

Estado: compila (`tsc`) y arranca, pero **no lo he probado contra un
validador**. `client/smoke.sh` lo haría contra `solana-test-validator` dentro
del contenedor, pero ese validador se cae en Docker Desktop con
`assertion failed: io_uring_supported()`, porque el perfil seccomp por defecto
de Docker bloquea io_uring. Probablemente funcione añadiendo
`--security-opt seccomp=unconfined` al `docker run`, que relaja el aislamiento
de ese contenedor; no lo he hecho.

`client/package.json` fuerza `uuid@11` dentro de `rpc-websockets` porque con
`uuid@14` (solo ESM) Node 20 falla con `ERR_REQUIRE_ESM`.

## Despliegue en devnet

Estos pasos los ejecuto yo a mano; no están hechos. Usan el mismo contenedor,
así que no hay que instalar nada. La cartera se guarda en el volumen
`harness-solana-config`, no en el disco del proyecto.

1. Entrar en el contenedor desde esta carpeta (Git Bash):

   ```bash
   MSYS_NO_PATHCONV=1 docker run -it --rm -v "$(pwd -W):/work" \
     -v harness-attest-target:/work/target -v harness-cargo-registry:/root/.cargo/registry \
     -v harness-solana-config:/root/.config/solana -w /work \
     solanafoundation/anchor:v1.0.2 bash
   ```

   (Si prefiero instalar la toolchain en local, los comandos de abajo son los
   mismos.)

2. Crear la cartera de despliegue y apuntar a devnet:

   ```bash
   solana-keygen new -o /root/.config/solana/id.json
   solana config set --url devnet
   solana address
   ```

3. Conseguir SOL de devnet: `solana airdrop 2` (si falla por límite, usar
   https://faucet.solana.com con la dirección de `solana address`). Para saber
   cuánto hace falta: el `.so` pesa unos 189 KB; `solana rent 189080` da el
   mínimo para la cuenta del programa, y el despliegue usa además una cuenta
   buffer temporal.

4. Fijar el id del programa. `anchor build` ya generó
   `target/deploy/harness_attest-keypair.json` (en el volumen; no lo borro ni
   lo comparto). Su clave pública será la dirección del programa:

   ```bash
   anchor keys list
   anchor keys sync      # escribe el id en declare_id! y en Anchor.toml
   ```

   Comprobar que quedó en `programs/harness_attest/src/lib.rs`
   (`declare_id!`) y en `Anchor.toml`, tanto en `[programs.localnet]` como en
   `[programs.devnet]`.

5. Compilar de nuevo (ya sin `--ignore-keys`), copiar la IDL al cliente y
   desplegar:

   ```bash
   anchor build
   cp target/idl/harness_attest.json client/idl/
   anchor deploy --provider.cluster devnet
   solana program show <PROGRAM_ID> --url devnet
   ```

   `anchor deploy` sube también la IDL a la cadena (otra cuenta, algo más de
   SOL); con `--no-idl` no la sube.

6. Poner `<PROGRAM_ID>` en la línea "Dirección en devnet" de este README y
   hacer commit de `lib.rs`, `Anchor.toml` y `client/idl/harness_attest.json`.

La cartera de `id.json` queda como upgrade authority: es la que permite volver
a desplegar o cerrar el programa.
