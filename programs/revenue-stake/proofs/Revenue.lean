/- reBase SOL revenue accounting. Lean 4.36.0, standard library.
   Rewards are lamports. Stakes are raw base units. Index differences
   and fractional credits use 64 fractional bits. -/
import Std

set_option autoImplicit false
namespace RevenueStake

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

-- Proofs

theorem index_exact (revenue total : Nat) :
    total * increment revenue total + dust revenue total = revenue * Q := by
  rw [increment, dust, Nat.add_comm, Nat.mod_add_div]

theorem index_floor (revenue total : Nat) (positive : 0 < total) :
    total * increment revenue total ≤ revenue * Q ∧
    revenue * Q < total * (increment revenue total + 1) := by
  have h := index_exact revenue total
  have bound : dust revenue total < total := Nat.mod_lt _ positive
  rw [Nat.mul_succ total (increment revenue total)]
  unfold Q at *
  omega

theorem earned_exact (stake delta frac : Nat) :
    earned stake delta frac * Q + carry stake delta frac = stake * delta + frac ∧
    carry stake delta frac < Q := by
  unfold earned carry accrued Q
  omega

theorem earned_floor (stake delta frac : Nat) :
    earned stake delta frac * Q ≤ stake * delta + frac ∧
    stake * delta + frac < (earned stake delta frac + 1) * Q := by
  have h := earned_exact stake delta frac
  rw [Nat.succ_mul]
  omega

-- Checkpoint frequency alone cannot change either whole or fractional rewards.
theorem carry_composes (stake a b frac : Nat) :
    earned stake a frac + earned stake b (carry stake a frac) = earned stake (a+b) frac ∧
    carry stake b (carry stake a frac) = carry stake (a+b) frac := by
  have h₁ := earned_exact stake a frac
  have h₂ := earned_exact stake b (carry stake a frac)
  have h₃ := earned_exact stake (a+b) frac
  rw [Nat.mul_add] at h₃
  unfold Q at *
  omega

theorem interval_bound (revenue total stake frac : Nat)
    (covered : stake ≤ total) (valid : frac < Q) :
    earned stake (increment revenue total) frac ≤ revenue := by
  have bound := Nat.mul_le_mul_right (increment revenue total) covered
  have h := index_exact revenue total
  have lower := (earned_floor stake (increment revenue total) frac).1
  unfold Q at *
  omega

theorem vested_mono (a t u : Nat) (h : t ≤ u) :
    vested a t ≤ vested a u := Nat.div_le_div_right (Nat.mul_le_mul_left a h)

@[simp] theorem vested_day (a : Nat) : vested a day = a := by
  unfold vested day
  omega

theorem vested_bound (a t : Nat) (h : t ≤ day) : vested a t ≤ a := by
  simpa only [vested_day] using vested_mono a t day h

theorem fund_exact (s : Stream) (amount : Nat) (hs : valid s) (pos : 0 < amount) :
    valid (fund s amount) ∧ reserve (fund s amount) = reserve s + amount ∧
    (fund s amount).elapsed = s.elapsed ∧
    vested (fund s amount).amount s.elapsed = vested s.amount s.elapsed := by
  unfold fund
  split
  · next zero =>
      simp [valid, reserve, zero, vested, Nat.ne_of_gt pos]
      omega
  · next nonzero =>
      have nz : s.amount ≠ 0 := fun h => nonzero (hs.2 h).1
      simp [valid, reserve, nz, hs.1, Nat.add_assoc]

theorem advance_zero (s : Stream) (hs : valid s) : advance s 0 = (s, 0) := by
  simp [advance, hs.1]

theorem advance_exact (s : Stream) (dt : Nat) (hs : valid s) :
    valid (advance s dt).1 ∧ reserve (advance s dt).1 + (advance s dt).2 = reserve s ∧
    (advance s dt).2 =
      vested s.amount (min day (s.elapsed + dt)) - vested s.amount s.elapsed +
      vested s.queued (min day (dt - (day - s.elapsed))) := by
  have prior := vested_bound s.amount s.elapsed (Nat.le_of_lt hs.1)
  unfold advance
  dsimp only
  split
  · next idle =>
      have hz := hs.2 idle
      simp [hs, idle, hz.2, vested]
  · next active =>
      split
      · next partialTime =>
          have upper := vested_bound s.amount (s.elapsed + dt) (Nat.le_of_lt partialTime)
          have lower := vested_mono s.amount s.elapsed (s.elapsed + dt) (by omega)
          have zero : dt - (day - s.elapsed) = 0 := by omega
          have z : vested s.queued 0 = 0 := by simp [vested]
          simp [valid, reserve, partialTime, active, zero, z,
            Nat.min_eq_right (Nat.le_of_lt partialTime)]
          omega
      · next complete =>
          rw [Nat.min_eq_left (Nat.le_of_not_gt complete), vested_day]
          split
          · next done =>
              have final : vested s.queued (min day (dt - (day - s.elapsed))) = s.queued := by
                rcases done with none | full
                · simp [none, vested]
                · rw [Nat.min_eq_left full, vested_day]
              rw [final]
              have z : vested 0 0 = 0 := by decide
              simp [empty, valid, reserve, z, show 0 < day by decide]
          · next running =>
              have nz : s.queued ≠ 0 := by omega
              have left : dt - (day - s.elapsed) < day := by omega
              have upper := vested_bound s.queued _ (Nat.le_of_lt left)
              simp [valid, reserve, left, nz, Nat.min_eq_right (Nat.le_of_lt left)]
              omega

theorem settle_exact (p : Position) (i : Nat) :
    owed p i * Q + remainder p i = scaled p i ∧ remainder p i < Q := by
  unfold owed scaled remainder
  rw [Nat.add_mul, Nat.add_assoc]
  have h := earned_exact p.units (i - p.checkpoint) p.fraction
  exact ⟨congrArg (p.pending * Q + ·) h.1, h.2⟩

theorem no_backpay (owner units i : Nat) :
    scaled (join owner units i) i = 0 := by simp [scaled, join]

theorem resize_exact (p : Position) (units i future : Nat) :
    scaled (resize p units i) future = scaled p i + units * (future - i) := by
  change owed p i * Q + (units * (future - i) + remainder p i) = _
  rw [Nat.add_comm (units * _), ← Nat.add_assoc, (settle_exact p i).1]

theorem resize_preserves (p : Position) (units i : Nat) :
    owed (resize p units i) i = owed p i ∧
    remainder (resize p units i) i = remainder p i := by
  have h := settle_exact (resize p units i) i
  have h' := settle_exact p i
  rw [resize_exact, Nat.sub_self, Nat.mul_zero, Nat.add_zero] at h
  unfold Q at *
  omega

theorem full_exit (p : Position) (i future : Nat) :
    owed (resize p 0 i) future = owed p i ∧
    remainder (resize p 0 i) future = remainder p i := by
  have h := settle_exact (resize p 0 i) future
  have h' := settle_exact p i
  rw [resize_exact, Nat.zero_mul, Nat.add_zero] at h
  unfold Q at *
  omega

theorem claim_exact (p q : Position) (signer i receiver amount : Nat)
    (ok : claim p signer i = some (q, receiver, amount)) :
    signer = p.owner ∧ receiver = p.owner ∧ 0 < amount ∧ amount = owed p i ∧
    q.owner = p.owner ∧ q.units = p.units ∧ q.checkpoint = i ∧
    q.fraction = remainder p i ∧ amount * Q + scaled q i = scaled p i ∧
    owed q i = 0 := by
  unfold claim at ok
  split at ok
  · next yes =>
      cases ok
      refine ⟨yes.1, rfl, yes.2, rfl, rfl, rfl, rfl, rfl, ?_, ?_⟩
      · simpa [scaled] using (settle_exact p i).1
      · have h := (settle_exact p i).2
        simpa [owed, earned, accrued] using Nat.div_eq_of_lt h
  · contradiction

theorem claim_after_exit (p : Position) (i future : Nat) (positive : 0 < owed p i) :
    ∃ q, claim (resize p 0 i) p.owner future = some (q, p.owner, owed p i) := by
  unfold claim
  rw [(full_exit p i future).1]
  simp [resize, positive]

theorem windows_bound (s : Stream) (dt : Nat) :
    (advance s dt).1.amount + (advance s dt).1.queued ≤ s.amount + s.queued := by
  unfold advance
  dsimp only
  split
  · exact Nat.le_refl _
  split
  · exact Nat.le_refl _
  split <;> simp [empty]

theorem clock_pause (b : Pool) (now : Nat) (hs : valid b.stream)
    (h : b.total = 0 ∨ now ≤ b.last) :
    tick b now = {b with last := max b.last now} := by
  have zero : seconds b.total b.last now = 0 := by unfold seconds; split <;> omega
  simp [tick, release, zero, advance_zero _ hs, increment]

theorem active_cons (p : Position) (ps : List Position) :
    active (p :: ps) = p.units + active ps := by simp [active]

theorem outstanding_cons (p : Position) (ps : List Position) (i : Nat) :
    outstanding (p :: ps) i = scaled p i + outstanding ps i := by simp [outstanding]

theorem current_cons (p : Position) (ps : List Position) (i : Nat) :
    current (p :: ps) i ↔ (p.checkpoint ≤ i ∧ p.fraction < Q) ∧ current ps i := by
  simp [current]

theorem outstanding_step (ps : List Position) (i delta : Nat) (ok : current ps i) :
    outstanding ps (i + delta) = outstanding ps i + active ps * delta := by
  induction ps with
  | nil => simp [outstanding, active]
  | cons p ps ih =>
    obtain ⟨⟨before, _⟩, tail⟩ := (current_cons p ps i).mp ok
    have split_time : i + delta - p.checkpoint = i - p.checkpoint + delta := by omega
    rw [outstanding_cons, outstanding_cons, active_cons, ih tail, Nat.add_mul]
    unfold scaled
    rw [split_time, Nat.mul_add]
    omega

theorem whole_bound (ps : List Position) (i : Nat) :
    payable ps i * Q ≤ outstanding ps i := by
  induction ps with
  | nil => simp [payable, outstanding]
  | cons p ps ih =>
    change (owed p i + payable ps i) * Q ≤ _
    rw [Nat.add_mul, outstanding_cons, ← (settle_exact p i).1]
    exact Nat.add_le_add (Nat.le_add_right _ _) ih

theorem distribute_safe {ps : List Position} {b : Pool} {loss : Nat} (h : Safe ps b loss)
    (s : Stream) (r t : Nat) (stream : valid s)
    (budget : reserve s + r = reserve b.stream)
    (windows : s.amount + s.queued ≤ b.stream.amount + b.stream.queued) :
    Safe ps {b with stream := s, last := t, index := b.index + increment r b.total}
      (loss + dust r b.total) := by
  refine ⟨stream, Nat.le_trans windows h.windows, h.lifetime, h.supply, h.total, ?_,
    h.balance, ?_, ?_⟩
  · intro p member
    obtain ⟨before, fraction⟩ := h.positions p member
    exact ⟨Nat.le_trans before (Nat.le_add_right _ _), fraction⟩
  · have bound : increment r b.total ≤ r * Q := Nat.div_le_self (r * Q) b.total
    have ih := h.index
    dsimp only
    unfold Q at *
    omega
  · have ih := h.exact
    have growth := index_exact r b.total
    dsimp only
    rw [outstanding_step _ _ _ h.positions, h.supply]
    unfold Q at *
    omega

theorem tick_safe {ps : List Position} {b : Pool} {loss : Nat} (h : Safe ps b loss)
    (now : Nat) : Safe ps (tick b now) (loss + dust (release b now).2 b.total) := by
  have stream := advance_exact b.stream (seconds b.total b.last now) h.stream
  exact distribute_safe h (release b now).1 (release b now).2 (max b.last now)
    stream.1 stream.2.1 (windows_bound _ _)

theorem change_spec (p q : Position) (signer i total amount : Nat) (adding : Bool)
    (ok : change p signer i total amount adding = some q) :
    signer = p.owner ∧ 0 < amount ∧ q.owner = p.owner ∧
    q = resize p (shift adding p.units amount) i ∧
    shift adding total amount = q.units + (total - p.units) ∧
    (if adding then q.units = p.units + amount else q.units + amount = p.units) := by
  cases adding <;> simp [change, shift] at ok
  all_goals
    obtain ⟨⟨owner, pos, covered, _, limit⟩, rfl⟩ := ok
    simp [shift, resize, owner, pos]
    omega

theorem withdraw_all (p : Position) (i total : Nat) (positive : 0 < p.units)
    (covered : p.units ≤ total) (before : p.checkpoint ≤ i) :
    change p p.owner i total p.units false = some (resize p 0 i) := by
  simp [change, shift, positive, covered, before]

theorem payable_backed {ps : List Position} {b : Pool} {loss : Nat}
    (h : Safe ps b loss) : payable ps b.index + reserve b.stream ≤ b.accounted := by
  have bound := whole_bound ps b.index
  have conserved := h.exact
  unfold Q at *
  omega

theorem action_safe {ps qs : List Position} {b next : Pool} {loss : Nat}
    (h : Safe ps b loss) (ok : Action ps b qs next) : Safe qs next loss := by
  cases ok with
  | funding amount positive cap =>
    obtain ⟨v, eq, _, _⟩ := fund_exact b.stream amount h.stream positive
    refine ⟨v, ?_, cap, h.supply, h.total, h.positions, ?_, ?_, ?_⟩
    · have windows := h.windows
      simp only [deposit, fund]
      split <;> dsimp only <;> omega
    · have balance := h.balance
      simp only [deposit]
      omega
    · have bound := h.index
      simp only [deposit]
      rw [eq, Nat.add_mul, Nat.add_mul, ← Nat.add_assoc]
      exact Nat.add_le_add_right bound _
    · have conserved := h.exact
      simp only [deposit]
      rw [eq, Nat.add_mul, Nat.add_mul, ← Nat.add_assoc, conserved]
  | enter owner signer amount signed positive cap =>
    refine ⟨h.stream, h.windows, h.lifetime, ?_, cap, ?_, h.balance, h.index, ?_⟩
    · simp only [active_cons, join, h.supply, Nat.add_comm]
    · rw [current_cons]
      exact ⟨⟨Nat.le_refl _, show 0 < Q by decide⟩, h.positions⟩
    · simp only [outstanding_cons, no_backpay, Nat.zero_add]
      exact h.exact
  | @adjust ps p q b signer amount adding changed =>
    have spec := change_spec _ _ _ _ _ _ _ changed
    obtain ⟨_, _, _, eq, totalEq, _⟩ := spec
    have supply := h.supply
    rw [active_cons] at supply
    refine ⟨h.stream, h.windows, h.lifetime, ?_, ?_, ?_, h.balance, h.index, ?_⟩
    · simp only [active_cons, totalEq]
      omega
    · have old := h.total
      change shift adding b.total amount < Q
      cases adding <;> simp [change, shift] at changed ⊢ <;> omega
    · rw [current_cons, eq]
      exact ⟨⟨Nat.le_refl _, (settle_exact _ _).2⟩, ((current_cons _ _ _).mp h.positions).2⟩
    · have conserved := h.exact
      rw [outstanding_cons] at conserved
      simp only [eq, outstanding_cons, resize_exact, Nat.sub_self, Nat.mul_zero, Nat.add_zero]
      exact conserved
  | @collect ps p q b signer receiver amount claimed =>
    obtain ⟨_, _, _, value, _, units, cp, frac, delta, _⟩ := claim_exact _ _ _ _ _ _ claimed
    have bound := payable_backed h
    change owed p b.index + payable ps b.index + reserve b.stream ≤ b.accounted at bound
    refine ⟨h.stream, h.windows, h.lifetime, ?_, h.total, ?_, ?_, h.index, ?_⟩
    · rw [active_cons, units, ← active_cons]
      exact h.supply
    · rw [current_cons]
      exact ⟨⟨Nat.le_of_eq cp, frac.symm ▸ (settle_exact p b.index).2⟩,
        ((current_cons _ _ _).mp h.positions).2⟩
    · have balance := h.balance
      simp only [pay]
      omega
    · have conserved := h.exact
      rw [outstanding_cons] at conserved
      simp only [pay, outstanding_cons]
      unfold Q at *
      omega

theorem sum_perm {xs ys : List Nat} (h : xs.Perm ys) : xs.sum = ys.sum := by
  induction h with
  | nil => rfl
  | cons _ _ ih => simp only [List.sum_cons, ih]
  | swap => simp only [List.sum_cons, Nat.add_left_comm]
  | trans _ _ ih jk => exact ih.trans jk

theorem member_bound {x : Nat} {xs : List Nat} (h : x ∈ xs) : x ≤ xs.sum := by
  induction xs with
  | nil => contradiction
  | cons a xs ih =>
    rw [List.sum_cons]
    rcases List.mem_cons.mp h with rfl | tail
    · exact Nat.le_add_right _ _
    · exact Nat.le_trans (ih tail) (Nat.le_add_left _ _)

theorem history_safe {ps b loss} (h : History ps b loss) : Safe ps b loss := by
  induction h with
  | start now =>
    constructor <;> simp [initial, valid, empty, active, current, reserve, vested, outstanding, Q, day]
  | @reorder ps qs b loss _ order ih =>
    have stake : active ps = active qs := sum_perm (order.map Position.units)
    have eq : outstanding ps b.index = outstanding qs b.index :=
      sum_perm (order.map (fun p => scaled p b.index))
    refine ⟨ih.stream, ih.windows, ih.lifetime, stake.symm.trans ih.supply, ih.total,
      ?_, ih.balance, ih.index, ?_⟩
    · exact fun p mem => ih.positions p (order.mem_iff.mpr mem)
    · rw [← eq]
      exact ih.exact
  | step _ now ok ih => exact action_safe (tick_safe ih now) ok

theorem cumulative {ps b loss} (h : History ps b loss) :
    active ps = b.total ∧ b.paid + b.accounted = b.lifetime ∧
    b.paid * Q + outstanding ps b.index + loss + reserve b.stream * Q = b.lifetime * Q ∧
    b.paid + payable ps b.index + reserve b.stream ≤ b.lifetime := by
  have safe := history_safe h
  have whole := payable_backed safe
  have conserved := safe.exact
  have balance := safe.balance
  refine ⟨safe.supply, ?_⟩
  unfold Q at *
  omega

-- The lifetime cap suffices even though the unbounded product of a u64
-- and a u128 would in general require 192 bits.
theorem machine_bounds {ps b loss} (h : History ps b loss) (now : Nat) (p : Position)
    (member : p ∈ ps) :
    let next := tick b now
    next.index < Q * Q ∧ p.checkpoint ≤ next.index ∧ p.units ≤ next.total ∧
    accrued p.units (next.index - p.checkpoint) p.fraction < Q * Q ∧
    owed p next.index ≤ next.accounted ∧ next.accounted < Q ∧
    next.paid + owed p next.index < Q := by
  have safe := tick_safe (history_safe h) now
  have cap := safe.lifetime
  have index := safe.index
  have balance := safe.balance
  have conserved := safe.exact
  have terms : scaled p (tick b now).index ≤ outstanding ps (tick b now).index := by
    apply member_bound
    exact List.mem_map_of_mem member
  have covered : p.units ≤ (tick b now).total := by
    rw [← safe.supply]
    apply member_bound
    exact List.mem_map_of_mem member
  have cp := (safe.positions p member).1
  have whole := (settle_exact p (tick b now).index).1
  have credit : accrued p.units ((tick b now).index - p.checkpoint) p.fraction ≤
      scaled p (tick b now).index := Nat.le_add_left _ _
  dsimp only
  unfold Q at *
  omega

-- SPL and native balance checks are conditional on exact transfer deltas.
-- Neither gifts to the vault nor rent in the pool are distributable credit.
theorem principal_transfer (adding : Bool) (total vault wallet v' w' amount : Nat)
    (backed : total ≤ vault) (enough : adding = false → amount ≤ total)
    (ok : if adding then v' = vault + amount ∧ wallet = w' + amount
          else vault = v' + amount ∧ w' = wallet + amount) :
    v' + w' = vault + wallet ∧ shift adding total amount ≤ v' ∧
    v' - shift adding total amount = vault - total := by
  cases adding <;> simp [shift] at * <;> omega

theorem native_payout (b : Pool) (balance wallet rent amount : Nat)
    (backed : rent + b.accounted ≤ balance) (covered : amount ≤ b.accounted) :
    balance - amount + (wallet + amount) = balance + wallet ∧
    rent + (pay b amount).accounted ≤ balance - amount ∧
    balance - amount - (pay b amount).accounted = balance - b.accounted := by
  simp only [pay]
  omega

theorem checkpoint_time (b : Pool) (now : Nat) :
    (tick b now).last = max b.last now ∧
    (tick b now).index = b.index + increment (release b now).2 b.total :=
  ⟨rfl, rfl⟩

-- Positive funding cannot buy elapsed time or change already accrued claims.
theorem native_funding (b : Pool) (amount balance after rent : Nat)
    (positive : 0 < amount) (cap : b.lifetime + amount < Q)
    (validStream : valid b.stream) (backed : rent + b.accounted ≤ balance)
    (transfer : after = balance + amount) :
    (deposit b amount).lifetime < Q ∧
    reserve (deposit b amount).stream = reserve b.stream + amount ∧
    (deposit b amount).index = b.index ∧
    (deposit b amount).total = b.total ∧
    (deposit b amount).paid = b.paid ∧
    rent + (deposit b amount).accounted ≤ after ∧
    after - (deposit b amount).accounted = balance - b.accounted := by
  refine ⟨cap, (fund_exact b.stream amount validStream positive).2.1, rfl, rfl, rfl, ?_⟩
  simp only [deposit]
  omega

theorem queue_policy (s : Stream) (a : Nat) :
    (s.elapsed = 0 → fund s a = {s with amount := s.amount + a}) ∧
    (0 < s.elapsed → fund s a = {s with queued := s.queued + a}) := by
  unfold fund
  split
  · exact ⟨fun _ => rfl, fun h => by omega⟩
  · exact ⟨fun h => by contradiction, fun _ => rfl⟩

theorem no_repeat (p q : Position) (signer i receiver amount : Nat)
    (ok : claim p signer i = some (q, receiver, amount)) (next : Nat) :
    claim q next i = none := by
  obtain ⟨_, _, _, _, _, _, _, _, _, zero⟩ := claim_exact _ _ _ _ _ _ ok
  simp [claim, zero]

theorem target : Target := by
  exact ⟨index_floor,
    earned_exact,
    earned_floor,
    carry_composes,
    interval_bound,
    advance_exact,
    queue_policy,
    checkpoint_time,
    clock_pause,
    native_funding,
    no_backpay,
    settle_exact,
    resize_exact,
    resize_preserves,
    full_exit,
    change_spec,
    withdraw_all,
    claim_exact,
    claim_after_exit,
    no_repeat,
    principal_transfer,
    native_payout,
    machine_bounds,
    cumulative⟩

end RevenueStake
