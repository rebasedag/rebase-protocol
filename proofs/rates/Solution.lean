import Bounty

namespace Solution

open Bounty

theorem ratio_floor (delta base : Nat) (positive : 0 < base) :
    isFloor (ratio delta base) (delta * scale) base := by
  exact ⟨Nat.div_mul_le_self _ _, (Nat.div_lt_iff_lt_mul positive).mp (Nat.lt_succ_self _)⟩

-- The quotient and remainder split performs just one floor on the total.
theorem settlement_floor (supply exposure d : Nat) (positive : 0 < d) :
    units supply exposure d = exposure * supply / d ∧
    isFloor (units supply exposure d) (exposure * supply) d := by
  have eq : units supply exposure d = exposure * supply / d := by
    unfold units
    rw [← Nat.mul_add_div positive, ← Nat.mul_assoc, ← Nat.add_mul, Nat.div_add_mod]
  rw [eq]
  exact ⟨rfl, Nat.div_mul_le_self _ _, (Nat.div_lt_iff_lt_mul positive).mp (Nat.lt_succ_self _)⟩

theorem divisor_pos (s : Side) : 0 < divisor s := by
  cases s <;> decide

theorem single_amount (r : Segment) (supply : Nat) :
    gross supply (integrate [r]) = r.rate * r.seconds * supply / divisor r.side := by
  by_cases h : r.side = .pause <;>
    simpa [gross, integrate, step, h] using
      (settlement_floor supply (r.rate * r.seconds) _ (divisor_pos r.side)).1

-- The two integer divisions can only reduce the ideal proportional amount.
theorem proportional_amount (r : Segment) (supply delta base period : Nat)
    (positive : 0 < base) (rate : r.rate = ratio delta base)
    (timeBasis : divisor r.side = 10 * period * scale) :
    proportional r supply delta base period := by
  have first := ratio_floor delta base positive
  have second := (settlement_floor supply (r.rate * r.seconds) _ (divisor_pos r.side)).2.1
  rw [(settlement_floor supply (r.rate * r.seconds) _ (divisor_pos r.side)).1,
    ← single_amount r supply, timeBasis] at second
  refine ⟨timeBasis, rate.symm ▸ first, ?_, ?_⟩
  · rw [single_amount, timeBasis, rate]
    rfl
  · apply Nat.le_of_mul_le_mul_right _ (show 0 < scale by decide)
    calc
      _ = gross supply (integrate [r]) * (10 * period * scale) * base := by ac_rfl
      _ ≤ r.rate * r.seconds * supply * base := Nat.mul_le_mul_right _ second
      _ = ratio delta base * base * r.seconds * supply := by rw [rate]; ac_rfl
      _ ≤ delta * scale * r.seconds * supply :=
        Nat.mul_le_mul_right _ (Nat.mul_le_mul_right _ first.1)
      _ = _ := by ac_rfl

theorem rates (r : Segment) (supply : Nat) (high : 0 < r.high) (ref : 0 < r.reference) :
    rateLaw r supply := by
  refine ⟨?_, ?_, ?_, ?_⟩
  · intro deep
    have side : r.side = .contract := by simp [Segment.side, deep]
    refine ⟨side, proportional_amount r supply _ _ _ high ?_ ?_⟩
    · simp [Segment.rate, side]
    · rw [side]; rfl
  · intro shallow gain
    have near : r.reference * 95 ≤ r.price * 100 := by omega
    have side : r.side = .expand := by simp [Segment.side, Nat.not_le.mpr shallow, near]
    refine ⟨side, proportional_amount r supply _ _ _ ref ?_ ?_⟩
    · simp [Segment.rate, side, gain]
    · rw [side]; rfl
  · intro shallow near under
    have side : r.side = .expand := by simp [Segment.side, Nat.not_le.mpr shallow, near]
    have rate : r.rate = scale / 200 := by simp [Segment.rate, side, Nat.not_lt.mpr under]
    refine ⟨side, by rw [rate]; decide, ?_⟩
    rw [single_amount, side, rate, Nat.mul_assoc]
    exact Nat.mul_div_mul_left (r.seconds * supply) (1000 * (6 * 3600))
      (by decide : 0 < scale / 200)
  · intro shallow below
    have side : r.side = .pause := by
      simp [Segment.side, Nat.not_le.mpr shallow, Nat.not_le.mpr below]
    have rate : r.rate = 0 := by simp [Segment.rate, side]
    exact ⟨side, rate, by simp [single_amount, rate]⟩

-- Project the accumulator onto any requested side. A mismatch cuts off
-- the sum even if an older segment on the requested side exists.
theorem run_sum (rows : List Segment) (s : Side) :
    (if (integrate rows).side = s then (integrate rows).exposure else 0) =
      ((rows.takeWhile (fun r => decide (r.side = s))).map
        (fun r => r.rate * r.seconds)).sum := by
  induction rows with
  | nil => cases s <;> rfl
  | cons r rest ih =>
    by_cases same : r.side = s
    · subst s
      simp [integrate, step, ← ih, Nat.add_comm]
      simp [eq_comm]
    · simp [integrate, step, same]

theorem pause_zero (rows : List Segment) (paused : (integrate rows).side = .pause) :
    (integrate rows).exposure = 0 := by
  induction rows with
  | nil => rfl
  | cons r rest ih =>
    change r.side = .pause at paused
    by_cases prior : (integrate rest).side = .pause
    · simp [integrate, step, Segment.rate, paused, prior, ih prior]
    · simp [integrate, step, Segment.rate, paused, Ne.symm prior]

theorem runs (rows : List Segment) : runLaw rows := by
  refine ⟨?_, ?_, pause_zero rows⟩
  · cases rows <;> rfl
  · simpa using run_sum rows (integrate rows).side

-- The clipped intervals exactly tile the available part of the window.
theorem clip_properties (start stop : Nat) (feed : List Sample) (valid : validFeed stop feed) :
    oldest stop feed ≤ stop ∧
    elapsed (clip start stop feed) = stop - max start (oldest stop feed) ∧
    (∀ r ∈ clip start stop feed, 0 < r.high ∧ r.price ≤ maxWord) := by
  induction feed generalizing stop with
  | nil => simp [oldest, clip, elapsed]; omega
  | cons q rest ih =>
    obtain ⟨ordered, fits, positive, _, prior⟩ := valid
    obtain ⟨time, duration, bounded⟩ := ih q.time prior
    simp only [oldest, clip]
    refine ⟨Nat.le_trans time ordered, ?_⟩
    split
    · exact ⟨by omega, bounded⟩
    · refine ⟨?_, ?_⟩
      · simp only [elapsed, duration]
        omega
      · intro r hr
        rcases List.mem_cons.mp hr with eq | older
        · subst r
          exact ⟨positive, fits⟩
        · exact bounded r older

theorem rate_bound (r : Segment) (positive : 0 < r.high) (fits : r.price ≤ maxWord) :
    r.rate ≤ rateLimit r.side := by
  unfold Segment.rate rateLimit
  cases r.side with
  | pause => exact Nat.zero_le _
  | contract =>
    change ratio (r.high - r.price) r.high ≤ scale
    apply Nat.le_of_mul_le_mul_right _ positive
    exact Nat.le_trans (ratio_floor _ _ positive).1 (by
      rw [Nat.mul_comm scale]
      exact Nat.mul_le_mul_right scale (Nat.sub_le _ _))
  | expand =>
    change (if r.price > r.reference then ratio (r.price - r.reference) r.reference
      else scale / 200) ≤ maxWord * scale
    split
    · exact Nat.le_trans (Nat.div_le_self _ _)
        (Nat.mul_le_mul_right scale (Nat.le_trans (Nat.sub_le _ _) fits))
    · decide

theorem exposure_bound (rows : List Segment)
    (valid : ∀ r ∈ rows, 0 < r.high ∧ r.price ≤ maxWord) :
    (integrate rows).exposure ≤ rateLimit (integrate rows).side * elapsed rows := by
  induction rows with
  | nil => simp [integrate, elapsed]
  | cons r rest ih =>
    have hr := valid r (by simp)
    have tail := ih (fun x hx => valid x (List.mem_cons_of_mem _ hx))
    simp only [integrate, step, elapsed, Nat.mul_add]
    apply Nat.add_le_add _ (Nat.mul_le_mul_right _ (rate_bound r hr.1 hr.2))
    split
    · next same => rw [same]; exact tail
    · exact Nat.zero_le _

theorem burn_bound (a : Acc) (supply : Nat) (bound : a.exposure ≤ rateLimit a.side * 300)
    (burning : a.side = .contract) : 720 * gross supply a ≤ supply := by
  rw [burning] at bound
  have cap : a.exposure ≤ scale * 300 := bound
  have limit := Nat.le_trans (settlement_floor supply a.exposure burnDivisor
    (by decide)).2.1 (Nat.mul_le_mul_right supply cap)
  unfold gross
  rw [burning]
  change 720 * units supply a.exposure burnDivisor ≤ supply
  unfold burnDivisor scale at limit ⊢
  omega

-- Bound the actual split computation. The unsplit product is a specification
-- in natural numbers and need not fit a machine word.
theorem settlement_width (supply : Nat) (a : Acc) (bound : a.exposure ≤ rateLimit a.side * 300)
    (fits : supply ≤ maxWord) :
    a.exposure < 2 ^ 113 ∧ a.exposure % divisor a.side * supply < 2 ^ 128 ∧
    gross supply a < 2 ^ 128 := by
  let d := divisor a.side
  have limits : mintDivisor ≤ d ∧ d ≤ burnDivisor := by
    unfold d divisor
    split <;> decide
  have limit : rateLimit a.side ≤ maxWord * scale := by
    unfold rateLimit
    split <;> decide
  have cap : a.exposure ≤ maxWord * scale * 300 :=
    Nat.le_trans bound (Nat.mul_le_mul_right _ limit)
  have pos : 0 < d := divisor_pos a.side
  have low : a.exposure % d * supply ≤ burnDivisor * maxWord :=
    Nat.mul_le_mul (Nat.le_trans (Nat.le_of_lt (Nat.mod_lt _ pos)) limits.2) fits
  have high : a.exposure / d * supply ≤ maxWord * scale * 300 / mintDivisor * maxWord :=
    Nat.mul_le_mul (by
      apply Nat.le_of_lt_succ
      rw [Nat.div_lt_iff_lt_mul pos]
      exact Nat.lt_of_le_of_lt cap (Nat.lt_of_lt_of_le
        (by decide : maxWord * scale * 300 <
          (maxWord * scale * 300 / mintDivisor + 1) * mintDivisor)
        (Nat.mul_le_mul_left _ limits.1))) fits
  refine ⟨Nat.lt_of_le_of_lt cap (by decide), Nat.lt_of_le_of_lt low (by decide), ?_⟩
  exact Nat.lt_of_le_of_lt (Nat.add_le_add high (Nat.le_trans (Nat.div_le_self _ _) low))
    (by decide)

theorem ticks (last now supply : Nat) (feed : List Sample)
    (fits : supply ≤ maxWord) (valid : validFeed now feed) : tickLaw last now supply feed := by
  let start := startTime last now
  let rows := clip start now feed
  let a := integrate rows
  obtain ⟨_, duration, bounded⟩ := clip_properties start now feed valid
  have window : now - start = min 300 (now - last) := by
    unfold start startTime
    omega
  have total : elapsed rows = min (now - start) (now - oldest now feed) := by
    unfold rows
    omega
  have clipped : elapsed rows ≤ 300 := by omega
  have bound := exposure_bound rows bounded
  have cap : a.exposure ≤ rateLimit a.side * 300 :=
    Nat.le_trans bound (Nat.mul_le_mul_left _ clipped)
  have width := settlement_width supply a cap fits
  have rounded := settlement_floor supply a.exposure _ (divisor_pos a.side)
  refine ⟨window, total, clipped, bound, width.1, width.2.1, width.2.2,
    rounded.1, rounded.2, burn_bound a supply cap, ?_⟩
  intro paused
  have empty : a.exposure = 0 := pause_zero rows paused
  change gross supply a = 0
  simp [gross, units, empty]

theorem target : Bounty.Target := by
  exact ⟨rates, runs, ticks⟩

end Solution
