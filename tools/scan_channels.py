"""
Сканирование каналов CC1101 через донгл (прошивка с командой A5 5A <ch>).

Использование:
    python scan_channels.py [--port COM4] [--addr NNNNN] [--from 0] [--to 255]

Для каждого канала: переключаем CHANNR, шлём широковещательный пинг 0x01
несколько раз (как пульт) и слушаем ответ.
"""

import argparse
import sys
import time

import serial

MASTER = b"\xFE\xFF"


def crc8(d: bytes) -> int:
    c = 0
    for b in d:
        for _ in range(8):
            if (c ^ b) & 0x80:
                c = ((c << 1) ^ 0xA9) & 0xFF
            else:
                c = (c << 1) & 0xFF
            b = (b << 1) & 0xFF
    return c


def build(cmd: int, addr: int, data: bytes = b"") -> bytes:
    raw = bytearray(b"\x73\x55")
    raw.append(0x20 | (len(data) & 0x1F))
    raw.append(0x00)
    raw.append(addr & 0xFF)
    raw.append((addr >> 8) & 0xFF)
    raw += MASTER
    raw.append(cmd)
    raw += b"\x00\x00\x00\x00"
    raw += data
    raw.append(crc8(bytes(raw[2:])))
    raw.append(0x55)

    out = bytearray(raw[:2])
    for b in raw[2:-1]:
        if b == 0x55:
            out += b"\x73\x11"
        elif b == 0x73:
            out += b"\x73\x22"
        else:
            out.append(b)
    out.append(0x55)
    return bytes(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--addr", type=int, default=0xFFFF)
    ap.add_argument("--from", dest="ch_from", type=int, default=0)
    ap.add_argument("--to", dest="ch_to", type=int, default=255)
    ap.add_argument("--listen", type=float, default=0.9)
    args = ap.parse_args()

    ser = serial.Serial(args.port, 9600, timeout=0.05)
    ping = build(0x01, args.addr)
    found = []

    try:
        for ch in range(args.ch_from, args.ch_to + 1):
            ser.reset_input_buffer()
            ser.write(bytes([0xA5, 0x5A, ch]))
            time.sleep(0.05)

            for _ in range(3):
                ser.write(ping)
                time.sleep(0.12)

            deadline = time.time() + args.listen
            buf = bytearray()
            while time.time() < deadline:
                d = ser.read(256)
                if d:
                    buf.extend(d)

            txt = buf.decode("latin-1")
            frames = [l for l in txt.split("\n") if l.startswith("RF->UART")]
            if frames:
                found.append(ch)
                print(f"канал {ch:3d}: {frames[0][:110]}", flush=True)
            elif ch % 16 == 0:
                print(f"канал {ch:3d}: -", flush=True)
    finally:
        ser.close()

    print("найдено:", found or "нет")
    return 0


if __name__ == "__main__":
    sys.exit(main())
