import Bounty

namespace Bounty.Sanity

-- The first publication was 100. The next raised the ATH to 120
-- while carrying the original reference.
def history : Feed :=
  [⟨120, 120, 120, 100, 100⟩, ⟨60, 100, 100, 100, 100⟩]

-- Witness the publication hypotheses with a pending high and an exact 15% dip.
theorem satisfiable :
    ∃ f : Feed, FeedOk f ∧ fits 180 ∧ fits 102 ∧ stamp f + 30 ≤ 180 ∧
      lastRef f < peak f ∧ 100 * 102 = 85 * peak f ∧
      FeedOk (publish f 180 102) ∧ Published f 180 102 (publish f 180 102) ∧
      lastRef (publish f 180 102) = 120 := by
  refine ⟨history,?_,by simp [fits,Q],by simp [fits,Q],by decide,by decide,by decide,?_,?_,rfl⟩
  · simp [history,FeedOk,Chain,RowOk,Follows,reference,fits,Q]
  · simp [publish,newRow,history,stamp,peak,lastRef,FeedOk,Chain,RowOk,Follows,reference,fits,Q]
  · simp [Published,publish,newRow,history,stamp,price,peak,lastRef,reference,confirmed]

-- Change only the numerator of the reset test from 17 to 16.
def delayed (f : Feed) (t p : Nat) : Feed :=
  let r := newRow f t p
  let v := if lastRef f = 0 ∨ 20 * p ≤ 16 * r.ath then r.ath else lastRef f
  { r with ref := v } :: (publish f t p).tail

theorem discriminates :
    lastRef (delayed history 180 102) = 100 ∧
    ¬ Published history 180 102 (delayed history 180 102) := by
  refine ⟨rfl,?_⟩
  intro pub
  have eq := pub.2.2.2.1
  change 100 = 120 at eq
  contradiction

end Bounty.Sanity
