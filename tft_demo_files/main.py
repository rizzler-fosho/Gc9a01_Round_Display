"""
Hardware sanity test — direct-write SPI then PIO framebuffer.

Step 1: hardware SPI (known working) fills the screen red.
        If this is blank the wiring has changed — check DC/CS/RST.

Step 2: PIO framebuffer fills the screen blue + white text.
        Uses show_slow() (sm.put loop, no DMA) to isolate DMA from PIO.

Pico wiring: GP2=SCK  GP3=MOSI  GP4=DC  GP5=CS  GP6=RST  GP7=BL
"""

from machine import SPI, Pin
import time
import gc9a01

gc9a01.set_max_cpu()

# ── Step 1: direct-write SPI (machine.SPI, no PIO) ───────────────────────────
print("Step 1: direct-write SPI — fill RED")
spi = SPI(0, baudrate=40_000_000, polarity=0, phase=0, sck=Pin(2), mosi=Pin(3))
dw = gc9a01.GC9A01(
    spi,
    dc=Pin(4, Pin.OUT),
    cs=Pin(5, Pin.OUT),
    reset=Pin(6, Pin.OUT),
    backlight=Pin(7, Pin.OUT),
)
dw.fill(gc9a01.RED)
print("  screen should be solid RED — waiting 3 s")
time.sleep(3)

# ── Step 2: PIO framebuffer, slow path (sm.put, no DMA) ──────────────────────
print("Step 2: PIO framebuffer — fill BLUE + text (show_slow)")
import gc9a01_pico_pio
fb = gc9a01_pico_pio.GC9A01PIO(
    mosi=Pin(3), sck=Pin(2),
    dc=Pin(4, Pin.OUT),
    cs=Pin(5, Pin.OUT),
    reset=Pin(6, Pin.OUT),
    backlight=Pin(7, Pin.OUT),
)
fb.fill(gc9a01.BLUE_FB)
fb.fb.text("PIO slow", 72, 108, gc9a01.WHITE_FB)
fb.fb.text("show_slow()", 64, 120, gc9a01.WHITE_FB)
fb.show_slow()
print("  screen should be BLUE with white text — waiting 3 s")
time.sleep(3)

# ── Step 3: PIO framebuffer, DMA path ────────────────────────────────────────
print("Step 3: PIO framebuffer — fill GREEN + text (show/DMA)")
fb.fill(gc9a01.GREEN_FB)
fb.fb.text("PIO DMA", 76, 108, gc9a01.WHITE_FB)
fb.fb.text("show()", 84, 120, gc9a01.WHITE_FB)
fb.show()
print("  screen should be GREEN with white text")
print("Done.")
