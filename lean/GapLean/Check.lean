/-
GapLean.Check — certificate checker and its soundness

Design: "don't trust the search, trust only the checker".
* `search` is a plain BFS (unverified). It outputs the set of reachable (location, monitor state)
  pairs as a **certificate** (inductive invariant), or returns a violating trace (counterexample).
* `certOK` is a small function that checks the certificate; its soundness `certOK_sound` is proved:
    certOK M φ cert = true → "always φ" on every execution trace of the graph.
* Likewise, termination possibility (AG EF done) is checked with a ranking-function certificate `rankOK`.

With this separation, rules added by learning need no extra proofs (the checker is proved once).
-/
import Std.Data.HashMap
import GapLean.Model

namespace GapLean

/-! ### Safety: inductive invariant certificates -/

abbrev Cert := List (Loc × Mon)

def stepOK (φ : Formula) (cert : Cert) (m : Mon) : Option Event × Loc → Bool
  | (none, b) => cert.contains (b, m)
  | (some e, b) => let m' := Mon.step φ m e; m'.v && cert.contains (b, m')

/-- Certificate check: contains the initial state, is closed under transitions, and φ holds after every transition. -/
def certOK (M : LTS) (φ : Formula) (cert : Cert) : Bool :=
  M.init.all (fun l => cert.contains (l, Mon.init φ)) &&
  cert.all (fun lm => M.trans.all (fun t => t.1 != lm.1 || stepOK φ cert lm.2 t.2))

section
variable {M : LTS} {φ : Formula} {cert : Cert}

private theorem certOK_init (h : certOK M φ cert = true) {l} (hl : l ∈ M.init) :
    (l, Mon.init φ) ∈ cert := by
  simp [certOK, List.all_eq_true] at h
  exact h.1 l hl

private theorem certOK_trans (h : certOK M φ cert = true) {l m oe l'}
    (hm : (l, m) ∈ cert) (ht : (l, oe, l') ∈ M.trans) : stepOK φ cert m (oe, l') = true := by
  simp [certOK, List.all_eq_true] at h
  have := h.2 l m hm l oe l' ht
  simpa using this

/-- Invariant: for each reachable (location, trace), the monitor state in the certificate correctly represents the trace. -/
theorem certOK_inv (h : certOK M φ cert = true) :
    ∀ {l tr}, Reach M l tr → ∃ m, (l, m) ∈ cert ∧ Mon.Rep φ m tr := by
  intro l tr hr
  induction hr with
  | init hl => exact ⟨_, certOK_init h hl, Mon.Rep_init φ⟩
  | eps _ ht ih =>
    obtain ⟨m, hm, hrep⟩ := ih
    have := certOK_trans h hm ht
    simp [stepOK] at this
    exact ⟨m, this, hrep⟩
  | @step l l' tr e _ ht ih =>
    obtain ⟨m, hm, hrep⟩ := ih
    have := certOK_trans h hm ht
    simp [stepOK] at this
    exact ⟨_, this.2, Mon.Rep_step φ m tr e hrep⟩

/-- **Soundness of the safety check**: if the certificate passes, "always φ" holds on every execution trace of the graph. -/
theorem certOK_sound (h : certOK M φ cert = true) :
    ∀ {l tr}, Reach M l tr → Always φ tr := by
  intro l tr hr
  induction hr with
  | init _ => simp [Always]
  | eps _ _ ih => exact ih
  | @step l l' tr e hr ht ih =>
    obtain ⟨m, hm, hrep⟩ := certOK_inv h hr
    have hs := certOK_trans h hm ht
    simp [stepOK] at hs
    have hv := (Mon.Rep_step φ m tr e hrep).v_eq
    exact ⟨hv ▸ hs.1, ih⟩

/-- For pose-independent rules, a guarantee on abstract traces (poses dropped)
transfers directly to concrete traces (with actual commanded poses). -/
theorem certOK_sound_concrete (h : certOK M φ cert = true) (hpf : φ.poseFree = true)
    {tr : List Event} (habs : M.Trace (tr.map Event.forgetPose)) : Always φ tr := by
  obtain ⟨l, hr⟩ := habs
  exact (Always_forgetPose φ hpf tr).1 (certOK_sound h hr)

end

/-! ### Termination possibility (AG EF done): ranking certificates -/

/-- Some execution from location `l` reaches an end node. -/
inductive CanFinish (M : LTS) : Loc → Prop
  | done {l} : l.isDone = true → CanFinish M l
  | step {l oe l'} : (l, oe, l') ∈ M.trans → CanFinish M l' → CanFinish M l

abbrev Rank := List (Loc × Nat)

/-- Ranking certificate check: rank 0 is a final location; a location of rank k+1 can step to one of rank ≤ k. -/
def rankOK (M : LTS) (rank : Rank) : Bool :=
  rank.all fun (l, k) =>
    match k with
    | 0 => l.isDone
    | k + 1 => M.trans.any fun (a, _, b) => a == l && rank.any fun (b', j) => b' == b && decide (j ≤ k)

theorem rankOK_sound {M : LTS} {rank : Rank} (h : rankOK M rank = true) :
    ∀ n, ∀ l k, (l, k) ∈ rank → k ≤ n → CanFinish M l := by
  intro n
  induction n with
  | zero =>
    intro l k hm hk
    have hk0 : k = 0 := by omega
    subst hk0
    simp [rankOK, List.all_eq_true] at h
    have := h l 0 hm
    exact .done (by simpa using this)
  | succ n ih =>
    intro l k hm hk
    simp only [rankOK, List.all_eq_true] at h
    have hl := h (l, k) hm
    cases k with
    | zero => exact .done (by simpa using hl)
    | succ k =>
      simp [List.any_eq_true] at hl
      obtain ⟨a, oe, b, ht, ha, b', j, hb, hbb, hj⟩ := hl
      subst ha; subst hbb
      exact .step ht (ih b' j hb (by omega))

/-- **Soundness of termination possibility**: if the ranking certificate covers the reachable-set certificate (φ = tt),
every reachable state can still terminate (AG EF done). -/
theorem live_sound {M : LTS} {cert : Cert} {rank : Rank}
    (hc : certOK M .tt cert = true) (hr : rankOK M rank = true)
    (hcov : cert.all (fun lm => rank.any (fun lk => lk.1 == lm.1)) = true) :
    ∀ {l tr}, Reach M l tr → CanFinish M l := by
  intro l tr hreach
  obtain ⟨m, hm, _⟩ := certOK_inv hc hreach
  simp [List.all_eq_true, List.any_eq_true] at hcov
  obtain ⟨k, hk⟩ := hcov l m hm
  exact rankOK_sound hr k l k hk (Nat.le_refl k)

/-! ### Exhaustiveness of exit routing -/

/-- List of (subgraph, exit label) pairs with no defined target. -/
def missingRoutes (g : Graph) : List (String × String) :=
  g.subgraphs.flatMap fun sg => (sg.exits.filter fun l => (sg.routes l).isEmpty).map (sg.id, ·)

theorem missingRoutes_sound (g : Graph) (h : missingRoutes g = []) :
    ∀ sg ∈ g.subgraphs, ∀ l ∈ sg.exits, sg.routes l ≠ [] := by
  intro sg hsg l hl hnil
  have : (sg.id, l) ∈ missingRoutes g := by
    simp only [missingRoutes, List.mem_flatMap, List.mem_map, List.mem_filter]
    exact ⟨sg, hsg, l, ⟨hl, by simp [hnil]⟩, rfl⟩
  simp [h] at this

/-- Mappings for undeclared exit labels (unreachable dead edges; warning). -/
def deadRoutes (g : Graph) : List (String × String) :=
  g.subgraphs.flatMap fun sg =>
    (sg.next.filter fun (l, _) => l != "*" && !sg.exits.contains l).map fun (l, _) => (sg.id, l)

/-! ### Search (unverified; produces a certificate or a counterexample) -/

structure Adj where
  out : Std.HashMap Loc (Array (Option Event × Loc))

def Adj.build (M : LTS) : Adj :=
  ⟨M.trans.foldl (fun acc (a, oe, b) => acc.insert a ((acc.getD a #[]).push (oe, b))) {}⟩

inductive SearchResult
  | proved (cert : Cert)
  /-- Event sequence leading to the violation (oldest first). -/
  | violation (trace : List Event)
  | tooLarge (explored : Nat)

/-- Enumerate reachable (location, monitor state) pairs by breadth-first search. -/
partial def search (M : LTS) (φ : Formula) (maxStates : Nat := 100000) : SearchResult := Id.run do
  let adj := Adj.build M
  -- parent: state → (parent state, emitted event)
  let mut parent : Std.HashMap (Loc × Mon) (Option ((Loc × Mon) × Option Event)) := {}
  let mut queue : Array (Loc × Mon) := #[]
  for l in M.init do
    let s := (l, Mon.init φ)
    unless parent.contains s do
      parent := parent.insert s none
      queue := queue.push s
  let mut i := 0
  while i < queue.size do
    if queue.size > maxStates then return .tooLarge queue.size
    let s := queue[i]!
    i := i + 1
    for (oe, b) in adj.out.getD s.1 #[] do
      let m' := match oe with
        | none => s.2
        | some e => Mon.step φ s.2 e
      if let some e := oe then
        if !m'.v then
          -- reconstruct the counterexample from parent links
          let mut tr : List Event := [e]
          let mut cur := s
          let mut fuel := queue.size + 1
          while fuel > 0 do
            fuel := fuel - 1
            match parent.getD cur none with
            | none => fuel := 0
            | some (p, pe) =>
              if let some pe := pe then tr := pe :: tr
              cur := p
          return .violation tr
      let s' := (b, m')
      unless parent.contains s' do
        parent := parent.insert s' (some (s, oe))
        queue := queue.push s'
  return .proved queue.toList

/-- Assign ranks by backward BFS from final locations. -/
partial def computeRank (M : LTS) (locs : List Loc) : Rank := Id.run do
  let mut rev : Std.HashMap Loc (Array Loc) := {}
  for (a, _, b) in M.trans do
    rev := rev.insert b ((rev.getD b #[]).push a)
  let mut rank : Std.HashMap Loc Nat := {}
  let mut queue : Array Loc := #[]
  for l in locs do
    if l.isDone && !rank.contains l then
      rank := rank.insert l 0
      queue := queue.push l
  let mut i := 0
  while i < queue.size do
    let b := queue[i]!
    i := i + 1
    let k := rank.getD b 0
    for a in rev.getD b #[] do
      unless rank.contains a do
        rank := rank.insert a (k + 1)
        queue := queue.push a
  return rank.toList

end GapLean
