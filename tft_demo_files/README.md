# round_display_hacks

MicroPython driver stack for the **GC9A01 240×240 round TFT LCD**, targeting
Raspberry Pi Pico / Pico 2 (RP2040 / RP2350) with fallback support for ESP32
and ESP8266.

---

## Files

| File | Purpose |
|------|---------|
| `gc9a01.py` | Core driver — direct-write (`GC9A01`) and framebuffer (`GC9A01FB`) classes, platform detection, color helpers |
| `gc9a01_pico_pio.py` | RP2040/RP2350 PIO + DMA driver (`GC9A01PIO`) — drop-in for `GC9A01FB` with ~2× faster SPI |
| `demo_scene.py` | Animated scenes: `StaticSnowScene`, `AcidwarpScene` |
| `main.py` | Entry point — auto-selects PIO driver on RP boards, software FB elsewhere |

---

## Wiring (Pico / Pico 2, SPI0)

```
Display pin   GPIO    Notes
──────────    ────    ──────────────────────────────────────
SCL / SCK     GP2     SPI clock
SDA / MOSI    GP3     SPI data
DC            GP4     Data / command select
CS            GP5     Chip select (active-low)
RES           GP6     Hardware reset (active-low)
BL            GP7     Backlight enable
VCC           3.3 V
GND           GND
```

---

## Platform support

| Platform | CPU clock | SPI driver | Notes |
|----------|-----------|------------|-------|
| RP2040 (Pico) | 125 → **250 MHz** | PIO @ 80 MHz + DMA | `set_max_cpu()` overclocks at startup |
| RP2350 (Pico 2) | 150 → **300 MHz** | PIO @ 80 MHz + DMA | `double_buffer=True` available (520 KB SRAM) |
| ESP32 | 240 MHz (no-op) | hardware SPI @ 40 MHz | `GC9A01FB` used |
| ESP8266 | — | hardware SPI @ 40 MHz | `GC9A01FB` used |

---

## Drivers

### `GC9A01` — direct-write

Every drawing call goes straight to the display over SPI. Good for sparse
updates; expect tearing on full-frame redraws.

```python
from machine import SPI, Pin
import gc9a01

spi = SPI(0, baudrate=40_000_000, sck=Pin(2), mosi=Pin(3))
d = gc9a01.GC9A01(spi, dc=Pin(4, Pin.OUT), cs=Pin(5, Pin.OUT),
                  reset=Pin(6, Pin.OUT), backlight=Pin(7, Pin.OUT))

d.fill(gc9a01.BLACK)
d.fill_circle(120, 120, 100, gc9a01.RED)
d.circle(120, 120, 118, gc9a01.WHITE)
```

### `GC9A01FB` — software framebuffer

All drawing goes to a 115 KB RAM buffer. Call `show()` for a single atomic
SPI flush — tear-free regardless of how many primitives were drawn.

```python
import gc9a01

gc9a01.set_max_cpu()   # optional; overclocks RP boards
d = gc9a01.GC9A01FB(spi, dc=Pin(4, Pin.OUT), cs=Pin(5, Pin.OUT),
                    reset=Pin(6, Pin.OUT), backlight=Pin(7, Pin.OUT))

d.fill(gc9a01.BLACK_FB)
d.fill_circle(120, 120, 100, gc9a01.CYAN_FB)
d.fb.text("hello", 80, 112, gc9a01.WHITE_FB)   # built-in 8×8 font
d.show()
```

### `GC9A01PIO` — PIO + DMA (RP2040 / RP2350 only)

Drop-in replacement for `GC9A01FB`. Uses a PIO state machine for SPI TX at
80 MHz and DMA-driven frame flushes. Takes `mosi` and `sck` Pins directly
instead of a `machine.SPI` object.

```python
import gc9a01, gc9a01_pico_pio as pio_drv
from machine import Pin

gc9a01.set_max_cpu()
d = pio_drv.GC9A01PIO(
    mosi=Pin(3), sck=Pin(2),
    dc=Pin(4, Pin.OUT), cs=Pin(5, Pin.OUT),
    reset=Pin(6, Pin.OUT), backlight=Pin(7, Pin.OUT),
)
d.fill(gc9a01.BLUE_FB)
d.show()
```

**Single-buffer mode (default)** — one 115 KB buffer. `show()` sets the GRAM
window, DMA-transfers on Core 0, blocks for ~11.5 ms, then returns. Safe on
RP2040 (264 KB SRAM).

**Double-buffer mode** (`double_buffer=True`) — two 115 KB buffers (230 KB
total). Core 1 sends the front buffer while Core 0 draws into the back.
`show()` swaps and returns immediately. Recommended for RP2350 (520 KB SRAM).
Falls back to single-buffer automatically if allocation fails.

#### Performance vs software SPI at 40 MHz (RP2040 @ 250 MHz)

| Mode | pixel_size | Software FB | PIO single-buf | PIO double-buf |
|------|-----------|-------------|----------------|----------------|
| AcidwarpScene | 4 | ~15 FPS | ~25 FPS | ~40 FPS |
| StaticSnowScene | 4 | ~35 FPS | ~55 FPS | ~70 FPS |
| StaticSnowScene | 2 | ~15 FPS | ~20 FPS | ~25 FPS |

---

## Color constants

```python
# Big-endian RGB565 — use with GC9A01 direct-write methods
gc9a01.BLACK   gc9a01.WHITE   gc9a01.RED     gc9a01.GREEN
gc9a01.BLUE    gc9a01.CYAN    gc9a01.MAGENTA gc9a01.YELLOW

# Little-endian RGB565 — use with GC9A01FB / GC9A01PIO / framebuf methods
gc9a01.BLACK_FB   gc9a01.WHITE_FB   gc9a01.RED_FB   gc9a01.GREEN_FB
gc9a01.BLUE_FB    gc9a01.CYAN_FB    gc9a01.MAGENTA_FB gc9a01.YELLOW_FB

# Custom colors
gc9a01.color(r, g, b)     # big-endian, for direct-write
gc9a01.color_fb(r, g, b)  # little-endian, for framebuffer
```

## Rotation

```python
d = gc9a01.GC9A01FB(spi, ..., rotation=0)   # 0° — normal (default)
                                              # 1  — mirror-X (try if text is backwards)
                                              # 2  — 90° CW
                                              # 3  — 180°
                                              # 4  — 270° CW
```

---

## Demo scenes (`demo_scene.py`)

### `StaticSnowScene`

Classic CRT TV static / snow. Runs until `KeyboardInterrupt`.

```python
import demo_scene
demo_scene.StaticSnowScene(
    display,
    pixel_size=4,   # grain size in pixels; 1=dense, 8=chunky
    mode='bw',      # 'bw' or 'color'
    speed=0,        # FPS cap; 0=uncapped
    fps_debug=True, # live FPS counter in the bottom 30 px footer
)
```

### `AcidwarpScene`

Acidwarp / WinAMP-style psychedelic plasma. Pre-computes sin, distance, and
angle lookup tables at startup (~1–2 s), then the inner loop is pure integer
table lookups — substantially cheaper per frame than `StaticSnowScene`.

```python
import demo_scene
demo_scene.AcidwarpScene(
    display,
    pixel_size=4,     # 4 recommended (60×60 grid)
    speed=3,          # palette cycle rate; 1=slow, 8=fast
    mode='auto',      # 'plasma' | 'rings' | 'tunnel' | 'vortex' | 'auto'
    fps_debug=True,
)
```

| Pattern | Description |
|---------|-------------|
| `plasma` | Three interfering sine waves + radial distance — classic Acidwarp |
| `rings`  | Pure distance field + palette cycling → concentric neon rings |
| `tunnel` | XOR of block coordinates → zooming diamond / kaleidoscope |
| `vortex` | Angle + distance field → inward-spinning colour spiral |
| `auto`   | Cycles through all four patterns every ~180 frames |

---

## Running

Copy all `.py` files to the Pico's filesystem (e.g. via `mpremote` or
Thonny), then execute `main.py`. On RP2040/RP2350, `main.py` automatically
overclocks the CPU and uses the PIO driver. On other boards it falls back to
the software framebuffer.

```sh
mpremote cp gc9a01.py gc9a01_pico_pio.py demo_scene.py main.py :
mpremote run main.py
```
