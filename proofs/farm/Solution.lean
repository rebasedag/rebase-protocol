import Bounty

namespace Solution
open Bounty

theorem shareFloor (raised budget amount : Nat) (h : 0 < raised) :
    share raised budget amount * raised ≤ amount * budget ∧
    amount * budget < (share raised budget amount + 1) * raised :=
  ⟨Nat.div_mul_le_self _ _, (Nat.div_lt_iff_lt_mul h).mp (Nat.lt_succ_self _)⟩

theorem receiptSum (raised budget : Nat) (xs : List Nat) (h : 0 < raised) :
    paid raised budget xs * raised ≤ xs.sum * budget ∧
    (xs ≠ [] → xs.sum * budget < (paid raised budget xs + xs.length) * raised) := by
  induction xs with
  | nil => simp [paid]
  | cons x xs ih =>
    have head := shareFloor raised budget x h
    have tail : xs.sum * budget ≤ (paid raised budget xs + xs.length) * raised := by
      by_cases empty : xs = []
      · simp [empty]
      · exact Nat.le_of_lt (ih.2 empty)
    have eq : paid raised budget (x :: xs) = share raised budget x + paid raised budget xs :=
      by simp [paid]
    rw [eq, List.sum_cons, List.length_cons, Nat.add_mul, Nat.add_mul]
    refine ⟨Nat.add_le_add head.1 ih.1, fun _ => ?_⟩
    rw [show share raised budget x + paid raised budget xs + (xs.length + 1) =
      share raised budget x + 1 + (paid raised budget xs + xs.length) by omega, Nat.add_mul]
    exact Nat.add_lt_add_of_lt_of_le head.2 tail

theorem budgetBound {raised : Nat} (budget : Nat) (xs : List Nat)
    (h : 0 < raised) (covered : xs.sum ≤ raised) :
    paid raised budget xs ≤ budget ∧
    (xs.sum = raised → budget - paid raised budget xs < xs.length) := by
  have batch := receiptSum raised budget xs h
  have le : paid raised budget xs ≤ budget := by
    apply Nat.le_of_mul_le_mul_right _ h
    rw [Nat.mul_comm budget]
    exact Nat.le_trans batch.1 (Nat.mul_le_mul_right _ covered)
  refine ⟨le, fun all => ?_⟩
  have nonempty : xs ≠ [] := by
    intro empty
    simp [empty] at all
    omega
  have lt := batch.2 nonempty
  rw [all, Nat.mul_comm raised] at lt
  have := Nat.lt_of_mul_lt_mul_right lt
  omega

theorem validRows (buyers lp : Nat) :
    validAllocations buyers lp ↔ 0 < buyers ∧ 0 < lp ∧ buyers + lp = start := by
  unfold validAllocations checkedAdd64
  split
  · simp only [Option.some.injEq]
  · have width : start ≤ max64 := by decide
    constructor
    · rintro ⟨_, _, impossible⟩
      contradiction
    · rintro ⟨_, _, total⟩
      omega

theorem allocation : Allocation := by
  refine ⟨validRows, ?_, shareFloor, ?_⟩
  · intro s
    unfold Sale.matchesTerms
    rw [validRows, show start = 100_000_000_000 by decide]
    constructor
    · rintro ⟨⟨buyers, lp, total⟩, terms⟩
      exact ⟨buyers, by omega, by omega, terms⟩
    · rintro ⟨buyers, upper, complement, terms⟩
      exact ⟨⟨buyers, by omega, by omega⟩, terms⟩
  intro s xs taken sale receipts venue
  obtain ⟨rows, team, protocol, bp, pos, accepted, _⟩ := sale
  obtain ⟨claims, pool, total⟩ := (validRows _ _).mp rows
  have h : 0 < s.raised := by omega
  have x := budgetBound s.claims xs h receipts
  have y := budgetBound (s.raised - s.accepted) xs h receipts
  have quote : s.accepted * s.poolBps / 10_000 + s.accepted / 20 +
      (if s.accepted % 20 = 0 then 0 else 1) = s.accepted := by
    rw [bp]
    split <;> omega
  dsimp only
  rw [quote, bp]
  have width : start ≤ max64 := by decide
  exact ⟨claims, by omega, pool, by omega, total, by omega, by omega,
    x.1, by omega, y.1, by omega, by omega, by omega, fun eq => ⟨x.2 eq, y.2 eq⟩⟩

theorem debitBound (a : Leg) (n b : Nat) (hd : 0 < a.den) :
    a.debit n ≤ b ↔ n * a.num ≤ b * a.den := by
  unfold Leg.debit
  rw [← Nat.lt_succ_iff, Nat.div_lt_iff_lt_mul hd, Nat.succ_mul]
  omega

theorem boundA (s x n : Nat) (lo : low ≤ s) :
    n ≤ limitA s x ↔ n ≤ max128 ∧ (legA s).debit n ≤ x := by
  have den : 0 < (legA s).den :=
    Nat.mul_pos (Nat.lt_of_lt_of_le (by decide : 0 < low) lo) (by decide : 0 < high)
  rw [debitBound _ _ _ den]
  dsimp only [legA, limitA]
  rw [← Nat.mul_assoc x s high]
  split
  · next h =>
    refine ⟨fun fit => ⟨fit, ?_⟩, And.left⟩
    rcases h with endpoint | overflow
    · rw [Nat.sub_eq_zero_of_le endpoint, Nat.mul_zero]
      exact Nat.zero_le _
    · exact Nat.mul_le_mul (Nat.le_trans fit (Nat.le_of_lt overflow)) (Nat.sub_le _ _)
  · next h =>
    have positive : 0 < high - s := by omega
    rw [Nat.le_min, Nat.le_div_iff_mul_le positive]

theorem boundB (s y n : Nat) (lo : low ≤ s) :
    n ≤ limitB s y ↔ n ≤ max128 ∧ (legB s).debit n ≤ y := by
  rw [debitBound _ _ _ (by decide : 0 < 2 ^ 128)]
  dsimp only [legB, limitB]
  split
  · next h => simp [h]
  · next h =>
    have positive : 0 < s - low := by omega
    rw [Nat.le_min, Nat.le_div_iff_mul_le positive]

theorem capacity (s x y n : Nat) (lo : low ≤ s) :
    n ≤ supported s x y ↔ n ≤ max128 ∧ (legA s).debit n ≤ x ∧ (legB s).debit n ≤ y := by
  rw [supported, Nat.le_min, boundA s x n lo, boundB s y n lo]
  exact ⟨fun h => ⟨h.1.1, h.1.2, h.2.2⟩, fun h => ⟨⟨h.1, h.2.1⟩, h.1, h.2.2⟩⟩

theorem balanceLeg {c d : Nat} (h : d ≤ c) : BalancedLeg c d := by
  refine ⟨h, ?_⟩
  intro before vault funded
  dsimp only
  omega

theorem handover : Handover := by
  intro s l outside lo hi enough fits
  let w := removeLP l
  let add := mobile s l
  have splitLP : 0 < keep l ∧ keep l + w = l ∧
      99 * l ≤ 100 * w ∧ 100 * w < 99 * l + 100 := by
    unfold w removeLP keep
    omega
  have cap := fun n => capacity s (outA s w) (outB s w) n lo
  have can := (cap add).mp (Nat.le_refl _)
  have noGain : add ≤ w := by
    by_cases top : s = high
    · have pos : low < s := by rw [top]; decide
      apply Nat.le_of_mul_le_mul_right _ (Nat.sub_pos_of_lt pos)
      exact Nat.le_trans ((debitBound (legB s) add _ (by decide : 0 < 2 ^ 128)).mp can.2.2)
        (Nat.div_mul_le_self _ _)
    · have den : 0 < (legA s).den :=
        Nat.mul_pos (Nat.lt_of_lt_of_le (by decide : 0 < low) lo) (by decide : 0 < high)
      have a := (debitBound (legA s) add _ den).mp can.2.1
      dsimp only [legA, outA] at a
      rw [Nat.div_div_eq_div_mul, Nat.mul_comm high s] at a
      apply Nat.le_of_mul_le_mul_right _ (Nat.sub_pos_of_lt (show s < high by omega))
      exact Nat.le_trans a (Nat.div_mul_le_self _ _)
  refine ⟨splitLP.1, splitLP.2.1, splitLP.2.2.1, splitLP.2.2.2, cap, noGain, ?_,
    ?_, ?_, ?_, balanceLeg can.2.1, balanceLeg can.2.2⟩ <;> omega

theorem tiers (s : Stream) (ok : ClockOK s) :
    tier s < 28 ∧ 0 < rate s ∧
    (room s = 0 ↔ s.supply = max64 ∨ s.issued = max64) := by
  obtain ⟨_, _, issued, supply, bottom, top⟩ := ok
  have positive : 0 < start := by decide
  have count := Nat.div_pos bottom positive
  have lt : tier s < 28 := by
    apply (Nat.log2_lt (Nat.ne_of_gt count)).mpr
    apply (Nat.div_lt_iff_lt_mul positive).mpr
    exact Nat.lt_of_le_of_lt top (by decide)
  have pow := Nat.pow_le_pow_right (by decide : 0 < 2) (show tier s ≤ 27 by omega)
  have dailyPos : 0 < rate s := Nat.div_pos (Nat.le_trans pow (by decide))
    (Nat.pow_pos (by decide : 0 < 2))
  have next : s.peak < start * 2 ^ (tier s + 1) := by
    rw [Nat.mul_comm]
    exact (Nat.div_lt_iff_lt_mul positive).mp Nat.lt_log2_self
  refine ⟨lt, dailyPos, ?_⟩
  unfold room threshold
  omega

theorem firstCrossing (s : Stream) (t : Nat) (ok : ClockOK s) (avail : 0 < room s)
    (reached : room s * day ≤ raw s t) :
    let c := crossing s
    0 < c ∧ c ≤ t ∧ raw s (c - 1) < room s * day ∧
    room s * day ≤ raw s c ∧ raw s c < room s * day + rate s := by
  have ratePos := (tiers s ok).2.1
  have needed : s.carry < room s * day := by
    have h := Nat.mul_le_mul_right day (show 1 ≤ room s from avail)
    rw [Nat.one_mul] at h
    exact Nat.lt_of_lt_of_le ok.1 h
  let c := crossing s
  let num := room s * day - s.carry + rate s - 1
  have a : c * rate s ≤ num := Nat.div_mul_le_self _ _
  have b : num < (c + 1) * rate s :=
    (Nat.div_lt_iff_lt_mul ratePos).mp (Nat.lt_succ_self _)
  rw [Nat.succ_mul] at b
  have pos : 0 < c := by
    apply Nat.pos_of_ne_zero
    intro hz
    rw [hz, Nat.zero_mul] at b
    unfold num at b
    omega
  have ts : c ≤ t := by
    apply (Nat.div_le_iff_le_mul ratePos).mpr
    unfold raw at reached
    omega
  refine ⟨pos, ts, ?_, ?_, ?_⟩
  · change (c - 1) * rate s + s.carry < room s * day
    rw [Nat.sub_mul, Nat.one_mul]
    unfold num at a
    omega
  · change room s * day ≤ c * rate s + s.carry
    unfold num at b
    omega
  · change c * rate s + s.carry < room s * day + rate s
    unfold num at a
    omega

theorem headroom (s : Stream) (ok : ClockOK s) :
    s.issued + room s ≤ max64 ∧ s.supply + room s ≤ max64 := by
  unfold ClockOK at ok
  unfold room threshold
  omega

theorem clockGrowth {s : Stream} {e r : Nat} (ok : ClockOK s)
    (hi : s.issued + e ≤ max64) (hs : s.supply + e ≤ max64)
    (hr : r < day) (idle : s.total = 0 → r = 0) : ClockOK (grow s e r) := by
  unfold ClockOK at ok
  dsimp only [ClockOK, grow]
  exact ⟨hr, idle, hi, Nat.le_max_right _ _, by omega, by omega⟩

theorem fillClock (s : Stream) (ok : ClockOK s) : ClockOK (grow s (room s) 0) :=
  clockGrowth ok (headroom s ok).1 (headroom s ok).2 (by decide) (fun _ => rfl)

theorem existsEmission (s : Stream) (t : Nat) (ok : ClockOK s) :
    ∃ e r, Emits s t e r := by
  induction t using Nat.strongRecOn generalizing s with
  | ind t ih =>
    by_cases zero : t = 0
    · subst t
      exact ⟨_, _, .now⟩
    have time := Nat.pos_of_ne_zero zero
    by_cases idle : s.total = 0
    · exact ⟨_, _, .idle time idle⟩
    have active := Nat.pos_of_ne_zero idle
    by_cases cap : room s = 0
    · exact ⟨_, _, .capped time active cap⟩
    have avail := Nat.pos_of_ne_zero cap
    by_cases under : raw s t < room s * day
    · exact ⟨_, _, .withinTier time active avail under⟩
    have reached := Nat.le_of_not_lt under
    have c := (firstCrossing s t ok avail reached).1
    obtain ⟨e, r, rest⟩ := ih (t - crossing s) (by omega) _ (fillClock s ok)
    exact ⟨_, _, .cross time active avail reached rest⟩

theorem emission {s : Stream} {t e r : Nat} (h : Emits s t e r) (ok : ClockOK s) :
    ClockOK (grow s e r) ∧ (s.total = 0 → e = 0 ∧ r = 0) ∧
    (0 < s.total → raw s t < room s * day → e * day + r = raw s t) := by
  induction h with
  | @now s =>
    have same : grow s 0 s.carry = s := by
      simp [grow, Nat.max_eq_left ok.2.2.2.1]
    rw [same]
    exact ⟨ok, fun empty => ⟨rfl, ok.2.1 empty⟩, by simp [raw]⟩
  | @idle s t _ idle =>
    have same : grow s 0 0 = s := by
      have eq : grow s 0 s.carry = s := by simp [grow, Nat.max_eq_left ok.2.2.2.1]
      rwa [ok.2.1 idle] at eq
    rw [same]
    exact ⟨ok, fun _ => ⟨rfl, rfl⟩, by omega⟩
  | @capped s t _ active cap =>
    refine ⟨?_, fun _ => ⟨rfl, rfl⟩, by simp [cap]⟩
    have := fillClock s ok
    rwa [cap] at this
  | @withinTier s t _ active _ under =>
    have lt := (Nat.div_lt_iff_lt_mul (by decide : 0 < day)).mpr under
    have := headroom s ok
    refine ⟨clockGrowth ok (by omega) (by omega) (Nat.mod_lt _ (by decide)) (by omega),
      by omega, fun _ _ => ?_⟩
    rw [Nat.mul_comm, Nat.div_add_mod]
  | @cross s t e r _ active _ reached _ ih =>
    have after := (ih (fillClock s ok)).1
    dsimp only [ClockOK, grow] at after
    exact ⟨clockGrowth ok (by omega) (by omega) after.1 (by omega), by omega, by omega⟩

theorem accrual : Accrual := by
  constructor
  · intro k
    unfold daily
    rw [Nat.div_div_eq_div_mul, Nat.pow_succ]
  · intro s t ok
    obtain ⟨h, pos, cap⟩ := tiers s ok
    exact ⟨h, pos, cap, firstCrossing s t ok, existsEmission s t ok,
      fun _ _ run => emission run ok⟩

theorem creditStep {p : Position} {i : Nat} (h : p.checkpoint ≤ i) (d : Nat) :
    credit (i + d) p = credit i p + d * p.balance := by
  unfold credit
  rw [show i + d - p.checkpoint = i - p.checkpoint + d by omega, Nat.add_mul, Nat.add_assoc]

theorem sumStep {i : Nat} {ps : List Position} (h : ordered i ps) (d : Nat) :
    credits (i + d) ps = credits i ps + d * stake ps := by
  induction ps with
  | nil => simp [credits, stake]
  | cons p ps ih =>
    simp only [ordered, List.forall_mem_cons] at h
    have tail := ih h.2
    unfold credits stake at tail ⊢
    simp only [List.map_cons, List.sum_cons, creditStep h.1, tail, Nat.mul_add]
    omega

theorem proRata : ProRata := by
  intro s ps e r order total active
  have eq := sumStep order (increment s e)
  rw [total] at eq
  refine ⟨eq, ?_, Nat.mod_lt _ active, ?_⟩
  · rw [increment, Nat.mul_comm, Nat.div_add_mod]
  · intro p hp
    have step := creditStep (order p hp) (increment s e)
    refine ⟨?_, step⟩
    dsimp only [advance, settle]
    rw [step]
    simp [credit]

theorem depositLaw : Deposit := by
  intro s p gross bps later positive limit checked future
  have feeCap : 20 * fee gross bps ≤ gross := by
    have := Nat.mul_le_mul_left gross limit
    unfold fee
    omega
  refine ⟨?_, ?_, feeCap, ?_, ?_⟩
  · unfold net
    omega
  · unfold net
    omega
  · simp [topUp, settle, credit]
  · have h := creditStep checked (later - s.index)
    rw [Nat.add_sub_of_le future] at h
    rw [h]
    change credit s.index p + (later - s.index) * (p.balance + net gross bps) = _
    rw [Nat.mul_add, Nat.add_assoc]

theorem reconciliation : Reconciliation := by
  intro s m _ covered observed
  unfold Stream.circulating at observed
  have supply : (observe s m).supply = m + s.debt := by
    dsimp only [observe, Stream.circulating]
    omega
  have current : (observe s m).circulating = m := by
    unfold Stream.circulating
    rw [supply]
    change m + s.debt - s.debt = m
    omega
  refine ⟨supply, by omega, rfl, current, ?_⟩
  change { observe s m with supply := (observe s m).supply - ((observe s m).circulating - m) } =
    observe s m
  rw [current, Nat.sub_self, Nat.sub_zero]

theorem sameSum {xs ys : List Nat} (permutation : xs.Perm ys) : xs.sum = ys.sum := by
  induction permutation with
  | nil => rfl
  | cons _ _ ih => simp [ih]
  | swap => simp only [List.sum_cons]; omega
  | trans _ _ first second => exact first.trans second

theorem atLaunch {m : Nat} (hm : m ≤ start) :
    activate m = { initial with supply := m } := by
  have h : start - (start - m) = m := by omega
  simp [activate, observe, Stream.circulating, Stream.debt, initial, h]

theorem launchLaw {m : Nat} (hm : m ≤ start) :
    Accounted (activate m) [] ⟨0, 0, 0, 0, start - m⟩ := by
  rw [atLaunch hm]
  refine ⟨?_, Nat.zero_le _, rfl, rfl, Nat.le_refl _, ?_, Nat.zero_le _, ?_,
    Nat.le_refl _, Nat.zero_le _, ?_⟩
  · exact ⟨(by decide : 0 < day), fun _ => rfl, Nat.zero_le _, hm, Nat.le_refl _,
      (by decide : start ≤ max64)⟩
  · exact fun _ h => False.elim (List.not_mem_nil h)
  · simp [initial, credits]
  · exact (Nat.add_sub_of_le hm).trans (Nat.add_zero start).symm

theorem newPosition {s : Stream} {ps : List Position} {t : Totals}
    (a : Accounted s ps t) : Accounted s (⟨0, 0, 0⟩ :: ps) t := by
  refine ⟨a.clock, a.width, ?_, a.lamports, a.fees, ?_, a.index, ?_, a.paid, a.covered, a.supply⟩
  · simpa [stake] using a.principal
  · simpa [ordered] using a.checkpoints
  · simpa [credits, credit] using a.rewards

theorem reorder {s : Stream} {ps qs : List Position} {t : Totals}
    (a : Accounted s ps t) (perm : ps.Perm qs) : Accounted s qs t := by
  have eq : credits s.index ps = credits s.index qs := sameSum (perm.map _)
  refine ⟨a.clock, a.width, ?_, a.lamports, a.fees, ?_, a.index, ?_, a.paid, a.covered, a.supply⟩
  · exact (sameSum (perm.map Position.balance)).symm.trans a.principal
  · exact fun p h => a.checkpoints p (perm.mem_iff.mpr h)
  · rw [← eq]
    exact a.rewards

-- Separate the index increment from the ledger proof so the kernel need
-- only compare symbolic amounts when reducing projections of the record.
theorem tickAccounting {s : Stream} {ps : List Position} {t : Totals} {e r d z : Nat}
    (a : Accounted s ps t) (valid : ClockOK (grow s e r)) (bound : d ≤ e * scale)
    (assigned : d * s.total + z = e * scale) :
    Accounted { grow s e r with index := s.index + d } ps { t with dust := t.dust + z } := by
  refine ⟨?_, a.width, a.principal, a.lamports, a.fees, ?_, ?_, ?_, ?_, ?_, ?_⟩
  · exact valid
  · exact fun p h => Nat.le_trans (a.checkpoints p h) (Nat.le_add_right _ _)
  · change s.index + d ≤ (s.issued + e) * scale
    rw [Nat.add_mul]
    exact Nat.add_le_add a.index bound
  · have sum := sumStep a.checkpoints d
    rw [a.principal] at sum
    change s.claimed * scale + credits (s.index + d) ps + (t.dust + z) = (s.issued + e) * scale
    rw [sum, Nat.add_mul, ← a.rewards, ← Nat.add_assoc, ← Nat.add_assoc,
      Nat.add_right_comm _ (d * s.total), Nat.add_assoc _ (d * s.total), assigned]
  · exact Nat.le_trans a.paid (Nat.le_add_right _ _)
  · have debt := a.covered
    unfold Stream.debt at debt
    change s.issued + e - s.claimed ≤ s.supply + e
    omega
  · change s.supply + e + t.burns = start + (s.issued + e)
    rw [Nat.add_right_comm s.supply, a.supply, Nat.add_assoc]

theorem tick {s : Stream} {ps : List Position} {t : Totals} {seconds e r : Nat}
    (a : Accounted s ps t) (run : Emits s seconds e r) :
    Accounted (advance s e r) ps (t.accrue s e) := by
  have assigned : increment s e * s.total + e * scale % s.total = e * scale := by
    rw [increment, Nat.mul_comm, Nat.div_add_mod]
  exact tickAccounting a (emission run a.clock).1 (Nat.div_le_self _ _) assigned

theorem enter {s : Stream} {p : Position} {ps : List Position} {t : Totals} {g b : Nat}
    (a : Accounted s (p :: ps) t) (pos : 0 < g) (cap : b ≤ 500)
    (fits : s.total + net g b ≤ max64) :
    Accounted (deposit s (net g b)) (topUp s p (net g b) :: ps) (t.enter g b) := by
  have orderedAll := a.checkpoints
  simp only [ordered, List.forall_mem_cons] at orderedAll
  obtain ⟨positive, splitFee, bound, old, _⟩ :=
    depositLaw s p g b s.index pos cap orderedAll.1 (Nat.le_refl _)
  refine ⟨?_, fits, ?_, ?_, ?_, ?_, a.index, ?_, a.paid, a.covered, a.supply⟩
  · have ok := a.clock
    dsimp only [ClockOK, deposit] at *
    omega
  · have stakeEq := a.principal
    simp only [stake, List.map_cons, List.sum_cons, deposit, topUp] at stakeEq ⊢
    omega
  · have amounts := a.lamports
    change s.total + net g b + t.returned + (t.fees + fee g b) = t.gross + g
    omega
  · have fees := a.fees
    change 20 * (t.fees + fee g b) ≤ t.gross + g
    omega
  · simp only [ordered, List.forall_mem_cons]
    exact ⟨Nat.le_refl _, orderedAll.2⟩
  · have rewards := a.rewards
    simp only [credits, List.map_cons, List.sum_cons, deposit, Totals.enter, old] at rewards ⊢
    exact rewards

theorem sync {s : Stream} {ps : List Position} {t : Totals} {m : Nat}
    (a : Accounted s ps t) (hm : m ≤ s.circulating) :
    Accounted (observe s m) ps (t.sync s m) := by
  obtain ⟨supply, le, _, _, _⟩ := reconciliation s m a.paid a.covered hm
  refine ⟨?_, a.width, a.principal, a.lamports, a.fees, a.checkpoints, a.index,
    a.rewards, a.paid, ?_, ?_⟩
  · obtain ⟨h, idle, hi, hp, lo, top⟩ := a.clock
    exact ⟨h, idle, hi, Nat.le_trans le hp, lo, top⟩
  · change s.debt ≤ (observe s m).supply
    rw [supply]
    exact Nat.le_add_left _ _
  · have cap : s.circulating ≤ s.supply := Nat.sub_le _ _
    have prior := a.supply
    change s.supply - (s.circulating - m) + (t.burns + (s.circulating - m)) =
      start + s.issued
    omega

theorem headBounds {s : Stream} {p : Position} {ps : List Position} {t : Totals}
    (a : Accounted s (p :: ps) t) :
    p.balance ≤ s.total ∧ credit s.index p ≤ s.debt * scale ∧
    s.claimed + due s p ≤ s.issued := by
  have principal := a.principal
  have rewards := a.rewards
  have paid := a.paid
  simp only [stake, credits, List.map_cons, List.sum_cons] at principal rewards
  unfold Stream.debt due
  rw [Nat.sub_mul]
  unfold scale at *
  omega

theorem payment (s : Stream) (p : Position) :
    due s p * scale + (residual s p).unpaid = credit s.index p ∧
    (residual s p).unpaid < scale := by
  refine ⟨?_, Nat.mod_lt _ (by decide)⟩
  change credit s.index p / scale * scale + credit s.index p % scale = _
  rw [Nat.mul_comm, Nat.div_add_mod]

theorem exitSum (s : Stream) (p : Position) (ps : List Position) (m : Nat) :
    credits (withdraw s p m).index (residual s p :: ps) + due s p * scale =
      credits s.index (p :: ps) := by
  have zero : credit s.index (residual s p) = (residual s p).unpaid := by
    simp [credit, residual]
  change credits s.index (residual s p :: ps) + due s p * scale = _
  simp only [credits, List.map_cons, List.sum_cons, zero]
  have := (payment s p).1
  omega

theorem leave {s : Stream} {p : Position} {ps : List Position} {t : Totals} {m : Nat}
    (a : Accounted s (p :: ps) t) (hm : m ≤ s.circulating) :
    Accounted (withdraw s p m) (residual s p :: ps) (t.leave s p m) := by
  have synced := sync a hm
  obtain ⟨balance, _, paid⟩ := headBounds a
  refine ⟨?_, Nat.le_trans (Nat.sub_le _ _) a.width, ?_, ?_, a.fees, ?_, a.index, ?_,
    paid, ?_, synced.supply⟩
  · obtain ⟨hr, _, hi, hp, lo, top⟩ := synced.clock
    refine ⟨?_, ?_, hi, hp, lo, top⟩
    · change (if s.total - p.balance = 0 then 0 else s.carry) < day
      split
      · decide
      · exact hr
    · intro empty
      change (if s.total - p.balance = 0 then 0 else s.carry) = 0
      exact ite_eq_left empty
  · have prior := a.principal
    simp only [stake, List.map_cons, List.sum_cons, residual, withdraw] at prior ⊢
    omega
  · have prior := a.lamports
    change s.total - p.balance + (t.returned + p.balance) + t.fees = t.gross
    omega
  · have prior := a.checkpoints
    simp only [ordered, List.forall_mem_cons] at prior ⊢
    exact ⟨Nat.le_refl _, prior.2⟩
  · have prior := a.rewards
    have sum := exitSum s p ps m
    change (s.claimed + due s p) * scale + credits (withdraw s p m).index
      (residual s p :: ps) + t.dust = s.issued * scale
    rw [Nat.add_mul]
    omega
  · change s.issued - (s.claimed + due s p) ≤ (observe s m).supply
    have h : s.issued - s.claimed ≤ (observe s m).supply := synced.covered
    omega

theorem history {s : Stream} {ps : List Position} {t : Totals} (run : Reach s ps t) :
    Accounted s ps t := by
  induction run with
  | launch _ bound => exact launchLaw bound
  | fresh _ ih => exact newPosition ih
  | reorder _ perm ih => exact reorder ih perm
  | tick _ h ih => exact tick ih h
  | enter _ pos cap fits ih => exact enter ih pos cap fits
  | sync _ h ih => exact sync ih h
  | leave _ _ h ih => exact leave ih h

theorem allHistories : History := by
  refine ⟨?_, fun _ _ _ run => history run⟩
  intro m _ hm
  rw [atLaunch hm]
  simp [initial, Stream.circulating, Stream.debt]

theorem withdrawal : Withdrawal := by
  intro s p ps t m run positive hm
  have a := history run
  have after := history (Reach.leave run positive hm)
  obtain ⟨balance, bound, paid⟩ := headBounds a
  have upper := a.clock.2.2.1
  have postSupply : (withdraw s p m).supply = m + s.debt :=
    (reconciliation s m a.paid a.covered hm).1
  have postDebt : (withdraw s p m).debt + due s p = s.debt := by
    change s.issued - (s.claimed + due s p) + due s p = s.issued - s.claimed
    omega
  have circulating : (withdraw s p m).circulating = m + due s p := by
    unfold Stream.circulating
    omega
  have width : s.debt * scale ≤ max128 :=
    Nat.le_trans (Nat.mul_le_mul_right scale (Nat.le_trans (Nat.sub_le _ _) upper)) (by decide)
  refine ⟨Nat.sub_add_cancel balance, rfl, after.clock.2.1, ?_, bound, width,
    (payment s p).1, (payment s p).2, rfl, postDebt, circulating, ?_,
    Nat.le_trans after.clock.2.2.2.1 after.clock.2.2.2.2.2, postSupply, rfl, exitSum s p ps m⟩
  · intro active
    change (if s.total - p.balance = 0 then 0 else s.carry) = s.carry
    exact ite_eq_right (Nat.ne_of_gt active)
  · rw [← circulating]
    exact Nat.sub_le _ _

theorem target : Bounty.Target := by
  exact ⟨allocation, handover, accrual, proRata, depositLaw, reconciliation, allHistories, withdrawal⟩

end Solution
