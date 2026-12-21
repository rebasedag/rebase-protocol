import Bounty

namespace Solution
open Bounty

-- Splitting off the low quotient digit retains the reciprocal remainder.
theorem spot_exact (rev : Bool) (s : Nat) (hs : 0 < s) :
    spot rev s = numerator rev s / denominator rev s := by
  cases rev with
  | false =>
    change s * 1000 * (s * 1000) / W = s * s * 1_000_000 / W
    rw [show 1_000_000 = 1000 * 1000 by decide]
    ac_rfl
  | true =>
    let top := 1_000_000 * 2^96
    have h : W * 1_000_000 = s * (top / s * 2^32) + top % s * 2^32 := by
      calc
        _ = top * 2^32 := by decide
        _ = _ := by rw [← Nat.mul_assoc, ← Nat.add_mul, Nat.div_add_mod]
    change _ = W * 1_000_000 / (s*s)
    rw [h, ← Nat.div_div_eq_div_mul, Nat.mul_add_div hs]
    rfl

theorem spot_law : SpotLaw := by
  intro rev s
  refine ⟨spot_exact rev s, ?_⟩
  simp only [readable, decide_eq_true_eq, observable]
  by_cases ok : low ≤ s
  · have pos : 0 < s := Nat.lt_of_lt_of_le (by decide : 0 < low) ok
    have hd : 0 < denominator rev s := by
      unfold denominator
      split
      · exact Nat.mul_pos pos pos
      · decide
    rw [spot_exact rev s pos, Nat.le_div_iff_mul_le hd, Nat.one_mul, Nat.div_lt_iff_lt_mul hd]
  · simp only [ok, false_and]

theorem amount_exact (t : Tick) : t.amount = t.exposure * t.economic / t.divisor := by
  have pos : 0 < t.divisor := by unfold Tick.divisor; split <;> decide
  unfold Tick.amount
  rw [← Nat.mul_add_div pos, ← Nat.mul_assoc, ← Nat.add_mul, Nat.div_add_mod]

theorem conflict_iff (t : Tick) : t.conflict = true ↔ t.threeLow := by
  simp only [Tick.conflict, decide_eq_true_eq, Tick.threeLow]
  omega

theorem branch (c : Prop) [Decidable c] (x y z : Tick.Decision) :
    (if c then x else y) = z ↔ (c ∧ x = z) ∨ (¬c ∧ y = z) := by
  split <;> simp_all

theorem stale_iff (t : Tick) (s : State) :
    t.decision s = .stale ↔ 0 < t.amount ∧ t.burning = false ∧ t.threeLow := by
  simp [Tick.decision, branch, conflict_iff, Nat.pos_iff_ne_zero]

theorem adjust_iff (t : Tick) (s : State) : t.decision s = .adjust ↔ t.criteria s := by
  have floor : (¬(t.working < t.amount ∨ t.working - t.amount < ceilDiv t.economic 1000)) ↔
      t.amount * 1000 + t.economic ≤ t.working * 1000 := by unfold ceilDiv; omega
  have post : (¬t.redeposited < ceilDiv t.economic 1000) ↔
      t.economic ≤ t.redeposited * 1000 := by unfold ceilDiv; omega
  have funded : (¬(t.root ≠ t.tokenOnly ∧ t.freeY s = 0)) ↔
      t.root = t.tokenOnly ∨ 0 < t.freeY s := by omega
  have obs := (spot_law t.reverse t.projected).2
  have raw := conflict_iff t
  cases side : t.burning <;>
    simp only [Tick.decision, Tick.criteria, side, branch, reduceCtorEq, and_false,
      false_or, Bool.false_eq_true, Bool.true_eq_false, false_and, true_and, ite_false,
      ite_true, Bool.not_eq_false, obs, raw, floor, post, funded]
  all_goals grind

theorem decision_law : DecisionLaw := by
  intro t s
  exact ⟨amount_exact t, conflict_iff t, stale_iff t s, adjust_iff t s⟩

theorem mint_split (n c : Nat) (carry : c < 10) :
    n / 10 + (n % 10 + c) / 10 = (n + c) / 10 ∧
    (n % 10 + c) % 10 = (n + c) % 10 ∧ n / 10 + (n % 10 + c) / 10 ≤ n := by
  omega

theorem tick_clocks (t : Tick) (s : State) :
    (t.commit s).lastTick = t.now ∧ (t.commit s).peak = t.peak := by
  by_cases moved : t.decision s = .adjust
  · cases side : t.burning <;> simp [Tick.commit, moved, side]
  · simp [Tick.commit, moved]

theorem tick_law : TickLaw := by
  intro t s valid carry
  have clocks := tick_clocks t s
  refine ⟨clocks.1, clocks.2, ?_, ?_, ?_, ?_⟩
  · rw [clocks.2]
    exact valid.2.2.1
  · intro later
    rw [clocks.1]
    omega
  · intro skipTick
    have h := mt (adjust_iff t s).mp skipTick
    simp only [Tick.commit, ite_eq_right h]
  · intro pass
    have h := (adjust_iff t s).mpr pass
    cases side : t.burning
    · obtain ⟨splitX, remX, small⟩ := mint_split t.amount s.carry carry
      simp only [Tick.commit, ite_eq_left h, side, Bool.false_eq_true, ite_false, true_and, Tick.sale]
      exact ⟨congrArg (s.book.pending + ·) splitX,
        congrArg (s.asset + ·) splitX, remX, small⟩
    · have small := valid.2.2.2 h side
      simp only [Tick.commit, ite_eq_left h, side, ite_true, true_and, and_true]
      exact Nat.sub_add_cancel small

theorem scheduled_sum (cap k : Nat) :
    scheduled cap k = k * (cap / 24) + min k (cap % 24) := by
  induction k with
  | zero => simp [scheduled]
  | succ k ih =>
    rw [scheduled, ih, Nat.succ_mul, slice]
    split <;> omega

theorem schedule_law : ScheduleLaw := by
  intro cap k
  refine ⟨scheduled_sum cap k, ?_, ?_⟩
  · rw [scheduled_sum]
    omega
  · intro le
    have h := Nat.mul_le_mul_right (cap / 24) le
    rw [scheduled_sum]
    omega

-- No monotonicity assumption. The upper neighbour fails even when later
-- amounts might pass again because the two sides round differently.
theorem bracket (ok : Nat → Bool) (fuel lo hi : Nat)
    (ordered : lo < hi) (width : hi - lo ≤ 2^fuel)
    (left : lo = 0 ∨ ok lo = true) (right : ok hi = false) :
    let a := bisect ok fuel lo hi
    lo ≤ a ∧ a < hi ∧ (a = 0 ∨ ok a = true) ∧ ok (a+1) = false := by
  induction fuel generalizing lo hi with
  | zero =>
    rw [Nat.pow_zero] at width
    have eq : lo + 1 = hi := by omega
    exact ⟨Nat.le_refl _, ordered, left, by simpa only [bisect, eq] using right⟩
  | succ f ih =>
    rw [Nat.pow_succ] at width
    simp only [bisect]
    split
    · have eq : lo + 1 = hi := by omega
      exact ⟨Nat.le_refl _, ordered, left, by rw [eq]; exact right⟩
    · split
      · next yes =>
        obtain ⟨a,b,c,d⟩ := ih (lo+(hi-lo)/2) hi (by omega) (by omega) (.inr yes) right
        exact ⟨by omega,b,c,d⟩
      · next no =>
        obtain ⟨a,b,c,d⟩ := ih lo (lo+(hi-lo)/2) (by omega) (by omega) left (by simpa using no)
        exact ⟨a,by omega,c,d⟩

theorem selection (ok : Nat → Bool) (hi : Nat) (word : hi < Q) :
    let a := choose ok hi
    a ≤ hi ∧ (a = 0 ∨ ok a = true) ∧ (a < hi → ok (a+1) = false) := by
  simp only [choose]
  split
  · next pass => exact ⟨Nat.le_refl _, .inr pass, by omega⟩
  · next fail =>
    by_cases zero : hi = 0
    · subst hi
      have z : bisect ok 64 0 0 = 0 := by rw [bisect, ite_eq_left (by decide)]
      rw [z]
      exact ⟨Nat.le_refl _, .inl rfl, by omega⟩
    · obtain ⟨_,lt,valid,adj⟩ := bracket ok 64 0 hi (by omega)
        (by unfold Q at word; omega) (.inl rfl) (by simpa using fail)
      exact ⟨Nat.le_of_lt lt, valid, fun _ => adj⟩

theorem min_iff (n d out : Nat) (pos : 0 < d) :
    n / d + (if n % d = 0 then 0 else 1) ≤ out ↔ n ≤ out * d := by
  have parts := Nat.div_add_mod n d
  rw [Nat.mul_comm] at parts
  constructor
  · intro le
    have prod := Nat.mul_le_mul_right d le
    rw [Nat.add_mul] at prod
    have rem := Nat.mod_lt n pos
    split at prod <;> simp only [Nat.zero_mul, Nat.one_mul] at prod <;> omega
  · intro le
    have bound : n / d ≤ out := (Nat.div_le_iff_le_mul pos).mpr (by omega)
    split
    · omega
    · by_cases eq : n / d = out
      · rw [eq] at parts
        omega
      · omega

theorem minimum_law : MinimumLaw := by
  intro p a out price
  have den : 0 < p.scale := by
    unfold Trade.scale feeScale
    split <;> omega
  dsimp only [Trade.minimum]
  rw [min_iff _ _ _ den, Nat.mul_comm p.ratioNum a]
  cases side : p.sale <;>
    simp only [Trade.priceBound, Trade.ratioNum, Trade.scale, feeScale, side,
      Bool.false_eq_true, ite_true, ite_false, Nat.mul_assoc]

-- Fractional filtered values distinguish one ceiling from rounding either factor early.
private def feeExample (sale : Bool) (fee : Nat) : Trade :=
  { sale, reverse := false, onlyB := true, feeNumerator := fee, liq := 1_000_000 * Q,
    root := Q, price := 1_000_300, peak := if sale then 1_000_300 else 1_300_000,
    now := 900, got := 0 }

example : (feeExample true 20_000_000).minimum 1000 = 971 ∧
    (feeExample false 20_000_000).minimum 1000 = 970 ∧
    (feeExample true 500_000_000).minimum 1000 = 496 ∧
    (feeExample false 500_000_000).minimum 1001 = 496 := by decide

-- B input pays before the curve. The other direction pays on output.
example : (feeExample false 20_000_000).quote 1012 = 990 ∧
    (feeExample true 20_000_000).quote 1012 = 989 ∧
    ({ feeExample false 20_000_000 with onlyB := false } : Trade).quote 1012 = 989 ∧
    ({ feeExample true 20_000_000 with price := 1_000_000 } : Trade).minimum 10_000 = 9702 := by
  decide

-- The book limits each side to 1000. At 2% plus 3,999,923 parts per billion,
-- accept the exact measured minimum and reject one unit less or over the cap.
private def measured (sale : Bool) (got : Nat) : Bool :=
  let p := { feeExample sale 23_999_923 with got }
  p.success
    { book := ⟨1000, 24_000, 0, 0, 0, 0, 0, 0⟩, physical := 1_000_000,
      asset := 1000, sol := 24_000, lastTick := 900, peak := p.peak, carry := 0,
      dustX := 0, dustY := 0 }

example : measured true 967 = true ∧ measured true 966 = false ∧
    measured false 966 = true ∧ measured false 965 = false ∧
    measured true 10_000 = false ∧ measured false 10_000 = false := by decide

theorem output_bounds (p : Trade) (a out : Nat) (price : 0 < p.price)
    (pos : 0 < p.minimum a) (pass : p.minimum a ≤ out) (cap : out ≤ p.cap) :
    p.bounds a out := by
  exact ⟨Nat.lt_of_lt_of_le pos pass, (Nat.le_div_iff_mul_le (by decide : 0 < 100)).mp cap,
    (minimum_law p a out price).mp pass⟩

theorem search_law : SearchLaw := by
  intro p b word
  obtain ⟨le, valid, adj⟩ := selection p.passes (p.limit b) word
  have depth : p.limit b ≤ p.depth := by
    simp only [Trade.limit]
    split <;> omega
  refine ⟨le, Nat.le_trans le depth, ?_, adj, ?_⟩
  · intro full
    simp only [Trade.size, choose, ite_eq_left full]
  · intro pos
    have pass : p.passes (p.size b) = true := valid.resolve_left (Nat.ne_of_gt pos)
    refine ⟨pass, ?_⟩
    unfold Trade.passes at pass
    obtain ⟨_,_,_,l,h,_,_,cap,price,_,m,_,out⟩ := of_decide_eq_true pass
    exact ⟨l, h, output_bounds p _ _ price m out cap⟩

theorem window_end (b : Book) (turn : Nat) : turn < (window b turn).origin + 24 := by
  unfold window
  split <;> dsimp only <;> omega

theorem cooldown (p : Trade) (s : State) (done : p.success s = true) (now : 0 < p.now)
    (q : Trade) (same : q.sale = p.sale) (early : q.now < p.now + 900) :
    q.success (p.commit s) = false := by
  have clock : q.clock (p.commit s).book = p.now := by
    cases side : p.sale <;> simp [Trade.clock, same, Trade.commit, done, side]
  apply Bool.eq_false_iff.mpr
  intro h
  unfold Trade.success at h
  have elapsed := (of_decide_eq_true h).2.2.2.1
  rw [clock] at elapsed
  omega

theorem trade_law : TradeLaw := by
  intro p s word
  obtain ⟨le, _, _, _, quote⟩ := search_law p s.book word
  constructor
  · intro zero
    have fail : p.success s = false := by
      simp [Trade.success, zero]
    simp only [Trade.commit, fail, Bool.false_eq_true, ite_false]
  · intro done
    have h := done
    unfold Trade.success at h
    obtain ⟨gate, _, now, _, pos, minGot, cap⟩ := of_decide_eq_true h
    have pass := (quote pos).1
    unfold Trade.passes at pass
    obtain ⟨_,_,_,_,_,_,_,_,price,_,minPos,_,_⟩ := of_decide_eq_true pass
    refine ⟨pos, output_bounds p _ _ price minPos minGot cap, cooldown p s done now, ?_⟩
    cases side : p.sale
    · simp only [Trade.gate, side, Bool.false_eq_true, ite_false, decide_eq_true_eq] at gate
      obtain ⟨region, _, fresh, origin, valid, burn⟩ := gate
      have limits := le
      simp only [Trade.limit, side, Bool.false_eq_true, ite_false] at limits
      have amount : p.size s.book ≤ s.book.accounted := by omega
      have portion : p.size s.book ≤
          slice (window s.book p.turn).cap (p.turn - (window s.book p.turn).origin) := by omega
      have within : (window s.book p.turn).used + p.size s.book ≤ (window s.book p.turn).cap :=
        by omega
      simp only [Trade.commit, done, side, ite_true, Bool.false_eq_true, ite_false, true_and,
        and_true]
      exact ⟨region, origin, window_end _ _, portion, Nat.sub_add_cancel amount,
        within, fresh, Nat.sub_add_cancel burn⟩
    · simp only [Trade.gate, side, ite_true, decide_eq_true_eq] at gate
      have limits := le
      simp only [Trade.limit, side, ite_true] at limits
      have amount : p.size s.book ≤ s.book.pending := Nat.le_trans limits (Nat.min_le_left _ _)
      simp only [Trade.commit, done, side, ite_true, and_true]
      exact ⟨gate.1, Nat.sub_add_cancel amount⟩

theorem tick_accounts (t : Tick) (s : State) (valid : t.valid s) (backed : covered s) :
    accounts s (t.commit s) (tickFlow t s) := by
  unfold covered at backed
  by_cases moved : t.decision s = .adjust
  · cases side : t.burning
    · simp only [accounts, covered, Tick.commit, tickFlow, empty, ite_eq_left moved, side,
        Bool.false_eq_true, ite_false, Tick.sale, true_and, and_true]
      omega
    · have burn := valid.2.2.2 moved side
      simp only [accounts, covered, Tick.commit, tickFlow, empty, ite_eq_left moved, side, ite_true,
        and_true]
      omega
  · simp only [accounts, covered, Tick.commit, tickFlow, empty, ite_eq_right moved, true_and, and_true]
    omega

theorem trade_accounts (p : Trade) (s : State) (word : p.limit s.book < Q) (backed : covered s) :
    accounts s (p.commit s) (tradeFlow p s) := by
  unfold covered at backed
  cases done : p.success s
  · simp only [accounts, covered, Trade.commit, tradeFlow, empty, done, Bool.false_eq_true, ite_false,
      true_and, and_true]
    omega
  · have le := (search_law p s.book word).1
    cases side : p.sale
    · have gate := done
      unfold Trade.success at gate
      have check := (of_decide_eq_true gate).1
      simp only [Trade.gate, side, Bool.false_eq_true, ite_false, decide_eq_true_eq] at check
      have burn : p.got ≤ s.physical := check.2.2.2.2.2
      simp only [Trade.limit, side, Bool.false_eq_true, ite_false] at le
      have debit : p.size s.book ≤ s.book.accounted := by omega
      simp only [accounts, covered, Trade.commit, tradeFlow, empty, done, side, ite_true,
        Bool.false_eq_true, ite_false, true_and]
      omega
    · simp only [Trade.limit, side, ite_true] at le
      have debit : p.size s.book ≤ s.book.pending := Nat.le_trans le (Nat.min_le_left _ _)
      simp only [accounts, covered, Trade.commit, tradeFlow, empty, done, side, ite_true, true_and]
      omega

theorem compose (s m n : State) (u v : Flow) (left : accounts s m u) (right : accounts m n v) :
    accounts s n (combine u v) := by
  refine ⟨right.1, ?_⟩
  obtain ⟨_, _, _, _, _, _⟩ := left
  obtain ⟨_, _, _, _, _, _⟩ := right
  simp only [combine]
  omega

theorem history_law : HistoryLaw := by
  intro s n f trace start
  induction trace with
  | init =>
    simp [accounts, empty, start]
  | tick t _ valid ih =>
    exact compose _ _ _ _ _ ih (tick_accounts t _ valid ih.1)
  | trade p _ word ih =>
    exact compose _ _ _ _ _ ih (trade_accounts p _ word ih.1)

theorem target : Bounty.Target := by
  exact ⟨spot_law, decision_law, tick_law, schedule_law, minimum_law, search_law,
    trade_law, history_law⟩

end Solution
