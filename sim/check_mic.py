#!/usr/bin/env python3
"""Unit test for rtl/pdm_mic.v, the on-board microphone front end.

A tone pair (1 kHz at 0.03 and 6 kHz at 0.01 of full scale) is turned into a
3.072 MHz PDM stream (sim/audio_models.py pdm_encode) and played by the mic
model (sim/models/pdm_mic_model.v) into the RTL, while the gain steps through
0, +12, +24 and +36 dB. Checks:
  - every sample equals the Python model of the RTL (CIC, scaling, DC blocker,
    gain, saturation), bit for bit;
  - the tone levels follow the gain and the CIC's sinc^5 droop (within 0.1 dB);
  - the top gain saturates cleanly at +-full scale;
  - sampling at the wrong point in the mic clock period (SAMPLE_PHASE = 0)
    reads the undriven line (X), so the test would catch a wrong edge.

    python sim/check_mic.py
Exit status is 0 only if everything passes.
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_models as am  # noqa: E402
import check_sim as cs     # noqa: E402

GAINS = [0, 1, 2, 3]
FRAMES_PER_GAIN = 400
TONES = ((1000, 0.03), (6000, 0.01))


def run(sim, phase, bits, gains, tag):
    build = cs.build_root() / tag
    build.mkdir(parents=True, exist_ok=True)
    with open(build / "pdm.mem", "w", newline="\n") as f:
        f.write("\n".join(str(int(b)) for b in bits) + "\n")
    with open(build / "gain.mem", "w", newline="\n") as f:
        f.write("\n".join(f"{g:x}" for g in gains) + "\n")
    srcs = [cs.RTL / "frame_timer.v", cs.RTL / "pdm_mic.v", cs.SIM / "models" / "pdm_mic_model.v",
            cs.SIM / "tb_mic.v"]
    sim.compile(build, srcs, [f"TB_PHASE={phase}"], False, top="tb_mic")
    sim.simulate(build, [f"NFRAMES={len(gains)}", "OUT=mic_log.txt"])
    log = [l.split() for l in open(build / "mic_log.txt") if l.strip()]
    return log


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sim", choices=["auto", "xsim", "iverilog"], default="auto")
    a = ap.parse_args(argv)
    sim = cs.pick_simulator(a.sim)
    t0 = time.time()

    nfr = FRAMES_PER_GAIN * len(GAINS)
    t = np.arange(nfr + 2) / am.FS
    x = sum(amp * np.sin(2 * np.pi * f * t) for f, amp in TONES)
    bits = am.pdm_encode(x)
    gains = np.repeat(GAINS, FRAMES_PER_GAIN)
    fails = []

    print(f"mic front end: {nfr} frames, {len(bits)} PDM bits, simulator={sim.name}")
    log = run(sim, 16, bits, gains, "mic")
    got = np.array([int(l[2]) for l in log if l[0] == "S"], dtype=np.int64)
    if any(l[0] == "X" for l in log):
        fails.append("X in the samples at the default SAMPLE_PHASE")
    if not any(l[0] == "D" for l in log):
        fails.append("simulation did not finish")

    # The RTL captures one bit before the mic's first falling edge (the line's
    # initial 0); find that offset rather than assume it.
    best = None
    for pre in range(4):
        exp = am.mic_chain(np.concatenate([np.zeros(pre, np.uint8), bits]), gains)[:len(got)]
        mism = int(np.sum(exp[:len(got)] != got[:len(exp)]))
        if best is None or mism < best[1]:
            best = (pre, mism, exp)
    pre, mism, exp = best
    if mism:
        fails.append(f"{mism} of {len(got)} samples differ from the model")
    print(f"  bit-exact: {len(got)} samples, {mism} mismatches "
          f"(model aligned with {pre} bit(s) captured before the first mic bit)")

    # Tone levels per gain step (last 240 frames of each step: whole cycles of both tones).
    # Expected: amplitude x 4^gain, less the CIC's sinc^5 droop and the sinc^2 droop of
    # the stimulus's own linear interpolation up to 3.072 MHz (pdm_encode).
    for i, g in enumerate(GAINS):
        seg = got[(i + 1) * FRAMES_PER_GAIN - 240:(i + 1) * FRAMES_PER_GAIN] / 32768
        parts = []
        for f, amp in TONES:
            cic = 5 * 20 * np.log10(np.abs(np.sinc(f / am.FS)) / np.abs(np.sinc(f / am.FS / am.OSR)))
            interp = 2 * 20 * np.log10(np.abs(np.sinc(f / am.FS)))
            want = 20 * np.log10(amp * 4 ** g) + cic + interp
            lv = am.tone_level_db(seg, f)
            parts.append(f"{f / 1000:g} kHz {lv:+.2f} dB (expected {want:+.2f})")
            if g < 3 and abs(lv - want) > 0.1:
                fails.append(f"gain {g}: {f} Hz at {lv:+.2f} dB, expected {want:+.2f}")
        peak = int(np.max(np.abs(got[(i + 1) * FRAMES_PER_GAIN - 240:(i + 1) * FRAMES_PER_GAIN])))
        print(f"  gain +{12 * g} dB: " + ", ".join(parts) + f", peak {peak}")
        if g == 3 and peak < 32767:
            fails.append("gain +36 dB did not reach full scale")

    # Wrong sampling point: must read X
    log0 = run(sim, 0, bits[:64 * 40], gains[:40], "mic_phase0")
    nx = sum(1 for l in log0 if l[0] == "X")
    print(f"  SAMPLE_PHASE=0 (wrong edge for M_LRSEL=0): {nx} of 40 samples undefined, as expected"
          if nx else "  SAMPLE_PHASE=0: no X seen")
    if not nx:
        fails.append("sampling at the wrong edge was not detected (model or RTL timing changed)")

    for f in fails:
        print("  FAIL: " + f)
    print(f"({time.time() - t0:.0f} s)")
    print("PASS" if not fails else "FAIL")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
