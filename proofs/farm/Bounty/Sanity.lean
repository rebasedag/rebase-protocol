import Bounty

namespace Bounty.Sanity

-- An oversubscribed sale with valid SOL terms. Token rows use raw units.
def exampleSale (buyers lp : Nat) : Sale :=
  ⟨buyers, lp, 0, 0, 9500, 120_000_000_000, 80_000_000_000,
    101_000_000_000, 101_000_000_000⟩

def interior := exampleSale 42_123_456_789 57_876_543_211

def acceptedSplits : Prop :=
  (exampleSale 1 99_999_999_999).matchesTerms ∧
  (exampleSale 99_999_999_999 1).matchesTerms ∧
  (exampleSale 10_000_000_000 90_000_000_000).matchesTerms ∧
  interior.matchesTerms

def rejectedSplits : Prop :=
  -- This sum would wrap to the genesis amount under modular addition.
  checkedAdd64 max64 (start + 1) = none ∧
  ¬ (exampleSale max64 (start + 1)).matchesTerms ∧
  ¬ (exampleSale 0 100_000_000_000).matchesTerms ∧
  ¬ (exampleSale 100_000_000_000 0).matchesTerms ∧
  ¬ (exampleSale 42_123_456_789 57_876_543_210).matchesTerms ∧
  ¬ (exampleSale 42_123_456_789 57_876_543_212).matchesTerms ∧
  ¬ Sale.matchesTerms { interior with team := 1 } ∧
  ¬ Sale.matchesTerms { interior with protocol := 1 } ∧
  ¬ Sale.matchesTerms { interior with poolBps := 9499 }

-- A single deposit of 10,000 lamports at the maximum integration fee.
def farm := deposit (activate start) (net 10_000 500)
def staker := topUp (activate start) ⟨0, 0, 0⟩ (net 10_000 500)
def totals : Totals := ⟨10_000, 500, 0, 0, 0⟩
def emission := raw farm day / day

-- The scaled credit and remainder identity from ProRata at this checkpoint.
def accountsForDay (step : Stream → Nat → Nat) : Prop :=
  step farm emission * farm.total + emission * scale % farm.total = emission * scale

theorem satisfiable :
    acceptedSplits ∧
    Reach farm [staker] totals ∧
    ordered farm.index [staker] ∧ stake [staker] = farm.total ∧ 0 < farm.total ∧
    Emits farm day emission (raw farm day % day) ∧ emission = 5_200_000_000 ∧
    accountsForDay increment := by
  have opening := Reach.launch (m := start) (by decide) (Nat.le_refl _)
  have funded := Reach.enter (gross := 10_000) (bps := 500) (Reach.fresh opening)
    (by decide) (by decide) (by decide)
  refine ⟨?_, ?_, ?_, by decide, by decide, ?_, by decide, ?_⟩
  · unfold acceptedSplits Sale.matchesTerms validAllocations
    decide
  · have eq : Totals.enter ⟨0, 0, 0, 0, start - start⟩ 10_000 500 = totals := by
      simp [Totals.enter, totals, fee]
    rw [eq] at funded
    exact funded
  · simp [ordered, staker, topUp, settle, farm, deposit]
  · exact Emits.withinTier (by decide) (by decide) (by decide) (by decide)
  · unfold accountsForDay increment
    rw [Nat.mul_comm, Nat.div_add_mod]

-- Change only the index numerator, dropping one decimal place.
def wrongIncrement (s : Stream) (e : Nat) := e * 10 ^ 17 / s.total

theorem discriminates :
    rejectedSplits ∧ accountsForDay increment ∧ ¬ accountsForDay wrongIncrement := by
  obtain ⟨_, _, _, _, _, _, amount, exactDay⟩ := satisfiable
  refine ⟨?_, exactDay, ?_⟩
  · unfold rejectedSplits Sale.matchesTerms validAllocations
    refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> decide
  · unfold accountsForDay wrongIncrement
    rw [amount]
    decide

end Bounty.Sanity
