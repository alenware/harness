import Base
import ./DOMAIN.bend as D
import ./CANDIDATE.bend as Candidate
import ./LAWS.bend as Laws

law same_state:
  for +valid: Bool
  for +current: D.Speed
  for +target: D.Speed
  for +speed: Nat
  for +step: Nat
  {Candidate.limit_state(valid, current, target, speed, step) ==
    Laws.reference_state(valid, current, target, speed, step) : D.Outcome}

def same_state(valid, current, target, speed, step):
  match valid:
    case True{}:
      {==}
    case False{}:
      {==}

law same_config:
  for speed: Maybe<Nat>
  for step: Maybe<Nat>
  for +current: D.Speed
  for +target: D.Speed
  {Candidate.limit_config(speed, step, current, target) ==
    Laws.reference_config(speed, step, current, target) : D.Outcome}

def same_config(speed, step, current, target):
  match speed step:
    case None{} _:
      {==}
    case Some{_} None{}:
      {==}
    case Some{+limit} Some{change}:
      same_state(Nat.is_le(D.magnitude(current), limit), current, target, limit, change)

def Laws.follows_reference(current, target, max_speed, max_step):
  same_config(D.positive(max_speed), D.positive(max_step), current, target)

def Laws.moves_toward_reverse_target():
  {==}

def Laws.obeys_step_limit():
  {==}

def Laws.obeys_speed_limit():
  {==}

def Laws.crosses_zero_toward_target():
  {==}

def Laws.rejects_zero_speed_limit():
  {==}

def Laws.rejects_negative_step_limit():
  {==}

def Laws.rejects_outside_speed_limit():
  {==}
