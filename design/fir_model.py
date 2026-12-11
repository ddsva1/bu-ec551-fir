"""Bit-exact model of the FIR cores, shared by the tests (sim/) and the laptop tools (host/).

The cores compute, for each input sample, the full-precision sum of products
over the selected coefficient set, add 2^(cw-2) (round half up), shift right by
cw-1 and saturate to 16 bits. model() does the same on whole arrays with int64
np.convolve; FirStream does it block by block for a live stream.
"""
import json
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
COEFFS = REPO / "coeffs"


def load_params(coeff_dir=COEFFS):
    """Filter parameters written by design/fir_design.py (taps, cutoffs, coef_bits, ...)."""
    return json.load(open(Path(coeff_dir) / "fir_params.json"))


def load_coefficients(p, coeff_dir=COEFFS):
    """The coefficient sets as int64 arrays, read from fir_coeffs.mem (what the RTL uses)."""
    words = [int(l, 16) for l in open(Path(coeff_dir) / "fir_coeffs.mem") if l.strip()]
    words = [w - (1 << 16) if w >= (1 << 15) else w for w in words]
    n, stride = p["taps"], p["stride"]
    return [np.array(words[s * stride: s * stride + n], dtype=np.int64) for s in range(p["nsets"])]


def model(x, sets, H, cw, raw=False):
    """Bit-exact output of the cores: per-sample coefficient set, round half up, saturate.
    raw=True returns the full-precision sum instead (what FIR Compiler outputs)."""
    x = np.asarray(x, dtype=np.int64)
    sets = np.broadcast_to(np.asarray(sets), x.shape)
    acc = np.zeros(len(x), dtype=np.int64)
    for s in np.unique(sets):
        y = np.convolve(x, H[s])[:len(x)]
        acc[sets == s] = y[sets == s]
    if raw:
        return acc
    r = (acc + (1 << (cw - 2))) >> (cw - 1)
    return np.clip(r, -32768, 32767)


class FirStream:
    """Expected output for a live stream, block by block.

    process() returns the expected y for each new x, plus a mask of which
    results can be checked: after start() or a gap the filter's history is
    unknown, so the first taps-1 results are not checkable. Bypass samples
    expect y = x and are always checkable.
    """

    def __init__(self, H, cw):
        self.H, self.cw = H, cw
        self.n = len(H[0])
        self.start()

    def start(self):
        """Forget the history (after a reset, a dropped packet or a source change)."""
        self.hist = np.zeros(0, dtype=np.int64)
        self.known = 0                     # consecutive samples seen since start()

    def process(self, x, sets, bypass=None):
        x = np.asarray(x, dtype=np.int64)
        sets = np.broadcast_to(np.asarray(sets), x.shape)
        xs = np.concatenate([self.hist, x])
        full_sets = np.concatenate([np.zeros(len(self.hist), dtype=int), sets])
        y = model(xs, full_sets, self.H, self.cw)[len(self.hist):]
        idx = self.known + np.arange(len(x))
        ok = idx >= self.n - 1
        if bypass is not None:
            bypass = np.broadcast_to(np.asarray(bypass, dtype=bool), x.shape)
            y = np.where(bypass, x, y)
            ok = ok | bypass
        self.known += len(x)
        self.hist = xs[-(self.n - 1):]
        return y, ok
