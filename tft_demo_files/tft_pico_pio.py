# tft_pico_pio.py
#
# Importable PIO+DMA display driver for ST7735S 80×160 on RP2040 Zero.
#
# Usage:
#   from tft_pico_pio import TFTPicoDisplay, PALETTE_PLASMA, PALETTE_FIRE
#
#   disp = TFTPicoDisplay()              # default Waveshare RP2040 Zero pins
#   disp.enable_plasma()                 # built-in animated plasma background
#   disp.set_scroll_text("HELLO WORLD")  # vertical ticker, auto-cycles WAVE/FLIP/GLOW
#   disp.run()                           # blocks forever
#
#   # Custom scene — plasma + your own overlay:
#   disp.enable_plasma(palette=PALETTE_FIRE, speed=3)
#   def my_overlay(fb, frame, t_ms): ...
#   disp.set_draw_callback(my_overlay)
#   disp.run()
#
# Wiring (Waveshare RP2040 Zero defaults):
#   GP2→SCK  GP3→MOSI  GP5→CS  GP6→DC  GP7→RST  GP8→BL

import rp2, struct, time, math, micropython, framebuf
from machine import Pin

# ── PIO SPI program — must live at module level for @rp2.asm_pio ──────────────
@rp2.asm_pio(out_shiftdir=rp2.PIO.SHIFT_LEFT, autopull=True, pull_thresh=8,
             sideset_init=rp2.PIO.OUT_LOW, out_init=rp2.PIO.OUT_LOW)
def _pio_spi_tx():
    out(pins, 1) .side(0) [1]
    nop()        .side(1) [1]

# ── Viper kernels — must live at module level ─────────────────────────────────
@micropython.viper
def _plasma_update(buf: ptr8, sin_tab: ptr8, dist_tab: ptr8, t: int):
    W_=int(80); H_=int(160)
    for py in range(H_):
        for px in range(W_):
            i  = py*W_+px
            v  = int(sin_tab[(px*3+t)&0xFF])
            v += int(sin_tab[(py*2+t)&0xFF])
            v += int(sin_tab[((px+py)+(t+t))&0xFF])
            v += int(sin_tab[(int(dist_tab[i])+t)&0xFF])
            buf[i] = v>>2

@micropython.viper
def _buf_to_frame(buf: ptr8, fb: ptr8, pal: ptr8, phase: int):
    N=int(12800)
    for i in range(N):
        p  = (int(buf[i])+phase)&0xFF
        p2 = p+p
        fb[i+i]   = int(pal[p2])
        fb[i+i+1] = int(pal[p2+1])

# ── Font — extracted once at import time ──────────────────────────────────────
_FONT       = {}
_FONT_EMPTY = bytes(8)

def _build_font():
    tmp = bytearray(8*8*2)
    fb  = framebuf.FrameBuffer(tmp, 8, 8, framebuf.RGB565)
    for ch in " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!?.*&+-=~":
        fb.fill(0); fb.text(ch, 0, 0, 0xFFFF)
        raw = bytearray(8)
        for row in range(8):
            for col in range(8):
                idx = (row*8+col)*2
                if tmp[idx] or tmp[idx+1]:
                    raw[row] |= (0x80 >> col)
        _FONT[ch] = bytes(raw)

_build_font()

# ── Built-in palette presets ──────────────────────────────────────────────────
PALETTE_PLASMA = [          # amber → yellow → green → teal → blue (no purple)
    (  0, 200, 110,   0),
    ( 22, 255, 200,   0),
    ( 50, 255, 255,   0),
    ( 80, 120, 255,  10),
    (110,   0, 255,   0),
    (138,   0, 255, 140),
    (162,   0, 200, 255),
    (185,   0,  90, 255),
    (208,  10,  20, 220),
    (228,  80, 140, 255),
    (244, 255, 230, 180),
    (255, 200, 110,   0),
]

PALETTE_FIRE = [            # black → red → orange → yellow → white
    (  0,   0,   0,   0),
    ( 40, 120,   0,   0),
    ( 80, 220,  40,   0),
    (130, 255, 160,   0),
    (180, 255, 255, 120),
    (220, 255, 255, 220),
    (255, 255, 255, 255),
]

PALETTE_OCEAN = [           # black → deep blue → teal → cyan → white foam
    (  0,   0,   0,  20),
    ( 40,   0,  20, 100),
    ( 90,   0,  80, 200),
    (140,   0, 180, 220),
    (190,  20, 230, 230),
    (230, 180, 255, 255),
    (255, 255, 255, 255),
]

# Default text colour cycling — pink / magenta / purple / violet
TEXT_COLORS_DEFAULT = [
    (0xF8, 0x13), (0xF8, 0x1F), (0xC0, 0x1F), (0x80, 0x1F),
    (0x50, 0x0F), (0x60, 0x1B), (0x90, 0x1F), (0xD0, 0x1F),
]

# ─────────────────────────────────────────────────────────────────────────────

class TFTPicoDisplay:
    """
    ST7735S 80×160 display driver using RP2040 PIO SPI + DMA double-buffering.

    Back buffer is computed while the front buffer is transferred via DMA,
    achieving near-zero stall time between frames.
    """

    W, H = 80, 160

    # Text effect constants
    WAVE = 0   # sine-wave horizontal ripple
    FLIP = 1   # per-character coin-flip tumble
    GLOW = 2   # neon halo

    # ST7735S registers
    _SWRESET=0x01; _SLPOUT=0x11; _NORON=0x13; _INVOFF=0x20; _DISPON=0x29
    _CASET=0x2A;   _RASET=0x2B;  _RAMWR=0x2C; _MADCTL=0x36; _COLMOD=0x3A
    _FRMCTR1=0xB1; _FRMCTR2=0xB2; _FRMCTR3=0xB3; _INVCTR=0xB4
    _PWCTR1=0xC0;  _PWCTR2=0xC1;  _PWCTR3=0xC2; _PWCTR4=0xC3; _PWCTR5=0xC4
    _VMCTR1=0xC5;  _GMCTRP1=0xE0; _GMCTRN1=0xE1

    def __init__(self, sck=2, mosi=3, cs=5, dc=6, rst=7, bl=8,
                 spi_freq=30_000_000, col_off=24, row_off=0,
                 pio_sm=0, dreq=None):
        """
        pio_sm : flat state-machine index
                   RP2040   SM 0-3  = PIO0,  SM 4-7  = PIO1
                   RP2350   SM 0-3  = PIO0,  SM 4-7  = PIO1,  SM 8-11 = PIO2
        dreq   : override the DMA DREQ value.  Required when using SM 8-11
                 (RP2350 PIO2) until the DREQ table entry is verified against
                 the RP2350 datasheet (section 12.6 / Table 572).
                 For SM 0-7 leave as None — the value is derived automatically.
        """
        W, H = self.W, self.H
        self._col_off  = col_off
        self._row_off  = row_off
        self._spi_freq = spi_freq

        # GPIO
        self._cs  = Pin(cs,  Pin.OUT, value=1)
        self._dc  = Pin(dc,  Pin.OUT, value=0)
        self._rst = Pin(rst, Pin.OUT, value=1)
        if bl is not None:
            Pin(bl, Pin.OUT, value=1)

        # PIO state machine
        self._sm = rp2.StateMachine(
            pio_sm, _pio_spi_tx, freq=spi_freq * 4,
            out_base=Pin(mosi), sideset_base=Pin(sck))
        self._sm.active(1)

        # ── DMA TX FIFO address + DREQ ────────────────────────────────────────
        # Derive PIO block number and SM-within-block from the flat SM index.
        # Each PIO block occupies a 64 KB window in the peripheral address space:
        #   PIO0: 0x50200000   PIO1: 0x50300000   PIO2: 0x50400000 (RP2350)
        # TX FIFO for SM n within a block: base + 0x10 + n*4
        # TX DREQ: PIO0=0-3, PIO1=8-11  (PIO2 on RP2350: pass dreq= explicitly)
        _pio_num  = pio_sm >> 2          # 0, 1, or 2
        _sm_idx   = pio_sm & 3           # 0-3 within that PIO block
        _PIO_BASE = (0x50200000, 0x50300000, 0x50400000)
        _fifo     = _PIO_BASE[_pio_num] + 0x10 + _sm_idx * 4
        if dreq is not None:
            _dreq = dreq                 # caller override (required for PIO2)
        elif _pio_num < 2:
            _dreq = _pio_num * 8 + _sm_idx   # confirmed for PIO0 + PIO1
        else:
            raise ValueError(
                "RP2350 PIO2 DREQ unverified — pass dreq= explicitly. "
                "Check RP2350 datasheet table 572 for SM {}.".format(pio_sm))
        try:
            self._dma      = rp2.DMA()
            self._dma_ctrl = self._dma.pack_ctrl(
                size=0, inc_read=True, inc_write=False,
                treq_sel=_dreq, bswap=False)
            self._dma_fifo = _fifo
            self._dma_ok   = True
        except (AttributeError, NameError):
            self._dma_ok   = False

        # Double-buffered frame buffers + plasma intermediate buffer
        FB_SZ       = W * H * 2
        self._fb_a  = bytearray(FB_SZ)
        self._fb_b  = bytearray(FB_SZ)
        self._buf   = bytearray(W * H)
        self._disp  = self._fb_a    # currently being sent
        self._comp  = self._fb_b    # currently being computed

        # Lookup tables
        self._sin = bytearray(256)
        for i in range(256):
            self._sin[i] = int(math.sin(i * math.pi * 2 / 256) * 127 + 128)

        self._dist = bytearray(W * H)
        for py in range(H):
            for px in range(W):
                dx = px - W//2; dy = py - H//2
                self._dist[py*W+px] = int(math.sqrt(dx*dx + dy*dy) * 3) & 0xFF

        self._cos256   = bytearray(256)
        self._wave_off = bytearray(256)
        for i in range(256):
            self._cos256[i]   = int(math.cos(i * math.pi * 2 / 256) * 127 + 127)
            self._wave_off[i] = 8   # populated properly in set_scroll_text()

        # Frame counter and time reference
        self._frame   = 0
        self._t_start = time.ticks_ms()

        # User-supplied draw callback: fn(fb, frame, t_ms)
        self._draw_fn = None

        # Plasma state (inactive until enable_plasma())
        self._plasma_on    = False
        self._pal          = bytearray(512)
        self._plasma_phase = 0
        self._plasma_speed = 2

        # Scroll text state (inactive until set_scroll_text())
        self._text             = None
        self._text_x           = 48
        self._text_speed       = 4
        self._text_wave_a      = 8
        self._text_effect      = self.WAVE
        self._text_auto_cycle  = True
        self._text_effect_dur  = 14_000
        self._text_colors      = TEXT_COLORS_DEFAULT
        self._scroll_y         = 0
        self._scroll_len       = 1
        self._text_effect_start = time.ticks_ms()

        self._init_display()
        self._fill_black()
        print("TFTPicoDisplay ready | DMA:", "on" if self._dma_ok else "off")

    # ── Hardware layer ────────────────────────────────────────────────────────

    def _pio_write_byte(self, b):
        self._sm.put(b << 24)

    def _pio_drain(self):
        while self._sm.tx_fifo(): pass
        time.sleep_us(1)

    def _cmd(self, cmd, data=None):
        self._dc.value(0); self._cs.value(0)
        self._pio_write_byte(cmd); self._pio_drain(); self._cs.value(1)
        if data:
            self._dc.value(1); self._cs.value(0)
            for b in data: self._pio_write_byte(b)
            self._pio_drain(); self._cs.value(1)

    def _open_pixel_stream(self):
        co = self._col_off; ro = self._row_off
        self._cmd(self._CASET, struct.pack('>HH', co,    self.W - 1 + co))
        self._cmd(self._RASET, struct.pack('>HH', ro,    self.H - 1 + ro))
        self._dc.value(0); self._cs.value(0)
        self._pio_write_byte(self._RAMWR); self._pio_drain()
        self._dc.value(1)

    def _close_pixel_stream(self):
        self._cs.value(1)

    def _dma_start(self, buf):
        if self._dma_ok:
            self._dma.config(read=buf, write=self._dma_fifo,
                             count=len(buf), ctrl=self._dma_ctrl, trigger=True)
        else:
            for b in buf: self._pio_write_byte(b)
            self._pio_drain()

    def _dma_wait(self):
        if self._dma_ok:
            while self._dma.active(): pass

    def _init_display(self):
        self._rst.value(1); time.sleep_ms(10)
        self._rst.value(0); time.sleep_ms(10)
        self._rst.value(1); time.sleep_ms(120)
        self._cmd(self._SWRESET); time.sleep_ms(150)
        self._cmd(self._SLPOUT);  time.sleep_ms(500)
        self._cmd(self._FRMCTR1, [0x01, 0x2C, 0x2D])
        self._cmd(self._FRMCTR2, [0x01, 0x2C, 0x2D])
        self._cmd(self._FRMCTR3, [0x01, 0x2C, 0x2D, 0x01, 0x2C, 0x2D])
        self._cmd(self._INVCTR,  [0x07])
        self._cmd(self._PWCTR1,  [0xA2, 0x02, 0x84])
        self._cmd(self._PWCTR2,  [0xC5])
        self._cmd(self._PWCTR3,  [0x0A, 0x00])
        self._cmd(self._PWCTR4,  [0x8A, 0x2A])
        self._cmd(self._PWCTR5,  [0x8A, 0xEE])
        self._cmd(self._VMCTR1,  [0x0E])
        self._cmd(self._INVOFF)
        self._cmd(self._MADCTL,  [0x08])
        self._cmd(self._COLMOD,  [0x05])
        self._cmd(self._GMCTRP1, [0x02, 0x1C, 0x07, 0x12, 0x37, 0x32, 0x29, 0x2D,
                                   0x29, 0x25, 0x2B, 0x39, 0x00, 0x01, 0x03, 0x10])
        self._cmd(self._GMCTRN1, [0x03, 0x1D, 0x07, 0x06, 0x2E, 0x2C, 0x29, 0x2D,
                                   0x2E, 0x2E, 0x37, 0x3F, 0x00, 0x00, 0x02, 0x10])
        self._cmd(self._NORON);  time.sleep_ms(10)
        self._cmd(self._DISPON); time.sleep_ms(100)

    def _fill_black(self):
        self._open_pixel_stream()
        chunk = b'\x00\x00' * 128
        for _ in range(self.W * self.H // 128):
            for b in chunk: self._pio_write_byte(b)
        self._pio_drain(); self._close_pixel_stream()

    # ── Public API ────────────────────────────────────────────────────────────

    def enable_plasma(self, palette=None, speed=2):
        """
        Enable the built-in animated plasma background.

        palette : list of (pos, r, g, b) colour-stop tuples (pos 0-255),
                  or None to use PALETTE_PLASMA.  Several presets are exported:
                  PALETTE_PLASMA, PALETTE_FIRE, PALETTE_OCEAN.
        speed   : palette phase increment per frame (higher = faster colour cycle).
        """
        self._plasma_on    = True
        self._plasma_speed = speed
        self._plasma_phase = 0
        stops  = palette if palette is not None else PALETTE_PLASMA
        self._pal = self._make_palette(stops)
        # Prime the display buffer so tick() has something to send on frame 0
        _plasma_update(self._buf, self._sin, self._dist, 0)
        _buf_to_frame(self._buf, self._disp, self._pal, 0)

    def disable_plasma(self):
        """Turn off plasma; back buffer is then filled only by draw callback."""
        self._plasma_on = False

    def set_draw_callback(self, fn):
        """
        Register a per-frame draw function: fn(fb, frame, t_ms) → None.

        fn receives the back buffer (bytearray, big-endian RGB565 80×160×2),
        the frame counter, and milliseconds elapsed since init.  It should
        write pixel data directly into fb.

        If plasma is also enabled, plasma fills fb first; the callback then
        overlays on top.  If plasma is disabled, the callback must fill the
        entire buffer (old content is otherwise retained from two frames ago).
        """
        self._draw_fn = fn

    def set_scroll_text(self, text, x=48, speed=4, wave_amp=8,
                        effect=None, effect_dur=14_000, colors=None):
        """
        Enable the vertical scrolling text ticker.

        Text is rendered 90° CW (tilt display right to read).  Each glyph is
        16×16 px; the band is 16 px wide centred at x.

        text       : message string — uppercased automatically; unmapped chars → blank.
        x          : horizontal centre of the glyph band (pixels, 0-79).
        speed      : pixels scrolled per frame.  2=slow, 4=default, 8=fast.
        wave_amp   : WAVE effect amplitude in pixels.
        effect     : TFTPicoDisplay.WAVE / FLIP / GLOW, or None to auto-cycle.
        effect_dur : milliseconds per effect when auto-cycling.
        colors     : list of (hi_byte, lo_byte) RGB565 pairs, or None for default
                     pink/magenta/purple cycling.
        """
        self._text             = text.upper()
        self._text_x           = x
        self._text_speed       = speed
        self._text_wave_a      = wave_amp
        self._text_effect      = effect if effect is not None else self.WAVE
        self._text_auto_cycle  = (effect is None)
        self._text_effect_dur  = effect_dur
        self._text_colors      = colors if colors is not None else TEXT_COLORS_DEFAULT
        self._scroll_y         = 0
        self._scroll_len       = len(text) * 16
        self._text_effect_start = time.ticks_ms()
        # Rebuild wave offset table for the given amplitude
        for i in range(256):
            self._wave_off[i] = int(
                math.sin(i * math.pi * 2 / 256) * wave_amp + wave_amp + 0.5)

    def clear_scroll_text(self):
        """Remove the scrolling text overlay."""
        self._text = None

    # ── Drawing primitives (operate on the back buffer) ───────────────────────
    # Call these from inside a draw_callback, or call tick() after to push.

    @staticmethod
    def rgb(r, g, b):
        """Pack r,g,b (0-255 each) into a big-endian RGB565 (hi, lo) tuple."""
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        return v >> 8, v & 0xFF

    def fill(self, ch, cl):
        """Solid-colour fill of the entire back buffer."""
        row = bytearray([ch, cl]) * self.W
        fb  = self._comp
        W2  = self.W * 2
        for y in range(self.H):
            fb[y * W2 : (y + 1) * W2] = row

    def pixel(self, x, y, ch, cl):
        """Write one pixel to the back buffer."""
        if 0 <= x < self.W and 0 <= y < self.H:
            off = (y * self.W + x) * 2
            self._comp[off] = ch;  self._comp[off + 1] = cl

    def rect(self, x, y, w, h, ch, cl):
        """Filled rectangle into the back buffer (clipped)."""
        fb = self._comp;  W_ = self.W;  H_ = self.H
        x0 = max(0, x);  x1 = min(x + w, W_)
        if x0 >= x1:  return
        row = bytearray([ch, cl]) * (x1 - x0)
        w2  = (x1 - x0) * 2
        for ry in range(h):
            py = y + ry
            if 0 <= py < H_:
                off = (py * W_ + x0) * 2
                fb[off : off + w2] = row

    def hline(self, x, y, w, ch, cl):
        """Horizontal line into the back buffer."""
        self.rect(x, y, w, 1, ch, cl)

    def vline(self, x, y, h, ch, cl):
        """Vertical line into the back buffer."""
        fb = self._comp;  W_ = self.W;  H_ = self.H
        if not (0 <= x < W_):  return
        for ry in range(h):
            py = y + ry
            if 0 <= py < H_:
                off = (py * W_ + x) * 2
                fb[off] = ch;  fb[off + 1] = cl

    def blit(self, buf, x, y, w, h):
        """Copy a w×h big-endian RGB565 bytearray into the back buffer (clipped)."""
        fb = self._comp;  W_ = self.W;  H_ = self.H
        src_w2 = w * 2
        for row in range(h):
            py = y + row
            if not (0 <= py < H_):  continue
            x0 = max(0, x);  x1 = min(x + w, W_)
            if x0 >= x1:  continue
            src_off = row * src_w2 + max(0, -x) * 2
            dst_off = (py * W_ + x0) * 2
            n       = (x1 - x0) * 2
            fb[dst_off : dst_off + n] = buf[src_off : src_off + n]

    def tick(self):
        """
        Render one frame.

        Starts a DMA transfer of the previous frame to the display, computes
        the next frame in the back buffer (plasma + callback + text), waits for
        DMA to finish, then swaps the buffers.

        Returns the completed frame number (0-based).
        """
        now = time.ticks_ms()
        t   = time.ticks_diff(now, self._t_start) >> 4   # cheap time counter (÷16)

        # Kick off DMA for the frame we just finished
        self._open_pixel_stream()
        self._dma_start(self._disp)

        fb = self._comp

        # 1 — Plasma background (Viper kernel, fast)
        if self._plasma_on:
            _plasma_update(self._buf, self._sin, self._dist, t & 0xFF)
            self._plasma_phase = (self._plasma_phase + self._plasma_speed) & 0xFF
            _buf_to_frame(self._buf, fb, self._pal, self._plasma_phase)

        # 2 — Custom draw callback
        if self._draw_fn is not None:
            self._draw_fn(fb, self._frame, now)

        # 3 — Scroll text overlay
        if self._text:
            if self._text_auto_cycle:
                if time.ticks_diff(now, self._text_effect_start) >= self._text_effect_dur:
                    self._text_effect = (self._text_effect + 1) % 3
                    self._text_effect_start = now
                    print("text effect →", ("WAVE","FLIP","GLOW")[self._text_effect])
            self._draw_scroll_text(fb)
            self._scroll_y = (self._scroll_y + self._text_speed) % self._scroll_len

        # Wait for DMA, close stream, swap buffers
        self._dma_wait()
        self._close_pixel_stream()
        self._disp, self._comp = self._comp, self._disp
        self._frame += 1
        return self._frame - 1

    def run(self, fps_every=120):
        """
        Block forever calling tick().  Prints FPS to the REPL every
        `fps_every` frames; pass 0 to suppress.
        """
        _t0 = time.ticks_ms()
        while True:
            f = self.tick()
            if fps_every and f > 0 and f % fps_every == 0:
                el = time.ticks_diff(time.ticks_ms(), _t0)
                if el > 0:
                    eff = ("WAVE","FLIP","GLOW")[self._text_effect] if self._text else "-"
                    print(str(fps_every * 1000 // el) + " fps  text=" + eff)
                _t0 = time.ticks_ms()

    # ── Internal helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _make_palette(stops):
        """Interpolate a list of (pos,r,g,b) stops into a 256-entry RGB565 palette."""
        pal = bytearray(512)
        for i in range(256):
            s0, s1 = stops[0], stops[-1]
            for j in range(len(stops) - 1):
                if stops[j][0] <= i <= stops[j+1][0]:
                    s0, s1 = stops[j], stops[j+1]; break
            t = (i - s0[0]) / (s1[0] - s0[0]) if s1[0] != s0[0] else 1.0
            r = int(s0[1] + (s1[1] - s0[1]) * t)
            g = int(s0[2] + (s1[2] - s0[2]) * t)
            b = int(s0[3] + (s1[3] - s0[3]) * t)
            v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            pal[i*2] = v >> 8; pal[i*2+1] = v & 0xFF
        return pal

    def _draw_scroll_text(self, fb):
        # Cache instance attrs as locals — measurable speedup in the inner loop
        text     = self._text
        tlen     = len(text)
        stride   = self._scroll_len
        x_base   = self._text_x - 8
        frame    = self._frame
        effect   = self._text_effect
        y_off    = self._scroll_y
        W_       = self.W
        H_       = self.H
        wave_a   = self._text_wave_a
        wave_off = self._wave_off
        cos256   = self._cos256
        font     = _FONT
        fe       = _FONT_EMPTY

        col_hi, col_lo = self._text_colors[(frame // 10) % len(self._text_colors)]

        if effect == self.GLOW:
            gh = (col_hi >> 1) & 0x7B
            gl = (col_lo >> 1) & 0x7F

        if effect == self.FLIP:
            char_flip = []; char_rows = []
            for ci in range(tlen):
                phase_i = (frame * 4 + ci * 32) & 0xFF
                c_raw   = int(cos256[phase_i]) - 127
                char_flip.append(c_raw < 0)
                char_rows.append(max(0, (abs(c_raw) * 4) // 127))

        for sy in range(H_):
            text_py  = (sy + y_off) % stride
            char_idx = text_py >> 4
            col_in   = (text_py & 0xF) >> 1      # glyph column slice 0-7
            glyph    = font.get(text[char_idx], fe)

            mask = 0
            for row in range(8):
                if glyph[row] & (0x80 >> col_in):
                    mask |= (1 << row)
            if not mask:
                continue

            row_base = sy * W_

            if effect == self.WAVE:
                dx = int(wave_off[(sy + frame) & 0xFF]) - wave_a
                for bit in range(8):
                    if mask & (1 << bit):
                        bsx = x_base + (7-bit)*2 + dx
                        for sub in (0, 1):
                            sx = bsx + sub
                            if 0 <= sx < W_:
                                off = (row_base + sx) * 2
                                fb[off] = col_hi; fb[off+1] = col_lo

            elif effect == self.FLIP:
                flipped   = char_flip[char_idx]
                half_rows = char_rows[char_idx]
                for bit in range(8):
                    if abs(bit - 3) > half_rows:
                        continue
                    src = (7 - bit) if flipped else bit
                    if mask & (1 << src):
                        bsx = x_base + (7-bit)*2
                        for sub in (0, 1):
                            sx = bsx + sub
                            if 0 <= sx < W_:
                                off = (row_base + sx) * 2
                                fb[off] = col_hi; fb[off+1] = col_lo

            else:  # GLOW
                for bit in range(8):
                    if mask & (1 << bit):
                        bsx = x_base + (7-bit)*2
                        for hsx in (bsx - 1, bsx + 2):
                            if 0 <= hsx < W_:
                                off = (row_base + hsx) * 2
                                fb[off] = gh; fb[off+1] = gl
                for bit in range(8):
                    if mask & (1 << bit):
                        bsx = x_base + (7-bit)*2
                        for sub in (0, 1):
                            sx = bsx + sub
                            if 0 <= sx < W_:
                                off = (row_base + sx) * 2
                                fb[off] = col_hi; fb[off+1] = col_lo
