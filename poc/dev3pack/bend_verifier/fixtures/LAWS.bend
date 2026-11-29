import Base
import ./DOMAIN.bend as D
import ./CANDIDATE.bend as Candidate

# The buyer's reference projects the target into the intersection of
# [-max_speed, max_speed] and [current - max_step, current + max_step].
def reference_state(valid: Bool, +current: D.Speed, target: D.Speed, +speed: Nat, +step: Nat) -> D.Outcome:
  match valid:
    case True{}:
      D.command(D.maximum(
        D.maximum(D.shift_down(D.forward(0n), speed), D.shift_down(current, step)),
        D.minimum(D.minimum(D.forward(speed), D.shift_up(current, step)), target)))
    case False{}:
      D.invalid()

def reference_config(speed: Maybe<Nat>, step: Maybe<Nat>, +current: D.Speed, target: D.Speed) -> D.Outcome:
  match speed step:
    case Some{+limit} Some{change}:
      reference_state(Nat.is_le(D.magnitude(current), limit), current, target, limit, change)
    case _ _:
      D.invalid()

def expected(current: D.Speed, target: D.Speed, max_speed: D.Speed, max_step: D.Speed) -> D.Outcome:
  reference_config(D.positive(max_speed), D.positive(max_step), current, target)

law follows_reference:
  for +current: D.Speed
  for +target: D.Speed
  for +max_speed: D.Speed
  for +max_step: D.Speed
  {Candidate.limit_speed(current, target, max_speed, max_step) == expected(current, target, max_speed, max_step) : D.Outcome}

law moves_toward_reverse_target:
  {Candidate.limit_speed(D.forward(0n), D.reverse(1n), D.forward(1n), D.forward(1n)) == D.command(D.reverse(0n)) : D.Outcome}

law obeys_step_limit:
  {Candidate.limit_speed(D.forward(2n), D.forward(20n), D.forward(10n), D.forward(3n)) == D.command(D.forward(5n)) : D.Outcome}

law obeys_speed_limit:
  {Candidate.limit_speed(D.forward(2n), D.forward(20n), D.forward(3n), D.forward(10n)) == D.command(D.forward(3n)) : D.Outcome}

law crosses_zero_toward_target:
  {Candidate.limit_speed(D.reverse(2n), D.forward(2n), D.forward(10n), D.forward(4n)) == D.command(D.forward(1n)) : D.Outcome}

law rejects_zero_speed_limit:
  {Candidate.limit_speed(D.forward(0n), D.forward(1n), D.forward(0n), D.forward(1n)) == D.invalid() : D.Outcome}

law rejects_negative_step_limit:
  {Candidate.limit_speed(D.forward(0n), D.forward(1n), D.forward(1n), D.reverse(0n)) == D.invalid() : D.Outcome}

law rejects_outside_speed_limit:
  {Candidate.limit_speed(D.reverse(2n), D.forward(0n), D.forward(2n), D.forward(1n)) == D.invalid() : D.Outcome}
