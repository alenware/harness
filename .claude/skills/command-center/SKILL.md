---
name: command-center
description: "Asumir el centro de mando de un proyecto mientras otras ramas trabajan en paralelo: detectar qué ramas, worktrees y sesiones están activas ahora mismo, mandar un explorador Sonnet de solo lectura a cada una, cruzar sus informes para ver solapes, conflictos y bloqueos, y llevar cada decisión de coordinación (orden de merge, qué enfoque gana, parar o redirigir una rama, cambios de alcance) a un fork Opus 5.5 en esfuerzo High que la razona antes de presentársela al usuario. Úsala cuando el usuario diga \"command center\", \"centro de mando\", \"toma el mando de <proyecto>\", \"revisa las ramas que están trabajando\", \"qué está pasando en las otras ramas\" o \"coordina las ramas\". No la uses para revisar un solo PR (eso es code-review), para comparar el plan con lo hecho (eso es sticktoplan) ni para implementar trabajo dentro de una rama."
argument-hint: "<proyecto> [--base <rama>] [--ventana 72h] [--ramas a,b,c]"
---

# Command Center

Esta sesión pasa a ser el **centro de mando** del proyecto. No implementa: observa, cruza y decide. Hay tres papeles y cada uno tiene su modelo:

| Papel | Quién | Modelo | Qué hace |
|---|---|---|---|
| **Centro** | esta sesión | la del usuario (idealmente Opus 5.5, High) | detecta ramas activas, lanza exploradores, cruza informes, formula decisiones, habla con el usuario |
| **Exploradores** | un subagente por rama | **Sonnet** (`model: "sonnet"`) | leen una rama, solo lectura, y devuelven un informe con formato fijo |
| **Decisor** | fork del centro | **Opus 5.5 en High** | razona cada decisión con todo el contexto del centro y devuelve un veredicto |

Regla de oro: el centro **no toca** las ramas de otros. Nada de `checkout`, `stash`, `rebase`, `merge`, `push`, `reset` ni edición de archivos en worktrees ajenos. Todo lo que cambie una rama ajena lo aprueba el usuario de forma explícita (paso 7).

## 0. Argumentos

- `<proyecto>`: nombre o ruta (p. ej. `harness`). Si no se da, usa el repo del directorio actual. Si la sesión está en una carpeta que no es el proyecto, muévela con `change_directory` antes de leer nada.
- `--ventana`: cuánto tiempo atrás cuenta como "trabajando ahora". Por defecto **72h**.
- `--ramas`: lista explícita; si se da, sáltate la detección y usa esas.
- `--base`: rama base explícita (ver paso 1).

## 1. Preparar el centro

1. Rama base: la de `--base` si se da. Si no, en Dev3pack es **`hackathon/dev3pack-poc`**, porque los PRs van contra ella (AGENTS.md, «Dev3pack coordination»), y las decisiones compartidas se registran en el [issue #13](https://github.com/alenware/harness/issues/13). En otro proyecto, `git symbolic-ref refs/remotes/origin/HEAD` (o `main`/`master`). Haz **un** `git fetch --all --prune` al empezar para ver ramas remotas al día; es la única escritura de refs que hace el centro.
2. Archivo de estado: `$(git rev-parse --git-common-dir)/command-center/estado.md`. Vive dentro de `.git`, así que no ensucia el repo ni sale en diffs, y lo comparten todos los worktrees. Si existe, léelo: trae las rondas anteriores, el SHA que tenía cada rama y las decisiones tomadas.
3. **Asegurar el modelo del Decisor.** Un fork hereda el modelo y el esfuerzo del centro, y la herramienta Agent ignora `model` y `effort` en un fork. Por eso el fork solo es Opus 5.5 High si el centro lo es:
   - Comprueba el modelo del centro (está en tu propio prompt de sistema: debe ser `claude-opus-5-5`).
   - En la app de escritorio, si el modelo o el esfuerzo no son esos, propón al usuario cambiarlos con `set_session_model` (Opus 5.5) y `set_session_effort` (`high`) sobre esta sesión. Aplican desde el siguiente turno.
   - En la CLI, pídele que elija Opus 5.5 con `/model` y esfuerzo High.
   - Anota en `estado.md` el **modo del Decisor**: `fork` si el centro está confirmado en Opus 5.5 + High; `respaldo` si no (ver paso 5).

## 2. Detectar las ramas que están trabajando

Una rama está **activa** si cumple al menos una:

- Tiene un worktree con cambios sin commitear: `git worktree list --porcelain`, y para cada ruta `git -C <ruta> status --porcelain`.
- Tiene commits dentro de la ventana: `git for-each-ref --sort=-committerdate --format='%(refname:short)|%(committerdate:iso8601)|%(authorname)|%(objectname:short)' refs/heads refs/remotes`.
- Tiene un PR abierto: `gh pr list --state open --json number,headRefName,title,updatedAt,isDraft` (si `gh` está disponible).
- Tiene una sesión de agente encima: en la app, `list_sessions` (sesiones en ese repo o sus worktrees) y `ListAgents`; worktrees de Codex en `~/.codex/worktrees/<proyecto>-*`.

- Está en la sección `## Conversaciones agregadas` de `estado.md`: conversaciones que la skill `evaluator` adoptó aunque esta sesión no las lanzara o no tengan rama. Para cada una, lee su ficha (`evaluator/<sessionId>.md` en el mismo `git-common-dir`) y úsala como su informe si la última ronda es posterior a su último commit; si no, pide una ronda de `evaluator` en lugar de mandar un explorador.

Descarta: la rama base, la rama del propio centro, las ya mergeadas en la base (`git branch -a --merged <base>`) y los duplicados local/remoto (quédate con el SHA más nuevo y anota si local y remoto divergen).

Muestra la lista al usuario en una tabla (rama · último commit · autor/sesión · worktree · PR · por qué cuenta como activa). Si salen más de **8**, lanza las 8 más recientes y pregunta por el resto: cada explorador cuesta tokens.

## 3. Lanzar los exploradores (Sonnet)

Un `Agent` por rama, **todos en el mismo mensaje** para que corran en paralelo, con:

- `subagent_type: "general-purpose"`
- `model: "sonnet"`
- `description: "Explorar rama <rama>"`

Cada explorador recibe este brief (rellena los `<...>`; no le pases tus hipótesis sobre la rama, solo los hechos):

```
Eres un explorador del centro de mando del proyecto <proyecto> (repo en <ruta_repo>).
Revisa UNA rama: <rama> (SHA <sha>), comparada con la base <base>.
Worktree de la rama, si existe: <ruta_worktree o "ninguno">.
PR asociado, si existe: <url o "ninguno">.

SOLO LECTURA. Prohibido: checkout, switch, stash, commit, merge, rebase, reset, push,
fetch, editar o crear archivos. Lee con: git log <base>..<rama>, git diff <base>...<rama>,
git show <rama>:<ruta>, git -C <worktree> status / diff, y Read/Grep sobre el worktree.
Si hay PR: gh pr view y gh pr checks (solo lectura).

Devuelve EXACTAMENTE este formato, en español, máximo ~400 palabras:

RAMA: <rama> @ <sha>
OBJETIVO: qué intenta conseguir la rama, en una frase, deducido de commits, PR y código.
ESTADO: avanzando | estancada | lista para merge | rota | abandonada  — y por qué.
COMMITS: nº desde la base, fecha del último, ¿hay cambios sin commitear en el worktree?
ARCHIVOS: lista de rutas tocadas (git diff --name-only <base>...<rama>), marcando las críticas
  (migraciones, esquemas, auth, config, contratos de API, dependencias).
TESTS/CI: qué tests añade o cambia; estado de CI si hay PR. No lances suites largas.
RIESGOS: lo que puede romper a otras ramas o a la base, con archivo:línea.
DEPENDENCIAS: si asume algo que aún no está en la base (otra rama, una migración, una env var).
PREGUNTAS ABIERTAS: decisiones que la rama deja sin tomar o toma de forma discutible.
EVIDENCIA: los comandos que ejecutaste.
No opines sobre otras ramas: no las conoces.
```

Mientras corren, el centro no espera ocioso: calcula los cruces del paso 4.

## 4. Cruzar (lo hace el centro, no los exploradores)

Los cruces se calculan con git, no a ojo:

- **Solapes de archivos**: `git diff --name-only <base>...<rama>` por rama e intersección por pares.
- **Conflictos reales**: `git merge-tree --write-tree <rama_a> <rama_b>` (git ≥ 2.38) para cada par que solapa, y también `<base>` contra cada rama. No toca el árbol de trabajo. Si sale conflicto, anota los archivos.
- **Zonas calientes**: archivos que tocan 3 o más ramas, migraciones con numeración que choca, cambios en dependencias o en contratos compartidos.

Con los informes y los cruces, construye el **tablero** y escríbelo en `estado.md` (y muéstralo al usuario):

1. Tabla de ramas: rama · objetivo · estado · riesgo (alto/medio/bajo) · bloqueada por.
2. Diagrama Mermaid de relaciones: un nodo por rama, aristas `solapa`, `conflicto`, `depende de`.
3. Lista de **decisiones pendientes** detectadas (paso 5).

Si un informe no encaja con lo que ves en git (dice "sin conflictos" y `merge-tree` los encuentra), manda la evidencia de vuelta a ese explorador con `SendMessage` y pídele que lo revise; no lo corrijas en silencio.

## 5. Decisiones → Decisor (fork Opus 5.5 High)

Es **decisión** todo lo que cambia qué hace una rama o cómo llega a la base: orden de merge, qué enfoque gana cuando dos ramas resuelven lo mismo, cómo resolver un conflicto entre ramas, parar, partir o redirigir una rama, cambios de alcance, prioridades, si algo se mergea ya o espera. **No** es decisión una pregunta de hecho (¿qué toca esta rama?): eso lo resuelve el centro o un explorador.

Para cada decisión (o un lote de decisiones relacionadas):

**Modo `fork`** (centro confirmado en Opus 5.5 + High):

```
Agent({
  subagent_type: "fork",
  description: "Decidir <tema corto>",
  prompt: <brief del Decisor>
})
```

El fork ya tiene toda la conversación (informes, cruces, tablero), así que el brief solo formula la decisión.

**Modo `respaldo`** (no se puede garantizar Opus 5.5 High en el centro): un agente nuevo con el modelo y esfuerzo fijados, y como no hereda contexto, el brief incluye los informes relevantes completos y los resultados de `merge-tree`:

```
Agent({
  subagent_type: "general-purpose",
  model: "opus",
  effort: "high",
  description: "Decidir <tema corto>",
  prompt: <brief del Decisor + informes + cruces>
})
```

Brief del Decisor:

```
Eres el Decisor del centro de mando de <proyecto>. No ejecutas nada: decides y justificas.
DECISIÓN: <la pregunta, en una frase>
OPCIONES QUE VE EL CENTRO: <A, B, C...; puedes proponer otra>
RESTRICCIONES: <plazos, lo que el usuario ya decidió, lo que no se puede tocar>
EVIDENCIA: <rutas, SHAs, archivos en conflicto; o los informes pegados en modo respaldo>

Verifica tú mismo lo que importe (git en solo lectura) antes de fiarte de los informes.
Devuelve:
VEREDICTO: la opción elegida, en una frase.
POR QUÉ: los 2-4 argumentos decisivos, con evidencia.
DESCARTADAS: cada opción descartada y la razón.
ACCIONES POR RAMA: qué tiene que hacer cada rama afectada, en orden.
RIESGOS Y REVERSIÓN: qué puede salir mal y cómo se deshace.
CONFIANZA: alta/media/baja y qué dato la subiría.
```

Lanza las decisiones independientes en paralelo (varios forks en el mismo mensaje). Si el centro no está de acuerdo con un veredicto, devuélvele la objeción **una vez** con `SendMessage`; si sigue en desacuerdo, presenta al usuario las dos posturas en lugar de elegir en silencio.

## 6. Presentar al usuario

Por cada decisión: veredicto, por qué, acciones por rama y confianza, en pocas líneas. Deja claro qué es veredicto del Decisor y qué es opinión del centro. Registra cada decisión en `estado.md` (fecha, ramas, veredicto, modo del Decisor, aprobada o no). Si el proyecto usa la base «Decisiones» de Notion, ofrece registrarla con la skill `notioned` cuando el usuario la apruebe.

## 7. Ejecutar (solo con aprobación)

El centro puede hacer sin preguntar: leer, `git fetch`, `merge-tree`, escribir `estado.md`, lanzar exploradores y decisores.

Necesita el **sí explícito del usuario**, acción por acción: mergear, rebasear o pushear cualquier rama, borrar ramas, cerrar o comentar PRs, y mandar instrucciones a la sesión que trabaja en una rama (`SendMessage` / `send_message` a esa sesión). Al pedir el sí, di exactamente qué se hará y en qué rama. Después, informa de lo hecho y actualiza el tablero.

## 8. Rondas siguientes

Cuando el usuario pida otra pasada ("¿cómo va?", "otra ronda"), no lo relances todo:

- Vuelve a detectar ramas (paso 2) y compara cada SHA con el guardado en `estado.md`.
- Relanza exploradores solo en ramas nuevas o con commits nuevos; para el resto reutiliza el informe anterior y dilo.
- Recalcula los cruces (son baratos) y revisa si alguna decisión aprobada ya no se sostiene.

Si el usuario quiere vigilancia continua, propón `/loop` con esta skill en lugar de sondear por tu cuenta.

## Errores que hay que evitar

- Hacer `checkout` de una rama ajena "solo para mirar": cambia el worktree de otra sesión. Usa `git show <rama>:<ruta>` o lee su worktree.
- Lanzar el Decisor como `fork` sin haber confirmado Opus 5.5 + High en el centro: el fork heredaría otro modelo sin avisar. En la duda, modo `respaldo`.
- Pasar a los exploradores la conclusión que esperas: vuelven confirmándola. Dales hechos y el formato.
- Fiarse de un informe sin contrastarlo con `merge-tree` y `git diff`.
- Ejecutar el veredicto del Decisor sin el sí del usuario.
