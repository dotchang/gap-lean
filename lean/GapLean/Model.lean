/-
GapLean.Model — abstract model of GaP workflows and its transition-system semantics

On the Python side, `gap_lean.export` normalizes GaP's `workflow.json` into an
"abstract graph" (JSON); here we read it and convert it into a transition system `LTS`.
This conversion is the **definition of the formal semantics** of the GaP executor
(`gap/runtime/executor.py`), with the following approximations (all on the safe side = over-approximations):

* Conditional branches (routers) inside a subgraph may take any branch.
* A script node may emit any sequence (zero or more) over its declared tool set.
  The runtime shield enforces that no tool outside that set is called.
* A subgraph with `parallel = true` (including fan-out / join) runs its straight-line prefix
  (`seqPrefix`) in order, then ignores the structure of the remaining nodes, emits any sequence
  over their tool set, and leaves through any success exit.
* An exception may occur at any point inside a subgraph, leaving through the `on_error` exit.
-/
import Lean.Data.Json
import GapLean.PastLTL

namespace GapLean
open Lean

/-! ### Abstract graph (JSON input) -/

structure EndDecl where
  id : String
  status : String
  recovery : List String := []
  deriving Repr, Inhabited, FromJson, ToJson

structure NodeDecl where
  id : String
  /-- Tool node: `[tool]`. Script node: the tools it may call. noop/router: `[]`. -/
  tools : List String := []
  /-- If `true`, emits any sequence over `tools` (script node). -/
  repeatable : Bool := false
  /-- Literal commanded position (if any). Each component is a rational string of the form `"p/q"`. -/
  pose : Option (List String) := none
  /-- Literal scalar quantities `[[name, "p/q"], ...]`. -/
  qty : List (List String) := []
  deriving Repr, Inhabited, FromJson, ToJson

structure SubgraphDecl where
  id : String
  skill : String := ""
  /-- Success exit labels (`exit.success_values`). -/
  successValues : List String := []
  onError : Option String := none
  /-- Top-level targets: `(exit label, target node)`. Label `"*"` is an unconditional edge. -/
  next : List (String × String) := []
  nodes : List NodeDecl := []
  /-- Edges inside the subgraph (including every target of conditional edges). `START` is reserved. -/
  edges : List (String × String) := []
  /-- Nodes connected to `END`, and the exit label determined there. -/
  terminals : List (String × String) := []
  parallel : Bool := false
  /-- When `parallel`, the prefix of nodes always executed in order along a straight line from START
  (each a single-tool or noop node with a unique successor and a unique predecessor). -/
  seqPrefix : List String := []
  deriving Repr, Inhabited, FromJson, ToJson

structure SkillDecl where
  name : String
  allowedTools : Option (List String) := none
  deriving Repr, Inhabited, FromJson, ToJson

structure Graph where
  name : String := ""
  start : List String := []
  subgraphs : List SubgraphDecl := []
  ends : List EndDecl := []
  deriving Repr, Inhabited, FromJson, ToJson

namespace SubgraphDecl
/-- All exit labels (success values ∪ on_error). -/
def exits (sg : SubgraphDecl) : List String :=
  sg.successValues ++ sg.onError.toList
/-- Targets reachable from exit label `l`. -/
def routes (sg : SubgraphDecl) (l : String) : List String :=
  (sg.next.filter (fun p => p.1 == l || p.1 == "*")).map (·.2)
def node? (sg : SubgraphDecl) (n : String) : Option NodeDecl :=
  sg.nodes.find? (·.id == n)
def allTools (sg : SubgraphDecl) : List String :=
  (sg.nodes.flatMap (·.tools)).eraseDups
end SubgraphDecl

namespace Graph
def sg? (g : Graph) (n : String) : Option SubgraphDecl := g.subgraphs.find? (·.id == n)
def end? (g : Graph) (n : String) : Option EndDecl := g.ends.find? (·.id == n)
end Graph

/-! ### Reading rationals and vectors from JSON

Numbers are accepted as JSON numbers (decimal, converted exactly to rationals) or as strings of the form `"p/q"`. -/

def ratOfJsonNumber (n : JsonNumber) : Rat :=
  (n.mantissa : Rat) / ((10 : Rat) ^ n.exponent)

def parseRat : Json → Except String Rat
  | .num n => .ok (ratOfJsonNumber n)
  | .str s =>
    match s.splitOn "/" with
    | [a] => match Json.parse a with
      | .ok (.num n) => .ok (ratOfJsonNumber n)
      | _ => .error s!"bad rational: {s}"
    | [a, b] => match a.toInt?, b.toNat? with
      | some p, some q => if q = 0 then .error s!"zero denominator: {s}" else .ok ((p : Rat) / (q : Rat))
      | _, _ => .error s!"bad rational: {s}"
    | _ => .error s!"bad rational: {s}"
  | j => .error s!"expected rational, got {j.compress}"

def parseVec3 : Json → Except String Vec3
  | .arr #[a, b, c] => do pure ⟨← parseRat a, ← parseRat b, ← parseRat c⟩
  | j => .error s!"expected [x,y,z], got {j.compress}"

def parseBox (j : Json) : Except String Box := do
  let lo ← parseVec3 (← j.getObjVal? "lo")
  let hi ← parseVec3 (← j.getObjVal? "hi")
  pure ⟨lo, hi⟩

def NodeDecl.pose? (n : NodeDecl) : Option Vec3 :=
  match n.pose with
  | some l => (parseVec3 (.arr (l.map Json.str).toArray)).toOption
  | none => none

def NodeDecl.qty? (n : NodeDecl) : List (String × Rat) :=
  n.qty.filterMap fun
    | [k, v] => (parseRat (.str v)).toOption.map (k, ·)
    | _ => none

/-! ### Transition system -/

/-- Locations of the transition system. -/
inductive Loc
  | start
  /-- Just before executing top-level node `n` (a subgraph or an end node). -/
  | top (n : String)
  /-- Just before executing node `n` inside subgraph `sg` (including during a script loop). -/
  | pre (sg n : String)
  /-- Finished executing node `n` inside subgraph `sg`. `n = "START"` is the entry. -/
  | post (sg n : String)
  /-- Right after subgraph `sg` finished with exit label `l`. -/
  | exited (sg l : String)
  /-- After executing `i` recovery steps of end node `e`. -/
  | recov (e : String) (i : Nat)
  /-- Workflow finished (end node `e`). -/
  | done (e : String)
  deriving Repr, DecidableEq, Hashable, Inhabited

def Loc.isDone : Loc → Bool
  | .done _ => true
  | _ => false

/-- Labeled transition system. A `none` label is an internal transition that emits no event. -/
structure LTS where
  init : List Loc
  trans : List (Loc × Option Event × Loc)
  deriving Inhabited

/-- Reachability: location `l` is reachable while emitting trace `tr` (newest first). -/
inductive Reach (M : LTS) : Loc → List Event → Prop
  | init {l} : l ∈ M.init → Reach M l []
  | eps {l l' tr} : Reach M l tr → (l, none, l') ∈ M.trans → Reach M l' tr
  | step {l l' tr e} : Reach M l tr → (l, some e, l') ∈ M.trans → Reach M l' (e :: tr)

/-- Traces the workflow can produce. -/
def LTS.Trace (M : LTS) (tr : List Event) : Prop := ∃ l, Reach M l tr

/-! ### Graph → transition system -/

namespace Graph

def toolEv (sg : SubgraphDecl) (t : String) (pose : Option Vec3 := none)
    (qty : List (String × Rat) := []) : Event :=
  { kind := .tool, name := t, sg := sg.id, skill := sg.skill, pose := pose, qty := qty }

def enterEv (sg : SubgraphDecl) : Event :=
  { kind := .enter, sg := sg.id, skill := sg.skill }

def exitEv (sg : SubgraphDecl) (l : String) : Event :=
  { kind := .exit, sg := sg.id, skill := sg.skill, label := l }

/-- Recovery sequence of an end node, then finish. -/
def endTrans (e : EndDecl) : List (Loc × Option Event × Loc) :=
  let locAt (i : Nat) : Loc := if i = 0 then .top e.id else .recov e.id i
  let n := e.recovery.length
  let rec go : List String → Nat → List (Loc × Option Event × Loc)
    | [], _ => []
    | t :: ts, i => (locAt i, some { kind := .tool, name := t }, Loc.recov e.id (i + 1)) :: go ts (i + 1)
  go e.recovery 0 ++
    [(locAt n, some { kind := .finish, name := e.id, label := e.status }, .done e.id)]

/-- Transitions inside a subgraph. -/
def sgTrans (sg : SubgraphDecl) : List (Loc × Option Event × Loc) :=
  let entry : Loc := .post sg.id "START"
  let enter := (Loc.top sg.id, some (enterEv sg), entry)
  let exitTo (from_ : Loc) (l : String) := (from_, some (exitEv sg l), Loc.exited sg.id l)
  let routing := sg.exits.flatMap fun l => (sg.routes l).map fun t => (Loc.exited sg.id l, none, Loc.top t)
  if sg.parallel then
    -- Coarse model: straight-line prefix → any sequence over the remaining tool set → any success exit
    let par : Loc := .post sg.id "<parallel>"
    let pre := sg.seqPrefix.filterMap sg.node?
    let rec pchain : Loc → List NodeDecl → List (Loc × Option Event × Loc)
      | cur, [] => [(cur, none, par)]
      | cur, n :: ns =>
        let nxt := Loc.post sg.id n.id
        (match n.tools with
          | [t] => (cur, some (toolEv sg t n.pose? n.qty?), nxt)
          | _ => (cur, none, nxt)) :: pchain nxt ns
    let rest := sg.nodes.filter fun n => !sg.seqPrefix.contains n.id
    let restTools := (rest.flatMap (·.tools)).eraseDups
    let loops := restTools.map fun t => (par, some (toolEv sg t), par)
    let errT := match sg.onError with
      | some l => (entry :: par :: pre.map fun n => Loc.post sg.id n.id).map fun loc => exitTo loc l
      | none => []
    enter :: pchain entry pre ++ loops ++ sg.successValues.map (exitTo par) ++ errT ++ routing
  else
    let nodeT := sg.nodes.flatMap fun n =>
      if n.repeatable then
        (Loc.pre sg.id n.id, none, Loc.post sg.id n.id) ::
          n.tools.map fun t => (Loc.pre sg.id n.id, some (toolEv sg t), Loc.pre sg.id n.id)
      else match n.tools with
        | [] => [(Loc.pre sg.id n.id, none, Loc.post sg.id n.id)]
        | ts =>
          -- A tool node usually has one tool. If several, emit them in order as a sequence.
          let rec chain : List String → Nat → List (Loc × Option Event × Loc)
            | [], _ => []
            | [t], i => [(if i = 0 then Loc.pre sg.id n.id else Loc.recov s!"{sg.id}/{n.id}" i,
                          some (toolEv sg t n.pose? n.qty?), Loc.post sg.id n.id)]
            | t :: ts, i => (if i = 0 then Loc.pre sg.id n.id else Loc.recov s!"{sg.id}/{n.id}" i,
                          some (toolEv sg t n.pose? n.qty?), Loc.recov s!"{sg.id}/{n.id}" (i + 1)) :: chain ts (i + 1)
          chain ts 0
    let edgeT := sg.edges.filterMap fun (a, b) =>
      if b == "END" then none else some (Loc.post sg.id a, none, Loc.pre sg.id b)
    let termT := sg.terminals.map fun (n, l) => exitTo (Loc.post sg.id n) l
    let errLocs : List Loc := entry :: sg.nodes.flatMap fun n => [Loc.pre sg.id n.id, Loc.post sg.id n.id]
    let errT := match sg.onError with
      | some l => errLocs.map fun loc => exitTo loc l
      | none => []
    enter :: nodeT ++ edgeT ++ termT ++ errT ++ routing

/-- **Formal semantics**: the transition system of an abstract graph. -/
def toLTS (g : Graph) : LTS where
  init := [.start]
  trans :=
    g.start.map (fun t => (Loc.start, none, Loc.top t)) ++
    g.subgraphs.flatMap sgTrans ++
    g.ends.flatMap endTrans

end Graph

end GapLean
