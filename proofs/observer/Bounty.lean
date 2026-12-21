import Std

namespace Bounty

/- DAMM v2. Q64.64 root, prices in lamports per whole X.
   Arithmetic model adapted from web/public/verification/Phase3.lean. -/
def low : Nat := 4_295_048_016
def high : Nat := 79_226_673_521_066_979_257_578_248_091
def Q : Nat := 2 ^ 64
def K : Nat := 2 ^ 32
def top : Nat := 1_000_000 * 2 ^ 96

def direct (s : Nat) :=
  let n := s * 1000
  let h := n / Q
  let l := n % Q
  h * h + (2 * h * l + l * l / Q) / Q

def joinQuotient (s : Nat) :=
  let q := top / s
  let rem := top - q * s
  q * K + rem * K / s

def reciprocal (s : Nat) := joinQuotient s / s

def fits (p : Nat) : Prop := 0 < p ∧ p < Q

def quote (wsolFirst : Bool) (s : Nat) : Option Nat :=
  let p := if wsolFirst then reciprocal s else direct s
  if low ≤ s ∧ s ≤ high ∧ 0 < p ∧ p < Q then some p else none

def PriceMath : Prop :=
  (∀ s, low ≤ s → s ≤ high →
    let n := s * 1000
    let h := n / Q
    let l := n % Q
    let q := top / s
    let rem := top - q * s
    n < 2^106 ∧ l*l < 2^128 ∧ 2*h*l + l*l/Q < 2^107 ∧ direct s < 2^128 ∧
    q * s ≤ top ∧ top < 2^128 ∧ rem * K < 2^128 ∧
    rem * K / s < K ∧ joinQuotient s < 2^128 ∧
    direct s = s*s*1_000_000 / 2^128 ∧ reciprocal s = 2^128 * 1_000_000 / (s*s)) ∧
  (∀ s p,
    (quote false s = some p ↔ low ≤ s ∧ s ≤ high ∧
      2^128 ≤ s*s*1_000_000 ∧ s*s*1_000_000 < 2^192 ∧ p = s*s*1_000_000 / 2^128) ∧
    (quote true s = some p ↔ low ≤ s ∧ s ≤ high ∧
      2^64 * 1_000_000 < s*s ∧ s*s ≤ 2^128 * 1_000_000 ∧
      p = 2^128 * 1_000_000 / (s*s)))

/- Whole intervals, newest first. The price belongs to the left endpoint. -/
structure Bucket where
  price : Nat
  seconds : Nat

def Good (xs : List Bucket) : Prop :=
  ∀ b ∈ xs, fits b.price ∧ 30 ≤ b.seconds ∧ b.seconds ≤ 90

def weight : List Bucket → Nat
  | [] => 0
  | b :: bs => b.seconds + weight bs

def keep (need : Nat) : List Bucket → List Bucket
  | [] => []
  | b :: bs => if need = 0 then [] else b :: keep (need - b.seconds) bs

def Minimal (need : Nat) (xs : List Bucket) : Prop :=
  ∀ left b right, xs = left ++ b :: right → weight left < need

def Window (input kept : List Bucket) : Prop :=
  (∃ tail, input = kept ++ tail) ∧ Minimal 900 kept ∧ Good kept ∧
  kept.length ≤ 30 ∧ weight kept < 990 ∧
  (weight kept < 900 → kept = input) ∧ (900 ≤ weight kept → 10 ≤ kept.length)

-- Stable price order. Earlier equal-price entries precede later ones.
def ins (b : Bucket) : List Bucket → List Bucket
  | [] => [b]
  | c :: cs => if b.price ≤ c.price then b :: c :: cs else c :: ins b cs

def order : List Bucket → List Bucket
  | [] => []
  | b :: bs => ins b (order bs)

-- The zero fallback is unreachable on a full valid window.
def scan (total acc : Nat) : List Bucket → Nat
  | [] => 0
  | b :: bs =>
    if total ≤ 2 * (acc + b.seconds) then b.price
    else scan total (acc + b.seconds) bs

def median (xs : List Bucket) := scan (weight xs) 0 (order xs)

def atMost (q : Nat) : List Bucket → Nat
  | [] => 0
  | b :: bs => (if b.price ≤ q then b.seconds else 0) + atMost q bs

-- Characterize the lower weighted median in the original, unsorted data.
def LowerMedian (xs : List Bucket) (p : Nat) : Prop :=
  (∃ b ∈ xs, b.price = p) ∧
  ∀ q, p ≤ q ↔ weight xs ≤ 2 * atMost q xs

def FilterMath : Prop :=
  (∀ xs, Good xs → Window xs (keep 900 xs)) ∧
  (∀ xs, 0 < weight xs → LowerMedian xs (median xs))

/- ATHREF02. The nonempty list head includes the matching feed header.
   Unused, zero-padded snapshots are absent. -/
structure Row where
  stamp : Nat
  price : Nat
  ath : Nat
  prior : Nat
  ref : Nat

abbrev Feed := List Row

def stamp : Feed → Nat | [] => 0 | r :: _ => r.stamp
def price : Feed → Nat | [] => 0 | r :: _ => r.price
def peak : Feed → Nat | [] => 0 | r :: _ => r.ath
def lastRef : Feed → Nat | [] => 0 | r :: _ => r.ref

def reference (p h previous : Nat) :=
  if previous = 0 ∨ 20*p ≤ 17*h then h else previous

def newRow (f : Feed) (t p : Nat) : Row :=
  let prior := if peak f = 0 then p else peak f
  let h := max prior p
  ⟨t, p, h, prior, reference p h (lastRef f)⟩

def publish (f : Feed) (t p : Nat) : Feed :=
  newRow f t p :: (if stamp f = 0 ∨ 90 < t - stamp f then [] else f.take 11)

-- The inclusive condition applies even to the oldest retained snapshot.
def RowOk (r : Row) : Prop :=
  fits r.stamp ∧ fits r.price ∧ fits r.prior ∧ r.ath = max r.prior r.price ∧
  0 < r.ref ∧ r.ref ≤ r.prior ∧ (20*r.price ≤ 17*r.ath → r.ref = r.ath)

def Follows (r : Row) : Feed → Prop
  | [] => True
  | old :: _ =>
    old.stamp + 30 ≤ r.stamp ∧ r.stamp ≤ old.stamp + 90 ∧
    r.prior = old.ath ∧ r.ref = reference r.price r.ath old.ref

def Chain : Feed → Prop
  | [] => True
  | r :: rs => RowOk r ∧ Follows r rs ∧ Chain rs

def FeedOk (f : Feed) : Prop := f.length ≤ 12 ∧ Chain f

-- Independent specification uses the prior ATH and an exact 85% test.
def confirmed (h r p : Nat) :=
  if h = 0 then p else if 100*p ≤ 85*h then h else r

def Published (f : Feed) (t p : Nat) (g : Feed) : Prop :=
  stamp g = t ∧ price g = p ∧ peak g = max (peak f) p ∧
  lastRef g = confirmed (peak f) (lastRef f) p ∧
  (∃ r tail, g = r :: tail ∧
    r.prior = (if f.isEmpty then p else peak f) ∧
    tail = (if stamp f = 0 ∨ stamp f + 90 < t then [] else f.take 11)) ∧
  (f = [] → peak g = p ∧ lastRef g = p) ∧
  (f ≠ [] →
    lastRef f ≤ lastRef g ∧ lastRef g ≤ peak f ∧
    (lastRef f < lastRef g ↔ lastRef f < peak f ∧ 100*p ≤ 85*peak f) ∧
    (peak f ≤ p → lastRef g = lastRef f) ∧
    (100*p ≤ 85*peak f → lastRef g = peak g))

def PublicationLaw : Prop :=
  (∀ p h, fits p → fits h → 20*p < 2^128 ∧ 17*h < 2^128) ∧
  ∀ f t p, FeedOk f → fits t → fits p → stamp f + 30 ≤ t →
    FeedOk (publish f t p) ∧ Published f t p (publish f t p)

/- DAMM has head.at = seen = now at each save. A new head has no weight
   until a later accepted sample closes its interval. -/
structure State where
  start : Nat
  seen : Nat
  spot : Nat
  buckets : List Bucket
  feed : Feed

def anchor (t p : Nat) (f : Feed) : State := ⟨t, t, p, [], f⟩

def incoming (s : State) (t : Nat) : List Bucket :=
  ⟨s.spot, t - s.seen⟩ :: s.buckets

-- Non-initial observations after decoding, validation and the time check.
def advance (s : State) (t p : Nat) : State :=
  let dt := t - s.seen
  if dt < 30 then s
  else if 90 < dt then anchor t p s.feed
  else
    let xs := keep 900 (incoming s t)
    let f := if 900 ≤ weight xs ∧ 900 ≤ t - s.start then publish s.feed t (median xs)
             else s.feed
    ⟨s.start, t, p, xs, f⟩

def Valid (s : State) : Prop :=
  0 < s.start ∧ s.start ≤ s.seen ∧ s.seen < Q ∧ fits s.spot ∧
  Good s.buckets ∧ Minimal 900 s.buckets ∧ s.buckets.length ≤ 30 ∧
  weight s.buckets ≤ s.seen - s.start ∧ FeedOk s.feed ∧
  (weight s.buckets < 900 → weight s.buckets = s.seen - s.start ∧ stamp s.feed ≤ s.start) ∧
  (900 ≤ weight s.buckets → stamp s.feed = s.seen)

def Effect (s : State) (t p : Nat) (z : State) : Prop :=
  if t < s.seen + 30 then z = s
  else if s.seen + 90 < t then z = anchor t p s.feed
  else
    z.start = s.start ∧ z.seen = t ∧ z.spot = p ∧ Window (incoming s t) z.buckets ∧
    if t < s.start + 900 then
      weight z.buckets = t - s.start ∧ z.feed = s.feed
    else
      900 ≤ weight z.buckets ∧ LowerMedian z.buckets (price z.feed) ∧
      Published s.feed t (price z.feed) z.feed ∧
      (weight s.buckets < 900 → z.feed.length = 1)

def StepLaw : Prop :=
  (∀ t p, fits t → fits p → Valid (anchor t p [])) ∧
  (∀ s t p q, (advance s t p).feed = (advance s t q).feed ∧
              (advance s t p).buckets = (advance s t q).buckets) ∧
  ∀ s t p, Valid s → s.seen ≤ t → fits t → fits p →
    let z := advance s t p
    Valid z ∧ Effect s t p z ∧
    (stamp s.feed < stamp z.feed ↔
      s.seen + 30 ≤ t ∧ t ≤ s.seen + 90 ∧ s.start + 900 ≤ t)

-- Direct tests on unsorted interval weights at a publication.
def ThresholdLaw : Prop :=
  ∀ s t p, Valid s → s.seen ≤ t → fits t → fits p →
    let z := advance s t p
    stamp s.feed < stamp z.feed →
      (peak s.feed < peak z.feed ↔
        2 * atMost (peak s.feed) z.buckets < weight z.buckets) ∧
      (s.feed ≠ [] →
        let cutoff := 85 * peak s.feed / 100
        let enough := weight z.buckets ≤ 2 * atMost cutoff z.buckets
        (lastRef s.feed < lastRef z.feed ↔ lastRef s.feed < peak s.feed ∧ enough) ∧
        (enough → lastRef z.feed = peak s.feed) ∧
        (¬ enough → lastRef z.feed = lastRef s.feed))

-- A trace records exactly the published prices in chronological order.
-- It can contain ignored samples, reanchors and arbitrarily many evictions.
inductive Trace : State → List Nat → State → Prop where
  | done (s : State) : Trace s [] s
  | step (s : State) (t p : Nat) (ps : List Nat) (z : State)
      (clock : s.seen ≤ t) (time : fits t) (spot : fits p)
      (rest : Trace (advance s t p) ps z) :
      Trace s (if stamp s.feed < stamp (advance s t p).feed
               then price (advance s t p).feed :: ps else ps) z

def replay (h r : Nat) : List Nat → Nat × Nat
  | [] => (h, r)
  | p :: ps => replay (max h p) (confirmed h r p) ps

def TraceLaw : Prop :=
  ∀ s ps z, Valid s → Trace s ps z →
    Valid z ∧ stamp s.feed ≤ stamp z.feed ∧ lastRef s.feed ≤ lastRef z.feed ∧
    (peak z.feed, lastRef z.feed) = replay (peak s.feed) (lastRef s.feed) ps ∧
    ∀ q, peak z.feed ≤ q ↔ peak s.feed ≤ q ∧ ∀ p ∈ ps, p ≤ q

def Target : Prop :=
  PriceMath ∧ FilterMath ∧ PublicationLaw ∧ StepLaw ∧ ThresholdLaw ∧ TraceLaw

end Bounty
