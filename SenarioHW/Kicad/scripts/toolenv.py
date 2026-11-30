"""Where the tools live (KiCad's Python and command line, the Freerouting server): one place, overridable by environment variables.

  KICAD_PY   KiCad's Python (pcbnew)                 default: the macOS app bundle
  KICAD_CLI  kicad-cli                                default: the macOS app bundle
  FREEROUTING_PORT  port of the Freerouting REST API  default: read from the running server's command line (--api_server.endpoints=http://127.0.0.1:PORT)
The Freerouting profile id is fixed for the project: the server shows a job only to the profile that created it, so a later call from another shell can reach it.
"""
import os
import re
import subprocess

KICAD_APP = "/Applications/KiCad/KiCad.app"
KICAD_PY = os.environ.get("KICAD_PY", f"{KICAD_APP}/Contents/Frameworks/Python.framework/Versions/Current/bin/python3")
KICAD_CLI = os.environ.get("KICAD_CLI", f"{KICAD_APP}/Contents/MacOS/kicad-cli")
FREEROUTING_PROFILE = "6f1c7a0e-5b1e-4f6a-9a53-5e0a1b2c3d4e"
FREEROUTING_HOST = "KiCad/10.0"


def freerouting_port():
    """the REST API port of the running Freerouting server"""
    if os.environ.get("FREEROUTING_PORT"):
        return int(os.environ["FREEROUTING_PORT"])
    ps = subprocess.run(["ps", "-axo", "args"], capture_output=True, text=True).stdout
    for line in ps.splitlines():
        m = re.search(r"freerouting.*--api_server\.endpoints=https?://[^:\s]+:(\d+)", line)
        if m:
            return int(m.group(1))
    raise RuntimeError("no running Freerouting server found (set FREEROUTING_PORT, or reconnect the MCP server)")
