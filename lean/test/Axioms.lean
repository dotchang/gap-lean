/- `lake env lean test/Axioms.lean` — the main theorems must not depend on `sorryAx`. -/
import GapLean

#print axioms GapLean.Mon.run_v
#print axioms GapLean.Sat_forgetPose
#print axioms GapLean.certOK_sound
#print axioms GapLean.certOK_sound_concrete
#print axioms GapLean.rankOK_sound
#print axioms GapLean.live_sound
#print axioms GapLean.missingRoutes_sound
#print axioms GapLean.Accepts.mono
#print axioms GapLean.GraphSafe.mono
#print axioms GapLean.graphSafe_of_certs
#print axioms GapLean.shieldRun_safe
#print axioms GapLean.monAllows_eq
#print axioms GapLean.allows_mono
#print axioms GapLean.Box.contains_iff
