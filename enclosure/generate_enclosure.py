"""Parametric 3D-printable enclosure generator for the Cabri G2 E-Ink Flight Coach Tablet.

Designed specifically for the Ultimaker S3 (230 x 190 x 200 mm build volume) and the user's
measured hardware components:
  - Waveshare 7.5" V2 E-Paper panel (170.2 x 111.2 x 1.2 mm) + Driver HAT Rev2.3 (65 x 30 x 9.3 mm)
  - DFRobot FireBeetle 2 ESP32-S3 V1.2 (60 x 25 x 7.0 mm) + stick-on u.FL 2.4 GHz antenna
  - 505573 2500 mAh 3.7V LiPo pouch (75 x 55 x 5.5 mm)
  - Adafruit ICS-43434 bottom-port I2S MEMS mic (13 x 17 mm, M2 holes 11.43 mm pitch)
  - DFRobot DFR0954 MAX98357A I2S amp (18 x 18 x 7.5 mm) + 40 mm 8 ohm 1W speaker (~5 mm thick)
  - DFRobot DFR0991 I2C RGB LED PTT button (32 x 37 mm PCB, 12 mm body, 15 x 15 x 5 mm cap)
  - DFRobot Fermion EC11 rotary encoder (28 x 18 mm PCB, 25 mm M3 ear pitch, 19.5 mm D-shaft)
  - HW-171 PCF8574 I2C IO expander (48 x 16 x 10 mm)
  - 5x 6 x 6 x 5 mm tactile switches (S1-S4, HOME)
  - Panel-mount USB-C breakout (11 x 14 mm PCB, 20 x 7 mm faceplate, M2 holes)
  - M2 & M3 screws + brass heat-set inserts

Run with:
    uv run --with manifold3d --with trimesh --with numpy --with pillow python enclosure/generate_enclosure.py
"""

from __future__ import annotations

import math
from pathlib import Path
import manifold3d as m3d
import numpy as np
import trimesh
from PIL import Image, ImageDraw

# =============================================================================
# 1. PARAMETRIC DIMENSIONS (all values in mm — edit here to fine-tune fit)
# =============================================================================

# Overall tablet outer envelope (Landscape: X = width, Y = height, Z = thickness)
# Fits flat on Ultimaker S3 (230 x 190 mm) with generous Cura margin.
OUTER_X = 218.0
OUTER_Y = 128.0
OUTER_Z = 18.0
CORNER_R = 6.0

FRONT_SHELL_Z = 7.0      # Front bezel shell height (Z = OUTER_Z - FRONT_SHELL_Z .. OUTER_Z)
REAR_SHELL_Z = 11.0      # Rear electronics shell height (Z = 0 .. REAR_SHELL_Z)
WALL_T = 2.6             # Perimeter wall thickness
FACE_T = 1.8             # Front bezel face thickness
BACK_T = 2.0             # Rear shell floor thickness

# Display: Waveshare 7.5" V2 raw panel (170.2 x 111.2 x 1.2 mm)
PANEL_X = 170.2
PANEL_Y = 111.2
PANEL_Z = 1.25
PANEL_CLEAR = 0.7        # XY pocket clearance around glass
PANEL_POCKET_X = PANEL_X + PANEL_CLEAR  # 170.9
PANEL_POCKET_Y = PANEL_Y + PANEL_CLEAR  # 111.9
PANEL_X0 = 3.2           # Left edge of screen pocket
PANEL_Y0 = (OUTER_Y - PANEL_POCKET_Y) / 2.0  # 8.05 mm bottom & top margin

# Active area viewing window (163.2 x 97.92 mm; bottom FPC chin ~10 mm, top ~3.2 mm, L/R ~3.5 mm)
# Window opens slightly wider than AA (+1.4 mm H, +1.6 mm V) while keeping >=2.2 mm glass lip all around.
WIN_INSET_L = 2.6
WIN_INSET_R = 2.6
WIN_INSET_B = 9.0        # Bottom chin where amber FPC exits
WIN_INSET_T = 2.6
WIN_X0 = PANEL_X0 + WIN_INSET_L
WIN_Y0 = PANEL_Y0 + WIN_INSET_B
WIN_W = PANEL_POCKET_X - WIN_INSET_L - WIN_INSET_R   # ~165.7 mm
WIN_H = PANEL_POCKET_Y - WIN_INSET_B - WIN_INSET_T   # ~100.3 mm

# Control Bezel layout (right short edge in Landscape, bottom edge in Portrait)
# S1..S4 softkey centers aligned vertically with on-screen softkey boxes (top to bottom: S1..S4)
SOFTKEY_X = 179.0
SOFTKEY_YS = (103.5, 78.5, 53.5, 28.5)  # S1 (top) .. S4 (bottom), 25 mm pitch matching screen boxes

# Outer control column (PTT top, HOME middle, MIC below HOME, EC11 bottom)
PTT_X, PTT_Y = 199.0, 95.5
PTT_CAP_W = 15.0
PTT_CAP_CLEAR = 1.7      # Square bezel cutout = 16.7 x 16.7 mm (calibrated on Ultimaker S3 coupon)
PTT_HOLE_DX = 25.0       # DFR0991 32 mm side (X) M3 hole pitch
PTT_HOLE_DY = 30.0       # DFR0991 37 mm side (Y) M3 hole pitch

HOME_X, HOME_Y = 199.0, 64.5
MIC_X, MIC_Y = 199.0, 48.0       # ICS-43434 (13 x 17 mm) bottom-port pinhole centered here
MIC_HOLE_PITCH = 11.43           # Adafruit PID 6049 exact M2 mounting hole pitch

EC11_X, EC11_Y = 199.0, 25.5
EC11_EAR_PITCH = 25.0            # Measured 25 mm center-to-center M3 ears (along Y)
EC11_SHAFT_D = 6.0
EC11_BORE_D = 8.4                # Smooth clearance for EC11 threaded collar/shaft (verified perfect)

# Tactile switches (6 x 6 x 5 mm; flared side legs need ~7.4 mm cavity on Ultimaker S3)
TACT_W = 6.0
TACT_H = 5.0
TACT_SOCKET_CLEAR = 1.4          # 7.4 x 7.4 mm cavity (+1.15 mm over v1 coupon)

# Fastener & heat-set insert dimensions (M3 and M2 — calibrated on Ultimaker S3 coupon)
M3_INSERT_D = 4.5        # M3 brass heat-set insert bore (+0.2 mm over v1 coupon)
M3_INSERT_DEPTH = 5.0
M3_CLEAR_D = 3.4         # M3 screw clearance hole
M3_HEAD_D = 6.2          # M3 SHCS / BHCS counterbore
M3_HEAD_DEPTH = 2.6

M2_INSERT_D = 3.3        # M2 brass heat-set insert bore (+0.2 mm over v1 coupon)
M2_INSERT_DEPTH = 3.6
M2_PILOT_D = 2.0         # Direct M2 self-tapping pilot where shallow

# 6 perimeter M3 clamshell clamp points (all safely outside screen pocket Y=8.05..119.95)
CLAMP_PTS = (
    (12.0, 4.0),
    (107.0, 4.0),
    (207.0, 4.0),
    (12.0, OUTER_Y - 4.0),
    (107.0, OUTER_Y - 4.0),
    (207.0, OUTER_Y - 4.0),
)

# Panel-mount USB-C breakout (20 x 7 mm faceplate, 11 x 14 mm PCB) on bottom wall
# Uses a bridge-free top-open U-slot in the Rear Shell capped flush by the Front Bezel seam!
USBC_X = 162.0           # Clear of Driver HAT (ends X=148) and clamp bolts (X=107, 207)
USBC_FACE_W = 20.6       # +0.6 mm width clearance for 20 mm faceplate
USBC_FACE_H = 7.6        # Top-open U-slot (Z = 3.4..11.0 mm) — zero bridge sag!
USBC_HOLE_PITCH = 16.0   # M2 flange holes (~2.0 mm inset from each edge of 20 mm faceplate)
USBC_PORT_W = 13.4       # +4.0 mm wider (9.4 -> 13.4 mm) so breakout PCB passes cleanly through slit
USBC_PORT_H = 7.2        # Top-open U-slit (Z = 3.8..11.0 mm) — drop-in after soldering!

# Rear electronics pockets (all sit inside Z = BACK_T .. REAR_SHELL_Z)
LIPO_X0, LIPO_Y0, LIPO_W, LIPO_H = 8.0, 58.0, 77.0, 57.0          # 505573 (75 x 55 x 5.5 mm)
SPK_X, SPK_Y, SPK_D = 31.0, 31.0, 40.6                            # 40 mm speaker
AMP_X0, AMP_Y0, AMP_W, AMP_H = 56.0, 20.0, 19.2, 19.2             # DFR0954 (18 x 18 mm)
HAT_X0, HAT_Y0, HAT_W, HAT_H = 81.0, 11.0, 66.2, 31.2             # Waveshare HAT Rev2.3 (65 x 30 x 9.3 mm)
HAT_HOLE_DX, HAT_HOLE_DY = 58.0, 23.0                             # Official RPi HAT hole pitch
FB_X0, FB_Y0, FB_W, FB_H = 96.0, 82.0, 61.0, 26.0                 # FireBeetle 2 ESP32-S3 (60 x 25 x 7 mm)
FB_HOLE_DX, FB_HOLE_DY = 55.0, 20.5                               # Corner M2 holes
PCF_X0, PCF_Y0, PCF_W, PCF_H = 104.0, 53.0, 49.5, 17.2            # HW-171 PCF8574 (48 x 16 x 10 mm)

SEGMENTS = 48


# =============================================================================
# 2. GEOMETRY PRIMITIVES (Manifold3D CSG)
# =============================================================================

def box(sx: float, sy: float, sz: float, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> m3d.Manifold:
    return m3d.Manifold.cube([sx, sy, sz], center=False).translate([x, y, z])


def box_c(sx: float, sy: float, sz: float, cx: float = 0.0, cy: float = 0.0, z0: float = 0.0) -> m3d.Manifold:
    return box(sx, sy, sz, cx - sx / 2.0, cy - sy / 2.0, z0)


def cyl(d: float, h: float, cx: float = 0.0, cy: float = 0.0, z0: float = 0.0, segs: int = SEGMENTS) -> m3d.Manifold:
    return m3d.Manifold.cylinder(h, d / 2.0, d / 2.0, segs, center=False).translate([cx, cy, z0])


def rrect(sx: float, sy: float, sz: float, r: float, x: float = 0.0, y: float = 0.0, z: float = 0.0) -> m3d.Manifold:
    """Extruded rounded rectangle with corner radius r."""
    r = min(r, sx / 2.0 - 0.01, sy / 2.0 - 0.01)
    pts: list[tuple[float, float]] = []
    steps = max(8, SEGMENTS // 4)
    corners = [
        (x + sx - r, y + sy - r, 0.0, math.pi / 2.0),
        (x + r, y + sy - r, math.pi / 2.0, math.pi),
        (x + r, y + r, math.pi, 1.5 * math.pi),
        (x + sx - r, y + r, 1.5 * math.pi, 2.0 * math.pi),
    ]
    for ccx, ccy, a0, a1 in corners:
        for i in range(steps + 1):
            a = a0 + (a1 - a0) * (i / steps)
            pts.append((ccx + r * math.cos(a), ccy + r * math.sin(a)))
    cs = m3d.CrossSection([pts])
    return m3d.Manifold.extrude(cs, sz).translate([0.0, 0.0, z])


def stadium(length: float, width: float, h: float, cx: float, cy: float, z0: float) -> m3d.Manifold:
    """Pill/slot shape aligned along X."""
    return rrect(length, width, h, width / 2.0 - 0.01, cx - length / 2.0, cy - width / 2.0, z0)


def wall_frame(
    x0: float, y0: float, w: float, h: float, z0: float, zh: float, t: float = 1.6, gap_sides: str = ""
) -> m3d.Manifold:
    """Open rectangular retention walls around a PCB/battery pocket."""
    parts: list[m3d.Manifold] = []
    if "B" not in gap_sides:
        parts.append(box(w + 2 * t, t, zh, x0 - t, y0 - t, z0))
    if "T" not in gap_sides:
        parts.append(box(w + 2 * t, t, zh, x0 - t, y0 + h, z0))
    if "L" not in gap_sides:
        parts.append(box(t, h + 2 * t, zh, x0 - t, y0 - t, z0))
    if "R" not in gap_sides:
        parts.append(box(t, h + 2 * t, zh, x0 + w, y0 - t, z0))
    return m3d.Manifold.batch_boolean(parts, m3d.OpType.Add)


def to_trimesh(m: m3d.Manifold) -> trimesh.Trimesh:
    mesh = m.to_mesh()
    verts = np.asarray(mesh.vert_properties[:, :3], dtype=np.float64)
    tris = np.asarray(mesh.tri_verts, dtype=np.int64)
    tm = trimesh.Trimesh(vertices=verts, faces=tris, process=False)
    trimesh.repair.fix_normals(tm)
    return tm


# =============================================================================
# 3. PART 1: FRONT BEZEL (printed face-down at Z = 0 on Ultimaker S3!)
# =============================================================================

def build_front_bezel() -> m3d.Manifold:
    """Build Front Bezel in assembled coordinates (front face at Z = OUTER_Z),
    then flip face-down onto Z = 0 for support-free Ultimaker S3 printing."""
    z_split = REAR_SHELL_Z  # 11.0 mm
    outer = rrect(OUTER_X, OUTER_Y, FRONT_SHELL_Z, CORNER_R, 0.0, 0.0, z_split)

    # Interior cavity (hollows out behind the front face while keeping strong outer rim)
    inner_cavity = rrect(
        OUTER_X - 2 * WALL_T,
        OUTER_Y - 2 * WALL_T,
        FRONT_SHELL_Z - FACE_T + 0.1,
        max(2.0, CORNER_R - WALL_T),
        WALL_T,
        WALL_T,
        z_split - 0.1,
    )
    shell = outer - inner_cavity

    # Alignment lip step around inner perimeter (1.0 mm wide x 1.2 mm tall) for clean clamshell seam
    lip_outer = rrect(
        OUTER_X - 2 * WALL_T - 0.3,
        OUTER_Y - 2 * WALL_T - 0.3,
        1.2,
        max(1.5, CORNER_R - WALL_T),
        WALL_T + 0.15,
        WALL_T + 0.15,
        z_split - 1.2,
    )
    lip_inner = rrect(
        OUTER_X - 2 * (WALL_T + 1.2),
        OUTER_Y - 2 * (WALL_T + 1.2),
        1.4,
        max(1.0, CORNER_R - WALL_T - 1.2),
        WALL_T + 1.2,
        WALL_T + 1.2,
        z_split - 1.3,
    )
    # Notch inner alignment lip above USB-C breakout boss so front bezel caps the U-slot cleanly
    usbc_lip_notch = box_c(USBC_FACE_W + 5.0, 4.0, 2.0, USBC_X, WALL_T + 0.8, z_split - 1.5)
    shell = shell + ((lip_outer - lip_inner) - usbc_lip_notch)

    # Screen retention frame behind front face (cradles 170.2 x 111.2 x 1.25 mm glass cleanly)
    # Screen sits at Z = OUTER_Z - FACE_T - PANEL_Z = 14.95 .. 16.20 mm
    panel_rim_h = 2.6
    panel_rim_z0 = OUTER_Z - FACE_T - panel_rim_h
    screen_walls = wall_frame(
        PANEL_X0, PANEL_Y0, PANEL_POCKET_X, PANEL_POCKET_Y, panel_rim_z0, panel_rim_h, t=1.6
    )
    # Notch in bottom screen wall for amber FPC ribbon exit (centered along 170.2 mm panel)
    fpc_cx = PANEL_X0 + PANEL_POCKET_X / 2.0
    fpc_notch = box_c(26.0, 5.0, panel_rim_h + 1.0, fpc_cx, PANEL_Y0 - 0.8, panel_rim_z0 - 0.2)
    shell = shell + (screen_walls - fpc_notch)

    # 6 perimeter M3 brass heat-set insert bosses extending down to split line
    bosses: list[m3d.Manifold] = []
    insert_holes: list[m3d.Manifold] = []
    for bx, by in CLAMP_PTS:
        bosses.append(cyl(7.6, FRONT_SHELL_Z - FACE_T, bx, by, z_split))
        insert_holes.append(cyl(M3_INSERT_D, M3_INSERT_DEPTH + 0.2, bx, by, z_split - 0.2))

    # Tactile keycap guide chimneys on inside of front bezel (S1-S4 + HOME)
    # Chimney extends 2.2 mm behind face to guide keycaps smoothly without wobble
    chimney_h = 2.2
    chimney_z0 = OUTER_Z - FACE_T - chimney_h
    for sy in SOFTKEY_YS:
        bosses.append(rrect(11.6, 17.6, chimney_h, 2.2, SOFTKEY_X - 5.8, sy - 8.8, chimney_z0))
    bosses.append(rrect(17.2, 12.2, chimney_h, 4.5, HOME_X - 8.6, HOME_Y - 6.1, chimney_z0))

    # Tactile switch carrier M2 mounting bosses (terminate at Z = 10.5 mm so 5 mm TACT plungers meet keycaps cleanly)
    carrier_seat_z = OUTER_Z - FACE_T - 0.7 - TACT_H  # 10.5 mm
    carrier_boss_h = (OUTER_Z - FACE_T) - carrier_seat_z  # 5.7 mm
    carrier_boss_pts = ((187.5, 114.5), (187.5, 14.5))
    for cx, cy in carrier_boss_pts:
        bosses.append(cyl(5.5, carrier_boss_h, cx, cy, carrier_seat_z))
        insert_holes.append(cyl(M2_INSERT_D, 4.2, cx, cy, carrier_seat_z - 0.2))

    # Adafruit ICS-43434 bottom-port mic mounting posts (2x M2 pilot bosses at 11.43 mm pitch along X)
    # Back face of ICS-43434 presses flush against front bezel face around the 2.0 mm acoustic pinhole.
    for dx in (-MIC_HOLE_PITCH / 2.0, MIC_HOLE_PITCH / 2.0):
        mx, my = MIC_X + dx, MIC_Y + 4.2
        bosses.append(cyl(4.6, 3.4, mx, my, OUTER_Z - FACE_T - 3.4))
        insert_holes.append(cyl(M2_PILOT_D, 3.4, mx, my, OUTER_Z - FACE_T - 3.5))

    shell = shell + m3d.Manifold.batch_boolean(bosses, m3d.OpType.Add)

    # Cutouts through front face (Z = OUTER_Z - FACE_T - 3.0 .. OUTER_Z + 0.5)
    cut_z0 = OUTER_Z - FACE_T - 3.0
    cut_h = FACE_T + 3.5
    cuts: list[m3d.Manifold] = list(insert_holes)

    # 1. Active display window (crisp slight chamfered look via clean inner opening)
    cuts.append(rrect(WIN_W, WIN_H, cut_h, 1.5, WIN_X0, WIN_Y0, cut_z0))

    # 2. S1-S4 rectangular keycap openings (8.6 x 14.6 mm for 8.0 x 14.0 mm keycaps)
    for sy in SOFTKEY_YS:
        cuts.append(rrect(8.6, 14.6, cut_h, 1.6, SOFTKEY_X - 4.3, sy - 7.3, cut_z0))

    # 3. HOME pill keycap opening (14.6 x 9.6 mm for 14.0 x 9.0 mm keycap)
    cuts.append(rrect(14.6, 9.6, cut_h, 4.2, HOME_X - 7.3, HOME_Y - 4.8, cut_z0))

    # 4. DFR0991 RGB PTT square glowing cap opening (16.2 x 16.2 mm for 15 x 15 mm cap)
    ptt_cut = PTT_CAP_W + PTT_CAP_CLEAR
    cuts.append(rrect(ptt_cut, ptt_cut, cut_h, 1.8, PTT_X - ptt_cut / 2.0, PTT_Y - ptt_cut / 2.0, cut_z0))

    # 5. EC11 rotary encoder shaft bore (Ø 8.4 mm)
    cuts.append(cyl(EC11_BORE_D, cut_h, EC11_X, EC11_Y, cut_z0))

    # 6. ICS-43434 front acoustic mic pinhole (Ø 2.2 mm) + tiny decorative countersink
    cuts.append(cyl(2.2, cut_h, MIC_X, MIC_Y, cut_z0))
    cuts.append(cyl(4.0, 0.6, MIC_X, MIC_Y, OUTER_Z - 0.5))

    # Note: USB-C faceplate (Z = 2.6..10.0 mm) stays completely inside Rear Shell (< 11.0 mm split seam).

    shell = shell - m3d.Manifold.batch_boolean(cuts, m3d.OpType.Add)

    # Flip face-down onto Z = 0 for clean support-free printing on Ultimaker S3
    shell = shell.rotate([180.0, 0.0, 0.0]).translate([0.0, OUTER_Y, OUTER_Z])
    return shell


# =============================================================================
# 4. PART 2: REAR ELECTRONICS SHELL (printed back-down at Z = 0 on Ultimaker S3!)
# =============================================================================

def build_rear_shell() -> m3d.Manifold:
    """Build Rear Shell housing LiPo, HAT Rev2.3, FireBeetle, PCF8574, Amp, 40mm Speaker,
    DFR0991 PTT, EC11 encoder, u.FL antenna pocket, and panel-mount USB-C port."""
    outer = rrect(OUTER_X, OUTER_Y, REAR_SHELL_Z, CORNER_R, 0.0, 0.0, 0.0)
    cavity = rrect(
        OUTER_X - 2 * WALL_T,
        OUTER_Y - 2 * WALL_T,
        REAR_SHELL_Z - BACK_T + 0.2,
        max(2.0, CORNER_R - WALL_T),
        WALL_T,
        WALL_T,
        BACK_T,
    )
    shell = outer - cavity

    additions: list[m3d.Manifold] = []
    cuts: list[m3d.Manifold] = []

    # 1. 6x M3 perimeter screw bosses with recessed counterbores on back face
    for bx, by in CLAMP_PTS:
        additions.append(cyl(7.6, REAR_SHELL_Z - BACK_T, bx, by, BACK_T))
        cuts.append(cyl(M3_CLEAR_D, REAR_SHELL_Z + 1.0, bx, by, -0.5))
        cuts.append(cyl(M3_HEAD_D, M3_HEAD_DEPTH + 0.2, bx, by, -0.2))

    # 2. LiPo 505573 (75 x 55 x 5.5 mm) protective walled bay (open right side for JST wire)
    additions.append(wall_frame(LIPO_X0, LIPO_Y0, LIPO_W, LIPO_H, BACK_T, 5.2, t=1.6, gap_sides="R"))
    # Gentle interior support ribs on top of LiPo wall (clear of 5.5 mm battery, protect glass!)
    additions.append(box(74.0, 1.6, 5.2, LIPO_X0 + 1.5, LIPO_Y0 - 1.6, BACK_T))

    # 3. 40 mm Speaker circular retention ring + rear acoustic grille slots
    additions.append(cyl(SPK_D + 3.2, 4.8, SPK_X, SPK_Y, BACK_T) - cyl(SPK_D, 5.2, SPK_X, SPK_Y, BACK_T - 0.1))
    # Wire exit slot on right edge of speaker ring toward DFR0954 amp
    cuts.append(box_c(6.0, 10.0, 5.5, SPK_X + SPK_D / 2.0 + 0.8, SPK_Y, BACK_T + 0.8))
    # 5 parallel acoustic grille slots through back wall under speaker
    for dy in (-12.0, -6.0, 0.0, 6.0, 12.0):
        slot_len = 26.0 if abs(dy) < 10.0 else 18.0
        cuts.append(stadium(slot_len, 2.4, BACK_T + 1.0, SPK_X, SPK_Y + dy, -0.5))

    # 4. DFR0954 MAX98357A Amp retention walls (18 x 18 mm)
    additions.append(wall_frame(AMP_X0, AMP_Y0, AMP_W, AMP_H, BACK_T, 4.0, t=1.5, gap_sides="T"))

    # 5. Waveshare Driver HAT Rev2.3 (65 x 30 x 9.3 mm) — 4x M2 standoffs (1.0 mm tall so 9.3 mm HAT fits cleanly)
    hat_cx = HAT_X0 + HAT_W / 2.0
    hat_cy = HAT_Y0 + HAT_H / 2.0
    for sx in (-HAT_HOLE_DX / 2.0, HAT_HOLE_DX / 2.0):
        for sy in (-HAT_HOLE_DY / 2.0, HAT_HOLE_DY / 2.0):
            hx, hy = hat_cx + sx, hat_cy + sy
            additions.append(cyl(4.8, 1.4, hx, hy, BACK_T))
            cuts.append(cyl(M2_PILOT_D, 2.2, hx, hy, BACK_T - 0.4))
    # Low locating corner lips around HAT
    additions.append(wall_frame(HAT_X0, HAT_Y0, HAT_W, HAT_H, BACK_T, 2.2, t=1.4, gap_sides="TR"))

    # 6. FireBeetle 2 ESP32-S3 V1.2 (60 x 25 x 7.0 mm) — 4x M2 standoffs (2.2 mm tall)
    fb_cx = FB_X0 + FB_W / 2.0
    fb_cy = FB_Y0 + FB_H / 2.0
    for sx in (-FB_HOLE_DX / 2.0, FB_HOLE_DX / 2.0):
        for sy in (-FB_HOLE_DY / 2.0, FB_HOLE_DY / 2.0):
            fx, fy = fb_cx + sx, fb_cy + sy
            additions.append(cyl(4.8, 2.4, fx, fy, BACK_T))
            cuts.append(cyl(M2_PILOT_D, 3.0, fx, fy, BACK_T - 0.3))
    # Small recessed RST access pinhole near FireBeetle right corner (USB-C / RST end)
    cuts.append(cyl(2.0, BACK_T + 1.0, FB_X0 + FB_W - 5.0, FB_Y0 + 3.5, -0.5))

    # 7. HW-171 PCF8574 I2C IO Expander pocket (48 x 16 x 10 mm)
    additions.append(wall_frame(PCF_X0, PCF_Y0, PCF_W, PCF_H, BACK_T, 3.5, t=1.5, gap_sides="R"))

    # 8. 2.4 GHz u.FL stick-on PCB antenna channel along top interior edge (away from LiPo foil!)
    additions.append(box(64.0, 1.4, 3.0, 88.0, OUTER_Y - WALL_T - 7.5, BACK_T))

    # 9. DFR0991 RGB PTT button M3 standoffs (PCB 32 x 37 mm, 12 mm to cap base + 5 mm cap = 17 mm)
    # Stand-off height 2.0 mm -> PCB bottom at Z = 4.0 -> cap base at Z = 16.0 -> cap protrudes 3.0 mm above Z=18.0!
    ptt_standoff_h = 2.0
    for sx in (-PTT_HOLE_DX / 2.0, PTT_HOLE_DX / 2.0):
        for sy in (-PTT_HOLE_DY / 2.0, PTT_HOLE_DY / 2.0):
            px, py = PTT_X + sx, PTT_Y + sy
            additions.append(cyl(6.8, ptt_standoff_h, px, py, BACK_T))
            cuts.append(cyl(M3_INSERT_D, ptt_standoff_h + BACK_T - 0.6, px, py, 0.8))

    # 10. EC11 Rotary Encoder M3 standoffs (25 mm ear pitch along Y, shaft 19.5 mm)
    # Stand-off height 1.6 mm -> PCB bottom at Z = 3.6 -> shaft tip at Z = 23.1 mm (protrudes 5.1 mm above front bezel!)
    ec11_standoff_h = 1.6
    for sy in (-EC11_EAR_PITCH / 2.0, EC11_EAR_PITCH / 2.0):
        ex, ey = EC11_X, EC11_Y + sy
        additions.append(cyl(6.8, ec11_standoff_h, ex, ey, BACK_T))
        cuts.append(cyl(M3_INSERT_D, ec11_standoff_h + BACK_T - 0.6, ex, ey, 0.8))

    # 11. Panel-mount USB-C breakout pocket on bottom outer wall (X = USBC_X, Y = 0)
    # Bridge-free top-open U-slot (Z = 3.4..11.0 mm) capped flush by the Front Bezel seam!
    additions.append(box_c(USBC_FACE_W + 4.4, 4.0, REAR_SHELL_Z - BACK_T, USBC_X, WALL_T + 1.5, BACK_T))
    usbc_shelf_z = REAR_SHELL_Z - USBC_FACE_H  # 3.4 mm
    usbc_screw_z = usbc_shelf_z + 3.6          # 7.0 mm (centered on 7.0 mm faceplate)
    # Top-open PCB pass-through U-slit (13.4 mm wide, Z = 3.8..11.5 mm)
    cuts.append(box_c(USBC_PORT_W, WALL_T + 6.0, USBC_PORT_H + 1.0, USBC_X, WALL_T, usbc_shelf_z + 0.4))
    # Top-open flush outer faceplate recess (20.6 mm wide, 1.8 mm deep, Z = 3.4..11.5 mm)
    cuts.append(box_c(USBC_FACE_W, 1.8, USBC_FACE_H + 1.0, USBC_X, 0.8, usbc_shelf_z))
    # 2x M2 mounting holes on faceplate flange (horizontal along Y into solid cheeks flanking the U-slit)
    for dx in (-USBC_HOLE_PITCH / 2.0, USBC_HOLE_PITCH / 2.0):
        hole = cyl(M2_PILOT_D, 8.0, 0.0, 0.0, 0.0).rotate([-90.0, 0.0, 0.0]).translate([USBC_X + dx, -0.5, usbc_screw_z])
        cuts.append(hole)

    # 12. Two recessed kneeboard elastic strap slots in open floor corridor (X=89 mm, clear of all PCBs/LiPo/speaker)
    for sy in (52.0, 96.0):
        cuts.append(stadium(3.4, 20.0, BACK_T + 0.8, 89.5, sy, -0.4))

    # 13. Protective interior divider post between LiPo and FireBeetle (supports EVA cushion behind glass)
    additions.append(box(2.0, 16.0, REAR_SHELL_Z - BACK_T, 88.5, 67.0, BACK_T))

    shell = shell + m3d.Manifold.batch_boolean(additions, m3d.OpType.Add)
    shell = shell - m3d.Manifold.batch_boolean(cuts, m3d.OpType.Add)
    return shell


# =============================================================================
# 5. PART 3: INTERNAL TACTILE SWITCH CARRIER (holds 5x 6x6x5 mm TACT switches)
# =============================================================================

def build_tact_carrier() -> m3d.Manifold:
    """Snap-in internal switch carrier holding S1-S4 and HOME 6x6x5 mm tactile switches
    at exact alignment behind the front bezel keycap chimneys. Screws into the 2x M2 front bezel bosses."""
    # Carrier sits inside front bezel at Z = 11.4 .. 13.4 mm (switch tops at 11.4 + 5.0 = 16.4?
    # Let's place switch base seat at carrier top so plunger sits cleanly under keycap stem!)
    # Printed flat on Z = 0 (total carrier thickness = 4.6 mm: 2.0 mm backing plate + 2.6 mm switch pockets).
    plate_t = 2.0
    pocket_h = 2.6
    # Main vertical spine covering S1-S4 (X = 174.5..189.5, Y = 11.0..118.0) + horizontal tab for HOME (X = 188..203, Y = 58..71)
    spine = rrect(16.5, 107.0, plate_t, 2.5, 174.2, 11.0, 0.0)
    home_tab = rrect(19.0, 13.0, plate_t, 2.5, 187.0, HOME_Y - 6.5, 0.0)
    base = spine + home_tab

    pockets: list[m3d.Manifold] = []
    cuts: list[m3d.Manifold] = []
    sw_pts = [(SOFTKEY_X, sy) for sy in SOFTKEY_YS] + [(HOME_X, HOME_Y)]
    sw_inner = TACT_W + TACT_SOCKET_CLEAR
    for sx, sy in sw_pts:
        # Retention socket walls around each 6x6 mm tactile switch (7.4 x 7.4 mm cavity)
        pockets.append(box_c(sw_inner + 2.2, sw_inner + 2.2, pocket_h, sx, sy, plate_t))
        cuts.append(box_c(sw_inner, sw_inner, pocket_h + 0.4, sx, sy, plate_t - 0.1))
        # Through-slots for the 4 tactile switch legs (contained cleanly inside 7.4 x 7.4 mm cavity)
        cuts.append(box_c(2.0, 7.2, plate_t + 0.6, sx - 2.45, sy, -0.5))
        cuts.append(box_c(2.0, 7.2, plate_t + 0.6, sx + 2.45, sy, -0.5))

    # 2x M2 mounting screw holes matching front bezel carrier bosses
    for cx, cy in ((187.5, 114.5), (187.5, 14.5)):
        cuts.append(cyl(2.4, plate_t + 1.0, cx, cy, -0.5))

    carrier = (base + m3d.Manifold.batch_boolean(pockets, m3d.OpType.Add)) - m3d.Manifold.batch_boolean(cuts, m3d.OpType.Add)
    # Shift near origin for clean Cura bed placement
    carrier = carrier.translate([-174.2, -11.0, 0.0])
    return carrier


# =============================================================================
# 6. PART 4: KEYCAPS (4x S1-S4 + 1x HOME) + LOW-PROFILE EC11 AVIONICS KNOB
# =============================================================================

def build_keycaps_and_knob() -> m3d.Manifold:
    """Print-in-one-plate set of 4x rectangular softkey caps (S1-S4), 1x pill HOME cap,
    and 1x low-profile knurled EC11 D-shaft avionics knob."""
    parts: list[m3d.Manifold] = []

    # 4x S1-S4 flanged keycaps (cap 7.8 x 13.8 x 4.2 mm + bottom flange 10.2 x 16.2 x 1.0 mm)
    # Printed flange-down at Z = 0 for clean smooth top faces!
    for i in range(4):
        ox = i * 16.0
        flange = rrect(10.2, 16.2, 1.0, 1.8, ox, 0.0, 0.0)
        stem = rrect(7.8, 13.8, 4.2, 1.4, ox + 1.2, 1.2, 1.0)
        # Underside recess to seat cleanly over 3.5 mm tactile switch plunger
        recess = cyl(3.9, 1.2, ox + 5.1, 8.1, -0.1)
        parts.append((flange + stem) - recess)

    # 1x HOME pill keycap (cap 13.8 x 8.8 x 4.2 mm + flange 16.2 x 11.2 x 1.0 mm)
    hx = 68.0
    h_flange = rrect(16.2, 11.2, 1.0, 4.4, hx, 2.5, 0.0)
    h_stem = rrect(13.8, 8.8, 4.2, 3.8, hx + 1.2, 3.7, 1.0)
    h_recess = cyl(3.9, 1.2, hx + 8.1, 8.1, -0.1)
    parts.append((h_flange + h_stem) - h_recess)

    # 1x Low-profile avionics knurled EC11 D-shaft knob (Ø 16 mm x 9.5 mm tall)
    kx, ky = 100.0, 8.5
    knob = cyl(16.0, 9.5, kx, ky, 0.0)
    # 18 knurling flutes around perimeter
    flutes: list[m3d.Manifold] = []
    for k in range(18):
        ang = 2.0 * math.pi * k / 18.0
        flutes.append(cyl(1.4, 8.6, kx + 8.2 * math.cos(ang), ky + 8.2 * math.sin(ang), 0.6, segs=12))
    # D-shaft bore (Ø 6.25 mm with 4.7 mm flat for snug press-fit on standard 6.0 mm EC11 D-shaft)
    d_bore = cyl(6.25, 7.6, kx, ky, -0.1) - box(8.0, 4.0, 8.0, kx - 4.0, ky + 1.55, -0.2)
    knob = knob - m3d.Manifold.batch_boolean(flutes, m3d.OpType.Add) - d_bore
    parts.append(knob)

    return m3d.Manifold.batch_boolean(parts, m3d.OpType.Add)


# =============================================================================
# 7. PART 5: 30-DEGREE DUAL-ORIENTATION WEIGHTED DESK DOCK
# =============================================================================

def build_desk_dock() -> m3d.Manifold:
    """30-degree angled desk stand supporting BOTH Landscape (under MSFS monitor)
    and Portrait (study reading) with a bottom USB-C cable pass-through channel."""
    dock_w = 112.0   # Supports both 128 mm Portrait width and 218 mm Landscape length stably
    dock_d = 88.0
    base_h = 14.0
    back_h = 64.0

    # Solid weighted base
    base = rrect(dock_w, dock_d, base_h, 6.0, 0.0, 0.0, 0.0)

    # 28-degree reclined backrest fully supported over the base footprint
    backrest = box(dock_w - 12.0, 9.0, back_h, 6.0, 0.0, 0.0)
    backrest = backrest.rotate([-28.0, 0.0, 0.0]).translate([0.0, 34.0, 8.0])
    # Trim backrest below Z = 0 and behind dock_d
    backrest = backrest - box(dock_w + 10.0, dock_d + 40.0, 30.0, -5.0, -20.0, -30.0)

    # Front lip (keeps 18.0 mm thick tablet seated cleanly at 28 deg angle)
    front_lip = rrect(dock_w - 8.0, 7.0, 12.0, 3.0, 4.0, 6.0, base_h - 1.0)

    dock = base + backrest + front_lip

    # Cradle groove for 18.0 mm thick tablet (+ 1.4 mm felt/fit clearance = 19.4 mm)
    groove = box(dock_w + 4.0, 19.4, 10.0, -2.0, 13.5, base_h - 4.0)
    # USB-C charging cable pass-through channel exiting rear of dock
    cable_slot = box_c(18.0, dock_d + 6.0, 9.0, dock_w / 2.0, dock_d / 2.0, -0.2)
    cable_drop = box_c(18.0, 26.0, base_h + 4.0, dock_w / 2.0, 22.0, -0.2)
    # Hollow underside weighting pocket (for coins/washers + optional adhesive rubber feet)
    weight_pocket = rrect(dock_w - 28.0, 26.0, 9.0, 4.0, 14.0, 44.0, -0.2)

    dock = dock - groove - cable_slot - cable_drop - weight_pocket
    return dock


# =============================================================================
# 8. PART 6: 15-MINUTE ULTIMAKER S3 TOLERANCE FIT TEST COUPON
# =============================================================================

def build_fit_test_coupon() -> m3d.Manifold:
    """Compact 68 x 38 x 10.2 mm print-first calibration coupon to verify every critical fit
    on your Ultimaker S3 before printing the full clamshell (~15 min print):
      - DFR0991 16.7 x 16.7 mm square cap window
      - EC11 Ø 8.4 mm shaft bore
      - 6 x 6 mm tactile switch retention socket (7.4 x 7.4 mm cavity)
      - M3 (Ø 4.5 mm) & M2 (Ø 3.3 mm) heat-set insert test bores
      - Panel-mount USB-C 20.4 x 8.4 mm faceplate recess + 9.4 x 4.2 mm port slot
    """
    plate = rrect(68.0, 38.0, 4.6, 3.0, 0.0, 0.0, 0.0)
    # Tactile switch socket walls (matches build_tact_carrier exactly)
    sw_inner = TACT_W + TACT_SOCKET_CLEAR
    sw_box = box_c(sw_inner + 2.2, sw_inner + 2.2, 2.6, 56.0, 26.0, 4.6)
    # USB-C test wall on front edge (top-open bridge-free U-slot matching build_rear_shell!)
    usbc_wall_h = 9.6  # Shelf at Z = 2.0 mm -> 7.6 mm tall top-open faceplate U-slot
    usbc_wall = box(25.0, 4.5, usbc_wall_h, 21.5, 0.0, 0.0)
    coupon = plate + sw_box + usbc_wall

    ptt_cut = PTT_CAP_W + PTT_CAP_CLEAR
    usbc_shelf_z = usbc_wall_h - USBC_FACE_H  # 2.0 mm
    usbc_screw_z = usbc_shelf_z + 3.6         # 5.6 mm

    cuts: list[m3d.Manifold] = [
        # DFR0991 square cap window (matches build_front_bezel dynamically)
        rrect(ptt_cut, ptt_cut, 6.0, 1.8, 13.1 - ptt_cut / 2.0, 24.1 - ptt_cut / 2.0, -0.5),
        # EC11 shaft bore
        cyl(EC11_BORE_D, 6.0, 34.0, 25.0, -0.5),
        # Tactile switch socket cavity + leg slots (matches build_tact_carrier dynamically)
        box_c(sw_inner, sw_inner, 3.0, 56.0, 26.0, 4.5),
        box_c(2.0, 7.2, 5.2, 56.0 - 2.45, 26.0, -0.5),
        box_c(2.0, 7.2, 5.2, 56.0 + 2.45, 26.0, -0.5),
        # M3 & M2 heat-set insert bores
        cyl(M3_INSERT_D, 5.5, 10.0, 7.5, -0.5),
        cyl(M2_INSERT_D, 5.5, 56.0, 10.0, -0.5),
        # USB-C bridge-free top-open faceplate U-recess + 13.4 mm PCB U-slit + 2x M2 pilot holes
        box_c(USBC_FACE_W, 1.8, USBC_FACE_H + 1.0, 34.0, 0.8, usbc_shelf_z),
        box_c(USBC_PORT_W, 7.0, USBC_PORT_H + 1.0, 34.0, 2.0, usbc_shelf_z + 0.4),
        cyl(M2_PILOT_D, 7.0, 0.0, 0.0, 0.0).rotate([-90.0, 0.0, 0.0]).translate([34.0 - USBC_HOLE_PITCH / 2.0, -0.5, usbc_screw_z]),
        cyl(M2_PILOT_D, 7.0, 0.0, 0.0, 0.0).rotate([-90.0, 0.0, 0.0]).translate([34.0 + USBC_HOLE_PITCH / 2.0, -0.5, usbc_screw_z]),
    ]
    return coupon - m3d.Manifold.batch_boolean(cuts, m3d.OpType.Add)


# =============================================================================
# 9. RENDER ORTHOGRAPHIC + 3D DIAGNOSTIC PREVIEW SHEETS (PURE PILLOW + NUMPY)
# =============================================================================

def render_mesh_preview(
    tm: trimesh.Trimesh,
    out_png: Path,
    title: str,
    elev_deg: float = 32.0,
    azim_deg: float = -38.0,
    img_size: tuple[int, int] = (900, 620),
) -> None:
    """Fast shaded wireframe/face software rasterizer for visual verification."""
    w, h = img_size
    img = Image.new("RGB", (w, h), (244, 246, 249))
    draw = ImageDraw.Draw(img)

    verts = tm.vertices - tm.centroid
    az = math.radians(azim_deg)
    el = math.radians(elev_deg)
    rz = np.array([[math.cos(az), -math.sin(az), 0], [math.sin(az), math.cos(az), 0], [0, 0, 1]])
    rx = np.array([[1, 0, 0], [0, math.cos(el), -math.sin(el)], [0, math.sin(el), math.cos(el)]])
    rot = rx @ rz
    rv = verts @ rot.T

    span_x = max(1e-3, float(rv[:, 0].max() - rv[:, 0].min()))
    span_y = max(1e-3, float(rv[:, 1].max() - rv[:, 1].min()))
    scale = min((w - 80) / span_x, (h - 110) / span_y)
    cx = (rv[:, 0].min() + rv[:, 0].max()) * 0.5
    cy = (rv[:, 1].min() + rv[:, 1].max()) * 0.5

    proj_x = (rv[:, 0] - cx) * scale + w * 0.5
    proj_y = -(rv[:, 1] - cy) * scale + h * 0.54

    faces = tm.faces
    v0 = rv[faces[:, 0]]
    v1 = rv[faces[:, 1]]
    v2 = rv[faces[:, 2]]
    fnorm = np.cross(v1 - v0, v2 - v0)
    flens = np.linalg.norm(fnorm, axis=1, keepdims=True)
    fnorm = fnorm / np.maximum(flens, 1e-9)

    # Back-face cull & painter's sort by mean Z
    visible = fnorm[:, 2] > -0.05
    vis_idx = np.where(visible)[0]
    depths = (v0[vis_idx, 2] + v1[vis_idx, 2] + v2[vis_idx, 2]) / 3.0
    order = vis_idx[np.argsort(depths)]

    light = np.array([0.38, 0.52, 0.77])
    light /= np.linalg.norm(light)

    for fi in order:
        i0, i1, i2 = faces[fi]
        ndotl = float(np.clip(np.dot(fnorm[fi], light), 0.0, 1.0))
        shade = int(52 + 148 * (0.28 + 0.72 * ndotl))
        col = (shade - 10, shade - 4, min(255, shade + 6))
        poly = [
            (float(proj_x[i0]), float(proj_y[i0])),
            (float(proj_x[i1]), float(proj_y[i1])),
            (float(proj_x[i2]), float(proj_y[i2])),
        ]
        draw.polygon(poly, fill=col)

    ext = tm.extents
    draw.rectangle([0, 0, w, 40], fill=(24, 30, 40))
    draw.text(
        (16, 13),
        f"{title}   |   {ext[0]:.1f} x {ext[1]:.1f} x {ext[2]:.1f} mm   |   Watertight: {tm.is_watertight}",
        fill=(255, 255, 255),
    )
    img.save(out_png)


def render_2d_layout_blueprint(out_png: Path) -> None:
    """Draw a 1:1 annotated internal & external mechanical blueprint PNG for quick verification."""
    scale = 4.0  # 4 px per mm
    pad = 40
    w = int(OUTER_X * scale + 2 * pad)
    h = int(OUTER_Y * scale + 2 * pad + 60)
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)

    def px(x: float, y: float) -> tuple[float, float]:
        return pad + x * scale, h - pad - y * scale

    def rect_mm(x0: float, y0: float, rw: float, rh: float, **kw) -> None:
        p0 = px(x0, y0 + rh)
        p1 = px(x0 + rw, y0)
        d.rectangle([p0[0], p0[1], p1[0], p1[1]], **kw)

    d.rectangle([0, 0, w, 42], fill=(20, 28, 38))
    d.text(
        (16, 14),
        f"CABRI G2 E-INK TABLET - INTERNAL & BEZEL LAYOUT ({OUTER_X:.0f} x {OUTER_Y:.0f} x {OUTER_Z:.0f} mm - Ultimaker S3 Ready)",
        fill=(255, 255, 255),
    )

    # Outer outline
    rect_mm(0, 0, OUTER_X, OUTER_Y, outline=(0, 0, 0), width=3)
    # Screen pocket & active window
    rect_mm(PANEL_X0, PANEL_Y0, PANEL_POCKET_X, PANEL_POCKET_Y, outline=(140, 140, 140), width=2)
    rect_mm(WIN_X0, WIN_Y0, WIN_W, WIN_H, fill=(242, 246, 250), outline=(40, 90, 160), width=2)
    d.text(px(WIN_X0 + 8, WIN_Y0 + WIN_H - 6), "Waveshare 7.5\" V2 Active Area (163.2 x 97.9 mm)", fill=(40, 90, 160))

    # Rear electronics (dashed/tinted inside screen footprint)
    rect_mm(LIPO_X0, LIPO_Y0, LIPO_W, LIPO_H, fill=(255, 243, 210), outline=(190, 130, 20), width=2)
    d.text(px(LIPO_X0 + 4, LIPO_Y0 + LIPO_H - 6), "LiPo 505573 2500mAh (75x55x5.5)", fill=(150, 95, 0))

    r_spk = (SPK_D / 2.0) * scale
    scx, scy = px(SPK_X, SPK_Y)
    d.ellipse([scx - r_spk, scy - r_spk, scx + r_spk, scy + r_spk], fill=(230, 238, 248), outline=(50, 80, 140), width=2)
    d.text((scx - 42, scy - 6), "40mm Speaker", fill=(30, 60, 120))

    rect_mm(AMP_X0, AMP_Y0, AMP_W, AMP_H, fill=(230, 248, 230), outline=(40, 130, 60), width=2)
    d.text(px(AMP_X0 + 2, AMP_Y0 + AMP_H - 4), "DFR0954", fill=(20, 100, 40))

    rect_mm(HAT_X0, HAT_Y0, HAT_W, HAT_H, fill=(220, 235, 255), outline=(30, 90, 190), width=2)
    d.text(px(HAT_X0 + 4, HAT_Y0 + HAT_H - 6), "Waveshare Driver HAT Rev2.3 (65x30x9.3)", fill=(20, 60, 150))

    rect_mm(FB_X0, FB_Y0, FB_W, FB_H, fill=(225, 245, 235), outline=(20, 120, 80), width=2)
    d.text(px(FB_X0 + 4, FB_Y0 + FB_H - 6), "FireBeetle 2 ESP32-S3 (60x25x7)", fill=(15, 90, 60))

    rect_mm(PCF_X0, PCF_Y0, PCF_W, PCF_H, fill=(245, 232, 255), outline=(120, 50, 170), width=2)
    d.text(px(PCF_X0 + 4, PCF_Y0 + PCF_H - 4), "PCF8574 HW-171 (48x16)", fill=(90, 30, 140))

    # USB-C panel mount
    rect_mm(USBC_X - USBC_FACE_W / 2.0, -0.5, USBC_FACE_W, 13.0, fill=(255, 220, 220), outline=(190, 30, 30), width=2)
    d.text(px(USBC_X - 9, 10), "USB-C", fill=(170, 20, 20))

    # Control bezel components
    for idx, sy in enumerate(SOFTKEY_YS, start=1):
        rect_mm(SOFTKEY_X - 4.3, sy - 7.3, 8.6, 14.6, fill=(235, 235, 235), outline=(0, 0, 0), width=2)
        d.text(px(SOFTKEY_X - 2.5, sy + 2), f"S{idx}", fill=(0, 0, 0))

    # PTT PCB & glowing cap
    ptt_cut = PTT_CAP_W + PTT_CAP_CLEAR
    rect_mm(PTT_X - 16.0, PTT_Y - 18.5, 32.0, 37.0, outline=(180, 70, 70), width=1)
    rect_mm(PTT_X - ptt_cut / 2.0, PTT_Y - ptt_cut / 2.0, ptt_cut, ptt_cut, fill=(255, 215, 215), outline=(180, 0, 0), width=2)
    d.text(px(PTT_X - 5.5, PTT_Y + 2), "PTT", fill=(160, 0, 0))

    # HOME + MIC
    rect_mm(HOME_X - 7.3, HOME_Y - 4.8, 14.6, 9.6, fill=(235, 235, 235), outline=(0, 0, 0), width=2)
    d.text(px(HOME_X - 6, HOME_Y + 2), "HOME", fill=(0, 0, 0))
    rect_mm(MIC_X - 8.5, MIC_Y - 6.5, 17.0, 13.0, outline=(0, 120, 140), width=1)
    mcx, mcy = px(MIC_X, MIC_Y)
    d.ellipse([mcx - 5, mcy - 5, mcx + 5, mcy + 5], fill=(0, 120, 140))
    d.text((mcx + 8, mcy - 6), "MIC", fill=(0, 110, 130))

    # EC11
    rect_mm(EC11_X - 14.0, EC11_Y - 9.0, 28.0, 18.0, outline=(80, 80, 180), width=1)
    ecx, ecy = px(EC11_X, EC11_Y)
    d.ellipse([ecx - 30, ecy - 30, ecx + 30, ecy + 30], fill=(225, 225, 245), outline=(40, 40, 150), width=2)
    d.text((ecx - 14, ecy - 6), "EC11", fill=(30, 30, 120))

    # 6x M3 clamp bosses
    for bx, by in CLAMP_PTS:
        cx, cy = px(bx, by)
        d.ellipse([cx - 10, cy - 10, cx + 10, cy + 10], fill=(255, 200, 80), outline=(120, 80, 0), width=2)

    img.save(out_png)


def main() -> None:
    enc_dir = Path(__file__).resolve().parent
    stl_dir = enc_dir / "stl"
    prev_dir = enc_dir / "previews"
    stl_dir.mkdir(parents=True, exist_ok=True)
    prev_dir.mkdir(parents=True, exist_ok=True)

    parts = [
        ("cabri_front_bezel", "Front Bezel (Print Face-Down)", build_front_bezel(), (38.0, -35.0)),
        ("cabri_rear_shell", "Rear Electronics Shell (Print Back-Down)", build_rear_shell(), (42.0, -35.0)),
        ("cabri_tact_carrier", "Internal Tactile Switch Carrier", build_tact_carrier(), (40.0, -35.0)),
        ("cabri_keycaps_set", "Keycaps (S1-S4, HOME) + EC11 Knob", build_keycaps_and_knob(), (35.0, -35.0)),
        ("cabri_desk_dock", "30-deg Dual-Orientation Desk Dock", build_desk_dock(), (28.0, -42.0)),
        ("cabri_fit_test_coupon", "15-Min Fit Tolerance Test Coupon", build_fit_test_coupon(), (36.0, -35.0)),
    ]

    for stem, title, solid, (el, az) in parts:
        tm = to_trimesh(solid)
        assert tm.is_watertight, f"{stem} is NOT watertight!"
        assert tm.is_volume, f"{stem} is NOT a valid closed volume!"
        stl_path = stl_dir / f"{stem}.stl"
        tm.export(stl_path, file_type="stl")
        render_mesh_preview(tm, prev_dir / f"{stem}.png", title, elev_deg=el, azim_deg=az)
        ext = tm.extents
        print(
            f"[OK] {stl_path.name:28s}  {ext[0]:5.1f} x {ext[1]:5.1f} x {ext[2]:4.1f} mm  "
            f"({len(tm.faces):6d} tris, vol={tm.volume / 1000:.1f} cm3, watertight={tm.is_watertight})"
        )

    render_2d_layout_blueprint(prev_dir / "cabri_layout_blueprint.png")
    print(f"[OK] Saved layout blueprint & 3D previews to {prev_dir}")


if __name__ == "__main__":
    main()
