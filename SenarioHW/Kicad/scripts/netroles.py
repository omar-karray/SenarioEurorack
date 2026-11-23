"""Net roles of the Senario board, in one place (placement, stubs, staged routing and the checks all read this).

  plane nets   have a plane on an inner layer; every SMD pad of them gets a stub (stubplan.py): GND (In1.Cu, In4.Cu) and +3V3 (In3.Cu)
  rails        the other supply nets: routed first (stage "power"), as tracks of the net classes Rail / Power (gen_project.py)
  audio / CV   the nets that carry the signal path: routed second (stage "audio")
  signals      everything else: routed last (stage "signals")
The placement has its own, wider idea of a rail (is_rail_for_placement): any net whose name starts like a supply or a reference voltage.
"""
import re

PLANE_NETS = ("GND", "+3V3")
RAILS = ("+3V3", "+3V3A", "+12V", "+12V_FB", "+12V_IN", "+5V", "+5V_LED", "+5V_USB", "-10V_REF", "-12V", "-12V_FB", "-12V_IN", "DSY_VIN", "+5V_LDO")
AUDIO = re.compile(r"^(AIN|AOUT|CVIN|CVO|CVOUT|SIN_|SOL_|SOR_|SEED_IN|SEED_OUT|EXT_IN|EXT_OUT|E[01]_|X[01]_|VCOM|CV_IN_|CV_OUT_)")
RAIL_PREFIX = ("+", "-", "DSY", "VCOM", "GND")
STAGES = ("power", "audio", "signals")


def is_rail_for_placement(name):
    """supply, reference or GND net: not counted as a signal by the placement (VCOM_* are reference voltages)"""
    return name.startswith(RAIL_PREFIX)


def role(name):
    if name in PLANE_NETS:
        return "plane"
    if name in RAILS:
        return "rail"
    if AUDIO.match(name):
        return "audio"
    return "signal"


def stage_nets(board_nets, stage):
    """the nets that stay routable in a stage of the staged routing (the plane nets and the rails in every stage: their leftovers may still be finished)"""
    if stage not in STAGES:
        raise ValueError(f"stage must be one of {STAGES}")
    keep = {"plane", "rail"}
    if stage in ("audio", "signals"):
        keep.add("audio")
    if stage == "signals":
        keep.add("signal")
    return {n for n in board_nets if role(n) in keep}
