"""
Запись эфира Миртека через донгл (COM4).

Запуск:
    python record_air.py [секунды] [файл]

Пример:
    python record_air.py 120 air.txt

Во время записи нажимайте кнопку чтения на пульте (и/или пусть шлюз
опросит счётчик). В файл пишутся все принятые кадры с метками времени.
"""

import sys
import time

import serial

PORT = "COM4"
DEFAULT_SECONDS = 120
DEFAULT_FILE = "air.txt"


def main() -> None:
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SECONDS
    out = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_FILE

    s = serial.Serial(PORT, 9600, timeout=0.05)
    s.reset_input_buffer()
    print(f"Запись {seconds} с в {out}. Нажимайте пульт...")

    t0 = time.time()
    events = []
    while time.time() - t0 < seconds:
        data = s.read(512)
        if data:
            events.append((round(time.time() - t0, 3), data.hex(" ")))
    s.close()

    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(f"+{t:9.3f}s  {h}" for t, h in events) or "no frames")

    print(f"Готово: {len(events)} записей -> {out}")


if __name__ == "__main__":
    main()
