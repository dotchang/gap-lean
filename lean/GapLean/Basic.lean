/-
GapLean.Basic — 基本データ型

ロボット行動ルールの対象となる「イベント」と、幾何制約に使う有理数の
位置・軸平行ボックスを定義する。実数ではなく `Rat` を使うことで、
すべての比較が決定可能になり、検査器を実行可能かつ証明可能に保てる。
-/

namespace GapLean

/-- 3次元位置（有理数）。Python 側で float → `fractions.Fraction` に正確変換して渡す。 -/
structure Vec3 where
  x : Rat
  y : Rat
  z : Rat
  deriving Repr, DecidableEq, Hashable

/-- 軸平行ボックス `[lo, hi]`（閉区間の直積）。 -/
structure Box where
  lo : Vec3
  hi : Vec3
  deriving Repr, DecidableEq, Hashable

namespace Box

/-- 仕様（Prop）: 点 `p` がボックス `b` に含まれる。 -/
def Mem (b : Box) (p : Vec3) : Prop :=
  b.lo.x ≤ p.x ∧ p.x ≤ b.hi.x ∧
  b.lo.y ≤ p.y ∧ p.y ≤ b.hi.y ∧
  b.lo.z ≤ p.z ∧ p.z ≤ b.hi.z

instance (b : Box) (p : Vec3) : Decidable (b.Mem p) := by
  unfold Mem; infer_instance

/-- 実装（Bool）: ボックス包含判定。 -/
def contains (b : Box) (p : Vec3) : Bool := decide (b.Mem p)

/-- 健全性かつ完全性: Bool 判定は仕様と一致する。 -/
theorem contains_iff (b : Box) (p : Vec3) : b.contains p = true ↔ b.Mem p := by
  simp [contains]

end Box

/-- 軸ごとの差の上限 `d` 以内（L∞ ノルム）。平方根を避けて有理数で決定可能に保つ。 -/
def withinStep (d : Rat) (p q : Vec3) : Prop :=
  p.x - q.x ≤ d ∧ q.x - p.x ≤ d ∧
  p.y - q.y ≤ d ∧ q.y - p.y ≤ d ∧
  p.z - q.z ≤ d ∧ q.z - p.z ≤ d

instance (d : Rat) (p q : Vec3) : Decidable (withinStep d p q) := by
  unfold withinStep; infer_instance

/-- イベント種別。
* `enter` : サブグラフに入った
* `tool`  : ツール呼び出し（ロボット指令・知覚・計画など）
* `exit`  : サブグラフが出口ラベル付きで終了した
* `finish`: ワークフローが end ノードに到達した（`label` に status） -/
inductive EvKind
  | enter | tool | exit | finish
  deriving Repr, DecidableEq, Hashable, Inhabited

/-- 抽象イベント。静的解析では `pose`/`prevPose` は通常 `none`（不明）。
実行時モニタでは実際の指令姿勢と直前の指令姿勢が入る。 -/
structure Event where
  kind : EvKind
  /-- ツール名（`tool`）/ end ノード名（`finish`）。それ以外は空文字列。 -/
  name : String := ""
  /-- 現在のサブグラフ名（トップレベルの recovery 中は空文字列）。 -/
  sg : String := ""
  /-- 現在のサブグラフを所有するスキル名。 -/
  skill : String := ""
  /-- 出口ラベル（`exit`）/ 終了ステータス `success`|`failure`（`finish`）。 -/
  label : String := ""
  /-- 指令された目標位置（あれば）。 -/
  pose : Option Vec3 := none
  /-- 直前に指令された目標位置（実行時モニタが自動で埋める）。 -/
  prevPose : Option Vec3 := none
  /-- 指令に含まれるスカラー量（速度・力・角速度など）。名前はプロファイルが決める。 -/
  qty : List (String × Rat) := []
  deriving Repr, DecidableEq, Hashable, Inhabited

/-- 名前 `n` のスカラー量（最初に現れたもの）。 -/
def Event.qtyOf (e : Event) (n : String) : Option Rat :=
  (e.qty.find? (·.1 == n)).map (·.2)

/-- 実行時データ（姿勢・スカラー量）を捨てる抽象化（静的解析で扱うイベントへの写像）。 -/
def Event.forgetPose (e : Event) : Event := { e with pose := none, prevPose := none, qty := [] }

end GapLean
