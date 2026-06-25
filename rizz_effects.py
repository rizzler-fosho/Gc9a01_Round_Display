"""
rizz_effects.py — demotivational quote display with C64 demo-scene transitions.

Font cycle (3 fonts, advancing each quote):
  0. NotoSans_32      tft.write()  proportional sans  — Roboto family
  1. NotoSansMono_32  tft.write()  proportional mono  — terminal / coder
  2. vga1_bold_16x32  tft.text()   fixed pixel bold   — authentic C64

Effects (random per quote):
  copper   — C64 raster/copper bars scrolling in sine-wave interference
  starfield — zoom starfield from display centre, stars accelerate outward
  gradient  — full-screen hue gradient wipe then slam text
  flash     — C64 border-colour flash (whole-screen fill cycling)
  plasma    — block-level sin-table Acidwarp plasma background

Font detection:
  Fonts with BITMAPS/OFFSETS/WIDTHS → tft.write() (Noto family)
  Fonts with FONT/FIRST/LAST        → tft.text()  (VGA family)
  Width of Noto text  → tft.write_len(font, s)
  Width of VGA text   → len(s) * font.WIDTH

Usage:
  import tft_config, rizz_effects
  tft = tft_config.config()
  tft.init()
  rz = rizz_effects.RizzEffects(tft)
  while True:
      rz.show_next()
"""

import gc9a01
import json
import math
import random
import utime


# ── Colour helpers ─────────────────────────────────────────────────────────────

def _hue565(h):
    """Full-spectrum hue → RGB565.  h: 0-255, wraps."""
    h = h % 256
    if   h < 43:  r, g, b = 255, h * 6, 0
    elif h < 85:  r, g, b = 255 - (h - 43) * 6, 255, 0
    elif h < 128: r, g, b = 0, 255, (h - 85) * 6
    elif h < 171: r, g, b = 0, 255 - (h - 128) * 6, 255
    elif h < 213: r, g, b = (h - 171) * 6, 0, 255
    else:         r, g, b = 255, 0, 255 - (h - 213) * 6
    return gc9a01.color565(min(r, 255), min(g, 255), min(b, 255))


# Eight mood palettes — (background, text_fg, hue_start_0-255)
_PALETTES = [
    (gc9a01.BLACK, gc9a01.color565(  0, 255,  80),  85),  # matrix green
    (gc9a01.BLACK, gc9a01.color565(255,  90,   0),  10),  # fire orange
    (gc9a01.BLACK, gc9a01.color565(  0, 200, 255), 140),  # ice blue
    (gc9a01.BLACK, gc9a01.color565(255, 215,   0),  42),  # gold
    (gc9a01.BLACK, gc9a01.color565(255,   0, 220), 200),  # neon magenta
    (gc9a01.BLACK, gc9a01.color565(220,  30,  30),   0),  # blood red
    (gc9a01.BLACK, gc9a01.WHITE,                   128),  # void white
    (gc9a01.BLACK, gc9a01.color565(180,   0, 255), 210),  # synthwave purple
]

# Authentic C64 hardware palette (RGB565)
_C64 = [
    gc9a01.color565(  0,   0,   0),   # black
    gc9a01.color565(255, 255, 255),   # white
    gc9a01.color565(136,   0,   0),   # red
    gc9a01.color565(170, 255, 238),   # cyan
    gc9a01.color565(204,  68, 204),   # purple
    gc9a01.color565(  0, 204,  85),   # green
    gc9a01.color565(  0,   0, 170),   # blue
    gc9a01.color565(238, 238, 119),   # yellow
    gc9a01.color565(221, 136,  85),   # orange
    gc9a01.color565(102,  68,   0),   # brown
    gc9a01.color565(255, 119, 119),   # light red
    gc9a01.color565( 51,  51,  51),   # dark grey
    gc9a01.color565(119, 119, 119),   # medium grey
    gc9a01.color565(170, 255, 102),   # light green
    gc9a01.color565(  0, 136, 255),   # light blue
    gc9a01.color565(187, 187, 187),   # light grey
]


# ── Font helpers ───────────────────────────────────────────────────────────────

def _is_noto(font):
    """True for Noto-family fonts (tft.write / tft.write_len)."""
    return hasattr(font, 'BITMAPS') and hasattr(font, 'OFFSETS')


def _tft_write_str(tft, font, s, x, y, fg, bg=None):
    """Dispatch to tft.write() or tft.text() based on font family."""
    if _is_noto(font):
        if bg is None:
            tft.write(font, s, x, y, fg)
        else:
            tft.write(font, s, x, y, fg, bg)
    else:
        if bg is None:
            bg = gc9a01.BLACK
        tft.text(font, s, x, y, fg, bg)


def _tft_str_w(tft, font, s):
    """Pixel width of string s in font."""
    if _is_noto(font):
        return tft.write_len(font, s)
    return len(s) * font.WIDTH


def _wrap(tft, font, text, max_w):
    """Word-wrap text so each line fits within max_w pixels."""
    sp_w = _tft_str_w(tft, font, ' ')
    lines, line, lw = [], '', 0
    for word in text.split():
        ww = _tft_str_w(tft, font, word)
        if line and lw + sp_w + ww > max_w:
            lines.append(line)
            line, lw = word, ww
        else:
            if line:
                line += ' '; lw += sp_w
            line += word;    lw += ww
    if line:
        lines.append(line)
    return lines


# ── RizzEffects ───────────────────────────────────────────────────────────────

class RizzEffects:
    W        = 240
    H        = 240
    CX       = 120
    CY       = 120
    TEXT_W   = 196   # safe text width inside the round bezel

    _FONT_MODS = ('NotoSans_32', 'NotoSansMono_32', 'vga1_bold_16x32')

    def __init__(self, tft):
        self.tft    = tft
        self._fonts = [None, None, None]
        self._fidx  = 0
        self._pidx  = 0   # palette index
        self._bag   = []
        self._quotes = []
        self._load_quotes()

    # ── Data ──────────────────────────────────────────────────────────────────

    def _load_quotes(self):
        try:
            with open('quotes.json') as f:
                self._quotes = json.load(f)
        except Exception as e:
            print('rizz: quotes.json load error:', e)
            self._quotes = ["Hard work never killed anyone. But why risk it?"]

    def _next_quote(self):
        if not self._bag:
            bag = list(range(len(self._quotes)))
            for i in range(len(bag) - 1, 0, -1):   # Fisher-Yates shuffle
                j = random.randint(0, i)
                bag[i], bag[j] = bag[j], bag[i]
            self._bag = bag
        return self._quotes[self._bag.pop()]

    # ── Fonts ─────────────────────────────────────────────────────────────────

    def _get_font(self):
        """Return current font (lazy-load) and advance to next in cycle."""
        idx = self._fidx
        if self._fonts[idx] is None:
            self._fonts[idx] = __import__(self._FONT_MODS[idx])
        self._fidx = (idx + 1) % 3
        return self._fonts[idx]

    # ── Text rendering ────────────────────────────────────────────────────────

    def _draw_quote(self, lines, font, fg, bg):
        """Centre-render wrapped lines vertically and horizontally."""
        tft = self.tft
        lh  = font.HEIGHT + 3
        tot = lh * len(lines) - 3
        y   = (self.H - tot) // 2
        for line in lines:
            w = _tft_str_w(tft, font, line)
            x = max(0, (self.W - w) // 2)
            _tft_write_str(tft, font, line, x, y, fg, bg)
            y += lh

    # ── Shared sin table ──────────────────────────────────────────────────────

    @staticmethod
    def _sin_table():
        return [int(127.5 + 127.5 * math.sin(2 * math.pi * i / 256)) for i in range(256)]

    # ── Effect 1: C64 copper / raster bars ───────────────────────────────────

    def _effect_copper(self, lines, font, fg, bg, hue0):
        """
        Two-sine interference pattern across horizontal bands — the classic
        C64 copper list / raster-interrupt colour trick.
        """
        SIN = self._sin_table()
        W, H, STEP, FRAMES = self.W, self.H, 4, 55

        for t in range(FRAMES):
            for y in range(0, H, STEP):
                hue = (hue0 +
                       SIN[(y * 3 + t * 6) & 0xFF] // 2 +
                       SIN[(y     + t * 10) & 0xFF] // 2) & 0xFF
                self.tft.fill_rect(0, y, W, STEP, _hue565(hue))

        self.tft.fill(bg)
        self._draw_quote(lines, font, fg, bg)

    # ── Effect 2: zoom starfield ──────────────────────────────────────────────

    def _effect_starfield(self, lines, font, fg, bg):
        """
        Stars stored as [x_raw, y_raw, z, sx, sy].
        Projected: sx = x_raw * SCALE // z + CX.
        Stars accelerate toward viewer as z decreases.
        """
        W, H, CX, CY = self.W, self.H, self.CX, self.CY
        tft = self.tft
        N, FRAMES, SCALE = 55, 80, 200

        def proj(s):
            return s[0] * SCALE // s[2] + CX, s[1] * SCALE // s[2] + CY

        def reset(s, far=True):
            s[0] = random.randint(-100, 100)
            s[1] = random.randint(-100, 100)
            s[2] = random.randint(48, 64) if far else random.randint(32, 64)
            s[3], s[4] = proj(s)

        stars = [[0, 0, 1, CX, CY] for _ in range(N)]
        for s in stars:
            reset(s, far=True)

        tft.fill(bg)

        for _ in range(FRAMES):
            for s in stars:
                if 0 <= s[3] < W and 0 <= s[4] < H:
                    tft.pixel(s[3], s[4], bg)
                s[2] -= 1
                if s[2] < 2:
                    reset(s, far=True)
                    continue
                sx, sy = proj(s)
                s[3], s[4] = sx, sy
                bri = max(0, min(255, 255 - s[2] * 4))
                if 0 <= sx < W and 0 <= sy < H:
                    tft.pixel(sx, sy, gc9a01.color565(bri, bri, bri))

        tft.fill(bg)
        self._draw_quote(lines, font, fg, bg)

    # ── Effect 3: full-screen hue gradient wipe ───────────────────────────────

    def _effect_gradient(self, lines, font, fg, bg, hue0):
        """
        Sweep a full-spectrum gradient row by row (one hline per row),
        pause briefly so it registers, then slam the quote over black.
        """
        W, H = self.W, self.H
        for y in range(H):
            self.tft.hline(0, y, W, _hue565((hue0 + y) & 0xFF))
        utime.sleep_ms(600)
        self.tft.fill(bg)
        self._draw_quote(lines, font, fg, bg)

    # ── Effect 4: C64 border-colour flash ────────────────────────────────────

    def _effect_flash(self, lines, font, fg, bg):
        """
        Rapid whole-screen fill() cycling through C64 colours — like holding
        RESTORE on a C64 and watching the border go insane.
        """
        for i in range(22):
            self.tft.fill(_C64[i % len(_C64)])
            utime.sleep_ms(28)
        self.tft.fill(bg)
        self._draw_quote(lines, font, fg, bg)

    # ── Effect 5: sin-table plasma ────────────────────────────────────────────

    def _effect_plasma(self, lines, font, fg, bg, hue0):
        """
        Classic Acidwarp plasma rendered in 6×6 pixel blocks (40×40 grid).
        Three frames animate then freeze so the text has contrast to land on.
        """
        SIN = self._sin_table()
        W, H, PS = self.W, self.H, 6
        cols, rows = W // PS, H // PS
        CXb, CYb = cols // 2, rows // 2
        md = int(math.sqrt(CXb * CXb + CYb * CYb)) or 1
        tft = self.tft

        dist = bytearray(cols * rows)
        ang  = bytearray(cols * rows)
        for y in range(rows):
            dy = y - CYb
            for x in range(cols):
                dx = x - CXb
                dist[y * cols + x] = min(255, int(math.sqrt(dx*dx + dy*dy) * 255 // md))
                ang [y * cols + x] = int(((math.atan2(dy, dx) / math.pi + 1.0) * 0.5) * 255) & 0xFF

        for frame in range(3):
            t = frame * 30
            for y in range(rows):
                yb = y * cols
                sy = SIN[(y * 5 + t) & 0xFF]
                for x in range(cols):
                    pos = yb + x
                    v   = (SIN[(x * 5 + t * 3) & 0xFF] + sy +
                           dist[pos] +
                           SIN[(x * 3 + y * 3 + t * 2) & 0xFF]) >> 2
                    tft.fill_rect(x * PS, y * PS, PS, PS, _hue565((hue0 + v) & 0xFF))

        utime.sleep_ms(500)
        tft.fill(bg)
        self._draw_quote(lines, font, fg, bg)

    # ── Public API ────────────────────────────────────────────────────────────

    def show_next(self, hold_ms=5000):
        """
        Display the next random quote with a random C64 effect.
        Font cycles NotoSans → NotoSansMono → VGA Bold → repeat.
        Palette cycles through 8 colour moods.
        hold_ms: how long to hold the finished quote on screen.
        """
        quote = self._next_quote()
        font  = self._get_font()
        fname = self._FONT_MODS[(self._fidx + 2) % 3]

        bg, fg, hue0 = _PALETTES[self._pidx % len(_PALETTES)]
        self._pidx += 1

        lines = _wrap(self.tft, font, quote, self.TEXT_W)

        effects = ['copper', 'starfield', 'gradient', 'flash', 'plasma']
        eff = effects[random.randint(0, len(effects) - 1)]

        print("rizz | font:{:<18} effect:{:<10} palette:{}".format(fname, eff, self._pidx - 1))
        print("   >>>", quote)

        if   eff == 'copper':    self._effect_copper(lines, font, fg, bg, hue0)
        elif eff == 'starfield': self._effect_starfield(lines, font, fg, bg)
        elif eff == 'gradient':  self._effect_gradient(lines, font, fg, bg, hue0)
        elif eff == 'flash':     self._effect_flash(lines, font, fg, bg)
        elif eff == 'plasma':    self._effect_plasma(lines, font, fg, bg, hue0)

        utime.sleep_ms(hold_ms)
