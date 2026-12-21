import Bounty

namespace Bounty.Sanity

def before : State :=
  { book := ⟨0, 0, 0, 0, 0, 0, 0, 0⟩
    physical := 100_000_000_000
    asset := 0
    sol := 0
    lastTick := 900
    peak := 1_200_000
    carry := 7
    dustX := 1
    dustY := 0 }

-- At root Q spot is 1,000,000. The newest raw sample is exactly 90% of high.
def sample : Tick :=
  { now := 1020
    peak := 1_200_000
    economic := 100_000_000_000
    exposure := 600_000_000_000
    burning := false
    reverse := false
    root := Q
    newest := 1_080_000
    previous := 1_000_000
    mobile := 90_000_000_000 * Q
    projected := Q
    add := 90_000_000_000 * Q
    dustX := 0
    dustY := 0 }

def guardSpec (check : Tick → Bool) (t : Tick) : Prop :=
  check t = true ↔ t.threeLow

theorem satisfiable :
    ∃ (s : State) (t : Tick), covered s ∧ t.valid s ∧ t.burning = false ∧
      t.amount = 555_555 ∧ t.threeLow ∧ guardSpec Tick.conflict t ∧
      t.decision s = .stale ∧ (t.commit s).lastTick = t.now ∧
      (t.commit s).carry = s.carry ∧ (t.commit s).physical = s.physical := by
  refine ⟨before, sample, ?_⟩
  unfold covered Tick.valid guardSpec Tick.threeLow
  decide

-- Change only the numerator of the threshold from nine to eight.
def wrongConflict (t : Tick) : Bool :=
  let threshold := t.peak * 8 / 10
  decide (spot t.reverse t.root ≤ threshold ∧ max t.newest t.previous ≤ threshold)

theorem discriminates :
    guardSpec Tick.conflict sample ∧ ¬guardSpec wrongConflict sample := by
  unfold guardSpec Tick.threeLow
  decide

end Bounty.Sanity
