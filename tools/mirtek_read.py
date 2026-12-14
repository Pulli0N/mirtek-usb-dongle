"""
Опрос счётчика Миртек через донгл USB1101 (прошивка mirtek-bridge).

Использование:
    python mirtek_read.py NNNNN
    python mirtek_read.py NNNNN --port COM4 --raw
    python mirtek_read.py NNNNN --ch 20
    python mirtek_read.py NNNNN --no-scan

Скрипт:
  * если канал не указан (--ch), ищет счётчик по сетке каналов Миртек
    (каналы пульта +/-1) и фиксируется на первом, где счётчик ответил;
  * будит счётчик широковещательными кадрами 0x01;
  * запрашивает 0x05 (энергия), 0x2B (мгновенные), 0x30 (GetInfo);
  * печатает значения и, по ключу --raw, сырые кадры.
"""

import argparse
import sys

try:
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass
import time

import serial

SYNC = b"\x73\x55"
MASTER = b"\x09\xFF"          # адрес мастера, как у родного пульта
CRC_POLY = 0xA9

# Сетка каналов Миртек: каналы родного пульта +/-1 (фильтр CC1101 шириной
# ~80 кГц захватывает соседний канал).
GRID_CHANNELS = [
    13, 21, 28, 104, 116, 135, 150, 174, 190, 207, 229, 232, 236, 242, 246,
]
# Сначала пробуем типовые каналы (22 — заводской, 20 — наш счётчик),
# затем всю сетку +/-1 без повторов.
DEFAULT_CHANNELS = []
for _ch in [22, 20] + [c + d for c in GRID_CHANNELS for d in (-1, 0, 1)]:
    if _ch not in DEFAULT_CHANNELS:
        DEFAULT_CHANNELS.append(_ch)


def crc8(data: bytes) -> int:
    crc = 0
    for b in data:
        for _ in range(8):
            if (crc ^ b) & 0x80:
                crc = ((crc << 1) ^ CRC_POLY) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
            b = (b << 1) & 0xFF
    return crc


def build(cmd: int, addr: int, data: bytes = b"") -> bytes:
    raw = bytearray(SYNC)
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


def unescape(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        b = data[i]
        if b == 0x73 and i + 1 < len(data) and data[i + 1] in (0x11, 0x22):
            out.append(0x55 if data[i + 1] == 0x11 else 0x73)
            i += 2
        else:
            out.append(b)
            i += 1
    return bytes(out)


def u16(b, o):
    return b[o] | (b[o + 1] << 8)


def u24(b, o):
    return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16)


def s16(b, o):
    v = u16(b, o)
    return -(v & 0x7FFF) if v & 0x8000 else v


def s24(b, o):
    v = u24(b, o)
    return -(v & 0x7FFFFF) if v & 0x800000 else v


def u32(b, o):
    return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)


def scale(v, dot):
    return v / (10 ** (dot & 3))


class Meter:
    def __init__(self, port: str, addr: int, timeout: float = 2.0, raw=False):
        self.addr = addr
        self.raw = raw
        self.ser = serial.Serial(port, 9600, timeout=0.05)
        self.timeout = timeout

    def close(self):
        self.ser.close()

    def set_channel(self, ch: int) -> None:
        """Переключить CHANNR донгла (команда прошивки A5 5A <канал>)."""
        self.ser.reset_input_buffer()
        self.ser.write(bytes([0xA5, 0x5A, ch & 0xFF]))
        deadline = time.time() + 0.25
        resp = bytearray()
        while time.time() < deadline:
            d = self.ser.read(64)
            if d:
                resp.extend(d)
                if b"CH=" in resp:
                    break
            else:
                time.sleep(0.01)
        if b"CH=" not in resp:
            raise RuntimeError(
                "донгл не ответил на команду канала (нужна прошивка с A5 5A)")
        self.ser.reset_input_buffer()

    def _read_frame(self, timeout: float):
        deadline = time.time() + timeout
        buf = bytearray()
        while time.time() < deadline:
            chunk = self.ser.read(256)
            if chunk:
                buf.extend(chunk)
                start = buf.find(SYNC)
                if start > 0:
                    del buf[:start]
                if start >= 0:
                    plain = unescape(bytes(buf))
                    if len(plain) >= 3 and plain[:2] == SYNC:
                        total = 15 + (plain[2] & 0x1F)
                        if len(plain) >= total:
                            return bytes(plain[:total])
            else:
                time.sleep(0.02)
        return None

    def _is_target(self, frame: bytes) -> bool:
        # В ответе адрес счётчика стоит в байтах 6-7 (в запросе — 4-5).
        lo, hi = self.addr & 0xFF, (self.addr >> 8) & 0xFF
        return ((frame[4] == lo and frame[5] == hi) or
                (frame[6] == lo and frame[7] == hi))

    def find_channel(self, channels=None, dwell: float = 0.35):
        """Найти канал счётчика: пинг 0x01 по списку каналов."""
        for ch in (channels or DEFAULT_CHANNELS):
            self.set_channel(ch)
            # широковещательное пробуждение + адресный пинг
            self.ser.write(build(0x01, 0xFFFF))
            time.sleep(0.05)
            self.ser.reset_input_buffer()
            self.ser.write(build(0x01, self.addr))
            deadline = time.time() + dwell
            while time.time() < deadline:
                frame = self._read_frame(max(0.02, deadline - time.time()))
                if frame and frame[8] == 0x01 and self._is_target(frame):
                    return ch
        return None

    def send(self, cmd, data=b"", wait=1.6):
        self.ser.reset_input_buffer()
        frame = build(cmd, self.addr, data)
        if self.raw:
            print("  TX:", frame.hex(" "))
        self.ser.write(frame)
        return frame

    def wake(self):
        # широковещательный пинг — счётчик на него отвечает даже из сна
        for _ in range(5):
            self.ser.write(build(0x01, 0xFFFF))
            time.sleep(0.45)
        time.sleep(0.3)
        self.ser.reset_input_buffer()

    def request(self, cmd, data=b""):
        for attempt in range(4):
            self.send(cmd, data)
            deadline = time.time() + 1.6
            while time.time() < deadline:
                frame = self._read_frame(0.5)
                if frame is None:
                    continue
                if self.raw:
                    print("  RX:", frame.hex(" "))
                if frame[8] == cmd:
                    return frame
            time.sleep(0.3)
        return None


def parse_energy(d):
    dot = d[1] & 0x03
    return {
        "sum": scale(u32(d, 6), dot),
        "t1": scale(u32(d, 14), dot),
        "t2": scale(u32(d, 18), dot),
    }


def parse_instant(d, dl):
    if dl == 30:
        return {
            "p": u24(d, 5), "q": s24(d, 8),
            "freq": u16(d, 11) / 100.0, "cos": s16(d, 13) / 1000.0,
            "u": [u16(d, 15) / 100.0, u16(d, 17) / 100.0, u16(d, 19) / 100.0],
            "i": [u24(d, 21) / 1000.0, u24(d, 24) / 1000.0, u24(d, 27) / 1000.0],
        }
    if dl == 25:
        i = [u16(d, 19) / 1000.0, u16(d, 21) / 1000.0, u16(d, 23) / 1000.0]
    else:
        i = [u24(d, 19) / 1000.0, u24(d, 22) / 1000.0, u24(d, 25) / 1000.0]
    return {
        "p": u16(d, 5), "q": s16(d, 7),
        "freq": u16(d, 9) / 100.0, "cos": s16(d, 11) / 1000.0,
        "u": [u16(d, 13) / 100.0, u16(d, 15) / 100.0, u16(d, 17) / 100.0],
        "i": i,
    }


def main():
    ap = argparse.ArgumentParser(description="Опрос счётчика Миртек через USB-донгл")
    ap.add_argument("address", type=int, help="номер счётчика (5 цифр, например 12345)")
    ap.add_argument("--port", default="COM4", help="COM-порт донгла (по умолчанию COM4)")
    ap.add_argument("--raw", action="store_true", help="печатать сырые кадры")
    ap.add_argument("--ch", type=int, default=None, help="канал (без автопоиска)")
    ap.add_argument("--no-scan", action="store_true", help="не искать канал, использовать текущий")
    args = ap.parse_args()

    m = Meter(args.port, args.address, raw=args.raw)
    try:
        print(f"Счётчик {args.address}, порт {args.port}")
        if args.ch is not None:
            m.set_channel(args.ch)
            print(f"Канал: {args.ch}")
        elif not args.no_scan:
            ch = m.find_channel()
            if ch is None:
                print("Счётчик не найден ни на одном канале сетки")
                return 1
            print(f"Канал: {ch}")
        m.wake()

        frame = m.request(0x05, b"\x00")
        if frame:
            d = frame[13:]
            dl = frame[2] & 0x1F
            if dl in (30, 26):
                e = parse_energy(d)
                print(f"  Сумма : {e['sum']:.2f} кВт·ч")
                print(f"  Т1    : {e['t1']:.2f} кВт·ч")
                print(f"  Т2    : {e['t2']:.2f} кВт·ч")
            else:
                print(f"  0x05: неожиданная длина {dl}")
        else:
            print("  0x05: нет ответа")

        frame = m.request(0x2B, b"\x00")
        if frame:
            d = frame[13:]
            dl = frame[2] & 0x1F
            if dl in (30, 29, 28, 25):
                r = parse_instant(d, dl)
                print(f"  P     : {r['p']} Вт")
                print(f"  Q     : {r['q']} вар")
                print(f"  U     : {r['u'][0]:.2f} / {r['u'][1]:.2f} / {r['u'][2]:.2f} В")
                print(f"  I     : {r['i'][0]:.3f} / {r['i'][1]:.3f} / {r['i'][2]:.3f} А")
                print(f"  Частота: {r['freq']:.2f} Гц, cos fi = {r['cos']:.3f}")
            else:
                print(f"  0x2B: неожиданная длина {dl}")
        else:
            print("  0x2B: нет ответа")

        frame = m.request(0x30)
        if frame:
            d = frame[13:]
            print(f"  GetInfo: board={d[0]}, fw={d[1]}.{d[2]}, crc=0x{u16(d, 3):04X}, "
                  f"uptime={u32(d, 5)} c, sleep={u32(d, 9)} c, battery={u16(d, 29)} мВ")
        else:
            print("  0x30: нет ответа")

    finally:
        m.close()


if __name__ == "__main__":
    sys.exit(main())
