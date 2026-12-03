#!/usr/bin/env python3
"""Run a WAV file through the FIR filter board and check the result bit for bit.

Set SW3 up (laptop source) and pick the cutoff with SW2:SW1 (or bypass, SW0).
The file is sent over the USB-UART at the board's pace (any rate or channel
count: it is converted to 48 kHz mono, 16-bit), and every output sample the
board sends back is compared with the bit-exact Python model. The filtered
audio is saved as a WAV file.

    python host/run_file.py --port COM5 song.wav [-o out.wav]
    python host/run_file.py --simulate song.wav            (no board: a model of it)

Prints a summary and exits 1 if any output differs from the model, a sample
was lost, the board flagged an error, or the board was not in laptop mode.
"""
import argparse
import sys
import threading
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fir_link as fl  # noqa: E402


class PaddedSource:
    """The file, then enough silence for the filter's tail to come out."""

    def __init__(self, samples, tail):
        self.data = np.concatenate([samples, np.zeros(tail, dtype=np.int64)])
        self.pos = 0

    def read(self, n):
        out = self.data[self.pos:self.pos + n]
        self.pos += len(out)
        return out

    @property
    def done(self):
        return self.pos >= len(self.data)


def run(port, samples, timeout_extra=5.0, progress=True):
    """Send samples through the board on `port`. Returns a dict of results."""
    p = fl.load_params()
    tail = p["taps"] - 1
    src = PaddedSource(samples, tail)
    blocks = []
    lock = threading.Lock()

    def on_block(blk, exp, ok):
        with lock:
            blocks.append((blk, exp, ok))

    link = fl.Link(port, source=None, on_block=on_block).start()
    res = {"error": None}
    t0 = time.monotonic()
    try:
        # wait for the board to report laptop mode before sending anything
        while time.monotonic() - t0 < 3.0:
            with lock:
                seen = _concat(blocks)
            if seen is not None and seen.laptop[-1]:
                break
            if link.error:
                raise link.error
            time.sleep(0.05)
        else:
            res["error"] = ("no packets from the board" if seen is None else
                            "the board is not in laptop mode: set SW3 up")
            return res
        link.source = src
        deadline = time.monotonic() + len(src.data) / fl.FS + timeout_extra
        last_print = 0
        while True:
            if link.error:
                raise link.error
            taken = link.pacer.taken
            if src.done and link.pacer.active and taken >= link.pacer.sent:
                break
            if time.monotonic() > deadline:
                res["error"] = "timed out (the board stopped taking samples?)"
                break
            if progress and time.monotonic() - last_print > 0.5:
                last_print = time.monotonic()
                print(f"\r  {min(taken, len(samples)) / fl.FS:6.1f} s of {len(samples) / fl.FS:.1f} s",
                      end="", flush=True)
            time.sleep(0.02)
        time.sleep(0.05)                                    # the last packets
    finally:
        link.close()
        if progress:
            print()

    with lock:
        allb = _concat(blocks)
        exp = np.concatenate([b[1] for b in blocks]) if blocks else np.zeros(0)
        ok = np.concatenate([b[2] for b in blocks]) if blocks else np.zeros(0, bool)
    # only this run: the packets after the source was attached, up to the last sample taken
    pop_idx = np.nonzero(allb.popped & allb.laptop)[0]
    first_lap = int(np.argmax(allb.laptop))
    end = int(pop_idx[-1]) + 1 if len(pop_idx) else len(allb)
    sl = slice(first_lap, end)
    blk = allb.slice(first_lap, end)
    e, k = exp[sl], ok[sl]
    sent_x = src.data[:src.pos]
    got_x = blk.x[blk.popped]
    res.update(
        packets=len(blk), lost=link.parser.lost, resyncs=link.parser.resyncs,
        checked=int(k.sum()), mismatches=int(np.sum(k & (e != blk.y))),
        board_errors=int(blk.err.sum()),
        taken=len(got_x), sent=len(sent_x),
        same_input=len(got_x) == len(sent_x) and np.array_equal(got_x, sent_x),
        sets=sorted(set(blk.set[blk.popped].tolist())),
        bypass=sorted(set(blk.bypass[blk.popped].tolist())),
        output=blk.y[blk.popped],
    )
    return res


def _concat(blocks):
    return fl.Block.concat([b[0] for b in blocks])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("wav", type=Path)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--port", help="the board's serial port (COM5, /dev/ttyUSB1, ...)")
    g.add_argument("--simulate", action="store_true", help="use a model of the board")
    ap.add_argument("-o", "--out", type=Path, help="output WAV (default: <input>_filtered.wav)")
    ap.add_argument("--sim-set", type=int, default=2, help="--simulate: coefficient set (0-3)")
    ap.add_argument("--sim-error-rate", type=float, default=0.0,
                    help="--simulate: faults per frame, to see the checks catch them")
    a = ap.parse_args(argv)

    x = fl.read_wav_48k_mono(a.wav)
    out = a.out or a.wav.with_name(a.wav.stem + "_filtered.wav")
    print(f"{a.wav.name}: {len(x) / fl.FS:.1f} s at 48 kHz mono")
    if a.simulate:
        port = fl.SimulatedBoard(laptop=True, set_sel=a.sim_set, error_rate=a.sim_error_rate)
    else:
        try:
            port = fl.Link.open_serial(a.port)
        except Exception as e:
            print(f"cannot open {a.port}: {e}")
            return 1
    r = run(port, x)
    if r["error"] and "packets" not in r:
        print("error: " + r["error"])
        return 1

    cut = fl.load_params()["cutoffs"]
    setting = ("bypass" if r["bypass"] == [True] else
               ", ".join(f"{cut[s]} Hz low-pass" for s in r["sets"]))
    y = r["output"]
    fl.write_wav(out, y)
    print(f"  filter: {setting}" + (" (the switches moved during the run)" if len(r["sets"]) > 1 else ""))
    print(f"  samples: sent {r['sent']}, taken by the board {r['taken']}, "
          f"in order and complete: {'yes' if r['same_input'] else 'NO'}")
    print(f"  outputs checked against the model: {r['checked']}, differ: {r['mismatches']}")
    print(f"  link: {r['packets']} packets, lost {r['lost']}, re-locks {r['resyncs']}; "
          f"board error flags: {r['board_errors']}")
    print(f"  saved {len(y) / fl.FS:.1f} s (file + {len(y) - len(x)} samples of filter tail) to {out}")
    bad = r["error"] or r["mismatches"] or not r["same_input"] or r["lost"] or r["resyncs"] or r["board_errors"]
    if r["error"]:
        print("error: " + r["error"])
    print("FAIL" if bad else "PASS: the board's output is bit-exact")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
