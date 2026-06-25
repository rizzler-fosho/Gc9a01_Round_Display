"""
gc9a01_pico_pio.py — PIO + DMA GC9A01 driver for RP2040 / RP2350.

Drop-in replacement for GC9A01FB.  Uses a PIO state machine for SPI TX at up
to 80 MHz and DMA-driven frame flushes.

Single-buffer mode (default)
─────────────────────────────
  One 115 KB framebuffer in SRAM.  show() sets the full-screen window, then
  DMA-blasts the buffer to the PIO TX FIFO on Core 0 — blocking until the
  transfer completes (~11.5 ms at 80 MHz, vs ~23 ms at 40 MHz software SPI).
  Safe on RP2040 (264 KB SRAM); no second buffer, no Core 1 thread.

Double-buffer mode  (double_buffer=True, RP2350 / large-SRAM boards only)
──────────────────────────────────────────────────────────────────────────
  Two 115 KB buffers = 230 KB.  Core 1 sends the front buffer via DMA while
  Core 0 draws into the back buffer.  show() swaps pointers and signals Core 1,
  returning immediately — generation and transfer overlap fully.
  If the second allocation fails a MemoryError is caught and the driver falls
  back to single-buffer mode automatically.

Expected gains vs software SPI at 40 MHz (RP2040 @ 250 MHz)
─────────────────────────────────────────────────────────────
  Single-buffer PIO:
    pixel_size=4 : ~35 FPS  →  ~55 FPS   (faster SPI transfer)
    pixel_size=2 : ~15 FPS  →  ~20 FPS
  Double-buffer PIO (RP2350):
    pixel_size=4 : ~35 FPS  →  ~70 FPS   (overlap + faster SPI)

Wiring (same pins, no machine.SPI object needed)
────────────────────────────────────────────────
  mosi=Pin(3)  sck=Pin(2)  dc=Pin(4)  cs=Pin(5)  reset=Pin(6)  bl=Pin(7)

Quick start
───────────
  from machine import Pin
  import gc9a01, gc9a01_pico_pio as pio_drv
  gc9a01.set_max_cpu()
  d = pio_drv.GC9A01PIO(
      mosi=Pin(3), sck=Pin(2),
      dc=Pin(4, Pin.OUT), cs=Pin(5, Pin.OUT),
      reset=Pin(6, Pin.OUT), backlight=Pin(7, Pin.OUT),
  )
  d.fill(gc9a01.BLUE_FB)
  d.show()
"""

import time
import rp2
import machine
import gc9a01


# ── PIO SPI TX program ────────────────────────────────────────────────────────
# CPOL=0 CPHA=0, MSB first.  Sideset = SCK.  out pin = MOSI.
# 2 SM cycles per bit → SCK = SM_freq / 2.
#
# DMA uses 8-bit byte mode.  The RP2040/RP2350 replicates a byte write across
# all four lanes of the 32-bit FIFO word (0xAB → 0xABABABAB).  With SHIFT_LEFT
# + pull_thresh=8 the SM pulls that word, shifts out the top 8 bits (the
# original byte, MSB first), then autopulls for the next byte.

@rp2.asm_pio(
    out_init=rp2.PIO.OUT_LOW,
    sideset_init=rp2.PIO.OUT_LOW,
    out_shiftdir=rp2.PIO.SHIFT_LEFT,
    autopull=True,
    pull_thresh=8,
)
def _spi_tx():
    out(pins, 1)  .side(0)   # MOSI valid; SCK low
    nop()         .side(1)   # SCK high — GC9A01 samples on rising edge


# ── Hardware register constants ───────────────────────────────────────────────
_PIO_BASE = (0x50200000, 0x50300000, 0x50400000)  # PIO0, PIO1, PIO2
_TXF_OFF  = 0x010   # TX FIFO SM0; +4 per additional SM

# DMA DREQ indices for PIO TX (RP2040 TRM Table 120; RP2350 TRM Table 121)
_TX_DREQ = (
    ( 0,  1,  2,  3),   # PIO0 SM 0-3
    ( 8,  9, 10, 11),   # PIO1 SM 0-3
    (16, 17, 18, 19),   # PIO2 SM 0-3  (RP2350 only)
)

_BUF_BYTES = gc9a01.WIDTH * gc9a01.HEIGHT * 2   # 115 200


class GC9A01PIO(gc9a01.GC9A01):
    """
    PIO + DMA GC9A01 driver.  Drop-in replacement for GC9A01FB.

    Parameters
    ----------
    mosi, sck     : machine.Pin — SPI data and clock (required)
    dc            : machine.Pin — data/command select
    cs            : machine.Pin — chip select (active-low); None = no CS
    reset         : machine.Pin — hardware reset (active-low); None = skip
    backlight     : machine.Pin — backlight enable; None = unmanaged
    rotation      : int 0-4    — see gc9a01._ROTATIONS
    spi_freq      : int        — PIO SPI clock Hz (default 80 MHz)
    pio_id        : int 0-2    — PIO block (0 or 1 on RP2040; 0-2 on RP2350)
    sm_id         : int 0-3    — state machine within that block
    double_buffer : bool       — allocate a second framebuffer for Core 1
                                 overlap (needs ~230 KB free; RP2350 recommended)
    """

    def __init__(
        self,
        dc,
        cs=None,
        reset=None,
        backlight=None,
        rotation=0,
        mosi=None,
        sck=None,
        spi_freq=80_000_000,
        pio_id=0,
        sm_id=0,
        double_buffer=False,
    ):
        if mosi is None or sck is None:
            raise ValueError("mosi and sck pins are required for PIO driver")

        # parent __init__ is not called — it expects a machine.SPI object.
        # We replicate pin setup and call the same _hard_reset/_init chain
        # using the overridden _write_cmd/_write_data below.
        self._dc    = dc
        self._cs    = cs
        self._reset = reset
        self._bl    = backlight
        self.width  = gc9a01.WIDTH
        self.height = gc9a01.HEIGHT
        self._pio_id = pio_id
        self._sm_id  = sm_id

        self._dc.init(self._dc.OUT, value=1)
        if self._cs:
            self._cs.init(self._cs.OUT, value=1)
        if self._reset:
            self._reset.init(self._reset.OUT, value=1)
        if self._bl:
            self._bl.init(self._bl.OUT, value=0)

        # ── Framebuffer(s) ────────────────────────────────────────────────────
        import framebuf
        self._buf    = [bytearray(_BUF_BYTES)]
        self._double = False

        if double_buffer:
            try:
                self._buf.append(bytearray(_BUF_BYTES))
                self._double = True
            except MemoryError:
                print("GC9A01PIO: not enough SRAM for double buffer — single buffer mode")

        self._fbs = [
            framebuf.FrameBuffer(b, gc9a01.WIDTH, gc9a01.HEIGHT, framebuf.RGB565)
            for b in self._buf
        ]
        self._back  = 0
        self._front = 1 if self._double else 0

        if self._double:
            # [0] = new frame ready for Core 1; [1] = Core 1 busy
            self._flag = bytearray(2)

        # ── PIO state machine ─────────────────────────────────────────────────
        sm_freq = min(spi_freq * 2, machine.freq())
        self._sm = rp2.StateMachine(
            pio_id * 4 + sm_id,
            _spi_tx,
            freq=sm_freq,
            out_base=mosi,
            sideset_base=sck,
        )
        self._sm.active(1)

        # Precompute hot-path values
        self._fifo_addr = _PIO_BASE[pio_id] + _TXF_OFF + sm_id * 4
        self._dreq      = _TX_DREQ[pio_id][sm_id]

        # ── DMA channel ───────────────────────────────────────────────────────
        self._dma = rp2.DMA()
        # Control word is constant across all frame transfers — build it once.
        # size=0 = 8-bit byte mode.  On RP2040 the AHB bus may zero-extend narrow
        # writes to the 32-bit PIO FIFO (0xAB → 0x000000AB) rather than replicating
        # them.  bswap=True byte-reverses the 32-bit word before it enters the FIFO:
        # zero-extended: 0x000000AB → bswapped → 0xAB000000 → bits[31:24] = 0xAB ✓
        # replicated:    0xABABABAB → bswapped → 0xABABABAB (no-op, still correct)  ✓
        self._dma_ctrl = self._dma.pack_ctrl(
            size=0,           # 8-bit byte transfers
            inc_read=True,    # advance through source buffer
            inc_write=False,  # stay on FIFO address
            treq_sel=self._dreq,
            bswap=True,       # ensures byte lands in bits[31:24] for SHIFT_LEFT
        )

        # ── Display init ──────────────────────────────────────────────────────
        self._hard_reset()
        self._init()
        self.rotation(rotation)

        if self._bl:
            self._bl.value(1)

        # ── Core 1 sender (double-buffer only) ───────────────────────────────
        if self._double:
            import _thread
            _thread.start_new_thread(self._sender_loop, ())

    # ── PIO-backed SPI (init path; DMA takes over for frame flushes) ──────────

    def _write_cmd(self, cmd):
        if self._cs:
            self._cs.value(0)
        self._dc.value(0)
        self._sm.put(cmd, 24)   # put(v, shift) shifts v LEFT by shift bits
        self._drain()
        self._dc.value(1)
        if self._cs:
            self._cs.value(1)

    def _write_data(self, data):
        if self._cs:
            self._cs.value(0)
        self._dc.value(1)
        for b in data:
            self._sm.put(b, 24)
        self._drain()
        if self._cs:
            self._cs.value(1)

    def _drain(self):
        while self._sm.tx_fifo():
            pass
        time.sleep_us(1)   # type: ignore[attr-defined]

    def _dma_frame(self, buf):
        """Assert CS/DC, DMA buf to PIO FIFO, wait, deassert CS."""
        if self._cs:
            self._cs.value(0)
        self._dc.value(1)
        self._dma.config(
            read=buf,
            write=self._fifo_addr,
            count=_BUF_BYTES,
            ctrl=self._dma_ctrl,
            trigger=True,
        )
        while self._dma.active():
            pass
        # DMA done means all bytes are queued to the FIFO, not necessarily clocked
        # out.  Drain the remaining FIFO words and give the shift register one more
        # byte-time (100 ns at 80 MHz SPI) before deasserting CS.
        self._drain()
        if self._cs:
            self._cs.value(1)

    def show_slow(self):
        """
        Framebuffer flush using sm.put() instead of DMA — ~10× slower but useful
        for isolating DMA problems.  If this shows correct colours but show() does
        not, the issue is in the DMA path.
        """
        self._set_window(0, 0, self.width - 1, self.height - 1)
        if self._cs:
            self._cs.value(0)
        self._dc.value(1)
        for b in self._buf[self._back]:
            self._sm.put(b, 24)
        self._drain()
        if self._cs:
            self._cs.value(1)

    # ── Core 1: double-buffer sender loop ─────────────────────────────────────

    def _sender_loop(self):
        flag = self._flag
        while True:
            while not flag[0]:
                pass
            flag[1] = 1
            self._set_window(0, 0, self.width - 1, self.height - 1)
            self._dma_frame(self._buf[self._front])
            flag[0] = 0
            flag[1] = 0

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def fb(self):
        """Framebuffer safe to draw into at any time."""
        return self._fbs[self._back]

    def show(self):
        """
        Flush the framebuffer to the display.

        Single-buffer: sets the GRAM window, DMA-transfers on Core 0, blocks
        until the transfer completes (~11.5 ms at 80 MHz), then returns.

        Double-buffer: waits for any previous transfer to finish, swaps
        front/back pointers, signals Core 1, and returns immediately.
        """
        if self._double:
            self.wait()
            self._back, self._front = self._front, self._back
            self._flag[0] = 1
        else:
            self._set_window(0, 0, self.width - 1, self.height - 1)
            self._dma_frame(self._buf[0])

    def wait(self):
        """Block until any in-flight DMA transfer has completed."""
        if self._double:
            while self._flag[0] or self._flag[1]:
                pass

    # ── Drawing — same overrides as GC9A01FB ─────────────────────────────────

    def pixel(self, x, y, c):
        self.fb.pixel(x, y, c)

    def fill(self, c):
        self.fb.fill(c)

    def fill_rect(self, x, y, w, h, c):
        self.fb.fill_rect(x, y, w, h, c)

    def hline(self, x, y, w, c):
        self.fb.hline(x, y, w, c)

    def vline(self, x, y, h, c):
        self.fb.vline(x, y, h, c)

    def rect(self, x, y, w, h, c):
        self.fb.rect(x, y, w, h, c)

    def line(self, x0, y0, x1, y1, c):
        self.fb.line(x0, y0, x1, y1, c)

    def text(self, s, x, y, c=None):   # type: ignore[override]
        self.fb.text(s, x, y, gc9a01.WHITE_FB if c is None else c)

    def blit(self, src_fb, x, y, key=-1, palette=None):
        if palette is not None:
            self.fb.blit(src_fb, x, y, key, palette)
        else:
            self.fb.blit(src_fb, x, y, key)

    def scroll(self, xstep, ystep):
        self.fb.scroll(xstep, ystep)

    def blit_buffer(self, buf, x, y, w, h):
        import framebuf as _fb
        src = _fb.FrameBuffer(bytearray(buf), w, h, _fb.RGB565)
        self.fb.blit(src, x, y)
