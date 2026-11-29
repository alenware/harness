import Base
import ./SPEC.bend as S

# limit_speed(current, target, max_speed, max_step): None when the input is
# invalid, else the value closest to target within both limits.
def sel(c: Bool, x: S.Z, y: S.Z) -> S.Z:
  match c:
    case True{}:
      x
    case False{}:
      y

def zmax(+a: S.Z, +b: S.Z) -> S.Z:
  sel(S.Z.le(a, b), b, a)

def zmin(+a: S.Z, +b: S.Z) -> S.Z:
  sel(S.Z.le(a, b), a, b)

def low(+c: S.Z, +ms: Nat, +st: Nat) -> S.Z:
  zmax(S.Z.neg(ms), S.Z.sub(c, st))

def high(+c: S.Z, +ms: Nat, +st: Nat) -> S.Z:
  zmin(S.Pos{ms}, S.Z.add(c, st))

# Planted bug, as in planted/limiter.py: a too-fast target becomes +max_speed,
# so a too-fast reverse target turns forward.
def core(+c: S.Z, +t: S.Z, +ms: Nat, +st: Nat) -> S.Z:
  zmin(zmax(sel(Bool.and(S.Z.le(S.Z.neg(ms), t), S.Z.le(t, S.Pos{ms})), t, S.Pos{ms}), S.Z.sub(c, st)), S.Z.add(c, st))

def wrap(ok: Bool, r: S.Z) -> Maybe<S.Z>:
  match ok:
    case True{}:
      Some{r}
    case False{}:
      None{}

def limit_speed(+c: S.Z, +t: S.Z, +ms: Nat, +st: Nat) -> Maybe<S.Z>:
  wrap(S.valid(c, ms, st), core(c, t, ms, st))
