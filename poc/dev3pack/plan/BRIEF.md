# Brief del rediseño: qué hay que construir y quién hace qué

Documento para el equipo (dos personas). Se puede leer sin haber seguido las
conversaciones anteriores. La versión larga, con diagramas, está en
[Harness-plan-rediseno.pdf](Harness-plan-rediseno.pdf).

**Estado: propuesta.** Nada de lo que se describe en "Qué vamos a construir"
existe todavía. El PDF es anterior a dos decisiones de este brief (el
preparador de tareas y el reparto); donde no coincidan, vale este brief.

## Contexto

Harness da una tarea a un agente de código y juzga el resultado con cinco
comprobaciones automáticas ("gates"), en este orden: archivos protegidos,
tests ocultos, tipos, propiedades (Hypothesis) y fuzzing. El agente no ve los
tests ocultos. Está escrito en Python y funciona hoy.

Lo presentamos al hackathon Dev3pack. Para eso hay una prueba de concepto en
`poc/dev3pack/`:

- `program/`: un programa de Solana (`harness_attest`, Anchor) que registra el
  resultado de los gates y libera un pago (bounty) al autor de un candidato
  aprobado. No está desplegado. Tiene 29 pruebas, 11 de ellas contra el
  programa compilado en LiteSVM.
- `robotics/speed-limiter/`: una tarea de control de un robot. Incluye un
  candidato con un fallo puesto a propósito (`planted/`) y uno correcto
  (`oracle/`). El fallo pasa los tests ocultos y lo detecta una propiedad, con
  la entrada `current=0, target=-2, max_speed=1, max_step=1`.

## El problema del diseño actual

El programa no puede ejecutar los gates. Guarda lo que le dice un firmante
autorizado (el runner) y paga según eso. Hay que fiarse de cuatro cosas:

1. El runner dice la verdad sobre qué gates pasaron.
2. El autor es quien el runner declara; el autor no firma.
3. El runner y el revisor no se ponen de acuerdo para aprobar cualquier cosa.
4. Se juzgó con los tests que el comprador tenía en mente; el bounty no los fija.

Quien pone dinero y no conoce al runner no gana nada con eso.

## La idea

Que un candidato pasa es una afirmación: comprobarla exige ejecutar todos los
gates. Que un candidato falla se puede probar con una sola entrada. Esa prueba
sí cabe en una transacción.

Por eso el pago deja de depender de que alguien diga "pasa" y pasa a depender
de que nadie haya podido probar que falla:

1. **Comprador.** Escribe las reglas que quiere. Un agente prepara el entorno
   (enunciado, tests ocultos, propiedades). El comprador lo revisa y abre el
   bounty: el programa bloquea el SOL y guarda los digests de lo generado, para
   que nadie cambie las reglas después.
2. **Autor.** Envía su candidato y lo firma él mismo.
3. **Runner.** Cualquiera puede serlo. Publica el veredicto y deposita una
   fianza en SOL.
4. **Ventana de disputa.** Cualquiera puede volver a ejecutar los gates. Si
   encuentra una entrada que rompe una regla, la envía al programa. El programa
   ejecuta el candidato con esa entrada y evalúa la regla.
5. **Final.** Si la regla se rompe, el runner pierde la fianza a favor de quien
   lo probó y el candidato queda anulado. Si la ventana se cierra sin disputa
   ganada, el programa paga al autor y devuelve la fianza.

Límites que decimos tal cual:

- La disputa en una transacción solo sirve para reglas del tipo "nunca pasa X"
  sobre las entradas y la salida de una función. El resto necesita volver a
  ejecutar todo y un jurado; eso es una segunda capa y no es lo primero.
- Si nadie vuelve a ejecutar durante la ventana, un veredicto falso se queda.
- Si el agente traduce mal las reglas, un candidato malo cobra de forma
  legítima. Por eso el comprador aprueba el entorno antes de bloquear el dinero.

## Qué vamos a construir

| Pieza | Qué es | Dónde |
|---|---|---|
| Contrato | Formato de las cuentas, interfaz que expone un candidato, formato de las reglas y codificación del contraejemplo. Solo definiciones | [CONTRACT.md](CONTRACT.md) |
| Medición | Cuánto cómputo gasta una disputa mínima en LiteSVM | `poc/dev3pack/program/` |
| Escrow con fianza | Reglas fijadas en el bounty, candidato firmado por el autor, veredicto con fianza, ventana y pago | `poc/dev3pack/program/` |
| Prueba de fallo | La propiedad de `speed-limiter` en Rust, los dos candidatos como programas y la instrucción de disputa | `poc/dev3pack/program/` |
| Preparador | De reglas escritas a tests, propiedades de Hypothesis y propiedad en Rust | `poc/dev3pack/` (Python) |
| Re-ejecución | Comando que vuelve a ejecutar los gates y, si hay fallo, prepara la disputa | `poc/dev3pack/` (Python) |
| Cliente | Comandos en TypeScript para cada paso del flujo | `poc/dev3pack/program/client/` |
| Entrega | Deck, README y vídeo de menos de 3 minutos | `poc/dev3pack/` |

Nada de esto toca `src/harness`.

### Las escenas que deben pasar

Son el criterio de "terminado". Primero en LiteSVM y después en devnet.

1. **Camino honesto.** Candidato correcto, nadie disputa: el autor cobra y el
   runner recupera la fianza.
2. **El runner miente.** Veredicto "pasa" sobre `planted`; un retador envía la
   entrada de arriba: fianza al retador, candidato anulado, bounty bloqueado.
3. **Disputa falsa.** Alguien disputa el candidato correcto: la transacción
   falla y no cambia ningún saldo.
4. **Cobro antes de tiempo.** Con la ventana abierta: rechazado.
5. **Reglas distintas.** Veredicto calculado con otros tests u otra imagen:
   rechazado, los digests no coinciden.
6. **De la regla al pago.** Reglas escritas → entorno generado → `planted`
   disputado → `oracle` cobra.

## Reparto

Dos personas, cada una con su agente. El programa de Solana tiene un solo
dueño para que no haya conflictos: el escrow y la disputa tocan los mismos
archivos.

- **Persona A (con Claude):** todo lo que va fuera de la cadena.
- **Persona B (con Codex):** todo el programa de Solana.

| Fase | Persona A + Claude | Persona B + Codex | Terminada cuando |
|---|---|---|---|
| 0 · Contrato | Escribe el contrato | Mide el cómputo de una disputa mínima | El contrato está fusionado y hay un número medido |
| 1 · Piezas | Preparador y comando de re-ejecución | Escrow con fianza (escenas 1, 4, 5) y prueba de fallo (escenas 2, 3) | Las cinco escenas pasan en LiteSVM y `speed-limiter` sale generada desde sus reglas |
| 2 · Integración | Cliente TypeScript | Ajustes del programa que pida el cliente | La escena 6 pasa en LiteSVM |
| 3 · Devnet | Scripts y evidencias | Despliegue y wallets, hechos a mano | Hay firmas reales de las seis escenas |
| 4 · Entrega | Deck, README y guion del vídeo | Revisión técnica de lo que se afirma | Cada afirmación tiene una ejecución detrás |

La fase 0 va antes que nada porque decide el diseño: si la disputa no cabe en
el cómputo de una transacción, el candidato se compila dentro del propio
programa en vez de llamarse como programa aparte.

La pieza que une los dos lados es la propiedad en Rust: el preparador la genera
y el programa la consume. Su formato se fija en el contrato.

### Primeros pasos

1. A: PR con el contrato. Sin lógica.
2. B: medición del cómputo, en paralelo, con un candidato y una propiedad
   escritos a mano.
3. B: con el contrato fusionado, empieza por la prueba de fallo (escenas 2 y
   3), que se puede probar sin el escrow.

## Reglas de trabajo

Las del repositorio están en [AGENTS.md](../../../AGENTS.md). Las que más
afectan aquí:

- Un PR resuelve una cosa y no pasa de 250 líneas cambiadas. Menos en el código
  que mueve dinero.
- Quien revisa usa un modelo distinto de quien construyó: lo de Codex lo revisa
  Claude y al revés.
- Nadie hace push a `main`.
- Las wallets, las claves y el despliegue los maneja una persona, no un agente.
- Las pruebas no usan red ni un modelo real.

## Preguntas abiertas

| Pregunta | Qué haremos |
|---|---|
| ¿Cabe una disputa en el límite de cómputo de una transacción? | Se mide en la fase 0 |
| ¿Cómo se liga el programa candidato a su código fuente? | Para el hackathon, se fija la dirección del programa y no debe ser actualizable. Una compilación verificable queda para después |
| ¿Cuándo se publican los tests ocultos? | Al cerrar el envío de candidatos; el digest fijado impide cambiarlos |
| ¿Y si nadie vigila durante la ventana? | La fianza es el incentivo. El comprador es el primer interesado en volver a ejecutar |
| ¿Puede el comprador poner tests imposibles? | Sin resolver. Opción: exigir el digest de una solución de referencia que pasa |
| ¿Quién forma el jurado de la segunda capa? | Lo fija la política al crearse. Fuera del alcance inicial |
