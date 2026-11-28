# harness-review

CLI y librería en Rust que revisa una ronda de un trial de Harness. Lee las
instantáneas del workspace y el veredicto de las puertas que deja la parte en
Python, reconstruye el diff, aplica unas reglas deterministas y empaqueta la
evidencia. El hash de esa evidencia es lo que se guarda en Solana.

## Qué entra

Un directorio de trial con esta forma (fija, la escribe la parte en Python):

```
snapshots/base/tree/...       snapshots/base/manifest.json
snapshots/round-N/tree/...    snapshots/round-N/manifest.json
gates/round-N.json            veredicto de Harness
bindings/round-N.json         digests, hash del veredicto, imagen del runner, puertas
```

y un fichero de política (`policy.example.json`): puertas obligatorias, globs
protegidos y número de aprobaciones requeridas.

## Comandos

```
harness-review digest <tree> [--manifest]
harness-review review --trial <dir> --round N --policy <policy.json> [--prev-round M]
harness-review verify --evidence <evidence.json> --tree <dir>
```

- `digest` imprime el digest del árbol; con `--manifest` imprime el manifest en JSON.
- `review` escribe en `<trial>/review/round-N/`: `review.json`, `diff.patch`
  (base → ronda), `diff-from-round-M.patch` si se pasa `--prev-round`,
  `evidence.json` y `evidence.sha256`. Imprime los hallazgos que fallan, la
  decisión y el `report_hash`.
- `verify` recalcula el digest del árbol presentado y lo compara con el
  `candidate_digest` de la evidencia. Si no coincide, sale con
  `CandidateMismatch`.

Códigos de salida: 0 bien; 1 error de uso o de lectura; 2 fallo de integridad
(`review`: instantánea manipulada o binding que no cuadra, aunque los ficheros
se escriben igual con decisión `blocked`; `verify`: `CandidateMismatch`).

## Compilar y probar con Docker

No hace falta tener Rust instalado. Desde la raíz del repo, en Git Bash:

```bash
MSYS_NO_PATHCONV=1 docker run --rm \
  -v "$PWD:/repo" \
  -v harness-review-cargo:/usr/local/cargo/registry \
  -v harness-review-target:/target -e CARGO_TARGET_DIR=/target \
  -w /repo/poc/dev3pack/review rust:1-slim cargo test
```

Monto el repo entero porque la prueba de extremo a extremo lee
`tasks/02-rle-codec` y `poc/dev3pack/snapshot/golden.json`. Uso volúmenes para
el registro y para `target` para no compilar dentro de OneDrive; si se compila
sin `CARGO_TARGET_DIR`, `target/` queda en esta carpeta y está en `.gitignore`.

Para usar el binario, con el mismo `docker run` y `cargo build --release`:

```bash
/target/release/harness-review review --trial /ruta/al/trial --round 2 \
  --policy policy.example.json --prev-round 1
```

## Qué se comprueba

Integridad (regla `R-BIND-01`, bloqueante):

- el digest recalculado de `base` y de la ronda coincide con su `manifest.json`
  y con `base_digest` / `candidate_digest` del binding; si no, se listan los
  ficheros que difieren;
- `verdict_sha256` del binding es el sha256 de los bytes de `gates/round-N.json`;
- la lista de puertas del binding es igual a la del veredicto, y `round` y
  `version` cuadran.

Reglas sobre el cambio y el veredicto:

| regla | severidad | falla cuando |
|---|---|---|
| R-PATH-01 | block | cambia un fichero que casa con un glob protegido (`tests/**`, `pyproject.toml`) |
| R-TEST-01 | block | desaparece un fichero de test de la base o baja su número de `def test_` |
| R-GATE-01 | block | una puerta obligatoria tiene estado `fail` o `error` |
| R-GATE-02 | block | una puerta obligatoria no tiene resultado (Harness para en el primer fallo) o tiene otro estado |
| R-WEAK-01 | warn | una línea añadida contiene `# type: ignore`, `noqa`, `pytest.skip`, `pytest.mark.skip` o `xfail` |

La decisión es `blocked` si hay algún hallazgo `block` que falla; si no,
`approvable`. Las aprobaciones humanas (`required_approvals`) no las cuenta esta
herramienta: entran en `policy_id` y las gestiona el programa de Solana.

Lo oculto sigue oculto: de cada resultado de puerta solo copio `gate`, `status`,
`summary`, `feedback` y `counterexample`, que es lo que ya ve el agente. El campo
`detail` (logs completos) no se copia nunca.

## Formatos

Digest del árbol (igual que la parte en Python): solo ficheros regulares;
fuera cualquier ruta con un componente `.harness`, `.git`, `__pycache__`,
`.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.hypothesis` o `.venv`, y los
`*.pyc`; rutas relativas POSIX en UTF-8 ordenadas por bytes; digest = sha256 de
la concatenación de `ruta + "\0" + sha256_hex_del_fichero + "\n"`.

JSON canónico (para `evidence.json`, `review.json` y `policy_id`): claves
ordenadas, sin espacios, UTF-8 sin escapar lo que no es ASCII, sin salto de línea
final y sin números decimales. Equivale a
`json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.

`evidence.json` tiene: `version`, `task_id`, `round`, `base_digest`,
`candidate_digest`, `hidden_tests_digest`, `runner_image`, `policy_id` (sha256
de la política en forma canónica), `verdict_sha256`, `gates` (nombre y estado),
`gates_passed_mask` (bit i = puerta i en el orden protected, tests, types,
properties, fuzz pasó), `blocking_findings`, `review_sha256` (sha256 de los bytes
de `review.json`) y `decision`. `report_hash` es el sha256 de los bytes de
`evidence.json`; va también en `evidence.sha256` (64 caracteres hex, sin salto de
línea).

`runner_image` en el binding es un objeto `{"name", "id"}`; en la evidencia lo
guardo como una cadena `name@id`.

## Lo que está probado y lo que no

- Las pruebas unitarias cubren el digest (determinismo, exclusiones, un vector
  calculado aparte con Python), cada regla disparando y sin disparar, `verify`
  con árbol correcto y manipulado, y la estabilidad de la evidencia canónica
  (hash fijado y comprobado con `json.dumps` en Python).
- `tests/golden.rs` compara con el vector dorado de la parte en Python.
- `tests/e2e.rs` monta un trial con la tarea real `02-rle-codec` (base, base +
  planted, base + oracle) y veredictos hechos a mano.
- Los enlaces simbólicos se ignoran, igual que en `candidate_snapshot.py`
  (`follow_symlinks=False`), pero el vector dorado no incluye ninguno, así que
  ese caso no está comparado.
- No he probado árboles grandes: cada fichero se lee entero en memoria.
