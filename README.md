# USB1101-232 (CC1101) — мост и опрос счётчиков Миртек

Плата **USB1101_232_100MW_V3**: CC1101 + ATmega48PA + CP2102.
Проект превращает её в прозрачный радиомост UART ↔ CC1101 и даёт
скрипт опроса счётчика Миртек по номеру.

![USB1101-232](docs/dongle.png)

## Железо

Реальная разводка CC1101 (найдена сканированием пинов):

| Сигнал CC1101 | Пин ATmega | Корпус TQFP-32 |
|---|---|---|
| SCLK | **PC2** | 25 |
| MOSI (SI) | **PC3** | 26 |
| MISO (SO) | **PC1** | 24 |
| CSn | **PD4** | 2 |
| UART TX/RX | PD1 / PD0 | 31 / 30 |

SPI **программный** — аппаратный SPI (PB3/PB4/PB5) не используется.

Радиопараметры (как у сети Миртек): 432.385 МГц, 19.2 кбит/с, 2-FSK,
sync `D391`, без whitening/CRC, variable length.

## Прошивка

Исходник: `src/main.c`. Сборка (PlatformIO):

```powershell
pio run -e atmega48pa    # ATmega48PA
pio run -e atmega168p    # ATmega168P
```

Готовые файлы: `firmware/mirtek-bridge-atmega48.hex` и
`firmware/mirtek-bridge-atmega168.hex`.

Прошивка через USBasp (только **3.3 В**!):

```powershell
avrdude -c usbasp -p m48pa -B 16 -U flash:w:firmware/mirtek-bridge-atmega48.hex:i
avrdude -c usbasp -p m168p -B 16 -U flash:w:firmware/mirtek-bridge-atmega168.hex:i
```

Фьюзы для обоих чипов:

```
low = 0xE2   (внутренний RC 8 МГц)
high = 0xDF  (SPIEN включён, WDT выключен)
ext  = 0xFE  (BOD 2.7 В)
lock = 0xFF  (без защиты)
```

После прошивки чип не всегда стартует сам — передёрните питание.
При старте в COM на 9600 печатается баннер `MIRTEK-BRIDGE vN cc=14`.

## Скрипты

### `tools/mirtek_read.py` — опрос счётчика

```powershell
python tools/mirtek_read.py NNNNN
python tools/mirtek_read.py NNNNN --port COM4 --raw
python tools/mirtek_read.py NNNNN --ch 20       # без поиска, заданный канал
python tools/mirtek_read.py NNNNN --no-scan     # без поиска, текущий канал
```

Если канал не указан, скрипт сам ищет счётчик по номеру: перебирает сетку
каналов Миртек (каналы пульта ±1, начиная с 22 и 20), шлёт пинг `0x01` и
останавливается на канале, где счётчик ответил. Затем будит счётчик,
запрашивает энергию (`0x05`), мгновенные значения (`0x2B`) и GetInfo
(`0x30`), печатает суммы, тарифы, P/Q, U, I, частоту.

Поиск канала работает через команду прошивки `A5 5A <канал>` — она есть в
готовых `.hex` из `firmware/`.

Пример реального ответа (счётчик MMMMM):

```
Сумма : 104490.37 кВт·ч
Т1    : 70872.85 кВт·ч
Т2    : 33617.52 кВт·ч
P     : 7083 Вт
Q     : 84 вар
U     : 237.55 / 239.72 / 238.34 В
I     : 15.484 / 0.076 / 14.264 А
Частота: 50.01 Гц, cos fi = 0.998
```

`0x30` (GetInfo) поддерживают не все модели — если ответа нет, остальное
всё равно читается.

### `tools/scan_channels.py` — перебор каналов

```powershell
python tools/scan_channels.py --port COM4 --addr NNNNN
```

Переключает каналы через `A5 5A <канал>`, шлёт широковещательный пинг и
печатает каналы, где услышал ответ. Для обычного опроса по номеру удобнее
`mirtek_read.py` — он делает поиск автоматически.

### `tools/sniff_channels.py` — поиск каналов пульта

```powershell
python tools/sniff_channels.py --port COM4 --dwell 0.18 --sweeps 5
```

Слушает эфир на каждом канале и показывает, на каких каналах вещает
родной пульт (или любой мастер Миртек).

### `tools/record_air.py` — запись эфира

```powershell
python tools/record_air.py 120 air.txt
```

Пишет все принятые кадры с метками времени — удобно для разбора обмена
пульта/шлюза/счётчика.

### `tools/read_flash.ps1` — чтение прошивки по ISP

## Документация

- `docs/ISP_WIRING.md` — распиновка ISP и порядок пайки.
- `docs/STATUS.md` — история работ, замеры, найденные проблемы.
