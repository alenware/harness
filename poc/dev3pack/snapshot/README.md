# Snapshots por ronda de gates

Harness guarda el veredicto de cada ronda en `gates/round-N.json`, pero no deja
constancia de qué código se juzgó. Esta prueba de concepto lo añade sin tocar
`src/`: hago una copia del workspace en cada ronda, calculo un digest de su
contenido y escribo un `bindings/round-N.json` que une ese digest con el veredicto.

## Cómo funciona

- `run_trial` llama a `runner_factory(workspace)` una vez al empezar cada ronda
  de gates. Envuelvo esa factory: antes de crear el runner copio el workspace a
  `snapshots/round-N/tree/` y escribo `snapshots/round-N/manifest.json`. Es
  justo el estado que van a juzgar los gates.
- La base la saco envolviendo el backend: su `start` copia el workspace recién
  creado por `create_workspace` (antes de que el agente toque nada) a
  `snapshots/base/`. Es el workspace real, no `task.repo_dir`.
- Cuando termina el trial, leo cada `gates/round-N.json` y escribo
  `bindings/round-N.json` con el digest base, el digest candidato, el SHA-256 de
  los bytes del veredicto, el digest de `task.hidden_dir` (solo el digest, no
  copio los tests ocultos), la imagen de Docker (nombre e id) y el estado de cada gate.

El digest sigue la especificación fija (ver la cabecera de
`candidate_snapshot.py`): solo ficheros regulares, sin `.harness`, `.git`,
cachés, `.venv` ni `*.pyc`, rutas POSIX en UTF-8 ordenadas por bytes, y SHA-256
de `ruta \0 sha256 \n` por fichero.

## Archivos

- `candidate_snapshot.py`: digest, snapshot, escritor de bindings y los envoltorios.
- `run_demo.py`: la demo de dos rondas y el modo `--tamper`.
- `test_candidate_snapshot.py`: tests del digest, sin Docker ni red.
- `golden.json`: vector de referencia para que el lado Rust compruebe el mismo
  digest. Trae el árbol entero (ruta -> contenido), el digest y el manifiesto esperados.

## Cómo se ejecuta

Desde la raíz del repo, con la imagen `harness-gates:local` construida
(`uv run harness image build` si falta):

```bash
uv run python poc/dev3pack/snapshot/run_demo.py            # trial con Docker, unos 50 s
uv run python poc/dev3pack/snapshot/run_demo.py --tamper   # sobre la salida anterior
uv run pytest poc/dev3pack/snapshot                        # tests del digest
```

La demo hace lo mismo que
`uv run harness run tasks/02-rle-codec --backend scripted --option steps=planted,oracle --runner docker`,
pero llamando a `load_task`, `load_backend`, `DockerRunner` y `run_trial`
directamente. La salida va a `poc/dev3pack/out/demo/` (ignorada por git).

`--tamper` copia el árbol de la ronda 2 a `poc/dev3pack/out/tamper/tree/`,
cambia `count < 255` por `count < 254` en `src/rle_codec/codec.py`, recalcula
el digest y comprueba que ya no coincide con el aprobado.

## Qué he comprobado

- La demo termina `resolved` en dos rondas. La ronda 1 (código `planted`) falla
  en `properties` y `fuzz` no llega a ejecutarse; la ronda 2 (código `oracle`)
  pasa los cinco gates. Los dos digests candidatos son distintos.
- El código de `snapshots/round-1/tree` es el de `planted` y el de
  `snapshots/round-2/tree` el de `oracle` (comparado con `diff`).
- `verdict_sha256` coincide con `sha256sum` de cada `gates/round-N.json`.
- El workspace tiene `.hypothesis/` y `.mypy_cache/` después de los gates, y no
  aparecen en los manifiestos.
- El árbol modificado da otro digest; el árbol guardado de la ronda 2 da el
  mismo digest que el binding.
- Los tests cubren determinismo, exclusiones, directorios vacíos, cambio de un
  byte, saltos de línea sin normalizar, renombrado, la copia del snapshot, el
  binding y el vector de `golden.json`, que también recalculo a mano desde el JSON.

## Qué no cubre

- Los bindings se escriben al acabar el trial, no durante. Si el proceso muere
  a mitad, quedan snapshots sin binding.
- No firmo nada: el binding es un JSON plano. Quien lo consuma tiene que
  confiar en quien lo escribió o firmarlo aparte.
- `pytest` del repo no recoge estos tests (`testpaths = ["tests"]`) y `mypy`
  solo mira `src` y `tests`; hay que lanzarlos con la ruta, como arriba.
- No he comprobado el vector en el lado Rust.
