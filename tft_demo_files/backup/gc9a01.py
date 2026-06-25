"""
MicroPython driver for the GC9A01 240×240 round TFT LCD.

Two classes:
  GC9A01    — direct-write to display (immediate, pixel-by-pixel via SPI)
  GC9A01FB  — framebuffer-backed; all drawing goes to RAM, call show() to flush

Platform helpers (optional):
  detect_platform()  →  'RP2040' | 'RP2350' | 'ESP32' | 'ESP8266' | sys.platform
  set_max_cpu()      →  overclock RP2040 → 250 MHz, RP2350 → 300 MHz; no-op elsewhere

Color helpers:
  color(r, g, b)     →  big-endian RGB565  (use with GC9A01 direct-write methods)
  color_fb(r, g, b)  →  little-endian RGB565 (use with GC9A01FB / framebuf methods)
  Pre-built constants: BLACK, WHITE, RED, GREEN, BLUE, CYAN, MAGENTA, YELLOW
  FB variants:        BLACK_FB, WHITE_FB, …

Wiring (SPI):
  VCC → 3.3 V    GND → GND
  SCL → SPI CLK  (Pico GP2  / ESP32 GPIO18)
  SDA → SPI MOSI (Pico GP3  / ESP32 GPIO23)
  RES → any GPIO (hardware reset, active-low)
  DC  → any GPIO (data / command select)
  CS  → any GPIO (chip select, active-low)
  BL  → any GPIO or 3.3 V (backlight; drive with PWM for brightness)

Quick start (direct-write):
  from machine import SPI, Pin
  import gc9a01
  spi = SPI(0, baudrate=40_000_000, sck=Pin(2), mosi=Pin(3))
  d = gc9a01.GC9A01(spi, dc=Pin(4), cs=Pin(5), reset=Pin(6))
  d.fill(gc9a01.BLUE)

Quick start (framebuffer):
  import gc9a01
  gc9a01.set_max_cpu()          # optional overclock on RP boards
  d = gc9a01.GC9A01FB(spi, dc=Pin(4), cs=Pin(5), reset=Pin(6))
  d.fill(gc9a01.BLUE_FB)        # draw into RAM
  d.fb.text("hello", 80, 110, gc9a01.WHITE_FB)
  d.show()                      # flush to display
"""

import time
import struct
from micropython import const

# ── Standard commands ─────────────────────────────────────────────────────────
_SWRESET = const(0x01)
_SLPOUT  = const(0x11)
_INVOFF  = const(0x20)
_INVON   = const(0x21)
_DISPOFF = const(0x28)
_DISPON  = const(0x29)
_CASET   = const(0x2A)
_RASET   = const(0x2B)
_RAMWR   = const(0x2C)
_MADCTL  = const(0x36)
_COLMOD  = const(0x3A)
_TEON    = const(0x35)

# MADCTL rotation bits
_MADCTL_MY  = const(0x80)
_MADCTL_MX  = const(0x40)
_MADCTL_MV  = const(0x20)
_MADCTL_BGR = const(0x08)

WIDTH  = const(240)
HEIGHT = const(240)

_ROTATIONS = (
    _MADCTL_BGR,                                          # 0: 0°   normal
    _MADCTL_MX | _MADCTL_BGR,                            # 1: 0°   mirror-X (old default — use if image looks flipped)
    _MADCTL_MV | _MADCTL_BGR,                            # 2: 90°  CW
    _MADCTL_MY | _MADCTL_BGR,                            # 3: 180°
    _MADCTL_MX | _MADCTL_MY | _MADCTL_MV | _MADCTL_BGR, # 4: 270° CW
)

# ── Manufacturer init sequence ────────────────────────────────────────────────
# ~70 % of these registers are undocumented by Galaxycore; values are
# empirically validated across multiple board designs.
_INIT_CMDS = (
    (0xEF, None),
    (0xEB, b'\x14'),
    (0xFE, None),
    (0xEF, None),
    (0xEB, b'\x14'),
    (0x84, b'\x40'),
    (0x85, b'\xFF'),
    (0x86, b'\xFF'),
    (0x87, b'\xFF'),
    (0x88, b'\x0A'),
    (0x89, b'\x21'),
    (0x8A, b'\x00'),
    (0x8B, b'\x80'),
    (0x8C, b'\x01'),
    (0x8D, b'\x01'),
    (0x8E, b'\xFF'),
    (0x8F, b'\xFF'),
    (0xB6, b'\x00\x20'),
    (_MADCTL, b'\x08'),
    (_COLMOD, b'\x05'),           # 16 bpp / RGB565
    (0x90, b'\x08\x08\x08\x08'),
    (0xBD, b'\x06'),
    (0xBC, b'\x00'),
    (0xFF, b'\x60\x01\x04'),
    (0xC3, b'\x13'),
    (0xC4, b'\x13'),
    (0xC9, b'\x22'),
    (0xBE, b'\x11'),
    (0xE1, b'\x10\x0E'),
    (0xDF, b'\x21\x0C\x02'),
    (0xF0, b'\x45\x09\x08\x08\x26\x2A'),
    (0xF1, b'\x43\x70\x72\x36\x37\x6F'),
    (0xF2, b'\x45\x09\x08\x08\x26\x2A'),
    (0xF3, b'\x43\x70\x72\x36\x37\x6F'),
    (0xED, b'\x1B\x0B'),
    (0xAE, b'\x77'),
    (0xCD, b'\x63'),
    (0x70, b'\x07\x07\x04\x0E\x0F\x09\x07\x08\x03'),
    (0xE8, b'\x34'),
    (0x62, b'\x18\x0D\x71\xED\x70\x70\x18\x0F\x71\xEF\x70\x70'),
    (0x63, b'\x18\x11\x71\xF1\x70\x70\x18\x13\x71\xF3\x70\x70'),
    (0x64, b'\x28\x29\xF1\x01\xF1\x00\x07'),
    (0x66, b'\x3C\x00\xCD\x67\x45\x45\x10\x00\x00\x00'),
    (0x67, b'\x00\x3C\x00\x00\x00\x01\x54\x10\x32\x98'),
    (0x74, b'\x10\x85\x80\x00\x00\x4E\x00'),
    (0x98, b'\x3E\x07'),
    (_TEON,   None),
    (_INVON,  None),
    (_SLPOUT, None),
    (_DISPON, None),
)


# ── Platform detection & overclock ────────────────────────────────────────────

_MAX_FREQ = {
    'RP2040': 250_000_000,   # community-validated stable ceiling
    'RP2350': 300_000_000,   # Pico 2 community-validated stable ceiling
}


def detect_platform():
    """
    Detect the MicroPython host platform.

    Returns one of: 'RP2040', 'RP2350', 'ESP32', 'ESP8266', or sys.platform
    for anything else.

    Detection strategy for RP boards:
      1. sys.implementation._machine — most reliable (set by board firmware).
      2. Fallback: chip ROM JEDEC ID via machine.mem32 (avoids the false-
         positive if the user has already changed machine.freq() before calling
         this function).
    """
    import sys
    plat = sys.platform

    if plat == 'rp2':
        # Primary: firmware-supplied machine string
        try:
            m = sys.implementation._machine
            if 'RP2350' in m:
                return 'RP2350'
            if 'RP2040' in m:
                return 'RP2040'
        except AttributeError:
            pass
        # Fallback: read the chip ID from ROM (works regardless of freq setting)
        try:
            import machine
            # RP2350 ROM chip ID at 0x00000014 differs from RP2040's 0x00000010
            chip_id = machine.mem32[0x00000014]
            return 'RP2350' if chip_id == 0x02 else 'RP2040'
        except Exception:
            return 'RP2040'   # safe default for unknown rp2 board

    return {'esp32': 'ESP32', 'esp8266': 'ESP8266'}.get(plat, plat)


def set_max_cpu():
    """
    Overclock to the highest community-verified stable frequency.

      RP2040 → 250 MHz  (nominal 125 MHz)
      RP2350 → 300 MHz  (nominal 150 MHz)
      ESP32  → no-op    (240 MHz is already the default maximum)
      other  → no-op

    Returns the resulting CPU frequency in Hz.
    """
    import machine
    plat = detect_platform()
    freq = _MAX_FREQ.get(plat)
    if freq:
        machine.freq(freq)
    return machine.freq()


# ── Color helpers ─────────────────────────────────────────────────────────────

def color(r, g, b):
    """
    Pack 8-bit R, G, B into big-endian RGB565.
    Use with GC9A01 direct-write methods (pixel, fill, fill_rect, …).
    """
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def color_fb(r, g, b):
    """
    Pack 8-bit R, G, B into little-endian RGB565 for framebuf.FrameBuffer.

    MicroPython's framebuf.RGB565 stores each pixel low-byte-first.
    Pre-swapping here means the complete buffer can be sent to the GC9A01
    (which expects big-endian) in a single DMA-friendly write with no extra
    byte-swap pass at show() time.
    """
    c = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return ((c & 0xFF) << 8) | (c >> 8)


# Big-endian colour constants (GC9A01 direct-write)
BLACK   = color(0,   0,   0)
WHITE   = color(255, 255, 255)
RED     = color(255, 0,   0)
GREEN   = color(0,   255, 0)
BLUE    = color(0,   0,   255)
CYAN    = color(0,   255, 255)
MAGENTA = color(255, 0,   255)
YELLOW  = color(255, 255, 0)

# Little-endian colour constants (GC9A01FB / framebuf)
BLACK_FB   = color_fb(0,   0,   0)
WHITE_FB   = color_fb(255, 255, 255)
RED_FB     = color_fb(255, 0,   0)
GREEN_FB   = color_fb(0,   255, 0)
BLUE_FB    = color_fb(0,   0,   255)
CYAN_FB    = color_fb(0,   255, 255)
MAGENTA_FB = color_fb(255, 0,   255)
YELLOW_FB  = color_fb(255, 255, 0)


# ── Base driver (direct SPI writes) ──────────────────────────────────────────

class GC9A01:
    """
    Direct-write SPI driver for the GC9A01 240×240 round LCD.

    Every drawing call goes straight to the display over SPI.  Fast for
    sparse updates; use GC9A01FB when you need tear-free full-frame redraws.

    Parameters
    ----------
    spi       : machine.SPI — already constructed and configured
    dc        : machine.Pin — data/command select
    cs        : machine.Pin — chip select (active-low); None → hardware CS
    reset     : machine.Pin — hardware reset (active-low); None → skip
    backlight : machine.Pin — backlight enable; None → unmanaged
    rotation  : int 0–3    — 0°/90°/180°/270°
    """

    def __init__(self, spi, dc, cs=None, reset=None, backlight=None, rotation=0):
        self._spi   = spi
        self._dc    = dc
        self._cs    = cs
        self._reset = reset
        self._bl    = backlight
        self.width  = WIDTH
        self.height = HEIGHT

        self._dc.init(self._dc.OUT, value=1)
        if self._cs:
            self._cs.init(self._cs.OUT, value=1)
        if self._reset:
            self._reset.init(self._reset.OUT, value=1)
        if self._bl:
            self._bl.init(self._bl.OUT, value=0)

        self._hard_reset()
        self._init()
        self.rotation(rotation)

        if self._bl:
            self._bl.value(1)

    # ── Low-level SPI ─────────────────────────────────────────────────────────

    def _hard_reset(self):
        if not self._reset:
            return
        self._reset.value(1); time.sleep_ms(10)
        self._reset.value(0); time.sleep_ms(20)
        self._reset.value(1); time.sleep_ms(150)

    def _cs_low(self):
        if self._cs:
            self._cs.value(0)

    def _cs_high(self):
        if self._cs:
            self._cs.value(1)

    def _write_cmd(self, cmd):
        self._cs_low()
        self._dc.value(0)
        self._spi.write(bytes([cmd]))
        self._dc.value(1)
        self._cs_high()

    def _write_data(self, data):
        self._cs_low()
        self._dc.value(1)
        self._spi.write(data)
        self._cs_high()

    def _cmd(self, cmd, data=None):
        self._write_cmd(cmd)
        if data:
            self._write_data(data)

    # ── Init ──────────────────────────────────────────────────────────────────

    def _init(self):
        for cmd, data in _INIT_CMDS:
            self._write_cmd(cmd)
            if data:
                self._write_data(data)
            if cmd == _SLPOUT:
                time.sleep_ms(120)
            elif cmd == _DISPON:
                time.sleep_ms(20)

    # ── Configuration ─────────────────────────────────────────────────────────

    def rotation(self, r):
        """Set rotation: 0=normal, 1=mirror-X, 2=90°CW, 3=180°, 4=270°CW."""
        self._cmd(_MADCTL, bytes([_ROTATIONS[r % len(_ROTATIONS)]]))

    def on(self):
        self._write_cmd(_DISPON)

    def off(self):
        self._write_cmd(_DISPOFF)

    def invert(self, enable):
        self._write_cmd(_INVON if enable else _INVOFF)

    def sleep(self, enable):
        self._write_cmd(0x10 if enable else _SLPOUT)
        time.sleep_ms(120)

    # ── Window addressing ─────────────────────────────────────────────────────

    def _set_window(self, x0, y0, x1, y1):
        self._cmd(_CASET, struct.pack('>HH', x0, x1))
        self._cmd(_RASET, struct.pack('>HH', y0, y1))
        self._write_cmd(_RAMWR)

    # ── Drawing primitives ────────────────────────────────────────────────────

    def pixel(self, x, y, c):
        self._set_window(x, y, x, y)
        self._write_data(struct.pack('>H', c))

    def fill_rect(self, x, y, w, h, c):
        if w <= 0 or h <= 0:
            return
        self._set_window(x, y, x + w - 1, y + h - 1)
        chunk = bytes(struct.pack('>H', c)) * min(w, 64)
        self._cs_low()
        self._dc.value(1)
        total, sent = w * h, 0
        while sent < total:
            batch = min(len(chunk) // 2, total - sent)
            self._spi.write(chunk[:batch * 2])
            sent += batch
        self._cs_high()

    def fill(self, c):
        self.fill_rect(0, 0, self.width, self.height, c)

    def hline(self, x, y, w, c):
        self.fill_rect(x, y, w, 1, c)

    def vline(self, x, y, h, c):
        self.fill_rect(x, y, 1, h, c)

    def rect(self, x, y, w, h, c):
        self.hline(x,         y,         w, c)
        self.hline(x,         y + h - 1, w, c)
        self.vline(x,         y,         h, c)
        self.vline(x + w - 1, y,         h, c)

    def line(self, x0, y0, x1, y1, c):
        """Bresenham line."""
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        while True:
            self.pixel(x0, y0, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 > -dy: err -= dy; x0 += sx
            if e2 <  dx: err += dx; y0 += sy

    def circle(self, cx, cy, r, c):
        """Hollow circle (midpoint algorithm)."""
        x, y, d = r, 0, 1 - r
        while x >= y:
            for px, py in ((x,y),(-x,y),(x,-y),(-x,-y),(y,x),(-y,x),(y,-x),(-y,-x)):
                self.pixel(cx + px, cy + py, c)
            y += 1
            if d <= 0:
                d += 2 * y + 1
            else:
                x -= 1
                d += 2 * (y - x) + 1

    def fill_circle(self, cx, cy, r, c):
        """Filled circle."""
        x, y, d = r, 0, 1 - r
        while x >= y:
            self.hline(cx - x, cy + y, 2*x + 1, c)
            self.hline(cx - x, cy - y, 2*x + 1, c)
            self.hline(cx - y, cy + x, 2*y + 1, c)
            self.hline(cx - y, cy - x, 2*y + 1, c)
            y += 1
            if d <= 0:
                d += 2 * y + 1
            else:
                x -= 1
                d += 2 * (y - x) + 1

    # ── Raw buffer blit ───────────────────────────────────────────────────────

    def blit_buffer(self, buf, x, y, w, h):
        """
        Blit a raw big-endian RGB565 bytearray (w*h*2 bytes) to (x, y).
        Compatible with any bytearray you fill manually.
        """
        self._set_window(x, y, x + w - 1, y + h - 1)
        self._write_data(buf)

    # ── Bitmap-font text ──────────────────────────────────────────────────────

    def text(self, font, s, x, y, fg=None, bg=None):
        """
        Render a string using a bitmap font dict:
          { 'width': int, 'height': int,
            'glyphs': { char: bytes (ceil(w/8) * h) } }

        fg / bg default to WHITE / BLACK if not supplied.
        Uses big-endian color values (color() helper).
        """
        if fg is None: fg = WHITE
        if bg is None: bg = BLACK
        gw = font['width']
        gh = font['height']
        bpr = (gw + 7) // 8
        fg_hi, fg_lo = fg >> 8, fg & 0xFF
        bg_hi, bg_lo = bg >> 8, bg & 0xFF
        for ch in s:
            glyph = font['glyphs'].get(ch)
            if glyph is None:
                x += gw
                continue
            buf = bytearray(gw * gh * 2)
            idx = 0
            for row in range(gh):
                for col in range(gw):
                    bit = (glyph[row * bpr + col // 8] >> (7 - col % 8)) & 1
                    buf[idx]   = fg_hi if bit else bg_hi
                    buf[idx+1] = fg_lo if bit else bg_lo
                    idx += 2
            self.blit_buffer(buf, x, y, gw, gh)
            x += gw


# ── Framebuffer-backed driver ─────────────────────────────────────────────────

class GC9A01FB(GC9A01):
    """
    Framebuffer-backed driver for GC9A01.

    All drawing methods write into a 240×240 RGB565 bytearray in RAM.
    Call show() to push the complete frame to the display in one SPI burst —
    tear-free and efficient regardless of how many primitives were drawn.

    The internal framebuf.FrameBuffer is exposed as self.fb, giving access to
    MicroPython's built-in 8×8 font text, sprite blit, and scroll.

    Color encoding
    ──────────────
    MicroPython's framebuf.RGB565 stores pixels little-endian (low byte first).
    Use color_fb() / the *_FB colour constants so the buffer is ready to send
    without an extra byte-swap pass at show() time.

    Memory
    ──────
    Buffer is 240 × 240 × 2 = 112 KB.  Fits comfortably on RP2040 (264 KB),
    RP2350 (520 KB), and ESP32 (≥ 320 KB SRAM).

    Usage
    ─────
      d = GC9A01FB(spi, dc=Pin(4), cs=Pin(5), reset=Pin(6))
      d.fill(BLUE_FB)
      d.fb.text("hello", 80, 112, WHITE_FB)
      d.circle(120, 120, 100, RED_FB)
      d.show()
    """

    def __init__(self, spi, dc, cs=None, reset=None, backlight=None, rotation=0):
        import framebuf
        self._buf = bytearray(WIDTH * HEIGHT * 2)
        self.fb   = framebuf.FrameBuffer(self._buf, WIDTH, HEIGHT, framebuf.RGB565)
        super().__init__(spi, dc, cs, reset, backlight, rotation)

    # ── Flush ─────────────────────────────────────────────────────────────────

    def show(self):
        """Push the complete framebuffer to the display (one SPI transaction)."""
        self._set_window(0, 0, self.width - 1, self.height - 1)
        self._write_data(self._buf)

    # ── Drawing — delegates to framebuf ───────────────────────────────────────
    # circle() and fill_circle() from the parent class automatically use the
    # overridden pixel() / hline() below, so no extra overrides are needed.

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

    def text(self, s, x, y, c=None):
        """
        Render text using MicroPython's built-in 8×8 font.
        c defaults to WHITE_FB.  Use color_fb() for other colours.
        """
        self.fb.text(s, x, y, WHITE_FB if c is None else c)

    def blit(self, src_fb, x, y, key=-1, palette=None):
        """Blit another FrameBuffer onto this one (sprite / tile support)."""
        if palette is not None:
            self.fb.blit(src_fb, x, y, key, palette)
        else:
            self.fb.blit(src_fb, x, y, key)

    def scroll(self, xstep, ystep):
        """Scroll the framebuffer contents."""
        self.fb.scroll(xstep, ystep)

    # ── Raw buffer blit into framebuf ─────────────────────────────────────────

    def blit_buffer(self, buf, x, y, w, h):
        """
        Copy a little-endian RGB565 bytearray into the framebuffer at (x, y).
        Unlike the parent class, this writes to RAM — call show() afterwards.
        """
        import framebuf as _fb
        src = _fb.FrameBuffer(bytearray(buf), w, h, _fb.RGB565)
        self.fb.blit(src, x, y)
