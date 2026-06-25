"""
demo_scene.py — animated scenes for the GC9A01 240×240 round display.

Requires a GC9A01FB (or GC9A01PIO) instance from gc9a01.py / gc9a01_pico_pio.py.

Scenes
------
  StaticSnowScene(display, pixel_size, mode, speed, fps_debug)
      Classic CRT TV static / snow.  Runs until KeyboardInterrupt.

  AcidwarpScene(display, pixel_size, speed, mode, fps_debug)
      Acidwarp / WinAMP-style psychedelic plasma.  Pre-computes sin, distance,
      and angle lookup tables at startup, then the inner loop is pure integer
      table lookups — far cheaper per frame than StaticSnowScene.
      Runs until KeyboardInterrupt.
"""

import time   # type: ignore  (MicroPython stubs absent from CPython type checker)
import random
import gc9a01

# MicroPython-only time functions — aliased here so the rest of the file is clean.
_ticks_ms   = time.ticks_ms    # type: ignore[attr-defined]
_ticks_diff = time.ticks_diff  # type: ignore[attr-defined]
_sleep_ms   = time.sleep_ms    # type: ignore[attr-defined]

# Footer geometry
_FOOTER_Y = 240 - 30   # top of 30 px footer strip = y 210
_FOOTER_H = 30


def StaticSnowScene(display, pixel_size=2, mode='bw', speed=0, fps_debug=False, frames=0):
    """
    CRT TV static / snow effect.

    Parameters
    ----------
    display    : GC9A01FB  — framebuffer-backed display instance
    pixel_size : int 1–8   — noise grain in pixels; 1 = dense, 4 = chunky
    mode       : str       — 'bw' (black & white) or 'color'
    speed      : int       — FPS cap; 0 = uncapped (as fast as possible)
    fps_debug  : bool      — overlay live FPS counter in the bottom 30 px footer

    FPS accuracy note
    -----------------
    ticks_ms() is a single CPU register read — free.  Displaying the counter
    via fb.text() is also cheap.  The real costs are random-number generation
    and the SPI flush (≈23 ms minimum at 40 MHz for the full 115 KB buffer).
    The reported FPS therefore accurately reflects true frame throughput.

    Rough throughput guide (RP2040 @ 250 MHz, 40 MHz SPI, no FPS cap):
      pixel_size=1 : ~8–12 FPS  (57 600 blocks, dominated by Python loop)
      pixel_size=2 : ~18–25 FPS (14 400 blocks)
      pixel_size=4 : ~35–42 FPS ( 3 600 blocks, SPI-bound)
    """
    fb   = display.fb
    rb   = random.getrandbits
    cols = 240 // pixel_size
    rows = 240 // pixel_size
    ps   = pixel_size

    min_ms = (1000 // speed) if speed > 0 else 0

    fps    = 0.0
    t_prev = _ticks_ms()
    frame  = 0

    while True:
        t0 = _ticks_ms()

        if mode == 'bw':
            # One getrandbits(30) call yields 30 pixels of entropy,
            # cutting overhead 30× vs a per-pixel call.
            bits = bits_left = 0
            for y in range(rows):
                for x in range(cols):
                    if not bits_left:
                        bits      = rb(30)
                        bits_left = 30
                    fb.fill_rect(x * ps, y * ps, ps, ps,
                                 gc9a01.WHITE_FB if (bits & 1) else gc9a01.BLACK_FB)
                    bits      >>= 1
                    bits_left  -= 1
        else:
            # A raw 16-bit random word is a valid RGB565 color — no conversion
            # needed since we want uniform noise across all hues.
            for y in range(rows):
                for x in range(cols):
                    fb.fill_rect(x * ps, y * ps, ps, ps, rb(16))

        if fps_debug:
            label = "FPS:{:5.1f}".format(fps)
            lw    = len(label) * 8               # label width in pixels (8 px/char)
            lx    = (240 - lw) // 2              # centered horizontally
            ly    = _FOOTER_Y + (_FOOTER_H - 8) // 2  # centered vertically in footer
            fb.fill_rect(0, _FOOTER_Y, 240, _FOOTER_H, gc9a01.BLACK_FB)
            fb.text(label, lx, ly, gc9a01.WHITE_FB)

        display.show()

        now    = _ticks_ms()
        dt     = _ticks_diff(now, t_prev)
        t_prev = now
        if dt > 0:
            fps = (0.85 * fps + 0.15 * (1000.0 / dt)) if fps else (1000.0 / dt)

        frame += 1
        if frames and frame >= frames:
            return

        if min_ms:
            spent = _ticks_diff(_ticks_ms(), t0)
            gap   = min_ms - spent
            if gap > 0:
                _sleep_ms(gap)


# ── Acidwarp / psychedelic plasma ─────────────────────────────────────────────

_PLASMA, _RINGS, _TUNNEL, _VORTEX = 0, 1, 2, 3
_MODE_NAMES = ('plasma', 'rings', 'tunnel', 'vortex')


def AcidwarpScene(display, pixel_size=4, speed=2, mode='plasma', fps_debug=False, frames=0):
    """
    Acidwarp / WinAMP-style psychedelic plasma effect.

    Unlike StaticSnowScene, every pixel value comes from a table lookup rather
    than random number generation, so the inner loop is cheap enough to run
    smoothly at pixel_size=4 on RP2040.

    Parameters
    ----------
    display    : GC9A01FB or GC9A01PIO
    pixel_size : int 2-8    — block size; 4 recommended (60×60 grid)
    speed      : int 1-8    — palette cycle rate per frame
    mode       : str        — 'plasma' | 'rings' | 'tunnel' | 'vortex' | 'auto'
                              'auto' cycles through all four every ~180 frames
    fps_debug  : bool       — live FPS counter in the 30 px footer

    Table memory (pixel_size=4, 60×60 grid)
    ─────────────────────────────────────────
      sin table  : 256 ints  ≈  2 KB
      HSV palette: 256 ints  ≈  2 KB
      dist table : 3 600 B   ≈  3.5 KB
      angle table: 3 600 B   ≈  3.5 KB
      Total                  ≈ 11 KB  (vs 115 KB framebuffer — negligible)

    Patterns
    ────────
      plasma : sum of three sine waves + radial distance — classic Acidwarp
      rings  : pure distance field + palette cycling → concentric neon rings
      tunnel : XOR of block coords → zooming diamond / kaleidoscope tunnel
      vortex : angle + distance → inward-spinning colour spiral
    """
    import math
    print("AcidwarpScene: building tables …")

    cols = 240 // pixel_size
    rows = 240 // pixel_size
    ps   = pixel_size
    cx   = cols >> 1
    cy   = rows >> 1

    # ── Sin table: 256 entries, values 0-255 ─────────────────────────────────
    SIN = [int(127.5 + 127.5 * math.sin(2 * math.pi * i / 256)) for i in range(256)]

    # ── Full-spectrum HSV palette (S=1, V=1), color_fb-encoded ───────────────
    pal = []
    for i in range(256):
        hi = (i * 6) >> 8          # hue sector 0-5
        f  = (i * 6) & 0xFF        # fractional part 0-255
        fi = 255 - f
        if   hi == 0: r, g, b = 255,  f,   0
        elif hi == 1: r, g, b = fi,  255,   0
        elif hi == 2: r, g, b =  0,  255,   f
        elif hi == 3: r, g, b =  0,   fi, 255
        elif hi == 4: r, g, b =  f,    0, 255
        else:         r, g, b = 255,   0,  fi
        pal.append(gc9a01.color_fb(r, g, b))

    # ── Radial distance + angle tables (bytearrays — compact, fast indexing) ──
    max_d = math.sqrt(cx * cx + cy * cy) or 1.0
    dist  = bytearray(cols * rows)
    ang   = bytearray(cols * rows)
    for y in range(rows):
        dy = y - cy
        for x in range(cols):
            dx   = x - cx
            dist[y * cols + x] = min(255, int(math.sqrt(dx*dx + dy*dy) * 255.0 / max_d))
            ang [y * cols + x] = int(((math.atan2(dy, dx) / math.pi + 1.0) * 0.5) * 255) & 0xFF

    print("AcidwarpScene: ready.")

    # ── Mode selection ────────────────────────────────────────────────────────
    if mode == 'auto':
        m    = _PLASMA
        auto = True
    elif mode in _MODE_NAMES:
        m    = _MODE_NAMES.index(mode)
        auto = False
    else:
        m    = _PLASMA
        auto = False

    fb     = display.fb
    t      = 0
    frame  = 0
    fps    = 0.0
    t_prev = _ticks_ms()

    while True:
        if auto and not (frame % 180):
            m = (m + 1) & 3

        for y in range(rows):
            ybase = y * cols
            yps   = y * ps
            # Hoist per-row terms outside the x loop
            sy    = SIN[(y * 5 + t) & 0xFF]

            for x in range(cols):
                pos = ybase + x
                v   = 0

                if m == _PLASMA:
                    v = (SIN[(x * 5 + t * 3) & 0xFF] + sy +
                         dist[pos] +
                         SIN[(x * 3 + y * 3 + t * 2) & 0xFF]) >> 2
                elif m == _RINGS:
                    v = dist[pos]
                elif m == _TUNNEL:
                    v = ((x ^ y) * 4 + t * 3) & 0xFF
                elif m == _VORTEX:
                    v = (ang[pos] + (dist[pos] >> 1) + t * 2) & 0xFF

                fb.fill_rect(x * ps, yps, ps, ps, pal[(v + t) & 0xFF])

        t     = (t + speed) & 0xFF
        frame += 1

        if fps_debug:
            label = "FPS:{:5.1f}".format(fps)
            lw    = len(label) * 8
            lx    = (240 - lw) // 2
            ly    = _FOOTER_Y + (_FOOTER_H - 8) // 2
            fb.fill_rect(0, _FOOTER_Y, 240, _FOOTER_H, gc9a01.BLACK_FB)
            fb.text(label, lx, ly, gc9a01.WHITE_FB)

        display.show()

        now    = _ticks_ms()
        dt     = _ticks_diff(now, t_prev)
        t_prev = now
        if dt > 0:
            fps = (0.85 * fps + 0.15 * (1000.0 / dt)) if fps else (1000.0 / dt)

        if frames and frame >= frames:
            return
