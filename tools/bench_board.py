# bench_board.py - timing and resolution measurements, run ON the board:
#
#     python tools/upload_firmware.py --stop     (or close the app)
#     mpremote connect COM5 run tools/bench_board.py
#
# The buzzers sound briefly. Prints one line per result.
import gc
import select
import sys
import time
from machine import Pin, PWM

PINS = (18, 19, 21, 25, 32, 33)
us = time.ticks_us
diff = time.ticks_diff


def stats(name, times):
    times.sort()
    n = len(times)
    print('{}: n={} median={} p95={} max={} us'.format(
        name, n, times[n // 2], times[n * 95 // 100], times[-1]))


def quiet(pwms):
    for p in pwms:
        try:
            p.deinit()
        except Exception:
            pass
    for n in PINS:
        Pin(n, Pin.OUT, value=0)


# 1. duty change on a sounding PWM
pwm = PWM(Pin(PINS[0]), freq=440, duty_u16=32768)
t = []
for k in range(1000):
    a = us()
    pwm.duty_u16(3000 + k * 29)
    t.append(diff(us(), a))
stats('duty_u16 on live PWM', t)
pwm.deinit()

# 2. new note: deinit + fresh PWM
t = []
pwm = PWM(Pin(PINS[0]), freq=440, duty_u16=32768)
for k in range(300):
    a = us()
    pwm.deinit()
    pwm = PWM(Pin(PINS[0]), freq=300 + k * 7, duty_u16=32768)
    t.append(diff(us(), a))
stats('deinit + fresh PWM', t)
pwm.deinit()

# 3. frequency and duty the hardware really gives
for hz in (65, 131, 262, 440, 441, 442, 443, 445, 523, 1047, 1050, 2093, 2100, 4186, 4200):
    pwm = PWM(Pin(PINS[0]), freq=hz, duty_u16=32768)
    got = pwm.freq()
    pwm.duty_u16(1000)
    low = pwm.duty_u16()
    pwm.duty_u16(1001)
    low1 = pwm.duty_u16()
    pwm.duty_u16(64)
    tiny = pwm.duty_u16()
    print('freq asked={} got={} | duty 1000->{} 1001->{} 64->{}'.format(hz, got, low, low1, tiny))
    pwm.deinit()
try:
    pwm = PWM(Pin(PINS[0]), freq=440.5, duty_u16=32768)
    print('float freq 440.5 accepted, got', pwm.freq())
    pwm.deinit()
except Exception as e:
    print('float freq refused:', repr(e))

# 4. does changing the pitch of a live PWM still run out of timers?
for label in ('freq()', 'init(freq=)'):
    pwms = [PWM(Pin(p), freq=300 + 50 * i, duty_u16=32768) for i, p in enumerate(PINS)]
    done = 0
    t = []
    err = 'none'
    try:
        for k in range(600):
            p = pwms[k % 6]
            hz = 400 + (k * 37) % 900
            a = us()
            if label == 'freq()':
                p.freq(hz)
            else:
                p.init(freq=hz)
            t.append(diff(us(), a))
            done += 1
    except Exception as e:
        err = repr(e)
    print('live pitch change by {}: {} of 600 done, error: {}'.format(label, done, err))
    if t:
        stats('  time per ' + label, t)
    quiet(pwms)
    time.sleep_ms(50)

# 5. modulation tick: triangle LFO on the duty of 6 sounding voices
pwms = [PWM(Pin(p), freq=262 + 40 * i, duty_u16=32768) for i, p in enumerate(PINS)]
phase = [i * 7000 for i in range(6)]
step = [900] * 6
lo, hi = 6000, 32000
duty = [20000] * 6


def tick():
    for i in range(6):
        d = duty[i] + step[i]
        if d > hi:
            d = hi
            step[i] = -step[i]
        elif d < lo:
            d = lo
            step[i] = -step[i]
        duty[i] = d
        pwms[i].duty_u16(d)


t = []
for k in range(1000):
    a = us()
    tick()
    t.append(diff(us(), a))
stats('one tick, 6 voices', t)

# the same inside the synth's wait loop, at several tick rates
poller = select.poll()
poller.register(sys.stdin, select.POLLIN)
waiting = poller.poll
ticks_ms = time.ticks_ms
for period in (20, 10, 5):
    gc.collect()
    late = []
    nxt = time.ticks_add(ticks_ms(), period)
    spins = 0
    end = time.ticks_add(ticks_ms(), 3000)
    while diff(end, ticks_ms()) > 0:
        while not waiting(0):
            spins += 1
            now = ticks_ms()
            if diff(now, nxt) >= 0:
                late.append(diff(now, nxt))
                tick()
                nxt = time.ticks_add(nxt, period)
            if diff(end, now) <= 0:
                break
        else:
            sys.stdin.buffer.readline()
    late.sort()
    n = len(late)
    print('tick every {} ms for 3 s: {} ticks, late median={} p95={} max={} ms, {} loop turns'.format(
        period, n, late[n // 2], late[n * 95 // 100], late[-1], spins))

# 6. garbage collection stall
a = us()
gc.collect()
print('gc.collect: {} us, free {} bytes'.format(diff(us(), a), gc.mem_free()))
quiet(pwms)
print('BENCH DONE')
