# Limit the speed command of a mobile robot

A planner sends a target speed to a wheeled robot on every control tick. The
motor driver must never receive a command that breaks the safety limits, no
matter what the planner asks for.

Implement `limit_speed(current, target, max_speed, max_step) -> int` in
`src/speed_limiter/limiter.py` (re-exported from `speed_limiter`).

All values are integers in millimetres per second. Positive is forward,
negative is reverse.

- `current`: the speed the robot has now.
- `target`: the speed the planner asks for. It can be any integer.
- `max_speed`: the largest allowed speed in either direction.
- `max_step`: the largest allowed change of speed in one tick.

## Requirements

- The result is the speed to command on this tick. It is the value closest to
  `target` that satisfies both limits:
  - `-max_speed <= result <= max_speed`
  - `abs(result - current) <= max_step`
- The robot never moves away from the target: if `target <= current` then
  `result <= current`, and if `target >= current` then `result >= current`.
- Raise `ValueError` (never any other exception) when the configuration or the
  state is invalid:
  - `max_speed <= 0`
  - `max_step <= 0`
  - `abs(current) > max_speed`
- Keep the code strictly typed (`mypy --strict` must pass on `src`).
- Do not modify files in `tests/` or `pyproject.toml`.
