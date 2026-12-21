import Std

namespace Bounty

-- Candidate sale_nft checks. X is in millionths and SOL is in lamports.
def start : Nat := 100_000 * 10 ^ 6
def max64 : Nat := 2 ^ 64 - 1
def max128 : Nat := 2 ^ 128 - 1

structure Sale where
  claims : Nat
  liquidity : Nat
  team : Nat
  protocol : Nat
  poolBps : Nat
  raised : Nat
  soft : Nat
  hard : Nat
  accepted : Nat

-- The result of u64::checked_add on decoded u64 amounts.
def checkedAdd64 (a b : Nat) : Option Nat :=
  if a + b ≤ max64 then some (a + b) else none

def validAllocations (buyers lp : Nat) : Prop :=
  0 < buyers ∧ 0 < lp ∧ checkedAdd64 buyers lp = some start

def Sale.matchesTerms (s : Sale) : Prop :=
  validAllocations s.claims s.liquidity ∧
  s.team = 0 ∧ s.protocol = 0 ∧ s.poolBps = 9500 ∧
  0 < s.accepted ∧ s.accepted = min s.raised s.hard ∧ s.soft ≤ s.accepted

def share (raised budget amount : Nat) := amount * budget / raised
def paid (raised budget : Nat) (receipts : List Nat) :=
  (receipts.map (share raised budget)).sum

-- Characterize all accepted token rows by one free raw buyer amount.
-- This also requires acceptance of every interior split with valid SOL terms.
def Allocation : Prop :=
  (∀ buyers lp : Nat, validAllocations buyers lp ↔
    0 < buyers ∧ 0 < lp ∧ buyers + lp = start) ∧
  (∀ s : Sale, s.matchesTerms ↔
    1 ≤ s.claims ∧ s.claims < 100_000_000_000 ∧
    s.liquidity = 100_000_000_000 - s.claims ∧
    s.team = 0 ∧ s.protocol = 0 ∧ s.poolBps = 9500 ∧
    0 < s.accepted ∧ s.accepted = min s.raised s.hard ∧ s.soft ≤ s.accepted) ∧
  (∀ raised budget amount : Nat, 0 < raised →
    let x := share raised budget amount
    x * raised ≤ amount * budget ∧ amount * budget < (x + 1) * raised) ∧
  (∀ (s : Sale) (xs : List Nat) (taken : Nat),
    s.matchesTerms → xs.sum ≤ s.raised → taken ≤ s.liquidity →
    let excess := s.raised - s.accepted
    let offer := s.accepted * s.poolBps / 10_000
    let fee := s.accepted / 20
    let x := paid s.raised s.claims xs
    let refunded := paid s.raised excess xs
    let vault := (s.liquidity - taken) + (s.claims - x)
    0 < s.claims ∧ s.claims < start ∧ 0 < s.liquidity ∧ s.liquidity < start ∧
    s.claims + s.liquidity = start ∧ s.claims + s.liquidity ≤ max64 ∧
    s.claims + s.liquidity + s.team + s.protocol = start ∧
    x ≤ s.claims ∧ taken + x + vault = start ∧ refunded ≤ excess ∧
    20 * offer ≤ 19 * s.accepted ∧ 19 * s.accepted < 20 * (offer + 1) ∧
    offer + fee + (if s.accepted % 20 = 0 then 0 else 1) +
      refunded + (excess - refunded) = s.raised ∧
    (xs.sum = s.raised → s.claims - x < xs.length ∧ excess - refunded < xs.length))

-- Native DAMM order. The two legs can stand for either X or wSOL.
def low : Nat := 4_295_048_016
def high : Nat := 79_226_673_521_066_979_257_578_248_091

structure Leg where
  num : Nat
  den : Nat

def legA (s : Nat) : Leg := ⟨high - s, s * high⟩
def legB (s : Nat) : Leg := ⟨s - low, 2 ^ 128⟩
def Leg.debit (a : Leg) (l : Nat) := (l * a.num + a.den - 1) / a.den
def outA (s l : Nat) := l * (high - s) / high / s
def outB (s l : Nat) := l * (s - low) / 2 ^ 128

-- Saturated intermediate limits, including x_liq's checked x * s.
def limitA (s x : Nat) :=
  if high ≤ s ∨ max128 < x * s then max128
  else min max128 (x * s * high / (high - s))
def limitB (s y : Nat) :=
  if s = low then max128 else min max128 (y * 2 ^ 128 / (s - low))
def supported (s x y : Nat) := min (limitA s x) (limitB s y)
def keep (l : Nat) := l / 100
def removeLP (l : Nat) := l - keep l
def mobile (s l : Nat) := supported s (outA s (removeLP l)) (outB s (removeLP l))

def BalancedLeg (credit debit : Nat) : Prop :=
  debit ≤ credit ∧ ∀ before vault : Nat, credit ≤ vault →
    let dust := credit - debit
    let work := before + credit - debit
    let reserve := vault - credit + debit
    work = before + dust ∧ reserve + dust = vault ∧ work + reserve = before + vault

def Handover : Prop :=
  ∀ s l outside : Nat, low ≤ s → s ≤ high → 100 ≤ l → l + outside ≤ max128 →
    let w := removeLP l
    let x := outA s w
    let y := outB s w
    let add := mobile s l
    let pool := l + outside - w + add
    0 < keep l ∧ keep l + w = l ∧ 99 * l ≤ 100 * w ∧ 100 * w < 99 * l + 100 ∧
    (∀ n : Nat, n ≤ add ↔ n ≤ max128 ∧ (legA s).debit n ≤ x ∧ (legB s).debit n ≤ y) ∧
    add ≤ w ∧ add < max128 ∧ pool = outside + keep l + add ∧ add < pool ∧
    pool ≤ l + outside ∧
    BalancedLeg x ((legA s).debit add) ∧ BalancedLeg y ((legB s).debit add)

-- Integrated Stream and Position, with elapsed seconds supplied after clock checks.
def scale : Nat := 10 ^ 18
def day : Nat := 86_400
def daily (tier : Nat) := 5_200_000_000 / 2 ^ tier

structure Stream where
  total : Nat
  index : Nat
  issued : Nat
  claimed : Nat
  supply : Nat
  peak : Nat
  carry : Nat

structure Position where
  balance : Nat
  checkpoint : Nat
  unpaid : Nat

def Stream.debt (s : Stream) := s.issued - s.claimed
def Stream.circulating (s : Stream) := s.supply - s.debt
def observe (s : Stream) (physical : Nat) :=
  { s with supply := s.supply - (s.circulating - physical) }
def initial : Stream := ⟨0, 0, 0, 0, start, start, 0⟩
def activate (physical : Nat) := observe initial physical

def ClockOK (s : Stream) : Prop :=
  s.carry < day ∧ (s.total = 0 → s.carry = 0) ∧ s.issued ≤ max64 ∧
  s.supply ≤ s.peak ∧ start ≤ s.peak ∧ s.peak ≤ max64

def tier (s : Stream) := Nat.log2 (s.peak / start)
def rate (s : Stream) := daily (tier s)
def threshold (s : Stream) := min (start * 2 ^ (tier s + 1)) max64
def room (s : Stream) := min (threshold s - s.supply) (max64 - s.issued)
def raw (s : Stream) (seconds : Nat) := seconds * rate s + s.carry
def crossing (s : Stream) := (room s * day - s.carry + rate s - 1) / rate s
def grow (s : Stream) (e r : Nat) : Stream :=
  { s with issued := s.issued + e, supply := s.supply + e,
           peak := max s.peak (s.supply + e), carry := r }

-- One derivation covers a whole advance. Only a crossing runs another iteration.
inductive Emits : Stream → Nat → Nat → Nat → Prop where
  | now {s : Stream} : Emits s 0 0 s.carry
  | idle {s : Stream} {t} : 0 < t → s.total = 0 → Emits s t 0 0
  | capped {s : Stream} {t} : 0 < t → 0 < s.total → room s = 0 → Emits s t 0 0
  | withinTier {s : Stream} {t} : 0 < t → 0 < s.total → 0 < room s → raw s t < room s * day →
      Emits s t (raw s t / day) (raw s t % day)
  | cross {s : Stream} {t e r} : 0 < t → 0 < s.total → 0 < room s → room s * day ≤ raw s t →
      Emits (grow s (room s) 0) (t - crossing s) e r →
      Emits s t (room s + e) r

def Accrual : Prop :=
  (∀ k : Nat, daily (k + 1) = daily k / 2) ∧
  ∀ (s : Stream) (t : Nat), ClockOK s →
    tier s < 28 ∧ 0 < rate s ∧
    (room s = 0 ↔ s.supply = max64 ∨ s.issued = max64) ∧
    (0 < room s → room s * day ≤ raw s t →
      let c := crossing s
      0 < c ∧ c ≤ t ∧ raw s (c - 1) < room s * day ∧
      room s * day ≤ raw s c ∧ raw s c < room s * day + rate s) ∧
    (∃ e r, Emits s t e r) ∧
    (∀ e r, Emits s t e r → ClockOK (grow s e r) ∧
      (s.total = 0 → e = 0 ∧ r = 0) ∧
      (0 < s.total → raw s t < room s * day → e * day + r = raw s t))

-- The index moves once per advance, including advances spanning multiple tiers.
def increment (s : Stream) (e : Nat) := e * scale / s.total
def advance (s : Stream) (e r : Nat) : Stream :=
  { grow s e r with index := s.index + increment s e }
def credit (i : Nat) (p : Position) := p.unpaid + (i - p.checkpoint) * p.balance
def settle (i : Nat) (p : Position) : Position :=
  { p with unpaid := credit i p, checkpoint := i }
def stake (ps : List Position) := (ps.map Position.balance).sum
def credits (i : Nat) (ps : List Position) := (ps.map (credit i)).sum
def ordered (i : Nat) (ps : List Position) := ∀ p ∈ ps, p.checkpoint ≤ i

def ProRata : Prop :=
  ∀ (s : Stream) (ps : List Position) (e r : Nat),
    ordered s.index ps → stake ps = s.total → 0 < s.total →
    let j := (advance s e r).index
    let d := increment s e
    let dust := e * scale % s.total
    credits j ps = credits s.index ps + d * s.total ∧
    d * s.total + dust = e * scale ∧ dust < s.total ∧
    ∀ p ∈ ps, settle j (settle s.index p) = settle j p ∧
      credit j p = credit s.index p + d * p.balance

def fee (gross bps : Nat) := gross * bps / 10_000
def net (gross bps : Nat) := gross - fee gross bps
def deposit (s : Stream) (n : Nat) := { s with total := s.total + n }
def topUp (s : Stream) (p : Position) (n : Nat) : Position :=
  { settle s.index p with balance := p.balance + n }

def Deposit : Prop :=
  ∀ (s : Stream) (p : Position) (gross bps later : Nat),
    0 < gross → bps ≤ 500 → p.checkpoint ≤ s.index → s.index ≤ later →
    let n := net gross bps
    let q := topUp s p n
    0 < n ∧ n + fee gross bps = gross ∧ 20 * fee gross bps ≤ gross ∧
    credit s.index q = credit s.index p ∧
    credit later q = credit later p + (later - s.index) * n

def due (s : Stream) (p : Position) := credit s.index p / scale
def residual (s : Stream) (p : Position) : Position :=
  ⟨0, s.index, credit s.index p % scale⟩
def withdraw (s : Stream) (p : Position) (physical : Nat) : Stream :=
  let remaining := s.total - p.balance
  { observe s physical with
    total := remaining, claimed := s.claimed + due s p,
    carry := if remaining = 0 then 0 else s.carry }

def Reconciliation : Prop :=
  ∀ (s : Stream) (physical : Nat), s.claimed ≤ s.issued → s.debt ≤ s.supply →
    physical ≤ s.circulating →
    let a := observe s physical
    a.supply = physical + s.debt ∧ a.supply ≤ s.supply ∧ a.peak = s.peak ∧
    a.circulating = physical ∧ observe a physical = a

-- Ghost totals are accumulated independently of the stored balances.
structure Totals where
  gross : Nat
  fees : Nat
  returned : Nat
  dust : Nat
  burns : Nat

def Totals.enter (t : Totals) (gross bps : Nat) :=
  { t with gross := t.gross + gross, fees := t.fees + fee gross bps }
def Totals.accrue (t : Totals) (s : Stream) (e : Nat) :=
  { t with dust := t.dust + e * scale % s.total }
def Totals.sync (t : Totals) (s : Stream) (physical : Nat) :=
  { t with burns := t.burns + (s.circulating - physical) }
def Totals.leave (t : Totals) (s : Stream) (p : Position) (physical : Nat) :=
  { t.sync s physical with returned := t.returned + p.balance }

-- Positions are an unordered collection. Bring any one to the head for an action.
-- Advancing time is separate from the following deposit, withdrawal or observation.
inductive Reach : Stream → List Position → Totals → Prop where
  | launch {m} : 0 < m → m ≤ start →
      Reach (activate m) [] ⟨0, 0, 0, 0, start - m⟩
  | fresh {s ps t} : Reach s ps t → Reach s (⟨0, 0, 0⟩ :: ps) t
  | reorder {s ps qs t} : Reach s ps t → ps.Perm qs → Reach s qs t
  | tick {s ps t seconds e r} : Reach s ps t → Emits s seconds e r →
      Reach (advance s e r) ps (t.accrue s e)
  | enter {s p ps t gross bps} : Reach s (p :: ps) t →
      0 < gross → bps ≤ 500 → s.total + net gross bps ≤ max64 →
      Reach (deposit s (net gross bps)) (topUp s p (net gross bps) :: ps) (t.enter gross bps)
  | sync {s ps t m} : Reach s ps t → m ≤ s.circulating →
      Reach (observe s m) ps (t.sync s m)
  | leave {s p ps t m} : Reach s (p :: ps) t → 0 < p.balance → m ≤ s.circulating →
      Reach (withdraw s p m) (residual s p :: ps) (t.leave s p m)

structure Accounted (s : Stream) (ps : List Position) (t : Totals) : Prop where
  clock : ClockOK s
  width : s.total ≤ max64
  principal : stake ps = s.total
  lamports : s.total + t.returned + t.fees = t.gross
  fees : 20 * t.fees ≤ t.gross
  checkpoints : ordered s.index ps
  index : s.index ≤ s.issued * scale
  rewards : s.claimed * scale + credits s.index ps + t.dust = s.issued * scale
  paid : s.claimed ≤ s.issued
  covered : s.debt ≤ s.supply
  supply : s.supply + t.burns = start + s.issued

def Withdrawal : Prop :=
  ∀ (s : Stream) (p : Position) (ps : List Position) (t : Totals) (m : Nat),
    Reach s (p :: ps) t → 0 < p.balance → m ≤ s.circulating →
    let a := withdraw s p m
    let q := residual s p
    let x := due s p
    a.total + p.balance = s.total ∧ q.balance = 0 ∧
    (a.total = 0 → a.carry = 0) ∧ (0 < a.total → a.carry = s.carry) ∧
    credit s.index p ≤ s.debt * scale ∧ s.debt * scale ≤ max128 ∧
    x * scale + q.unpaid = credit s.index p ∧ q.unpaid < scale ∧
    a.claimed = s.claimed + x ∧ a.debt + x = s.debt ∧
    a.circulating = m + x ∧ m + x ≤ a.supply ∧ a.supply ≤ max64 ∧
    a.supply = m + s.debt ∧ a.peak = s.peak ∧
    credits a.index (q :: ps) + x * scale = credits s.index (p :: ps)

def History : Prop :=
  (∀ m : Nat, 0 < m → m ≤ start →
    (activate m).circulating = m ∧ (activate m).supply = m ∧
    (activate m).peak = start ∧ (activate m).debt = 0) ∧
  (∀ s ps t, Reach s ps t → Accounted s ps t)

def Target : Prop :=
  Allocation ∧ Handover ∧ Accrual ∧ ProRata ∧ Deposit ∧ Reconciliation ∧ History ∧ Withdrawal

end Bounty
