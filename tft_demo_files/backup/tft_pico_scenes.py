# tft_pico_scenes.py
#
# Animated scene classes for TFTPicoDisplay (ST7735S 80×160, RP2040).
#
# Usage:
#   from tft_pico_pio    import TFTPicoDisplay, PALETTE_PLASMA, PALETTE_FIRE
#   from tft_pico_scenes import PlasmaScene, StarFoxScene
#
#   disp = TFTPicoDisplay()
#
#   PlasmaScene(disp, text="HELLO WORLD").run()
#   StarFoxScene(disp, n_ships=3, n_buildings=4).run()
#
# Scene base class API:
#   scene.run(fps_every=60)        – block forever, print FPS every N frames
#   Override _draw(fb, frame, t_ms) to build a custom scene.

import math, time, random, micropython
from tft_pico_pio import TFTPicoDisplay, PALETTE_PLASMA, PALETTE_FIRE, PALETTE_OCEAN

# ── Fixed-point trig (×256, 256 steps = one revolution) ──────────────────────
_SIN = [int(math.sin(i * math.pi * 2 / 256) * 256) for i in range(256)]
_COS = [int(math.cos(i * math.pi * 2 / 256) * 256) for i in range(256)]

# ── RGB565 colour helper → (hi_byte, lo_byte) ─────────────────────────────────
def _c(r, g, b):
    v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return v >> 8, v & 0xFF

# ── Display dimensions (matches ST7735S 80×160 target) ───────────────────────
_W, _H = 80, 160

# Pre-zeroed frame used for fast black clear each tick via C-level memcpy
_BG = None   # allocated lazily by StarFoxScene; keeping name avoids stale refs

# ── Viper scan-line triangle fill ─────────────────────────────────────────────
@micropython.viper
def _tri(fb: ptr8,
         x0: int, y0: int, x1: int, y1: int, x2: int, y2: int,
         ch: int, cl: int):
    W_ = int(80); H_ = int(160)
    if y0 > y1:
        t=x0; x0=x1; x1=t; t=y0; y0=y1; y1=t
    if y0 > y2:
        t=x0; x0=x2; x2=t; t=y0; y0=y2; y2=t
    if y1 > y2:
        t=x1; x1=x2; x2=t; t=y1; y1=y2; y2=t
    if y2 < 0 or y0 >= H_: return
    h  = y2 - y0
    if h == 0: return
    h1 = y1 - y0; h2 = y2 - y1
    ys = y0 if y0 > 0 else 0
    ye = y2 if y2 < H_-1 else H_-1
    for y in range(ys, ye + 1):
        xa = x0 + (x2 - x0) * (y - y0) // h
        if y <= y1:
            xb = x0 + (x1 - x0) * (y - y0) // h1 if h1 != 0 else x1
        else:
            xb = x1 + (x2 - x1) * (y - y1) // h2 if h2 != 0 else x2
        if xa > xb:
            t=xa; xa=xb; xb=t
        xl = xa if xa > 0 else 0
        xr = xb if xb < W_-1 else W_-1
        if xl > xr: continue
        row = y * W_
        for x in range(xl, xr + 1):
            off = (row + x) * 2
            fb[off] = ch;  fb[off + 1] = cl

# ── 3D pipeline helpers ───────────────────────────────────────────────────────
_FOV   = 110
_CAM_Z = -280

def _wp(x, y, z):
    """World point → (sx, sy), or None if behind camera."""
    dz = z - _CAM_Z
    if dz < 1:  return None
    return (40 + x * _FOV // dz,  80 - y * _FOV // dz)

def _quad(fb, p0, p1, p2, p3, ch, cl):
    """Screen-space quad as two triangles.  Skips if any vertex is None."""
    if p0 is None or p1 is None or p2 is None or p3 is None:  return
    x0,y0=p0;  x1,y1=p1;  x2,y2=p2;  x3,y3=p3
    _tri(fb, x0,y0, x1,y1, x2,y2, ch, cl)
    _tri(fb, x0,y0, x2,y2, x3,y3, ch, cl)

def _proj(verts, ox, oy, oz):
    """Translate by (ox,oy,oz), then perspective-project.  Returns list of (sx,sy)|None."""
    out = []
    for x, y, z in verts:
        dz = (z + oz) - _CAM_Z
        if dz < 1:  out.append(None);  continue
        out.append((40 + (x + ox) * _FOV // dz,
                    80 - (y + oy) * _FOV // dz))
    return out

def _rot_y(verts, a):
    """Yaw rotation around Y axis (a = 0–255 LUT index)."""
    s = _SIN[a & 0xFF];  c = _COS[a & 0xFF]
    return [((x*c - z*s) >> 8, y, (x*s + z*c) >> 8) for x, y, z in verts]

def _rot_z(verts, a):
    """Roll rotation around Z axis — banks the player ship."""
    s = _SIN[a & 0xFF];  c = _COS[a & 0xFF]
    return [((x*c - y*s) >> 8, (x*s + y*c) >> 8, z) for x, y, z in verts]

# ── Building draw ─────────────────────────────────────────────────────────────

def _draw_building(fb, xi, xo, yt, yb, zf, zb, cf, cs):
    """
    Render one building: front face at z=zf + inner side wall (zf→zb).
    Shared inner corners are projected once (was 8 _wp calls, now 6).
    """
    cfh, cfl = cf;  csh, csl = cs
    p_itf = _wp(xi, yt, zf)   # inner-top-front  (shared by both faces)
    p_ibf = _wp(xi, yb, zf)   # inner-bot-front   (shared by both faces)
    _quad(fb, p_itf, _wp(xo,yt,zf), _wp(xo,yb,zf), p_ibf, cfh, cfl)
    _quad(fb, p_itf, _wp(xi,yt,zb), _wp(xi,yb,zb), p_ibf, csh, csl)

# ── HUD crosshair ────────────────────────────────────────────────────────────

def _draw_crosshair(fb):
    cx = 40;  cy = 80;  ch, cl = _c(55, 255, 55)
    for y in range(cy - 9, cy - 5):
        off = (y * _W + cx) * 2;  fb[off] = ch;  fb[off+1] = cl
    for y in range(cy + 5, cy + 9):
        off = (y * _W + cx) * 2;  fb[off] = ch;  fb[off+1] = cl
    for x in range(cx - 9, cx - 5):
        off = (cy * _W + x) * 2;  fb[off] = ch;  fb[off+1] = cl
    for x in range(cx + 5, cx + 9):
        off = (cy * _W + x) * 2;  fb[off] = ch;  fb[off+1] = cl

# ── Enemy ship model — Venomian Invader-I ─────────────────────────────────────
# 6 vertices / 8 triangles, CCW outward winding, backface-culled.

_EV = (
    (  0,   0,  80),   # 0  nose
    (  0,  22,   0),   # 1  dorsal peak
    (  0, -16,   0),   # 2  ventral keel
    (-88,  -6, -18),   # 3  left wing tip
    ( 88,  -6, -18),   # 4  right wing tip
    (  0,   0, -62),   # 5  tail
)

_G1=_c(30,230,55); _G2=_c(0,170,25); _G3=_c(0,100,12); _G4=_c(0,50,6)

_EF = (
    (0,4,1,_G1), (0,1,3,_G2),
    (0,2,4,_G2), (0,3,2,_G3),
    (1,4,5,_G3), (1,5,3,_G3),
    (2,5,4,_G4), (2,3,5,_G4),
)

def _draw_enemy(fb, ay, ox, oy, oz):
    scr = _proj(_rot_y(_EV, ay), ox, oy, oz)
    for v0, v1, v2, col in _EF:
        p0=scr[v0];  p1=scr[v1];  p2=scr[v2]
        if p0 is None or p1 is None or p2 is None:  continue
        x0,y0=p0;  x1,y1=p1;  x2,y2=p2
        if (x1-x0)*(y2-y0) - (x2-x0)*(y1-y0) >= 0:  continue   # backface
        _tri(fb, x0,y0, x1,y1, x2,y2, col[0], col[1])

# ── Player X-Wing model (rear view) ───────────────────────────────────────────
# 10 verts, 8 tris.  All faces rear-facing → no backface cull.
# Paint order: nose → wings → fuselage (back-to-front painter's algorithm).

_PV = (
    (  0,   3,   9),   # 0  nose (far)
    (  0,   1,  -2),   # 1  rear fuselage centre
    ( -3,   3,  -2),   # 2  UL fuselage corner
    (  3,   3,  -2),   # 3  UR fuselage corner
    ( -3,  -3,  -2),   # 4  LL fuselage corner
    (  3,  -3,  -2),   # 5  LR fuselage corner
    (-22,  15,  -5),   # 6  UL wing tip / engine
    ( 22,  15,  -5),   # 7  UR wing tip / engine
    (-22, -13,  -5),   # 8  LL wing tip / engine
    ( 22, -13,  -5),   # 9  LR wing tip / engine
)

_XW=_c(215,212,198); _XL=_c(175,172,160); _XM=_c(125,122,112); _XD=_c(80,78,72)

_PF = (
    (2, 0, 3, _XW), (4, 5, 0, _XD),   # nose panels
    (2, 6, 1, _XL), (3, 1, 7, _XL),   # upper wings
    (4, 1, 8, _XM), (5, 9, 1, _XM),   # lower wings
    (2, 3, 1, _XW), (4, 1, 5, _XD),   # rear fuselage
)

# ── Building colour pairs (front, side) ───────────────────────────────────────
_BC = (
    (_c(88, 94,100), _c(58,63,68)),
    (_c(82, 82, 88), _c(55,55,60)),
    (_c(72, 88, 94), _c(48,60,65)),
    (_c(94, 84, 74), _c(64,57,50)),
    (_c(58, 68, 88), _c(40,47,62)),
)

# Laser colours
_LB = _c(60, 140, 255)    # outer bolt
_LC = _c(200, 230, 255)   # bright core

# ═════════════════════════════════════════════════════════════════════════════
# CRT transition effect
# ═════════════════════════════════════════════════════════════════════════════
#
# Two-phase transition (~400 ms) between scenes:
#   Phase 1 — TV static  (~100 ms, 6 frames): fast LCG pseudo-random noise.
#   Phase 2 — CRT discharge (~300 ms, 18 frames): white rectangle collapses
#              vertically to a bright horizontal line at screen centre, then
#              vanishes — the classic CRT monitor power-off behaviour.

@micropython.viper
def _crt_static(fb: ptr8, seed: int):
    """Fill fb with pseudo-random black/white TV noise (LCG, one call per frame)."""
    s = seed
    n = int(80 * 160)
    for i in range(n):
        s = (s * int(1664525) + int(1013904223)) & int(0x7FFFFFFF)
        v = int(0xFF) if s & int(0x4000) else int(0x00)
        fb[i+i]   = v
        fb[i+i+1] = v


def crt_transition(disp):
    """
    Play the TV-static + CRT-discharge transition on `disp` (~400 ms).

    Safe to call between any two scenes: disables plasma and the draw
    callback for the duration, then leaves both cleared on exit so the
    next scene's __init__ starts from a known state.
    """
    W, H = 80, 160
    disp.disable_plasma()
    disp.clear_scroll_text()
    disp.set_draw_callback(None)   # tick() will not overwrite _comp

    # ── Phase 1: TV static ──────────────────────────────────────────────────
    seed = 0xA5F3
    for f in range(6):
        seed = (seed * 0x343FD + 0x269EC3) & 0xFFFFFF
        _crt_static(disp._comp, seed)
        disp.tick()

    # ── Phase 2: CRT discharge ──────────────────────────────────────────────
    # White bar shrinks from full-screen height to 0 over 18 frames,
    # always centred vertically — identical to a real CRT switching off.
    STEPS = 18
    wh, wl = TFTPicoDisplay.rgb(255, 255, 255)
    for step in range(STEPS + 1):
        bar_h = H - step * H // STEPS
        y0    = (H - bar_h) // 2
        disp.fill(0x00, 0x00)
        if bar_h > 0:
            disp.rect(0, y0, W, bar_h, wh, wl)
        disp.tick()


# ═════════════════════════════════════════════════════════════════════════════
# Scene base class
# ═════════════════════════════════════════════════════════════════════════════

class Scene:
    """
    Base class for all display scenes.

    Subclass and override _draw(fb, frame, t_ms) to build a custom scene.
    Call run() to start the frame loop; it blocks forever.

    Parameters
    ----------
    disp : TFTPicoDisplay, or None to create one with default pin mapping.
    """

    def __init__(self, disp=None):
        self.disp = disp or TFTPicoDisplay()

    def run(self, fps_every=60):
        """Block forever.  Prints FPS to REPL every fps_every frames."""
        self.disp.set_draw_callback(self._draw)
        self.disp.run(fps_every)

    def run_for(self, duration_ms, fps_every=60):
        """
        Run this scene for `duration_ms` milliseconds then return.
        Used by the main playlist loop to cycle between scenes.
        Clears the draw callback on exit so the next scene starts clean.
        """
        self.disp.set_draw_callback(self._draw)
        t0     = time.ticks_ms()
        t_fps  = t0
        f      = 0
        while time.ticks_diff(time.ticks_ms(), t0) < duration_ms:
            self.disp.tick()
            f += 1
            if fps_every and f % fps_every == 0:
                el = time.ticks_diff(time.ticks_ms(), t_fps)
                if el > 0:
                    print(str(fps_every * 1000 // el) + " fps")
                t_fps = time.ticks_ms()
        self.disp.set_draw_callback(None)

    def _draw(self, fb, frame, t_ms):
        """Override in subclass.  fb is the back buffer (bytearray, RGB565 BE)."""
        pass


# ═════════════════════════════════════════════════════════════════════════════
# PlasmaScene
# ═════════════════════════════════════════════════════════════════════════════

class PlasmaScene(Scene):
    """
    Animated plasma background with optional scrolling text overlay.

    Parameters
    ----------
    disp        : TFTPicoDisplay or None.
    palette     : colour-stop list for the plasma, or None → PALETTE_PLASMA.
                  Import PALETTE_FIRE / PALETTE_OCEAN from tft_pico_pio.
    speed       : palette phase increment per frame.
    text        : message for the vertical scrolling ticker, or None.
    text_x      : horizontal centre of the text band (pixels).
    text_speed  : pixels scrolled per frame.
    """

    def __init__(self, disp=None, palette=None, speed=2,
                 text=None, text_x=48, text_speed=4):
        super().__init__(disp)
        self.disp.enable_plasma(palette, speed)
        if text:
            self.disp.set_scroll_text(text, x=text_x, speed=text_speed)

    def run(self, fps_every=120):
        # Plasma is driven entirely by tick() — no draw callback needed.
        self.disp.run(fps_every)


# ═════════════════════════════════════════════════════════════════════════════
# StarFoxScene
# ═════════════════════════════════════════════════════════════════════════════

class StarFoxScene(Scene):
    """
    StarFox-style 3D corridor scene.

    · Venomian enemy fighters in V-formation, rotating and approaching.
    · Player X-Wing that strafes sinusoidally with roll banking.
    · Building canyon walls (gray/muted) scrolling toward the camera.
    · Blue laser bolts from upper wing tips with engine glow at all four pods.

    Parameters
    ----------
    disp         : TFTPicoDisplay or None.
    n_ships      : enemy fighters visible (1–5).
    n_stars      : background star count.
    n_buildings  : buildings per side (total = 2 × n_buildings).
    laser        : enable player laser fire.
    """

    _SLOTS = ((0,0), (-130,35), (130,35), (-240,70), (240,70))

    def __init__(self, disp=None, n_ships=3, n_stars=35,
                 n_buildings=4, laser=True):
        super().__init__(disp)
        self.disp.disable_plasma()
        self.disp.clear_scroll_text()
        self.n_ships  = min(max(1, n_ships), len(self._SLOTS))
        global _BG
        if _BG is None:
            _BG = bytearray(_W * _H * 2)   # zeroed clear buffer — only needed here
        self._las_on  = laser

        # Enemy ships
        random.seed(7)
        self._ships = [
            {'z': 500 + i * 170, 'ay': random.randint(0, 255)}
            for i in range(self.n_ships)
        ]

        # Stars
        random.seed(42)
        _star_cols = (
            _c(255,255,255), _c(255,255,255),
            _c(160,165,195), _c(160,165,195), _c(160,165,195),
            _c(70, 70, 95),  _c(70, 70, 95),  _c(70, 70, 95),
        )
        self._stars = [
            (random.randint(0,_W-1), random.randint(0,_H-1),
             random.choice(_star_cols)[0], random.choice(_star_cols)[1])
            for _ in range(n_stars)
        ]

        # Buildings
        self._blds = self._make_buildings(n_buildings)

        # Player ship state
        self._px  = 0     # world X position (strafe)
        self._pvx = 0     # velocity → banking roll
        self._st  = 0     # strafe sinusoid phase

        # Lasers: list of [screen_x, screen_y]
        self._las = []
        self._lt  = 0     # frames since last shot

    # ── Buildings ─────────────────────────────────────────────────────────────

    def _make_buildings(self, n_per_side):
        random.seed(13)
        blds    = []
        z_step  = 560 // max(1, n_per_side)
        for i in range(n_per_side):
            for xi, xo in ((-46, -78), (46, 78)):
                y_top = random.randint(32, 68)
                y_bot = -random.randint(20, 42)
                cf, cs = _BC[random.randint(0, len(_BC) - 1)]
                blds.append({
                    'xi': xi, 'xo': xo,
                    'yt': y_top, 'yb': y_bot,
                    'z':  160 + i * z_step,
                    'dp': 100,
                    'cf': cf, 'cs': cs,
                })
        return blds

    # ── Per-frame draw ────────────────────────────────────────────────────────

    def _draw(self, fb, frame, t_ms):
        # 1 — Clear
        fb[:] = _BG

        # 2 — Stars
        for sx, sy, ch, cl in self._stars:
            off = (sy * _W + sx) * 2;  fb[off] = ch;  fb[off+1] = cl

        # 3 — Buildings: draw in list order (no sort needed — left/right pairs
        #     never overlap each other; depth within each side is consistent).
        #     Danger flags are collected here instead of a second any() scan.
        dl = False;  dr = False
        for b in self._blds:
            zf = b['z']
            _draw_building(fb, b['xi'], b['xo'], b['yt'], b['yb'],
                           zf, zf + b['dp'], b['cf'], b['cs'])
            b['z'] -= 5
            if b['z'] < -120:
                b['z'] = 640
            if zf < 130:
                if b['xi'] < 0:  dl = True
                else:            dr = True

        # 4 — Enemy ships
        for i, ship in enumerate(self._ships):
            ox, oy = self._SLOTS[i]
            _draw_enemy(fb, ship['ay'], ox, oy, ship['z'])
            ship['z']  -= 5
            ship['ay']  = (ship['ay'] + 2) & 0xFF
            if ship['z'] < -180:
                ship['z'] = 600 + i * 120

        # 5 — Player strafing / collision avoidance
        self._st = (self._st + 2) & 0xFF
        tx       = _SIN[self._st] * 22 >> 8        # target x ± 22 world units
        if dl and tx < -4:  tx = -4
        if dr and tx >  4:  tx =  4
        d = tx - self._px
        if abs(d) < 3:
            self._px = tx
        else:
            self._px += d >> 2
        self._pvx = d

        # 6 — Draw player X-Wing
        px   = self._px
        rv   = max(-14, min(14, self._pvx * 3))
        roll = rv & 0xFF
        rverts = _rot_z(_PV, roll) if roll else _PV
        p_scr  = _proj(rverts, px, -50, -80)

        for v0, v1, v2, col in _PF:
            p0=p_scr[v0];  p1=p_scr[v1];  p2=p_scr[v2]
            if p0 is None or p1 is None or p2 is None:  continue
            x0,y0=p0;  x1,y1=p1;  x2,y2=p2
            _tri(fb, x0,y0, x1,y1, x2,y2, col[0], col[1])

        # Engine glow at all four wing-tip pods
        ech, ecl = _LB
        for ei in (6, 7, 8, 9):
            eg = p_scr[ei]
            if eg is None:  continue
            ex, ey = eg
            for dy in range(-1, 2):
                for dx in range(-1, 2):
                    if abs(dx) + abs(dy) <= 1:
                        nx = ex + dx;  ny = ey + dy
                        if 0 <= nx < _W and 0 <= ny < _H:
                            off = (ny * _W + nx) * 2
                            fb[off] = ech;  fb[off+1] = ecl

        # 7 — Lasers (fire every 18 frames from upper wing tips v6, v7)
        if self._las_on:
            self._lt += 1
            if self._lt >= 18:
                self._lt = 0
                for vi in (6, 7):
                    pt = p_scr[vi]
                    if pt:  self._las.append([pt[0], pt[1] - 4])

            lbh, lbl = _LB;  lch, lcl = _LC
            alive = []
            for bolt in self._las:
                bx = bolt[0];  bolt[1] -= 9;  by = bolt[1]
                if by < -6:  continue
                alive.append(bolt)
                for dy in range(6):
                    py = by - dy
                    if 0 <= py < _H and 0 <= bx < _W:
                        off = (py * _W + bx) * 2
                        if dy == 2:
                            fb[off] = lch;  fb[off+1] = lcl
                        else:
                            fb[off] = lbh;  fb[off+1] = lbl
            self._las = alive

        # 8 — HUD
        _draw_crosshair(fb)

    # ── Entry point ───────────────────────────────────────────────────────────

    def run(self, fps_every=60):
        n_bld = len(self._blds)
        tpf   = len(_EF) * self.n_ships + len(_PF) + n_bld * 4
        print("StarFox | ships:", self.n_ships,
              "buildings:", n_bld, "tris/frame ~", tpf)
        super().run(fps_every)


# ═════════════════════════════════════════════════════════════════════════════
# InfiniteLoopScene — Lawnmower Man / Hackers cyberspace tunnel
# ═════════════════════════════════════════════════════════════════════════════
#
# Visual concept: you are flying INTO the screen through an infinite PCB.
# Circuit traces (rings and radial spokes) expand outward from the centre,
# creating the illusion of perpetual forward motion into layered depth.
#
# Technique: log-polar tunnel mapping.
#   Each screen pixel is pre-mapped to (angle, log-distance) in tunnel space.
#   Advancing the distance offset each frame slides the texture toward the
#   viewer — rings appear at the centre and rush outward to the edges,
#   giving the "infinite zoom" effect without any per-frame math beyond
#   a table lookup and a handful of integer ops in Viper.
#
# Colour scheme: dark PCB green background, bright green/purple/copper traces,
#   gold junction pads.  8 colour sectors rotate slowly around the tunnel.

# ── Tunnel Viper kernel ───────────────────────────────────────────────────────
# All colours are pre-computed RGB565 big-endian byte pairs (hardcoded for
# Viper speed — no Python object access inside the hot loop).
#
# Palette:
#   BK  0x0040  very dark green-black  background
#   DG  0x0282  dim green              spoke/radial traces, glow edge
#   BG  0x16E5  bright PCB green       main ring traces
#   PP  0x6016  purple                 ring traces in sectors 2 & 5
#   BP  0xB15E  bright purple          ring traces in sectors 2 & 5 (alternate)
#   CP  0xCB63  copper/bronze          ring traces in sectors 1 & 4
#   GL  0xFE40  gold                   junction pads

@micropython.viper
def _infinite_frame(fb: ptr8, ang: ptr8, dst: ptr8, t: int, sw: int):
    W_ = int(80);  H_ = int(160)

    BK0=int(0x00); BK1=int(0x40)   # dark background
    DG0=int(0x02); DG1=int(0x82)   # dim green  (spokes, glow edge)
    BG0=int(0x16); BG1=int(0xE5)   # bright green (main traces)
    PP0=int(0x60); PP1=int(0x16)   # purple traces
    BP0=int(0xB1); BP1=int(0x5E)   # bright purple (inner rings)
    CP0=int(0xCB); CP1=int(0x63)   # copper traces
    GL0=int(0xFE); GL1=int(0x40)   # gold junction pads

    for i in range(W_ * H_):
        a  = (int(ang[i]) + sw) & 0xFF   # angle + slow spin
        d  = (int(dst[i]) - t)  & 0xFF   # log-distance - time → fly forward

        d32 = d  & 31    # position within ring period (0-31)
        a16 = a  & 15    # position within spoke period (0-15)
        sec = (a >> 5)   # colour sector index (0-7, one per 45°)

        # Geometry flags (0 or 1)
        ring   = 1 if d32 < 3  else 0    # ring trace — 3px wide
        spoke  = 1 if a16 == 0 else 0    # radial spoke — 1px wide
        pad    = ring & spoke             # junction pad
        branch = 1 if (a16 == 8 and d32 > 12 and d32 < 18) else 0  # T-branch
        glow   = 1 if d32 == 3 else 0    # soft edge just outside ring

        if pad:
            fb[i+i] = GL0;  fb[i+i+1] = GL1        # gold pad
        elif ring:
            if sec == 2 or sec == 5:
                if d32 == 0:
                    fb[i+i] = BP0;  fb[i+i+1] = BP1  # bright purple core
                else:
                    fb[i+i] = PP0;  fb[i+i+1] = PP1  # dim purple body
            elif sec == 1 or sec == 4:
                fb[i+i] = CP0;  fb[i+i+1] = CP1      # copper sector
            else:
                fb[i+i] = BG0;  fb[i+i+1] = BG1      # green sector
        elif branch:
            fb[i+i] = DG0;  fb[i+i+1] = DG1          # dim T-connector
        elif spoke:
            fb[i+i] = DG0;  fb[i+i+1] = DG1          # dim radial spoke
        elif glow:
            fb[i+i] = DG0;  fb[i+i+1] = BK1          # faint glow edge
        else:
            fb[i+i] = BK0;  fb[i+i+1] = BK1          # dark background


# ═════════════════════════════════════════════════════════════════════════════

class InfiniteLoopScene(Scene):
    """
    Cyberspace PCB tunnel — Lawnmower Man / Hackers aesthetic.

    Circuit traces (rings + radial spokes) perpetually expand outward from the
    centre, giving the impression of flying into infinite layered depth.
    Colour sectors rotate slowly around the tunnel axis.

    Parameters
    ----------
    disp       : TFTPicoDisplay or None.
    speed      : fly-through rate — pixels advanced per frame in tunnel space.
                 Higher = faster zoom.  Default 2.
    spin_speed : rotation rate of colour sectors.  0 = no spin.  Default 1.
    text       : optional scrolling ticker message, or None.
    """

    def __init__(self, disp=None, speed=2, spin_speed=1, text=None):
        super().__init__(disp)
        self.disp.disable_plasma()
        self._speed      = speed
        self._spin_speed = spin_speed
        self._t          = 0    # tunnel scroll (fly-through) counter
        self._sw         = 0    # slow sector rotation

        # Pre-compute log-polar lookup tables (done once at init).
        # _ang[i]: angle of pixel i encoded as 0-255 around the circle.
        # _dst[i]: log(radius) × scale, so rings expand exponentially —
        #          this is what creates the "infinite zoom into depth" illusion.
        W_  = _W;  H_ = _H
        cx  = W_ // 2;  cy = H_ // 2
        ang = bytearray(W_ * H_)
        dst = bytearray(W_ * H_)

        print("InfiniteLoop | building tunnel table...", end="")
        for sy in range(H_):
            for sx in range(W_):
                dx = sx - cx;  dy = sy - cy
                r  = math.sqrt(dx*dx + dy*dy)
                a  = math.atan2(dy, dx)
                ang[sy*W_ + sx] = int((a + math.pi) / (2*math.pi) * 256) & 0xFF
                if r < 0.5:
                    dst[sy*W_ + sx] = 0
                else:
                    # log mapping: nearby rings compressed near centre,
                    # spreading out exponentially toward edges → infinite zoom
                    dst[sy*W_ + sx] = int(math.log(r) * 50) & 0xFF

        self._ang = ang
        self._dst = dst
        print(" done")

        if text:
            self.disp.set_scroll_text(text)

    # ── Per-frame draw ────────────────────────────────────────────────────────

    def _draw(self, fb, frame, t_ms):
        # Viper writes every pixel — no explicit clear needed
        _infinite_frame(fb, self._ang, self._dst, self._t, self._sw)
        self._t  = (self._t  + self._speed)      & 0xFF
        self._sw = (self._sw + self._spin_speed)  & 0xFF

    def run(self, fps_every=120):
        print("InfiniteLoop | PCB cyberspace | speed:", self._speed,
              "spin:", self._spin_speed)
        super().run(fps_every)


# ═════════════════════════════════════════════════════════════════════════════
# RunningTunnelScene — neural pathway cyberspace with banking turns
# ═════════════════════════════════════════════════════════════════════════════
#
# You ride an electrical pulse through a branching neural network.
# Unlike InfiniteLoopScene (fixed centre), the tunnel vanishing point
# drifts across the screen following a Lissajous path (two coprime sine
# frequencies), giving organic left/right/up/down banking turns.
#
# Technique: same log-polar tunnel, but the lookup tables are built for a
# padded 120×240 area (screen 80×160 + ±20px H, ±40px V margin).
# Each frame, an integer pixel offset (ox, oy) shifts which part of the
# table maps to the screen — moving the vanishing point without rebuilding
# any tables.  The Viper kernel clamps out-of-range coords.
#
# Periodically the scene "jumps" between neurons: a white flash builds over
# 8 frames, the Lissajous phase teleports, then the flash fades over 8 frames.
#
# Colour: 8 neural moods (blue, cyan, purple, magenta, green, orange, indigo,
# teal) that smoothly blend into each other via per-frame RGB565 lerp.

# Tables are the same size as the screen — no extra allocation needed.
# The Viper kernel shifts the lookup by (ox, oy) and clamps at the edges.
# Edge clamping stretches the outermost ring on the banked side, which
# actually looks correct — the tunnel wall "compresses" as you turn into it.
_NT_TW = 80    # same as _W
_NT_TH = 160   # same as _H

# Neural colour palette: 8 moods × (tube_h, tube_l, axon_h, axon_l, node_h, node_l)
_N_PAL = (
    (0x04, 0x5F,  0x02, 0x1F,  0xFF, 0xFF),  # electric blue  / white node
    (0x07, 0xFF,  0x03, 0xE0,  0xFF, 0xE0),  # cyan           / yellow node
    (0x78, 0x0F,  0x40, 0x08,  0xFF, 0x9F),  # deep purple    / pink node
    (0xF8, 0x1F,  0x80, 0x0F,  0xFF, 0xFF),  # hot magenta    / white node
    (0x07, 0xE4,  0x03, 0xA0,  0xC7, 0xFF),  # bright green   / ice node
    (0xFC, 0x00,  0xA8, 0x00,  0xFF, 0xE0),  # plasma orange  / yellow node
    (0x60, 0x1F,  0x40, 0x0F,  0xE0, 0x1F),  # indigo         / cyan node
    (0x87, 0xFF,  0x43, 0xE0,  0xFF, 0xFF),  # teal-aqua      / white node
)

def _blend565(ah, al, bh, bl, w32):
    """Linear blend of two RGB565 byte pairs; w32=0→A, w32=31→B."""
    a  = (ah << 8) | al
    b  = (bh << 8) | bl
    ra = (a >> 11) & 0x1F;  ga = (a >> 5) & 0x3F;  ba = a & 0x1F
    rb = (b >> 11) & 0x1F;  gb = (b >> 5) & 0x3F;  bb = b & 0x1F
    r  = ra + ((rb - ra) * w32 >> 5)
    g  = ga + ((gb - ga) * w32 >> 5)
    bv = ba + ((bb - ba) * w32 >> 5)
    v  = (r << 11) | (g << 5) | bv
    return v >> 8, v & 0xFF


@micropython.viper
def _runtunnel_frame(fb: ptr8, dst_t: ptr8,
                     ox: int, oy: int, t: int,
                     th: int, tl: int,   # tube ring colour
                     warp: int):         # 0=normal … 255=wormhole peak
    W_ = int(80)
    H_ = int(160)

    for sy in range(H_):
        py = sy - oy
        if py < 0: py = 0
        elif py >= H_: py = H_ - 1
        row = py * W_

        # vpos: signed distance from screen centre row (+80 = top, −79 = bottom)
        # Used once per row for ring-period compression on vertical turns.
        vpos = int(80) - sy

        for sx in range(W_):
            px = sx - ox
            if px < 0: px = 0
            elif px >= W_: px = W_ - 1

            d = (int(dst_t[row + px]) - t) & 0xFF

            # Ring-period compression: outside of curve = denser rings.
            #
            # hpos · ox: positive on outside for any left/right turn.
            # vpos · oy: positive on outside for any up/down turn.
            # Combined and scaled to ±~30 → subtracted from base period 32.
            #
            # Right turn (ox>0):  left side (hpos>0)  → pdelta>0 → eff_p<32 → more rings
            # Right turn (ox>0):  right side (hpos<0) → pdelta<0 → eff_p>32 → fewer rings
            # Same logic holds for vertical turns via vpos · oy.
            hpos   = int(40) - sx
            pdelta = (hpos * ox + vpos * oy) >> 6   # signed, clamped below
            eff_p  = int(32) - pdelta
            if eff_p < int(10): eff_p = int(10)
            elif eff_p > int(72): eff_p = int(72)

            ring = 1 if d % eff_p < int(2) else 0

            h0 = int(0x00);  l0 = int(0x00)   # true black outside rings

            if ring:
                if warp > 200:
                    h0 = int(0xFF); l0 = int(0xFF)             # white-hot
                elif warp > 100:
                    h0 = th | int(0x63); l0 = tl | int(0x63)  # brightened
                else:
                    h0 = th; l0 = tl

            # Wormhole throat: white disc growing from vanishing point
            if warp > 160:
                dx = sx - int(40);  dy = sy - int(80)
                if dx*dx + dy*dy < (warp - int(160)) * int(6):
                    h0 = int(0xFF); l0 = int(0xFF)

            i2 = (sy * W_ + sx) << 1
            fb[i2]   = h0
            fb[i2+1] = l0


class RunningTunnelScene(Scene):
    """
    Neural pathway cyberspace — ride an electrical pulse through a living
    network of axons and synapses.

    The camera banks, turns, and occasionally 'jumps' to a new neuron
    (white flash → teleport → fade back in).  Colours smoothly cycle
    through 8 neural moods: electric blue, cyan, purple, magenta, green,
    orange, indigo, teal.

    Parameters
    ----------
    disp        : TFTPicoDisplay or None
    speed       : fly-through scroll rate (default 3)
    path_rate   : how fast the banking path sweeps — higher = sharper turns
    col_speed   : colour cycle rate — frames per full palette rotation
    text        : optional scrolling ticker, or None
    """

    def __init__(self, disp=None, speed=3, path_rate=1, col_speed=512, text=None):
        super().__init__(disp)
        self.disp.disable_plasma()
        self._speed     = speed
        self._path_rate = path_rate   # micro-oscillation rate
        self._col_speed = col_speed

        self._t     = 0    # tunnel scroll counter
        self._ti    = 0    # micro-oscillation time counter
        self._phase = 0    # colour blend position (14-bit)

        # Major direction: one of _PJ_DIRS, held steady between wormholes
        self._target_ox = _PJ_DIRS[2][0]   # start heading up
        self._target_oy = _PJ_DIRS[2][1]
        self._ox8 = 0;  self._oy8 = 0      # ×8 fixed-point current direction

        # Wormhole state
        self._warp_cnt = 0     # counts down 16→0 (8 build, 8 fade)
        self._warp_cd  = 180   # frames until first wormhole

        # Build standard 80×160 log-polar tables (same footprint as framebuffer).
        # Collect garbage first — _BG is None here so 25 KB is already free.
        import gc;  gc.collect()
        W_, H_ = _W, _H
        cx, cy = W_ // 2, H_ // 2
        dst = bytearray(W_ * H_)   # distance-only table (no angle needed — no spokes)

        print("RunningTunnel | building tunnel table...", end="")
        for sy in range(H_):
            for sx in range(W_):
                dx = sx - cx;  dy = sy - cy
                r  = math.sqrt(dx*dx + dy*dy)
                dst[sy*W_ + sx] = 0 if r < 0.5 else int(math.log(r) * 50) & 0xFF

        self._dst = dst
        print(" done")

        if text:
            self.disp.set_scroll_text(text)

    # ── Per-frame draw ────────────────────────────────────────────────────────

    def _next_dir(self):
        for _ in range(10):
            idx = random.randint(0, 7)
            dx, dy = _PJ_DIRS[idx]
            if abs(dx - self._target_ox) + abs(dy - self._target_oy) > 20:
                return dx, dy
        return _PJ_DIRS[random.randint(0, 7)]

    def _draw(self, fb, frame, t_ms):
        # --- Major direction: smooth exponential approach to current target ---
        self._ox8 += (self._target_ox * 8 - self._ox8) >> 3
        self._oy8 += (self._target_oy * 8 - self._oy8) >> 3

        # Micro-oscillation: very small Lissajous overlay for organic feel
        ti = self._ti
        self._ti = ti + self._path_rate
        micro_ox = _SIN[(ti * 31 >> 6) & 255] * 3 >> 8   # ±3 px
        micro_oy = _SIN[(ti * 19 >> 6) & 255] * 5 >> 8   # ±5 px

        ox = (self._ox8 >> 3) + micro_ox
        oy = (self._oy8 >> 3) + micro_oy

        # --- Wormhole state machine ---
        if self._warp_cnt > 0:
            self._warp_cnt -= 1
            wc = self._warp_cnt
            if wc == 8:
                # Mid-wormhole: snap to new direction (rings are white, change unseen)
                self._target_ox, self._target_oy = self._next_dir()
            # warp: 0→240 build (wc 15→8), 240→0 fade (wc 8→0)
            warp = (15 - wc) * 30 if wc > 7 else wc * 30
            if warp > 240: warp = 240
        else:
            warp = 0
            if self._warp_cd > 0:
                self._warp_cd -= 1
            else:
                self._warp_cnt = 16
                self._warp_cd  = 120 + (frame & 0x7F)   # 120-247 frames between holes

        # Fast scroll during wormhole — rings rush past at warp speed
        t_adv = self._speed * (1 + (warp >> 5))   # 1× normal … 8× at peak

        # --- Smooth colour blend ---
        self._phase = (self._phase + 1) & 0x3FFF
        ph   = (self._phase * 256 // self._col_speed) & 0xFF
        idx  = (ph >> 5) & 7
        idx2 = (idx + 1) & 7
        w    = ph & 31
        pa   = _N_PAL[idx];  pb = _N_PAL[idx2]
        th, tl = _blend565(pa[0], pa[1], pb[0], pb[1], w)

        _runtunnel_frame(fb, self._dst, ox, oy,
                         self._t, th, tl, warp)

        self._t = (self._t + t_adv) & 0xFF

    def run(self, fps_every=120):
        print("RunningTunnel | speed:", self._speed,
              "path_rate:", self._path_rate,
              "col_speed:", self._col_speed)
        super().run(fps_every)


# ═════════════════════════════════════════════════════════════════════════════
# PathwayJumperScene — network graph traversal: segments, junctions, branches
# ═════════════════════════════════════════════════════════════════════════════
#
# You travel along finite segments between junction nodes, seeing the next
# branch pathway fade in ahead of you before each junction snap.
#
# Key differences from RunningTunnelScene:
#   • True-black background (not dark purple) — space / void between segments
#   • Vanishing point is OFF-centre: fixed direction for each segment
#   • A second (branch) tunnel appears in the periphery before junctions
#   • Growing white node glow at the vanishing point as junction approaches
#   • At junction: flash → sharp directional snap → new segment/colour
#   • No smooth Lissajous banking — direction changes are discrete turns
#
# Technique: same clamped-offset log-polar lookup as RunningTunnelScene, but
# two simultaneous tube lookups (main + branch) in one Viper pass.

# 8 travel directions (vanishing-point offset from screen centre in pixels)
# Positive ox → VP shifts right → you head right; positive oy → you head down
_PJ_DIRS = (
    ( 25,   0),   # right
    (-25,   0),   # left
    (  0, -40),   # up
    (  0,  40),   # down
    ( 18, -28),   # upper-right
    (-18, -28),   # upper-left
    ( 18,  28),   # lower-right
    (-18,  28),   # lower-left
)

# Neon segment colours — vivid, high-contrast on black (RGB565 byte pairs)
_PJ_COL = (
    (0x07, 0xFF),   # cyan
    (0xF8, 0x1F),   # magenta
    (0x07, 0xE0),   # green
    (0xFC, 0x00),   # orange
    (0x04, 0x5F),   # electric blue
    (0xFF, 0xE0),   # yellow
    (0x78, 0x0F),   # purple
    (0xF8, 0x00),   # red
)


@micropython.viper
def _pathway_frame(fb: ptr8, ang_t: ptr8, dst_t: ptr8,
                   ox: int, oy: int, t: int, sw: int,
                   bx: int, by: int, bvis: int,
                   nvis: int,
                   mth: int, mtl: int,
                   bth: int, btl: int,
                   flash: int):
    W_ = int(80);  H_ = int(160)
    BK0 = int(0x00);  BK1 = int(0x00)    # true black

    for sy in range(H_):
        for sx in range(W_):

            # --- Main tube (segment you are currently travelling) ---
            mpx = sx - ox
            if mpx < 0: mpx = 0
            elif mpx >= W_: mpx = W_ - 1
            mpy = sy - oy
            if mpy < 0: mpy = 0
            elif mpy >= H_: mpy = H_ - 1

            ma  = (int(ang_t[mpy * W_ + mpx]) + sw) & 0xFF
            md  = (int(dst_t[mpy * W_ + mpx]) - t)  & 0xFF
            md32 = md & 31;  ma32 = ma & 31
            m_ring = 1 if md32 < 2 else 0
            m_spk  = 1 if ma32 == 0 else 0
            m_glow = 1 if md32 == 2 else 0

            # --- Branch tube (next pathway, fades in near junction) ---
            b_ring = 0;  b_spk = 0
            if bvis > 0:
                bpx = sx - bx
                if bpx < 0: bpx = 0
                elif bpx >= W_: bpx = W_ - 1
                bpy = sy - by
                if bpy < 0: bpy = 0
                elif bpy >= H_: bpy = H_ - 1
                ba  = (int(ang_t[bpy * W_ + bpx]) + sw) & 0xFF
                bd  = (int(dst_t[bpy * W_ + bpx]) - t)  & 0xFF
                bd32 = bd & 31;  ba32 = ba & 31
                b_ring = 1 if bd32 < 2 else 0
                b_spk  = 1 if ba32 == 0 else 0

            # --- Colour: main tube > branch tube > background ---
            h0 = BK0;  l0 = BK1

            if m_ring:
                h0 = mth;       l0 = mtl        # main tube wall — full colour
            elif m_spk:
                h0 = mth >> 3;  l0 = mtl >> 2   # dim axon spoke
            elif m_glow:
                h0 = mth >> 5;  l0 = BK1        # barely-visible glow edge
            elif bvis > 0:
                if b_ring:
                    sc = bvis >> 1              # fade scale 0-127
                    h0 = (bth * sc) >> 8
                    l0 = (btl * sc) >> 8
                elif b_spk:
                    if bvis > 80:
                        h0 = bth >> 3; l0 = btl >> 3

            # --- Junction node glow (grows from screen centre as VP approaches) ---
            if nvis > 0:
                nr = nvis >> 4                  # linear radius 0-15 px
                if nr > 0:
                    dx = sx - int(40);  dy = sy - int(80)
                    dd = dx*dx + dy*dy
                    nr2 = nr * nr
                    if dd <= nr2:
                        h0 = int(0xFF); l0 = int(0xFF)          # white-hot centre
                    elif dd < nr2 + nr * 8:
                        h0 = mth | int(0x40); l0 = mtl | int(0x80)  # coloured halo

            # --- Jump flash ---
            if flash > 200:
                h0 = int(0xFF); l0 = int(0xFF)
            elif flash > 100:
                h0 = h0 | int(0x42); l0 = l0 | int(0x10)

            i2 = (sy * W_ + sx) << 1
            fb[i2] = h0;  fb[i2+1] = l0


class PathwayJumperScene(Scene):
    """
    Network graph traversal: you ride a pulse along finite segments between
    junction nodes.  A branch pathway fades in as you approach each junction,
    then a white flash snaps you into the chosen direction.

    Parameters
    ----------
    disp    : TFTPicoDisplay or None
    speed   : fly-through scroll rate (default 3)
    seg_len : base frames per segment (default 120 ≈ 2 s @ 60 fps)
    text    : optional scrolling ticker, or None
    """

    def __init__(self, disp=None, speed=3, seg_len=120, text=None):
        super().__init__(disp)
        self.disp.disable_plasma()
        self._speed   = speed
        self._seg_len = seg_len

        self._t   = 0;  self._sw  = 0
        self._ox8 = 0;  self._oy8 = 0   # ×8 fixed-point smooth direction

        # Start heading right, branch peeling upper-right
        self._target_ox = _PJ_DIRS[0][0]
        self._target_oy = _PJ_DIRS[0][1]
        self._branch_ox = _PJ_DIRS[4][0]
        self._branch_oy = _PJ_DIRS[4][1]

        self._seg_t  = 0
        self._bvis   = 0
        self._nvis   = 0
        self._flash  = 0
        self._col_idx = 0

        import gc;  gc.collect()
        W_, H_ = _W, _H
        cx, cy  = W_ // 2, H_ // 2
        ang = bytearray(W_ * H_)
        dst = bytearray(W_ * H_)

        print("PathwayJumper | building table...", end="")
        for sy in range(H_):
            for sx in range(W_):
                dx = sx - cx;  dy = sy - cy
                r  = math.sqrt(dx*dx + dy*dy)
                a  = math.atan2(dy, dx)
                ang[sy*W_ + sx] = int((a + math.pi) / (2*math.pi) * 256) & 0xFF
                dst[sy*W_ + sx] = 0 if r < 0.5 else int(math.log(r) * 50) & 0xFF

        self._ang = ang
        self._dst = dst
        print(" done")

        if text:
            self.disp.set_scroll_text(text)

    def _next_branch(self):
        """Pick a direction clearly different from the current heading."""
        for _ in range(10):
            idx = random.randint(0, 7)
            bx, by = _PJ_DIRS[idx]
            if abs(bx - self._target_ox) + abs(by - self._target_oy) > 20:
                return bx, by
        return _PJ_DIRS[random.randint(0, 7)]

    def _draw(self, fb, frame, t_ms):
        # --- Smooth direction tracking (quarter-step exponential approach) ---
        self._ox8 += (self._target_ox * 8 - self._ox8) >> 2
        self._oy8 += (self._target_oy * 8 - self._oy8) >> 2
        ox = self._ox8 >> 3
        oy = self._oy8 >> 3

        self._sw = (self._sw + 1) & 0xFF   # slow tube rotation, no banking roll

        # --- Segment timer ---
        self._seg_t += 1
        st = self._seg_t
        sl = self._seg_len

        # Branch fades in over the last 40 frames of each segment
        if st > sl - 40:
            self._bvis = min(255, (st - (sl - 40)) * 6)
        else:
            self._bvis = 0

        # Node glow grows over the last 25 frames
        if st > sl - 25:
            self._nvis = min(255, (st - (sl - 25)) * 10)
        else:
            self._nvis = 0

        # Flash decays
        if self._flash > 0:
            self._flash -= 20
            if self._flash < 0: self._flash = 0

        # Junction reached: snap direction, pick new branch, change colour
        if st >= sl:
            self._flash     = 240
            self._target_ox = self._branch_ox
            self._target_oy = self._branch_oy
            self._branch_ox, self._branch_oy = self._next_branch()
            self._seg_t   = 0
            self._seg_len = 90 + (frame & 0x3F)   # 90-153 frames per segment
            self._col_idx = (self._col_idx + 1) & 7

        # --- Colours: segment hue + complementary branch hue ---
        mc  = _PJ_COL[self._col_idx]
        bc  = _PJ_COL[(self._col_idx + 3) & 7]

        _pathway_frame(fb, self._ang, self._dst,
                       ox, oy, self._t, self._sw,
                       self._branch_ox, self._branch_oy, self._bvis,
                       self._nvis,
                       mc[0], mc[1], bc[0], bc[1],
                       self._flash)

        self._t = (self._t + self._speed) & 0xFF

    def run(self, fps_every=120):
        print("PathwayJumper | speed:", self._speed,
              "seg_len:", self._seg_len)
        super().run(fps_every)
