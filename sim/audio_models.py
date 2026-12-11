"""Bit-exact models of the board's audio front and back ends, for the tests.

    pdm_encode(x)          a microphone: a 1-bit stream at 64 x 48 kHz from float audio
    mic_chain(bits, gain)  rtl/pdm_mic.v: CIC decimator, scaling, DC blocker, gain
    pwm_bits(x)            rtl/audio_pwm.v: second-order delta-sigma modulator
    pwm_to_audio(bits)     an approximation of the board's analog filter, for level checks
"""
import numpy as np
from scipy import signal

OSR = 64                 # mic bits / modulator updates per 48 kHz frame
FS = 48_000
M32 = (1 << 32) - 1
ZERO = np.zeros(1, dtype=np.uint64)


def _signed32(u):
    u = np.asarray(u, dtype=np.uint64) & M32
    return (u.astype(np.int64) ^ (1 << 31)) - (1 << 31)


def pdm_encode(x, seed=1):
    """Float audio at 48 kHz (|x| < 0.9) to a +-1 PDM stream at 3.072 MHz, the way a
    MEMS mic would: linear interpolation up, then a second-order delta-sigma loop,
    with a little dither. Returns an array of 0/1 (uint8)."""
    n = len(x) * OSR
    t = np.arange(n) / OSR
    up = np.interp(t, np.arange(len(x)), x)
    rng = np.random.default_rng(seed)
    up = up + rng.uniform(-1e-4, 1e-4, n)
    out = np.empty(n, dtype=np.uint8)
    i1 = i2 = 0.0
    y = -1.0
    for k in range(n):
        i1 += up[k] - y
        i2 += i1 - y
        y = 1.0 if i2 >= 0 else -1.0
        out[k] = y > 0
    return out


def cic_decimate(bits):
    """CIC of rtl/pdm_mic.v on captured bits: output j uses bits [0, 64 (j+1)).
    Five integrators (registered cascade: each adds the previous stage's old value),
    then five combs, all 32-bit wrapping. Returns signed 32-bit values."""
    d = np.where(np.asarray(bits) > 0, 1, M32).astype(np.uint64)      # +1 / -1 mod 2^32
    stage = np.concatenate([ZERO, np.cumsum(d, dtype=np.uint64)])     # i1 after k updates
    for _ in range(4):                                               # i2..i5 after k updates
        stage = np.concatenate([ZERO, np.cumsum(stage[:-1], dtype=np.uint64)])
    nout = len(bits) // OSR
    v = stage[OSR * np.arange(1, nout + 1)] & M32
    for _ in range(5):                                               # combs (z starts at 0)
        v = (v - np.concatenate([ZERO, v[:-1]])) & M32
    return _signed32(v)


def mic_chain(bits, gain):
    """rtl/pdm_mic.v from captured bits to 16-bit samples. gain: one value (0..3) or one per output."""
    cic = cic_decimate(bits)
    g = np.atleast_1d(np.asarray(gain))
    g = np.concatenate([g, np.repeat(g[-1:], max(0, len(cic) - len(g)))])   # last value holds
    out = np.empty(len(cic), dtype=np.int64)
    acc = 0
    x_prev = 0
    for j, v in enumerate(cic):
        x = min(int(v) >> 15, 32767)
        acc = acc + ((x - x_prev) << 10) - (acc >> 10)
        x_prev = x
        y = (acc >> 10) << (2 * int(g[j]))
        out[j] = max(-32768, min(32767, y))
    return out


def pwm_bits(x_per_update):
    """rtl/audio_pwm.v: one modulator update per element of x_per_update (the held input)."""
    out = np.empty(len(x_per_update), dtype=np.uint8)
    i1 = i2 = 0
    b = 0
    for k, x in enumerate(x_per_update):
        x = int(x)
        fb = 32767 if b else -32768
        u = x - (x >> 2)
        i1 = i1 + ((u - fb) >> 1)
        i2 = i2 + ((i1 - fb) >> 1)
        b = 1 if i2 >= 0 else 0
        out[k] = b
    return out


def pwm_to_audio(bits):
    """Rough stand-in for the board's analog low-pass filter: 1-bit stream at 3.072 MHz
    to float audio at 48 kHz (full scale = 1.0)."""
    v = np.where(np.asarray(bits) > 0, 1.0, -1.0)
    sos = signal.butter(6, 16000, fs=FS * OSR, output="sos")
    return signal.sosfilt(sos, v)[::OSR]


def tone_level_db(x, f, ref=1.0):
    """Level of the tone at f (Hz) in x (48 kHz), in dB relative to amplitude ref."""
    x = np.asarray(x, dtype=float)
    n = np.arange(len(x))
    c = np.exp(-2j * np.pi * f * n / FS)
    return 20 * np.log10(2 * abs(np.dot(x, c)) / len(x) / ref + 1e-15)
