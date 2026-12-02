#!/usr/bin/env python3
"""Self-checking tests for the FIR cores (rtl/fir_serial.v, rtl/fir_sym.v, rtl/fir_axis.v).

Each test writes a stimulus file, runs sim/tb_fir.v in a Verilog simulator, and
compares every output sample bit for bit against an integer model of the
arithmetic (np.convolve on int64, rounding half up, saturation to 16 bits).
The testbench also checks protocol rules and logs any violation.

Examples (run from anywhere):
    python sim/check_sim.py                          # fir_serial, all tests
    python sim/check_sim.py --core sym --nch 2
    python sim/check_sim.py --core axis --nch 2
    python sim/check_sim.py --quick                  # shorter random tests
    python sim/check_sim.py --netlist vivado/build/serial/fir_serial_funcsim.v

Exit status is 0 only if every test passes.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
RTL, COEFFS, SIM = REPO / "rtl", REPO / "coeffs", REPO / "sim"
FS = 48_000


def build_root():
    """Where simulations run. Override with FIR_BUILD_DIR. Folders synced by OneDrive
    lock the simulator's temporary files, so a OneDrive repo builds in the temp folder."""
    if os.environ.get("FIR_BUILD_DIR"):
        return Path(os.environ["FIR_BUILD_DIR"]) / "sim"
    if "onedrive" in str(REPO).lower():
        return Path(tempfile.gettempdir()) / "bu-ec551-fir-build" / "sim"
    return SIM / "build"


# --------------------------------------------------------------------------- simulators

def find_vivado_bin():
    """Folder holding xvlog/xelab/xsim: PATH first, then the usual install folders."""
    exe = shutil.which("xvlog") or shutil.which("xvlog.bat")
    if exe:
        return Path(exe).parent
    roots = [Path("C:/AMDDesignTools"), Path("C:/Xilinx"), Path("/tools/Xilinx"),
             Path("/opt/Xilinx"), Path("/opt/AMD")]
    hits = []
    for root in roots:
        if root.is_dir():
            hits += [p.parent for p in root.glob("**/Vivado/bin/xvlog*") if p.suffix in ("", ".bat")]
            hits += [p.parent for p in root.glob("Vivado/*/bin/xvlog*") if p.suffix in ("", ".bat")]
    return sorted(set(hits))[-1] if hits else None


def tool(bin_dir, name):
    for cand in (bin_dir / (name + ".bat"), bin_dir / name):
        if cand.exists():
            return str(cand)
    return name


def rel(path, start):
    """Path for an xsim -f options file: forward slashes, quoted if it has spaces."""
    p = str(Path(path).resolve()).replace("\\", "/")
    return f'"{p}"' if " " in p else p


class Xsim:
    """Vivado simulator. Options go through -f files: on Windows the .bat launchers
    pass arguments through cmd.exe, which splits NAME=VALUE at the '='."""
    name = "xsim"

    def __init__(self, bin_dir):
        self.bin = bin_dir

    def compile(self, build, sources, defines, netlist, top="tb_fir", incdirs=(COEFFS,)):
        opts = [f"-i {rel(d, build)}" for d in incdirs] + [f"-d {d}" for d in defines]
        srcs = list(sources)
        if netlist:
            srcs.append(self.bin.parent / "data" / "verilog" / "src" / "glbl.v")
        opts += [rel(s, build) for s in srcs]
        (build / "xvlog.f").write_text("\n".join(opts) + "\n")
        run([tool(self.bin, "xvlog"), "--nolog", "-f", "xvlog.f"], build)
        tops = [top] + (["glbl", "-L unisims_ver"] if netlist else [])
        (build / "xelab.f").write_text("\n".join(["-s snap", "--debug off", "--timescale 1ns/1ps"]
                                                 + tops) + "\n")
        run([tool(self.bin, "xelab"), "--nolog", "-f", "xelab.f"], build)

    def simulate(self, build, plusargs):
        (build / "xsim.f").write_text("".join(f"-testplusarg {p}\n" for p in plusargs))
        run([tool(self.bin, "xsim"), "snap", "--nolog", "-R", "-f", "xsim.f"], build)


class Icarus:
    name = "iverilog"

    def compile(self, build, sources, defines, netlist, top="tb_fir", incdirs=(COEFFS,)):
        if netlist:
            sys.exit("error: --netlist needs xsim (the netlist uses Xilinx unisim primitives)")
        cmd = ["iverilog", "-g2005", "-s", top, "-o", "sim.vvp"]
        for d in incdirs:
            cmd += ["-I", str(d)]
        for d in defines:
            cmd += ["-D", d]
        run(cmd + [str(s) for s in sources], build)

    def simulate(self, build, plusargs):
        run(["vvp", "-n", "sim.vvp"] + ["+" + p for p in plusargs], build)


def run(cmd, cwd):
    r = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        print(r.stdout[-4000:])
        sys.exit(f"error: command failed ({r.returncode}): {' '.join(map(str, cmd[:3]))} ...")
    return r.stdout


def pick_simulator(choice):
    if choice in ("auto", "xsim"):
        b = find_vivado_bin()
        if b:
            return Xsim(b)
        if choice == "xsim":
            sys.exit("error: xsim not found (add Vivado's bin folder to PATH)")
    if shutil.which("iverilog"):
        return Icarus()
    sys.exit("error: no simulator found: install Vivado (xsim) or Icarus Verilog")


# --------------------------------------------------------------------------- model

def load_coefficients(p):
    words = [int(l, 16) for l in open(COEFFS / "fir_coeffs.mem") if l.strip()]
    words = [w - (1 << 16) if w >= (1 << 15) else w for w in words]
    n, stride = p["taps"], p["stride"]
    return [np.array(words[s * stride: s * stride + n], dtype=np.int64) for s in range(p["nsets"])]


def model(x, sets, H, cw, raw=False):
    """Bit-exact output of the cores: per-sample coefficient set, round half up, saturate.
    raw=True returns the full-precision sum instead (what FIR Compiler outputs)."""
    x = np.asarray(x, dtype=np.int64)
    sets = np.asarray(sets)
    acc = np.zeros(len(x), dtype=np.int64)
    for s in np.unique(sets):
        y = np.convolve(x, H[s])[:len(x)]
        acc[sets == s] = y[sets == s]
    if raw:
        return acc
    r = (acc + (1 << (cw - 2))) >> (cw - 1)
    return np.clip(r, -32768, 32767)


# --------------------------------------------------------------------------- stimulus

class Stim:
    def __init__(self):
        self.v, self.set, self.ch, self.drop, self.rst, self.gap = [], [], [], [], [], []

    def add(self, v, s=0, ch=0, drop=False, rst=False, gap=0):
        if not -32768 <= int(v) <= 32767:
            raise ValueError(f"stimulus sample {v} does not fit in 16 bits")
        self.v.append(int(v)); self.set.append(int(s)); self.ch.append(int(ch))
        self.drop.append(bool(drop)); self.rst.append(bool(rst)); self.gap.append(int(gap))

    def __len__(self):
        return len(self.v)

    def write(self, path):
        with open(path, "w", newline="\n") as f:
            for i in range(len(self)):
                w = ((self.v[i] & 0xFFFF) | (self.set[i] << 16) | (self.ch[i] << 18)
                     | (self.drop[i] << 20) | (self.rst[i] << 21) | (self.gap[i] << 32))
                f.write(f"{w:016x}\n")


def interleaved(st, per_ch_values, per_ch_sets, gap=0):
    """Add samples round-robin over channels; returns the stim index of each (ch, n)."""
    pos = {}
    for n in range(len(per_ch_values[0])):
        for c in range(len(per_ch_values)):
            pos[(c, n)] = len(st)
            st.add(per_ch_values[c][n], per_ch_sets[c][n], c, gap=gap)
    return pos


# --------------------------------------------------------------------------- log + checks

def parse_log(path):
    acc, outs, resets, ovr, errors = [], [], [], [], []
    for line in open(path):
        t = line.split()
        if not t:
            continue
        if t[0] == "A":
            acc.append((int(t[1]), int(t[2])))
        elif t[0] == "O":
            outs.append((int(t[1]), int(t[2]), int(t[3])))
        elif t[0] == "R":
            resets.append(int(t[1]))
        elif t[0] == "V":
            ovr.append(int(t[1]))
        elif t[0] == "ERROR":
            errors.append(line.strip())
    return acc, outs, resets, ovr, errors


def expected_outputs(st, acc, resets, H, cw, nch):
    """Expected (value, ch) per accepted sample, in acceptance order."""
    seg_of = lambda cyc: sum(1 for r in resets if r <= cyc)
    streams = {}
    order = []
    for idx, cyc in acc:
        key = (seg_of(cyc), st.ch[idx] if nch > 1 else 0)
        streams.setdefault(key, []).append(idx)
        order.append((key, len(streams[key]) - 1))
    ys = {k: model([st.v[i] for i in ids], [st.set[i] for i in ids], H, cw)
          for k, ids in streams.items()}
    return [(int(ys[k][j]), k[1]) for k, j in order]


class Result:
    def __init__(self, name):
        self.name, self.fails, self.info = name, [], []

    def check(self, ok, msg):
        if not ok:
            self.fails.append(msg)
        return ok


def common_checks(res, st, log, H, cw, nch, latency_fixed=True):
    acc, outs, resets, ovr, errors = log
    for e in errors[:5]:
        res.check(False, e)
    exp = expected_outputs(st, acc, resets, H, cw, nch)
    res.check(len(outs) == len(acc), f"{len(acc)} samples accepted but {len(outs)} results")
    got = [(v, c if nch > 1 else 0) for v, c, _ in outs]
    bad = sum(1 for a, b in zip(got, exp) if a != b)
    res.check(bad == 0, f"{bad} of {min(len(got), len(exp))} results differ from the model")
    res.info.append(f"{len(outs)} results, {bad} mismatches")
    lats = [o[2] - a[1] for a, o in zip(acc, outs)]
    if lats and latency_fixed:
        res.check(min(lats) == max(lats), f"latency varies: {min(lats)}..{max(lats)} clocks")
        res.latency = lats[0]
    spacing = [b[1] - a[1] for a, b in zip(acc, acc[1:])]
    res.min_spacing = min(spacing) if spacing else None
    return exp, outs


def tone_level(seg, f):
    n = np.arange(len(seg))
    c = np.exp(-2j * np.pi * f * n / FS)
    return 20 * np.log10(2 * abs(np.dot(seg / 32768, c)) / len(seg) / 0.3 + 1e-12)


# --------------------------------------------------------------------------- tests

def build_tests(p, H, args, rng):
    """Yield (name, Stim, plusargs, checker)."""
    N, nch, axis = p["taps"], args.nch, args.core == "axis"
    cw = p["coef_bits"]
    chans = range(nch)

    # 1. impulse: -32768 then zeros, every set: the result must be exactly -h
    st = Stim()
    marks = []
    for s in range(4):
        pos = interleaved(st, [[-32768] + [0] * (N + 4)] * nch, [[s] * (N + 5)] * nch)
        marks.append((s, pos))

    def chk_impulse(res, st, log):
        exp, outs = common_checks(res, st, log, H, cw, nch)
        by_idx = {a[0]: o[0] for a, o in zip(log[0], outs)}
        for s, pos in marks:
            for c in chans:
                got = np.array([by_idx.get(pos[(c, k)], 99999) for k in range(N)])
                res.check(np.array_equal(got, -H[s]), f"set {s} ch {c}: impulse response is not -h")
        res.info.append("impulse response = -h for every set" + (" and channel" if nch > 1 else ""))
    yield "impulse", st, [], chk_impulse

    # 2. tones: 500 Hz + 3 kHz + 10 kHz at 0.3, full-scale square burst; each set in turn
    t = np.arange(1200) / FS
    x = 0.3 * (np.sin(2 * np.pi * 500 * t) + np.sin(2 * np.pi * 3000 * t) + np.sin(2 * np.pi * 10000 * t))
    x = np.round(x * 32767).astype(int)
    x[900:1000] = np.where((np.arange(100) // 12) % 2, 32767, -32768)
    st = Stim()
    blocks = [(s, interleaved(st, [x] * nch, [[s] * 1200] * nch)) for s in range(4)]

    def chk_tones(res, st, log):
        exp, outs = common_checks(res, st, log, H, cw, nch)
        by_idx = {a[0]: o[0] for a, o in zip(log[0], outs)}
        df = p["transition_hz"]
        for s, pos in blocks:
            fc = p["cutoffs"][s]
            seg = np.array([by_idx.get(pos[(0, k)], 0) for k in range(400, 880)])
            lv = {f: tone_level(seg, f) for f in (500, 3000, 10000)}
            for f, l in lv.items():
                if f <= fc - df / 2:
                    res.check(abs(l) <= 0.1, f"set {s}: {f} Hz passband tone at {l:+.2f} dB")
                elif f >= fc + df / 2:
                    res.check(l <= -60, f"set {s}: {f} Hz stopband tone only {l:+.1f} dB")
            res.info.append(f"{fc} Hz: " + ", ".join(f"{f/1000:g} kHz {l:+.1f} dB" for f, l in lv.items()))
    yield "tones", st, [], chk_tones

    # 3. random full-scale samples, random coefficient set per sample, random gaps
    nr = 3000 if args.quick else (100_000 if args.long else 20_000)
    nper = nr // nch
    st = Stim()
    vals = [rng.integers(-32768, 32768, nper) for _ in chans]
    sets = [rng.integers(0, 4, nper) for _ in chans]
    interleaved(st, vals, sets)
    for i in range(len(st)):
        st.gap[i] = int(rng.choice([0, 0, 0, 0, 1, 2, 7]))

    def chk_random(res, st, log):
        common_checks(res, st, log, H, cw, nch)
        res.info.append(f"{len(st)} samples, set changes every sample")
    yield "random", st, [], chk_random

    # 4. worst-case gain: x[n0-k] = sign(h[k]) * full scale, both polarities
    st = Stim()
    for s in range(4):
        sg = np.sign(H[s][::-1]).astype(int)
        neg = np.where(sg > 0, -32768, np.where(sg < 0, 32767, 0))   # stays within int16
        seq = list(sg * 32767) + list(neg) + [0] * N
        interleaved(st, [seq] * nch, [[s] * len(seq)] * nch)

    def chk_worst(res, st, log):
        exp, outs = common_checks(res, st, log, H, cw, nch)
        vals = [v for v, _ in exp]
        res.check(32767 in vals and -32768 in vals, "worst-case input did not reach saturation")
        res.info.append(f"peaks at {max(vals)} / {min(vals)} (saturated); sum|h| up to "
                        f"{max(np.abs(h).sum() for h in H) / 32768:.2f} x full scale")
    yield "worst_case", st, [], chk_worst

    # 5. crosstalk (multi-channel): channel 0 full-scale random, the others silent
    if nch > 1:
        st = Stim()
        n = 1500
        interleaved(st, [rng.integers(-32768, 32768, n)] + [np.zeros(n, int)] * (nch - 1),
                    [rng.integers(0, 4, n)] * nch)

        def chk_xtalk(res, st, log):
            exp, outs = common_checks(res, st, log, H, cw, nch)
            silent = [v for v, c, _ in outs if c != 0]
            res.check(silent and all(v == 0 for v in silent), "a silent channel produced output")
            res.info.append(f"{len(silent)} results on silent channels, all exactly 0")
        yield "crosstalk", st, [], chk_xtalk

    # 6. overrun (not AXIS): every 40th sample is followed by one sent while busy
    if not axis:
        st = Stim()
        drops = 0
        for i in range(600):
            st.add(rng.integers(-32768, 32768), rng.integers(0, 4), i % nch)
            if i % 40 == 39:
                st.add(12345, 0, i % nch, drop=True)
                drops += 1

        def chk_overrun(res, st, log):
            common_checks(res, st, log, H, cw, nch)
            accepted = {a[0] for a in log[0]}
            dropped = [i for i in range(len(st)) if st.drop[i]]
            res.check(not any(i in accepted for i in dropped), "a sample sent while busy was accepted")
            res.check(len(log[3]) == 1, f"overrun rose {len(log[3])} times (expected once)")
            res.info.append(f"{drops} samples dropped while busy, overrun set, other results exact")
        yield "overrun", st, [], chk_overrun

    # 7. reset mid-stream: results after each reset must match a fresh filter
    st = Stim()
    for i in range(1500):
        st.add(rng.integers(-32768, 32768), rng.integers(0, 4), i % nch, rst=(i in (500, 1000)))
        if not axis and i == 100:
            st.add(1, 0, 0, drop=True)

    def chk_reset(res, st, log):
        common_checks(res, st, log, H, cw, nch)
        res.check(len(log[2]) == 2, f"{len(log[2])} resets logged (expected 2)")
        if not axis:
            res.check(len(log[3]) == 1 and log[3][0] < log[2][0],
                      "overrun did not rise once before the first reset (and stay clear after)")
        res.info.append("2 resets; results after each reset match a filter starting from zero")
    yield "reset", st, [], chk_reset

    # 8. AXI4-Stream backpressure: random stalls on both input and output
    if axis:
        st = Stim()
        n = 2000 // nch
        interleaved(st, [rng.integers(-32768, 32768, n) for _ in chans],
                    [rng.integers(0, 4, n) for _ in chans])

        def chk_bp(res, st, log):
            common_checks(res, st, log, H, cw, nch, latency_fixed=False)
            res.check(not log[3], "overrun set under backpressure")
            res.info.append(f"{len(st)} samples with 30% random stalls on tvalid and tready")
        yield "backpressure", st, ["BP=30"], chk_bp


# --------------------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]))
    ap.add_argument("--sim", choices=["auto", "xsim", "iverilog"], default="auto")
    ap.add_argument("--core", choices=["serial", "sym", "axis"], default="serial")
    ap.add_argument("--nch", type=int, default=None,
                    help="channels for sym/axis (default 1 for sym, 2 for axis)")
    ap.add_argument("--netlist", type=Path, help="post-synthesis netlist (write_verilog -mode funcsim)")
    ap.add_argument("--quick", action="store_true", help="3k random samples instead of 20k")
    ap.add_argument("--long", action="store_true", help="100k random samples")
    ap.add_argument("--tests", nargs="+", help="run only these tests")
    ap.add_argument("--seed", type=int, default=551)
    ap.add_argument("--rtl-dir", type=Path, default=RTL,
                    help="folder with the core sources (default rtl/; e.g. a mutated copy)")
    args = ap.parse_args(argv)
    if args.nch is None:
        args.nch = 2 if args.core == "axis" else 1
    if args.core == "serial" and args.nch != 1:
        sys.exit("error: fir_serial is single-channel (use --core sym or axis for --nch > 1)")
    if not 1 <= args.nch <= 4:
        sys.exit("error: --nch must be 1 to 4 (the testbench channel field is 2 bits)")

    p = json.load(open(COEFFS / "fir_params.json"))
    H = load_coefficients(p)
    sim = pick_simulator(args.sim)
    tag = f"{args.core}_nch{args.nch}" + ("_netlist" if args.netlist else "")         + ("" if args.rtl_dir == RTL else "_" + args.rtl_dir.name)
    build = build_root() / tag
    build.mkdir(parents=True, exist_ok=True)
    for f in COEFFS.glob("*.mem"):
        shutil.copy(f, build / f.name)

    rtl = {"serial": ["fir_serial.v"], "sym": ["fir_sym.v"], "axis": ["fir_sym.v", "fir_axis.v"]}
    defines = [f"TB_NCH={args.nch}"]
    defines += {"serial": [], "sym": ["CORE_SYM"], "axis": ["CORE_AXIS"]}[args.core]
    if args.netlist:
        defines.append("NETLIST")
        sources = [args.netlist.resolve()]
    else:
        sources = [args.rtl_dir / f for f in rtl[args.core]]
    print(f"core={args.core} nch={args.nch} taps={p['taps']} simulator={sim.name}"
          + (f" netlist={args.netlist}" if args.netlist else ""))
    print(f"build folder: {build}")
    t0 = time.time()
    sim.compile(build, sources + [SIM / "tb_fir.v"], defines, bool(args.netlist))

    rng = np.random.default_rng(args.seed)
    results = []
    for name, st, plus, checker in build_tests(p, H, args, rng):
        if args.tests and name not in args.tests:
            continue
        st.write(build / "stim.mem")
        logf = f"log_{name}.txt"
        t1 = time.time()
        sim.simulate(build, [f"NSAMP={len(st)}", f"OUT={logf}"] + plus)
        res = Result(name)
        res.latency = res.min_spacing = None
        checker(res, st, parse_log(build / logf))
        res.secs = time.time() - t1
        results.append(res)
        status = "PASS" if not res.fails else "FAIL"
        print(f"  {status}  {name:<13} {'; '.join(res.info)}  ({res.secs:.0f} s)")
        for f in res.fails[:6]:
            print(f"        - {f}")

    lat = sorted({r.latency for r in results if r.latency is not None})
    spc = [r.min_spacing for r in results if r.min_spacing is not None]
    if lat:
        print(f"latency, accepted sample to result: {', '.join(map(str, lat))} clocks")
    if spc:
        print(f"fastest sample rate seen: one sample every {min(spc)} clocks")
    nfail = sum(1 for r in results if r.fails)
    print(f"{len(results) - nfail}/{len(results)} tests passed in {time.time() - t0:.0f} s")
    print("PASS" if nfail == 0 and results else "FAIL")
    return 0 if nfail == 0 and results else 1


if __name__ == "__main__":
    sys.exit(main())
