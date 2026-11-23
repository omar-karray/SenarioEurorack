# routed/

The best routed board so far (6 layers), made by `scripts/run_stages.py` + `scripts/finish_board.py` from the generated board and committed by hand: `Senario_routed.kicad_pcb`.
Not a finished board: **26 connections are still open** (2 on +5V_LED, 13 on the I2C buses, 11 single long signals), DRC clean otherwise (no clearance, short, hole or edge error).
Made 2026-11-23: back placement seed 8, fan-out + plane stubs, stages s1 / s1b / s2 / s3, then three signals-only second passes, then stitching vias and GND pours.
Open it in KiCad to finish the open connections by hand; `scripts/routing_status.py --nets` style listings are in the commit message of the commit that updates this file.
Nothing has been built or run on hardware.
