/-
GapLean.PastLTL — past-time LTL over finite traces

Robot behavior rules (safety) are written as "always (G) φ", where φ is a past-time
LTL formula. Using past time means that
  * the semantics `Sat` depends only on "the events so far" (causal),
  * the incremental monitor `Mon.step` evaluates it keeping only O(|φ|) state,
  * the same `step` serves both static analysis (product with the graph) and the runtime monitor.

Main theorem `Mon.run_v`: the monitor output agrees with the semantics `Sat`.
-/
import GapLean.Basic

namespace GapLean

/-- Atomic propositions (predicates on a single event). -/
inductive Atom
  | kind (k : EvKind)
  | tool (name : String)
  | toolPrefix (p : String)
  | sg (name : String)
  | skill (name : String)
  | label (l : String)
  | name (n : String)
  | hasPose
  | poseIn (b : Box)
  /-- The commanded position is within `d` per axis of the previous commanded position (true if either is unknown). -/
  | stepWithin (d : Rat)
  /-- The command contains scalar quantity `n`. -/
  | hasQty (n : String)
  /-- Scalar quantity `n` lies in `[lo, hi]` (a `none` bound is unbounded). False if the quantity is absent. -/
  | qtyIn (n : String) (lo hi : Option Rat)
  deriving Repr, DecidableEq, Hashable, Inhabited

namespace Atom

def eval : Atom → Event → Bool
  | kind k, e => e.kind == k
  | tool n, e => e.kind == .tool && e.name == n
  | toolPrefix p, e => e.kind == .tool && p.isPrefixOf e.name
  | sg n, e => e.sg == n
  | skill n, e => e.skill == n
  | label l, e => e.label == l
  | name n, e => e.name == n
  | hasPose, e => e.pose.isSome
  | poseIn b, e => match e.pose with
    | some p => b.contains p
    | none => false
  | stepWithin d, e => match e.pose, e.prevPose with
    | some p, some q => decide (withinStep d p q)
    | _, _ => true
  | hasQty n, e => (e.qtyOf n).isSome
  | qtyIn n lo hi, e => match e.qtyOf n with
    | some v => lo.all (· ≤ v) && hi.all (v ≤ ·)
    | none => false

/-- Atomic propositions independent of runtime data (pose, scalar quantities); handled exactly by static analysis. -/
def poseFree : Atom → Bool
  | hasPose | poseIn _ | stepWithin _ | hasQty _ | qtyIn .. => false
  | _ => true

theorem eval_forgetPose (a : Atom) (h : a.poseFree = true) (e : Event) :
    a.eval e.forgetPose = a.eval e := by
  cases a <;> simp_all [poseFree, eval, Event.forgetPose]

end Atom

/-- Past-time LTL formulas. `once`/`hist`/`implies` etc. are defined as derived forms. -/
inductive Formula
  | tt
  | atom (a : Atom)
  | not (φ : Formula)
  | and (φ ψ : Formula)
  /-- φ at the previous position (false at the first position). -/
  | prev (φ : Formula)
  /-- φ S ψ : ψ held at some past position (including now), and φ has held ever since. -/
  | since (φ ψ : Formula)
  deriving Repr, DecidableEq, Hashable, Inhabited

namespace Formula

def ff : Formula := .not .tt
def or (φ ψ : Formula) : Formula := .not (.and (.not φ) (.not ψ))
def implies (φ ψ : Formula) : Formula := .or (.not φ) ψ
/-- φ at some past position (including now). -/
def once (φ : Formula) : Formula := .since .tt φ
/-- φ at every past position (including now). -/
def hist (φ : Formula) : Formula := .not (once (.not φ))
def all : List Formula → Formula
  | [] => .tt
  | [φ] => φ
  | φ :: φs => .and φ (all φs)
def any : List Formula → Formula
  | [] => ff
  | [φ] => φ
  | φ :: φs => .or φ (any φs)

/-- Whether every atomic proposition is pose-independent. -/
def poseFree : Formula → Bool
  | tt => true
  | atom a => a.poseFree
  | not φ => φ.poseFree
  | and φ ψ => φ.poseFree && ψ.poseFree
  | prev φ => φ.poseFree
  | since φ ψ => φ.poseFree && ψ.poseFree

/-- List of atomic propositions occurring in the formula. -/
def atoms : Formula → List Atom
  | tt => []
  | atom a => [a]
  | not φ | prev φ => φ.atoms
  | and φ ψ | since φ ψ => φ.atoms ++ ψ.atoms

end Formula

/-! ### Semantics

A trace is a list with the **newest event first** (in `e :: tr`, `e` is the current event).
On the empty trace every formula is false (convention: "the value at position -1 is false"). -/

/-- Semantics: formula `φ` holds at the current position of trace `tr`. -/
def Sat : Formula → List Event → Bool
  | _, [] => false
  | .tt, _ :: _ => true
  | .atom a, e :: _ => a.eval e
  | .not φ, e :: tr => !(Sat φ (e :: tr))
  | .and φ ψ, e :: tr => Sat φ (e :: tr) && Sat ψ (e :: tr)
  | .prev φ, _ :: tr => Sat φ tr
  | .since φ ψ, e :: tr => Sat ψ (e :: tr) || (Sat φ (e :: tr) && Sat (.since φ ψ) tr)
termination_by φ tr => (tr.length, sizeOf φ)

/-- "Always φ": φ holds on every nonempty prefix of the trace. -/
def Always (φ : Formula) : List Event → Prop
  | [] => True
  | e :: tr => Sat φ (e :: tr) = true ∧ Always φ tr

/-- A pose-independent formula keeps its truth value when poses are dropped (key to static-analysis soundness). -/
theorem Sat_forgetPose (φ : Formula) (h : φ.poseFree = true) :
    ∀ tr : List Event, Sat φ (tr.map Event.forgetPose) = Sat φ tr := by
  intro tr
  induction tr generalizing φ with
  | nil => cases φ <;> simp [Sat]
  | cons e tr ih =>
    induction φ with
    | tt => simp [Sat]
    | atom a => simp [Sat, Atom.eval_forgetPose a (by simpa [Formula.poseFree] using h)]
    | not φ ihφ =>
      simp only [List.map_cons] at ihφ ⊢
      simp [Sat, ihφ (by simpa [Formula.poseFree] using h)]
    | and φ ψ ihφ ihψ =>
      simp [Formula.poseFree] at h
      simp only [List.map_cons] at ihφ ihψ ⊢
      simp [Sat, ihφ h.1, ihψ h.2]
    | prev φ _ =>
      simp [Sat, ih φ (by simpa [Formula.poseFree] using h)]
    | since φ ψ ihφ ihψ =>
      have h' := h
      simp [Formula.poseFree] at h
      simp only [List.map_cons] at ihφ ihψ ⊢
      simp [Sat, ihφ h.1, ihψ h.2, ih (.since φ ψ) h']

theorem Always_forgetPose (φ : Formula) (h : φ.poseFree = true) :
    ∀ tr : List Event, Always φ (tr.map Event.forgetPose) ↔ Always φ tr := by
  intro tr
  induction tr with
  | nil => simp [Always]
  | cons e tr ih =>
    have := Sat_forgetPose φ h (e :: tr)
    simp only [List.map_cons] at this ⊢
    simp [Always, this, ih]

/-! ### Incremental monitor

`Mon` has the same shape as the formula's syntax tree; each node stores "the value of
that subformula at the most recent position". -/

inductive Mon
  | leaf (v : Bool)
  | un (v : Bool) (c : Mon)
  | bin (v : Bool) (a b : Mon)
  deriving Repr, DecidableEq, Hashable, Inhabited

namespace Mon

def v : Mon → Bool
  | leaf v | un v _ | bin v _ _ => v

/-- Initial state (empty trace): everything false. -/
def init : Formula → Mon
  | .tt | .atom _ => leaf false
  | .not φ | .prev φ => un false (init φ)
  | .and φ ψ | .since φ ψ => bin false (init φ) (init ψ)

/-- Update for one event. -/
def step : Formula → Mon → Event → Mon
  | .tt, _, _ => leaf true
  | .atom a, _, e => leaf (a.eval e)
  | .not φ, un _ c, e => let c' := step φ c e; un (!c'.v) c'
  | .and φ ψ, bin _ a b, e =>
    let a' := step φ a e; let b' := step ψ b e; bin (a'.v && b'.v) a' b'
  | .prev φ, un _ c, e => let c' := step φ c e; un c.v c'
  | .since φ ψ, bin v a b, e =>
    let a' := step φ a e; let b' := step ψ b e; bin (b'.v || (a'.v && v)) a' b'
  | _, m, _ => m

/-- Feed in a whole trace (newest first). -/
def run (φ : Formula) : List Event → Mon
  | [] => init φ
  | e :: tr => step φ (run φ tr) e

/-- Representation invariant: `m` has the same shape as `φ`, and each node's value agrees with the semantics on `tr`. -/
def Rep : Formula → Mon → List Event → Prop
  | .tt, leaf v, tr => v = Sat .tt tr
  | .atom a, leaf v, tr => v = Sat (.atom a) tr
  | .not φ, un v c, tr => v = Sat (.not φ) tr ∧ Rep φ c tr
  | .and φ ψ, bin v a b, tr => v = Sat (.and φ ψ) tr ∧ Rep φ a tr ∧ Rep ψ b tr
  | .prev φ, un v c, tr => v = Sat (.prev φ) tr ∧ Rep φ c tr
  | .since φ ψ, bin v a b, tr => v = Sat (.since φ ψ) tr ∧ Rep φ a tr ∧ Rep ψ b tr
  | _, _, _ => False

theorem Rep.v_eq {φ m tr} (h : Rep φ m tr) : m.v = Sat φ tr := by
  cases φ <;> cases m <;> simp_all [Rep, v]

theorem Rep_init (φ : Formula) : Rep φ (init φ) [] := by
  induction φ <;> simp_all [Rep, init, Sat]

theorem Rep_step (φ : Formula) :
    ∀ (m : Mon) (tr : List Event) (e : Event), Rep φ m tr → Rep φ (step φ m e) (e :: tr) := by
  induction φ with
  | tt => intro m tr e _; simp [Rep, step, Sat]
  | atom a => intro m tr e _; simp [Rep, step, Sat]
  | not φ ih =>
    intro m tr e h
    cases m <;> simp [Rep] at h
    case un v c =>
      have hc := ih c tr e h.2
      simp [Rep, step, Sat, hc, hc.v_eq]
  | and φ ψ ihφ ihψ =>
    intro m tr e h
    cases m <;> simp [Rep] at h
    case bin v a b =>
      have ha := ihφ a tr e h.2.1
      have hb := ihψ b tr e h.2.2
      simp [Rep, step, Sat, ha, hb, ha.v_eq, hb.v_eq]
  | prev φ ih =>
    intro m tr e h
    cases m <;> simp [Rep] at h
    case un v c =>
      have hc := ih c tr e h.2
      have hv := (show Rep φ c tr from h.2).v_eq
      simp [Rep, step, Sat, hc, hv]
  | since φ ψ ihφ ihψ =>
    intro m tr e h
    cases m <;> simp [Rep] at h
    case bin v a b =>
      have ha := ihφ a tr e h.2.1
      have hb := ihψ b tr e h.2.2
      refine ⟨?_, ha, hb⟩
      rw [ha.v_eq, hb.v_eq, h.1]
      conv => rhs; unfold Sat

theorem Rep_run (φ : Formula) : ∀ tr, Rep φ (run φ tr) tr := by
  intro tr
  induction tr with
  | nil => exact Rep_init φ
  | cons e tr ih => exact Rep_step φ _ tr e ih

/-- **Monitor correctness**: the incremental monitor output agrees with the semantics. -/
theorem run_v (φ : Formula) (tr : List Event) : (run φ tr).v = Sat φ tr :=
  (Rep_run φ tr).v_eq

end Mon

end GapLean
