#!/usr/bin/env python3
"""Whole-system test for rtl/top_basys3.v: Pmod I2S2 models in, D/A model out.

For each build (STEREO=1 and STEREO=0) the A/D model plays three tones per
channel (left 500 Hz + 3 kHz + 10 kHz, right 700 Hz + 5 kHz + 12 kHz, each at
0.3 of full scale) while the switches step through bypass, 8 kHz and 1 kHz.
For every phase the script checks, against the Python model:
  - the D/A words, bit for bit, and the latency in frames;
  - the tone levels at the D/A (passband within 0.1 dB, stopband below -60 dB);
  - the 7-segment display ("bYP " or the cutoff) and the decimal points;
  - the number of LEDs lit (within one LED of the output's peak level).
A short extra run uses the real MMCM model (100 MHz in) to check that the clock
locks, reset is released and audio flows.

    python sim/check_top.py               # both builds + MMCM run
    python sim/check_top.py --stereo 1    # one build only
    python sim/check_top.py --no-mmcm

Exit status is 0 only if everything passes.
"""
import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_sim as cs  # noqa: E402

REPO, RTL, SIM, COEFFS = cs.REPO, cs.RTL, cs.SIM, cs.COEFFS
FS = 48_000
LATENCY_FRAMES = 2
THRESH = [round(32767 * 10 ** (-3 * (15 - i) / 20)) for i in range(16)]
TONES = {"L": (500, 3000, 10000), "R": (700, 5000, 12000)}

SEG_CHARS = {0x40: "0", 0x79: "1", 0x24: "2", 0x30: "3", 0x19: "4", 0x12: "5", 0x02: "6",
             0x78: "7", 0x00: "8", 0x10: "9", 0x03: "b", 0x11: "Y", 0x0C: "P", 0x7F: " "}

RTL_FILES = ["top_basys3.v", "clock_gen.v", "i2s_codec.v", "debounce.v", "level_meter.v",
             "seg7_display.v", "fir_serial.v", "fir_sym.v", "fir_axis.v"]


def cutoff_text(v):
    if v < 10000:
        return f"{v:>4d}"
    return f"{(v + 50) // 100:>4d}"   # tenths of kHz; the decimal point is checked separately


def leds_for(peak):
    return sum(1 for t in THRESH if peak >= t)


def make_input(nframes, rng):
    t = np.arange(nframes) / FS
    x16 = {}
    for ch, fr in TONES.items():
        x = 0.3 * sum(np.sin(2 * np.pi * f * t) for f in fr)
        x16[ch] = np.round(x * 32767).astype(np.int64)
    # 24-bit words: the 16 bits the filter uses, plus random low bits it must ignore
    x24 = {ch: v * 256 + rng.integers(0, 256, nframes) for ch, v in x16.items()}
    return x16, x24


def run_build(sim, stereo, fast, p, H, frames_per_phase, rng):
    tag = f"top_stereo{stereo}" + ("" if fast else "_mmcm")
    build = cs.build_root() / tag
    build.mkdir(parents=True, exist_ok=True)
    for f in COEFFS.glob("*.mem"):
        shutil.copy(f, build / f.name)

    if fast:
        phases = [(0b001, frames_per_phase[0]), (0b110, frames_per_phase[1]), (0b000, frames_per_phase[2])]
    else:
        phases = [(0b001, 40)]
    nframes = sum(n for _, n in phases) + 50
    x16, x24 = make_input(nframes, rng)
    with open(build / "adc.mem", "w", newline="\n") as f:
        for i in range(nframes):
            f.write(f"{int(x24['L'][i]) & 0xFFFFFF:06x}\n{int(x24['R'][i]) & 0xFFFFFF:06x}\n")
    with open(build / "phases.mem", "w", newline="\n") as f:
        for sw, n in phases:
            f.write(f"{(n << 16) | sw:08x}\n")

    defines = [f"TB_STEREO={stereo}"] + (["SIM_FAST_CLK"] if fast else [])
    sources = [RTL / f for f in RTL_FILES] + sorted((SIM / "models").glob("*.v")) + [SIM / "tb_top.v"]
    sim.compile(build, sources, defines, netlist=not fast, top="tb_top")
    t0 = time.time()
    sim.simulate(build, [f"NPHASES={len(phases)}", "OUT=top_log.txt", f"ADC_FRAMES={nframes}"])
    secs = time.time() - t0

    log = [l.split() for l in open(build / "top_log.txt") if l.strip()]
    dac = np.array([[int(t) for t in l.split()[1:]] for l in open(build / "dac.txt") if l.startswith("F")],
                   dtype=np.int64)
    return phases, x16, x24, log, dac, secs


def check_build(stereo, fast, phases, x16, x24, log, dac, p, H, secs):
    fails, lines = [], []
    if not any(l[0] == "D" for l in log):
        return ["simulation did not finish"], lines
    starts = [int(l[3]) for l in log if l[0] == "P"]
    snaps = [l for l in log if l[0] == "S"]
    leds = [int(l[1], 16) for l in log if l[0] == "L"]
    if not fast:
        if not any(l[0] == "K" for l in log):
            fails.append("MMCM never locked")
        else:
            lines.append(f"MMCM locked after {[int(l[1]) for l in log if l[0] == 'K'][0]} clocks of 100 MHz")

    # What reaches the D/A: top 16 bits; the low 8 bits must be zero
    out = {"L": dac[:, 1] >> 8, "R": dac[:, 2] >> 8}
    if np.any(dac[:, 1:] & 0xFF):
        fails.append("D/A words have non-zero low bits")
    if stereo:
        src = {"L": x16_from24(x24["L"]), "R": x16_from24(x24["R"])}
    else:
        mono = (x24["L"] + x24["R"]) >> 9          # (L + R) / 2, top 16 bits of 24
        src = {"L": mono, "R": mono}

    for i, ((sw, n), start) in enumerate(zip(phases, starts)):
        end = min(start + n, len(dac))
        lo = start + 10                             # let the switch change settle
        bypass = sw & 1
        s = (sw >> 1) & 3
        name = "bypass" if bypass else f"{p['cutoffs'][s]} Hz"
        exp = {ch: (src[ch] if bypass else cs.model(src[ch], [s] * len(src[ch]), H, p["coef_bits"]))
               for ch in "LR"}
        # latency: the frame offset that makes every word match
        best = None
        for d in range(0, 8):
            k = np.arange(lo, end)
            k = k[k - d >= 0]
            mism = sum(int(np.sum(out[ch][k] != exp[ch][k - d])) for ch in "LR")
            if best is None or mism < best[1]:
                best = (d, mism, len(k))
        d, mism, cnt = best
        if mism:
            fails.append(f"phase {name}: {mism} of {2 * cnt} D/A words differ from the model")
        if d != LATENCY_FRAMES:
            fails.append(f"phase {name}: latency {d} frames (expected {LATENCY_FRAMES})")

        # display
        if i < len(snaps):
            sn = snaps[i]
            text = "".join(SEG_CHARS.get(int(h, 16), "?") for h in sn[1:5])
            want = "bYP " if bypass else cutoff_text(p["cutoffs"][s])
            dps = sn[5]
            want_dps = "1111" if bypass or p["cutoffs"][s] < 10000 else "1101"
            if text != want or dps != want_dps:
                fails.append(f"phase {name}: display '{text}' dp {dps}, expected '{want}' dp {want_dps}")
        else:
            text = "?"
            fails.append(f"phase {name}: no display snapshot")

        # LEDs: within one LED of the peak level at the end of the phase
        k = np.arange(max(lo, end - 256), end)
        peak = int(max(np.max(np.abs(out[ch][k])) for ch in "LR")) if len(k) else 0
        want_leds = leds_for(min(peak, 32767))
        got_leds = bin(leds[i]).count("1") if i < len(leds) else -1
        if i < len(leds) and leds[i] & (leds[i] + 1):
            fails.append(f"phase {name}: LEDs {leds[i]:04x} are not a bar graph")
        if abs(got_leds - want_leds) > 1:
            fails.append(f"phase {name}: {got_leds} LEDs lit, expected about {want_leds}")

        lines.append(f"SW={sw:03b} ({name}): {end - start} D/A frames, latency {d} frames, "
                     f"mismatches {mism}, display '{text}', {got_leds} LEDs lit")
        # tones at the D/A, last 480 frames of the phase
        if fast and end - start >= 600:
            df = p["transition_hz"]
            fc = 1e9 if bypass else p["cutoffs"][s]
            for ch in ("LR" if stereo else "L"):
                seg = out[ch][end - 480:end].astype(float)
                lv = []
                for f in TONES[ch]:
                    if stereo:
                        l = cs.tone_level(seg, f)
                    else:   # mono mix: each tone at 0.15 of full scale
                        l = cs.tone_level(seg, f) + 20 * np.log10(2)
                    lv.append(f"{f / 1000:g} kHz {l:+.1f} dB")
                    if f <= fc - df / 2 and abs(l) > 0.1:
                        fails.append(f"phase {name} {ch}: passband tone {f} Hz at {l:+.2f} dB")
                    if f >= fc + df / 2 and l > -60:
                        fails.append(f"phase {name} {ch}: stopband tone {f} Hz only {l:+.1f} dB")
                lines.append(f"    tones at D/A ({ch}{'' if stereo else ', mono'}): " + ", ".join(lv))
    lines.append(f"({secs:.0f} s simulated)")
    return fails, lines


def x16_from24(v):
    return v >> 8


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]))
    ap.add_argument("--sim", choices=["auto", "xsim", "iverilog"], default="auto")
    ap.add_argument("--stereo", type=int, choices=[0, 1], nargs="+", default=[1, 0])
    ap.add_argument("--no-mmcm", action="store_true", help="skip the real-MMCM run")
    ap.add_argument("--frames", type=int, nargs=3, default=[300, 1200, 1200],
                    help="frames for the bypass, 8 kHz and 1 kHz phases")
    a = ap.parse_args(argv)

    p = json.load(open(COEFFS / "fir_params.json"))
    H = cs.load_coefficients(p)
    sim = cs.pick_simulator(a.sim)
    rng = np.random.default_rng(551)
    print(f"system test: top_basys3, taps={p['taps']}, simulator={sim.name}")
    print(f"build folder: {cs.build_root()}")
    runs = [(s, True) for s in a.stereo]
    if not a.no_mmcm:
        if sim.name == "xsim":
            runs.append((1, False))
        else:
            print("note: the real-MMCM run needs xsim (Xilinx unisim models); skipped")
    nfail = 0
    for stereo, fast in runs:
        title = f"STEREO={stereo}" + ("" if fast else ", real MMCM from 100 MHz")
        print(f"--- {title}")
        res = run_build(sim, stereo, fast, p, H, a.frames, rng)
        fails, lines = check_build(stereo, fast, *res[:5], p, H, res[5])
        for l in lines:
            print("  " + l)
        for f in fails:
            print("  FAIL: " + f)
        nfail += bool(fails)
    print("PASS" if nfail == 0 else "FAIL")
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
