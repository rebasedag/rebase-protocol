import Std

namespace Bounty

-- Native Q64.64 pool roots. A reverse pool holds wSOL as token A.
def low : Nat := 4_295_048_016
def high : Nat := 79_226_673_521_066_979_257_578_248_091
def Q : Nat := 2^64
def W : Nat := 2^128
def ceilDiv (n d : Nat) := (n + d - 1) / d

def spot (reverse : Bool) (s : Nat) : Nat :=
  if reverse then
    let top := 1_000_000 * 2^96
    (top / s * 2^32 + top % s * 2^32 / s) / s
  else
    let scaled := s * 1000
    scaled * scaled / W

def numerator (rev : Bool) (s : Nat) := (if rev then W else s*s) * 1_000_000
def denominator (rev : Bool) (s : Nat) := if rev then s*s else W

def readable (rev : Bool) (s : Nat) : Bool :=
  decide (low ≤ s ∧ s ≤ high ∧ 1 ≤ spot rev s ∧ spot rev s < Q)

def observable (rev : Bool) (s : Nat) : Prop :=
  low ≤ s ∧ s ≤ high ∧ denominator rev s ≤ numerator rev s ∧
    numerator rev s < Q * denominator rev s

def SpotLaw : Prop :=
  ∀ rev s, (0 < s → spot rev s = numerator rev s / denominator rev s) ∧
    (readable rev s = true ↔ observable rev s)

-- In base units. These are the two independently rounded withdrawal legs.
def invA (l s : Nat) := l * (high - s) / high / s
def invB (l s : Nat) := l * (s - low) / W
def inventoryX (rev : Bool) (l s : Nat) := if rev then invB l s else invA l s
def inventoryY (rev : Bool) (l s : Nat) := if rev then invA l s else invB l s

structure Book where
  pending : Nat
  accounted : Nat
  start : Nat
  budget : Nat
  last : Nat
  spent : Nat
  lastSale : Nat
  lastBuy : Nat

structure State where
  book : Book
  physical : Nat
  asset : Nat
  sol : Nat
  lastTick : Nat
  peak : Nat
  carry : Nat
  dustX : Nat
  dustY : Nat

-- Exposure and side come from the final run of the filtered series.
-- The solver supplies a projected root and redeposit liquidity if reached.
structure Tick where
  now : Nat
  peak : Nat
  economic : Nat
  exposure : Nat
  burning : Bool
  reverse : Bool
  root : Nat
  newest : Nat
  previous : Nat
  mobile : Nat
  projected : Nat
  add : Nat
  dustX : Nat
  dustY : Nat

namespace Tick

def divisor (t : Tick) := 10 * (if t.burning then 21600 else 10800) * 1_000_000_000_000
def amount (t : Tick) :=
  t.exposure / t.divisor * t.economic + t.exposure % t.divisor * t.economic / t.divisor

def conflict (t : Tick) : Bool :=
  let threshold := t.peak * 9 / 10
  decide (spot t.reverse t.root ≤ threshold ∧ max t.newest t.previous ≤ threshold)

def threeLow (t : Tick) : Prop :=
  10 * spot t.reverse t.root ≤ 9 * t.peak ∧
  10 * t.newest ≤ 9 * t.peak ∧ 10 * t.previous ≤ 9 * t.peak

def working (t : Tick) := inventoryX t.reverse t.mobile t.root
def redeposited (t : Tick) := inventoryX t.reverse t.add t.projected
def freeY (t : Tick) (s : State) := inventoryY t.reverse t.mobile t.root + s.dustY
def tokenOnly (t : Tick) := if t.reverse then high else low

inductive Decision where
  | idle | stale | preFloor | noSol | outOfRange | postFloor | adjust
  deriving DecidableEq

def decision (t : Tick) (s : State) : Decision :=
  let floorX := ceilDiv t.economic 1000
  if t.amount = 0 then .idle
  else if t.burning = false ∧ t.conflict = true then .stale
  else if t.burning = true ∧ (t.working < t.amount ∨ t.working - t.amount < floorX)
    then .preFloor
  else if t.root ≠ t.tokenOnly ∧ t.freeY s = 0 then .noSol
  else if readable t.reverse t.projected = false then .outOfRange
  else if t.burning = true ∧ t.redeposited < floorX then .postFloor
  else .adjust

def criteria (t : Tick) (s : State) : Prop :=
  0 < t.amount ∧ (t.root = t.tokenOnly ∨ 0 < t.freeY s) ∧ observable t.reverse t.projected ∧
  (if t.burning then
    t.amount * 1000 + t.economic ≤ t.working * 1000 ∧ t.economic ≤ t.redeposited * 1000
   else ¬t.threeLow)

def sale (t : Tick) (s : State) := t.amount / 10 + (t.amount % 10 + s.carry) / 10

def commit (t : Tick) (s : State) : State :=
  let advanced := { s with lastTick := t.now, peak := t.peak }
  if t.decision s = .adjust then
    let moved := { advanced with dustX := t.dustX, dustY := t.dustY }
    if t.burning then { moved with physical := s.physical - t.amount }
    else
      { moved with
        book := { s.book with pending := s.book.pending + t.sale s }
        asset := s.asset + t.sale s
        physical := s.physical + t.amount
        carry := (t.amount % 10 + s.carry) % 10 }
  else advanced

def valid (t : Tick) (s : State) : Prop :=
  s.lastTick ≠ 0 ∧ 120 ≤ t.now - s.lastTick ∧ s.peak ≤ t.peak ∧
  (t.decision s = .adjust → t.burning = true → t.amount ≤ s.physical)

end Tick

def DecisionLaw : Prop :=
  ∀ (t : Tick) (s : State),
    t.amount = t.exposure * t.economic / t.divisor ∧
    (t.conflict = true ↔ t.threeLow) ∧
    (t.decision s = .stale ↔ 0 < t.amount ∧ t.burning = false ∧ t.threeLow) ∧
    (t.decision s = .adjust ↔ t.criteria s)

def TickLaw : Prop :=
  ∀ (t : Tick) (s : State), t.valid s → s.carry < 10 →
    let n := t.commit s
    n.lastTick = t.now ∧ n.peak = t.peak ∧ s.peak ≤ n.peak ∧
    (∀ later, 120 ≤ later - n.lastTick →
      t.now + 120 ≤ later ∧ t.now ≤ max n.lastTick (later - 300) ∧
      later - max n.lastTick (later - 300) = min 300 (later - t.now)) ∧
    (¬t.criteria s → n = { s with lastTick := t.now, peak := t.peak }) ∧
    (t.criteria s →
      n.dustX = t.dustX ∧ n.dustY = t.dustY ∧
      if t.burning then
        n.physical + t.amount = s.physical ∧ n.book = s.book ∧ n.carry = s.carry
      else
        n.physical = s.physical + t.amount ∧
        n.book.pending = s.book.pending + (t.amount + s.carry) / 10 ∧
        n.asset = s.asset + (t.amount + s.carry) / 10 ∧
        n.carry = (t.amount + s.carry) % 10 ∧ t.sale s ≤ t.amount)

-- The decoded DAMM fee is fixed for one search and its measured fill.
-- The price is always lamports per whole X, regardless of native A/B order.
def feeScale : Nat := 1_000_000_000

structure Trade where
  sale : Bool
  reverse : Bool
  onlyB : Bool
  feeNumerator : Nat
  liq : Nat
  root : Nat
  price : Nat
  peak : Nat
  now : Nat
  got : Nat

def bisect (ok : Nat → Bool) : Nat → Nat → Nat → Nat
  | 0, lo, _ => lo
  | fuel+1, lo, hi =>
    if hi - lo ≤ 1 then lo
    else
      let mid := lo + (hi - lo) / 2
      if ok mid then bisect ok fuel mid hi else bisect ok fuel lo mid

def choose (ok : Nat → Bool) (limit : Nat) :=
  if ok limit then limit else bisect ok 64 0 limit

structure Window where
  origin : Nat
  cap : Nat
  used : Nat

def window (b : Book) (turn : Nat) : Window :=
  if b.budget = 0 ∨ b.start + 24 ≤ turn then ⟨turn, b.accounted, 0⟩
  else ⟨b.start, b.budget, b.spent⟩

def slice (cap slot : Nat) := cap / 24 + if slot < cap % 24 then 1 else 0
def scheduled (cap : Nat) : Nat → Nat
  | 0 => 0
  | k+1 => scheduled cap k + slice cap k

def ScheduleLaw : Prop :=
  ∀ cap k, scheduled cap k = k * (cap / 24) + min k (cap % 24) ∧
    scheduled cap 24 = cap ∧ (k ≤ 24 → scheduled cap k ≤ cap)

namespace Trade

def inputA (p : Trade) := p.sale != p.reverse
def available (p : Trade) := if p.inputA then invB p.liq p.root else invA p.liq p.root
def cap (p : Trade) := p.available / 100
def depth (p : Trade) :=
  let raw := p.root * p.root / Q
  if p.inputA then p.cap * Q / raw else p.cap * raw / Q

def onInput (p : Trade) := p.onlyB && !p.inputA
def net (p : Trade) (n : Nat) := n * (feeScale - p.feeNumerator) / feeScale

def nextRoot (p : Trade) (a : Nat) :=
  let n := if p.onInput then p.net a else a
  if p.inputA then ceilDiv (p.root * p.liq) (p.liq + n * p.root)
  else p.root + n * W / p.liq

def gross (p : Trade) (a : Nat) :=
  let r := p.nextRoot a
  if p.inputA then p.liq * (p.root - r) / W else p.liq * (r - p.root) / r / p.root

def quote (p : Trade) (a : Nat) := if p.onInput then p.gross a else p.net (p.gross a)

-- Venue::ratio and Venue::at_least use the full debit a, even for B input.
-- Keep the filtered conversion exact until the single quotient/remainder step.
def ratioNum (p : Trade) :=
  (if p.sale then p.price else 1_000_000) * 99 * (feeScale - p.feeNumerator)
def scale (p : Trade) := (if p.sale then 1_000_000 else p.price) * 100 * feeScale
def minimum (p : Trade) (a : Nat) :=
  let n := p.ratioNum * a
  n / p.scale + if n % p.scale = 0 then 0 else 1

-- The ratio limbs fit u128. The wide dividend's high limb must be below the divisor.
def fits (p : Trade) (a : Nat) : Bool :=
  decide (p.ratioNum < W ∧ p.scale < W ∧ p.ratioNum * a < W * p.scale)

def passes (p : Trade) (a : Nat) : Bool :=
  decide (p.feeNumerator ≤ 990_000_000 ∧ (p.onlyB = false ∨ p.reverse = false) ∧
    0 < a ∧ low ≤ p.nextRoot a ∧ p.nextRoot a ≤ high ∧ p.gross a < Q ∧
    0 < p.quote a ∧ p.quote a ≤ p.cap ∧ 0 < p.price ∧ p.fits a = true ∧
    0 < p.minimum a ∧ p.minimum a < Q ∧ p.minimum a ≤ p.quote a)

-- Independent, division-free statement of 99% of the filtered value after fees.
def priceBound (p : Trade) (a out : Nat) : Prop :=
  if p.sale then
    a * p.price * 99 * (1_000_000_000 - p.feeNumerator) ≤ out * 1_000_000 * 100 * 1_000_000_000
  else
    a * 1_000_000 * 99 * (1_000_000_000 - p.feeNumerator) ≤ out * p.price * 100 * 1_000_000_000

def bounds (p : Trade) (a out : Nat) : Prop :=
  0 < out ∧ out * 100 ≤ p.available ∧ p.priceBound a out

def turn (p : Trade) := p.now / 900
def limit (p : Trade) (b : Book) :=
  if p.sale then min b.pending p.depth
  else
    let w := window b p.turn
    min (min (min (slice w.cap (p.turn - w.origin)) b.accounted) p.depth) (w.cap - w.used)

def size (p : Trade) (b : Book) := choose p.passes (p.limit b)
def clock (p : Trade) (b : Book) := if p.sale then b.lastSale else b.lastBuy

def gate (p : Trade) (s : State) : Bool :=
  let b := s.book
  if p.sale then decide (p.peak * 95 < p.price * 100 ∧ 0 < b.pending ∧ b.accounted + p.got < Q)
  else
    let w := window b p.turn
    decide (p.price * 5 ≤ p.peak * 4 ∧ 0 < b.accounted ∧ b.last < p.turn + 1 ∧
            w.origin ≤ p.turn ∧ w.used ≤ w.cap ∧ p.got ≤ s.physical)

def success (p : Trade) (s : State) : Bool :=
  let b := s.book
  decide (p.gate s = true ∧ p.price ≤ p.peak ∧ 0 < p.now ∧
    (p.clock b = 0 ∨ 900 ≤ p.now - p.clock b) ∧ 0 < p.size b ∧
    p.minimum (p.size b) ≤ p.got ∧ p.got ≤ p.cap)

def commit (p : Trade) (s : State) : State :=
  let b := s.book
  let a := p.size b
  if p.success s then
    if p.sale then
      { s with
        book := { b with
          pending := b.pending - a
          accounted := b.accounted + p.got
          lastSale := p.now }
        asset := s.asset - a
        sol := s.sol + p.got }
    else
      let w := window b p.turn
      { s with
        book := { b with
          accounted := b.accounted - a
          start := w.origin
          budget := w.cap
          last := p.turn + 1
          spent := w.used + a
          lastBuy := p.now }
        physical := s.physical - p.got
        sol := s.sol - a }
  else s

end Trade

def MinimumLaw : Prop :=
  ∀ (p : Trade) (a out : Nat), 0 < p.price →
    (p.minimum a ≤ out ↔ p.priceBound a out)

def SearchLaw : Prop :=
  ∀ (p : Trade) (b : Book), p.limit b < Q →
    let a := p.size b
    a ≤ p.limit b ∧ a ≤ p.depth ∧
    (p.passes (p.limit b) = true → a = p.limit b) ∧
    (a < p.limit b → p.passes (a + 1) = false) ∧
    (0 < a → p.passes a = true ∧ low ≤ p.nextRoot a ∧ p.nextRoot a ≤ high ∧
      p.bounds a (p.quote a))

def TradeLaw : Prop :=
  ∀ (p : Trade) (s : State), p.limit s.book < Q →
    let b := s.book
    let n := p.commit s
    let a := p.size b
    (a = 0 → n = s) ∧
    (p.success s = true →
      0 < a ∧ p.bounds a p.got ∧
      (∀ q : Trade, q.sale = p.sale → q.now < p.now + 900 → q.success n = false) ∧
      if p.sale then
        p.peak * 95 < p.price * 100 ∧ n.book.pending + a = b.pending ∧
        n.book.accounted = b.accounted + p.got ∧ n.book.lastBuy = b.lastBuy ∧
        n.physical = s.physical
      else
        let w := window b p.turn
        p.price * 5 ≤ p.peak * 4 ∧ w.origin ≤ p.turn ∧ p.turn < w.origin + 24 ∧
        a ≤ slice w.cap (p.turn - w.origin) ∧ n.book.pending = b.pending ∧
        n.book.accounted + a = b.accounted ∧ n.book.start = w.origin ∧
        n.book.budget = w.cap ∧ n.book.spent = w.used + a ∧ n.book.spent ≤ w.cap ∧
        b.last < n.book.last ∧ n.book.last = p.turn + 1 ∧ n.book.lastSale = b.lastSale ∧
        n.physical + p.got = s.physical ∧ n.asset = s.asset)

-- Cumulative flows count only executed movements, independently of book deltas.
structure Flow where
  minted : Nat
  lpBurn : Nat
  sold : Nat
  received : Nat
  paid : Nat
  bought : Nat

def empty : Flow := ⟨0, 0, 0, 0, 0, 0⟩
def combine (u v : Flow) : Flow :=
  ⟨u.minted + v.minted, u.lpBurn + v.lpBurn, u.sold + v.sold,
   u.received + v.received, u.paid + v.paid, u.bought + v.bought⟩

def tickFlow (t : Tick) (s : State) : Flow :=
  if t.decision s = .adjust then
    if t.burning then { empty with lpBurn := t.amount } else { empty with minted := t.amount }
  else empty

def tradeFlow (p : Trade) (s : State) : Flow :=
  if p.success s then
    if p.sale then { empty with sold := p.size s.book, received := p.got }
    else { empty with paid := p.size s.book, bought := p.got }
  else empty

inductive History : State → State → Flow → Prop where
  | init (s : State) : History s s empty
  | tick {s m : State} {f : Flow} (t : Tick) :
      History s m f → t.valid m → History s (t.commit m) (combine f (tickFlow t m))
  | trade {s m : State} {f : Flow} (p : Trade) :
      History s m f → p.limit m.book < Q → History s (p.commit m) (combine f (tradeFlow p m))

def covered (s : State) : Prop :=
  s.carry < 10 ∧ s.book.pending ≤ s.asset ∧ s.book.accounted ≤ s.sol

def accounts (s n : State) (f : Flow) : Prop :=
  covered n ∧
  n.physical + f.lpBurn + f.bought = s.physical + f.minted ∧
  10 * (n.book.pending + f.sold) + n.carry = 10 * s.book.pending + s.carry + f.minted ∧
  n.book.accounted + f.paid = s.book.accounted + f.received ∧
  n.asset - n.book.pending = s.asset - s.book.pending ∧
  n.sol - n.book.accounted = s.sol - s.book.accounted

def HistoryLaw : Prop :=
  ∀ s n f, History s n f → covered s → accounts s n f

def Target : Prop :=
  SpotLaw ∧ DecisionLaw ∧ TickLaw ∧ ScheduleLaw ∧ MinimumLaw ∧ SearchLaw ∧ TradeLaw ∧ HistoryLaw

end Bounty
