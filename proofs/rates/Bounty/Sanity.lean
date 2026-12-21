import Bounty

namespace Bounty.Sanity

-- Both band endpoints followed by a 1% gain, in feed order.
def history : List Sample :=
  [⟨220, 101, 101, 100⟩, ⟨160, 100, 100, 100⟩, ⟨100, 95, 100, 100⟩]

def lower : Segment := ⟨95, 100, 100, 60⟩

-- The band amount clause of rateLaw with the accumulator supplied separately.
def bandExact (r : Segment) (supply : Nat) (a : Acc) : Prop :=
  gross supply a = r.seconds * supply / (1000 * (6 * 3600))

theorem satisfiable :
    ∃ (r : Segment) (supply : Nat) (feed : List Sample),
      0 < r.high ∧ 0 < r.reference ∧ r.high * 90 < r.price * 100 ∧
      r.reference * 95 ≤ r.price * 100 ∧ r.price ≤ r.reference ∧
      supply ≤ maxWord ∧ validFeed 280 feed ∧
      rateLaw r supply ∧ bandExact r supply (integrate [r]) ∧
      tickLaw 100 280 supply feed ∧
      gross supply (integrate (clip (startTime 100 280) 280 feed)) = 2000 := by
  refine ⟨lower, 180_000_000, history, by decide, by decide, by decide,
    by decide, by decide, by decide, ?_, ?_, ?_, ?_, by decide⟩
  · simp only [history, validFeed]
    decide
  · refine ⟨?_, ?_, ?_, ?_⟩
    · intro h
      exact False.elim ((by decide : ¬ lower.price * 100 ≤ lower.high * 90) h)
    · intro _ h
      exact False.elim ((by decide : ¬ lower.reference < lower.price) h)
    · intro _ _ _
      decide
    · intro _ h
      exact False.elim ((by decide : ¬ lower.price * 100 < lower.reference * 95) h)
  · unfold bandExact
    decide
  · unfold tickLaw isFloor
    decide

-- Change only the band's rate denominator from 200 to 100.
def wrongBand (r : Segment) : Acc := ⟨r.side, (scale / 100) * r.seconds⟩

theorem discriminates :
    ¬ (∀ (r : Segment) (supply : Nat), 0 < r.high → 0 < r.reference →
      r.high * 90 < r.price * 100 → r.reference * 95 ≤ r.price * 100 →
      r.price ≤ r.reference → bandExact r supply (wrongBand r)) := by
  intro claim
  have h := claim lower 180_000_000 (by decide) (by decide) (by decide) (by decide) (by decide)
  have mismatch : ¬ bandExact lower 180_000_000 (wrongBand lower) := by
    unfold bandExact
    decide
  exact mismatch h

end Bounty.Sanity
