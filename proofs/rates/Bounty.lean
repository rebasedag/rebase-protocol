import Std

namespace Bounty

-- Arithmetic of RateState::integrate on decoded, filtered observations.
def scale : Nat := 1_000_000_000_000
def mintDivisor := 10 * (3 * 3600) * scale
def burnDivisor := 10 * (6 * 3600) * scale
def maxWord : Nat := 2 ^ 64 - 1
def ratio (delta base : Nat) := delta * scale / base

inductive Side where
  | pause
  | expand
  | contract
  deriving DecidableEq

def divisor (s : Side) := if s = .contract then burnDivisor else mintDivisor

structure Segment where
  price : Nat
  high : Nat
  reference : Nat
  seconds : Nat

def Segment.side (r : Segment) : Side :=
  if r.price * 100 ≤ r.high * 90 then .contract
  else if r.reference * 95 ≤ r.price * 100 then .expand
  else .pause

def Segment.rate (r : Segment) : Nat :=
  match r.side with
  | .contract => ratio (r.high - r.price) r.high
  | .expand => if r.price > r.reference then ratio (r.price - r.reference) r.reference
               else scale / 200
  | .pause => 0

structure Acc where
  side : Side
  exposure : Nat

def step (prev : Acc) (r : Segment) : Acc :=
  let carried := if r.side = prev.side then prev.exposure else 0
  ⟨r.side, carried + r.rate * r.seconds⟩

-- Newest first in storage. Process the older rows before the head.
def integrate : List Segment → Acc
  | [] => ⟨.pause, 0⟩
  | r :: rest => step (integrate rest) r

def elapsed : List Segment → Nat
  | [] => 0
  | r :: rest => elapsed rest + r.seconds

def units (supply exposure d : Nat) :=
  exposure / d * supply + exposure % d * supply / d

def gross (supply : Nat) (a : Acc) := units supply a.exposure (divisor a.side)

structure Sample where
  time : Nat
  price : Nat
  high : Nat
  reference : Nat

def startTime (last now : Nat) := max last (now - 300)

-- Only the data bounds and ordering needed for the arithmetic.
def validFeed : Nat → List Sample → Prop
  | _, [] => True
  | stop, q :: rest =>
    q.time ≤ stop ∧ q.price ≤ maxWord ∧ 0 < q.high ∧ 0 < q.reference ∧
    validFeed q.time rest

def oldest : Nat → List Sample → Nat
  | stop, [] => stop
  | _, q :: rest => oldest q.time rest

-- Each stop is the next publication time, or now for the newest row.
-- A retained row at now still selects the side even with zero seconds.
def clip (start : Nat) : Nat → List Sample → List Segment
  | _, [] => []
  | stop, q :: rest =>
    let older := clip start q.time rest
    if stop ≤ start then older
    else ⟨q.price, q.high, q.reference, stop - max q.time start⟩ :: older

-- Integer specification of both divisions.
def isFloor (q n d : Nat) : Prop := q * d ≤ n ∧ n < (q + 1) * d

def proportional (r : Segment) (supply delta base period : Nat) : Prop :=
  let amount := gross supply (integrate [r])
  divisor r.side = 10 * period * scale ∧
  isFloor r.rate (delta * scale) base ∧
  amount = (delta * scale / base) * r.seconds * supply / (10 * period * scale) ∧
  amount * (10 * period * base) ≤ delta * r.seconds * supply

def rateLaw (r : Segment) (supply : Nat) : Prop :=
  let amount := gross supply (integrate [r])
  (r.price * 100 ≤ r.high * 90 →
    r.side = .contract ∧ proportional r supply (r.high - r.price) r.high (6 * 3600)) ∧
  (r.high * 90 < r.price * 100 → r.reference < r.price →
    r.side = .expand ∧ proportional r supply (r.price - r.reference) r.reference (3 * 3600)) ∧
  (r.high * 90 < r.price * 100 → r.reference * 95 ≤ r.price * 100 → r.price ≤ r.reference →
    r.side = .expand ∧ r.rate * 1000 * (6 * 3600) = mintDivisor ∧
    amount = r.seconds * supply / (1000 * (6 * 3600))) ∧
  (r.high * 90 < r.price * 100 → r.price * 100 < r.reference * 95 →
    r.side = .pause ∧ r.rate = 0 ∧ amount = 0)

-- The maximal uninterrupted run ending at the newest row determines the
-- whole exposure. Expansion includes both the band and the gain regime.
def runLaw (rows : List Segment) : Prop :=
  let a := integrate rows
  let recent := rows.takeWhile (fun r => decide (r.side = a.side))
  a.side = (rows.head?.map Segment.side).getD .pause ∧
  a.exposure = (recent.map (fun r => r.rate * r.seconds)).sum ∧
  (a.side = .pause → a.exposure = 0)

def rateLimit (s : Side) := if s = .contract then scale else maxWord * scale

def tickLaw (last now supply : Nat) (feed : List Sample) : Prop :=
  let start := startTime last now
  let rows := clip start now feed
  let a := integrate rows
  let d := divisor a.side
  let amount := gross supply a
  now - start = min 300 (now - last) ∧
  elapsed rows = min (now - start) (now - oldest now feed) ∧
  elapsed rows ≤ 300 ∧
  a.exposure ≤ rateLimit a.side * elapsed rows ∧
  a.exposure < 2 ^ 113 ∧
  a.exposure % d * supply < 2 ^ 128 ∧
  amount < 2 ^ 128 ∧
  amount = a.exposure * supply / d ∧
  isFloor amount (a.exposure * supply) d ∧
  (a.side = .contract → 720 * amount ≤ supply) ∧
  (a.side = .pause → amount = 0)

def Target : Prop :=
  (∀ (r : Segment) (supply : Nat), 0 < r.high → 0 < r.reference → rateLaw r supply) ∧
  (∀ rows : List Segment, runLaw rows) ∧
  (∀ (last now supply : Nat) (feed : List Sample),
    supply ≤ maxWord → validFeed now feed → tickLaw last now supply feed)

end Bounty
