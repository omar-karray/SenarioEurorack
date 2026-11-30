# Open connections of routed/Senario_routed.kicad_pcb

18 connections are still open (2026-11-23, DRC clean otherwise). Coordinates are KiCad board coordinates in mm (X to the right, Y down), the same numbers the editor's status bar shows with the default origin.
A `track` or `via` entry is the piece of the same net the connection would join; its coordinates are the point KiCad reports (click the net to see the whole piece). Layers: the back parts are on B.Cu, In2.Cu is the inner signal layer next to the In1 GND plane.

| # | net | gap mm | from | to |
|---|---|---|---|---|
| 1 | I2C_SCL | 6.1 | track B.Cu (64.0, 86.9) | track F.Cu (69.8, 88.7) |
| 2 | I2C_SCL | 14.7 | U_IO1 pad 12 B.Cu (40.3, 71.5) | U_LED2 pad 26 B.Cu (49.9, 82.6) |
| 3 | I2C_SCL | 14.7 | U_IO2 pad 12 B.Cu (64.0, 86.9) | track B.Cu (49.9, 82.6) |
| 4 | I2C_SCL | 28.8 | track B.Cu (83.8, 11.5) | J_SEED_B pad 8 B.Cu (62.0, 30.3) |
| 5 | I2C_SCL | 46.6 | J_SEED_B pad 8 B.Cu (62.0, 30.3) | track B.Cu (40.3, 71.5) |
| 6 | I2C_SDA | 5.8 | U_IO3 pad 13 B.Cu (70.9, 86.8) | track In2.Cu (65.7, 89.3) |
| 7 | I2C_SDA | 27.6 | U_DAC1 pad 3 B.Cu (83.8, 12.0) | J_SEED_B pad 6 B.Cu (62.0, 29.0) |
| 8 | I2C_SDA | 45.0 | J_SEED_B pad 6 B.Cu (62.0, 29.0) | track F.Cu (39.7, 68.1) |
| 9 | I2C_INT | 9.1 | U_IO3 pad 19 B.Cu (72.9, 79.8) | track B.Cu (64.2, 77.0) |
| 10 | I2C_INT | 15.1 | R104 pad 2 B.Cu (43.6, 77.0) | via F.Cu (56.2, 85.3) |
| 11 | +5V_LED | 9.9 | R141 pad 1 B.Cu (110.0, 39.4) | track B.Cu (107.4, 49.0) |
| 12 | +5V_LED | 13.4 | track B.Cu (53.0, 65.8) | track F.Cu (51.9, 52.4) |
| 13 | DSY_VIN_A | 17.6 | R2 pad 1 B.Cu (48.3, 14.5) | R1 pad 2 B.Cu (54.5, 31.0) |
| 14 | DSY_VIN_A | 58.0 | R1 pad 2 B.Cu (54.5, 31.0) | C7 pad 1 B.Cu (103.8, 61.5) |
| 15 | LED_BTN6_R_LK | 23.1 | R124 pad 2 B.Cu (73.1, 99.2) | SW_BTN6 pad 5  (96.0, 102.0) |
| 16 | MIDI_RX | 24.4 | J_SEED_B pad 9 B.Cu (58.1, 31.5) | track B.Cu (38.8, 46.5) |
| 17 | SAI2_MCLK | 2.0 | U_CODEC1 pad 6 B.Cu (41.6, 44.0) | U_CODEC1 pad 9 B.Cu (41.6, 42.0) |
| 18 | SAI2_MCLK | 44.0 | track B.Cu (41.6, 44.0) | J_SEED_E pad 1 B.Cu (78.1, 19.5) |

Hints: the long runs (>20 mm) to the Seed sockets (J_SEED_B pads 6, 8, 9, J_SEED_E pad 1) are best on In2.Cu or F.Cu; the I2C buses (SCL, SDA, INT) are chains: join the pieces in the lower strip (x 40 to 83, y 70 to 91) first.
