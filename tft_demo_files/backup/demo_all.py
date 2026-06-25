"""
demo_all.py — comprehensive feature demo for the GC9A01 round display.

Runs on the PIO driver (GC9A01PIO) and cycles through:
  1. Solid colour fills (all 8 built-in colours)
  2. Drawing primitives: pixel, line, rect, hline, vline, circle, fill_circle
  3. Text rendering (built-in 8×8 font)
  4. Scrolling text
  5. Static snow (BW and colour modes)
  6. Acidwarp plasma (all four modes: plasma, rings, tunnel, vortex)

Wiring: GP2=SCK  GP3=MOSI  GP4=DC  GP5=CS  GP6=RST  GP7=BL
"""

from machine import Pin
import gc9a01
import gc9a01_pico_pio
import time

# ── Setup ─────────────────────────────────────────────────────────────────────
print("Overclocking to 250 MHz …")
gc9a01.set_max_cpu()

print("Initialising PIO display …")
d = gc9a01_pico_pio.GC9A01PIO(
    mosi=Pin(3), sck=Pin(2),
    dc=Pin(4, Pin.OUT),
    cs=Pin(5, Pin.OUT),
    reset=Pin(6, Pin.OUT),
    backlight=Pin(7, Pin.OUT),
)

W, H = gc9a01.WIDTH, gc9a01.HEIGHT   # 240, 240
CX, CY = W // 2, H // 2              # 120, 120

PAUSE = 2000   # ms between demo sections


def pause(ms=PAUSE):
    d.show()
    time.sleep_ms(ms)


def banner(label):
    """Clear to black and print a centred label."""
    d.fill(gc9a01.BLACK_FB)
    lw = len(label) * 8
    d.fb.text(label, (W - lw) // 2, CY - 4, gc9a01.WHITE_FB)
    d.show()
    time.sleep_ms(600)


# ── 1. Solid colour fills ─────────────────────────────────────────────────────
print("1. Solid colour fills")
COLOURS = [
    ("RED",     gc9a01.RED_FB),
    ("GREEN",   gc9a01.GREEN_FB),
    ("BLUE",    gc9a01.BLUE_FB),
    ("CYAN",    gc9a01.CYAN_FB),
    ("MAGENTA", gc9a01.MAGENTA_FB),
    ("YELLOW",  gc9a01.YELLOW_FB),
    ("WHITE",   gc9a01.WHITE_FB),
    ("BLACK",   gc9a01.BLACK_FB),
]
for name, c in COLOURS:
    d.fill(c)
    lw = len(name) * 8
    d.fb.text(name, (W - lw) // 2, CY - 4,
              gc9a01.BLACK_FB if c == gc9a01.WHITE_FB else gc9a01.WHITE_FB)
    pause(800)

# ── 2. Drawing primitives ─────────────────────────────────────────────────────
print("2. Drawing primitives")

banner("PIXEL")
for i in range(0, W, 4):
    c = gc9a01.color_fb(i, 255 - i, 128)
    d.fb.pixel(i, CY, c)
    d.fb.pixel(CX, i, c)
pause()

banner("HLINE / VLINE")
for i in range(0, H, 8):
    c = gc9a01.color_fb(i, 128, 255 - i)
    d.fb.hline(0, i, W, c)
d.fb.vline(CX, 0, H, gc9a01.WHITE_FB)
pause()

banner("RECT")
d.fill(gc9a01.BLACK_FB)
for r in range(10, 120, 10):
    c = gc9a01.color_fb(r * 2, 255 - r * 2, 128)
    d.fb.rect(CX - r, CY - r, r * 2, r * 2, c)
pause()

banner("FILL_RECT")
d.fill(gc9a01.BLACK_FB)
cols_fb = [gc9a01.RED_FB, gc9a01.GREEN_FB, gc9a01.BLUE_FB, gc9a01.YELLOW_FB,
           gc9a01.CYAN_FB, gc9a01.MAGENTA_FB, gc9a01.WHITE_FB, gc9a01.BLACK_FB]
stripe = W // len(cols_fb)
for i, c in enumerate(cols_fb):
    d.fb.fill_rect(i * stripe, 0, stripe, H, c)
pause()

banner("LINE")
d.fill(gc9a01.BLACK_FB)
for i in range(0, 360, 12):
    import math
    rad = math.radians(i)
    x1 = CX + int(110 * math.cos(rad))
    y1 = CY + int(110 * math.sin(rad))
    c = gc9a01.color_fb(int(127 + 127 * math.cos(rad)),
                        int(127 + 127 * math.sin(rad)), 128)
    d.fb.line(CX, CY, x1, y1, c)
pause()

banner("CIRCLE")
d.fill(gc9a01.BLACK_FB)
for r in range(10, 120, 10):
    c = gc9a01.color_fb(r * 2, 255 - r * 2, 128)
    # Use parent's midpoint circle algorithm (inherited by GC9A01PIO via GC9A01)
    gc9a01.GC9A01.circle(d, CX, CY, r, c)
pause()

banner("FILL_CIRCLE")
d.fill(gc9a01.BLACK_FB)
for r in range(110, 0, -10):
    c = gc9a01.color_fb(r * 2, 255 - r * 2, 128)
    gc9a01.GC9A01.fill_circle(d, CX, CY, r, c)
pause()

# ── 3. Text rendering ─────────────────────────────────────────────────────────
print("3. Text rendering")
banner("TEXT")
d.fill(gc9a01.BLACK_FB)
lines = [
    ("GC9A01  240x240", gc9a01.CYAN_FB,    8),
    ("PIO + DMA  80MHz", gc9a01.GREEN_FB,  24),
    ("RP2040  250MHz",   gc9a01.YELLOW_FB, 40),
    ("RGB565 framebuf",  gc9a01.MAGENTA_FB,56),
    ("MicroPython",      gc9a01.WHITE_FB,  72),
]
for text, c, y in lines:
    lw = len(text) * 8
    d.fb.text(text, (W - lw) // 2, y, c)
# Draw a decorative border
gc9a01.GC9A01.circle(d, CX, CY, 118, gc9a01.WHITE_FB)
pause(3000)

# ── 4. Scroll ─────────────────────────────────────────────────────────────────
print("4. Scroll")
banner("SCROLL")
d.fill(gc9a01.BLACK_FB)
for i in range(0, H, 16):
    label = "Line {:2d}".format(i // 16)
    d.fb.text(label, 0, i, gc9a01.color_fb(i, 255 - i, 128))
pause(800)
for _ in range(60):
    d.fb.scroll(0, -2)
    pause(16)

# ── 5. Static snow ────────────────────────────────────────────────────────────
print("5. Static snow — BW, pixel_size=2, 60 frames")
from demo_scene import StaticSnowScene
banner("SNOW  BW")
StaticSnowScene(d, pixel_size=2, mode='bw',    fps_debug=True, frames=60)

print("5b. Static snow — colour, pixel_size=4, 60 frames")
banner("SNOW COLOR")
StaticSnowScene(d, pixel_size=4, mode='color', fps_debug=True, frames=60)

# ── 6. Acidwarp / psychedelic plasma ──────────────────────────────────────────
print("6. Acidwarp plasma")
from demo_scene import AcidwarpScene
for mode_name in ('plasma', 'rings', 'tunnel', 'vortex'):
    print("  mode:", mode_name)
    banner("ACID " + mode_name.upper())
    AcidwarpScene(d, pixel_size=4, speed=3, mode=mode_name, fps_debug=True, frames=120)

# ── 7. Auto-cycle all acidwarp modes ─────────────────────────────────────────
print("7. Acidwarp auto-cycle (press Ctrl+C to stop)")
banner("ACID AUTO")
AcidwarpScene(d, pixel_size=4, speed=2, mode='auto', fps_debug=True)
