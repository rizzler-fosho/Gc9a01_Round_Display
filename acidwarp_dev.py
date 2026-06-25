"""
acidwarp_dev.py — high-performance acidwarp for GC9A01 240×240 round display.

Speedups vs acidwarp_demo.py:
  • CPU overclocked to 270 MHz       (2.16× compute boost)
  • PIO SPI at 67.5 MHz              (vs 60 MHz software SPI)
  • DMA pixel transfer               (hardware streams 115 KB, CPU runs freely)
  • Double-buffer: 8-bit compute     (DMA and compute run in parallel)

Double-buffer pipeline:
  ┌── Core 0 ──────────────────────────────────────────────────────────────┐
  │                                                                        │
  │   kick DMA(disp_buf)             compute 8-bit(idx_buf)               │
  │   ├── DMA hardware ──────────────────────────────────────────────────► │
  │   │   ~13.7 ms @ 67.5 MHz SPI                                         │
  │   │                                                                    │
  │   └── CPU: next_frame_8bit() ~3-8 ms ──────►  wait for DMA            │
  │                                                │                       │
  │                                      Viper: expand idx_buf→disp_buf   │
  │                                      ~1.5 ms (57 600 palette lookups) │
  │                                                │                       │
  │   ◄──────────────────── next frame ────────────┘                       │
  └────────────────────────────────────────────────────────────────────────┘

Frame time ≈ max(DMA ~13.7 ms, compute ~3-8 ms) + expand ~1.5 ms ≈ 65 FPS

Memory:
  AcidwarpGen (no pixel buf)    ~0.6 KB
  idx_buf  8-bit, 240×240      57.6 KB
  disp_buf 16-bit, 240×240    115.2 KB
  palette bytes                  0.5 KB
  ─────────────────────────────────────
  Total buffers                 173.9 KB  (fits in ~205 KB available heap)

Wiring (tft_config.py, DO NOT CHANGE):
  GP2=SCK  GP3=MOSI  GP4=DC  GP5=CS  GP6=RST  GP7=BL
"""

import machine, rp2, time, gc, micropython
import gc9a01, tft_config, acidwarp
from machine import Pin, mem32

# ── 1. Overclock ──────────────────────────────────────────────────────────────
machine.freq(270_000_000)
print("CPU:", machine.freq() // 1_000_000, "MHz")

# ── 2. Display init (gc9a01 C module owns SPI0 on GP2/GP3 until step 4) ──────
tft = tft_config.config()
tft.init()
tft.fill(gc9a01.BLACK)
# After here, do NOT call tft.* methods — step 4 reclaims GP2/GP3 for PIO.

# ── 3. PIO SPI program ────────────────────────────────────────────────────────
# CPOL=0 CPHA=0, MSB-first, 8-bit autopull.
# DMA byte-replication: 8-bit write to 32-bit FIFO → 0xBB→0xBBBBBBBB in OSR.
# SHIFT_LEFT + pull_thresh=8 shifts only bits[31:24] per word = byte MSB-first.
@rp2.asm_pio(out_shiftdir=rp2.PIO.SHIFT_LEFT, autopull=True, pull_thresh=8,
             sideset_init=rp2.PIO.OUT_LOW, out_init=rp2.PIO.OUT_LOW)
def _pio_spi_tx():
    out(pins, 1) .side(0) [1]
    nop()        .side(1) [1]

# ── 4. Pins + PIO state machine ───────────────────────────────────────────────
_SCK  = Pin(2)
_MOSI = Pin(3)
_DC   = Pin(4, Pin.OUT, value=0)
_CS   = Pin(5, Pin.OUT, value=1)

_sm = rp2.StateMachine(0, _pio_spi_tx, freq=270_000_000,
                       out_base=_MOSI, sideset_base=_SCK)
_sm.active(1)

# ── 5. DMA → PIO TX FIFO ─────────────────────────────────────────────────────
_PIO0_TX0   = const(0x50200010)   # PIO0 SM0 TX FIFO
_DREQ_TX0   = const(0)            # DREQ for PIO0 SM0 TX

_dma = rp2.DMA()
_dma_ctrl = _dma.pack_ctrl(
    size=0,               # byte transfers (byte-replication fills 32-bit word)
    inc_read=True,
    inc_write=False,
    treq_sel=_DREQ_TX0,
    bswap=False,          # disp_buf is already big-endian RGB565
)

# ── 6. PIO helpers ────────────────────────────────────────────────────────────
def _pio_drain():
    while _sm.tx_fifo():
        pass
    time.sleep_us(1)

def _pio_byte(b):
    _sm.put(b << 24)

def _cmd(cmd, data=None):
    _DC.value(0); _CS.value(0)
    _pio_byte(cmd); _pio_drain(); _CS.value(1)
    if data:
        _DC.value(1); _CS.value(0)
        for b in data:
            _pio_byte(b)
        _pio_drain(); _CS.value(1)

def _open_full_window():
    """CASET + RASET 0..239, RAMWR, leave CS LOW — GC9A01 auto-wraps at 240×240."""
    _cmd(0x2A, (0x00, 0x00, 0x00, 0xEF))
    _cmd(0x2B, (0x00, 0x00, 0x00, 0xEF))
    _DC.value(0); _CS.value(0)
    _pio_byte(0x2C); _pio_drain()
    _DC.value(1)

# ── 7. Allocate buffers ───────────────────────────────────────────────────────
gc.collect()
print("free heap before buffers:", gc.mem_free())

gen      = acidwarp.AcidwarpGen()           # ~0.6 KB: palette + state, no pixel buf
idx_buf  = bytearray(240 * 240)             # 57.6 KB: 8-bit palette indices (compute target)
disp_buf = bytearray(240 * 240 * 2)        # 115.2 KB: 16-bit RGB565 (DMA source)
pal      = gen.get_palette_bytes()          # 512 B: RGB565 palette for Viper expander

gc.collect()
print("free heap after  buffers:", gc.mem_free())

# ── 8. Viper palette expander ─────────────────────────────────────────────────
# Expands 57 600 8-bit palette indices in idx_buf into 16-bit RGB565 in disp_buf.
# At 270 MHz: ~57 600 × 9 cycles / 270 MHz ≈ 1.9 ms.
@micropython.viper
def _expand(src: ptr8, dst: ptr8, pal: ptr8, n: int):
    i = 0
    while i < n:
        p = int(src[i]) << 1    # palette entry = 2 bytes starting at p
        dst[i + i]     = pal[p]
        dst[i + i + 1] = pal[p + 1]
        i += 1

# ── 9. Open pixel stream (one-time) ───────────────────────────────────────────
_open_full_window()
# CS stays LOW.  All subsequent DMA bursts of 115 200 bytes land as pixel data.

# ── 10. Hardware µs timer ─────────────────────────────────────────────────────
_TIMELRAW = const(0x40054028)

# ── 11. Pattern + palette table ───────────────────────────────────────────────
_PALETTES = (
    acidwarp.PAL_HSV,    acidwarp.PAL_HSV_L,
    acidwarp.PAL_RGBW,   acidwarp.PAL_RGBW_L,
    acidwarp.PAL_PASTEL, acidwarp.PAL_PAST_L,
    acidwarp.PAL_WHITE,  acidwarp.PAL_WHITE_L,
)
_N_PAL = len(_PALETTES)

# ── 12. Prime the pipeline: render frame 0 before entering the loop ───────────
gen.set_palette(_PALETTES[0])
pal = gen.get_palette_bytes()
gen.next_frame_8bit(idx_buf, 0, 0)
_expand(idx_buf, disp_buf, pal, 240 * 240)

# ── 13. Main loop ─────────────────────────────────────────────────────────────
def run():
    global pal        # pal is reassigned here on palette change; declare global so
                      # Python doesn't treat it as an uninitialized local throughout
    pat     = 0
    t       = 3       # advance one step from the primed frame
    fps     = 0.0
    pal_idx = 0

    last_us = mem32[_TIMELRAW]
    t_pat   = last_us
    US_PAT  = const(5_000_000)

    while True:
        # ── Kick DMA for current disp_buf ────────────────────────────────────
        # Hardware streams 115 200 bytes → PIO TX FIFO → GC9A01 pixel stream.
        _dma.config(
            read=disp_buf,
            write=_PIO0_TX0,
            count=len(disp_buf),
            ctrl=_dma_ctrl,
            trigger=True,
        )

        # ── Compute next 8-bit frame WHILE DMA transfers the previous one ────
        gen.next_frame_8bit(idx_buf, pat, t)
        t = (t + 3) & 0xFF

        # ── Wait for DMA to finish ────────────────────────────────────────────
        while _dma.active():
            pass

        # ── Viper-expand 8-bit idx_buf → 16-bit disp_buf (~1.9 ms) ──────────
        _expand(idx_buf, disp_buf, pal, 240 * 240)

        # ── FPS ───────────────────────────────────────────────────────────────
        now     = mem32[_TIMELRAW]
        dt      = now - last_us
        last_us = now
        if dt > 0:
            raw = 1_000_000.0 / dt
            fps = (0.9 * fps + 0.1 * raw) if fps else raw

        # ── Pattern advance ───────────────────────────────────────────────────
        if now - t_pat >= US_PAT:
            pat     = (pat + 1) % acidwarp.NUM_PATTERNS
            pal_idx = (pal_idx + 1) % _N_PAL
            gen.set_palette(_PALETTES[pal_idx])
            pal = gen.get_palette_bytes()   # refresh Viper's palette copy
            t_pat = now
            print("pat={:2d}  pal={:d}  fps={:.1f}".format(pat, pal_idx, fps))

run()
