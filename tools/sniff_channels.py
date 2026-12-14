"""
Поиск каналов, на которых вещает пульт (или любой другой мастер).

Донгл должен быть прошит версией с командой A5 5A <канал>.
Скрипт быстро перебирает каналы, слушает эфир и печатает каналы,
на которых поймал хоть один кадр Миртека (73 55 ...).

Использование:
    python sniff_channels.py --port COM4 --dwell 0.15 --sweeps 5
"""

import argparse
import sys
import time

import serial


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="COM4")
    ap.add_argument("--from", dest="ch_from", type=int, default=0)
    ap.add_argument("--to", dest="ch_to", type=int, default=255)
    ap.add_argument("--dwell", type=float, default=0.15, help="слушать канал, с")
    ap.add_argument("--sweeps", type=int, default=5)
    args = ap.parse_args()

    ser = serial.Serial(args.port, 9600, timeout=0.01)
    found = {}

    try:
        for sweep in range(args.sweeps):
            hits = 0
            for ch in range(args.ch_from, args.ch_to + 1):
                ser.write(bytes([0xA5, 0x5A, ch]))
                time.sleep(0.015)
                ser.reset_input_buffer()

                deadline = time.time() + args.dwell
                buf = bytearray()
                while time.time() < deadline:
                    d = ser.read(256)
                    if d:
                        buf.extend(d)

                if b"\x73\x55" in bytes(buf):
                    hits += 1
                    if ch not in found:
                        found[ch] = bytes(buf).hex(" ")
                        print(f"канал {ch:3d}: {found[ch][:120]}", flush=True)
            print(f"проход {sweep+1}/{args.sweeps}: найдено каналов {len(found)}", flush=True)
    finally:
        ser.close()

    print("итог, каналы:", sorted(found) or "нет")
    return 0


if __name__ == "__main__":
    sys.exit(main())
