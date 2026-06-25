# round_display_hacks

Raspberry Pi Pico W driving a GC9A01 240×240 round TFT display — custom MicroPython
firmware with a full acidwarp C extension, PIO-based SPI, and DMA double-buffering.

---

## Hardware

| Signal | Pico W pin |
|--------|-----------|
| SCK    | GP2       |
| MOSI   | GP3       |
| DC     | GP4       |
| CS     | GP5       |
| RST    | GP6       |
| BL     | GP7       |
| 3V3    | 3V3 (36)  |
| GND    | GND       |

Display: **GC9A01** 240×240 round IPS TFT (1.28", SPI-only, RGB565).

---

## Repository layout

```
round_display_hacks/
├── tft_config.py          — SPI + GC9A01 pin config (single source of truth for wiring)
├── demo_all.py            — 6-section feature demo with HW-timer FPS overlay
├── quotes.json            — 34 dark/demotivational quotes
├── rizz_effects.py        — RizzEffects class: 3 fonts, 8 moods, C64 scroll effects
│
├── acidwarp_demo.py       — single-core acidwarp, cycles all 41 patterns (baseline)
├── acidwarp_dev.py        — overclock + PIO SPI + DMA, single-buffer (~48 FPS)
│
├── acidwarp/
│   ├── acidwarp_module.c  — MicroPython C extension: 41 acid-warp patterns, 8 palettes
│   └── micropython.cmake  — CMake integration for USER_C_MODULES build
│
└── gc9a01_mpy/            — upstream gc9a01 driver submodule (C extension for display)
    └── src/
        ├── gc9a01.c
        └── micropython.cmake
```

---

## Custom firmware (MicroPython v1.28.0)

The display driver (`gc9a01`) and the pattern engine (`acidwarp`) are compiled directly
into the MicroPython firmware image so they're always available as built-in modules.

### Build environment

| Component | Path |
|-----------|------|
| MicroPython source | `/Users/ryan/Documents/projects/micropython/` |
| ARM GNU Toolchain 14.2.rel1 | `/Users/ryan/Documents/projects/arm-gnu-toolchain/` |
| Firmware output | `micropython/ports/rp2/build-pico-w/firmware.uf2` |

> **Important:** Use the official ARM toolchain, NOT Homebrew `arm-none-eabi-gcc`.
> The Homebrew formula omits `nosys.specs` (newlib) and produces a broken binary.
> The official `.pkg` can be extracted without sudo:
> `xar -xf pkg -C /tmp/expand && cat Payload | gunzip | cpio -id`

### Rebuild (incremental — only changed C files recompile)

```bash
TC=/Users/ryan/Documents/projects/arm-gnu-toolchain/bin
MP=/Users/ryan/Documents/projects/micropython
PATH="$TC:$PATH" ninja -C $MP/ports/rp2/build-pico-w
```

### Configure from scratch

```bash
TC=/Users/ryan/Documents/projects/arm-gnu-toolchain/bin
MP=/Users/ryan/Documents/projects/micropython
AW=/Users/ryan/Documents/projects/round_display_hacks
PATH="$TC:$PATH" cmake -S $MP/ports/rp2 -B $MP/ports/rp2/build-pico-w \
  -DPICO_BOARD=pico_w \
  -DUSER_C_MODULES="$AW/gc9a01_mpy/src;$AW/acidwarp" \
  -GNinja
PATH="$TC:$PATH" ninja -C $MP/ports/rp2/build-pico-w -j$(sysctl -n hw.ncpu)
```

### Flash

Hold BOOTSEL on Pico W, plug USB → drag `firmware.uf2` onto the `RPI-RP2` drive.

### Upload Python files

```bash
mpremote cp acidwarp_dev.py :acidwarp_dev.py
mpremote run acidwarp_dev.py
```

Use `mpremote`, not Thonny — Thonny leaves the serial port open and blocks uploads.

---

## acidwarp C module

`acidwarp/acidwarp_module.c` implements all 41 patterns from Noah Spurrier's
*ACID WARP* (1992), adapted from Boris Gjenero's SDL port.

### Architecture

```
Flash (read-only):
  Sin_Table[1024]          — fixed-point sin, values −511 … +511
  Frame_Edge_Angle[1024]   — pre-computed atan2 LUT (uint8_t, 0-32)
  Frame_Edge_Distance[1024]— pre-computed distance LUT (uint16_t)

Heap:
  acidwarp_obj_t           — palette[256]×2 bytes + pattern state (~0.6 KB)
  frame_buf / idx_buf      — pixel buffer (115 KB RGB565 or 58 KB 8-bit indices)
```

Palette entries are stored as `{uint8_t hi, lo}` pairs pre-packed in GC9A01
big-endian RGB565 wire order, so `memcpy` into the framebuffer is correct without
any byte-swap.

### Python API

```python
import acidwarp

# --- Standard single-buffer API ---
aw = acidwarp.AcidwarpFB()            # allocates 115 KB internal framebuffer
aw.set_palette(acidwarp.PAL_HSV)      # choose palette (8 options)
aw.next_frame(pattern, t)             # render pattern (0-40) at phase t (0-255)
tft.blit_buffer(aw.buf(), 0,0, 240,240)
aw.show(tft)                          # convenience: blit_buffer for you

# --- Double-buffer API (requires AcidwarpGen + firmware rebuild) ---
gen = acidwarp.AcidwarpGen()          # lightweight: palette + state, no pixel buf
gen.next_frame_8bit(idx_buf, pat, t)  # write 8-bit palette indices to external buf
pal = gen.get_palette_bytes()         # 512-byte palette bytearray for Viper expander

acidwarp.NUM_PATTERNS                 # 41
acidwarp.PAL_RGBW, PAL_RGBW_L        # palette constants (8 total)
acidwarp.PAL_WHITE, PAL_WHITE_L
acidwarp.PAL_PASTEL, PAL_PAST_L
acidwarp.PAL_HSV, PAL_HSV_L
```

### Key bugs fixed during development

| Bug | Symptom | Fix |
|-----|---------|-----|
| `mp_obj_new_bytearray(n, NULL)` | Hard fault (blank screen, USB drops) | Use `m_new` + `mp_obj_new_bytearray_by_ref` |
| `double` atan/sqrt at runtime | Crash after "NUM_PATTERNS =" prints | Replace with build-time precomputed LUT arrays |
| XOR precedence in pattern 40 | Wrong colors | `((dy^dx) + (dy2^dx2))/2` not `(dy^dx + dy2^dx2)/2` |

---

## Performance

### Overclock

The RP2040 default clock is 125 MHz. `acidwarp_dev.py` runs it at 270 MHz
(`machine.freq(270_000_000)`), which MicroPython handles automatically including
flash QSPI and PLL reconfiguration.

### PIO SPI

After `tft.init()`, `acidwarp_dev.py` takes over GP2/GP3 with a PIO state machine
running at 270 MHz (4 SM cycles per bit → **67.5 MHz SPI** vs 60 MHz software SPI).

PIO program — CPOL=0 CPHA=0, MSB-first:

```python
@rp2.asm_pio(out_shiftdir=rp2.PIO.SHIFT_LEFT, autopull=True, pull_thresh=8,
             sideset_init=rp2.PIO.OUT_LOW, out_init=rp2.PIO.OUT_LOW)
def _pio_spi_tx():
    out(pins, 1) .side(0) [1]   # data valid, SCK low   (2 SM cycles)
    nop()        .side(1) [1]   # capture edge, SCK high (2 SM cycles)
```

**DMA byte-replication note:** When the DMA does an 8-bit write to the 32-bit PIO TX
FIFO, the RP2040 replicates the byte across all four lanes (`0xBB → 0xBBBBBBBB`).
With `SHIFT_LEFT + pull_thresh=8` only bits[31:24] are shifted out per word, which is
exactly the byte MSB-first. This is why `bswap=False` and `size=0` (byte) DMA to a
PIO FIFO works correctly.

**One-time window open:** `_open_full_window()` issues CASET + RASET + RAMWR once,
then leaves CS permanently LOW. The GC9A01 write pointer auto-wraps at 240×240, so
back-to-back DMA bursts each write a complete new frame without any per-frame command
overhead.

### Single-buffer pipeline (`acidwarp_dev.py`)

```
Core 0:  next_frame() ~5-12 ms   →   DMA(aw.buf → PIO FIFO) ~13.7 ms
         [sequential]
Frame time ≈ compute + DMA ≈ 18-26 ms  →  ~38-55 FPS
```

### Double-buffer pipeline (`acidwarp_dev.py` with `AcidwarpGen`)

```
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

Frame time ≈ max(DMA, compute) + expand ≈ 13.7 + 1.5 ms  →  ~65 FPS
```

### Memory budget (double-buffer mode)

| Allocation | Size |
|------------|------|
| RP2040 SRAM | 264 KB |
| Firmware BSS + stacks + cyw43 | ~55 KB |
| Available heap | ~205 KB |
| `AcidwarpGen` object | ~0.6 KB |
| `idx_buf` (8-bit compute) | 57.6 KB |
| `disp_buf` (16-bit DMA) | 115.2 KB |
| palette bytes + overhead | ~1 KB |
| **Remaining** | **~31 KB** |

Two full 16-bit buffers (2×115 KB = 230 KB) would exceed the available heap — that
is why the 8-bit compute + Viper-expansion approach is used instead.

---

## Tips

- `machine.mem32[0x40054028]` — RP2040 `TIMELRAW` register, free-running microsecond
  counter with zero CPU overhead (no function call, no interrupt).
- Fisher-Yates shuffle is needed for random pattern order — `random.shuffle` is absent
  in MicroPython.
- Do not load large fonts and `AcidwarpFB` simultaneously; the framebuffer alone is
  ~113 KB and font files can push the heap over the limit.
- `gc.collect()` before allocating large buffers avoids fragmentation surprises.
