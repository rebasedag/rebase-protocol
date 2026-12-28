import Bounty

namespace Bounty.Sanity

-- Three staked units out of four, with two lamports released so far.
def alice : Position := join 42 3 0
def half : Nat := Q / 2
def exited : Position := resize alice 0 half
def window : Stream := ⟨8, 43200, 6⟩
def pool : Pool := ⟨4, 14, Q, 14, 50000, window, 0⟩

theorem satisfiable :
    advance window 86400 = (⟨6, 43200, 0⟩, 7) ∧
    advance window 129600 = (empty, 10) ∧
    (tick pool 136400).index = Q + 7 * Q / 4 ∧
    fund (fund empty 1) 8 = ⟨9, 0, 0⟩ ∧
    fund window 3 = ⟨8, 43200, 9⟩ ∧
    change alice 42 half 4 3 false = some exited ∧
    exited.pending = 1 ∧ exited.fraction = half ∧
    claim exited 42 Q = some (⟨42, 0, Q, 0, half⟩, 42, 1) ∧
    earned 1 half half = 1 ∧ carry 1 half half = 0 := by
  decide

theorem discriminates :
    (tick {pool with total := 0} 200000).stream = window ∧
    (tick pool 1).last = 50000 ∧ (tick pool 1).index = Q ∧
    (deposit pool 5).index = pool.index ∧
    owed (join 7 100 half) half = 0 ∧
    owed (resize alice 30 half) half ≠ 15 ∧
    claim alice 7 half = none ∧ claim alice 42 0 = none ∧
    change alice 7 half 4 3 false = none ∧
    change alice 42 half 4 4 false = none ∧
    change alice 42 half 4 0 true = none ∧
    dust 1 3 = 1 := by
  decide

end Bounty.Sanity
