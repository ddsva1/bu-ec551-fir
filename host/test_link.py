#!/usr/bin/env python3
"""Tests for the laptop side of the board link (host/fir_link.py and the tools on it).

    python host/test_link.py [--capture FILE] [--skip-gui]

  parser        packets from a byte stream fed in random pieces, with junk in
                front, sync-like bytes (0xA_) inside the data, lost bytes and lost packets
  host packets  laptop -> board packets decode back to the samples (model board)
  pacer         keeps (sent - taken) at its target; restarts with each laptop session
  streaming     the block-by-block model equals the batch model, across set changes
  checker       a wrong output is counted; after lost packets the filter history
                is unknown, so those outputs are not checked
  replay        the system test's capture of the RTL's UART bytes (sim/check_top.py)
                goes through the parser and checker: 0 mismatches, 0 lost
  run_file      a WAV file through the model board: bit-exact, saved output equals
                the batch model of the file
  dashboard     dashboard.py --selftest (offscreen)

Exit status is 0 only if everything passes (skipped tests are listed).
"""
import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fir_link as fl                       # noqa: E402
from fir_model import model                 # noqa: E402  (fir_link put design/ on the path)

RNG = np.random.default_rng(5)
P = fl.load_params()
H = fl.load_coefficients(P)
CW = P["coef_bits"]


class Skip(Exception):
    pass


def feed_in_pieces(parser, data, rng=RNG):
    out, i = [], 0
    while i < len(data):
        k = int(rng.integers(1, 200))
        b = parser.feed(data[i:i + k])
        if b is not None:
            out.append(b)
        i += k
    return fl.Block.concat(out)


def test_parser():
    n = 3000
    x = RNG.integers(-32768, 32768, n)
    x[100:120] = 0xA5A5 - 65536                 # sync bytes inside the data
    y = RNG.integers(-32768, 32768, n)
    y[200:260] = -23131                         # 0xA5A5 as well
    st_set = np.repeat([0, 1, 2, 3], n // 4)
    data = fl.board_packets(x, y, st_set, bypass=False, laptop=True, popped=True)
    junk = bytes(RNG.integers(0, 256, 37).astype(np.uint8)) + b"\xa5\x00\xa5"
    p = fl.Parser()
    nxt = fl.board_packets([0], [0], seq0=n)[:2]   # the start of the next packet releases the last one
    blk = feed_in_pieces(p, junk + data + nxt)
    assert len(blk) >= n - fl.LOCK_PACKETS and p.lost == 0 and p.resyncs == 0, (len(blk), p.lost, p.resyncs)
    k = n - len(blk)                            # packets before the lock (at most a few)
    assert np.array_equal(blk.x, x[k:]) and np.array_equal(blk.y, y[k:]) and np.array_equal(blk.set, st_set[k:])
    assert blk.laptop.all() and blk.popped.all() and not blk.err.any()
    assert blk.gap[0] and not blk.gap[1:].any()

    # a lost packet (seq jumps): counted and marked; lost bytes: re-lock
    d = bytearray(data)
    del d[6 * 2500:6 * 2504]                    # four whole packets (24 bytes: a 2-bit
                                                # sequence number could not see this)
    del d[6 * 1000:6 * 1001]                    # one whole packet
    del d[6 * 2000 + 2:6 * 2000 + 5]            # three bytes
    p = fl.Parser()
    blk = feed_in_pieces(p, bytes(d) + nxt)
    # each run of whole lost packets: the one before it is dropped too (its successor could
    # not vouch for it); the 3 lost bytes: the damaged packet is dropped and the lock found again
    assert p.resyncs == 1 and p.dropped == 3, (p.lost, p.resyncs, p.dropped)
    # the damaged packet (it lost 3 bytes) is never decoded: every decoded packet is intact
    good = {(int(a), int(b_)) for a, b_ in zip(x, y)}
    assert all((int(a), int(b_)) in good for a, b_ in zip(blk.x, blk.y))
    assert blk.gap.sum() >= 4                   # start, after each lost run, after the re-lock

    return f"{len(blk)} packets; lost bytes caught, damaged packets dropped, never decoded"


def test_host_packets():
    b = fl.SimulatedBoard(laptop=True, realtime=False)
    s = RNG.integers(-32768, 32768, 3000)
    pk = fl.HostPacker()
    data = pk.pack(s[:1000]) + b"\x00\x13" + pk.pack(s[1000:])      # junk between packets
    for i in range(0, len(data), 333):
        b.write(data[i:i + 333])
    assert np.array_equal(b.fifo, s), len(b.fifo)
    return f"{len(b.fifo)} samples decoded (FIFO {b.FIFO})"


def test_pacer():
    pc = fl.Pacer(target=100)

    def blk(laptop, popped):
        n = len(popped)
        z = np.zeros(n, dtype=np.int64)
        return fl.Block(z, z, z, np.zeros(n, bool), np.full(n, laptop), np.zeros(n, bool),
                        np.array(popped, bool), np.zeros(n, bool))

    pc.update(blk(False, [0] * 5))
    assert pc.want() == 0
    pc.update(blk(True, [0] * 5))
    assert pc.want() == 100
    pc.sent += 100
    pc.update(blk(True, [1] * 30))
    assert pc.want() == 30
    pc.sent += 30
    pc.update(blk(False, [0] * 3))
    assert pc.want() == 0 and pc.sent == 0
    b = fl.Block.concat([blk(False, [0] * 2), blk(True, [0, 1, 1])])       # switched within a block
    pc.update(b)
    assert pc.active and pc.taken == 2 and pc.want() == 102

    # lost samples, both ways, are found by matching x against the samples sent
    pc = fl.Pacer(target=3000)
    pc.update(blk(True, [0]))
    sent = fl.SweepSource().read(3000)
    pc.record(sent)

    def echo(x):
        n = len(x)
        z = np.zeros(n, dtype=np.int64)
        return fl.Block(np.asarray(x, np.int64), z, z, np.zeros(n, bool), np.ones(n, bool),
                        np.zeros(n, bool), np.ones(n, bool), np.zeros(n, bool))
    pc.update(echo(sent[:500]))
    pc.update(echo(sent[777:1200]))          # 277 packets lost on the way back (277 % 64 = 21)
    pc.update(echo(sent[1250:1600]))         # 50 samples that never reached the board
    assert pc.taken == 1600 and pc.skipped == 327, (pc.taken, pc.skipped)
    return "target kept; restarts per laptop session; lost runs of 277 and 50 samples found by matching x"


def test_streaming():
    n = 5000
    x = RNG.integers(-32768, 32768, n)
    sets = np.repeat(RNG.integers(0, 4, 10), n // 10)
    want = model(x, sets, H, CW)
    fs = fl.FirStream(H, CW)
    got, i = [], 0
    while i < n:
        k = int(RNG.integers(1, 700))
        y, ok = fs.process(x[i:i + k], sets[i:i + k])
        got.append(y)
        i += k
    got = np.concatenate(got)
    assert np.array_equal(got[P["taps"] - 1:], want[P["taps"] - 1:])
    byp = np.zeros(n, bool)
    byp[1000:1500] = True
    fs = fl.FirStream(H, CW)
    y, ok = fs.process(x, sets, byp)
    assert np.array_equal(y[byp], x[byp]) and ok[byp].all()
    return f"{n} samples in random blocks, 10 set changes: equal to the batch model"


def test_checker():
    n = 2000
    x = RNG.integers(-20000, 20000, n)
    y = model(x, np.full(n, 1), H, CW)
    y[1500] += 1
    data = fl.board_packets(x, y, 1)
    c = fl.Checker()
    p = fl.Parser()
    c.process(p.feed(data))
    assert c.mismatches == 1 and c.last_mismatch[2] == y[1500], (c.mismatches, c.last_mismatch)
    # lost packets: the outputs right after are not checked (unknown history), none falsely flagged
    d = bytearray(fl.board_packets(x, model(x, np.full(n, 1), H, CW), 1))
    del d[6 * 800:6 * 801]
    c2, p2 = fl.Checker(), fl.Parser()
    c2.process(feed_in_pieces(p2, bytes(d)))
    assert c2.mismatches == 0 and c2.unchecked >= 2 * (P["taps"] - 1) - fl.LOCK_PACKETS
    return f"1 wrong output caught; after a lost packet {c2.unchecked} outputs not checked, 0 false alarms"


def find_capture(arg):
    if arg:
        return Path(arg)
    sys.path.insert(0, str(fl.REPO / "sim"))
    import check_sim as cs
    return cs.build_root() / "top" / "uart_capture.bin"


def test_replay(capture):
    if not capture.exists():
        raise Skip(f"no capture at {capture} (run python sim/check_top.py first)")
    ser = fl.ReplaySerial(capture, realtime=False)
    L = fl.Link(ser).start()
    t0 = time.monotonic()
    while not ser.finished and time.monotonic() - t0 < 30:
        time.sleep(0.05)
    time.sleep(0.2)
    L.close()
    c, p = L.checker, L.parser
    assert L.error is None, L.error
    # every packet but the last (which waits for a following sync byte that never comes)
    assert (p.packets + 1) * fl.BOARD_PKT == len(ser.data) and p.lost == 0 and p.resyncs == 0, (p.packets, p.lost)
    assert c.mismatches == 0 and c.checked > 1000, (c.checked, c.mismatches)
    return f"{capture.name}: {p.packets} packets from the RTL, {c.checked} checked, 0 mismatches, 0 lost"


def test_run_file():
    import run_file
    from scipy.io import wavfile
    with tempfile.TemporaryDirectory() as d:
        t = np.arange(int(22050 * 1.5)) / 22050
        a = np.stack([0.5 * np.sin(2 * np.pi * 700 * t), 0.2 * np.sin(2 * np.pi * 6000 * t)], 1)
        wavfile.write(Path(d) / "in.wav", 22050, (a * 32767).astype(np.int16))
        x = fl.read_wav_48k_mono(Path(d) / "in.wav")
        r = run_file.run(fl.SimulatedBoard(laptop=True, set_sel=1), x, progress=False)
    assert r["error"] is None and r["mismatches"] == 0 and r["same_input"] and not r["board_errors"], \
        {k: v for k, v in r.items() if k != "output"}
    pad = np.concatenate([x, np.zeros(P["taps"] - 1, dtype=np.int64)])
    want = model(pad, np.full(len(pad), 1), H, CW)
    assert np.array_equal(r["output"], want)
    return f"{len(x)} samples (22.05 kHz stereo file): bit-exact; output equals the batch model"


def test_dashboard():
    try:
        import PyQt6  # noqa: F401
        import pyqtgraph  # noqa: F401
    except ImportError:
        raise Skip("PyQt6 / pyqtgraph not installed (pip install -r host/requirements.txt)")
    r = subprocess.run([sys.executable, str(HERE / "dashboard.py"), "--selftest"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    return r.stdout.strip().splitlines()[-2][:110]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--capture", help="UART capture to replay (default: the system test's)")
    ap.add_argument("--skip-gui", action="store_true", help="skip the dashboard self-test")
    a = ap.parse_args(argv)
    tests = [("parser", test_parser), ("host packets", test_host_packets), ("pacer", test_pacer),
             ("streaming", test_streaming), ("checker", test_checker),
             ("replay", lambda: test_replay(find_capture(a.capture))), ("run_file", test_run_file)]
    if not a.skip_gui:
        tests.append(("dashboard", test_dashboard))
    fails = skips = 0
    for name, fn in tests:
        t0 = time.time()
        try:
            msg = fn()
            print(f"  PASS  {name:13s} {msg}  ({time.time() - t0:.1f} s)")
        except Skip as e:
            skips += 1
            print(f"  SKIP  {name:13s} {e}")
        except Exception as e:                       # AssertionError and anything else
            fails += 1
            print(f"  FAIL  {name:13s} {type(e).__name__}: {e}")
    print(("PASS" if not fails else "FAIL") + (f" ({skips} skipped)" if skips else ""))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
