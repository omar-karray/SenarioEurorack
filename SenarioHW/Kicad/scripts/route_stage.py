#!/usr/bin/env python3
"""Staged routing: power first, then audio / CV, then the other signals (each stage is one Freerouting job on the board the stage before left).

  route_stage.py prep  in.kicad_pcb out.kicad_pcb              plane stubs: every SMD GND / +3V3 pad gets a short track to a via or to a same-net pad (stubplan.py); fixed from now on
  route_stage.py dsn   board.kicad_pcb out.dsn STAGE           lock every track / via of the board (Freerouting must not rip them up), export the DSN, keep only the nets of STAGE
  route_stage.py ses   board.kicad_pcb in.ses out.kicad_pcb    import the stage's session into the board that exported the DSN
  route_stage.py nets  board.kicad_pcb STAGE                   print the nets that stay routable in the stage
  route_stage.py ripup board.kicad_pcb out.kicad_pcb drc.json [signals]  remove the tracks / vias of the nets still open in that DRC report (for a second pass); with `signals` only audio / signal nets, the rails stay
  route_stage.py fanout board.kicad_pcb out.kicad_pcb [drc.json]  fan-out stubs for fine-pitch pads: of the open nets in the DRC report, or (no report, step 0) of every connector contact

STAGE = power (plane nets + rails) | audio (+ the audio / CV nets) | signals (everything); netroles.py says which net is which. The nets of a stage that is not asked for yet are removed from the DSN (their pads stay as obstacles).
Run with KiCad's Python from SenarioHW/Kicad."""
import re
import sys
from collections import defaultdict
from pathlib import Path

import pcbnew

sys.path.insert(0, str(Path(__file__).parent))
import netroles as NR
import stubplan as SP

mm, tomm = pcbnew.FromMM, pcbnew.ToMM
PLANE_NETS = NR.PLANE_NETS
VIA_D, VIA_DRILL = SP.VIA_D, SP.VIA_DRILL


def net_names(b):
    return sorted({p.GetNetname() for p in b.GetPads() if p.GetNetname()})


RETRIES = 60                 # planning attempts of the stub step (failed pads first)
FANOUT_MAX_W = 0.45          # mm: an SMD pad narrower than this (fine pitch) cannot take a track and a via beside it: it gets a fan-out stub


def open_nets_from_drc(path):
    """nets that have unconnected items in a DRC report (kicad-cli json)"""
    import json
    out = set()
    for x in json.load(open(path))["unconnected_items"]:
        ds = x["items"][0]["description"]
        if "[" in ds:
            out.add(ds.split("[")[1].split("]")[0])
    return out


def _stubs(src, dst, net_list, pad_ok, use_anchors, label):
    """a stub (a short track and a via, see stubplan.py) for every SMD pad of these nets that pad_ok accepts and that no track of its own net touches yet.
    The stubs are planned one after the other (each blocks the next); when some pad has no room, the planning is repeated with the failed pads first (up to RETRIES times) and the best plan is kept:
    neighbours at 0.5 mm pitch can only both fan out when one goes out and the next goes in, and a fixed order may not find that."""
    b = pcbnew.LoadBoard(src)
    nets = {n: b.FindNet(n) for n in net_list}
    bb = b.GetBoardEdgesBoundingBox()
    bounds = (tomm(bb.GetLeft()), tomm(bb.GetTop()), tomm(bb.GetRight()), tomm(bb.GetBottom()))
    fps = {f.GetReference(): f for f in b.GetFootprints()}
    static = SP.static_grid(fps, tracks=list(b.GetTracks()))        # copper already on the board (routed stages) blocks the stubs too
    own = defaultdict(list)                                           # a pad that a track of its own net already touches needs no stub
    for t in b.GetTracks():
        own[t.GetNetname()].append(SP.bx(t))
    todo = []
    for ref, f in fps.items():
        for p in f.Pads():
            n = p.GetNetname()
            if n in nets and not p.HasHole() and pad_ok(p):
                pb = SP.bx(p)
                if any(g[2] > pb[0] - 0.01 and g[0] < pb[2] + 0.01 and g[3] > pb[1] - 0.01 and g[1] < pb[3] + 0.01 for g in own.get(n, ())):
                    continue
                todo.append((n, ref, p))
    todo.sort(key=lambda r: (r[0] != "+3V3", r[1], r[2].GetNumber()))
    base_extra = defaultdict(list)                                    # vias already on the board, per net: anchors
    for t in b.GetTracks():
        if t.GetClass() == "PCB_VIA" and t.GetNetname() in nets:
            base_extra[t.GetNetname()].append((tomm(t.GetPosition().x), tomm(t.GetPosition().y)))

    def attempt(order):
        dyn = SP.Grid()
        site = SP.Site(bounds, static, dyn, VIA_D)
        extra = defaultdict(list, {k: list(v) for k, v in base_extra.items()})
        placed, failed = [], []
        for n, ref, p in order:
            px, py = tomm(p.GetPosition().x), tomm(p.GetPosition().y)
            lay = SP.layer_of(p.GetParentFootprint())
            hit = SP.find_stub(site, px, py, lay, n, SP.anchors_for(fps, n, extra[n]) if use_anchors else [], bent=True)
            if hit is None:
                failed.append((n, ref, p))
                continue
            for e in SP.stub_entries(px, py, hit, VIA_D, lay, n):
                dyn.add(*e)
            if hit["via"]:
                extra[n].append(hit["via"])
            placed.append((n, ref, p, hit, lay))
        return placed, failed

    placed, failed = attempt(todo)
    tries = 1
    order = list(todo)
    while failed and tries < RETRIES:
        order = failed + [r for r in order if r not in failed]
        p2, f2 = attempt(order)
        tries += 1
        if len(f2) < len(failed):
            placed, failed = p2, f2
        else:                                                         # no progress: shuffle the order of the others a little (deterministic)
            order = order[:len(failed)] + order[len(failed):][tries % 7:] + order[len(failed):][:tries % 7]
    stubbed, anchored = defaultdict(int), 0
    for n, ref, p, hit, lay in placed:
        px, py = tomm(p.GetPosition().x), tomm(p.GetPosition().y)
        pcb_layer = pcbnew.B_Cu if lay == "B" else pcbnew.F_Cu
        pts = [(px, py)] + hit["path"]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            tr = pcbnew.PCB_TRACK(b)
            tr.SetStart(pcbnew.VECTOR2I(mm(x0), mm(y0)))
            tr.SetEnd(pcbnew.VECTOR2I(mm(x1), mm(y1)))
            tr.SetWidth(mm(SP.TRACK_W))
            tr.SetLayer(pcb_layer)
            tr.SetNet(nets[n])
            b.Add(tr)
        if hit["via"]:
            x, y = hit["via"]
            v = pcbnew.PCB_VIA(b)
            v.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
            v.SetViaType(pcbnew.VIATYPE_THROUGH)
            v.SetWidth(mm(VIA_D))
            v.SetDrill(mm(VIA_DRILL))
            v.SetNet(nets[n])
            v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
            b.Add(v)
        else:
            anchored += 1
        stubbed[n] += 1
    unplaced = [n + " " + ref + ":" + p.GetNumber() for n, ref, p in failed]
    print(f"SMD {label} pads with a stub: {dict(stubbed) if label == 'plane' else sum(stubbed.values())} ({anchored} of them end on an existing same-net pad / via, no new via); no room for: {len(unplaced)} {unplaced[:30]} ({tries} planning attempt(s))")
    pcbnew.SaveBoard(dst, b)
    print("saved", dst)


def prep(src, dst):
    """step 0: the plane stubs (GND, +3V3)"""
    _stubs(src, dst, PLANE_NETS, lambda p: True, True, "plane")


def fanout(src, dst, drc_json=None, scope="connectors"):
    """fan-out stubs for fine-pitch SMD pads (narrower than FANOUT_MAX_W): a track and a via, so the router starts from a via with room around it.
    Without a DRC report (step 0, before any routing): the pads of the nets that are not plane nets, of the CONNECTORS (reference J...) or, scope "all", of the fine-pitch ICs too.
    The connector contacts are boxed in by their neighbours and, if the audio stage runs first, by its tracks.   With a DRC report: the fine-pitch pads of the nets that are still open in it."""
    b = pcbnew.LoadBoard(src)
    small = lambda p: min(tomm(p.GetSize().x), tomm(p.GetSize().y)) < FANOUT_MAX_W
    if drc_json:
        nets = [n for n in sorted(open_nets_from_drc(drc_json)) if NR.role(n) != "plane"]
        ok = small
    else:
        phases = [("J",)] if scope == "connectors" else [("J",), ("U",)]          # connectors first (the harder job, with their own retries), then the ICs on top
        for k, kinds in enumerate(phases):
            sel = {f.GetReference() for f in b.GetFootprints() if f.GetReference().startswith(kinds)}
            nets = sorted({p.GetNetname() for f in b.GetFootprints() if f.GetReference() in sel for p in f.Pads() if p.GetNetname() and NR.role(p.GetNetname()) != "plane" and not p.HasHole() and small(p)})
            _stubs(src if k == 0 else dst, dst, nets, lambda p, sel=sel: small(p) and p.GetParentFootprint().GetReference() in sel, False, "fan-out " + "/".join(kinds))
        return
    _stubs(src, dst, nets, ok, False, "fan-out")


def ripup(src, dst, drc_json, roles=("rail", "audio", "signal")):
    """remove the tracks and vias of every net that is still open (its fragments are dead ends the router has to work around): a second pass can then route the whole net again.
    The stubs stay (tracks of exactly stubplan.TRACK_W and the vias at their ends: fan-out and plane stubs): making them again after the audio tracks are there is what fails."""
    b = pcbnew.LoadBoard(src)
    nets = {n for n in open_nets_from_drc(drc_json) if NR.role(n) in roles}      # roles: which kinds of net are ripped up ("signals" on the command line = audio and signal nets only: the rails stay)
    w = mm(SP.TRACK_W)
    stub_ends = set()
    for t in b.GetTracks():
        if t.GetClass() != "PCB_VIA" and abs(t.GetWidth() - w) <= 1000:
            stub_ends.add((round(tomm(t.GetStart().x), 2), round(tomm(t.GetStart().y), 2)))
            stub_ends.add((round(tomm(t.GetEnd().x), 2), round(tomm(t.GetEnd().y), 2)))

    def keep(t):
        if t.GetClass() == "PCB_VIA":
            return (round(tomm(t.GetPosition().x), 2), round(tomm(t.GetPosition().y), 2)) in stub_ends
        return abs(t.GetWidth() - w) <= 1000
    gone = [t for t in b.GetTracks() if t.GetNetname() in nets and not keep(t)]
    for t in gone:
        b.Remove(t)
    print(f"ripped up {len(gone)} tracks / vias of {len(nets)} open nets (the stubs stay): {sorted(nets)}")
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
    keep = NR.stage_nets(names, stage)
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
    elif mode == "fanout":
        a4 = sys.argv[4] if len(sys.argv) > 4 else None
        fanout(sys.argv[2], sys.argv[3], None if a4 in (None, "connectors", "all") else a4, a4 if a4 in ("connectors", "all") else "connectors")
    elif mode == "ripup":
        ripup(sys.argv[2], sys.argv[3], sys.argv[4], ("audio", "signal") if len(sys.argv) > 5 and sys.argv[5] == "signals" else ("rail", "audio", "signal"))
    elif mode == "ses":
        ses(sys.argv[2], sys.argv[3], sys.argv[4])
    elif mode == "nets":
        print("\n".join(sorted(NR.stage_nets(net_names(pcbnew.LoadBoard(sys.argv[2])), sys.argv[3]))))
