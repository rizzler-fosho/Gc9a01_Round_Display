"""
tft_config.py — GC9A01 display config for Pico W.

Wiring:
  GP2  → SCL (SPI0 CLK)
  GP3  → SDA (SPI0 MOSI)
  GP4  → DC
  GP5  → CS
  GP6  → RST
  GP7  → BL
"""

from machine import Pin, SPI
import gc9a01

TFA  = 0
BFA  = 0
WIDE = 1
TALL = 0


def config(rotation=0, buffer_size=0, options=0):
    spi = SPI(0, baudrate=60_000_000, sck=Pin(2), mosi=Pin(3))
    return gc9a01.GC9A01(
        spi,
        240,
        240,
        reset=Pin(6, Pin.OUT),
        cs=Pin(5, Pin.OUT),
        dc=Pin(4, Pin.OUT),
        backlight=Pin(7, Pin.OUT),
        rotation=rotation,
        options=options,
        buffer_size=buffer_size,
    )
