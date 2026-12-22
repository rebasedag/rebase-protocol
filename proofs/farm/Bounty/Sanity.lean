import Bounty

namespace Bounty.Sanity

def venue : Venue := ⟨10, 20, 30, 40⟩
def sale : Receipt := ⟨false, 744, true, 2, 10, 20, 30, 50, [100, 900]⟩
def custody : Custody := ⟨20, 50, 50, 40, 1, false, false, 1⟩

def accepted : Prop :=
  bindPosition venue sale custody true = some 50 ∧
  bindPosition venue {sale with terms := [600, 400, 5000]} custody true = some 50

def rejected : Prop :=
  bindPosition venue {sale with creatorFor := 31} custody true = none ∧
  bindPosition venue {sale with status := 1} custody true = none ∧
  bindPosition venue {sale with nft := 51} custody true = none ∧
  bindPosition venue {sale with pair := 21} custody true = none ∧
  bindPosition venue {sale with token := 11} custody true = none ∧
  bindPosition venue sale {custody with owner := 41} true = none ∧
  bindPosition venue sale {custody with delegated := true} true = none ∧
  bindPosition venue sale {custody with closeAuthority := true} true = none ∧
  bindPosition venue sale custody false = none

-- A single deposit of 10,000 lamports at the maximum integration fee.
def farm := deposit (activate start) (net 10_000 500)
def staker := topUp (activate start) ⟨0, 0, 0⟩ (net 10_000 500)
def totals : Totals := ⟨10_000, 500, 0, 0, 0⟩
def emission := raw farm day / day

-- The scaled credit and remainder identity from ProRata at this checkpoint.
def accountsForDay (step : Stream → Nat → Nat) : Prop :=
  step farm emission * farm.total + emission * scale % farm.total = emission * scale

theorem satisfiable :
    accepted ∧
    Reach farm [staker] totals ∧
    ordered farm.index [staker] ∧ stake [staker] = farm.total ∧ 0 < farm.total ∧
    Emits farm day emission (raw farm day % day) ∧ emission = 5_200_000_000 ∧
    accountsForDay increment := by
  have opening := Reach.launch (m := start) (by decide) (Nat.le_refl _)
  have funded := Reach.enter (gross := 10_000) (bps := 500) (Reach.fresh opening)
    (by decide) (by decide) (by decide)
  refine ⟨?_, ?_, ?_, by decide, by decide, ?_, by decide, ?_⟩
  · unfold accepted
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
    rejected ∧ accountsForDay increment ∧ ¬ accountsForDay wrongIncrement := by
  obtain ⟨_, _, _, _, _, _, amount, exactDay⟩ := satisfiable
  refine ⟨?_, exactDay, ?_⟩
  · unfold rejected
    refine ⟨?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_, ?_⟩ <;> decide
  · unfold accountsForDay wrongIncrement
    rw [amount]
    decide

end Bounty.Sanity
