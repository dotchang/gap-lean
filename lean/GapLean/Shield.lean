/-
GapLean.Shield — 実行時シールド

シールドは、ロボットに送られようとしているイベント（主にツール呼び出し）を
1つずつ受け取り、すべての強制ルールを満たす場合にだけ実行を許可する。
拒否されたイベントは実行されない（実行トレースに入らない）。

主定理:
* `shieldRun_safe`  : シールドを通った実行トレースは、常にすべての式を満たす。
* `monAllows_eq`    : 実装（構文木形モニタの逐次更新）の判定は、意味論での判定と一致する。
-/
import GapLean.Rules

namespace GapLean

/-- 仕様: 実行済みトレース `tr` の後にイベント `e` を実行しても、すべての式が成り立つ。 -/
def allows (φs : List Formula) (tr : List Event) (e : Event) : Bool :=
  φs.all fun φ => Sat φ (e :: tr)

/-- シールド付き実行。`acc` は実行済みトレース（新しい順）、`es` は提案イベント（古い順）。 -/
def shieldRun (φs : List Formula) : List Event → List Event → List Event
  | acc, [] => acc
  | acc, e :: es => shieldRun φs (if allows φs acc e then e :: acc else acc) es

/-- **シールドの安全性**: 実行トレースは常にすべての式を満たす（提案列が何であっても）。 -/
theorem shieldRun_safe (φs : List Formula) :
    ∀ (es acc : List Event), (∀ φ ∈ φs, Always φ acc) →
      ∀ φ ∈ φs, Always φ (shieldRun φs acc es) := by
  intro es
  induction es with
  | nil => intro acc h; simpa [shieldRun] using h
  | cons e es ih =>
    intro acc h
    simp only [shieldRun]
    split
    · rename_i ha
      apply ih
      intro φ hφ
      simp [allows, List.all_eq_true] at ha
      exact ⟨ha φ hφ, h φ hφ⟩
    · exact ih acc h

theorem shieldRun_safe_empty (φs : List Formula) (es : List Event) :
    ∀ φ ∈ φs, Always φ (shieldRun φs [] es) :=
  shieldRun_safe φs es [] (fun _ _ => trivial)

/-- 実装: 各式のモニタ状態を1ステップ進め、すべて真なら許可。 -/
def monAllows : List Formula → List Mon → Event → Bool
  | φ :: φs, m :: ms, e => (Mon.step φ m e).v && monAllows φs ms e
  | _, _, _ => true

/-- **実装の正しさ**: モニタ状態が実行済みトレースを表しているとき、実装の判定は仕様と一致する。 -/
theorem monAllows_eq (tr : List Event) (e : Event) :
    ∀ φs : List Formula, monAllows φs (φs.map fun φ => Mon.run φ tr) e = allows φs tr e := by
  intro φs
  induction φs with
  | nil => simp [monAllows, allows]
  | cons φ φs ih =>
    have h := Mon.run_v φ (e :: tr)
    simp only [Mon.run] at h
    simp only [List.map_cons, monAllows, allows, List.all_cons] at ih ⊢
    rw [h, ih]

/-- 単調性: ルールを追加したシールドが許可する行動は、元のシールドも許可する。 -/
theorem allows_mono (φs ψs : List Formula) (tr : List Event) (e : Event)
    (h : allows (φs ++ ψs) tr e = true) : allows φs tr e = true := by
  simp [allows, List.all_eq_true] at h ⊢
  exact h.1

/-! ### 実行用の状態機械（CLI の `monitor` が使う） -/

structure ShieldState where
  rules : Array Rule
  mons : Array Mon
  lastPose : Option Vec3 := none
  executed : Nat := 0

namespace ShieldState

def create (rules : List Rule) : ShieldState :=
  let rs := rules.filter (·.status != .retired) |>.toArray
  { rules := rs, mons := rs.map fun r => Mon.init r.formula }

/-- 直前の指令位置を埋める。 -/
def fill (s : ShieldState) (e : Event) : Event := { e with prevPose := s.lastPose }

structure Verdict where
  allow : Bool
  violated : List String
  warnings : List String

/-- 判定のみ（状態は更新しない）。強制ルール違反で拒否、provisional 違反は警告。 -/
def judge (s : ShieldState) (e : Event) : Verdict := Id.run do
  let e := s.fill e
  let mut violated := []
  let mut warnings := []
  for i in [0:s.rules.size] do
    let r := s.rules[i]!
    if !(Mon.step r.formula s.mons[i]! e).v then
      if r.status.enforced then violated := r.id :: violated
      else warnings := r.id :: warnings
  return { allow := violated.isEmpty, violated := violated.reverse, warnings := warnings.reverse }

/-- イベントを実行済みとして記録する。 -/
def commit (s : ShieldState) (e : Event) : ShieldState :=
  let e := s.fill e
  { s with
    mons := (s.rules.zip s.mons).map fun (r, m) => Mon.step r.formula m e
    lastPose := e.pose.orElse fun _ => s.lastPose
    executed := s.executed + 1 }

end ShieldState

end GapLean
