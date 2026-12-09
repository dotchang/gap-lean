import GapLean

open Lean GapLean

def usage : String :=
  "usage: gaplean <check|rules-check|eval-traces|monitor>\n" ++
  "  check / rules-check / eval-traces : read one JSON request from stdin, write JSON to stdout\n" ++
  "  monitor : JSON lines; first line {\"rules\":[...],\"skills\":[...]}, then {\"op\":\"check\",\"event\":{...}}"

def readAll (h : IO.FS.Stream) : IO String := do
  let mut acc := ""
  repeat
    let line ← h.getLine
    if line.isEmpty then break
    acc := acc ++ line
  return acc

def oneShot (f : Json → Except String Json) : IO UInt32 := do
  let input ← readAll (← IO.getStdin)
  match Json.parse input >>= f with
  | .ok out => IO.println out.compress; return 0
  | .error e => IO.println (Json.mkObj [("error", .str e)]).compress; return 2

def monitorLoop : IO UInt32 := do
  let stdin ← IO.getStdin
  let stdout ← IO.getStdout
  let cfgLine ← stdin.getLine
  let cfg ← match Json.parse cfgLine with
    | .ok j => pure j
    | .error e => IO.eprintln s!"bad config: {e}"; return 2
  let rules ← match parseList cfg "rules" parseRule, parseList cfg "skills" (fromJson? (α := SkillDecl)) with
    | .ok rs, .ok ss => pure (allRules rs ss)
    | .error e, _ | _, .error e => IO.eprintln s!"bad config: {e}"; return 2
  let mut st := ShieldState.create rules
  stdout.putStrLn (Json.mkObj [("ready", .bool true), ("rules", toJson (rules.map (·.id)))]).compress
  stdout.flush
  repeat
    let line ← stdin.getLine
    if line.isEmpty then break
    if line.trimAscii.isEmpty then continue
    match Json.parse line >>= handleMonitor st with
    | .ok (st', out) => st := st'; stdout.putStrLn out.compress
    | .error e => stdout.putStrLn (Json.mkObj [("error", .str e)]).compress
    stdout.flush
  return 0

def main (args : List String) : IO UInt32 := do
  match args with
  | ["check"] => oneShot runCheck
  | ["rules-check"] => oneShot runRulesCheck
  | ["eval-traces"] => oneShot runEvalTraces
  | ["monitor"] => monitorLoop
  | _ => IO.eprintln usage; return 1
