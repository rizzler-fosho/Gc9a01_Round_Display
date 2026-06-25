"""
fish_world.py — Pop-art underwater animation for GC9A01 240×240 round display.

Baseline scene (build up from here):
  y  0-44  : Sky — solid comic blue + cloud drawn once
  y 44-45  : 2px black horizon line
  y 46-239 : Ocean — flat solid deep blue (no stripes, no conflicts)

  Centre:  64×40 px puffer fish, centered at display (120, 168)
  Bubble:  one bubble at a time, spawns at fish mouth when open,
           floats 4 px/tick to surface, pops, resets
"""

import machine, time, math, gc
import gc9a01, tft_config

machine.freq(270_000_000)

# ── Colors ────────────────────────────────────────────────────────────────────
def _c(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)

BLACK   = _c(  0,   0,   0)
WHITE   = _c(255, 255, 255)
SKY     = _c( 70, 160, 255)
HORIZON = _c( 45, 115, 195)
CLOUD   = _c(255, 255, 255)
CLDSHDW = _c(190, 215, 240)
OCEAN   = _c(  0,  70, 145)
FISHBOD = _c(255, 242,  90)
FISHFIN = _c(255, 168,   0)
FISHOUT = _c( 70,  45,   0)
EYE_W   = _c(255, 255, 255)
PUPIL   = _c(  5,   5,  35)
BUBBLE  = _c(185, 228, 255)
BBORDER = _c( 70, 155, 230)

# ── Layout constants ──────────────────────────────────────────────────────────
SKY_H   = 44       # sky occupies y=0..43
HORIZ_Y = 44       # 2px black horizon line at y=44-45
OCEAN_Y = 46       # ocean starts here

FW, FH  = 64, 40                # sprite size
FX, FY  = 88, 148               # top-left on display (centre = 120, 168)
MOUTH_X = FX + 32               # = 120
MOUTH_Y = FY + 30               # = 178 (mouth row in front-view sprite)

# ── Sprite-buffer helpers ─────────────────────────────────────────────────────

def _px(buf, x, y, c):
    if 0 <= x < FW and 0 <= y < FH:
        i = (y * FW + x) << 1
        buf[i] = c >> 8; buf[i + 1] = c & 0xFF

def _hl(buf, x, y, n, c):
    if y < 0 or y >= FH or n <= 0: return
    x0 = max(0, x); xe = min(FW, x + n)
    if x0 >= xe: return
    i  = (y * FW + x0) << 1
    hi, lo = c >> 8, c & 0xFF
    for _ in range(xe - x0):
        buf[i] = hi; buf[i + 1] = lo; i += 2

def _fill_buf(buf, c):
    hi, lo = c >> 8, c & 0xFF
    for i in range(0, FW * FH * 2, 2):
        buf[i] = hi; buf[i + 1] = lo

def _fc(buf, cx, cy, r, c):
    r2 = r * r
    for dy in range(-r, r + 1):
        yp = cy + dy
        if 0 <= yp < FH:
            dx = int((r2 - dy * dy) ** 0.5)
            _hl(buf, cx - dx, yp, 2 * dx + 1, c)

def _oc(buf, cx, cy, r, c):
    x, y, d = r, 0, 1 - r
    while x >= y:
        for ox, oy in [(cx+x,cy+y),(cx-x,cy+y),(cx+x,cy-y),(cx-x,cy-y),
                       (cx+y,cy+x),(cx-y,cy+x),(cx+y,cy-x),(cx-y,cy-x)]:
            _px(buf, ox, oy, c)
        y += 1
        if d < 0: d += 2 * y + 1
        else:     x -= 1; d += 2 * (y - x) + 1

def _fe(buf, cx, cy, rx, ry, c):
    if ry == 0: return
    ry2 = float(ry * ry)
    for dy in range(-ry, ry + 1):
        yp = cy + dy
        if 0 <= yp < FH:
            dx = int(rx * (1.0 - dy * dy / ry2) ** 0.5 + 0.5)
            _hl(buf, cx - dx, yp, 2 * dx + 1, c)

def _oe(buf, cx, cy, rx, ry, c, steps=80):
    TAU = 6.28318530
    for i in range(steps):
        a = TAU * i / steps
        _px(buf, int(cx + rx * math.cos(a) + 0.5),
                 int(cy + ry * math.sin(a) + 0.5), c)

def _tri(buf, p0, p1, p2, c):
    pts = sorted([p0, p1, p2], key=lambda p: p[1])
    def lx(pa, pb, y):
        if pa[1] == pb[1]: return float(pa[0])
        return pa[0] + (pb[0] - pa[0]) * (y - pa[1]) / (pb[1] - pa[1])
    y_lo = max(0, int(pts[0][1]))
    y_hi = min(FH - 1, int(pts[2][1]))
    for y in range(y_lo, y_hi + 1):
        if y <= pts[1][1]:
            xa = lx(pts[0], pts[2], y); xb = lx(pts[0], pts[1], y)
        else:
            xa = lx(pts[0], pts[2], y); xb = lx(pts[1], pts[2], y)
        _hl(buf, int(min(xa, xb)), y, max(1, int(abs(xa - xb)) + 1), c)

# ── Frame builders ────────────────────────────────────────────────────────────

def _frame_side(spikes=0):
    buf = bytearray(FW * FH * 2)
    _fill_buf(buf, OCEAN)

    cx, cy = 34, 20
    rx, ry = 20, 14 + spikes * 2

    # Tail fan
    _tri(buf, (4, 20), (14,  7), (14, 16), FISHFIN)
    _tri(buf, (4, 20), (14, 24), (14, 33), FISHFIN)
    for y in range(7, 34): _px(buf, 14, y, FISHOUT)
    _px(buf, 4, 20, FISHOUT)

    # Body
    _fe(buf, cx, cy, rx, ry, FISHBOD)

    # Dorsal fin
    _tri(buf, (26, 10), (44, 10), (35, 1), FISHFIN)
    _hl(buf, 26, 10, 19, FISHOUT); _px(buf, 35, 1, FISHOUT)

    # Pectoral fin
    _tri(buf, (28, 29), (42, 29), (35, 38), FISHFIN)
    _hl(buf, 28, 29, 15, FISHOUT); _px(buf, 35, 38, FISHOUT)

    # Body outline
    _oe(buf, cx, cy, rx, ry, BLACK, steps=90)

    # Spikes
    if spikes:
        for deg in range(0, 360, 45):
            a = deg * math.pi / 180.0
            ca, sa = math.cos(a), math.sin(a)
            bx = cx + rx * ca; by = cy + ry * sa
            for t in (1.5, 2.5, 3.5, 4.5):
                _px(buf, int(bx + t * ca + 0.5), int(by + t * sa + 0.5), BLACK)

    # Eye
    _fc(buf, 46, 15, 4, EYE_W)
    _fc(buf, 47, 15, 3, PUPIL)
    _px(buf, 44, 13, WHITE)

    # Mouth
    _hl(buf, 54, 20, 5, FISHOUT)

    return buf


def _frame_turning():
    buf = bytearray(FW * FH * 2)
    _fill_buf(buf, OCEAN)

    cx, cy = 32, 20

    _tri(buf, (8, 20), (16, 8), (16, 32), FISHFIN)
    for y in range(8, 33): _px(buf, 16, y, FISHOUT)

    _fe(buf, cx, cy, 20, 18, FISHBOD)

    _tri(buf, (26, 8), (40, 8), (33, 1), FISHFIN)
    _hl(buf, 26, 8, 15, FISHOUT); _px(buf, 33, 1, FISHOUT)

    _oe(buf, cx, cy, 20, 18, BLACK, steps=90)

    _fc(buf, 42, 15, 4, EYE_W)
    _fc(buf, 43, 15, 3, PUPIL)
    _px(buf, 40, 13, WHITE)

    _hl(buf, 50, 20, 5, FISHOUT)

    return buf


def _frame_front(mouth=0):
    buf = bytearray(FW * FH * 2)
    _fill_buf(buf, OCEAN)

    cx, cy, r = 32, 21, 18

    # Side fins
    _tri(buf, (10, 21), ( 0, 13), ( 0, 29), FISHFIN)
    _tri(buf, (54, 21), (63, 13), (63, 29), FISHFIN)
    for y in range(13, 30):
        _px(buf,  0, y, FISHOUT)
        _px(buf, 63, y, FISHOUT)

    _fc(buf, cx, cy, r, FISHBOD)

    # Eyes
    for ex in (22, 42):
        _fc(buf, ex,     16, 5, EYE_W)
        _fc(buf, ex + 1, 16, 4, PUPIL)
    _px(buf, 20, 13, WHITE); _px(buf, 40, 13, WHITE)

    _oc(buf, cx, cy, r, BLACK)
    _oc(buf, 22, 16, 5, BLACK)
    _oc(buf, 42, 16, 5, BLACK)

    # Mouth
    if mouth == 0:
        _hl(buf, 24, 31, 16, FISHOUT)
    elif mouth == 1:
        _fc(buf, 32, 31, 4, OCEAN); _oc(buf, 32, 31, 4, BLACK)
    elif mouth == 2:
        _fc(buf, 32, 31, 7, OCEAN); _oc(buf, 32, 31, 7, BLACK)
    else:
        _fc(buf, 32, 31, 9, OCEAN); _oc(buf, 32, 31, 9, BLACK)
        _hl(buf, 28, 25, 4, WHITE)
        _hl(buf, 32, 37, 4, WHITE)

    return buf


# ── Build frames ──────────────────────────────────────────────────────────────
gc.collect()
print("building frames, free:", gc.mem_free())

_frames = [
    _frame_side(0),    # 0: side normal
    _frame_side(1),    # 1: side puffing
    _frame_side(2),    # 2: side full spikes
    _frame_turning(),  # 3: 3/4 turn
    _frame_front(0),   # 4: front closed
    _frame_front(1),   # 5: front small O
    _frame_front(2),   # 6: front medium O
    _frame_front(3),   # 7: front wide open
]

gc.collect()
print("frames ready, free:", gc.mem_free())

# ── Display ───────────────────────────────────────────────────────────────────
tft = tft_config.config()
tft.init()

# ── Static background (drawn once) ───────────────────────────────────────────
def draw_bg():
    # Sky
    tft.fill_rect(0, 0, 240, SKY_H, SKY)

    # Horizon band
    tft.hline(0, HORIZ_Y,     240, BLACK)
    tft.hline(0, HORIZ_Y + 1, 240, BLACK)

    # Cloud — shadow → thick black outline → white fill
    _CLD = [(30, 28, 14), (55, 17, 12), (78, 26, 13), (54, 37, 11)]
    for (x, y, r) in _CLD:
        tft.fill_circle(x + 4, y + 4, r, CLDSHDW)
    for (x, y, r) in _CLD:
        tft.fill_circle(x, y, r + 3, BLACK)
    for (x, y, r) in _CLD:
        tft.fill_circle(x, y, r, CLOUD)

    # Ocean — flat solid fill
    tft.fill_rect(0, OCEAN_Y, 240, 240 - OCEAN_Y, OCEAN)

draw_bg()

# ── Bubble state ──────────────────────────────────────────────────────────────
# One bubble at a time: tracks x, y, radius.
# Column cleared per-tick is just 20 px wide centred on MOUTH_X.

_BUB_COL_X = MOUTH_X - 10
_BUB_COL_W = 20
_BUB_TOP    = OCEAN_Y + 2        # y where bubble "pops"

_bub_y      = MOUTH_Y
_bub_r      = 3
_bub_active = False

def _tick_bubble(mouth_open):
    global _bub_y, _bub_r, _bub_active

    # Clear bubble column above the fish sprite
    tft.fill_rect(_BUB_COL_X, _BUB_TOP, _BUB_COL_W, FY - _BUB_TOP, OCEAN)

    if _bub_active:
        _bub_y -= 4
        if _bub_r < 7 and _bub_y < MOUTH_Y - 20:
            _bub_r = min(7, _bub_r + 1)
        if _bub_y <= _BUB_TOP + _bub_r:
            # Popped — reset
            _bub_active = False
            _bub_y = MOUTH_Y
            _bub_r = 3
        else:
            tft.fill_circle(MOUTH_X, _bub_y, _bub_r, BUBBLE)
            tft.circle(MOUTH_X, _bub_y, _bub_r, BBORDER)
            tft.pixel(MOUTH_X - 2, _bub_y - _bub_r + 1, WHITE)
    elif mouth_open:
        _bub_active = True

# ── Render ────────────────────────────────────────────────────────────────────
def _render(fish_idx, mouth_open=False):
    _tick_bubble(mouth_open)
    tft.blit_buffer(_frames[fish_idx], FX, FY, FW, FH)

# ── Animation sequences ───────────────────────────────────────────────────────
_INTRO = [
    (0, 500), (0, 500), (0, 400),
    (1, 160), (1, 160), (1, 160),
    (2, 160), (2, 160), (2, 160),
    (3, 220),
    (4, 280),
]

_TALK = [
    (4, 120, False),
    (5,  80, False),
    (6,  65, True),
    (7, 100, True),
    (6,  65, True),
    (5,  80, False),
    (4, 120, False),
    (5,  80, False),
    (6,  65, True),
    (7, 100, True),
    (6,  65, True),
    (5,  80, False),
]

# ── Main ──────────────────────────────────────────────────────────────────────
def run():
    for (fi, ms) in _INTRO:
        _render(fi)
        time.sleep_ms(ms)

    while True:
        for (fi, ms, mouth_open) in _TALK:
            _render(fi, mouth_open)
            time.sleep_ms(ms)

run()
