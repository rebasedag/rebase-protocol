import Bounty

namespace Bounty.Sanity

-- Two users own 25% and 75%. After receiving 16 units, they earn 4 and 12.
def a : Position := join 42 (2*B) 0 100
def b : Position := join 73 (6*B) 0 100
def g : Nat := 16 * Q / (8*B)

theorem satisfiable :
    openPosition 42 (some 42) (2*B) 0 100 = some a ∧
    owed a g = 4 ∧ owed b g = 12 ∧
    claim a g 400 = some (⟨42, 2*B, g, 0, 400⟩, 42, 4) ∧
    resizeBy a (some 42) false (2*B) g = some (resize a 0 g) := by
  decide

theorem discriminates :
    claim a g 399 = none ∧
    claim a g 400 ≠ some (⟨42, 2*B, g, 0, 400⟩, 73, 4) ∧
    claim a g 400 ≠ some (⟨42, 2*B, g, 0, 400⟩, 42, 5) ∧
    resizeBy a (some 73) false (2*B) g = none ∧
    resizeBy a (some 42) true 1 g = none ∧
    owed (join 99 (2*B) g 400) g = 0 := by
  decide

end Bounty.Sanity
