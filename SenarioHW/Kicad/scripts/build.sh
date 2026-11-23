#!/bin/sh
# Regenerate the Senario KiCad project (schematic sheets, PCB placement, project and library tables).
# Needs KiCad 10 (its bundled Python provides pcbnew). Usage: scripts/build.sh
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$(dirname "$HERE")"
if [ -e "$OUT/Senario.kicad_pcb" ] && [ -z "$FORCE" ]; then
  echo "Senario.kicad_pcb exists: rebuilding overwrites the schematic AND your hand placement. Run FORCE=1 $0 to do it anyway." >&2
  exit 1
fi
KICAD_PY=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
python3 -I "$HERE/gen_placeholder_models.py" "$OUT/models"
python3 -I "$HERE/gen_project.py" "$OUT"
python3 -I "$HERE/gen_schematic.py" "$OUT"
"$KICAD_PY" -I "$HERE/gen_pcb.py" "$OUT/Senario.kicad_pcb" 2>&1 | grep -v 'wxApp'
for try in 1 2 3; do                                                  # back placement pass (simulated annealing on the SMD parts of the back, see place_back.py), deterministic
  if "$KICAD_PY" -I "$HERE/place_back.py" "$OUT/Senario.kicad_pcb" 3000000 2>&1 | grep -v 'wxApp' | tee /tmp/place_back.log | grep -q 'back placement saved'; then grep -E 'HPWL|worst' /tmp/place_back.log; break; fi
  [ "$try" = 3 ] && { echo "place_back.py failed 3 times" >&2; exit 1; }
done
for try in 1 2 3; do                                                  # stub-room repair: small moves / turns so that every SMD GND / +3V3 pad of the back has room for its stub and via (fix_stub_room.py)
  if "$KICAD_PY" -I "$HERE/fix_stub_room.py" "$OUT/Senario.kicad_pcb" 2>&1 | grep -v 'wxApp' | tee /tmp/fix_stub_room.log | grep -q '^saved'; then grep -E '^before|^after' /tmp/fix_stub_room.log | cut -c1-200; break; fi
  [ "$try" = 3 ] && { echo "fix_stub_room.py failed 3 times" >&2; exit 1; }
done
for try in 1 2 3; do                                                  # inner planes of the 6-layer board: In1.Cu GND, In3.Cu +3V3, In4.Cu GND; In2.Cu stays a signal layer (add_planes.py)
  if "$KICAD_PY" -I "$HERE/add_planes.py" "$OUT/Senario.kicad_pcb" 2>&1 | grep -v 'wxApp' | grep -q 'planes saved'; then echo "planes ok"; break; fi
  [ "$try" = 3 ] && { echo "add_planes.py failed 3 times" >&2; exit 1; }
done
for try in 1 2 3; do                                                  # pcbnew crashes now and then when it saves a board: retry
  if "$KICAD_PY" -I "$HERE/gen_faceplate.py" 2>&1 | grep -v 'wxApp' | grep -q 'FACEPLATE1 on the board'; then echo "faceplate ok"; break; fi
  [ "$try" = 3 ] && { echo "gen_faceplate.py failed 3 times" >&2; exit 1; }
done
