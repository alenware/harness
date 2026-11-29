# speed-limiter con prueba en Bend 2

`limit_speed` de la tarea `robotics/speed-limiter`, escrito en Bend 2 con una
prueba de que cumple las reglas de `instruction.md`. Es la prueba de concepto
del bounty con prueba del #13: el comprador congela las leyes, el autor entrega
el código y la prueba, y el verificador ejecuta `bend PROOF.bend --verdict`.

| Archivo | Quién lo escribe | Qué es |
|---|---|---|
| `SPEC.bend` | comprador | Enteros con signo exactos (`Pos{n}` es n, `Neg{n}` es -(n+1)), entrada válida y valor admitido |
| `LAWS.bend` | comprador | Las 11 leyes |
| `CANDIDATE.bend` | autor | `limit_speed`, el `oracle` traducido a Bend |
| `PROOF.bend` | autor | Una prueba por ley, más sus lemas |
| `cases/` | — | Candidatos que deben fallar: `planted` (el de `planted/limiter.py`) y `swapped` (min y max cambiados) |
| `RUN.bend` | — | Ejecuta el testigo `(0, -2, 1, 1)` |

## Las leyes

| Regla de `instruction.md` | Leyes |
|---|---|
| `-max_speed <= result <= max_speed` | `speed_lo`, `speed_hi` |
| `abs(result - current) <= max_step` | `step_lo`, `step_hi` |
| Nunca se aleja del objetivo | `toward_down`, `toward_up` |
| El valor admitido más cercano a `target` | `closest_exact`, `closest_above`, `closest_below` |
| Entrada inválida: no hay orden; válida: sí | `rejects_invalid`, `accepts_valid` |

Una entrada inválida devuelve `None` en lugar de lanzar `ValueError`, porque
Bend no tiene excepciones. `max_speed` y `max_step` son `Nat`, así que un valor
negativo no se puede representar; el caso 0 sí se rechaza.

## Comprobarlo

Necesita Linux, macOS o WSL, [Bend 2.0.40](https://bend-lang.com) y Lean 4.34.0
(con `elan`), que `--verdict` usa para el kernel BendTT.

```bash
bash poc/dev3pack/proof/speed-limiter/check.sh
```

Salida esperada:

```text
ok    candidate (exit 0)
ok    planted (exit 1)
ok    swapped (exit 1)
ok    open-law (exit 1)
witness (0, -2, 1, 1): Some{SPEC.Neg{0n}}
```

El testigo da -1 con este candidato; el plantado da +1. Sin `--verdict`, `bend`
también imprime `ALL PROOFS CHECK`: el verificador tiene que exigir `--verdict`
y el código de salida 0.
