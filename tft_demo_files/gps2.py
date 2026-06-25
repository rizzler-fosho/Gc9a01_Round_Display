from machine import UART, Pin
import time

print("Starting up")

gps = UART(1, baudrate=9600, tx=Pin(4), rx=Pin(5))

while True:
    if gps.any():
        raw = gps.read(gps.any())
        print(repr(raw))  # shows raw bytes so we can see if it's garbled
    time.sleep_ms(200)