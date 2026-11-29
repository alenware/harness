import Base
import ./SPEC.bend as S
import ./CANDIDATE.bend as C

# Laws of limit_speed, from instruction.md. Written and frozen by the buyer.

# LAW: An invalid configuration or state gives no command.
law rejects_invalid:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == False{} : Bool} -> {S.is_some(C.limit_speed(c, t, ms, st)) == False{} : Bool}

# LAW: A valid one always gives a command.
law accepts_valid:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.is_some(C.limit_speed(c, t, ms, st)) == True{} : Bool}

# LAW: -max_speed <= result.
law speed_lo:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(S.Z.neg(ms), S.get(C.limit_speed(c, t, ms, st), c)) == True{} : Bool}

# LAW: result <= max_speed.
law speed_hi:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(S.get(C.limit_speed(c, t, ms, st), c), S.Pos{ms}) == True{} : Bool}

# LAW: current - max_step <= result.
law step_lo:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(S.Z.sub(c, st), S.get(C.limit_speed(c, t, ms, st), c)) == True{} : Bool}

# LAW: result <= current + max_step.
law step_hi:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(S.get(C.limit_speed(c, t, ms, st), c), S.Z.add(c, st)) == True{} : Bool}

# LAW: If target <= current then result <= current.
law toward_down:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(t, c) == True{} : Bool} -> {S.Z.le(S.get(C.limit_speed(c, t, ms, st), c), c) == True{} : Bool}

# LAW: If target >= current then result >= current.
law toward_up:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(c, t) == True{} : Bool} -> {S.Z.le(c, S.get(C.limit_speed(c, t, ms, st), c)) == True{} : Bool}

# LAW: the result is the allowed value closest to target. Together with the
# four bounds above, these three laws say exactly that.
# If target is allowed, the result is target.
law closest_exact:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.adm(t, c, ms, st) == True{} : Bool} -> {S.get(C.limit_speed(c, t, ms, st), c) == t : S.Z}

# If the result is above target, no allowed value is below the result.
law closest_above:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  for +y: S.Z
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(S.get(C.limit_speed(c, t, ms, st), c), t) == False{} : Bool} -> {S.adm(y, c, ms, st) == True{} : Bool} -> {S.Z.le(S.get(C.limit_speed(c, t, ms, st), c), y) == True{} : Bool}

# If the result is below target, no allowed value is above the result.
law closest_below:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  for +y: S.Z
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(t, S.get(C.limit_speed(c, t, ms, st), c)) == False{} : Bool} -> {S.adm(y, c, ms, st) == True{} : Bool} -> {S.Z.le(y, S.get(C.limit_speed(c, t, ms, st), c)) == True{} : Bool}
