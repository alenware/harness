import Base

# Frozen by the buyer with LAWS.bend: exact signed integers.
# Pos{n} is n and Neg{n} is -(n+1), so every integer has one form.
type Z is Data:
  Pos{n: Nat}
  Neg{n: Nat}

def Z.le(a: Z, b: Z) -> Bool:
  match a b:
    case Pos{x} Pos{y}:
      Nat.is_le(x, y)
    case Pos{x} Neg{y}:
      False{}
    case Neg{x} Pos{y}:
      True{}
    case Neg{x} Neg{y}:
      Nat.is_le(y, x)

# -n for a natural n.
def Z.neg(n: Nat) -> Z:
  match n:
    case 0n:
      Pos{0n}
    case 1n+p:
      Neg{p}

def Z.dec(a: Z) -> Z:
  match a:
    case Pos{0n}:
      Neg{0n}
    case Pos{1n+p}:
      Pos{p}
    case Neg{n}:
      Neg{1n+n}

def Z.inc(a: Z) -> Z:
  match a:
    case Pos{n}:
      Pos{1n+n}
    case Neg{0n}:
      Pos{0n}
    case Neg{1n+p}:
      Neg{p}

# a - k and a + k for a natural k.
def Z.sub(a: Z, k: Nat) -> Z:
  match k:
    case 0n:
      a
    case 1n+p:
      Z.dec(Z.sub(a, p))

def Z.add(a: Z, k: Nat) -> Z:
  match k:
    case 0n:
      a
    case 1n+p:
      Z.inc(Z.add(a, p))

def Z.lt0(n: Nat) -> Bool:
  Nat.is_lt(0n, n)

# The configuration and state are valid: max_speed > 0, max_step > 0 and
# |current| <= max_speed.
def valid(+c: Z, +ms: Nat, +st: Nat) -> Bool:
  Bool.and(Nat.is_lt(0n, ms), Bool.and(Nat.is_lt(0n, st), Bool.and(Z.le(Z.neg(ms), c), Z.le(c, Pos{ms}))))

def is_some(m: Maybe<Z>) -> Bool:
  match m:
    case None{}:
      False{}
    case Some{x}:
      True{}

def get(m: Maybe<Z>, d: Z) -> Z:
  match m:
    case None{}:
      d
    case Some{x}:
      x

# y is an allowed command: within max_speed and within max_step of current.
def adm(+y: Z, +c: Z, +ms: Nat, +st: Nat) -> Bool:
  Bool.and(Z.le(Z.neg(ms), y), Bool.and(Z.le(y, Pos{ms}), Bool.and(Z.le(Z.sub(c, st), y), Z.le(y, Z.add(c, st)))))
