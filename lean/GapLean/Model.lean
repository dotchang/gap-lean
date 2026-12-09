/-
GapLean.Model — GaP ワークフローの抽象モデルとその遷移系意味論

Python 側の `gap_lean.export` が GaP の `workflow.json` を正規化した
「抽象グラフ」(JSON) を作り、ここでそれを読み込んで遷移系 `LTS` に変換する。
この変換は GaP 実行器（`gap/runtime/executor.py`）の振る舞いの
**形式的意味論の定義**であり、以下の近似を採る（いずれも安全側＝過大近似）:

* サブグラフ内の条件分岐（router）はすべての分岐を取り得るとする。
* script ノードは、宣言されたツール集合上の任意の列（0回以上）を発行するとする。
  集合の外のツールを呼ばないことは実行時シールドが強制する。
* `parallel = true` のサブグラフ（fan-out / join を含む）は、一本道の先頭ノード列
  （`seqPrefix`）を順に実行した後、残りのノードの構造は無視して、それらのツール集合上の
  任意の列を発行してから任意の成功出口で抜けるとする。
* サブグラフ内のどの時点でも例外が起こり得て、`on_error` 出口で抜けるとする。
-/
import Lean.Data.Json
import GapLean.PastLTL

namespace GapLean
open Lean

/-! ### 抽象グラフ（JSON 入力） -/

structure EndDecl where
  id : String
  status : String
  recovery : List String := []
  deriving Repr, Inhabited, FromJson, ToJson

structure NodeDecl where
  id : String
  /-- ツールノード: `[tool]`。script ノード: 呼び得るツール集合。noop/router: `[]`。 -/
  tools : List String := []
  /-- `true` なら `tools` 上の任意の列を発行する（script ノード）。 -/
  repeatable : Bool := false
  /-- リテラルで与えられた指令位置（あれば）。各成分は `"p/q"` 形式の有理数文字列。 -/
  pose : Option (List String) := none
  /-- リテラルで与えられたスカラー量 `[[名前, "p/q"], ...]`。 -/
  qty : List (List String) := []
  deriving Repr, Inhabited, FromJson, ToJson

structure SubgraphDecl where
  id : String
  skill : String := ""
  /-- 成功出口ラベル（`exit.success_values`）。 -/
  successValues : List String := []
  onError : Option String := none
  /-- トップレベルの遷移先: `(出口ラベル, 遷移先ノード)`。ラベル `"*"` は無条件辺。 -/
  next : List (String × String) := []
  nodes : List NodeDecl := []
  /-- サブグラフ内の辺（条件辺のすべての行き先を含む）。`START` は予約名。 -/
  edges : List (String × String) := []
  /-- `END` へ繋がるノードと、そこで決まる出口ラベル。 -/
  terminals : List (String × String) := []
  parallel : Bool := false
  /-- `parallel` のとき、START から一本道で必ず順に実行される先頭ノード列
  （各ノードは唯一の後続・唯一の先行を持つ単一ツール or noop ノード）。 -/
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
/-- 出口ラベルの全体（成功値 ∪ on_error）。 -/
def exits (sg : SubgraphDecl) : List String :=
  sg.successValues ++ sg.onError.toList
/-- 出口ラベル `l` から遷移できる先。 -/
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

/-! ### 有理数・ベクトルの JSON 読み込み

数値は JSON 数値（10進、正確に有理数化）または `"p/q"` 形式の文字列で受け付ける。 -/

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

/-! ### 遷移系 -/

/-- 遷移系の位置。 -/
inductive Loc
  | start
  /-- トップレベルノード `n`（サブグラフ or end）を実行する直前。 -/
  | top (n : String)
  /-- サブグラフ `sg` 内のノード `n` を実行する直前（script のループ中も含む）。 -/
  | pre (sg n : String)
  /-- サブグラフ `sg` 内のノード `n` を実行し終えた。`n = "START"` は入口。 -/
  | post (sg n : String)
  /-- サブグラフ `sg` が出口ラベル `l` で終了した直後。 -/
  | exited (sg l : String)
  /-- end ノード `e` の recovery を `i` 個実行した後。 -/
  | recov (e : String) (i : Nat)
  /-- ワークフロー終了（end ノード `e`）。 -/
  | done (e : String)
  deriving Repr, DecidableEq, Hashable, Inhabited

def Loc.isDone : Loc → Bool
  | .done _ => true
  | _ => false

/-- ラベル付き遷移系。`none` ラベルはイベントを発行しない内部遷移。 -/
structure LTS where
  init : List Loc
  trans : List (Loc × Option Event × Loc)
  deriving Inhabited

/-- 到達可能性: 位置 `l` に、トレース `tr`（新しい順）を発行して到達できる。 -/
inductive Reach (M : LTS) : Loc → List Event → Prop
  | init {l} : l ∈ M.init → Reach M l []
  | eps {l l' tr} : Reach M l tr → (l, none, l') ∈ M.trans → Reach M l' tr
  | step {l l' tr e} : Reach M l tr → (l, some e, l') ∈ M.trans → Reach M l' (e :: tr)

/-- ワークフローが生み得るトレース。 -/
def LTS.Trace (M : LTS) (tr : List Event) : Prop := ∃ l, Reach M l tr

/-! ### グラフ → 遷移系 -/

namespace Graph

def toolEv (sg : SubgraphDecl) (t : String) (pose : Option Vec3 := none)
    (qty : List (String × Rat) := []) : Event :=
  { kind := .tool, name := t, sg := sg.id, skill := sg.skill, pose := pose, qty := qty }

def enterEv (sg : SubgraphDecl) : Event :=
  { kind := .enter, sg := sg.id, skill := sg.skill }

def exitEv (sg : SubgraphDecl) (l : String) : Event :=
  { kind := .exit, sg := sg.id, skill := sg.skill, label := l }

/-- end ノードの recovery 列と finish。 -/
def endTrans (e : EndDecl) : List (Loc × Option Event × Loc) :=
  let locAt (i : Nat) : Loc := if i = 0 then .top e.id else .recov e.id i
  let n := e.recovery.length
  let rec go : List String → Nat → List (Loc × Option Event × Loc)
    | [], _ => []
    | t :: ts, i => (locAt i, some { kind := .tool, name := t }, Loc.recov e.id (i + 1)) :: go ts (i + 1)
  go e.recovery 0 ++
    [(locAt n, some { kind := .finish, name := e.id, label := e.status }, .done e.id)]

/-- サブグラフ内部の遷移。 -/
def sgTrans (sg : SubgraphDecl) : List (Loc × Option Event × Loc) :=
  let entry : Loc := .post sg.id "START"
  let enter := (Loc.top sg.id, some (enterEv sg), entry)
  let exitTo (from_ : Loc) (l : String) := (from_, some (exitEv sg l), Loc.exited sg.id l)
  let routing := sg.exits.flatMap fun l => (sg.routes l).map fun t => (Loc.exited sg.id l, none, Loc.top t)
  if sg.parallel then
    -- 粗いモデル: 一本道の先頭ノード列 → 残りのツール集合上の任意の列 → 任意の成功出口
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
          -- ツールノードは通常 1 ツール。複数なら列として順に発行する。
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

/-- **形式的意味論**: 抽象グラフの遷移系。 -/
def toLTS (g : Graph) : LTS where
  init := [.start]
  trans :=
    g.start.map (fun t => (Loc.start, none, Loc.top t)) ++
    g.subgraphs.flatMap sgTrans ++
    g.ends.flatMap endTrans

end Graph

end GapLean
