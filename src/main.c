/*
 * USB1101-232 100mW V3 — мост UART(9600) <-> CC1101 (клон МИРТ-141).
 *
 * Разводка (найдена сканером):
 *   SCLK = PC2, MOSI = PC3, MISO = PC1, CSn = PD4 — SPI программный.
 * UART: PD0/PD1, 9600 8N1.
 *
 * Радио: 432.385 МГц, 19.2 кбит/с, 2-FSK, sync D391,
 * без whitening/CRC, variable length.
 */

#ifndef F_CPU
#define F_CPU 8000000UL
#endif

#include <avr/io.h>
#include <avr/interrupt.h>
#include <avr/pgmspace.h>
#include <util/delay.h>
#include <string.h>

#define DIAG 0

/* ---------------- CC1101 ---------------- */

#define SCLK_HI() (PORTC |= (1 << PC2))
#define SCLK_LO() (PORTC &= (uint8_t) ~(1 << PC2))
#define MOSI_HI() (PORTC |= (1 << PC3))
#define MOSI_LO() (PORTC &= (uint8_t) ~(1 << PC3))
#define MISO_RD() (((PINC >> PC1) & 1))

#define CS_HI() (PORTD |= (1 << PD4))
#define CS_LO() (PORTD &= (uint8_t) ~(1 << PD4))

#define CC_TXFIFO 0x3F
#define CC_RXFIFO 0x3F
#define CC_PATABLE 0x3E
#define CC_MARCSTATE 0x35
#define CC_RXBYTES 0x3B
#define CC_VERSION 0x31

#define RX_MAX 80
#define ACC_MAX 96

static uint8_t acc[ACC_MAX];
static uint8_t acc_len;
static uint16_t acc_ms;

static void uart_putc(char c);
static void uart_puts(const char *s);
#if DIAG
static void uart_dec(uint16_t v);
#endif

static volatile uint8_t unesc_pending;
static volatile uint16_t ms_ticks;

static void spi_init(void) {
    PORTC &= (uint8_t) ~((1 << PC2) | (1 << PC3));
    DDRC |= (1 << PC2) | (1 << PC3);
    DDRC &= (uint8_t) ~(1 << PC1);
    DDRD |= (1 << PD4);
    CS_HI();
    SCLK_LO();
}

static uint8_t spi_x(uint8_t d) {
    uint8_t i, in = 0;
    for (i = 0; i < 8; i++) {
        if (d & 0x80) MOSI_HI(); else MOSI_LO();
        d = (uint8_t) (d << 1);
        SCLK_HI();
        _delay_us(1);
        in = (uint8_t) ((in << 1) | MISO_RD());
        SCLK_LO();
        _delay_us(1);
    }
    return in;
}

static void cc_w(uint8_t addr, uint8_t val) {
    CS_LO(); spi_x(addr); spi_x(val); CS_HI();
}

static uint8_t cc_status(uint8_t addr) {
    uint8_t v;
    CS_LO(); spi_x(addr | 0xC0); v = spi_x(0); CS_HI();
    return v;
}

static void cc_strobe(uint8_t cmd) {
    CS_LO(); spi_x(cmd); CS_HI();
}

static void cc_write_burst(uint8_t addr, const uint8_t *d, uint8_t n) {
    CS_LO(); spi_x(addr | 0x40);
    while (n--) spi_x(*d++);
    CS_HI();
}

static void cc_read_burst(uint8_t addr, uint8_t *d, uint8_t n) {
    CS_LO(); spi_x(addr | 0xC0);
    while (n--) *d++ = spi_x(0);
    CS_HI();
}

static const uint8_t RF_CFG[] PROGMEM = {
    0x0D, 0x2E, 0x06, 0x4F, 0xD3, 0x91, 0x3C, 0x00, 0x41, 0x00, 0x16, 0x0F,
    0x00, 0x10, 0x8B, 0x54, 0xD9, 0x83, 0x13, 0xD2, 0xAA, 0x31, 0x07, 0x0C,
    0x08, 0x16, 0x6C, 0x03, 0x40, 0x91, 0x87, 0x6B, 0xF8, 0x56, 0x10, 0xE9,
    0x2A, 0x00, 0x1F, 0x41, 0x00, 0x59, 0x59, 0x3F, 0x81, 0x35, 0x09,
};

static void radio_init(void) {
    uint8_t i;

    cc_strobe(0x30);                     /* SRES — строго до записи регистров */
    _delay_ms(5);

    for (i = 0; i < sizeof(RF_CFG); i++)
        cc_w(i, pgm_read_byte(&RF_CFG[i]));

    cc_w(CC_PATABLE, 0xC4);
    cc_strobe(0x33);                     /* SCAL */
    _delay_ms(1);
    cc_strobe(0x3A);                     /* SFRX */
    cc_strobe(0x3B);                     /* SFTX */
    cc_strobe(0x34);                     /* SRX */
}

/* экранирование: 0x55 -> 73 11, 0x73 -> 73 22 */
static uint8_t escape_frame(const uint8_t *d, uint8_t n, uint8_t *out, uint8_t maxout) {
    uint8_t i, o = 0;
    if (n < 4 || maxout < 4)
        return 0;
    out[o++] = 0x73;
    out[o++] = 0x55;
    for (i = 2; i < (uint8_t) (n - 1); i++) {
        if (o + 2 > maxout)
            return 0;
        if (d[i] == 0x55) {
            out[o++] = 0x73;
            out[o++] = 0x11;
        } else if (d[i] == 0x73) {
            out[o++] = 0x73;
            out[o++] = 0x22;
        } else {
            out[o++] = d[i];
        }
    }
    if (o + 1 > maxout)
        return 0;
    out[o++] = 0x55;
    return o;
}

static void radio_send(const uint8_t *p, uint8_t n) {
    uint16_t t = 0;
    uint8_t tmp[96];

    if (n < 4 || n > (uint8_t) (sizeof(tmp) - 2))
        return;

    memcpy(tmp + 1, p, n);

    tmp[0] = n;

    cc_strobe(0x36);
    cc_strobe(0x33);                     /* SCAL */
    _delay_ms(1);
    cc_strobe(0x3B);                     /* SFTX */
    cc_strobe(0x36);                     /* SIDLE */
    cc_w(CC_PATABLE, 0xC4);

    cc_w(CC_TXFIFO, (uint8_t) (n + 1));
    cc_write_burst(CC_TXFIFO, tmp, (uint8_t) (n + 1));
    cc_strobe(0x36);                     /* SIDLE */
    cc_strobe(0x35);                     /* STX */

    t = 0;
    while (((cc_status(CC_MARCSTATE) & 0x1F) == 0x01) && ++t < 400)
        _delay_us(50);
    t = 0;
    while (((cc_status(CC_MARCSTATE) & 0x1F) != 0x01) && ++t < 4000)
        _delay_us(50);

    cc_strobe(0x3B);
    cc_strobe(0x3A);
    cc_strobe(0x34);
}

static void acc_push(uint8_t b) {
    if (acc_len < ACC_MAX)
        acc[acc_len++] = b;
}

/* FIFO: [длина][payload]..., в payload первого фрагмента есть префикс */
static uint8_t radio_poll(uint8_t *buf, uint8_t maxlen) {
    uint8_t nb, len, i;
    uint8_t tmp[64];

    if ((cc_status(CC_RXBYTES) & 0x7F) == 0)
        return 0;

    /* ответ приходит фрагментами с паузами ~16 мс */
    _delay_ms(120);

    nb = cc_status(CC_RXBYTES) & 0x7F;
    if (nb == 0) {
        cc_strobe(0x3A);
        cc_strobe(0x34);
        return 0;
    }
    if (nb > sizeof(tmp))
        nb = sizeof(tmp);

    cc_read_burst(CC_RXFIFO, tmp, nb);
    cc_strobe(0x34);

#if DIAG
    uart_puts("P nb=");
    uart_dec(nb);
    uart_puts(" acc=");
    uart_dec(acc_len);
    uart_puts("\r\n");
#endif

    acc_ms = ms_ticks;
    unesc_pending = 0;

    i = 0;
    int8_t skip = -1;
    while (i < nb) {
        len = tmp[i];
        if (len == 0 || (uint16_t) i + 1 + len > nb)
            break;

        const uint8_t *p = tmp + i + 1;

        if (skip < 0) {
            if (len >= 2 && p[0] == 0x73 && p[1] == 0x55)
                skip = 0;
            else if (len >= 3 && p[1] == 0x73 && p[2] == 0x55)
                skip = 1;
            else
                skip = 0;
        }

        uint8_t st = (uint8_t) skip;
        while (st < len) {
            uint8_t b = p[st++];
            if (unesc_pending) {
                unesc_pending = 0;
                if (b == 0x11)
                    acc_push(0x55);
                else if (b == 0x22)
                    acc_push(0x73);
                else {
                    acc_push(0x73);
                    if (b == 0x73) unesc_pending = 1; else acc_push(b);
                }
            } else if (b == 0x73) {
                unesc_pending = 1;
            } else {
                acc_push(b);
            }
        }

        i = (uint8_t) (i + 1 + len);
    }

    if (acc_len >= 3 && acc[0] == 0x73 && acc[1] == 0x55) {
        uint8_t total = (uint8_t) (15 + (acc[2] & 0x1F));
        if (acc_len >= total) {
            uint8_t o = escape_frame(acc, total, buf, maxlen);
            if (acc_len > total) {
                memmove(acc, acc + total, (size_t) (acc_len - total));
                acc_len = (uint8_t) (acc_len - total);
            } else {
                acc_len = 0;
            }
            if (o)
                return o;
        }
    }

    return 0;
}

/* ---------------- UART ---------------- */

static uint8_t rx_buf[RX_MAX];
static volatile uint8_t rx_len;
static volatile uint8_t rx_idle;

static void uart_init(void) {
    UBRR0H = 0;
    UBRR0L = 51;                         /* 9600 при 8 МГц */
    UCSR0B = (1 << RXEN0) | (1 << TXEN0) | (1 << RXCIE0);
    UCSR0C = (1 << UCSZ01) | (1 << UCSZ00);
}

static void uart_putc(char c) {
    while (!(UCSR0A & (1 << UDRE0))) { }
    UDR0 = (uint8_t) c;
}

static void uart_puts(const char *s) { while (*s) uart_putc(*s++); }

static void uart_hex(uint8_t v) {
    static const char hx[] = "0123456789ABCDEF";
    uart_putc(hx[v >> 4]);
    uart_putc(hx[v & 0x0F]);
}

#if DIAG
static void uart_dec(uint16_t v) {
    char b[6];
    uint8_t i = 0;
    if (!v) { uart_putc('0'); return; }
    while (v && i < 6) { b[i++] = (char) ('0' + (v % 10)); v /= 10; }
    while (i) uart_putc(b[--i]);
}

static void uart_hexdump(const uint8_t *p, uint8_t n) {
    while (n--) { uart_putc(' '); uart_hex(*p++); }
}

#endif

ISR(USART_RX_vect) {
    uint8_t b = UDR0;
    if (rx_len < RX_MAX)
        rx_buf[rx_len++] = b;
    rx_idle = 0;
}

ISR(TIMER0_COMPA_vect) {
    if (rx_idle < 255) rx_idle++;
    ms_ticks++;
}

static void timer_init(void) {
    TCCR0A = (1 << WGM01);
    OCR0A = 124;                         /* 1 кГц при 8 МГц / 64 */
    TIMSK0 = (1 << OCIE0A);
    TCCR0B = (1 << CS01) | (1 << CS00);
}

int main(void) {
    uint8_t pkt[RX_MAX];
#if DIAG
    uint16_t last_hb = 0;
#endif
    uint16_t tx_count = 0, rx_count = 0;

    spi_init();
    uart_init();

    uart_puts("MIRTEK-BRIDGE v6 cc=");
    uart_hex(cc_status(CC_VERSION));
    uart_puts("\r\n");

    radio_init();
    timer_init();
    sei();

    for (;;) {
#if DIAG
        if ((uint16_t) (ms_ticks - last_hb) >= 2000) {
            last_hb = ms_ticks;
            uart_puts("HB6 cc=");
            uart_hex(cc_status(CC_VERSION));
            uart_puts(" acc=");
            uart_dec(acc_len);
            uart_puts(" tx=");
            uart_dec(tx_count);
            uart_puts(" rx=");
            uart_dec(rx_count);
            uart_puts("\r\n");
        }
#endif

        if (rx_len && rx_idle >= 4) {
            uint8_t len = rx_len;

            /* служебная команда ПК: A5 5A <канал> — переключить CHANNR */
            if (len == 3 && rx_buf[0] == 0xA5 && rx_buf[1] == 0x5A) {
                rx_len = 0;
                cc_w(0x0A, rx_buf[2]);
                uart_puts("CH=");
                uart_hex(rx_buf[2]);
                uart_puts("\r\n");
                continue;
            }

            memcpy(pkt, rx_buf, len);
            rx_len = 0;
#if DIAG
            uart_puts("UART->RF ");
            uart_dec(len);
            uart_puts(":");
            uart_hexdump(pkt, len);
            uart_puts("\r\n");
#endif
            radio_send(pkt, len);
            tx_count++;
        }

        /* сброс недособранного кадра по таймауту */
        if (acc_len && (uint16_t) (ms_ticks - acc_ms) > 500)
            acc_len = 0;

        {
            uint8_t n = radio_poll(pkt, sizeof(pkt));
            if (n) {
#if DIAG
                uart_puts("RF->UART ");
                uart_dec(n);
                uart_puts(":");
                uart_hexdump(pkt, n);
                uart_puts("\r\n");
#endif
                uint8_t i;
                for (i = 0; i < n; i++)
                    uart_putc((char) pkt[i]);
                rx_count++;
            }
        }
    }
}
