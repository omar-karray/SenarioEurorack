#!/usr/bin/env python3
"""Staged routing: power first, then audio / CV, then the other signals (each stage is one Freerouting job on the board the stage before left).

  route_stage.py prep  in.kicad_pcb out.kicad_pcb              GND stubs: every SMD GND pad gets a short stub and a via to the two GND planes (fixed from now on)
  route_stage.py dsn   board.kicad_pcb out.dsn STAGE           lock every track / via of the board (Freerouting must not rip them up), export the DSN, keep only the nets of STAGE
  route_stage.py ses   board.kicad_pcb in.ses out.kicad_pcb    import the stage's session into the board that exported the DSN
  route_stage.py nets  STAGE                                   print the nets of the stage

STAGE = power (rails + GND) | audio (+ the audio / CV nets) | signals (everything). The nets of a stage that is not asked for yet are removed from the DSN (their pads stay as obstacles).
Run with KiCad's Python from SenarioHW/Kicad."""
import math
import re
import sys
from collections import defaultdict

import pcbnew

mm, tomm = pcbnew.FromMM, pcbnew.ToMM
RAILS = ["+3V3", "+3V3A", "+12V", "+12V_FB", "+12V_IN", "+5V", "+5V_LED", "+5V_USB", "-10V_REF", "-12V", "-12V_FB", "-12V_IN", "DSY_VIN", "+5V_LDO"]
AUDIO = re.compile(r"^(AIN|AOUT|CVIN|CVO|CVOUT|SIN_|SOL_|SOR_|SEED_IN|SEED_OUT|EXT_IN|EXT_OUT|E[01]_|X[01]_|VCOM|CV_IN_|CV_OUT_)")
VIA_D, VIA_DRILL, CLEAR, EDGE = 0.6, 0.3, 0.2, 1.0


def stage_nets(board_nets, stage):
    """nets that stay routable in this stage"""
    out = {"GND"} | set(RAILS)
    if stage in ("audio", "signals"):
        out |= {n for n in board_nets if AUDIO.match(n)}
    if stage == "signals":
        out |= set(board_nets)
    return out & set(board_nets) if stage != "signals" else set(board_nets)


def net_names(b):
    return sorted({p.GetNetname() for p in b.GetPads() if p.GetNetname()})


def prep(src, dst):
    b = pcbnew.LoadBoard(src)
    gnd = b.FindNet("GND")
    bb = b.GetBoardEdgesBoundingBox()
    BX0, BY0, BX1, BY1 = tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom())
    boxes = defaultdict(list)
    CELL = 4.0

    def add_box(l, t, r, bt):
        for cx in range(int(l // CELL), int(r // CELL) + 1):
            for cy in range(int(t // CELL), int(bt // CELL) + 1):
                boxes[(cx, cy)].append((l, t, r, bt))

    def add_item(it, infl):
        q = it.GetBoundingBox()
        add_box(tomm(q.GetLeft()) - infl, tomm(q.GetTop()) - infl, tomm(q.GetRight()) + infl, tomm(q.GetBottom()) + infl)

    gnd_pads = []
    for p in b.GetPads():
        if p.GetNetname() == "GND":
            gnd_pads.append(p)
            if p.HasHole():
                add_item(p, 0.0)
        else:
            add_item(p, CLEAR + (0.35 if p.HasHole() or p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH else 0.0))
    for f in b.GetFootprints():
        for p in f.Pads():
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                add_item(p, CLEAR + 0.3)

    def free(x, y, r):
        if x - r < BX0 + EDGE or y - r < BY0 + EDGE or x + r > BX1 - EDGE or y + r > BY1 - EDGE:
            return False
        for cx in range(int((x - r) // CELL), int((x + r) // CELL) + 1):      # every cell the square touches
            for cy in range(int((y - r) // CELL), int((y + r) // CELL) + 1):
                for o in boxes.get((cx, cy), ()):
                    if x + r > o[0] and x - r < o[2] and y + r > o[1] and y - r < o[3]:
                        return False
        return True

    def seg_free(x0, y0, x1, y1, r):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 0.1))
        return all(free(x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n, r) for k in range(1, n + 1))

    stubbed, unplaced = 0, []
    for p in gnd_pads:
        if p.HasHole():
            continue
        px, py = tomm(p.GetPosition().x), tomm(p.GetPosition().y)
        layer = pcbnew.B_Cu if p.GetParentFootprint().GetLayer() == pcbnew.B_Cu else pcbnew.F_Cu     # pad.GetLayer() says F.Cu for the pads of a bottom-side part
        done = False
        for dist in (0.9, 1.2, 1.5, 1.9, 2.3, 2.8, 3.4, 4.0):
            ang0 = 0 if layer == pcbnew.F_Cu else 0.2
            for k in range(32):
                a = 2 * math.pi * k / 32 + ang0
                x, y = px + dist * math.cos(a), py + dist * math.sin(a)
                if free(x, y, VIA_D / 2 + CLEAR) and seg_free(px, py, x, y, 0.125):
                    tr = pcbnew.PCB_TRACK(b)
                    tr.SetStart(pcbnew.VECTOR2I(mm(px), mm(py)))
                    tr.SetEnd(pcbnew.VECTOR2I(mm(x), mm(y)))
                    tr.SetWidth(mm(0.25))
                    tr.SetLayer(layer)
                    tr.SetNet(gnd)
                    b.Add(tr)
                    v = pcbnew.PCB_VIA(b)
                    v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
                    v.SetViaType(pcbnew.VIATYPE_THROUGH)
                    v.SetWidth(mm(VIA_D))
                    v.SetDrill(mm(VIA_DRILL))
                    v.SetNet(gnd)
                    v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
                    b.Add(v)
                    add_box(x - VIA_D / 2, y - VIA_D / 2, x + VIA_D / 2, y + VIA_D / 2)
                    add_box(min(px, x) - 0.125, min(py, y) - 0.125, max(px, x) + 0.125, max(py, y) + 0.125)
                    stubbed += 1
                    done = True
                    break
            if done:
                break
        if not done:
            unplaced.append(p.GetParentFootprint().GetReference() + ":" + p.GetNumber())
    print(f"GND SMD pads with a stub and a via: {stubbed}; no room for: {len(unplaced)} {unplaced[:20]}")
    pcbnew.SaveBoard(dst, b)
    print("saved", dst)


def filter_dsn(text, drop):
    src = text.split("\n")
    out, i, removed = [], 0, 0
    while i < len(src):
        line = src[i]
        m = re.match(r'^    \(net (\S+)\s*$', line)
        if m and m.group(1).strip('"') in drop:
            removed += 1
            i += 1
            while not re.match(r'^    \)\s*$', src[i]):
                i += 1
            i += 1
            continue
        if line.startswith("    (class "):
            head = [line]
            j = i + 1
            while "(circuit" not in src[j]:
                head.append(src[j])
                j += 1
            toks = " ".join(h.strip() for h in head)[len("(class "):].split()
            out.append("    (class " + toks[0] + (" " + " ".join(t for t in toks[1:] if t.strip('"') not in drop) if len(toks) > 1 else ""))
            i = j
            continue
        out.append(line)
        i += 1
    return "\n".join(out), removed


def dsn(src, dst, stage):
    b = pcbnew.LoadBoard(src)
    for t in b.GetTracks():
        t.SetLocked(True)
    names = net_names(b)
    keep = stage_nets(names, stage)
    tmp = dst + ".full"
    ok = pcbnew.ExportSpecctraDSN(b, tmp)
    text = open(tmp).read()
    drop = {n for n in names if n not in keep}
    text, removed = filter_dsn(text, drop)
    open(dst, "w").write(text)
    fixed = len(re.findall(r"\(type fix\)", text))
    print(f"export {ok}: stage {stage}: {len(keep)} nets routable, {removed} removed; fixed wires {fixed}; saved {dst}")


def _key(t):
    if t.GetClass() == "PCB_VIA":
        return ("via", t.GetPosition().x, t.GetPosition().y, t.GetNetname())
    return ("trk", t.GetLayer(), min((t.GetStart().x, t.GetStart().y), (t.GetEnd().x, t.GetEnd().y)), max((t.GetStart().x, t.GetStart().y), (t.GetEnd().x, t.GetEnd().y)), t.GetNetname())


def ses(src, ses_file, dst):
    """ImportSpecctraSES wipes the tracks and vias of the board and Freerouting writes only the wires it routed (the fixed ones of the earlier stages are not in the session):
    keep a copy of the board's copper before the import and put back what the import did not bring."""
    b = pcbnew.LoadBoard(src)
    old = [(_key(t), t.Duplicate()) for t in b.GetTracks()]
    print("import ses:", pcbnew.ImportSpecctraSES(b, ses_file), "board copper before:", len(old), "after the import:", len(list(b.GetTracks())))
    have = {_key(t) for t in b.GetTracks()}
    back = 0
    for k, t in old:
        if k not in have:
            b.Add(t)
            back += 1
    print(f"put back {back} fixed tracks / vias of the earlier stages; board copper now {len(list(b.GetTracks()))}")
    pcbnew.SaveBoard(dst, b)
    print("saved", dst)


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "prep":
        prep(sys.argv[2], sys.argv[3])
    elif mode == "dsn":
        dsn(sys.argv[2], sys.argv[3], sys.argv[4])
    elif mode == "ses":
        ses(sys.argv[2], sys.argv[3], sys.argv[4])
    elif mode == "nets":
        print("see stage_nets()")
