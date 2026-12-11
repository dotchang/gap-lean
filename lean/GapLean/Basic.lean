/-
GapLean.Basic — basic data types

Defines the "events" that robot behavior rules talk about, and rational
positions and axis-aligned boxes used for geometric constraints. Using `Rat` instead of reals
makes every comparison decidable, keeping the checker both executable and provable.
-/

namespace GapLean

/-- 3D position (rational). The Python side converts float → `fractions.Fraction` exactly before passing it. -/
structure Vec3 where
  x : Rat
  y : Rat
  z : Rat
  deriving Repr, DecidableEq, Hashable

/-- Axis-aligned box `[lo, hi]` (product of closed intervals). -/
structure Box where
  lo : Vec3
  hi : Vec3
  deriving Repr, DecidableEq, Hashable

namespace Box

/-- Spec (Prop): point `p` lies in box `b`. -/
def Mem (b : Box) (p : Vec3) : Prop :=
  b.lo.x ≤ p.x ∧ p.x ≤ b.hi.x ∧
  b.lo.y ≤ p.y ∧ p.y ≤ b.hi.y ∧
  b.lo.z ≤ p.z ∧ p.z ≤ b.hi.z

instance (b : Box) (p : Vec3) : Decidable (b.Mem p) := by
  unfold Mem; infer_instance

/-- Implementation (Bool): box membership test. -/
def contains (b : Box) (p : Vec3) : Bool := decide (b.Mem p)

/-- Soundness and completeness: the Bool test agrees with the spec. -/
theorem contains_iff (b : Box) (p : Vec3) : b.contains p = true ↔ b.Mem p := by
  simp [contains]

end Box

/-- Per-axis difference at most `d` (L∞ norm). Avoids square roots to stay decidable over rationals. -/
def withinStep (d : Rat) (p q : Vec3) : Prop :=
  p.x - q.x ≤ d ∧ q.x - p.x ≤ d ∧
  p.y - q.y ≤ d ∧ q.y - p.y ≤ d ∧
  p.z - q.z ≤ d ∧ q.z - p.z ≤ d

instance (d : Rat) (p q : Vec3) : Decidable (withinStep d p q) := by
  unfold withinStep; infer_instance

/-- Event kind.
* `enter` : entered a subgraph
* `tool`  : tool call (robot command, perception, planning, etc.)
* `exit`  : a subgraph finished with an exit label
* `finish`: the workflow reached an end node (status in `label`) -/
inductive EvKind
  | enter | tool | exit | finish
  deriving Repr, DecidableEq, Hashable, Inhabited

/-- Abstract event. In static analysis `pose`/`prevPose` are usually `none` (unknown).
In the runtime monitor they hold the actual commanded pose and the previous commanded pose. -/
structure Event where
  kind : EvKind
  /-- Tool name (`tool`) / end node name (`finish`). Empty string otherwise. -/
  name : String := ""
  /-- Current subgraph name (empty string during top-level recovery). -/
  sg : String := ""
  /-- Name of the skill owning the current subgraph. -/
  skill : String := ""
  /-- Exit label (`exit`) / final status `success`|`failure` (`finish`). -/
  label : String := ""
  /-- Commanded target position (if any). -/
  pose : Option Vec3 := none
  /-- Previously commanded target position (filled in automatically by the runtime monitor). -/
  prevPose : Option Vec3 := none
  /-- Scalar quantities in the command (speed, force, angular velocity, etc.). Names are defined by the profile. -/
  qty : List (String × Rat) := []
  deriving Repr, DecidableEq, Hashable, Inhabited

/-- Scalar quantity named `n` (first occurrence). -/
def Event.qtyOf (e : Event) (n : String) : Option Rat :=
  (e.qty.find? (·.1 == n)).map (·.2)

/-- Abstraction that drops runtime data (pose, scalar quantities): maps to the events handled by static analysis. -/
def Event.forgetPose (e : Event) : Event := { e with pose := none, prevPose := none, qty := [] }

end GapLean
