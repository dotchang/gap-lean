/-
Executable tests for GapLean (run: `lake exe gaplean-test`).
The theorems already guarantee the checker's soundness; these tests exercise
the *compiled* code paths (JSON parsing, search, certificate check, monitor).
-/
import GapLean

open Lean GapLean

def mkSg (id skill : String) (tools : List String) (succ : String) (next : List (String × String))
    (onError : Option String := some "failed") : SubgraphDecl :=
  { id, skill, successValues := [succ], onError, next,
    nodes := (tools.zipIdx.map fun (t, i) => ({ id := s!"n{i}", tools := [t] } : NodeDecl)) ++
             [{ id := succ, tools := [] }],
    edges := (("START", "n0") :: (List.range (tools.length - 1)).map fun i => (s!"n{i}", s!"n{i+1}")) ++
             [(s!"n{tools.length - 1}", succ), (succ, "END")],
    terminals := [(succ, succ)] }

/-- perceive → grasp → done / abort -/
def toy (graspTools : List String) (abortRecovery : List String) (graspNext : List (String × String)) : Graph :=
  { name := "toy", start := ["perceive"],
    subgraphs := [
      mkSg "perceive" "perceiving-objects" ["robot.get_observation"] "found" [("found", "grasp"), ("failed", "abort")],
      mkSg "grasp" "grasping" graspTools "grasped" graspNext ],
    ends := [{ id := "done", status := "success" }, { id := "abort", status := "failure", recovery := abortRecovery }] }

def ruleJ (s : String) : Rule :=
  match Json.parse s >>= parseRule with
  | .ok r => r
  | .error e => panic! e

def releaseRule := ruleJ r#"{"id":"release","formula":{"implies":[{"and":[{"kind":"finish"},{"label":"failure"}]},
  {"since":[{"not":{"kind":"exit"}},{"tool":"robot.open_gripper"}]}]}}"#
def openBeforeClose := ruleJ r#"{"id":"open-before-close","formula":{"implies":[{"tool":"robot.close_gripper"},
  {"sinceEnter":{"tool":"robot.open_gripper"}}]}}"#

def okGraph := toy ["robot.open_gripper", "robot.go_to_pose", "robot.close_gripper"] ["robot.open_gripper"]
  [("grasped", "done"), ("failed", "abort")]

structure Counter where
  pass : Nat := 0
  fail : Nat := 0

def expect (c : IO.Ref Counter) (name : String) (b : Bool) : IO Unit := do
  if b then c.modify fun s => { s with pass := s.pass + 1 }
  else
    c.modify fun s => { s with fail := s.fail + 1 }
    IO.eprintln s!"FAIL: {name}"

def status (g : Graph) (r : Rule) : String := (checkRule g.toLTS r 10000).status

/-- All traces of length ≤ n over an alphabet (newest first). -/
def traces (alpha : List Event) : Nat → List (List Event)
  | 0 => [[]]
  | n + 1 => [] :: (traces alpha n).flatMap fun tr => alpha.map (· :: tr)

def main : IO UInt32 := do
  let c ← IO.mkRef ({} : Counter)
  -- static checks
  expect c "ok graph satisfies release rule" (status okGraph releaseRule == "proved")
  expect c "ok graph satisfies open-before-close" (status okGraph openBeforeClose == "proved")
  let noRecovery := toy ["robot.open_gripper", "robot.close_gripper"] [] [("grasped", "done"), ("failed", "abort")]
  expect c "missing recovery violates release" (status noRecovery releaseRule == "violated")
  let closeFirst := toy ["robot.close_gripper", "robot.open_gripper"] ["robot.open_gripper"] [("grasped", "done"), ("failed", "abort")]
  expect c "close before open violates" (status closeFirst openBeforeClose == "violated")
  -- exhaustiveness and liveness
  let missing := toy ["robot.open_gripper"] ["robot.open_gripper"] [("grasped", "done")]
  expect c "missing route detected" (missingRoutes missing == [("grasp", "failed")])
  expect c "ok graph has no missing routes" (missingRoutes okGraph == [])
  expect c "ok graph liveness" ((checkLiveness okGraph.toLTS 10000).status == "proved")
  let stuck := toy ["robot.open_gripper"] [] [("grasped", "grasp"), ("failed", "grasp")]
  expect c "self-looping graph fails liveness" ((checkLiveness stuck.toLTS 10000).status == "failed")
  -- counterexample is a real trace of the model ending in a violation
  match search noRecovery.toLTS releaseRule.formula with
  | .violation tr =>
    expect c "counterexample violates the rule" (firstViolation releaseRule.formula tr == some (tr.length - 1))
  | _ => expect c "search found a violation" false
  -- monitor = semantics on all short traces (compiled code agrees with the proved model)
  let alpha : List Event := [
    { kind := .enter, sg := "g" },
    { kind := .tool, name := "robot.open_gripper", sg := "g" },
    { kind := .tool, name := "robot.close_gripper", sg := "g" },
    { kind := .finish, label := "failure" }]
  let fs := [releaseRule.formula, openBeforeClose.formula,
             Formula.hist (.atom (.kind .tool)), .prev (.atom (.tool "robot.open_gripper"))]
  let mut agree := true
  for φ in fs do
    for tr in traces alpha 5 do
      if (Mon.run φ tr).v != Sat φ tr then agree := false
  expect c "Mon.run agrees with Sat on all traces of length ≤ 5" agree
  -- geometry with exact rationals
  let box : Box := ⟨⟨-1, -1, 0⟩, ⟨1, 1, 3/2⟩⟩
  expect c "box contains" (box.contains ⟨1/2, 0, 3/2⟩)
  expect c "box excludes" (!box.contains ⟨1/2, 0, 3/2 + 1/1000000⟩)
  let r := (parseRat (.str "3/5")).toOption
  expect c "parse rational" (r == some (3/5 : Rat))
  let s ← c.get
  IO.println s!"{s.pass} passed, {s.fail} failed"
  return if s.fail == 0 then 0 else 1
