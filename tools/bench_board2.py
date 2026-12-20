# bench_board2.py - second set of measurements, run ON the board like
# bench_board.py: the duty the pin really gives, and live pitch changes when
# voices share a frequency.
import time
import random
from machine import Pin, PWM, mem32

PINS = (18, 19, 21, 25, 32, 33)
GPIO_IN = 0x3FF4403C


@micropython.native
def high_fraction(mask, n):
    high = 0
    for k in range(n):
        if mem32[GPIO_IN] & mask:
            high += 1
        if k & 7 == 0:
            time.sleep_us(random.getrandbits(7))      # break up any beat with the tone
    return high * 10000 // n


mask = 1 << PINS[0]
pin = Pin(PINS[0], Pin.OUT, value=1)
print('pin read-back works:', bool(mem32[GPIO_IN] & mask))
pin.value(0)
for hz in (65, 131, 262, 440, 1047, 2093, 4186):
    out = []
    for want in (32768, 16384, 8192, 4096, 2048, 1024, 512, 256, 64):
        pwm = PWM(Pin(PINS[0]), freq=hz, duty_u16=want)
        time.sleep_ms(20)
        got = high_fraction(mask, 30000)
        pwm.deinit()
        out.append('{:.2f}->{:.2f}'.format(want / 655.36, got / 100))
    print('duty % asked->measured at {} Hz: {}'.format(hz, '  '.join(out)))

# duty changed on a running PWM (what an LFO does)
pwm = PWM(Pin(PINS[0]), freq=440, duty_u16=32768)
out = []
for want in (16384, 4096, 1024, 20000, 3000):
    pwm.duty_u16(want)
    time.sleep_ms(20)
    out.append('{:.2f}->{:.2f}'.format(want / 655.36, high_fraction(mask, 30000) / 100))
print('duty % changed live at 440 Hz:', '  '.join(out))
pwm.deinit()
Pin(PINS[0], Pin.OUT, value=0)

# live pitch changes with shared frequencies (chords, unison)
for label in ('freq()', 'fresh PWM'):
    pwms = [PWM(Pin(p), freq=440, duty_u16=32768) for p in PINS]
    done = 0
    err = 'none'
    try:
        for k in range(3000):
            i = random.getrandbits(8) % 6
            hz = (262, 330, 392, 440, 523, 523, 660)[random.getrandbits(8) % 7]
            if label == 'freq()':
                pwms[i].freq(hz)
            else:
                pwms[i].deinit()
                pwms[i] = PWM(Pin(PINS[i]), freq=hz, duty_u16=32768)
            done += 1
    except Exception as e:
        err = repr(e)
    print('{} with shared pitches: {} of 3000 done, error: {}'.format(label, done, err))
    for p in pwms:
        try:
            p.deinit()
        except Exception:
            pass
    for n in PINS:
        Pin(n, Pin.OUT, value=0)
    time.sleep_ms(100)
print('BENCH DONE')
