import Bounty

namespace Solution

open Bounty

/- Split-square carry and two-stage division, adapted from Phase3.lean. -/
theorem direct_spot_exact (s : Nat) :
    direct s = s * s * 1_000_000 / 2 ^ 128 := by
  let n := s * 1000
  let h := n / Q
  let l := n % Q
  have expand : s * s * 1_000_000 = Q * (Q * (h*h) + 2*h*l) + l*l := by
    calc
      _ = n * n := by unfold n; rw [show 1_000_000 = 1000 * 1000 by decide]; ac_rfl
      _ = (Q*h+l) * (Q*h+l) := by rw [show Q*h+l = n from Nat.div_add_mod n Q]
      _ = _ := by
        rw [show 2*h = h+h by omega]
        simp only [Nat.add_mul, Nat.mul_add]
        ac_rfl
  have pos : 0 < Q := by decide
  rw [expand, show 2 ^ 128 = Q * Q by decide, ← Nat.div_div_eq_div_mul,
    Nat.mul_add_div pos, Nat.add_assoc, Nat.mul_add_div pos]
  rfl

theorem direct_spot_width (s : Nat) (hs : s ≤ high) :
    let n := s * 1000
    let h := n / Q
    let l := n % Q
    n < 2 ^ 106 ∧ l*l < 2^128 ∧ 2*h*l + l*l/Q < 2^107 ∧ direct s < 2^128 := by
  have hn : s * 1000 < 2^106 := by unfold high at hs; omega
  have hh : s * 1000 / Q ≤ 2^42 - 1 := by unfold Q; omega
  have hl : s * 1000 % Q ≤ 2^64 - 1 := by unfold Q; omega
  have ll := Nat.mul_le_mul hl hl
  have cross := Nat.mul_le_mul (Nat.mul_le_mul_left 2 hh) hl
  have square := Nat.mul_le_mul hh hh
  unfold direct
  dsimp only
  unfold Q at *
  omega

-- The lower quotient digit uses the original remainder. Truncating a
-- reciprocal square root before squaring loses that information.
theorem reciprocal_spot_exact (s : Nat) (pos : 0 < s) :
    reciprocal s = 2^128 * 1_000_000 / (s*s) := by
  have eq : top = s * (top / s) + (top - top / s * s) := by
    have h := Nat.div_mul_le_self top s
    rw [Nat.mul_comm s]
    omega
  have num : 2^128 * 1_000_000 = s * (top / s * K) + (top - top / s * s) * K := by
    calc
      _ = top * K := by decide
      _ = _ := by conv => lhs; rw [eq, Nat.add_mul, Nat.mul_assoc]
  rw [num, ← Nat.div_div_eq_div_mul, Nat.mul_add_div pos]
  rfl

theorem reciprocal_spot_width (s : Nat) (inside : low ≤ s ∧ s ≤ high) :
    let q := top / s
    let rem := top - q * s
    q * s ≤ top ∧ top < 2^128 ∧ rem * K < 2^128 ∧
      rem * K / s < K ∧ joinQuotient s < 2^128 := by
  unfold low high at inside
  have pos : 0 < s := by omega
  have prod := Nat.div_mul_le_self top s
  have bound : top / s < 2^84 := by
    rw [Nat.div_lt_iff_lt_mul pos]
    unfold top
    omega
  have next := (Nat.div_lt_iff_lt_mul pos).mp (Nat.lt_succ_self (top / s))
  rw [Nat.succ_mul] at next
  have digit : (top - top / s * s) * K / s < K := by
    rw [Nat.div_lt_iff_lt_mul pos, Nat.mul_comm K]
    exact Nat.mul_lt_mul_of_pos_right (by omega) (by decide)
  unfold joinQuotient
  dsimp only
  unfold top K at *
  omega

theorem spot_domain (s : Nat) (pos : 0 < s) :
    (fits (direct s) ↔ 2^128 ≤ s*s*1_000_000 ∧ s*s*1_000_000 < 2^192) ∧
    (fits (reciprocal s) ↔ 2^64 * 1_000_000 < s*s ∧ s*s ≤ 2^128 * 1_000_000) := by
  rw [direct_spot_exact, reciprocal_spot_exact s pos]
  constructor
  · unfold fits Q
    omega
  · have den := Nat.mul_pos pos pos
    unfold fits
    change (1 ≤ _ ∧ _) ↔ _
    rw [Nat.le_div_iff_mul_le den, Nat.div_lt_iff_lt_mul den,
      Nat.one_mul]
    unfold Q
    omega

theorem price_math : PriceMath := by
  constructor
  · intro s lo hi
    have pos : 0 < s := Nat.lt_of_lt_of_le (by decide : 0 < low) lo
    obtain ⟨a,b,c,d⟩ := direct_spot_width s hi
    obtain ⟨e,f,g,h,i⟩ := reciprocal_spot_width s ⟨lo,hi⟩
    exact ⟨a,b,c,d,e,f,g,h,i,direct_spot_exact s,reciprocal_spot_exact s pos⟩
  · intro s p
    by_cases lo : low ≤ s
    · have pos := Nat.lt_of_lt_of_le (by decide : 0 < low) lo
      obtain ⟨d,r⟩ := spot_domain s pos
      have checked (w : Bool) : quote w s = some p ↔
          let v := if w then reciprocal s else direct s
          low ≤ s ∧ s ≤ high ∧ fits v ∧ p = v := by
        simp [quote,fits,and_assoc,eq_comm]
      simp only [checked, Bool.false_eq_true, ↓reduceIte, d, r]
      simp only [direct_spot_exact, reciprocal_spot_exact s pos, and_assoc, and_self]
    · simp [quote,lo]

/- Whole intervals through the first crossing of the window. -/
theorem keep_front (xs : List Bucket) (n : Nat) :
    ∃ tail, xs = keep n xs ++ tail := by
  induction xs generalizing n with
  | nil => exact ⟨[],rfl⟩
  | cons b bs ih =>
    rw [keep]
    split
    · exact ⟨b::bs,rfl⟩
    · obtain ⟨tail,eq⟩ := ih (n - b.seconds)
      exact ⟨tail,congrArg (List.cons b) eq⟩

theorem keep_minimal (xs : List Bucket) (n : Nat) : Minimal n (keep n xs) := by
  induction xs generalizing n with
  | nil => simp [Minimal,keep]
  | cons b bs ih =>
    intro pre c post eq
    rw [keep] at eq
    split at eq
    · simp at eq
    · cases pre with
      | nil => rw [weight]; omega
      | cons a pre =>
        simp only [List.cons_append,List.cons.injEq] at eq
        have := ih _ pre c post eq.2
        rw [weight,← eq.1]
        omega

theorem keep_short (xs : List Bucket) (n : Nat) (short : weight (keep n xs) < n) :
    keep n xs = xs := by
  induction xs generalizing n with
  | nil => rfl
  | cons b bs ih =>
    rw [keep] at short ⊢
    split
    · omega
    · next h =>
      rw [ite_eq_right h,weight] at short
      rw [ih (n - b.seconds) (by omega)]

theorem weight_limits (xs : List Bucket) (ok : Good xs) :
    xs.length * 30 ≤ weight xs ∧ weight xs ≤ xs.length * 90 := by
  induction xs with
  | nil => simp [weight]
  | cons b bs ih =>
    simp only [Good,List.forall_mem_cons] at ok
    have := ih ok.2
    rw [List.length_cons,weight]
    omega

theorem weight_append (xs ys : List Bucket) :
    weight (xs ++ ys) = weight xs + weight ys := by
  induction xs with
  | nil => simp [weight]
  | cons b bs ih => rw [List.cons_append,weight,ih,weight,Nat.add_assoc]

theorem split_last (b : Bucket) (bs : List Bucket) :
    ∃ pre last, b :: bs = pre ++ [last] := by
  induction bs generalizing b with
  | nil => exact ⟨[],b,rfl⟩
  | cons c cs ih =>
    obtain ⟨pre,last,eq⟩ := ih c
    exact ⟨b::pre,last,congrArg (List.cons b) eq⟩

theorem window_bounds (xs : List Bucket) (ok : Good xs) (shortest : Minimal 900 xs) :
    xs.length ≤ 30 ∧ weight xs < 990 := by
  cases xs with
  | nil => simp [weight]
  | cons c cs =>
    obtain ⟨pre,b,eq⟩ := split_last c cs
    rw [eq] at ok shortest ⊢
    have small := shortest pre b [] rfl
    simp only [Good,List.forall_mem_append,List.forall_mem_singleton] at ok
    have := weight_limits pre ok.1
    simp only [List.length_append,List.length_singleton,weight_append,weight]
    omega

theorem window_spec (xs : List Bucket) (ok : Good xs) : Window xs (keep 900 xs) := by
  obtain ⟨tail,eq⟩ := keep_front xs 900
  have good : Good (keep 900 xs) := fun b hb => ok b (by
    have m := List.mem_append_left tail hb
    rwa [← eq] at m)
  have minimal := keep_minimal xs 900
  obtain ⟨len,span⟩ := window_bounds _ good minimal
  have := weight_limits _ good
  exact ⟨⟨tail,eq⟩,minimal,good,len,span,keep_short xs 900,by omega⟩

/- Connect the scan to threshold weights in the input before sorting. -/
theorem ins_perm (b : Bucket) (xs : List Bucket) : (ins b xs).Perm (b :: xs) := by
  induction xs with
  | nil => exact List.Perm.refl _
  | cons c cs ih =>
    rw [ins]
    split
    · exact List.Perm.refl _
    · exact (ih.cons c).trans (List.Perm.swap _ _ _)

theorem order_perm (xs : List Bucket) : (order xs).Perm xs := by
  induction xs with
  | nil => exact List.Perm.refl _
  | cons b bs ih => exact (ins_perm b (order bs)).trans (ih.cons b)

def Ascending (xs : List Bucket) := xs.Pairwise (fun a b => a.price ≤ b.price)

theorem ins_sorted (b : Bucket) (xs : List Bucket) (sorted : Ascending xs) :
    Ascending (ins b xs) := by
  induction xs with
  | nil => simp [ins,Ascending]
  | cons c cs ih =>
    have ⟨head,tail⟩ := List.pairwise_cons.mp sorted
    rw [ins]
    split
    · next le =>
      apply List.pairwise_cons.mpr
      exact ⟨List.forall_mem_cons.mpr ⟨le,fun a ha => Nat.le_trans le (head a ha)⟩,sorted⟩
    · next gt =>
      refine List.pairwise_cons.mpr ⟨?_,ih tail⟩
      intro a ha
      have m := (ins_perm b cs).mem_iff.mp ha
      rcases List.mem_cons.mp m with eq | mem
      · rw [eq]; omega
      · exact head a mem

theorem order_sorted (xs : List Bucket) : Ascending (order xs) := by
  induction xs with
  | nil => exact List.Pairwise.nil
  | cons b bs ih => exact ins_sorted b _ ih

theorem perm_mass {xs ys : List Bucket} (perm : xs.Perm ys) (q : Nat) :
    weight xs = weight ys ∧ atMost q xs = atMost q ys := by
  induction perm with
  | nil => exact ⟨rfl,rfl⟩
  | cons _ _ ih => simp only [weight,atMost,ih.1,ih.2,and_self]
  | swap => simp only [weight,atMost]; omega
  | trans _ _ ih jh => exact ⟨ih.1.trans jh.1,ih.2.trans jh.2⟩

theorem no_mass (q : Nat) (xs : List Bucket) (above : ∀ b ∈ xs, q < b.price) :
    atMost q xs = 0 := by
  induction xs with
  | nil => rfl
  | cons b bs ih =>
    rw [List.forall_mem_cons] at above
    simp [atMost,Nat.not_le.mpr above.1,ih above.2]

theorem crossing (xs : List Bucket) (total acc : Nat) (sorted : Ascending xs)
    (below : 2 * acc < total) (enough : total ≤ 2 * (acc + weight xs)) :
    (∃ b ∈ xs, b.price = scan total acc xs) ∧
    ∀ q, scan total acc xs ≤ q ↔ total ≤ 2 * (acc + atMost q xs) := by
  induction xs generalizing acc with
  | nil => rw [weight] at enough; omega
  | cons b bs ih =>
    obtain ⟨head,tail⟩ := List.pairwise_cons.mp sorted
    rw [weight] at enough
    simp only [scan]
    split
    · refine ⟨⟨b,List.mem_cons_self,rfl⟩,?_⟩
      intro q
      rw [atMost]
      split
      · omega
      · next gt =>
        have zero := no_mass q bs (fun c hc => Nat.lt_of_lt_of_le (by omega) (head c hc))
        omega
    · obtain ⟨⟨c,hc,eq⟩,spec⟩ := ih (acc + b.seconds) tail (by omega) (by omega)
      refine ⟨⟨c,List.mem_cons_of_mem _ hc,eq⟩,?_⟩
      intro q
      rw [atMost]
      split
      · rw [spec,Nat.add_assoc]
      · next gt =>
        have zero := no_mass q bs (fun a ha => Nat.lt_of_lt_of_le (by omega) (head a ha))
        have le := head c hc
        omega

theorem median_spec (xs : List Bucket) (pos : 0 < weight xs) : LowerMedian xs (median xs) := by
  have perm := order_perm xs
  have w := (perm_mass perm 0).1
  obtain ⟨⟨b,hb,eq⟩,spec⟩ := crossing _ (weight xs) 0 (order_sorted xs) (by omega) (by omega)
  refine ⟨⟨b,perm.mem_iff.mp hb,eq⟩,?_⟩
  intro q
  simpa only [median,Nat.zero_add,(perm_mass perm q).2] using spec q

/- The elapsed rows can roll off without changing the head's ATH or reference. -/
theorem follows_take (r : Row) (f : Feed) (n : Nat) (link : Follows r f) :
    Follows r (f.take n) := by
  cases f <;> cases n <;> simp_all [Follows]

theorem chain_take (f : Feed) (n : Nat) (ok : Chain f) : Chain (f.take n) := by
  induction f generalizing n with
  | nil => simp [Chain]
  | cons r rs ih =>
    rw [Chain] at ok
    cases n with
    | zero => simp [Chain]
    | succ n =>
      rw [List.take_succ_cons,Chain]
      exact ⟨ok.1,follows_take r rs n ok.2.1,ih n ok.2.2⟩

theorem push_ok (r : Row) (f : Feed) (row : RowOk r) (link : Follows r f) (ok : Chain f) :
    FeedOk (r :: f.take 11) := by
  constructor
  · rw [List.length_cons,List.length_take]; omega
  · rw [Chain]
    exact ⟨row,follows_take r f 11 link,chain_take f 11 ok⟩

theorem singleton_ok (r : Row) (row : RowOk r) : FeedOk [r] := by
  exact ⟨by simp,by simp [Chain,row,Follows]⟩

theorem confirmation (h r p : Nat) (old : 0 < r ∧ r ≤ h) (pos : 0 < p) :
    let v := reference p (max h p) r
    v = confirmed h r p ∧ r ≤ v ∧ v ≤ h ∧
    (r < v ↔ r < h ∧ 100*p ≤ 85*h) ∧ (h ≤ p → v = r) ∧
    (100*p ≤ 85*h → v = max h p) ∧ (20*p ≤ 17*max h p → v = max h p) := by
  have iff85 : (r = 0 ∨ 20*p ≤ 17*max h p) ↔ 100*p ≤ 85*h := by omega
  have nz : h ≠ 0 := by omega
  simp only [reference,confirmed,iff85,ite_eq_right nz]
  split <;> omega

theorem publication (f : Feed) (t p : Nat) (ok : FeedOk f) (time : fits t) (spot : fits p)
    (later : stamp f + 30 ≤ t) : FeedOk (publish f t p) ∧ Published f t p (publish f t p) := by
  cases f with
  | nil =>
    have eq : publish [] t p = [⟨t,p,p,p,p⟩] := by
      simp [publish,newRow,peak,reference,lastRef,stamp]
    rw [eq]
    constructor
    · apply singleton_ok
      exact ⟨time,spot,spot,by simp,spot.1,Nat.le_refl _,fun _ => rfl⟩
    · simp [Published,stamp,price,peak,lastRef,confirmed]
  | cons old rs =>
    obtain ⟨_,chain⟩ := ok
    have data := chain
    rw [Chain] at data
    obtain ⟨_,hp,hb,ha,hr,cap,_⟩ := data.1
    have bound : fits old.ath := by unfold fits at hp hb ⊢; omega
    have ne : old.ath ≠ 0 := Nat.ne_of_gt bound.1
    obtain ⟨eq,mono,le,up,hold,dip,reset⟩ :=
      confirmation old.ath old.ref p ⟨hr,by omega⟩ spot.1
    rw [stamp] at later
    constructor
    · have row : RowOk (newRow (old :: rs) t p) := by
        simp only [RowOk,newRow,peak,ne,↓reduceIte,lastRef]
        exact ⟨time,spot,bound,True.intro,Nat.lt_of_lt_of_le hr mono,le,reset⟩
      rw [publish]
      split
      · exact singleton_ok _ row
      · next close =>
        rw [stamp] at close
        apply push_ok _ _ row _ chain
        simp only [Follows,newRow,peak,lastRef,ne,↓reduceIte]
        exact ⟨later,by omega,True.intro,True.intro⟩
    · have gap : 90 < t - old.stamp ↔ old.stamp + 90 < t := by omega
      refine ⟨rfl,rfl,?_,?_,?_,by simp,fun _ => ?_⟩
      · simp [publish,newRow,peak,ne]
      · simpa only [publish,newRow,peak,lastRef,ne,↓reduceIte] using eq
      · refine ⟨newRow (old :: rs) t p,_,rfl,?_,?_⟩
        · simp [newRow,peak,ne]
        · simp only [stamp,gap]; rfl
      · simp only [publish,newRow,peak,lastRef,ne,↓reduceIte]
        exact ⟨mono,le,up,hold,dip⟩

theorem publication_law : PublicationLaw := by
  refine ⟨?_,publication⟩
  intro p h hp hh
  unfold fits Q at hp hh
  omega

/- History and feed invariants across a DAMM observation. -/
theorem stamp_bound (s : State) (v : Valid s) : stamp s.feed ≤ s.seen := by
  obtain ⟨_,ordered,_,_,_,_,_,_,_,warm,full⟩ := v
  rcases Nat.lt_or_ge (weight s.buckets) 900 with h | h
  · exact Nat.le_trans (warm h).2 ordered
  · exact Nat.le_of_eq (full h)

theorem anchor_valid (t p : Nat) (f : Feed) (time : fits t) (spot : fits p)
    (feed : FeedOk f) (past : stamp f ≤ t) : Valid (anchor t p f) := by
  refine ⟨time.1,Nat.le_refl _,time.2,spot,?_,?_,by simp [anchor],?_,feed,?_,?_⟩
  · simp [anchor,Good]
  · simp [anchor,Minimal]
  · simp [anchor,weight]
  · exact fun _ => ⟨by simp [anchor,weight],past⟩
  · simp [anchor,weight]

theorem init_valid (t p : Nat) (time : fits t) (spot : fits p) : Valid (anchor t p []) :=
  anchor_valid t p [] time spot ⟨by simp,by rw [Chain]; trivial⟩ (Nat.zero_le _)

theorem independent (s : State) (t p q : Nat) :
    (advance s t p).feed = (advance s t q).feed ∧
    (advance s t p).buckets = (advance s t q).buckets := by
  unfold advance
  dsimp only
  split
  · exact ⟨rfl,rfl⟩
  · split <;> exact ⟨rfl,rfl⟩

theorem extend_window (s : State) (t : Nat) (v : Valid s) (lo : s.seen + 30 ≤ t)
    (hi : t ≤ s.seen + 90) :
    let xs := keep 900 (incoming s t)
    Window (incoming s t) xs ∧ weight xs ≤ t - s.start ∧
    (weight xs < 900 → weight xs = t - s.start ∧ stamp s.feed ≤ s.start) := by
  obtain ⟨_,ordered,_,spot,good,_,_,bound,_,warm,_⟩ := v
  have ok : Good (incoming s t) := by
    rw [incoming,Good,List.forall_mem_cons]
    exact ⟨⟨spot,by dsimp; omega,by dsimp; omega⟩,good⟩
  have win := window_spec _ ok
  have elapsed : weight (incoming s t) = t - s.seen + weight s.buckets := rfl
  obtain ⟨tail,eq⟩ := win.1
  have total := congrArg weight eq
  rw [weight_append] at total
  refine ⟨win,by omega,?_⟩
  intro short
  have same := win.2.2.2.2.2.1 short
  rw [same] at short ⊢
  have old := warm (by omega)
  exact ⟨by omega,old.2⟩

theorem new_epoch (s : State) (t p : Nat) (v : Valid s) (short : weight s.buckets < 900)
    (ready : s.start + 900 ≤ t) : (publish s.feed t p).length = 1 := by
  obtain ⟨_,_,_,_,_,_,_,_,_,warm,_⟩ := v
  have past := (warm short).2
  have gap : 90 < t - stamp s.feed := by omega
  simp [publish,gap]

theorem step (s : State) (t p : Nat) (v : Valid s) (clock : s.seen ≤ t)
    (time : fits t) (spot : fits p) :
    let z := advance s t p
    Valid z ∧ Effect s t p z ∧
    (stamp s.feed < stamp z.feed ↔
      s.seen + 30 ≤ t ∧ t ≤ s.seen + 90 ∧ s.start + 900 ≤ t) := by
  have past := stamp_bound s v
  have valid := v
  obtain ⟨start,ordered,_,_,_,_,_,_,feed,_,_⟩ := valid
  dsimp only
  by_cases soon : t < s.seen + 30
  · have small : t - s.seen < 30 := by omega
    have eq : advance s t p = s := by simp [advance,small]
    rw [eq]
    exact ⟨v,by simp [Effect,soon],by omega⟩
  by_cases late : s.seen + 90 < t
  · have big : 90 < t - s.seen := by omega
    have eq : advance s t p = anchor t p s.feed := by
      simp [advance,big,show ¬ t - s.seen < 30 by omega]
    rw [eq]
    exact ⟨anchor_valid _ _ _ time spot feed (by omega),by simp [Effect,soon,late],
      by dsimp [anchor]; omega⟩
  let xs := keep 900 (incoming s t)
  have ext := extend_window s t v (by omega) (by omega)
  change Window (incoming s t) xs ∧ weight xs ≤ t - s.start ∧
    (weight xs < 900 → weight xs = t - s.start ∧ stamp s.feed ≤ s.start) at ext
  obtain ⟨win,bound,warm⟩ := ext
  have fields := win
  obtain ⟨_,minimal,good,len,_,_,_⟩ := fields
  have eq : advance s t p = ⟨s.start,t,p,xs,
      if 900 ≤ weight xs ∧ 900 ≤ t - s.start then publish s.feed t (median xs)
      else s.feed⟩ := by
    simp only [advance,show ¬ t - s.seen < 30 by omega,show ¬ 90 < t - s.seen by omega,
      ↓reduceIte]
    rfl
  rw [eq]
  by_cases early : t < s.start + 900
  · have short : weight xs < 900 := by omega
    rw [ite_eq_right (show ¬ (900 ≤ weight xs ∧ 900 ≤ t - s.start) by omega)]
    refine ⟨⟨start,by dsimp; omega,time.2,spot,good,minimal,len,bound,feed,warm,?_⟩,?_,?_⟩
    · dsimp; omega
    · unfold Effect
      rw [ite_eq_right soon,ite_eq_right late,ite_eq_left early]
      exact ⟨rfl,rfl,rfl,win,(warm short).1,rfl⟩
    · dsimp; omega
  · have full : 900 ≤ weight xs := by
      rcases Nat.lt_or_ge (weight xs) 900 with h | h
      · have := warm h
        omega
      · exact h
    have ready : 900 ≤ weight xs ∧ 900 ≤ t - s.start := ⟨full,by omega⟩
    rw [ite_eq_left ready]
    have med := median_spec xs (by omega)
    obtain ⟨b,hb,hit⟩ := med.1
    have fitsMed : fits (median xs) := hit ▸ (good b hb).1
    obtain ⟨ok,pub⟩ := publication _ _ _ feed time fitsMed (by omega)
    refine ⟨⟨start,by dsimp; omega,time.2,spot,good,minimal,len,bound,ok,?_,fun _ => pub.1⟩,?_,?_⟩
    · dsimp; omega
    · unfold Effect
      rw [ite_eq_right soon,ite_eq_right late,ite_eq_right early]
      exact ⟨rfl,rfl,rfl,win,full,med,pub,fun h => new_epoch s t _ v h (by omega)⟩
    · dsimp only
      rw [pub.1]
      omega

theorem positive_peak (f : Feed) (ok : FeedOk f) (present : f ≠ []) : peak f ≠ 0 := by
  cases f with
  | nil => exact (present rfl).elim
  | cons r rs =>
    have data := ok.2
    rw [Chain] at data
    obtain ⟨_,pos,_,highEq,_⟩ := data.1
    rw [peak,highEq]
    have := pos.1
    omega

theorem thresholds : ThresholdLaw := by
  intro s t p v clock time spot
  let z := advance s t p
  change stamp s.feed < stamp z.feed → _
  intro changed
  obtain ⟨_,effect,gate⟩ := step s t p v clock time spot
  obtain ⟨lo,hi,full⟩ := gate.mp changed
  change Effect s t p z at effect
  unfold Effect at effect
  rw [ite_eq_right (Nat.not_lt.mpr lo),ite_eq_right (Nat.not_lt.mpr hi),
    ite_eq_right (Nat.not_lt.mpr full)] at effect
  obtain ⟨_,_,_,_,_,med,pub,_⟩ := effect
  obtain ⟨_,_,highEq,refEq,_,_,subsequent⟩ := pub
  constructor
  · have test := med.2 (peak s.feed)
    have strict (h a : Nat) : h < max h a ↔ h < a := by omega
    change peak s.feed < peak z.feed ↔ 2 * atMost (peak s.feed) z.buckets < weight z.buckets
    rw [highEq,strict]
    omega
  · intro present
    obtain ⟨_,_,_,_,_,_,_,_,ok,_⟩ := v
    have nz := positive_peak _ ok present
    have deep : 100 * price z.feed ≤ 85 * peak s.feed ↔
        weight z.buckets ≤ 2 * atMost (85 * peak s.feed / 100) z.buckets := by
      rw [← med.2]
      omega
    have up := (subsequent present).2.2.1
    rw [deep] at up
    unfold confirmed at refEq
    rw [ite_eq_right nz] at refEq
    exact ⟨up,fun hit => refEq.trans (ite_eq_left (deep.mpr hit)),
      fun miss => refEq.trans (ite_eq_right (fun h => miss (deep.mp h)))⟩

/- Link individual updates to a complete replay, independent of the row cap. -/
theorem feed_change (s z : State) (t p : Nat) (v : Valid s) (eff : Effect s t p z) :
    z.feed = s.feed ∨ (stamp s.feed < stamp z.feed ∧ Published s.feed t (price z.feed) z.feed) := by
  unfold Effect at eff
  split at eff
  · exact .inl (congrArg State.feed eff)
  · split at eff
    · exact .inl (by rw [eff]; rfl)
    · obtain ⟨_,_,_,_,result⟩ := eff
      split at result
      · exact .inl result.2
      · have pub := result.2.2.1
        have past := stamp_bound s v
        exact .inr ⟨by rw [pub.1]; omega,pub⟩

theorem ref_mono (f g : Feed) (t p : Nat) (pub : Published f t p g) : lastRef f ≤ lastRef g := by
  by_cases h : f = []
  · rw [h,lastRef]; exact Nat.zero_le _
  · obtain ⟨_,_,_,_,_,_,later⟩ := pub
    exact (later h).1

theorem trace_law : TraceLaw := by
  intro s ps z valid trace
  induction trace with
  | done s =>
    exact ⟨valid,Nat.le_refl _,Nat.le_refl _,rfl,fun q => by simp⟩
  | step s t p ps z clock time spot rest ih =>
    obtain ⟨next,eff,_⟩ := step s t p valid clock time spot
    obtain ⟨final,ts,refs,ledger,peaks⟩ := ih next
    rcases feed_change _ _ _ _ valid eff with same | ⟨changed,pub⟩
    · rw [same] at ts refs ledger peaks ⊢
      simp only [Nat.lt_irrefl,↓reduceIte]
      exact ⟨final,ts,refs,ledger,peaks⟩
    · have mono := ref_mono _ _ _ _ pub
      obtain ⟨_,_,newHigh,newRef,_⟩ := pub
      rw [ite_eq_left changed]
      refine ⟨final,Nat.le_trans (Nat.le_of_lt changed) ts,Nat.le_trans mono refs,?_,?_⟩
      · rw [ledger,newHigh,newRef,replay]
      · intro q
        have limit (a b : Nat) : max a b ≤ q ↔ a ≤ q ∧ b ≤ q := by omega
        rw [peaks q,newHigh,List.forall_mem_cons,limit,and_assoc]

theorem target : Bounty.Target := by
  exact ⟨price_math,⟨window_spec,median_spec⟩,publication_law,
    ⟨init_valid,independent,step⟩,thresholds,trace_law⟩

end Solution
