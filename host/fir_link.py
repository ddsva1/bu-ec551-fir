"""Laptop side of the board's USB-UART audio link.

The board (rtl/top_nexys_a7.v) sends one 6-byte packet per 48 kHz sample:
    sync, status, x high, x low, y high, y low
    sync:   0xA in the high nibble, sequence number bits 5..2 in the low nibble
    status: [7:6] coefficient set, [5] bypass, [4] source is the laptop,
            [3] error since the last packet, [2] x was taken from the laptop FIFO,
            [1:0] sequence number bits 1..0
The 6-bit sequence number (mod 64) catches lost bytes even when a loss keeps
the sync bytes six apart (a run of 384 bytes would have to vanish to fool it).
x is the filter's input sample and y the output for that same sample (both
signed 16-bit). In laptop mode the laptop sends one 4-byte packet per sample:
    0x5A, sequence number (8 bits), sample high, sample low
The board's clock sets the pace: the laptop keeps (samples sent - samples the
board has taken) at TARGET_AHEAD, so the board's FIFO neither runs dry nor
overflows. Samples taken are found by matching the x values the board sends
back against the samples sent (see Pacer), which stays right when bytes are lost.

Pieces:
    Parser          bytes from the board -> Block of decoded packets
    Checker         expected output from the bit-exact model; counts mismatches
    Pacer           how many samples to send to the board now
    sources         WavSource, ToneSource, SweepSource, NoiseSource
    Link            a serial port (or a stand-in) with a reader thread tying it together
    SimulatedBoard  stands in for the serial port: a model of the board, in real time
    ReplaySerial    stands in for the serial port: plays back a capture file
"""
import random
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "design"))
from fir_model import FirStream, load_coefficients, load_params  # noqa: E402

FS = 48_000
BAUD = 3_072_000            # 98.304 MHz / 32; the FTDI chip runs at 3.0968 Mbaud (0.8% off)
BOARD_SYNC, HOST_SYNC = 0xA0, 0x5A   # board: high nibble only (low nibble = seq[5:2])
BOARD_SYNC_MASK = 0xF0
BOARD_PKT, HOST_PKT = 6, 4
SEQ_MOD = 64
TARGET_AHEAD = 8192         # samples kept ahead of the board in laptop mode (171 ms; FIFO 16,384)
LOCK_PACKETS = 8            # consecutive good packets needed to lock on


# --------------------------------------------------------------------------- packets

@dataclass
class Block:
    """A run of decoded board packets (numpy arrays, one element per packet)."""
    x: np.ndarray           # int64, filter input
    y: np.ndarray           # int64, output sent to the headphone jack
    set: np.ndarray         # coefficient set 0..3
    bypass: np.ndarray      # bool
    laptop: np.ndarray      # bool: source is the laptop
    err: np.ndarray         # bool: the board saw an error since the last packet
    popped: np.ndarray      # bool: x came from the laptop FIFO
    gap: np.ndarray         # bool: packets were lost just before this one

    def __len__(self):
        return len(self.x)

    @staticmethod
    def concat(blocks):
        blocks = [b for b in blocks if b is not None and len(b)]
        if not blocks:
            return None
        return Block(*[np.concatenate([getattr(b, f) for b in blocks]) for f in Block.__dataclass_fields__])

    def slice(self, a, b):
        return Block(*[getattr(self, f)[a:b] for f in Block.__dataclass_fields__])


def board_packets(x, y, set_sel=0, bypass=False, laptop=False, err=False, popped=False, seq0=0):
    """Bytes the board would send for these samples (used by the simulator and the tests)."""
    n = len(x)
    bc = lambda v: np.broadcast_to(np.asarray(v), (n,)).astype(np.int64)
    seq = (seq0 + np.arange(n)) & (SEQ_MOD - 1)
    st = ((bc(set_sel) & 3) << 6) | (bc(bypass) << 5) | (bc(laptop) << 4) | (bc(err) << 3) \
        | (bc(popped) << 2) | (seq & 3)
    xa = np.asarray(x, dtype=np.int64) & 0xFFFF
    ya = np.asarray(y, dtype=np.int64) & 0xFFFF
    arr = np.stack([BOARD_SYNC | (seq >> 2), st, xa >> 8, xa & 0xFF, ya >> 8, ya & 0xFF], axis=1)
    return arr.astype(np.uint8).tobytes()


def _is_sync(v):
    return (np.asarray(v) & BOARD_SYNC_MASK) == BOARD_SYNC


def _seq(sync, status):
    """6-bit sequence number from a packet's sync and status bytes (arrays or ints)."""
    return ((np.asarray(sync, dtype=np.int64) & 0xF) << 2) | (np.asarray(status, dtype=np.int64) & 3)


def _s16(v):
    v = v.astype(np.int64)
    return np.where(v >= 32768, v - 65536, v)


class Parser:
    """Turns the byte stream from the board into packets.

    It locks on once LOCK_PACKETS consecutive packets have a sync byte (0xA_) six bytes apart
    and sequence numbers counting up, and drops the lock (and finds it again)
    when a sync byte is missing. A packet is accepted only when the next packet's
    sync byte is in place as well, so a packet that lost bytes is never decoded.
    Counters: packets, lost (packets missing from the sequence), resyncs (times
    bytes were lost and the lock was found again), dropped (damaged packets
    discarded at those points), skipped (bytes discarded while finding the lock).
    """

    def __init__(self, lock=LOCK_PACKETS):
        self.lock = lock
        self.buf = bytearray()
        self.locked = False
        self.last_seq = None
        self.pending_gap = True
        self.packets = self.lost = self.resyncs = self.skipped = 0
        self.dropped = 0                # damaged packets discarded at a break

    def _find_lock(self):
        need = BOARD_PKT * self.lock
        b = self.buf
        for i in range(0, len(b) - need + 1):
            if b[i] & BOARD_SYNC_MASK != BOARD_SYNC:
                continue
            ok = True
            for k in range(self.lock):
                j = i + BOARD_PKT * k
                if b[j] & BOARD_SYNC_MASK != BOARD_SYNC or (
                        k and (_seq(b[j], b[j + 1]) - _seq(b[j - BOARD_PKT], b[j + 1 - BOARD_PKT])) % SEQ_MOD != 1):
                    ok = False
                    break
            if ok:
                return i
        return None

    def _decode(self, arr, after_drop=None):
        st = arr[:, 1].astype(np.int64)
        seq = _seq(arr[:, 0], st)
        gap = np.zeros(len(arr), dtype=bool) if after_drop is None else after_drop.copy()
        if self.pending_gap:
            gap[0] = True
        elif self.last_seq is not None and seq[0] != (self.last_seq + 1) % SEQ_MOD:
            gap[0] = True
            self.lost += int((seq[0] - self.last_seq - 1) % SEQ_MOD)
        d = (np.diff(seq) - 1) % SEQ_MOD
        gap[1:] |= d != 0
        self.lost += int(d.sum())
        self.last_seq = int(seq[-1])
        self.pending_gap = False
        self.packets += len(arr)
        return Block(x=_s16((arr[:, 2].astype(np.int64) << 8) | arr[:, 3]),
                     y=_s16((arr[:, 4].astype(np.int64) << 8) | arr[:, 5]),
                     set=(st >> 6) & 3, bypass=(st >> 5) & 1 == 1, laptop=(st >> 4) & 1 == 1,
                     err=(st >> 3) & 1 == 1, popped=(st >> 2) & 1 == 1, gap=gap)

    def feed(self, data):
        """Add bytes; return a Block of the complete packets found (or None)."""
        self.buf += data
        out = []
        while True:
            if not self.locked:
                i = self._find_lock()
                if i is None:
                    keep = BOARD_PKT * (self.lock + 1)
                    if len(self.buf) > keep:
                        self.skipped += len(self.buf) - keep
                        del self.buf[:len(self.buf) - keep]
                    break
                self.skipped += i
                del self.buf[:i]
                self.locked = True
                self.pending_gap = True
            # A packet is only trusted once the NEXT packet has arrived far enough to
            # vouch for it: its sync byte in place and its sequence number following on.
            # Bytes lost inside a packet either shift the next sync byte into it, or (a
            # run of a multiple of 6 bytes) keep the syncs aligned but break the sequence;
            # either way the damaged packet is the one just before the break.
            b = np.frombuffer(bytes(self.buf), dtype=np.uint8)
            n = len(b) // BOARD_PKT                       # complete packets
            syncs = b[::BOARD_PKT]                        # every sync position with a byte present
            bad = np.nonzero(~_is_sync(syncs))[0]
            j = int(bad[0]) if len(bad) else len(syncs)   # first broken sync position
            k = min(n, j - 1, (len(b) - 2) // BOARD_PKT)  # good syncs at both ends, next status here
            if k > 0:
                seq = _seq(syncs[:k + 1], b[1::BOARD_PKT][:k + 1])
                jump = ((np.diff(seq) - 1) % SEQ_MOD) != 0      # packet i is followed by a break
                keep = ~jump
                self.dropped += int(jump.sum())
                after = np.concatenate([[False], jump[:-1]])[keep]   # first kept packet after a drop
                arr = b[:BOARD_PKT * k].reshape(k, BOARD_PKT)[keep]
                if len(arr):
                    out.append(self._decode(arr, after))
                if jump[-1]:
                    self.pending_gap = True               # the next packet follows a dropped one
                del self.buf[:BOARD_PKT * k]
            if j < len(syncs):                            # (then k = j - 1: all before it emitted)
                self.locked = False                       # bytes were lost: drop the packet before
                self.resyncs += 1                         # the break and find the lock again
                self.dropped += 1
                continue
            break
        return Block.concat(out)

    def flush(self):
        """End of a finished stream (a capture file): decode the complete packets
        that feed() is still holding back because no next packet came to vouch for
        them. Each must have its sync byte and continue the sequence."""
        if not self.locked:
            return None
        b = np.frombuffer(bytes(self.buf), dtype=np.uint8)
        n = len(b) // BOARD_PKT
        k = 0
        while k < n and _is_sync(b[BOARD_PKT * k]) and (
                k == 0 or (_seq(b[BOARD_PKT * k], b[BOARD_PKT * k + 1])
                           - _seq(b[BOARD_PKT * (k - 1)], b[BOARD_PKT * (k - 1) + 1])) % SEQ_MOD == 1):
            k += 1
        del self.buf[:]
        if k == 0:
            return None
        return self._decode(b[:BOARD_PKT * k].reshape(k, BOARD_PKT))


class HostPacker:
    """Laptop -> board packets: 0x5A, sequence number, sample (big-endian int16)."""

    def __init__(self):
        self.seq = 0

    def pack(self, samples):
        s = np.asarray(samples, dtype=np.int64)
        n = len(s)
        seq = (self.seq + np.arange(n)) & 0xFF
        self.seq = (self.seq + n) & 0xFF
        u = s & 0xFFFF
        arr = np.stack([np.full(n, HOST_SYNC), seq, u >> 8, u & 0xFF], axis=1)
        return arr.astype(np.uint8).tobytes()


# --------------------------------------------------------------------------- checking

class Checker:
    """Expected output for every packet from the bit-exact model, and a running count of
    results that differ. After a gap (lost packets) the filter's history is unknown, so the
    next taps-1 results are not checked; bypass results (y = x) are always checked."""

    def __init__(self, H=None, cw=None):
        if H is None:
            p = load_params()
            H, cw = load_coefficients(p), p["coef_bits"]
        self.fs = FirStream(H, cw)
        self.checked = self.mismatches = self.unchecked = 0
        self.last_mismatch = None          # (time.time(), x, y, expected)

    def process(self, blk):
        """Return (expected y, checked mask) for blk and update the counters."""
        exp = np.zeros(len(blk), dtype=np.int64)
        ok = np.zeros(len(blk), dtype=bool)
        starts = [0] + [int(i) for i in np.nonzero(blk.gap)[0] if i > 0] + [len(blk)]
        for a, b in zip(starts, starts[1:]):
            if a < b and blk.gap[a]:
                self.fs.start()
            e, k = self.fs.process(blk.x[a:b], blk.set[a:b], blk.bypass[a:b])
            exp[a:b], ok[a:b] = e, k
        bad = ok & (exp != blk.y)
        self.checked += int(ok.sum())
        self.unchecked += int((~ok).sum())
        nb = int(bad.sum())
        if nb:
            i = int(np.nonzero(bad)[0][-1])
            self.mismatches += nb
            self.last_mismatch = (time.time(), int(blk.x[i]), int(blk.y[i]), int(exp[i]))
        return exp, ok


class Pacer:
    """How many samples to send in laptop mode: keeps (sent - taken) at TARGET_AHEAD.
    The board empties its FIFO whenever the microphone is selected, so the count
    restarts each time the laptop source is switched on.

    taken is found by matching: every sample the board plays comes back as x, so
    the x values are lined up against the samples sent (kept in `hist`). Counting
    the popped bits alone is not enough. Windows' USB serial driver loses runs of
    100-700 packets now and then (0.05-0.3% of them), mostly too long for the 6-bit
    sequence number to count, and some of the laptop's samples never reach the
    board. Either way the count would drift low, the laptop would send too little,
    and the board's FIFO would run dry (a gap in the output) every few seconds.
    When x stops matching, the next W samples are looked for further along the
    samples sent; the jump is the number of samples that were lost. A run of
    identical samples (digital silence) can hide a jump until the audio changes."""

    HIST = 1 << 16          # samples sent that are kept for matching (1.4 s)
    W = 12                  # samples matched to place x again after a jump

    def __init__(self, target=TARGET_AHEAD):
        self.target = target
        self.active = False
        self.skipped = 0    # samples the board never played back to us (lost either way)
        self._restart()

    def _restart(self):
        self.sent = self.taken = 0
        self.hist = np.zeros(self.HIST, dtype=np.int16)
        self.pending = np.zeros(0, dtype=np.int16)

    def record(self, samples):
        """Note samples sent to the board."""
        idx = (self.sent + np.arange(len(samples))) % self.HIST
        self.hist[idx] = samples
        self.sent += len(samples)

    def _sent_from(self, start, n):
        return self.hist[(start + np.arange(n)) % self.HIST]

    def update(self, blk):
        if not len(blk):
            return
        if not blk.laptop[-1]:
            self.active = False
            self._restart()
            return
        # packets after the last mic-mode packet belong to this laptop session
        off = np.nonzero(~blk.laptop)[0]
        if len(off):
            self._restart()
            first = int(off[-1]) + 1
        else:
            first = 0
        self.active = True
        xs = blk.x[first:][blk.popped[first:]].astype(np.int16)
        self._match(np.concatenate([self.pending, xs]))

    def _match(self, xs):
        i, n = 0, len(xs)
        while i < n:
            avail = self.sent - self.taken
            if avail <= 0:                               # cannot happen unless counts broke
                self.taken += n - i
                break
            k = min(n - i, avail)
            bad = np.nonzero(self._sent_from(self.taken, k) != xs[i:i + k])[0]
            if not len(bad):
                self.taken += k
                i += k
                continue
            self.taken += int(bad[0])
            i += int(bad[0])
            if n - i < self.W:                           # too few to place them: wait for more
                self.pending = xs[i:]
                return
            span = self.sent - self.taken
            hit = []
            if span >= self.W:
                win = np.lib.stride_tricks.sliding_window_view(self._sent_from(self.taken, span), self.W)
                hit = np.nonzero((win == xs[i:i + self.W]).all(axis=1))[0]
            if len(hit):                                 # samples lost on the way: skip them
                self.taken += int(hit[0])
                self.skipped += int(hit[0])
            else:                                        # not found: count it and go on
                self.taken += 1
                i += 1
        self.pending = xs[:0]

    def want(self):
        return max(0, self.target - (self.sent - self.taken)) if self.active else 0


# --------------------------------------------------------------------------- sources

class ToneSource:
    """Sum of sines plus a 1-LSB pseudo-random dither (about -96 dB, inaudible). A pure
    tone repeats exactly (1 kHz + 5 kHz every 48 samples), and then the Pacer could not
    tell where in it the board is after lost packets. The dither depends only on the
    sample index, so the same source always gives the same samples."""

    def __init__(self, freqs=(440.0,), amps=(0.3,)):
        self.freqs, self.amps, self.n = list(freqs), list(amps), 0

    def read(self, n):
        idx = self.n + np.arange(n)
        t = idx / FS
        self.n += n
        x = sum(a * np.sin(2 * np.pi * f * t) for f, a in zip(self.freqs, self.amps))
        dither = ((idx.astype(np.uint64) * np.uint64(2654435761)) >> np.uint64(15)) & np.uint64(1)
        return np.clip(np.round(x * 32767) + dither.astype(np.int64), -32768, 32767).astype(np.int64)


class SweepSource:
    """Logarithmic sine sweep, f0 to f1 over secs seconds, repeating."""

    def __init__(self, f0=50.0, f1=20000.0, secs=10.0, amp=0.3):
        self.f0, self.f1, self.secs, self.amp, self.n = f0, f1, secs, amp, 0

    def read(self, n):
        t = ((self.n + np.arange(n)) / FS) % self.secs
        self.n += n
        k = np.log(self.f1 / self.f0) / self.secs
        phase = 2 * np.pi * self.f0 * (np.exp(k * t) - 1) / k
        return np.round(self.amp * 32767 * np.sin(phase)).astype(np.int64)


class NoiseSource:
    def __init__(self, amp=0.2, seed=1):
        self.amp, self.rng = amp, np.random.default_rng(seed)

    def read(self, n):
        return np.clip(np.round(self.rng.normal(0, self.amp / 3, n) * 32767), -32768, 32767).astype(np.int64)


class WavSource:
    """A WAV file as 16-bit mono at 48 kHz (other rates are resampled, channels averaged).
    read() returns fewer samples at the end, then empty arrays (or loops)."""

    def __init__(self, path, loop=False):
        self.samples = read_wav_48k_mono(path)
        self.loop, self.pos = loop, 0

    def read(self, n):
        if self.loop and len(self.samples):
            idx = (self.pos + np.arange(n)) % len(self.samples)
            self.pos += n
            return self.samples[idx]
        out = self.samples[self.pos:self.pos + n]
        self.pos += len(out)
        return out

    @property
    def done(self):
        return not self.loop and self.pos >= len(self.samples)


def read_wav_48k_mono(path):
    from scipy.io import wavfile
    from scipy.signal import resample_poly
    from math import gcd
    try:
        rate, data = wavfile.read(str(path))
    except ValueError as e:
        if "Unknown wave file format" not in str(e):
            raise
        # e.g. MP3 inside a .wav wrapper: the name says WAV but the audio is compressed
        raise ValueError(f"{Path(path).name} holds compressed audio ({str(e).split(':')[1].split('.')[0].strip()}), "
                         "not uncompressed PCM. Convert it to a 16-bit PCM WAV first, e.g. in Audacity: "
                         "File > Export Audio > WAV, Signed 16-bit PCM.") from None
    if data.dtype == np.uint8:
        x = (data.astype(float) - 128) / 128
    elif np.issubdtype(data.dtype, np.integer):
        x = data.astype(float) / float(np.iinfo(data.dtype).max + 1)
    else:
        x = data.astype(float)
    if x.ndim == 2:
        x = x.mean(axis=1)
    if rate != FS:
        g = gcd(int(rate), FS)
        x = resample_poly(x, FS // g, int(rate) // g)
    return np.clip(np.round(x * 32768), -32768, 32767).astype(np.int64)


def write_wav(path, samples):
    from scipy.io import wavfile
    wavfile.write(str(path), FS, np.asarray(samples, dtype=np.int16))


# --------------------------------------------------------------------------- link

class Link:
    """Reads the board's packets on a background thread, checks them, and (in laptop
    mode) sends samples from `source`. on_block(block, expected, checked) is called on
    the reader thread for every batch of packets."""

    def __init__(self, port, source=None, on_block=None, capture=None, checker=None):
        self.ser = port
        self.source = source
        self.on_block = on_block
        self.parser = Parser()
        self.checker = checker or Checker()
        self.pacer = Pacer()
        self.packer = HostPacker()
        self.capture = open(capture, "wb") if capture else None
        self.stop_evt = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.bytes_in = 0
        self.source_ended = False
        self.error = None
        self.board_errors = 0

    @staticmethod
    def open_serial(name):
        import serial
        ser = serial.Serial(name, BAUD, timeout=0.02, write_timeout=1)
        if hasattr(ser, "set_buffer_size"):            # Windows: room for 1 s of data
            ser.set_buffer_size(rx_size=1 << 19, tx_size=1 << 18)
        ser.reset_input_buffer()
        return ser

    def start(self):
        self.thread.start()
        return self

    def close(self):
        self.stop_evt.set()
        self.thread.join(timeout=2)
        try:
            self.ser.close()
        except Exception:
            pass
        if self.capture:
            self.capture.close()

    def _run(self):
        try:
            while not self.stop_evt.is_set():
                waiting = getattr(self.ser, "in_waiting", 0)
                data = self.ser.read(max(1, min(waiting, 1 << 16)))
                if not data:
                    continue
                self.bytes_in += len(data)
                if self.capture:
                    self.capture.write(data)
                blk = self.parser.feed(data)
                if blk is None:
                    continue
                self.board_errors += int(blk.err.sum())
                exp, ok = self.checker.process(blk)
                self.pacer.update(blk)
                self._send()
                if self.on_block:
                    self.on_block(blk, exp, ok)
        except Exception as e:                           # surface it to the UI / caller
            self.error = e

    def _send(self):
        n = self.pacer.want()
        if not n or self.source is None:
            return
        s = self.source.read(n)
        if s is None or len(s) == 0:
            self.source_ended = True
            return
        self.ser.write(self.packer.pack(s))
        self.pacer.record(s)


# --------------------------------------------------------------------------- stand-ins

class SimulatedBoard:
    """Behaves like the board's serial port, in real time, from the bit-exact model.

    Microphone mode plays a synthetic 'room' (tones and noise); laptop mode keeps a
    16,384-sample FIFO filled by write() and starts playing at 1,024 samples, like the
    RTL. The switches are attributes (laptop, set_sel, bypass). error_rate injects
    faults: wrong output samples and lost bytes, to exercise the checks."""

    FIFO, START = 16384, 1024

    def __init__(self, laptop=False, set_sel=3, bypass=False, error_rate=0.0, seed=0, realtime=True):
        p = load_params()
        self.H, self.cw = load_coefficients(p), p["coef_bits"]
        self.filt = FirStream(self.H, self.cw)
        self.laptop, self.set_sel, self.bypass = laptop, set_sel, bypass
        self.error_rate, self.realtime = error_rate, realtime
        self.rng = random.Random(seed)
        self.t0 = None
        self.skipped = 0
        self.frames = 0
        self.seq = 0
        self.out = bytearray()
        self.fifo = np.zeros(0, dtype=np.int64)
        self.running = False
        self.err = False
        self.inbuf = bytearray()
        self.mic_n = 0
        self.lock = threading.Lock()
        self.timeout = 0.02

    # serial-port interface
    @property
    def in_waiting(self):
        with self.lock:
            self._generate()
            return len(self.out)

    def read(self, n=1):
        deadline = time.monotonic() + self.timeout
        while True:
            with self.lock:
                self._generate()
                if self.out:
                    data = bytes(self.out[:n])
                    del self.out[:n]
                    return data
            if time.monotonic() >= deadline:
                return b""
            time.sleep(0.002)

    def write(self, data):
        with self.lock:
            if not self.laptop:
                return len(data)
            self.inbuf += data
            b = np.frombuffer(bytes(self.inbuf), dtype=np.uint8)
            pos, vals = 0, []
            while len(b) - pos >= HOST_PKT:
                if b[pos] != HOST_SYNC:                   # hunt for the sync byte
                    pos += 1
                    continue
                m = (len(b) - pos) // HOST_PKT
                arr = b[pos:pos + HOST_PKT * m].reshape(m, HOST_PKT)
                bad = np.nonzero(arr[:, 0] != HOST_SYNC)[0]
                k = int(bad[0]) if len(bad) else m
                vals.append(_s16((arr[:k, 2].astype(np.int64) << 8) | arr[:k, 3]))
                pos += HOST_PKT * k
            del self.inbuf[:pos]
            if vals:
                v = np.concatenate(vals)
                room = self.FIFO - len(self.fifo)
                if len(v) > room:
                    self.err = True                        # overflow: the extra samples are dropped
                self.fifo = np.concatenate([self.fifo, v[:max(room, 0)]])
            return len(data)

    def close(self):
        pass

    def set_switches(self, laptop=None, set_sel=None, bypass=None):
        with self.lock:
            if laptop is not None and laptop != self.laptop:
                self.laptop = laptop
                self.fifo = np.zeros(0, dtype=np.int64)
                self.running = False
                self.inbuf.clear()
            if set_sel is not None:
                self.set_sel = set_sel
            if bypass is not None:
                self.bypass = bypass

    # the board
    def _mic(self, n):
        t = (self.mic_n + np.arange(n)) / FS
        self.mic_n += n
        env = 0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t)
        x = env * (0.12 * np.sin(2 * np.pi * 440 * t) + 0.06 * np.sin(2 * np.pi * 1500 * t)
                   + 0.05 * np.sin(2 * np.pi * 3100 * t) + 0.04 * np.sin(2 * np.pi * 6200 * t)
                   + 0.04 * np.sin(2 * np.pi * 11000 * t))
        x = x + np.random.default_rng(self.mic_n).normal(0, 0.01, n)
        return np.clip(np.round(x * 32767), -32768, 32767).astype(np.int64)

    def _generate(self):
        """Make the packets that are due. At most 10 ms per call, so the laptop's
        pacing gets to answer in between, as it would with the real board; if the
        reader falls more than 0.5 s behind (a stalled program), the model skips
        ahead instead of bursting (the real board's bytes would be lost then)."""
        if self.t0 is None:
            self.t0 = time.monotonic()                    # the board 'starts' at the first read
        if self.realtime:
            due = int((time.monotonic() - self.t0) * FS) + self.skipped
            if due - self.frames > FS // 2:
                self.skipped += self.frames + FS // 100 - due
                due = self.frames + FS // 100
        else:
            due = self.frames + 4800
        n = min(due - self.frames, FS // 100)
        if n <= 0:
            return
        popped = np.zeros(n, dtype=bool)
        err = np.zeros(n, dtype=bool)
        err[0] = self.err                                 # an overflow since the last packet
        self.err = False
        if self.laptop:
            x = np.zeros(n, dtype=np.int64)
            if not self.running and len(self.fifo) >= self.START:
                self.running = True
            if self.running:                              # the FIFO cannot grow during this call
                k = min(n, len(self.fifo))
                x[:k], popped[:k] = self.fifo[:k], True
                self.fifo = self.fifo[k:]
                if k < n:                                 # ran dry: flagged in that frame's packet
                    self.running = False
                    err[k] = True
        else:
            x = self._mic(n)
        y, _ = self.filt.process(x, self.set_sel, self.bypass)
        data = bytearray(board_packets(x, y, self.set_sel, self.bypass, self.laptop, err, popped, self.seq))
        self.seq = (self.seq + n) % SEQ_MOD
        if self.error_rate:
            for _ in range(np.random.default_rng(self.frames).poisson(self.error_rate * n)):
                k = self.rng.randrange(n)
                if self.rng.random() < 0.5:
                    data[k * BOARD_PKT + 5] ^= 1            # a wrong output sample
                else:
                    del data[k * BOARD_PKT:k * BOARD_PKT + 3]   # lost bytes
                    break
        self.out += data
        self.frames += n


class ReplaySerial:
    """Plays back a capture of the board's bytes (Link capture= or the system test's
    uart_capture.bin) at the board's real rate, or as fast as possible."""

    def __init__(self, path, realtime=True, loop=False):
        self.data = Path(path).read_bytes()
        self.realtime, self.loop = realtime, loop
        self.pos = 0
        self.t0 = time.monotonic()
        self.bytes_per_s = FS * BOARD_PKT
        self.timeout = 0.02

    @property
    def in_waiting(self):
        return max(0, self._due() - self.pos)

    def _due(self):
        if not self.realtime:
            return len(self.data) if not self.loop else self.pos + 65536
        return int((time.monotonic() - self.t0) * self.bytes_per_s)

    def read(self, n=1):
        deadline = time.monotonic() + self.timeout
        while True:
            due = self._due()
            if self.loop and self.pos >= len(self.data):
                self.t0 = time.monotonic()
                self.pos = 0
                due = self._due()
            take = min(n, max(0, min(due, len(self.data)) - self.pos))
            if take:
                d = self.data[self.pos:self.pos + take]
                self.pos += take
                return d
            if time.monotonic() >= deadline:
                return b""
            time.sleep(0.002)

    @property
    def finished(self):
        return not self.loop and self.pos >= len(self.data)

    def write(self, data):
        return len(data)

    def close(self):
        pass
