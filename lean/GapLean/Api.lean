/-
GapLean.Api — JSON requests/responses (for the Python bridge)

Only the verified parts (`certOK`, `rankOK`, `Mon.step`, `missingRoutes`) draw conclusions;
search (`search`, `computeRank`) is limited to producing certificates and counterexamples.
-/
import GapLean.Shield

namespace GapLean
open Lean

/-! ### Encoding / decoding -/

def ratToJson (q : Rat) : Json := .str (toString q)

def vec3ToJson (v : Vec3) : Json := .arr #[ratToJson v.x, ratToJson v.y, ratToJson v.z]

def EvKind.toString : EvKind → String
  | .enter => "enter" | .tool => "tool" | .exit => "exit" | .finish => "finish"

def eventToJson (e : Event) : Json := Id.run do
  let mut fields : List (String × Json) := [("kind", .str e.kind.toString)]
  if e.name != "" then fields := fields ++ [("name", .str e.name)]
  if e.sg != "" then fields := fields ++ [("sg", .str e.sg)]
  if e.skill != "" then fields := fields ++ [("skill", .str e.skill)]
  if e.label != "" then fields := fields ++ [("label", .str e.label)]
  if let some p := e.pose then fields := fields ++ [("pose", vec3ToJson p)]
  if !e.qty.isEmpty then fields := fields ++ [("qty", Json.mkObj (e.qty.map fun (k, v) => (k, ratToJson v)))]
  return Json.mkObj fields

def parseEvent (j : Json) : Except String Event := do
  let kind ← parseKind (← j.getObjValAs? String "kind")
  let get := fun k => (j.getObjValAs? String k).toOption.getD ""
  let pose ← match j.getObjVal? "pose" with
    | .ok .null | .error _ => pure none
    | .ok p => some <$> parseVec3 p
  let qty ← match j.getObjVal? "qty" with
    | .ok (.obj kvs) => kvs.toArray.toList.mapM fun ⟨k, v⟩ => do return (k, ← parseRat v)
    | .ok .null | .error _ => pure []
    | .ok v => throw s!"qty: expected object, got {v.compress}"
  return { kind, name := get "name", sg := get "sg", skill := get "skill", label := get "label", pose, qty }

def Loc.toString : Loc → String
  | .start => "START"
  | .top n => s!"top:{n}"
  | .pre sg n => s!"{sg}/{n}:pre"
  | .post sg n => s!"{sg}/{n}:post"
  | .exited sg l => s!"{sg}->{l}"
  | .recov e i => s!"{e}:recovery[{i}]"
  | .done e => s!"done:{e}"

def parseList {α} (j : Json) (key : String) (f : Json → Except String α) : Except String (List α) :=
  match j.getObjVal? key with
  | .ok (.arr a) => a.toList.mapM f
  | .ok .null | .error _ => .ok []
  | .ok v => .error s!"{key}: expected array, got {v.compress}"

/-- Fill in the previous commanded position step by step, as the runtime monitor does (oldest-first trace). -/
def fillPoses (es : List Event) : List Event :=
  (es.foldl (fun (acc, last) e =>
    let e' := { e with prevPose := last }
    (e' :: acc, e.pose.orElse fun _ => last)) (([] : List Event), (none : Option Vec3))).1.reverse

/-- The first position (0-based) at which the formula is violated in an oldest-first trace. -/
def firstViolation (φ : Formula) (es : List Event) : Option Nat := Id.run do
  let mut m := Mon.init φ
  let mut i := 0
  for e in fillPoses es do
    m := Mon.step φ m e
    if !m.v then return some i
    i := i + 1
  return none

/-! ### check: static verification of a graph -/

structure RuleResult where
  rule : Rule
  status : String          -- proved | violated | tooLarge | internal-error
  counterexample : List Event := []
  explored : Nat := 0

def RuleResult.json (r : RuleResult) : Json :=
  Json.mkObj [
    ("id", .str r.rule.id),
    ("ruleStatus", .str r.rule.status.toString),
    ("enforced", .bool r.rule.status.enforced),
    ("status", .str r.status),
    -- If pose-independent, the static proof soundly transfers to concrete runs (`certOK_sound_concrete`).
    -- Otherwise only literal poses are checked statically; the rest is enforced by the runtime shield.
    ("staticScope", .str (if !r.rule.static then "runtime-only"
      else if r.rule.formula.poseFree then "sound" else "partial-runtime-enforced")),
    ("explored", toJson r.explored),
    ("counterexample", .arr (r.counterexample.map eventToJson).toArray)]

def checkRule (M : LTS) (r : Rule) (maxStates : Nat) : RuleResult :=
  if !r.static then { rule := r, status := "runtime-only" } else
  match search M r.formula maxStates with
  | .proved cert =>
    -- Only report "proved" once the certificate has been confirmed by the verified checker
    if certOK M r.formula cert then { rule := r, status := "proved", explored := cert.length }
    else { rule := r, status := "internal-error", explored := cert.length }
  | .violation tr => { rule := r, status := "violated", counterexample := tr }
  | .tooLarge n => { rule := r, status := "tooLarge", explored := n }

structure LiveResult where
  status : String          -- proved | failed | tooLarge
  stuck : List Loc := []

def checkLiveness (M : LTS) (maxStates : Nat) : LiveResult :=
  match search M .tt maxStates with
  | .proved cert =>
    let locs := (cert.map (·.1)).eraseDups
    let rank := computeRank M locs
    let cov := cert.all (fun lm => rank.any (fun lk => lk.1 == lm.1))
    if certOK M .tt cert && rankOK M rank && cov then { status := "proved" }
    else { status := "failed", stuck := locs.filter fun l => !(rank.any (·.1 == l)) }
  | .violation _ => { status := "failed" }   -- cannot happen: tt is never violated
  | .tooLarge _ => { status := "tooLarge" }

def allRules (rules : List Rule) (skills : List SkillDecl) : List Rule :=
  (rules ++ skills.filterMap skillRule).filter (·.status != .retired)

def runCheck (req : Json) : Except String Json := do
  let g : Graph ← fromJson? (← req.getObjVal? "graph")
  let rules ← parseList req "rules" parseRule
  let skills ← parseList req "skills" (fromJson? (α := SkillDecl))
  let maxStates := (req.getObjValAs? Nat "maxStates").toOption.getD 100000
  let M := g.toLTS
  -- allowed_tools rules for skills absent from the graph hold trivially (no event carries that skill), so skip them
  let skills := skills.filter fun s => g.subgraphs.any (·.skill == s.name)
  let results := (allRules rules skills).map (checkRule M · maxStates)
  let missing := missingRoutes g
  let dead := deadRoutes g
  let live := checkLiveness M maxStates
  let ruleOK := results.all fun r =>
    !r.rule.status.enforced || r.status == "proved" || r.status == "runtime-only"
  let ok := ruleOK && missing.isEmpty && live.status == "proved"
  return Json.mkObj [
    ("graph", .str g.name),
    ("ok", .bool ok),
    ("rules", .arr (results.map RuleResult.json).toArray),
    ("missingRoutes", toJson (missing.map fun (a, b) => [a, b])),
    ("deadRoutes", toJson (dead.map fun (a, b) => [a, b])),
    ("liveness", Json.mkObj [("status", .str live.status),
                             ("stuck", toJson (live.stuck.map Loc.toString))])]

/-! ### eval-traces: evaluate rules on execution traces (used to find removal candidates) -/

def runEvalTraces (req : Json) : Except String Json := do
  let rules ← parseList req "rules" parseRule
  let skills ← parseList req "skills" (fromJson? (α := SkillDecl))
  let traces ← parseList req "traces" fun t => do
    let id := (t.getObjValAs? String "id").toOption.getD ""
    let evs ← parseList t "events" parseEvent
    pure (id, evs)
  let rs := allRules rules skills
  let out := traces.map fun (id, evs) =>
    let viol := rs.filterMap fun r => (firstViolation r.formula evs).map fun i =>
      Json.mkObj [("rule", .str r.id), ("index", toJson i)]
    Json.mkObj [("id", .str id), ("violations", .arr viol.toArray)]
  return Json.mkObj [("traces", .arr out.toArray)]

/-! ### rules-check: accept/reject rule candidates proposed from failures -/

def okStatus (s : String) : Bool := s == "proved" || s == "runtime-only"

def runRulesCheck (req : Json) : Except String Json := do
  let rules ← parseList req "rules" parseRule
  let skills ← parseList req "skills" (fromJson? (α := SkillDecl))
  let maxStates := (req.getObjValAs? Nat "maxStates").toOption.getD 100000
  match parseRule (← req.getObjVal? "candidate") with
  | .error e =>
    return Json.mkObj [("verdict", .str "reject"), ("wellFormed", .bool false), ("reasons", toJson [e])]
  | .ok cand =>
  let cand := { cand with status := .active }
  let graphs ← parseList req "successGraphs" (fromJson? (α := Graph))
  let succ ← parseList req "successTraces" fun t => parseList t "events" parseEvent
  let fail ← parseList req "failureTraces" fun t => parseList t "events" parseEvent
  -- (i) Does it actually reject the failure trace? (not vacuous)
  let failHits := fail.map fun es => firstViolation cand.formula es
  let rejectsAllFailures := !fail.isEmpty && failHits.all Option.isSome
  -- (ii) Does it avoid rejecting known success traces? (not overly strong)
  let succHits := succ.map fun es => firstViolation cand.formula es
  let keepsSuccess := succHits.all Option.isNone
  -- (iii) Do known success graphs still verify under existing rules + candidate? (no regression, satisfiable)
  let base := allRules rules skills |>.filter (·.status.enforced)
  let graphRes := graphs.map fun g =>
    let M := g.toLTS
    let rc := checkRule M cand maxStates
    let baseOK := base.all fun r => okStatus (checkRule M r maxStates).status
    (g.name, rc, baseOK)
  let graphsOK := graphRes.all fun (_, rc, _) => okStatus rc.status
  let satisfiable := graphs.isEmpty || graphRes.any fun (_, rc, b) => okStatus rc.status && b
  let mut reasons : List String := []
  if !rejectsAllFailures then reasons := reasons ++ ["candidate does not reject every failure trace"]
  if !keepsSuccess then reasons := reasons ++ ["candidate rejects a known-success trace"]
  if !graphsOK then reasons := reasons ++ ["candidate rejects a known-success graph"]
  if !satisfiable then reasons := reasons ++ ["no known-success graph satisfies base rules + candidate"]
  let accept := rejectsAllFailures && keepsSuccess && graphsOK && satisfiable
  return Json.mkObj [
    ("verdict", .str (if accept then "accept" else "reject")),
    ("wellFormed", .bool true),
    ("staticScope", .str (if cand.formula.poseFree then "sound" else "partial-runtime-enforced")),
    ("failureViolationIndex", toJson failHits),
    ("successViolationIndex", toJson succHits),
    ("graphs", .arr (graphRes.map fun (n, rc, b) => Json.mkObj [
        ("graph", .str n), ("candidate", rc.json), ("baseRulesOK", .bool b)]).toArray),
    ("reasons", toJson reasons)]

/-! ### monitor: runtime shield (JSON lines) -/

def handleMonitor (s : ShieldState) (req : Json) : Except String (ShieldState × Json) := do
  let op := (req.getObjValAs? String "op").toOption.getD "check"
  match op with
  | "reset" =>
    return ({ s with mons := s.rules.map (fun r => Mon.init r.formula), lastPose := none, executed := 0 },
            Json.mkObj [("ok", .bool true)])
  | "state" =>
    return (s, Json.mkObj [("executed", toJson s.executed), ("rules", toJson (s.rules.map (·.id)).toList)])
  | "judge" | "check" | "commit" =>
    let e ← parseEvent (← req.getObjVal? "event")
    let v := s.judge e
    -- check: mark as executed only when allowed (shield semantics)
    -- commit: record as an observed event regardless of the verdict (for events that cannot be blocked)
    let s' := match op with
      | "check" => if v.allow then s.commit e else s
      | "commit" => s.commit e
      | _ => s
    return (s', Json.mkObj [("allow", .bool v.allow), ("violated", toJson v.violated),
                            ("warnings", toJson v.warnings)])
  | o => throw s!"unknown op: {o}"

end GapLean
