"""
demo_all.py — feature tour for the GC9A01 240x240 round display.

Requires the gc9a01 C-module firmware and tft_config.py.

Sections
--------
  1. Solid colour fills (8 colours)
  2. Primitives: pixel, hline, vline, line, fill_rect, rect, circle
  3. Colour wheel / gradient
  4. Text with vga1_8x16 and vga1_bold_16x32 fonts
  5. Rotations 0-7
  6. Vertical scroll (feather effect)

FPS overlay
-----------
  Bottom 25 rows are a fixed strip — never scrolled.
  Timing uses machine.mem32[0x40054028] (RP2040 Timer TIMELRAW, µs,
  direct hardware register read — zero CPU scheduling cost).
"""

import random
import math
import utime
import machine
import gc9a01
import tft_config
import vga1_8x16        as small
import vga1_bold_16x32  as big

# ── FPS overlay constants ──────────────────────────────────────────────────────
_TIMELRAW = 0x40054028   # RP2040 Timer Low Raw register — µs since boot
_FPS_Y    = 215          # 240 - 25
_FPS_H    = 25

# Shared mutable state [last_us, smoothed_fps]
_fps = [machine.mem32[_TIMELRAW], 0.0]


def _fps_draw(tft):
    """Read hardware timer, update smoothed FPS, redraw the 25 px footer."""
    now       = machine.mem32[_TIMELRAW]
    dt        = now - _fps[0]
    _fps[0]   = now
    if dt > 0:
        raw      = 1_000_000.0 / dt
        _fps[1]  = (0.85 * _fps[1] + 0.15 * raw) if _fps[1] else raw
    label = "FPS:{:5.1f}".format(_fps[1])
    lw = len(label) * small.WIDTH
    lx = (240 - lw) // 2
    ly = _FPS_Y + (_FPS_H - small.HEIGHT) // 2
    tft.fill_rect(0, _FPS_Y, 240, _FPS_H, gc9a01.BLACK)
    tft.text(small, label, lx, ly, gc9a01.WHITE, gc9a01.BLACK)


def pause(ms=2000):
    utime.sleep_ms(ms)


def banner(tft, text, fg=gc9a01.WHITE, bg=gc9a01.BLACK):
    tft.fill(bg)
    x = (tft.width()  - len(text) * big.WIDTH)  // 2
    y = (_FPS_Y - big.HEIGHT) // 2   # centre in the drawable area above FPS bar
    tft.text(big, text, max(x, 0), y, fg, bg)
    _fps[0] = machine.mem32[_TIMELRAW]   # reset timer so banner doesn't skew FPS
    pause(600)


# ── Init ──────────────────────────────────────────────────────────────────────
tft = tft_config.config(tft_config.TALL)
tft.init()
W, H = tft.width(), tft.height()   # 240, 240
CX, CY = W // 2, H // 2

print("display ready", W, "x", H)

# ── 1. Solid colour fills ─────────────────────────────────────────────────────
print("1. colour fills")
FILLS = [
    ("RED",     gc9a01.RED),
    ("GREEN",   gc9a01.GREEN),
    ("BLUE",    gc9a01.BLUE),
    ("CYAN",    gc9a01.CYAN),
    ("MAGENTA", gc9a01.MAGENTA),
    ("YELLOW",  gc9a01.YELLOW),
    ("WHITE",   gc9a01.WHITE),
    ("BLACK",   gc9a01.BLACK),
]
for name, c in FILLS:
    tft.fill(c)
    fg = gc9a01.BLACK if c == gc9a01.WHITE else gc9a01.WHITE
    x = (W - len(name) * small.WIDTH) // 2
    tft.text(small, name, x, CY - small.HEIGHT // 2, fg, c)
    pause(700)

# ── 2. Primitives ─────────────────────────────────────────────────────────────
print("2. primitives")

# pixel grid
banner(tft, "PIXEL")
tft.fill(gc9a01.BLACK)
for i in range(0, W, 3):
    c = gc9a01.color565(i, 255 - i, 128)
    tft.pixel(i, CY, c)
    tft.pixel(CX, i, c)
    _fps_draw(tft)
pause()

# hline / vline
banner(tft, "LINES")
tft.fill(gc9a01.BLACK)
for i in range(0, _FPS_Y, 6):
    tft.hline(0, i, W, gc9a01.color565(i, 128, 255 - i))
    _fps_draw(tft)
tft.vline(CX, 0, _FPS_Y, gc9a01.WHITE)
pause()

# diagonal lines from centre
banner(tft, "LINE")
tft.fill(gc9a01.BLACK)
for deg in range(0, 360, 8):
    rad = math.radians(deg)
    x1 = CX + int(107 * math.cos(rad))
    y1 = CY + int(107 * math.sin(rad))
    tft.line(CX, CY, x1, y1,
             gc9a01.color565(int(127 + 127 * math.cos(rad)),
                             int(127 + 127 * math.sin(rad)), 128))
    _fps_draw(tft)
pause()

# fill_rect stripes
banner(tft, "FILL RECT")
tft.fill(gc9a01.BLACK)
stripe_colors = [gc9a01.RED, gc9a01.YELLOW, gc9a01.GREEN,
                 gc9a01.CYAN, gc9a01.BLUE, gc9a01.MAGENTA]
sw = W // len(stripe_colors)
for i, c in enumerate(stripe_colors):
    tft.fill_rect(i * sw, 0, sw, _FPS_Y, c)
    _fps_draw(tft)
pause()

# nested rects
banner(tft, "RECT")
tft.fill(gc9a01.BLACK)
for r in range(8, 120, 8):
    tft.rect(CX - r, CY - r, r * 2, r * 2,
             gc9a01.color565(r * 2, 255 - r * 2, 128))
    _fps_draw(tft)
pause()

# circle
banner(tft, "CIRCLE")
tft.fill(gc9a01.BLACK)
for r in range(8, 120, 8):
    tft.circle(CX, CY, r, gc9a01.color565(r * 2, 255 - r * 2, 128))
    _fps_draw(tft)
pause()

# ── 3. Colour wheel gradient ──────────────────────────────────────────────────
print("3. colour wheel")
banner(tft, "COLOR WHEEL")
tft.fill(gc9a01.BLACK)
for deg in range(360):
    rad = math.radians(deg)
    pos = deg % 255
    if pos < 85:
        c = gc9a01.color565(255 - pos * 3, 0, pos * 3)
    elif pos < 170:
        pos -= 85; c = gc9a01.color565(0, pos * 3, 255 - pos * 3)
    else:
        pos -= 170; c = gc9a01.color565(pos * 3, 255 - pos * 3, 0)
    for r in range(20, 107, 2):
        x = CX + int(r * math.cos(rad))
        y = CY + int(r * math.sin(rad))
        if y < _FPS_Y:
            tft.pixel(x, y, c)
    _fps_draw(tft)
pause()

# ── 4. Text with two fonts ────────────────────────────────────────────────────
print("4. text")
banner(tft, "TEXT")
tft.fill(gc9a01.BLACK)
lines_small = [
    ("GC9A01  240x240",  gc9a01.CYAN,    10),
    ("Pico W  RP2040",   gc9a01.GREEN,   30),
    ("60 MHz SPI",       gc9a01.YELLOW,  50),
    ("MicroPython",      gc9a01.MAGENTA, 70),
    ("C module driver",  gc9a01.WHITE,   90),
]
for text, col, y in lines_small:
    x = (W - len(text) * small.WIDTH) // 2
    tft.text(small, text, max(x, 0), y, col, gc9a01.BLACK)

tft.circle(CX, CY, 118, gc9a01.WHITE)
pause(3000)

# big font
banner(tft, "BIG FONT")
tft.fill(gc9a01.BLACK)
words = [("ROUND", gc9a01.CYAN, 40), ("DISPLAY", gc9a01.YELLOW, 90), ("HACKS", gc9a01.MAGENTA, 140)]
for word, col, y in words:
    x = (W - len(word) * big.WIDTH) // 2
    tft.text(big, word, max(x, 0), y, col, gc9a01.BLACK)
pause(3000)

# ── 5. Rotations 0-7 ─────────────────────────────────────────────────────────
print("5. rotations")
for rot in range(8):
    tft.fill(gc9a01.BLACK)
    tft.rotation(rot)
    label = "ROT {}".format(rot)
    x = (tft.width()  - len(label) * big.WIDTH)  // 2
    y = (tft.height() - big.HEIGHT) // 2
    tft.text(big, label, max(x, 0), y, gc9a01.GREEN, gc9a01.BLACK)
    pause(1200)

tft.rotation(0)  # back to normal

# ── 6. Vertical scroll (feather) ─────────────────────────────────────────────
print("6. feather scroll")
banner(tft, "SCROLL")

def color_wheel(pos):
    pos = (255 - pos) % 255
    if pos < 85:   return gc9a01.color565(255 - pos * 3, 0, pos * 3)
    if pos < 170:  pos -= 85;  return gc9a01.color565(0, pos * 3, 255 - pos * 3)
    pos -= 170;    return gc9a01.color565(pos * 3, 255 - pos * 3, 0)

def between(left, right, along):
    dist = (1 - math.cos(along * math.pi)) / 2
    return left * (1 - dist) + right * dist

tft.fill(gc9a01.BLACK)
# Protect bottom 25 rows from scrolling so FPS bar stays fixed
tft.vscrdef(0, _FPS_Y, _FPS_H)

scroll = 0
wheel  = 0
half   = (_FPS_Y // 2) - 1
interval = 0; increment = 0; counter = 1
current_y = 0; last_y = 0
x_offsets = [x * (W // 8) - 1 for x in range(2, 9)]

for _ in range(W * 2):   # two full sweeps then move on
    if counter > interval:
        last_y    = current_y
        current_y = random.randint(0, half)
        counter   = 0
        interval  = random.randint(10, 100)
        increment = 1 / interval

    tft.vline(scroll, 0, _FPS_Y, gc9a01.BLACK)
    tft.vscsad(scroll)
    tween = int(between(last_y, current_y, counter * increment))

    for i, xo in enumerate(x_offsets):
        tft.pixel((scroll + xo) % W, half + tween, color_wheel(wheel + (i << 2)))
        tft.pixel((scroll + xo) % W, half - tween, color_wheel(wheel + (i << 2)))

    _fps_draw(tft)
    scroll = (scroll + 1) % W
    wheel  = (wheel  + 1) % 256
    counter += 1
    utime.sleep_ms(5)

# ── Done ──────────────────────────────────────────────────────────────────────
tft.vscrdef(0, H, 0)
tft.vscsad(0)
tft.rotation(0)
banner(tft, "DONE!", gc9a01.GREEN)
print("demo complete")
