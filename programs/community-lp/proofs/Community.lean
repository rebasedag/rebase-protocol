/- The settlement kernel for programs/community-lp. Lean 4.36, standard library.
   All values are natural numbers in lamports, seconds and raw liquidity units.
   Addresses represent already authenticated Solana keys. The external venue
   supplies the fee-growth counters. This is not a model of its implementation. -/
import Std

set_option autoImplicit false
namespace CommunityLP

abbrev B : Nat := 18446744073709551616
abbrev Q : Nat := 340282366920938463463374607431768211456
abbrev M : Nat := 115792089237316195423570985008687907853269984665640564039457584007913129639936

def mulHigh (a b c d : Nat) : Nat :=
  let t := a*d + b*d / B
  let u := b*c + t % B
  a*c + t / B + u / B

theorem product (a b c d : Nat) :
    (a*B + b)*(c*B + d) = a*c*Q + a*d*B + b*c*B + b*d := by
  change _ = a*c*(B*B) + _ + _ + _
  simp only [Nat.add_mul, Nat.mul_add]
  ac_rfl

-- The two carry steps in Rust compute exactly the top half of the product.
theorem high_exact (a b c d : Nat) :
    mulHigh a b c d = (a*B+b)*(c*B+d) / Q := by
  rw [product]
  unfold mulHigh
  dsimp only
  unfold B Q
  omega

theorem limb_bounds (a b c d : Nat) (ha : a < B) (hb : b < B) (hc : c < B) (hd : d < B) :
    let t := a*d + b*d / B
    let u := b*c + t % B
    t < Q ∧ u < Q ∧ mulHigh a b c d < Q := by
  have bound (z w : Nat) (hz : z < B) (hw : w < B) : z*w ≤ (B-1)*(B-1) :=
    Nat.mul_le_mul (by omega) (by omega)
  have := bound a d ha hd
  have := bound b d hb hd
  have := bound b c hb hc
  have := bound a c ha hc
  unfold mulHigh
  dsimp only
  unfold B Q at *
  omega

def growth (g checkpoint : Nat) := (g + M - checkpoint) % M
def earned (liq delta : Nat) := liq * delta / Q
def cap (amount : Nat) := min (B-1) amount

theorem wrap (g c : Nat) (hg : g < M) (hc : c < M) :
    growth g c = if g ≥ c then g - c else M + g - c := by
  unfold growth M at *
  split <;> omega

theorem subtract_limbs (gh gl ch cl : Nat) (h1 : gl < Q) (h2 : cl < Q)
    (h3 : gh < Q) (h4 : ch < Q) :
    growth (gh*Q+gl) (ch*Q+cl) =
      ((gh+Q-ch-(if gl < cl then 1 else 0)) % Q)*Q + (gl+Q-cl) % Q := by
  unfold growth
  unfold Q M at *
  split <;> omega

-- Even if the intermediate 128-bit product saturates, the final u64 is identical.
theorem pending_exact (l hi lo old : Nat) :
    cap (old + cap (min (Q-1) (min (Q-1) (hi*l) + lo*l / Q))) =
    cap (old + earned l (hi*Q+lo)) := by
  unfold cap earned
  rw [Nat.mul_add, ← Nat.mul_assoc, Nat.mul_comm l hi, Nat.mul_comm l lo]
  unfold Q B
  omega

theorem rounds_down (l delta : Nat) :
    earned l delta * Q ≤ l*delta ∧ l*delta < (earned l delta+1)*Q := by
  unfold earned Q
  omega

-- For a fixed liquidity interval, even the sum across all providers
-- cannot exceed the LP fees made available to this interval.
def distribution (ls : List Nat) (delta : Nat) := (ls.map (fun l => earned l delta)).sum

theorem aggregate (ls : List Nat) (delta : Nat) :
    distribution ls delta * Q ≤ ls.sum * delta := by
  induction ls with
  | nil => simp [distribution]
  | cons l tail ih =>
    change (earned l delta + distribution tail delta)*Q ≤ (l+tail.sum)*delta
    rw [Nat.add_mul, Nat.add_mul]
    exact Nat.add_le_add (rounds_down l delta).1 ih

theorem no_overpayment (ls : List Nat) (fees : Nat) :
    distribution ls (fees*Q / ls.sum) ≤ fees := by
  have h := aggregate ls (fees*Q / ls.sum)
  have h' := Nat.div_mul_le_self (fees*Q) ls.sum
  rw [Nat.mul_comm ls.sum] at h
  unfold Q at *
  omega

structure Position where
  owner : Nat
  liq : Nat
  checkpoint : Nat
  pending : Nat
  last : Nat
  deriving DecidableEq

def owed (p : Position) (g : Nat) :=
  cap (p.pending + earned p.liq (growth g p.checkpoint))

def join (owner l g now : Nat) : Position := ⟨owner, l, g, 0, now⟩

def resize (p : Position) (l g : Nat) : Position :=
  {p with liq := l, pending := owed p g, checkpoint := g}

def allowed (p : Position) (now : Nat) : Prop :=
  p.last > 0 ∧ now ≥ p.last + 300

def claim (p : Position) (g now : Nat) : Option (Position × Nat × Nat) :=
  if p.last > 0 ∧ now ≥ p.last + 300 ∧ owed p g > 0 then
    some ({p with last := now, pending := 0, checkpoint := g}, p.owner, owed p g)
  else none

@[simp] theorem cap_twice (x : Nat) : cap (cap x) = cap x := by
  unfold cap
  omega

@[simp] theorem growth_self (g : Nat) : growth g g = 0 := by
  rw [growth, Nat.add_comm, Nat.add_sub_cancel, Nat.mod_self]

@[simp] theorem no_delta (l : Nat) : earned l 0 = 0 := by
  rw [earned, Nat.mul_zero, Nat.zero_div]

@[simp] theorem no_position (delta : Nat) : earned 0 delta = 0 := by
  rw [earned, Nat.zero_mul, Nat.zero_div]

theorem no_backpay (owner l g now : Nat) : owed (join owner l g now) g = 0 := by
  change cap (0 + earned l (growth g g)) = 0
  rw [growth_self, no_delta]
  decide

theorem resize_preserves (p : Position) (l g : Nat) :
    owed (resize p l g) g = owed p g ∧ (resize p l g).last = p.last ∧
    (resize p l g).owner = p.owner := by
  refine ⟨?_, rfl, rfl⟩
  change cap (owed p g + earned l (growth g g)) = owed p g
  rw [growth_self, no_delta, Nat.add_zero]
  exact cap_twice _

theorem withdrawal_keeps_fees (p : Position) (g future : Nat) :
    owed (resize p 0 g) future = owed p g := by
  change cap (owed p g + earned 0 (growth future g)) = owed p g
  rw [no_position, Nat.add_zero]
  exact cap_twice _

theorem restriction (p q : Position) (g now recipient amount : Nat)
    (h : claim p g now = some (q, recipient, amount)) :
    allowed p now ∧ recipient = p.owner ∧ amount = owed p g ∧ amount > 0 ∧
    q.liq = p.liq ∧ q.owner = p.owner ∧ q.last = now ∧ owed q g = 0 := by
  unfold claim at h
  split at h
  · next valid =>
      rcases valid with ⟨positive, elapsed, paid⟩
      cases h
      refine ⟨⟨positive, elapsed⟩, rfl, rfl, paid, rfl, rfl, rfl, ?_⟩
      exact no_backpay _ _ _ _
  · contradiction

theorem next_claim (p q r : Position) (g t u v a b c d : Nat)
    (first : claim p g t = some (q, a, b)) (second : claim q u v = some (r, c, d)) :
    v ≥ t+300 ∧ a = c := by
  obtain ⟨_, ha, _, _, _, ho, ht, _⟩ := restriction _ _ _ _ _ _ first
  obtain ⟨⟨_, hv⟩, hc, _⟩ := restriction _ _ _ _ _ _ second
  exact ⟨ht ▸ hv, ha.trans (ho.symm.trans hc.symm)⟩

theorem no_replay (p q : Position) (g t next a b : Nat)
    (first : claim p g t = some (q, a, b)) : claim q g next = none := by
  obtain ⟨_, _, _, _, _, _, _, hz⟩ := restriction _ _ _ _ _ _ first
  simp [claim, hz]

theorem claim_conserves (p q : Position) (g t receiver amount wallet vault : Nat)
    (ok : claim p g t = some (q, receiver, amount)) (funded : vault ≥ amount) :
    wallet + amount + owed q g = wallet + owed p g ∧
    wallet + amount + (vault - amount) = wallet + vault := by
  obtain ⟨_, _, ha, _, _, _, _, hz⟩ := restriction _ _ _ _ _ _ ok
  omega

theorem can_claim (p : Position) (g now : Nat)
    (time : allowed p now) (funds : owed p g > 0) :
    ∃ q, claim p g now = some (q, p.owner, owed p g) := by
  unfold claim
  rw [ite_eq_left ⟨time.1, time.2, funds⟩]
  exact ⟨_, rfl⟩

theorem no_clock_reset_on_empty (p : Position) (g now : Nat)
    (empty : owed p g = 0) : claim p g now = none := by
  simp [claim, empty]

-- One side of a successful transfer. Opposite vault and wallet deltas
-- are checked independently for each asset in reconcile.
abbrev paidOut (v v' w w' amount : Nat) : Prop :=
  w' ≥ w ∧ v ≥ v' ∧ w'-w = amount ∧ v-v' = amount

theorem exact_payout (v v' w w' amount : Nat) (ok : paidOut v v' w w' amount) :
    v+w = v'+w' ∧ w' = w+amount ∧ v = v'+amount := by
  unfold paidOut at ok
  omega

-- Combine both limbs of the update and the two saturation steps.
-- a,b and c,d are the 64-bit halves of liquidity and low index delta.
def machinePending (a b c d hi old : Nat) :=
  cap (old + cap (min (Q-1) (min (Q-1) (hi*(a*B+b)) + mulHigh c d a b)))

theorem machine_refines (a b c d hi old : Nat) :
    machinePending a b c d hi old =
      cap (old + earned (a*B+b) (hi*Q + (c*B+d))) := by
  unfold machinePending
  rw [high_exact]
  exact pending_exact _ _ _ _

-- Match math::pending's two [low, high] inputs, including the borrow.
def rawPending (l gl gh cl ch old : Nat) :=
  let lo := (gl + Q - cl) % Q
  let hi := (gh + Q - ch - (if gl < cl then 1 else 0)) % Q
  machinePending (l / B) (l % B) (lo / B) (lo % B) hi old

theorem raw_pending_refines (l gl gh cl ch old : Nat)
    (hgl : gl < Q) (hgh : gh < Q) (hcl : cl < Q) (hch : ch < Q) :
    rawPending l gl gh cl ch old =
      cap (old + earned l (growth (gh*Q+gl) (ch*Q+cl))) := by
  have split_word (x : Nat) : x / B * B + x % B = x := by
    rw [Nat.mul_comm, Nat.div_add_mod]
  unfold rawPending
  dsimp only
  rw [machine_refines, split_word, split_word, subtract_limbs gh gl ch cl hgl hcl hgh hch]

-- The raw threshold ensures there is a nonzero output at every price
-- in the full range. One of the two assets suffices even at a boundary.
theorem exit_not_dust (l s : Nat) (hl : 2*B ≤ l)
    (lo : 4295048016 ≤ s) (hi : s ≤ 79226673521066979257578248091) :
    0 < l * (79226673521066979257578248091 - s) / (79226673521066979257578248091 * s) ∨
    0 < l * (s - 4295048016) / Q := by
  by_cases low : s ≤ B
  · left
    apply Nat.div_pos
    · have h := Nat.mul_le_mul_right (79226673521066979257578248091 - s) hl
      unfold B at *
      omega
    · omega
  · right
    apply Nat.div_pos
    · have h := Nat.mul_le_mul_right (s - 4295048016) hl
      unfold B Q at *
      omega
    · decide

-- A payout call has no caller-controlled recipient. A size change
-- requires the member's signature, regardless of timestamp.
def changeSize (p : Position) (signer newSize g : Nat) : Option Position :=
  if signer = p.owner ∧ (newSize = 0 ∨ newSize ≥ 2*B)
  then some (resize p newSize g)
  else none

theorem owner_required (p q : Position) (signer newSize g : Nat)
    (ok : changeSize p signer newSize g = some q) :
    signer = p.owner ∧ q.owner = p.owner ∧ owed q g = owed p g ∧ q.last = p.last := by
  unfold changeSize at ok
  split at ok
  · next valid =>
      cases ok
      exact ⟨valid.1, rfl, (resize_preserves p newSize g).1, rfl⟩
  · contradiction

theorem full_exit_any_time (p : Position) (g : Nat) :
    changeSize p p.owner 0 g = some (resize p 0 g) := by
  simp [changeSize]

-- The replay decodes the requested delta, not a target read from the result.
-- None means the owner account was not marked as a signer.
def applyDelta (adding : Bool) (old delta : Nat) : Option Nat :=
  if delta = 0 then none
  else if adding then
    if 2*B ≤ delta ∧ old + delta < Q then some (old + delta) else none
  else if delta ≤ old then some (old - delta) else none

def openPosition (owner : Nat) (signer : Option Nat) (size g now : Nat) : Option Position :=
  if signer = some owner ∧ 2*B ≤ size ∧ size < Q ∧ now > 0 then
    some (join owner size g now)
  else none

def resizeBy (p : Position) (signer : Option Nat) (adding : Bool) (delta g : Nat) :
    Option Position := do
  let s ← signer
  let size ← applyDelta adding p.liq delta
  changeSize p s size g

theorem resize_by_spec (p q : Position) (signer : Option Nat) (adding : Bool) (delta g : Nat)
    (ok : resizeBy p signer adding delta g = some q) :
    signer = some p.owner ∧ applyDelta adding p.liq delta = some q.liq ∧
    q = resize p q.liq g := by
  cases signer with
  | none => contradiction
  | some s =>
    cases h : applyDelta adding p.liq delta with
    | none => simp [resizeBy, h] at ok
    | some l =>
      simp only [resizeBy, h, bind, Option.bind, changeSize] at ok
      split at ok
      · next valid =>
        cases ok
        exact ⟨congrArg some valid.1, rfl, rfl⟩
      · contradiction

def canClose (p : Position) (signer : Option Nat) : Bool :=
  decide (signer = some p.owner ∧ p.liq = 0 ∧ p.pending = 0)

-- The runtime authenticates signers. The replay derives canonical addresses
-- independently of the supplied destination accounts and reads both SPL owners.
def authorizedExit (owner : Nat) (signer : Option Nat) (canonical : Bool)
    (xOwner yOwner : Nat) : Bool :=
  decide (xOwner = owner ∧ yOwner = owner ∧ (canonical = true ∨ signer = some owner))

theorem alternate_requires_owner (owner : Nat) (signer : Option Nat) (x y : Nat)
    (ok : authorizedExit owner signer false x y = true) :
    signer = some owner ∧ x = owner ∧ y = owner := by
  simp [authorizedExit] at ok
  exact ⟨ok.2.2, ok.1, ok.2.1⟩

-- Keep fractions until the position actually checkpoints. Comparing the increase
-- in whole lamports to the latest swap alone misses carry from earlier swaps.
def scaled (p : Position) (g : Nat) :=
  p.pending * Q + p.liq * growth g p.checkpoint

def outstanding (ps : List Position) (g : Nat) :=
  (ps.map (fun p => scaled p g)).sum

def active (ps : List Position) := (ps.map Position.liq).sum

theorem owed_bound (p : Position) (g : Nat) : owed p g * Q ≤ scaled p g := by
  unfold scaled owed cap
  refine Nat.le_trans (Nat.mul_le_mul_right Q (Nat.min_le_right _ _)) ?_
  rw [Nat.add_mul]
  exact Nat.add_le_add_left (rounds_down _ _).1 _

theorem resize_bound (p : Position) (l g : Nat) :
    scaled (resize p l g) g ≤ scaled p g := by
  change owed p g * Q + l * growth g g ≤ scaled p g
  rw [growth_self, Nat.mul_zero, Nat.add_zero]
  exact owed_bound _ _

theorem payout_bound (p q : Position) (g t recipient amount : Nat)
    (ok : claim p g t = some (q, recipient, amount)) :
    amount * Q + scaled q g ≤ scaled p g := by
  unfold claim at ok
  split at ok
  · cases ok
    change owed p g * Q + (0 * Q + p.liq * growth g g) ≤ scaled p g
    rw [growth_self, Nat.mul_zero, Nat.zero_mul, Nat.add_zero]
    exact owed_bound _ _
  · contradiction

theorem growth_advance (g delta c : Nat) :
    growth ((g + delta) % M) c ≤ growth g c + delta := by
  unfold growth
  generalize M = m
  by_cases hc : c ≤ g + m
  case neg =>
    have bound := Nat.mod_le (g + delta) m
    refine Nat.le_trans (Nat.mod_le _ _) ?_
    omega
  by_cases h : c ≤ (g + delta) % m + m
  · have split_index := Nat.mod_add_div (g + delta) m
    have eq : (g + delta) % m + m - c + m * ((g + delta) / m) =
        g + m - c + delta := by omega
    rw [← Nat.add_mul_mod_self_left _ m ((g + delta) / m), eq, ← Nat.mod_add_mod]
    exact Nat.mod_le _ _
  · simp [Nat.sub_eq_zero_of_le (Nat.le_of_lt (Nat.lt_of_not_ge h))]

theorem outstanding_advance (ps : List Position) (g delta : Nat) :
    outstanding ps ((g + delta) % M) ≤ outstanding ps g + active ps * delta := by
  induction ps with
  | nil => simp [outstanding, active]
  | cons p ps ih =>
    have step := Nat.mul_le_mul_left p.liq (growth_advance g delta p.checkpoint)
    rw [Nat.mul_add] at step
    change scaled p _ + outstanding ps _ ≤
      scaled p g + outstanding ps g + (p.liq + active ps) * delta
    rw [Nat.add_mul]
    unfold scaled
    omega

-- A swap supplies net LP fees and the total active liquidity, including
-- positions outside this program. The venue's Q128 index rule is an assumption.
theorem swap_bound (ps : List Position) (g fees total : Nat) (covers : active ps ≤ total) :
    outstanding ps ((g + fees * Q / total) % M) ≤ outstanding ps g + fees * Q := by
  apply Nat.le_trans (outstanding_advance ps g (fees * Q / total))
  apply Nat.add_le_add_left
  apply Nat.le_trans (Nat.mul_le_mul_right _ covers)
  rw [Nat.mul_comm]
  exact Nat.div_mul_le_self _ _

-- Positions, current index, cumulative LP fees, cumulative payouts. Reordering
-- lets any member take the next action. A failed transaction leaves no step.
inductive History : List Position → Nat → Nat → Nat → Prop where
  | start (g : Nat) : History [] g 0 0
  | swap {ps g fees paid total} (prev : History ps g fees paid)
      (covers : active ps ≤ total) (net : Nat) :
      History ps ((g + net * Q / total) % M) (fees + net) paid
  | reorder {ps qs g fees paid} (prev : History ps g fees paid) (order : ps.Perm qs) :
      History qs g fees paid
  | enter {ps g fees paid owner signer l now p} (prev : History ps g fees paid)
      (ok : openPosition owner signer l g now = some p) :
      History (p :: ps) g fees paid
  | change {ps p g fees paid signer adding delta q} (prev : History (p :: ps) g fees paid)
      (ok : resizeBy p signer adding delta g = some q) :
      History (q :: ps) g fees paid
  | collect {ps p g fees paid now q owner amount} (prev : History (p :: ps) g fees paid)
      (ok : claim p g now = some (q, owner, amount)) :
      History (q :: ps) g fees (paid + amount)
  | close {ps p g fees paid signer} (prev : History (p :: ps) g fees paid)
      (ok : canClose p signer = true) :
      History ps g fees paid

theorem outstanding_cons (p : Position) (ps : List Position) (g : Nat) :
    outstanding (p :: ps) g = scaled p g + outstanding ps g := by
  simp only [outstanding, List.map_cons, List.sum_cons]

theorem outstanding_perm {ps qs : List Position} (g : Nat) (order : ps.Perm qs) :
    outstanding ps g = outstanding qs g := by
  induction order with
  | nil => rfl
  | cons _ _ ih => rw [outstanding_cons, outstanding_cons, ih]
  | swap => simp only [outstanding_cons, Nat.add_left_comm]
  | trans _ _ ih jk => exact ih.trans jk

-- Rounding, saturation and wrap may discard value. No step can create it.
theorem cumulative_scaled {ps g fees paid} (h : History ps g fees paid) :
    paid * Q + outstanding ps g ≤ fees * Q := by
  induction h with
  | start => simp only [outstanding, List.map_nil, List.sum_nil, Nat.zero_mul, Nat.add_zero, Nat.le_refl]
  | swap _ covers net ih =>
    rw [Nat.add_mul]
    refine Nat.le_trans (Nat.add_le_add_left (swap_bound _ _ net _ covers) _) ?_
    rw [← Nat.add_assoc]
    exact Nat.add_le_add_right ih _
  | reorder _ order ih =>
    rw [← outstanding_perm _ order]
    exact ih
  | enter _ ok ih =>
    unfold openPosition at ok
    split at ok
    · cases ok
      rw [outstanding_cons]
      simp only [scaled, join, growth_self, Nat.zero_mul, Nat.mul_zero, Nat.zero_add]
      exact ih
    · cases ok
  | change _ ok ih =>
    have eq := (resize_by_spec _ _ _ _ _ _ ok).2.2
    rw [outstanding_cons] at ih ⊢
    rw [eq]
    exact Nat.le_trans (Nat.add_le_add_left (Nat.add_le_add_right (resize_bound _ _ _) _) _) ih
  | collect _ ok ih =>
    have bound := payout_bound _ _ _ _ _ _ ok
    rw [outstanding_cons] at ih ⊢
    rw [Nat.add_mul, Nat.add_assoc, ← Nat.add_assoc (_ * Q) (scaled _ _) (outstanding _ _)]
    exact Nat.le_trans (Nat.add_le_add_left (Nat.add_le_add_right bound _) _) ih
  | close _ _ ih =>
    rw [outstanding_cons] at ih
    exact Nat.le_trans (Nat.add_le_add_left (Nat.le_add_left _ _) _) ih

theorem whole_bound (ps : List Position) (g : Nat) :
    (ps.map (fun p => owed p g)).sum * Q ≤ outstanding ps g := by
  induction ps with
  | nil => simp only [outstanding, List.map_nil, List.sum_nil, Nat.zero_mul, Nat.le_refl]
  | cons p ps ih =>
    rw [List.map_cons, List.sum_cons, Nat.add_mul, outstanding_cons]
    exact Nat.add_le_add (owed_bound p g) ih

theorem cumulative_no_overpayment {ps g fees paid} (h : History ps g fees paid) :
    paid + (ps.map (fun p => owed p g)).sum ≤ fees := by
  have bound := Nat.le_trans (Nat.add_le_add_left (whole_bound ps g) (paid * Q))
    (cumulative_scaled h)
  rw [← Nat.add_mul] at bound
  exact Nat.le_of_mul_le_mul_right bound (by decide : 0 < Q)

end CommunityLP
