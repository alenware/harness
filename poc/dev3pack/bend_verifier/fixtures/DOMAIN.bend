import Base

# The constructors have one representation for each signed integer.
# Forward{n} is n >= 0. Reverse{n} is -(n + 1).
type Speed is Data:
  Forward{magnitude: Nat}
  Reverse{predecessor: Nat}

type Outcome is Data:
  Command{speed: Speed}
  Invalid{}

def forward(n: Nat) -> Speed:
  Forward{n}

def reverse(n: Nat) -> Speed:
  Reverse{n}

def command(speed: Speed) -> Outcome:
  Command{speed}

def invalid() -> Outcome:
  Invalid{}

def positive(speed: Speed) -> Maybe<Nat>:
  match speed:
    case Forward{0n}:
      None{}
    case Forward{1n+n}:
      Some{1n+n}
    case Reverse{_}:
      None{}

def magnitude(speed: Speed) -> Nat:
  match speed:
    case Forward{n}:
      n
    case Reverse{n}:
      1n+n

def le(left: Speed, right: Speed) -> Bool:
  match left right:
    case Forward{a} Forward{b}:
      Nat.is_le(a, b)
    case Forward{_} Reverse{_}:
      False{}
    case Reverse{_} Forward{_}:
      True{}
    case Reverse{a} Reverse{b}:
      Nat.is_le(b, a)

def min_select(order: Bool, left: Speed, right: Speed) -> Speed:
  match order:
    case True{}:
      left
    case False{}:
      right

def minimum(+left: Speed, +right: Speed) -> Speed:
  min_select(le(left, right), left, right)

def maximum(+left: Speed, +right: Speed) -> Speed:
  min_select(le(left, right), right, left)

def difference_select(nonnegative: Bool, left: Nat, right: Nat) -> Speed:
  match nonnegative:
    case True{}:
      Forward{Nat.sub(left, right)}
    case False{}:
      Reverse{Nat.sub(right, 1n+left)}

def difference(+left: Nat, +right: Nat) -> Speed:
  difference_select(Nat.is_le(right, left), left, right)

def shift_up(speed: Speed, amount: Nat) -> Speed:
  match speed:
    case Forward{n}:
      Forward{Nat.add(n, amount)}
    case Reverse{n}:
      difference(amount, 1n+n)

def shift_down(speed: Speed, amount: Nat) -> Speed:
  match speed:
    case Forward{n}:
      difference(n, amount)
    case Reverse{n}:
      Reverse{Nat.add(n, amount)}
