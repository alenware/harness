# Robótica: una tarea de control bajo los mismos gates

Prueba de concepto para Dev3pack. Muestra que Harness juzga código de control
de un robot igual que cualquier otro código: el agente no ve los tests ocultos
y el candidato solo pasa si cumple las reglas de seguridad para todas las
entradas que generan Hypothesis y el fuzzer.

No hay robot ni simulador. Lo que se verifica es una función de control.

## La tarea: `speed-limiter`

`limit_speed(current, target, max_speed, max_step) -> int` recibe la velocidad
actual de un robot móvil y la que pide el planificador (mm/s, negativo es
marcha atrás) y devuelve la orden para este ciclo. Reglas:

- nunca supera `max_speed` en ningún sentido;
- nunca cambia más de `max_step` en un ciclo;
- nunca se aleja del objetivo;
- es el valor permitido más cercano al objetivo;
- configuración o estado inválidos dan `ValueError`.

El enunciado que ve el agente está en
[speed-limiter/instruction.md](speed-limiter/instruction.md).

## Qué hay en la carpeta

```
speed-limiter/
  task.toml        gates, límites y dónde debe fallar el candidato con el fallo
  instruction.md   lo que lee el agente
  repo/            el workspace inicial (función sin implementar, tests públicos)
  hidden/          tests, propiedades y fuzz que el agente no ve
  planted/         candidato con un fallo puesto a propósito
  oracle/          candidato correcto
```

El fallo de `planted/`: si el planificador pide una marcha atrás más rápida que
el límite, el recorte pierde el signo y la orden sale hacia delante. Los cinco
tests ocultos no lo detectan; la propiedad "nunca se aleja del objetivo" sí.

## Cómo ejecutarla

Desde la raíz del repositorio. Hace falta Docker con la imagen de gates
(`uv run harness image`).

```bash
uv run harness tasks validate poc/dev3pack/robotics/speed-limiter

uv run harness run poc/dev3pack/robotics/speed-limiter --backend scripted \
  --option steps=planted,oracle --runner docker --out poc/dev3pack/out/speed-limiter
```

`scripted` no usa ningún modelo: entrega primero `planted/` y después
`oracle/`, para repetir siempre la misma demo.

## Resultado (28 nov 2026)

`tasks validate`: el oracle pasa todos los gates, el repo sin tocar falla en
`tests` y el candidato con el fallo pasa `tests` y falla en `properties`.

`run`: resuelto en 2 rondas.

| Ronda | protected | tests | types | properties | fuzz |
|---|---|---|---|---|---|
| 1 (`planted`) | pasa | pasa (5) | pasa | **falla** | no se ejecuta |
| 2 (`oracle`) | pasa | pasa (5) | pasa | pasa (4) | pasa (50 000 ejecuciones) |

Contraejemplo de la ronda 1, tal como lo recibe el agente:

```
AssertionError: asked to go slower or reverse, but speed went from 0 to 1
test_robot_never_moves_away_from_the_target(current=0, target=-2, max_speed=1, max_step=1)
```

## Cómo encaja con el pago

En el programa de Solana ([../program](../program/README.md)), la ronda 1
sería una atestación con máscara 7 (`Blocked`) y la ronda 2 una con máscara 31
que un revisor puede aprobar. Con un bounty abierto para esa tarea, el pago al
autor solo sale tras esa aprobación.

Ese último paso no está conectado todavía: esta tarea no se ha pasado por el
revisor de Rust ni se ha atestiguado en la cadena. Las reglas del pago se
prueban aparte, en las escenas de LiteSVM del programa.
