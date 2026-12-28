/- reBase SOL revenue accounting. Lean 4.36.0, standard library.
   Rewards are lamports. Stakes are raw base units. Index differences
   and fractional credits use 64 fractional bits. -/
import Std

set_option autoImplicit false
namespace Bounty

abbrev Q : Nat := 18446744073709551616

def increment (revenue total : Nat) : Nat := revenue * Q / total

-- Rounding at distribution belongs to the pool. A position keeps its
-- own fractional credit through every subsequent checkpoint.
def dust (revenue total : Nat) : Nat := revenue * Q % total

def accrued (stake delta frac : Nat) : Nat := stake * delta + frac

def earned (stake delta frac : Nat) : Nat := accrued stake delta frac / Q

def carry (stake delta frac : Nat) : Nat := accrued stake delta frac % Q

abbrev day : Nat := 86400

def vested (amount elapsed : Nat) := amount * elapsed / day

structure Stream where
  amount : Nat
  elapsed : Nat
  queued : Nat
  deriving DecidableEq

def empty : Stream := ⟨0, 0, 0⟩

def valid (s : Stream) : Prop :=
  s.elapsed < day ∧ (s.amount = 0 → s.elapsed = 0 ∧ s.queued = 0)

def reserve (s : Stream) := s.amount - vested s.amount s.elapsed + s.queued

def fund (s : Stream) (amount : Nat) : Stream :=
  if s.elapsed = 0 then {s with amount := s.amount + amount}
  else {s with queued := s.queued + amount}

-- Complete at most two tranches. Unused time cannot vest a future deposit.
def advance (s : Stream) (dt : Nat) : Stream × Nat :=
  let t := s.elapsed + dt
  let prior := vested s.amount s.elapsed
  if s.amount = 0 then (s, 0)
  else if t < day then
    ({s with elapsed := t}, vested s.amount t - prior)
  else if s.queued = 0 ∨ day ≤ dt - (day - s.elapsed) then
    (empty, s.amount - prior + s.queued)
  else
    (⟨s.queued, dt - (day - s.elapsed), 0⟩,
      s.amount - prior + vested s.queued (dt - (day - s.elapsed)))

def seconds (total last now : Nat) := if total = 0 then 0 else now - last

structure Position where
  owner : Nat
  units : Nat
  checkpoint : Nat
  pending : Nat
  fraction : Nat
  deriving DecidableEq

def join (owner units index : Nat) : Position := ⟨owner, units, index, 0, 0⟩

def owed (p : Position) (index : Nat) :=
  p.pending + earned p.units (index - p.checkpoint) p.fraction

def remainder (p : Position) (index : Nat) :=
  carry p.units (index - p.checkpoint) p.fraction

-- Account for the old stake before changing the quantity.
def resize (p : Position) (units index : Nat) : Position :=
  ⟨p.owner, units, index, owed p index, remainder p index⟩

def scaled (p : Position) (index : Nat) :=
  p.pending * Q + (p.units * (index - p.checkpoint) + p.fraction)

def claim (p : Position) (signer index : Nat) : Option (Position × Nat × Nat) :=
  if signer = p.owner ∧ 0 < owed p index then
    some (⟨p.owner, p.units, index, 0, remainder p index⟩, p.owner, owed p index)
  else none

def active (ps : List Position) := (ps.map Position.units).sum

def outstanding (ps : List Position) (i : Nat) := (ps.map (fun p => scaled p i)).sum

def payable (ps : List Position) (i : Nat) := (ps.map (fun p => owed p i)).sum

def current (ps : List Position) (i : Nat) : Prop :=
  ∀ p ∈ ps, p.checkpoint ≤ i ∧ p.fraction < Q

structure Pool where
  total : Nat
  accounted : Nat
  index : Nat
  lifetime : Nat
  last : Nat
  stream : Stream
  paid : Nat
  deriving DecidableEq

def initial (now : Nat) : Pool := ⟨0, 0, 0, 0, now, empty, 0⟩

def release (b : Pool) (now : Nat) :=
  advance b.stream (seconds b.total b.last now)

-- Exactly one index division, including when both tranches pay out.
def tick (b : Pool) (now : Nat) : Pool :=
  let result := release b now
  {b with stream := result.1, last := max b.last now, index := b.index + increment result.2 b.total}

def deposit (b : Pool) (amount : Nat) : Pool :=
  {b with lifetime := b.lifetime + amount, accounted := b.accounted + amount,
          stream := fund b.stream amount}

def pay (b : Pool) (amount : Nat) : Pool :=
  {b with accounted := b.accounted - amount, paid := b.paid + amount}

def shift (adding : Bool) (old amount : Nat) :=
  if adding then old + amount else old - amount

def change (p : Position) (signer i total amount : Nat) (adding : Bool) :
    Option Position :=
  if signer = p.owner ∧ 0 < amount ∧ p.units ≤ total ∧ p.checkpoint ≤ i ∧
      (if adding then total + amount < Q else amount ≤ p.units) then
    some (resize p (shift adding p.units amount) i)
  else none

-- Each principal or payout instruction supplies an authenticated signer.
-- Action consumes the pool *after* the instruction's clock checkpoint.
inductive Action : List Position → Pool → List Position → Pool → Prop where
  | funding {ps} {b : Pool} (amount : Nat) (positive : 0 < amount) (cap : b.lifetime + amount < Q) :
      Action ps b ps (deposit b amount)
  | enter {ps} {b : Pool} (owner signer amount : Nat) (signed : signer = owner)
      (positive : 0 < amount) (cap : b.total + amount < Q) :
      Action ps b (join owner amount b.index :: ps) {b with total := b.total + amount}
  | adjust {ps p q} {b : Pool} (signer amount : Nat) (adding : Bool)
      (ok : change p signer b.index b.total amount adding = some q) :
      Action (p :: ps) b (q :: ps) {b with total := shift adding b.total amount}
  | collect {ps p q} {b : Pool} (signer receiver amount : Nat)
      (ok : claim p signer b.index = some (q, receiver, amount)) :
      Action (p :: ps) b (q :: ps) (pay b amount)

-- loss counts unallocated Q64 units from index divisions, not whole SOL.
-- It is a proof variable. No extra on-chain counter or timer is needed.
inductive History : List Position → Pool → Nat → Prop where
  | start (now : Nat) : History [] (initial now) 0
  | reorder {ps qs b loss} (prev : History ps b loss) (order : ps.Perm qs) :
      History qs b loss
  | step {ps qs b next loss} (prev : History ps b loss) (now : Nat)
      (ok : Action ps (tick b now) qs next) :
      History qs next (loss + dust (release b now).2 b.total)

structure Safe (ps : List Position) (b : Pool) (loss : Nat) : Prop where
  stream : valid b.stream
  windows : b.stream.amount + b.stream.queued ≤ b.lifetime
  lifetime : b.lifetime < Q
  supply : active ps = b.total
  total : b.total < Q
  positions : current ps b.index
  balance : b.accounted + b.paid = b.lifetime
  index : b.index + reserve b.stream * Q ≤ b.lifetime * Q
  exact : outstanding ps b.index + loss + reserve b.stream * Q = b.accounted * Q

def Target : Prop :=
  (∀ (revenue total : Nat) (_positive : 0 < total),
    total * increment revenue total ≤ revenue * Q ∧
    revenue * Q < total * (increment revenue total + 1)) ∧
  (∀ (stake delta frac : Nat),
    earned stake delta frac * Q + carry stake delta frac = stake * delta + frac ∧
    carry stake delta frac < Q) ∧
  (∀ (stake delta frac : Nat),
    earned stake delta frac * Q ≤ stake * delta + frac ∧
    stake * delta + frac < (earned stake delta frac + 1) * Q) ∧
  (∀ (stake a b frac : Nat),
    earned stake a frac + earned stake b (carry stake a frac) = earned stake (a+b) frac ∧
    carry stake b (carry stake a frac) = carry stake (a+b) frac) ∧
  (∀ (revenue total stake frac : Nat)
    (_covered : stake ≤ total) (_valid : frac < Q),
    earned stake (increment revenue total) frac ≤ revenue) ∧
  (∀ (s : Stream) (dt : Nat) (_hs : valid s),
    valid (advance s dt).1 ∧ reserve (advance s dt).1 + (advance s dt).2 = reserve s ∧
    (advance s dt).2 =
      vested s.amount (min day (s.elapsed + dt)) - vested s.amount s.elapsed +
      vested s.queued (min day (dt - (day - s.elapsed)))) ∧
  (∀ (s : Stream) (a : Nat),
    (s.elapsed = 0 → fund s a = {s with amount := s.amount + a}) ∧
    (0 < s.elapsed → fund s a = {s with queued := s.queued + a})) ∧
  (∀ (b : Pool) (now : Nat),
    (tick b now).last = max b.last now ∧
    (tick b now).index = b.index + increment (release b now).2 b.total) ∧
  (∀ (b : Pool) (now : Nat) (_hs : valid b.stream)
    (_h : b.total = 0 ∨ now ≤ b.last),
    tick b now = {b with last := max b.last now}) ∧
  (∀ (b : Pool) (amount balance after rent : Nat)
    (_positive : 0 < amount) (_cap : b.lifetime + amount < Q)
    (_validStream : valid b.stream) (_backed : rent + b.accounted ≤ balance)
    (_transfer : after = balance + amount),
    (deposit b amount).lifetime < Q ∧
    reserve (deposit b amount).stream = reserve b.stream + amount ∧
    (deposit b amount).index = b.index ∧
    (deposit b amount).total = b.total ∧
    (deposit b amount).paid = b.paid ∧
    rent + (deposit b amount).accounted ≤ after ∧
    after - (deposit b amount).accounted = balance - b.accounted) ∧
  (∀ (owner units i : Nat),
    scaled (join owner units i) i = 0) ∧
  (∀ (p : Position) (i : Nat),
    owed p i * Q + remainder p i = scaled p i ∧ remainder p i < Q) ∧
  (∀ (p : Position) (units i future : Nat),
    scaled (resize p units i) future = scaled p i + units * (future - i)) ∧
  (∀ (p : Position) (units i : Nat),
    owed (resize p units i) i = owed p i ∧
    remainder (resize p units i) i = remainder p i) ∧
  (∀ (p : Position) (i future : Nat),
    owed (resize p 0 i) future = owed p i ∧
    remainder (resize p 0 i) future = remainder p i) ∧
  (∀ (p q : Position) (signer i total amount : Nat) (adding : Bool)
    (_ok : change p signer i total amount adding = some q),
    signer = p.owner ∧ 0 < amount ∧ q.owner = p.owner ∧
    q = resize p (shift adding p.units amount) i ∧
    shift adding total amount = q.units + (total - p.units) ∧
    (if adding then q.units = p.units + amount else q.units + amount = p.units)) ∧
  (∀ (p : Position) (i total : Nat) (_positive : 0 < p.units)
    (_covered : p.units ≤ total) (_before : p.checkpoint ≤ i),
    change p p.owner i total p.units false = some (resize p 0 i)) ∧
  (∀ (p q : Position) (signer i receiver amount : Nat)
    (_ok : claim p signer i = some (q, receiver, amount)),
    signer = p.owner ∧ receiver = p.owner ∧ 0 < amount ∧ amount = owed p i ∧
    q.owner = p.owner ∧ q.units = p.units ∧ q.checkpoint = i ∧
    q.fraction = remainder p i ∧ amount * Q + scaled q i = scaled p i ∧
    owed q i = 0) ∧
  (∀ (p : Position) (i future : Nat) (_positive : 0 < owed p i),
    ∃ q, claim (resize p 0 i) p.owner future = some (q, p.owner, owed p i)) ∧
  (∀ (p q : Position) (signer i receiver amount : Nat)
    (_ok : claim p signer i = some (q, receiver, amount)) (next : Nat),
    claim q next i = none) ∧
  (∀ (adding : Bool) (total vault wallet v' w' amount : Nat)
    (_backed : total ≤ vault) (_enough : adding = false → amount ≤ total)
    (_ok : if adding then v' = vault + amount ∧ wallet = w' + amount
          else vault = v' + amount ∧ w' = wallet + amount),
    v' + w' = vault + wallet ∧ shift adding total amount ≤ v' ∧
    v' - shift adding total amount = vault - total) ∧
  (∀ (b : Pool) (balance wallet rent amount : Nat)
    (_backed : rent + b.accounted ≤ balance) (_covered : amount ≤ b.accounted),
    balance - amount + (wallet + amount) = balance + wallet ∧
    rent + (pay b amount).accounted ≤ balance - amount ∧
    balance - amount - (pay b amount).accounted = balance - b.accounted) ∧
  (∀ {ps b loss} (_h : History ps b loss) (now : Nat) (p : Position)
    (_member : p ∈ ps),
    let next := tick b now
    next.index < Q * Q ∧ p.checkpoint ≤ next.index ∧ p.units ≤ next.total ∧
    accrued p.units (next.index - p.checkpoint) p.fraction < Q * Q ∧
    owed p next.index ≤ next.accounted ∧ next.accounted < Q ∧
    next.paid + owed p next.index < Q) ∧
  (∀ {ps b loss} (_h : History ps b loss),
    active ps = b.total ∧ b.paid + b.accounted = b.lifetime ∧
    b.paid * Q + outstanding ps b.index + loss + reserve b.stream * Q = b.lifetime * Q ∧
    b.paid + payable ps b.index + reserve b.stream ≤ b.lifetime)

end Bounty
