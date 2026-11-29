import Base
import ./SPEC.bend as S
import ./CANDIDATE.bend as C

# limit_speed(current=0, target=-2, max_speed=1, max_step=1); Neg{1} is -2.
def main() -> Maybe<S.Z>:
  C.limit_speed(S.Pos{0n}, S.Neg{1n}, 1n, 1n)
