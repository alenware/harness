import Base
import ./SPEC.bend as S
import ./CANDIDATE.bend as C
import ./LAWS.bend as Laws

def disc(b: Bool) -> Type:
  match b:
    case False{}:
      Empty
    case True{}:
      Unit

def absurd_tf(h: {True{} == False{} : Bool}) -> Empty:
  %h : disc(_)
  Unit{}

def absurd_ft(h: {False{} == True{} : Bool}) -> Empty:
  absurd_tf(Equal.sym(Bool, False{}, True{}, h))

def from_empty(-A: Type, e: Empty) -> A:
  match e:

law nle_refl:
  for +n: Nat
  {Nat.is_le(n, n) == True{} : Bool}

def nle_refl(n):
  match n:
    case 0n:
      {==}
    case 1n+p:
      nle_refl(p)

law nle_succ_r:
  for +n: Nat
  {Nat.is_le(n, 1n+n) == True{} : Bool}

def nle_succ_r(n):
  match n:
    case 0n:
      {==}
    case 1n+p:
      nle_succ_r(p)

law nle_trans:
  for +a: Nat
  for +b: Nat
  for +c: Nat
  {Nat.is_le(a, b) == True{} : Bool} -> {Nat.is_le(b, c) == True{} : Bool} -> {Nat.is_le(a, c) == True{} : Bool}

def nle_trans(a, b, c):
  match a b c:
    case 0n _ 0n:
      ha => hb => {==}
    case 0n _ 1n+cp:
      ha => hb => {==}
    case 1n+ap 0n _:
      ha => hb => from_empty({Nat.is_le(1n+ap, c) == True{} : Bool}, absurd_ft(ha))
    case 1n+ap 1n+bp 0n:
      ha => hb => from_empty({Nat.is_le(1n+ap, 0n) == True{} : Bool}, absurd_ft(hb))
    case 1n+ap 1n+bp 1n+cp:
      ha => hb => nle_trans(ap, bp, cp)(ha)(hb)

law nle_total:
  for +a: Nat
  for +b: Nat
  {Nat.is_le(a, b) == False{} : Bool} -> {Nat.is_le(b, a) == True{} : Bool}

def nle_total(a, b):
  match a b:
    case 0n 0n:
      h => from_empty({Nat.is_le(0n, 0n) == True{} : Bool}, absurd_tf(h))
    case 0n 1n+bp:
      h => from_empty({Nat.is_le(1n+bp, 0n) == True{} : Bool}, absurd_tf(h))
    case 1n+ap 0n:
      h => {==}
    case 1n+ap 1n+bp:
      h => nle_total(ap, bp)(h)


law zle_refl:
  for +a: S.Z
  {S.Z.le(a, a) == True{} : Bool}

def zle_refl(a):
  match a:
    case S.Pos{x}:
      nle_refl(x)
    case S.Neg{x}:
      nle_refl(x)

law zle_trans:
  for +a: S.Z
  for +b: S.Z
  for +c: S.Z
  {S.Z.le(a, b) == True{} : Bool} -> {S.Z.le(b, c) == True{} : Bool} -> {S.Z.le(a, c) == True{} : Bool}

def zle_trans(a, b, c):
  match a b c:
    case S.Pos{x} S.Pos{y} S.Pos{z}:
      ha => hb => nle_trans(x, y, z)(ha)(hb)
    case S.Pos{x} S.Pos{y} S.Neg{z}:
      ha => hb => from_empty({S.Z.le(S.Pos{x}, S.Neg{z}) == True{} : Bool}, absurd_ft(hb))
    case S.Pos{x} S.Neg{y} _:
      ha => hb => from_empty({S.Z.le(S.Pos{x}, c) == True{} : Bool}, absurd_ft(ha))
    case S.Neg{x} S.Pos{y} S.Pos{z}:
      ha => hb => {==}
    case S.Neg{x} S.Pos{y} S.Neg{z}:
      ha => hb => from_empty({S.Z.le(S.Neg{x}, S.Neg{z}) == True{} : Bool}, absurd_ft(hb))
    case S.Neg{x} S.Neg{y} S.Pos{z}:
      ha => hb => {==}
    case S.Neg{x} S.Neg{y} S.Neg{z}:
      ha => hb => nle_trans(z, y, x)(hb)(ha)

law zle_total:
  for +a: S.Z
  for +b: S.Z
  {S.Z.le(a, b) == False{} : Bool} -> {S.Z.le(b, a) == True{} : Bool}

def zle_total(a, b):
  match a b:
    case S.Pos{x} S.Pos{y}:
      h => nle_total(x, y)(h)
    case S.Pos{x} S.Neg{y}:
      h => {==}
    case S.Neg{x} S.Pos{y}:
      h => from_empty({S.Z.le(S.Pos{y}, S.Neg{x}) == True{} : Bool}, absurd_tf(h))
    case S.Neg{x} S.Neg{y}:
      h => nle_total(y, x)(h)

law dec_le:
  for +a: S.Z
  {S.Z.le(S.Z.dec(a), a) == True{} : Bool}

def dec_le(a):
  match a:
    case S.Pos{0n}:
      {==}
    case S.Pos{1n+p}:
      nle_succ_r(p)
    case S.Neg{n}:
      nle_succ_r(n)

law le_inc:
  for +a: S.Z
  {S.Z.le(a, S.Z.inc(a)) == True{} : Bool}

def le_inc(a):
  match a:
    case S.Pos{n}:
      nle_succ_r(n)
    case S.Neg{0n}:
      {==}
    case S.Neg{1n+p}:
      nle_succ_r(p)

law sub_le:
  for +a: S.Z
  for +k: Nat
  {S.Z.le(S.Z.sub(a, k), a) == True{} : Bool}

def sub_le(a, k):
  match k:
    case 0n:
      zle_refl(a)
    case 1n+p:
      zle_trans(S.Z.dec(S.Z.sub(a, p)), S.Z.sub(a, p), a)(dec_le(S.Z.sub(a, p)))(sub_le(a, p))

law add_ge:
  for +a: S.Z
  for +k: Nat
  {S.Z.le(a, S.Z.add(a, k)) == True{} : Bool}

def add_ge(a, k):
  match k:
    case 0n:
      zle_refl(a)
    case 1n+p:
      zle_trans(a, S.Z.add(a, p), S.Z.inc(S.Z.add(a, p)))(add_ge(a, p))(le_inc(S.Z.add(a, p)))

law max_ge_l_go:
  for +a: S.Z
  for +b: S.Z
  for +b0: Bool
  {S.Z.le(a, b) == b0 : Bool} -> {S.Z.le(a, C.sel(b0, b, a)) == True{} : Bool}

def max_ge_l_go(a, b, b0):
  match b0:
    case True{}:
      e => e
    case False{}:
      e => zle_refl(a)

law max_ge_r_go:
  for +a: S.Z
  for +b: S.Z
  for +b0: Bool
  {S.Z.le(a, b) == b0 : Bool} -> {S.Z.le(b, C.sel(b0, b, a)) == True{} : Bool}

def max_ge_r_go(a, b, b0):
  match b0:
    case True{}:
      e => zle_refl(b)
    case False{}:
      e => zle_total(a, b)(e)

law min_le_l_go:
  for +a: S.Z
  for +b: S.Z
  for +b0: Bool
  {S.Z.le(a, b) == b0 : Bool} -> {S.Z.le(C.sel(b0, a, b), a) == True{} : Bool}

def min_le_l_go(a, b, b0):
  match b0:
    case True{}:
      e => zle_refl(a)
    case False{}:
      e => zle_total(a, b)(e)

law min_le_r_go:
  for +a: S.Z
  for +b: S.Z
  for +b0: Bool
  {S.Z.le(a, b) == b0 : Bool} -> {S.Z.le(C.sel(b0, a, b), b) == True{} : Bool}

def min_le_r_go(a, b, b0):
  match b0:
    case True{}:
      e => e
    case False{}:
      e => zle_refl(b)

law max_le_go:
  for +a: S.Z
  for +b: S.Z
  for +c: S.Z
  for +b0: Bool
  {S.Z.le(a, b) == b0 : Bool} -> {S.Z.le(a, c) == True{} : Bool} -> {S.Z.le(b, c) == True{} : Bool} -> {S.Z.le(C.sel(b0, b, a), c) == True{} : Bool}

def max_le_go(a, b, c, b0):
  match b0:
    case True{}:
      e => ha => hb => hb
    case False{}:
      e => ha => hb => ha

law le_min_go:
  for +a: S.Z
  for +b: S.Z
  for +c: S.Z
  for +b0: Bool
  {S.Z.le(a, b) == b0 : Bool} -> {S.Z.le(c, a) == True{} : Bool} -> {S.Z.le(c, b) == True{} : Bool} -> {S.Z.le(c, C.sel(b0, a, b)) == True{} : Bool}

def le_min_go(a, b, c, b0):
  match b0:
    case True{}:
      e => ha => hb => ha
    case False{}:
      e => ha => hb => hb

law max_ge_l:
  for +a: S.Z
  for +b: S.Z
  {S.Z.le(a, C.zmax(a, b)) == True{} : Bool}

def max_ge_l(a, b):
  max_ge_l_go(a, b, S.Z.le(a, b))({==})

law max_ge_r:
  for +a: S.Z
  for +b: S.Z
  {S.Z.le(b, C.zmax(a, b)) == True{} : Bool}

def max_ge_r(a, b):
  max_ge_r_go(a, b, S.Z.le(a, b))({==})

law min_le_l:
  for +a: S.Z
  for +b: S.Z
  {S.Z.le(C.zmin(a, b), a) == True{} : Bool}

def min_le_l(a, b):
  min_le_l_go(a, b, S.Z.le(a, b))({==})

law min_le_r:
  for +a: S.Z
  for +b: S.Z
  {S.Z.le(C.zmin(a, b), b) == True{} : Bool}

def min_le_r(a, b):
  min_le_r_go(a, b, S.Z.le(a, b))({==})

law max_le:
  for +a: S.Z
  for +b: S.Z
  for +c: S.Z
  {S.Z.le(a, c) == True{} : Bool} -> {S.Z.le(b, c) == True{} : Bool} -> {S.Z.le(C.zmax(a, b), c) == True{} : Bool}

def max_le(a, b, c):
  max_le_go(a, b, c, S.Z.le(a, b))({==})

law le_min:
  for +a: S.Z
  for +b: S.Z
  for +c: S.Z
  {S.Z.le(c, a) == True{} : Bool} -> {S.Z.le(c, b) == True{} : Bool} -> {S.Z.le(c, C.zmin(a, b)) == True{} : Bool}

def le_min(a, b, c):
  le_min_go(a, b, c, S.Z.le(a, b))({==})

law and_l:
  for +x: Bool
  for +y: Bool
  {Bool.and(x, y) == True{} : Bool} -> {x == True{} : Bool}

def and_l(x, y):
  match x:
    case True{}:
      h => {==}
    case False{}:
      h => from_empty({False{} == True{} : Bool}, absurd_ft(h))

law and_r:
  for +x: Bool
  for +y: Bool
  {Bool.and(x, y) == True{} : Bool} -> {y == True{} : Bool}

def and_r(x, y):
  match x:
    case True{}:
      h => h
    case False{}:
      h => from_empty({y == True{} : Bool}, absurd_ft(h))

law valid_lo:
  for +c: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(S.Z.neg(ms), c) == True{} : Bool}

def valid_lo(c, ms, st):
  h => and_l(S.Z.le(S.Z.neg(ms), c), S.Z.le(c, S.Pos{ms}))(and_r(Nat.is_lt(0n, st), Bool.and(S.Z.le(S.Z.neg(ms), c), S.Z.le(c, S.Pos{ms})))(and_r(Nat.is_lt(0n, ms), Bool.and(Nat.is_lt(0n, st), Bool.and(S.Z.le(S.Z.neg(ms), c), S.Z.le(c, S.Pos{ms}))))(h)))

law valid_hi:
  for +c: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool}

def valid_hi(c, ms, st):
  h => and_r(S.Z.le(S.Z.neg(ms), c), S.Z.le(c, S.Pos{ms}))(and_r(Nat.is_lt(0n, st), Bool.and(S.Z.le(S.Z.neg(ms), c), S.Z.le(c, S.Pos{ms})))(and_r(Nat.is_lt(0n, ms), Bool.and(Nat.is_lt(0n, st), Bool.and(S.Z.le(S.Z.neg(ms), c), S.Z.le(c, S.Pos{ms}))))(h)))

law low_le_c:
  for +c: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(C.low(c, ms, st), c) == True{} : Bool}

def low_le_c(c, ms, st):
  hl => max_le(S.Z.neg(ms), S.Z.sub(c, st), c)(hl)(sub_le(c, st))

law c_le_high:
  for +c: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(c, C.high(c, ms, st)) == True{} : Bool}

def c_le_high(c, ms, st):
  hu => le_min(S.Pos{ms}, S.Z.add(c, st), c)(hu)(add_ge(c, st))

law low_le_high:
  for +c: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(C.low(c, ms, st), C.high(c, ms, st)) == True{} : Bool}

def low_le_high(c, ms, st):
  hl => hu => zle_trans(C.low(c, ms, st), c, C.high(c, ms, st))(low_le_c(c, ms, st)(hl))(c_le_high(c, ms, st)(hu))

law low_le_core:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(C.low(c, ms, st), C.core(c, t, ms, st)) == True{} : Bool}

def low_le_core(c, t, ms, st):
  hl => hu => le_min(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st), C.low(c, ms, st))(max_ge_r(t, C.low(c, ms, st)))(low_le_high(c, ms, st)(hl)(hu))

law core_speed_lo:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(S.Z.neg(ms), C.core(c, t, ms, st)) == True{} : Bool}

def core_speed_lo(c, t, ms, st):
  hl => hu => zle_trans(S.Z.neg(ms), C.low(c, ms, st), C.core(c, t, ms, st))(max_ge_l(S.Z.neg(ms), S.Z.sub(c, st)))(low_le_core(c, t, ms, st)(hl)(hu))

law core_speed_hi:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(C.core(c, t, ms, st), S.Pos{ms}) == True{} : Bool}

def core_speed_hi(c, t, ms, st):
  hl => hu => zle_trans(C.core(c, t, ms, st), C.high(c, ms, st), S.Pos{ms})(min_le_r(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st)))(min_le_l(S.Pos{ms}, S.Z.add(c, st)))

law core_step_lo:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(S.Z.sub(c, st), C.core(c, t, ms, st)) == True{} : Bool}

def core_step_lo(c, t, ms, st):
  hl => hu => zle_trans(S.Z.sub(c, st), C.low(c, ms, st), C.core(c, t, ms, st))(max_ge_r(S.Z.neg(ms), S.Z.sub(c, st)))(low_le_core(c, t, ms, st)(hl)(hu))

law core_step_hi:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(C.core(c, t, ms, st), S.Z.add(c, st)) == True{} : Bool}

def core_step_hi(c, t, ms, st):
  hl => hu => zle_trans(C.core(c, t, ms, st), C.high(c, ms, st), S.Z.add(c, st))(min_le_r(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st)))(min_le_r(S.Pos{ms}, S.Z.add(c, st)))

law core_down:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(t, c) == True{} : Bool} -> {S.Z.le(C.core(c, t, ms, st), c) == True{} : Bool}

def core_down(c, t, ms, st):
  hl => h => zle_trans(C.core(c, t, ms, st), C.zmax(t, C.low(c, ms, st)), c)(min_le_l(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st)))(max_le(t, C.low(c, ms, st), c)(h)(low_le_c(c, ms, st)(hl)))

law core_up:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(c, t) == True{} : Bool} -> {S.Z.le(c, C.core(c, t, ms, st)) == True{} : Bool}

def core_up(c, t, ms, st):
  hu => h => le_min(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st), c)(zle_trans(c, t, C.zmax(t, C.low(c, ms, st)))(h)(max_ge_l(t, C.low(c, ms, st))))(c_le_high(c, ms, st)(hu))

law get_eq:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  {S.valid(c, ms, st) == True{} : Bool} -> {C.core(c, t, ms, st) == S.get(C.limit_speed(c, t, ms, st), c) : S.Z}

def get_eq(c, t, ms, st):
  h => %Equal.sym(Bool, S.valid(c, ms, st), True{}, h) : {C.core(c, t, ms, st) == S.get(C.wrap(_, C.core(c, t, ms, st)), c) : S.Z}
  {==}

def Laws.rejects_invalid(c, t, ms, st):
  h => %Equal.sym(Bool, S.valid(c, ms, st), False{}, h) : {S.is_some(C.wrap(_, C.core(c, t, ms, st))) == False{} : Bool}
  {==}

def Laws.accepts_valid(c, t, ms, st):
  h => %Equal.sym(Bool, S.valid(c, ms, st), True{}, h) : {S.is_some(C.wrap(_, C.core(c, t, ms, st))) == True{} : Bool}
  {==}

def Laws.speed_lo(c, t, ms, st):
  +h => %get_eq(c, t, ms, st)(h) : {S.Z.le(S.Z.neg(ms), _) == True{} : Bool}
  core_speed_lo(c, t, ms, st)(valid_lo(c, ms, st)(h))(valid_hi(c, ms, st)(h))

def Laws.speed_hi(c, t, ms, st):
  +h => %get_eq(c, t, ms, st)(h) : {S.Z.le(_, S.Pos{ms}) == True{} : Bool}
  core_speed_hi(c, t, ms, st)(valid_lo(c, ms, st)(h))(valid_hi(c, ms, st)(h))

def Laws.step_lo(c, t, ms, st):
  +h => %get_eq(c, t, ms, st)(h) : {S.Z.le(S.Z.sub(c, st), _) == True{} : Bool}
  core_step_lo(c, t, ms, st)(valid_lo(c, ms, st)(h))(valid_hi(c, ms, st)(h))

def Laws.step_hi(c, t, ms, st):
  +h => %get_eq(c, t, ms, st)(h) : {S.Z.le(_, S.Z.add(c, st)) == True{} : Bool}
  core_step_hi(c, t, ms, st)(valid_lo(c, ms, st)(h))(valid_hi(c, ms, st)(h))

def Laws.toward_down(c, t, ms, st):
  +h => g => %get_eq(c, t, ms, st)(h) : {S.Z.le(_, c) == True{} : Bool}
  core_down(c, t, ms, st)(valid_lo(c, ms, st)(h))(g)

def Laws.toward_up(c, t, ms, st):
  +h => g => %get_eq(c, t, ms, st)(h) : {S.Z.le(c, _) == True{} : Bool}
  core_up(c, t, ms, st)(valid_hi(c, ms, st)(h))(g)


law nle_antisym:
  for +a: Nat
  for +b: Nat
  {Nat.is_le(a, b) == True{} : Bool} -> {Nat.is_le(b, a) == True{} : Bool} -> {a == b : Nat}

def nle_antisym(a, b):
  match a b:
    case 0n 0n:
      ha => hb => {==}
    case 0n 1n+bp:
      ha => hb => from_empty({0n == 1n+bp : Nat}, absurd_ft(hb))
    case 1n+ap 0n:
      ha => hb => from_empty({1n+ap == 0n : Nat}, absurd_ft(ha))
    case 1n+ap 1n+bp:
      ha => hb => %nle_antisym(ap, bp)(ha)(hb) : {1n+ap == 1n+_ : Nat}
      {==}

law zle_antisym:
  for +a: S.Z
  for +b: S.Z
  {S.Z.le(a, b) == True{} : Bool} -> {S.Z.le(b, a) == True{} : Bool} -> {a == b : S.Z}

def zle_antisym(a, b):
  match a b:
    case S.Pos{x} S.Pos{y}:
      ha => hb => %nle_antisym(x, y)(ha)(hb) : {S.Pos{x} == S.Pos{_} : S.Z}
      {==}
    case S.Pos{x} S.Neg{y}:
      ha => hb => from_empty({S.Pos{x} == S.Neg{y} : S.Z}, absurd_ft(ha))
    case S.Neg{x} S.Pos{y}:
      ha => hb => from_empty({S.Neg{x} == S.Pos{y} : S.Z}, absurd_ft(hb))
    case S.Neg{x} S.Neg{y}:
      ha => hb => %nle_antisym(x, y)(hb)(ha) : {S.Neg{x} == S.Neg{_} : S.Z}
      {==}

law contra:
  for +x: Bool
  {x == True{} : Bool} -> {x == False{} : Bool} -> Empty

def contra(x):
  h1 => h2 => absurd_tf(Equal.trans(Bool, True{}, x, False{}, Equal.sym(Bool, x, True{}, h1), h2))

law adm_low:
  for +y: S.Z
  for +c: S.Z
  for +ms: Nat
  for +st: Nat
  {S.adm(y, c, ms, st) == True{} : Bool} -> {S.Z.le(C.low(c, ms, st), y) == True{} : Bool}

def adm_low(y, c, ms, st):
  +h => max_le(S.Z.neg(ms), S.Z.sub(c, st), y)(and_l(S.Z.le(S.Z.neg(ms), y), Bool.and(S.Z.le(y, S.Pos{ms}), Bool.and(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st)))))(h))(and_l(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st)))(and_r(S.Z.le(y, S.Pos{ms}), Bool.and(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st))))(and_r(S.Z.le(S.Z.neg(ms), y), Bool.and(S.Z.le(y, S.Pos{ms}), Bool.and(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st)))))(h))))

law adm_high:
  for +y: S.Z
  for +c: S.Z
  for +ms: Nat
  for +st: Nat
  {S.adm(y, c, ms, st) == True{} : Bool} -> {S.Z.le(y, C.high(c, ms, st)) == True{} : Bool}

def adm_high(y, c, ms, st):
  +h => le_min(S.Pos{ms}, S.Z.add(c, st), y)(and_l(S.Z.le(y, S.Pos{ms}), Bool.and(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st))))(and_r(S.Z.le(S.Z.neg(ms), y), Bool.and(S.Z.le(y, S.Pos{ms}), Bool.and(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st)))))(h)))(and_r(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st)))(and_r(S.Z.le(y, S.Pos{ms}), Bool.and(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st))))(and_r(S.Z.le(S.Z.neg(ms), y), Bool.and(S.Z.le(y, S.Pos{ms}), Bool.and(S.Z.le(S.Z.sub(c, st), y), S.Z.le(y, S.Z.add(c, st)))))(h))))

law exact_go:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  for +b1: Bool
  for +b2: Bool
  {S.Z.le(t, C.low(c, ms, st)) == b2 : Bool} -> {S.Z.le(C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st)) == b1 : Bool} -> {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(C.low(c, ms, st), t) == True{} : Bool} -> {S.Z.le(t, C.high(c, ms, st)) == True{} : Bool} -> {C.sel(b1, C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st)) == t : S.Z}

def exact_go(c, t, ms, st, b1, b2):
  match b1 b2:
    case True{} True{}:
      e2 => e1 => hl => hu => hlt => hth => zle_antisym(C.low(c, ms, st), t)(hlt)(e2)
    case True{} False{}:
      e2 => e1 => hl => hu => hlt => hth => {==}
    case False{} True{}:
      e2 => e1 => hl => hu => hlt => hth => from_empty({C.high(c, ms, st) == t : S.Z}, contra(S.Z.le(C.low(c, ms, st), C.high(c, ms, st)))(low_le_high(c, ms, st)(hl)(hu))(e1))
    case False{} False{}:
      e2 => e1 => hl => hu => hlt => hth => from_empty({C.high(c, ms, st) == t : S.Z}, contra(S.Z.le(t, C.high(c, ms, st)))(hth)(e1))

law above_go:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  for +y: S.Z
  for +b1: Bool
  for +b2: Bool
  {S.Z.le(t, C.low(c, ms, st)) == b2 : Bool} -> {S.Z.le(C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st)) == b1 : Bool} -> {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(C.sel(b1, C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st)), t) == False{} : Bool} -> {S.Z.le(C.low(c, ms, st), y) == True{} : Bool} -> {S.Z.le(C.sel(b1, C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st)), y) == True{} : Bool}

def above_go(c, t, ms, st, y, b1, b2):
  match b1 b2:
    case True{} True{}:
      e2 => e1 => hl => hu => g => hy => hy
    case True{} False{}:
      e2 => e1 => hl => hu => g => hy => from_empty({S.Z.le(t, y) == True{} : Bool}, contra(S.Z.le(t, t))(zle_refl(t))(g))
    case False{} True{}:
      e2 => e1 => hl => hu => g => hy => from_empty({S.Z.le(C.high(c, ms, st), y) == True{} : Bool}, contra(S.Z.le(C.low(c, ms, st), C.high(c, ms, st)))(low_le_high(c, ms, st)(hl)(hu))(e1))
    case False{} False{}:
      e2 => e1 => hl => hu => g => hy => from_empty({S.Z.le(C.high(c, ms, st), y) == True{} : Bool}, contra(S.Z.le(C.high(c, ms, st), t))(zle_total(t, C.high(c, ms, st))(e1))(g))

law below_go:
  for +c: S.Z
  for +t: S.Z
  for +ms: Nat
  for +st: Nat
  for +y: S.Z
  for +b1: Bool
  for +b2: Bool
  {S.Z.le(t, C.low(c, ms, st)) == b2 : Bool} -> {S.Z.le(C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st)) == b1 : Bool} -> {S.Z.le(S.Z.neg(ms), c) == True{} : Bool} -> {S.Z.le(c, S.Pos{ms}) == True{} : Bool} -> {S.Z.le(t, C.sel(b1, C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st))) == False{} : Bool} -> {S.Z.le(y, C.high(c, ms, st)) == True{} : Bool} -> {S.Z.le(y, C.sel(b1, C.sel(b2, C.low(c, ms, st), t), C.high(c, ms, st))) == True{} : Bool}

def below_go(c, t, ms, st, y, b1, b2):
  match b1 b2:
    case True{} True{}:
      e2 => e1 => hl => hu => g => hy => from_empty({S.Z.le(y, C.low(c, ms, st)) == True{} : Bool}, contra(S.Z.le(t, C.low(c, ms, st)))(e2)(g))
    case True{} False{}:
      e2 => e1 => hl => hu => g => hy => from_empty({S.Z.le(y, t) == True{} : Bool}, contra(S.Z.le(t, t))(zle_refl(t))(g))
    case False{} True{}:
      e2 => e1 => hl => hu => g => hy => hy
    case False{} False{}:
      e2 => e1 => hl => hu => g => hy => hy

def Laws.closest_exact(c, t, ms, st):
  +h => +a => %get_eq(c, t, ms, st)(h) : {_ == t : S.Z}
  exact_go(c, t, ms, st, S.Z.le(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st)), S.Z.le(t, C.low(c, ms, st)))({==})({==})(valid_lo(c, ms, st)(h))(valid_hi(c, ms, st)(h))(adm_low(t, c, ms, st)(a))(adm_high(t, c, ms, st)(a))

def Laws.closest_above(c, t, ms, st, y):
  +h => g => a => %get_eq(c, t, ms, st)(h) : {S.Z.le(_, y) == True{} : Bool}
  above_go(c, t, ms, st, y, S.Z.le(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st)), S.Z.le(t, C.low(c, ms, st)))({==})({==})(valid_lo(c, ms, st)(h))(valid_hi(c, ms, st)(h))(%Equal.sym(S.Z, C.core(c, t, ms, st), S.get(C.limit_speed(c, t, ms, st), c), get_eq(c, t, ms, st)(h)) : {S.Z.le(_, t) == False{} : Bool}; g)(adm_low(y, c, ms, st)(a))

def Laws.closest_below(c, t, ms, st, y):
  +h => g => a => %get_eq(c, t, ms, st)(h) : {S.Z.le(y, _) == True{} : Bool}
  below_go(c, t, ms, st, y, S.Z.le(C.zmax(t, C.low(c, ms, st)), C.high(c, ms, st)), S.Z.le(t, C.low(c, ms, st)))({==})({==})(valid_lo(c, ms, st)(h))(valid_hi(c, ms, st)(h))(%Equal.sym(S.Z, C.core(c, t, ms, st), S.get(C.limit_speed(c, t, ms, st), c), get_eq(c, t, ms, st)(h)) : {S.Z.le(t, _) == False{} : Bool}; g)(adm_high(y, c, ms, st)(a))
