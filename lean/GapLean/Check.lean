/-
GapLean.Check — 証明書検査器（certificate checker）とその健全性

設計: 「探索は信頼しない、検査だけを信頼する」。
* `search` は普通の BFS（未検証）。到達可能な（位置, モニタ状態）の集合を
  帰納的不変条件の **証明書** として出力するか、違反トレース（反例）を返す。
* `certOK` は証明書を検査する小さな関数で、その健全性 `certOK_sound` を証明する:
    certOK M φ cert = true → グラフのすべての実行トレースで「常に φ」。
* 同様に、終了可能性（AG EF done）は順位関数の証明書 `rankOK` で検査する。

この分離により、学習で増えたルールに対しても追加の証明は不要（検査器は一度だけ証明すればよい）。
-/
import Std.Data.HashMap
import GapLean.Model

namespace GapLean

/-! ### 安全性: 帰納的不変条件の証明書 -/

abbrev Cert := List (Loc × Mon)

def stepOK (φ : Formula) (cert : Cert) (m : Mon) : Option Event × Loc → Bool
  | (none, b) => cert.contains (b, m)
  | (some e, b) => let m' := Mon.step φ m e; m'.v && cert.contains (b, m')

/-- 証明書検査: 初期状態を含み、遷移で閉じていて、すべての遷移後に φ が真。 -/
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

/-- 不変条件: 到達可能な各（位置, トレース）に対し、証明書中のモニタ状態がトレースを正しく表現する。 -/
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

/-- **安全性検査の健全性**: 証明書が通れば、グラフのすべての実行トレースで「常に φ」。 -/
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

/-- 姿勢非依存なルールについては、姿勢を捨てた抽象トレースでの保証が
具体トレース（実際の指令姿勢を含む）にそのまま移る。 -/
theorem certOK_sound_concrete (h : certOK M φ cert = true) (hpf : φ.poseFree = true)
    {tr : List Event} (habs : M.Trace (tr.map Event.forgetPose)) : Always φ tr := by
  obtain ⟨l, hr⟩ := habs
  exact (Always_forgetPose φ hpf tr).1 (certOK_sound h hr)

end

/-! ### 終了可能性（AG EF done）: 順位関数の証明書 -/

/-- 位置 `l` から、ある実行で end ノードに到達できる。 -/
inductive CanFinish (M : LTS) : Loc → Prop
  | done {l} : l.isDone = true → CanFinish M l
  | step {l oe l'} : (l, oe, l') ∈ M.trans → CanFinish M l' → CanFinish M l

abbrev Rank := List (Loc × Nat)

/-- 順位証明書の検査: 順位 0 は終了位置、順位 k+1 の位置は順位 ≤ k の位置へ遷移できる。 -/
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

/-- **終了可能性の健全性**: 到達可能集合の証明書（φ = tt）を順位証明書が覆えば、
到達可能などの状態からも終了できる（AG EF done）。 -/
theorem live_sound {M : LTS} {cert : Cert} {rank : Rank}
    (hc : certOK M .tt cert = true) (hr : rankOK M rank = true)
    (hcov : cert.all (fun lm => rank.any (fun lk => lk.1 == lm.1)) = true) :
    ∀ {l tr}, Reach M l tr → CanFinish M l := by
  intro l tr hreach
  obtain ⟨m, hm, _⟩ := certOK_inv hc hreach
  simp [List.all_eq_true, List.any_eq_true] at hcov
  obtain ⟨k, hk⟩ := hcov l m hm
  exact rankOK_sound hr k l k hk (Nat.le_refl k)

/-! ### 出口ルーティングの網羅性 -/

/-- 遷移先が定義されていない (サブグラフ, 出口ラベル) の一覧。 -/
def missingRoutes (g : Graph) : List (String × String) :=
  g.subgraphs.flatMap fun sg => (sg.exits.filter fun l => (sg.routes l).isEmpty).map (sg.id, ·)

theorem missingRoutes_sound (g : Graph) (h : missingRoutes g = []) :
    ∀ sg ∈ g.subgraphs, ∀ l ∈ sg.exits, sg.routes l ≠ [] := by
  intro sg hsg l hl hnil
  have : (sg.id, l) ∈ missingRoutes g := by
    simp only [missingRoutes, List.mem_flatMap, List.mem_map, List.mem_filter]
    exact ⟨sg, hsg, l, ⟨hl, by simp [hnil]⟩, rfl⟩
  simp [h] at this

/-- 宣言されていない出口ラベルへのマッピング（到達しない死んだ辺; 警告）。 -/
def deadRoutes (g : Graph) : List (String × String) :=
  g.subgraphs.flatMap fun sg =>
    (sg.next.filter fun (l, _) => l != "*" && !sg.exits.contains l).map fun (l, _) => (sg.id, l)

/-! ### 探索（未検証; 証明書または反例を作る） -/

structure Adj where
  out : Std.HashMap Loc (Array (Option Event × Loc))

def Adj.build (M : LTS) : Adj :=
  ⟨M.trans.foldl (fun acc (a, oe, b) => acc.insert a ((acc.getD a #[]).push (oe, b))) {}⟩

inductive SearchResult
  | proved (cert : Cert)
  /-- 違反に至るイベント列（古い順）。 -/
  | violation (trace : List Event)
  | tooLarge (explored : Nat)

/-- 幅優先探索で到達可能な（位置, モニタ状態）を列挙する。 -/
partial def search (M : LTS) (φ : Formula) (maxStates : Nat := 100000) : SearchResult := Id.run do
  let adj := Adj.build M
  -- parent: 状態 → (親状態, 発行イベント)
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
          -- 反例を親リンクから復元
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

/-- 終了位置からの逆向き BFS で順位を付ける。 -/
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
