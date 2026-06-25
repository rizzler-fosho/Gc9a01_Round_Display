"""
acidwarp_demo.py — drives the AcidwarpFB C extension on the GC9A01 round display.

Requires firmware built with both gc9a01 and acidwarp user-C-modules.
Upload this file alongside tft_config.py, then run:
    mpremote run acidwarp_demo.py

Controls (no hardware buttons needed — it just loops):
    Cycles through all 41 patterns, 5 s each.
    Palette rotates through all 8 types (RGBW → WHITE → PASTEL → HSV × 2 lightning variants).
    t (palette phase) increments by 3 each frame for animation.

Memory note: ~113 KB framebuffer is allocated once and reused.  Do NOT import
rizz_effects or load font modules at the same time — the Pico W only has ~264 KB heap.
"""

import gc
import utime
import machine
import gc9a01
import tft_config
import acidwarp

_TIMELRAW = 0x40054028   # RP2040 Timer Low Raw register — µs since boot

def run():
    tft = tft_config.config()
    tft.init()
    tft.fill(gc9a01.BLACK)

    print("acidwarp: NUM_PATTERNS =", acidwarp.NUM_PATTERNS)
    gc.collect()
    print("free heap before alloc:", gc.mem_free())

    aw = acidwarp.AcidwarpFB()

    gc.collect()
    print("free heap after alloc: ", gc.mem_free())

    pat      = 0
    t        = 0
    pal_type = acidwarp.PAL_HSV
    aw.set_palette(pal_type)

    frame_count = 0
    fps_smooth  = 0.0
    last_us     = machine.mem32[_TIMELRAW]

    SECS_PER_PAT = 5
    us_per_pat   = SECS_PER_PAT * 1_000_000
    pat_start    = last_us

    while True:
        # --- render ---
        aw.next_frame(pat, t)
        aw.show(tft)
        t = (t + 3) & 0xFF

        # --- FPS ---
        now     = machine.mem32[_TIMELRAW]
        dt      = now - last_us
        last_us = now
        if dt > 0:
            raw        = 1_000_000.0 / dt
            fps_smooth = (0.9 * fps_smooth + 0.1 * raw) if fps_smooth else raw
        frame_count += 1

        # --- advance pattern every SECS_PER_PAT ---
        if now - pat_start >= us_per_pat:
            pat       = (pat + 1) % acidwarp.NUM_PATTERNS
            pal_type  = (pal_type + 1) % acidwarp.NUM_PATTERNS  # wraps fine (8 types)
            aw.set_palette(pal_type % 8)
            pat_start = now
            print("pat={:2d}  pal={:d}  fps={:.1f}".format(pat, pal_type % 8, fps_smooth))

run()
