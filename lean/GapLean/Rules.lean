/-
GapLean.Rules — ルール（データ）とルール集合

ルールは JSON で表せる「データ」であり、新しいルールを足しても新しい証明は不要。
ルールの意味は常に「常に（G）φ」で、φ は過去時制 LTL 式。

ライフサイクル: `core`（不変の基本ルール）/ `active`（承認済み）/
`provisional`（失敗から提案された候補; 警告のみ）/ `retired`（無効）。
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

/-- 強制する（違反でエラー/ブロック）ルールか。 -/
def RuleStatus.enforced : RuleStatus → Bool
  | .core | .active => true
  | _ => false

structure Rule where
  id : String
  description : String := ""
  status : RuleStatus := .active
  /-- `false` なら静的検査をせず実行時シールドだけで強制する（`"scope": "runtime"`）。
  script ノード内部の呼び出し順序のように、抽象モデルでは区別できない性質に使う。 -/
  static : Bool := true
  formula : Formula
  deriving Repr, Inhabited

/-! ### 式の JSON 形式

```
true | false
{"tool": "robot.close_gripper"}  {"toolPrefix": "robot."}  {"kind": "tool"}
{"sg": "grasp"}  {"skill": "grasping-with-planner"}  {"label": "failure"}  {"name": "abort"}
{"hasPose": true}  {"poseIn": {"lo": [x,y,z], "hi": [x,y,z]}}  {"stepWithin": "1/20"}
{"hasQty": "speed"}  {"qtyIn": {"name": "speed", "lo": 0, "hi": "1/2"}}   -- lo/hi は省略可
{"not": φ}  {"and": [φ, ...]}  {"or": [φ, ...]}  {"implies": [φ, ψ]}
{"prev": φ}  {"since": [φ, ψ]}  {"once": φ}  {"hist": φ}
{"sinceEnter": φ}   -- 現在のサブグラフに入って以降に φ が一度は成り立った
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

/-! ### スキル契約から自動生成されるルール

スキルの `allowed_tools` は「そのスキルのサブグラフ内では宣言されたツールしか呼ばない」
という時相ルールに変換する。これは静的にはグラフで検査され、実行時にはシールドが強制する
（script ノードの抽象化の前提を実行時に保証する役割も持つ）。 -/

def skillRule (s : SkillDecl) : Option Rule :=
  s.allowedTools.map fun ts =>
    { id := s!"skill-allowed-tools:{s.name}"
      description := s!"skill {s.name} may only call its allowed_tools"
      status := .core
      formula := Formula.implies
        (.and (.atom (.skill s.name)) (.atom (.kind .tool)))
        (Formula.any (ts.map fun t => .atom (.tool t))) }

/-! ### ルール集合の単調性

受理条件はルールごとの連言なので、ルールを足すと受理されるトレース（＝グラフ・行動）の
集合は必ず縮む。学習でルールを追加しても既存の保証は弱まらない。 -/

def Accepts (rules : List Rule) (tr : List Event) : Prop :=
  ∀ r ∈ rules, r.status.enforced = true → Always r.formula tr

theorem Accepts.mono {rs rs' : List Rule} {tr : List Event}
    (h : Accepts (rs ++ rs') tr) : Accepts rs tr :=
  fun r hr he => h r (List.mem_append_left rs' hr) he

/-- グラフがルール集合を満たす: すべての実行トレースが受理される。 -/
def GraphSafe (M : LTS) (rules : List Rule) : Prop :=
  ∀ tr, M.Trace tr → Accepts rules tr

theorem GraphSafe.mono {M : LTS} {rs rs' : List Rule}
    (h : GraphSafe M (rs ++ rs')) : GraphSafe M rs :=
  fun tr ht => (h tr ht).mono

/-- 各強制ルールの証明書が通れば、グラフはルール集合を満たす。 -/
theorem graphSafe_of_certs {M : LTS} {rules : List Rule}
    (h : ∀ r ∈ rules, r.status.enforced = true → ∃ cert, certOK M r.formula cert = true) :
    GraphSafe M rules := by
  intro tr ⟨l, hr⟩ r hm he
  obtain ⟨cert, hc⟩ := h r hm he
  exact certOK_sound hc hr

end GapLean
