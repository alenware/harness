import Base
import ./DOMAIN.bend as D

def limit_valid(+current: D.Speed, target: D.Speed, +speed: Nat, +step: Nat) -> D.Outcome:
  lower = D.maximum(D.shift_down(D.forward(0n), speed), D.shift_down(current, step))
  upper = D.minimum(D.forward(speed), D.shift_up(current, step))
  D.command(D.maximum(lower, D.minimum(upper, target)))

def limit_state(ok: Bool, current: D.Speed, target: D.Speed, speed: Nat, step: Nat) -> D.Outcome:
  match ok:
    case True{}:
      limit_valid(current, target, speed, step)
    case False{}:
      D.invalid()

def limit_config(speed: Maybe<Nat>, step: Maybe<Nat>, +current: D.Speed, target: D.Speed) -> D.Outcome:
  match speed step:
    case Some{+limit} Some{change}:
      limit_state(Nat.is_le(D.magnitude(current), limit), current, target, limit, change)
    case _ _:
      D.invalid()

def limit_speed(current: D.Speed, target: D.Speed, max_speed: D.Speed, max_step: D.Speed) -> D.Outcome:
  limit_config(D.positive(max_speed), D.positive(max_step), current, target)
