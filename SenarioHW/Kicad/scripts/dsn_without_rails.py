#!/usr/bin/env python3
"""Make a Specctra DSN in which the rail nets are NOT routable: dsn_without_rails.py in.dsn out.dsn
The rails (+3V3, +3V3A, +12V, -12V, +5V, +5V_LED, ...) are drawn as pours after routing (finish_routed.py), so the autorouter should only see the signals.
Their pads stay in the file as unconnected pads (obstacles), the nets and their class membership are removed. (Freerouting's own "ignore net classes" setting did not take effect on this server.)"""
import re
import sys

RAILS = {"+3V3", "+3V3A", "+12V", "+12V_FB", "+12V_IN", "+5V", "+5V_LED", "+5V_USB", "-10V_REF", "-12V", "-12V_FB", "-12V_IN", "DSY_VIN", "+5V_LDO"}
src = open(sys.argv[1]).read().split("\n")
out, i, removed = [], 0, 0
while i < len(src):
    line = src[i]
    m = re.match(r'^    \(net (\S+)\s*$', line)
    if m and m.group(1).strip('"') in RAILS:                      # skip the whole net block up to its closing "    )"
        removed += 1
        i += 1
        while not re.match(r'^    \)\s*$', src[i]):
            i += 1
        i += 1
        continue
    if line.startswith("    (class "):                           # class header: name and members, up to the "(circuit" line
        head = [line]
        j = i + 1
        while "(circuit" not in src[j]:
            head.append(src[j])
            j += 1
        text = " ".join(h.strip() for h in head)
        toks = text[len("(class "):].split()
        name, members = toks[0], [t for t in toks[1:] if t.strip('"') not in RAILS]
        out.append("    (class " + name + (" " + " ".join(members) if members else ""))
        i = j
        continue
    out.append(line)
    i += 1
open(sys.argv[2], "w").write("\n".join(out))
print("rail nets removed:", removed)
