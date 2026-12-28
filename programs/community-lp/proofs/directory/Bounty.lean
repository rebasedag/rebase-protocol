import Std

namespace Bounty

abbrev B : Nat := 18446744073709551616

abbrev Q : Nat := 340282366920938463463374607431768211456

abbrev M : Nat := 115792089237316195423570985008687907853269984665640564039457584007913129639936

def mulHigh (a b c d : Nat) : Nat :=
  let t := a*d + b*d / B
  let u := b*c + t % B
  a*c + t / B + u / B

def growth (g checkpoint : Nat) := (g + M - checkpoint) % M

def earned (liq delta : Nat) := liq * delta / Q

def cap (amount : Nat) := min (B-1) amount

def distribution (ls : List Nat) (delta : Nat) := (ls.map (fun l => earned l delta)).sum

structure Position where
  owner : Nat
  liq : Nat
  checkpoint : Nat
  pending : Nat
  last : Nat
  deriving DecidableEq

def owed (p : Position) (g : Nat) :=
  cap (p.pending + earned p.liq (growth g p.checkpoint))

def join (owner l g now : Nat) : Position := ⟨owner, l, g, 0, now⟩

def resize (p : Position) (l g : Nat) : Position :=
  {p with liq := l, pending := owed p g, checkpoint := g}

def allowed (p : Position) (now : Nat) : Prop :=
  p.last > 0 ∧ now ≥ p.last + 300

def claim (p : Position) (g now : Nat) : Option (Position × Nat × Nat) :=
  if p.last > 0 ∧ now ≥ p.last + 300 ∧ owed p g > 0 then
    some ({p with last := now, pending := 0, checkpoint := g}, p.owner, owed p g)
  else none

abbrev paidOut (v v' w w' amount : Nat) : Prop :=
  w' ≥ w ∧ v ≥ v' ∧ w'-w = amount ∧ v-v' = amount

def machinePending (a b c d hi old : Nat) :=
  cap (old + cap (min (Q-1) (min (Q-1) (hi*(a*B+b)) + mulHigh c d a b)))

def rawPending (l gl gh cl ch old : Nat) :=
  let lo := (gl + Q - cl) % Q
  let hi := (gh + Q - ch - (if gl < cl then 1 else 0)) % Q
  machinePending (l / B) (l % B) (lo / B) (lo % B) hi old

def changeSize (p : Position) (signer newSize g : Nat) : Option Position :=
  if signer = p.owner ∧ (newSize = 0 ∨ newSize ≥ 2*B)
  then some (resize p newSize g)
  else none

def applyDelta (adding : Bool) (old delta : Nat) : Option Nat :=
  if delta = 0 then none
  else if adding then
    if 2*B ≤ delta ∧ old + delta < Q then some (old + delta) else none
  else if delta ≤ old then some (old - delta) else none

def openPosition (owner : Nat) (signer : Option Nat) (size g now : Nat) : Option Position :=
  if signer = some owner ∧ 2*B ≤ size ∧ size < Q ∧ now > 0 then
    some (join owner size g now)
  else none

def resizeBy (p : Position) (signer : Option Nat) (adding : Bool) (delta g : Nat) :
    Option Position := do
  let s ← signer
  let size ← applyDelta adding p.liq delta
  changeSize p s size g

def canClose (p : Position) (signer : Option Nat) : Bool :=
  decide (signer = some p.owner ∧ p.liq = 0 ∧ p.pending = 0)

def authorizedExit (owner : Nat) (signer : Option Nat) (canonical : Bool)
    (xOwner yOwner : Nat) : Bool :=
  decide (xOwner = owner ∧ yOwner = owner ∧ (canonical = true ∨ signer = some owner))

def scaled (p : Position) (g : Nat) :=
  p.pending * Q + p.liq * growth g p.checkpoint

def outstanding (ps : List Position) (g : Nat) :=
  (ps.map (fun p => scaled p g)).sum

def active (ps : List Position) := (ps.map Position.liq).sum

inductive History : List Position → Nat → Nat → Nat → Prop where
  | start (g : Nat) : History [] g 0 0
  | swap {ps g fees paid total} (prev : History ps g fees paid)
      (covers : active ps ≤ total) (net : Nat) :
      History ps ((g + net * Q / total) % M) (fees + net) paid
  | reorder {ps qs g fees paid} (prev : History ps g fees paid) (order : ps.Perm qs) :
      History qs g fees paid
  | enter {ps g fees paid owner signer l now p} (prev : History ps g fees paid)
      (ok : openPosition owner signer l g now = some p) :
      History (p :: ps) g fees paid
  | change {ps p g fees paid signer adding delta q} (prev : History (p :: ps) g fees paid)
      (ok : resizeBy p signer adding delta g = some q) :
      History (q :: ps) g fees paid
  | collect {ps p g fees paid now q owner amount} (prev : History (p :: ps) g fees paid)
      (ok : claim p g now = some (q, owner, amount)) :
      History (q :: ps) g fees (paid + amount)
  | close {ps p g fees paid signer} (prev : History (p :: ps) g fees paid)
      (ok : canClose p signer = true) :
      History ps g fees paid

def Target : Prop :=
  (∀ (l gl gh cl ch old : Nat)
    (_hgl : gl < Q) (_hgh : gh < Q) (_hcl : cl < Q) (_hch : ch < Q),
    rawPending l gl gh cl ch old =
      cap (old + earned l (growth (gh*Q+gl) (ch*Q+cl)))) ∧
  (∀ (ls : List Nat) (fees : Nat),
    distribution ls (fees*Q / ls.sum) ≤ fees) ∧
  (∀ (owner l g now : Nat), owed (join owner l g now) g = 0) ∧
  (∀ (p : Position) (l g : Nat),
    owed (resize p l g) g = owed p g ∧ (resize p l g).last = p.last ∧
    (resize p l g).owner = p.owner) ∧
  (∀ (p : Position) (g future : Nat),
    owed (resize p 0 g) future = owed p g) ∧
  (∀ (p q : Position) (g now recipient amount : Nat)
    (_h : claim p g now = some (q, recipient, amount)),
    allowed p now ∧ recipient = p.owner ∧ amount = owed p g ∧ amount > 0 ∧
    q.liq = p.liq ∧ q.owner = p.owner ∧ q.last = now ∧ owed q g = 0) ∧
  (∀ (p q r : Position) (g t u v a b c d : Nat)
    (_first : claim p g t = some (q, a, b)) (_second : claim q u v = some (r, c, d)),
    v ≥ t+300 ∧ a = c) ∧
  (∀ (p q : Position) (g t next a b : Nat)
    (_first : claim p g t = some (q, a, b)), claim q g next = none) ∧
  (∀ (p : Position) (g now : Nat)
    (_time : allowed p now) (_funds : owed p g > 0),
    ∃ q, claim p g now = some (q, p.owner, owed p g)) ∧
  (∀ (p : Position) (g now : Nat)
    (_empty : owed p g = 0), claim p g now = none) ∧
  (∀ (p q : Position) (signer newSize g : Nat)
    (_ok : changeSize p signer newSize g = some q),
    signer = p.owner ∧ q.owner = p.owner ∧ owed q g = owed p g ∧ q.last = p.last) ∧
  (∀ (p : Position) (g : Nat),
    changeSize p p.owner 0 g = some (resize p 0 g)) ∧
  (∀ (p q : Position) (signer : Option Nat) (adding : Bool) (delta g : Nat)
    (_ok : resizeBy p signer adding delta g = some q),
    signer = some p.owner ∧ applyDelta adding p.liq delta = some q.liq ∧
    q = resize p q.liq g) ∧
  (∀ (owner : Nat) (signer : Option Nat) (x y : Nat)
    (_ok : authorizedExit owner signer false x y = true),
    signer = some owner ∧ x = owner ∧ y = owner) ∧
  (∀ {ps g fees paid} (_h : History ps g fees paid),
    paid + (ps.map (fun p => owed p g)).sum ≤ fees)

end Bounty
