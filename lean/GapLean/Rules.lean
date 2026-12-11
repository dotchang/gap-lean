/-
GapLean.Rules — rules (as data) and rule sets

Rules are "data" expressible in JSON; adding a new rule requires no new proof.
A rule always means "always (G) φ", where φ is a past-time LTL formula.

Lifecycle: `core` (immutable base rules) / `active` (approved) /
`provisional` (candidates proposed from failures; warn only) / `retired` (disabled).
-/
import GapLean.Check

namespace GapLean
open Lean

inductive RuleStatus
  | core | active | provisional | retired
  deriving Repr, DecidableEq, Inhabited

def RuleStatus.ofString : String → Except String RuleStatus
  | "core" => .ok .core
  | "active" => .ok .active
  | "provisional" => .ok .provisional
  | "retired" => .ok .retired
  | s => .error s!"unknown rule status: {s}"

def RuleStatus.toString : RuleStatus → String
  | .core => "core" | .active => "active" | .provisional => "provisional" | .retired => "retired"

/-- Whether the rule is enforced (violation → error/block). -/
def RuleStatus.enforced : RuleStatus → Bool
  | .core | .active => true
  | _ => false

structure Rule where
  id : String
  description : String := ""
  status : RuleStatus := .active
  /-- If `false`, skip static checking and enforce only via the runtime shield (`"scope": "runtime"`).
  Used for properties the abstract model cannot distinguish, such as call order inside a script node. -/
  static : Bool := true
  formula : Formula
  deriving Repr, Inhabited

/-! ### JSON format of formulas

```
true | false
{"tool": "robot.close_gripper"}  {"toolPrefix": "robot."}  {"kind": "tool"}
{"sg": "grasp"}  {"skill": "grasping-with-planner"}  {"label": "failure"}  {"name": "abort"}
{"hasPose": true}  {"poseIn": {"lo": [x,y,z], "hi": [x,y,z]}}  {"stepWithin": "1/20"}
{"hasQty": "speed"}  {"qtyIn": {"name": "speed", "lo": 0, "hi": "1/2"}}   -- lo/hi are optional
{"not": φ}  {"and": [φ, ...]}  {"or": [φ, ...]}  {"implies": [φ, ψ]}
{"prev": φ}  {"since": [φ, ψ]}  {"once": φ}  {"hist": φ}
{"sinceEnter": φ}   -- φ has held at least once since entering the current subgraph
{"anyTool": ["a", "b"]}
```
-/

def sinceEnter (φ : Formula) : Formula := .since (.not (.atom (.kind .enter))) φ

def parseKind : String → Except String EvKind
  | "enter" => .ok .enter | "tool" => .ok .tool | "exit" => .ok .exit | "finish" => .ok .finish
  | s => .error s!"unknown event kind: {s}"

partial def parseFormula (j : Json) : Except String Formula := do
  match j with
  | .bool true => return .tt
  | .bool false => return Formula.ff
  | .obj kvs =>
    match kvs.toArray.toList with
    | [⟨k, v⟩] =>
      let str := fun (_ : Unit) => (v.getStr? : Except String String)
      let list := fun (_ : Unit) => do
        let a ← v.getArr?
        a.toList.mapM parseFormula
      match k with
      | "tool" => return .atom (.tool (← str ()))
      | "toolPrefix" => return .atom (.toolPrefix (← str ()))
      | "kind" => return .atom (.kind (← parseKind (← str ())))
      | "sg" => return .atom (.sg (← str ()))
      | "skill" => return .atom (.skill (← str ()))
      | "label" => return .atom (.label (← str ()))
      | "name" => return .atom (.name (← str ()))
      | "hasPose" => return .atom .hasPose
      | "poseIn" => return .atom (.poseIn (← parseBox v))
      | "stepWithin" => return .atom (.stepWithin (← parseRat v))
      | "hasQty" => return .atom (.hasQty (← str ()))
      | "qtyIn" =>
        let opt := fun (key : String) => match v.getObjVal? key with
          | .ok .null | .error _ => pure none
          | .ok r => some <$> parseRat r
        return .atom (.qtyIn (← v.getObjValAs? String "name") (← opt "lo") (← opt "hi"))
      | "anyTool" =>
        let a ← v.getArr?
        let ts ← a.toList.mapM (fun x => (x.getStr? : Except String String))
        return Formula.any (ts.map fun t => .atom (.tool t))
      | "not" => return .not (← parseFormula v)
      | "and" => return Formula.all (← list ())
      | "or" => return Formula.any (← list ())
      | "implies" => match ← list () with
        | [a, b] => return Formula.implies a b
        | _ => throw "implies expects [φ, ψ]"
      | "prev" => return .prev (← parseFormula v)
      | "since" => match ← list () with
        | [a, b] => return .since a b
        | _ => throw "since expects [φ, ψ]"
      | "once" => return Formula.once (← parseFormula v)
      | "hist" => return Formula.hist (← parseFormula v)
      | "sinceEnter" => return sinceEnter (← parseFormula v)
      | k => throw s!"unknown formula operator: {k}"
    | _ => throw s!"formula object must have exactly one key: {j.compress}"
  | _ => throw s!"bad formula: {j.compress}"

def parseRule (j : Json) : Except String Rule := do
  let id ← j.getObjValAs? String "id"
  let description := (j.getObjValAs? String "description").toOption.getD ""
  let status ← match j.getObjValAs? String "status" with
    | .ok s => RuleStatus.ofString s
    | .error _ => pure .active
  let static ← match j.getObjValAs? String "scope" with
    | .ok "runtime" => pure false
    | .ok "static" | .ok "both" | .error _ => pure true
    | .ok s => throw s!"rule {id}: unknown scope {s}"
  let formula ← (parseFormula (← j.getObjVal? "formula")).mapError (s!"rule {id}: " ++ ·)
  return { id, description, status, static, formula }

/-! ### Rules generated automatically from skill contracts

A skill's `allowed_tools` becomes the temporal rule "inside that skill's subgraphs, only declared tools are called".
It is checked statically against the graph and enforced at runtime by the shield
(which also guarantees at runtime the assumption behind the script-node abstraction). -/

def skillRule (s : SkillDecl) : Option Rule :=
  s.allowedTools.map fun ts =>
    { id := s!"skill-allowed-tools:{s.name}"
      description := s!"skill {s.name} may only call its allowed_tools"
      status := .core
      formula := Formula.implies
        (.and (.atom (.skill s.name)) (.atom (.kind .tool)))
        (Formula.any (ts.map fun t => .atom (.tool t))) }

/-! ### Monotonicity of rule sets

Acceptance is a conjunction over rules, so adding rules always shrinks the set of accepted traces
(= graphs/behaviors). Adding rules through learning never weakens existing guarantees. -/

def Accepts (rules : List Rule) (tr : List Event) : Prop :=
  ∀ r ∈ rules, r.status.enforced = true → Always r.formula tr

theorem Accepts.mono {rs rs' : List Rule} {tr : List Event}
    (h : Accepts (rs ++ rs') tr) : Accepts rs tr :=
  fun r hr he => h r (List.mem_append_left rs' hr) he

/-- A graph satisfies a rule set: every execution trace is accepted. -/
def GraphSafe (M : LTS) (rules : List Rule) : Prop :=
  ∀ tr, M.Trace tr → Accepts rules tr

theorem GraphSafe.mono {M : LTS} {rs rs' : List Rule}
    (h : GraphSafe M (rs ++ rs')) : GraphSafe M rs :=
  fun tr ht => (h tr ht).mono

/-- If the certificate of each enforced rule passes, the graph satisfies the rule set. -/
theorem graphSafe_of_certs {M : LTS} {rules : List Rule}
    (h : ∀ r ∈ rules, r.status.enforced = true → ∃ cert, certOK M r.formula cert = true) :
    GraphSafe M rules := by
  intro tr ⟨l, hr⟩ r hm he
  obtain ⟨cert, hc⟩ := h r hm he
  exact certOK_sound hc hr

end GapLean
