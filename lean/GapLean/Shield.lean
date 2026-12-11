/-
GapLean.Shield — runtime shield

The shield receives the events about to be sent to the robot (mainly tool calls)
one at a time, and allows execution only if all enforced rules are satisfied.
Rejected events are not executed (they do not enter the execution trace).

Main theorems:
* `shieldRun_safe`  : an execution trace that passed the shield always satisfies every formula.
* `monAllows_eq`    : the implementation's verdict (incremental update of syntax-tree-shaped monitors) agrees with the semantic verdict.
-/
import GapLean.Rules

namespace GapLean

/-- Spec: executing event `e` after executed trace `tr` keeps every formula true. -/
def allows (φs : List Formula) (tr : List Event) (e : Event) : Bool :=
  φs.all fun φ => Sat φ (e :: tr)

/-- Shielded execution. `acc` is the executed trace (newest first), `es` the proposed events (oldest first). -/
def shieldRun (φs : List Formula) : List Event → List Event → List Event
  | acc, [] => acc
  | acc, e :: es => shieldRun φs (if allows φs acc e then e :: acc else acc) es

/-- **Shield safety**: the execution trace always satisfies every formula (whatever the proposed sequence). -/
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

/-- Implementation: advance each formula's monitor state by one step; allow if all are true. -/
def monAllows : List Formula → List Mon → Event → Bool
  | φ :: φs, m :: ms, e => (Mon.step φ m e).v && monAllows φs ms e
  | _, _, _ => true

/-- **Implementation correctness**: when the monitor states represent the executed trace, the implementation's verdict agrees with the spec. -/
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

/-- Monotonicity: any action allowed by a shield with added rules is also allowed by the original shield. -/
theorem allows_mono (φs ψs : List Formula) (tr : List Event) (e : Event)
    (h : allows (φs ++ ψs) tr e = true) : allows φs tr e = true := by
  simp [allows, List.all_eq_true] at h ⊢
  exact h.1

/-! ### Executable state machine (used by the CLI `monitor`) -/

structure ShieldState where
  rules : Array Rule
  mons : Array Mon
  lastPose : Option Vec3 := none
  executed : Nat := 0

namespace ShieldState

def create (rules : List Rule) : ShieldState :=
  let rs := rules.filter (·.status != .retired) |>.toArray
  { rules := rs, mons := rs.map fun r => Mon.init r.formula }

/-- Fill in the previous commanded position. -/
def fill (s : ShieldState) (e : Event) : Event := { e with prevPose := s.lastPose }

structure Verdict where
  allow : Bool
  violated : List String
  warnings : List String

/-- Verdict only (state is not updated). Reject on enforced-rule violation; warn on provisional violation. -/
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

/-- Record an event as executed. -/
def commit (s : ShieldState) (e : Event) : ShieldState :=
  let e := s.fill e
  { s with
    mons := (s.rules.zip s.mons).map fun (r, m) => Mon.step r.formula m e
    lastPose := e.pose.orElse fun _ => s.lastPose
    executed := s.executed + 1 }

end ShieldState

end GapLean
