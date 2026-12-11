#!/usr/bin/env python3
"""Unit test for rtl/audio_pwm.v, the headphone output.

Plays 1 kHz at 0.5 + 5 kHz at 0.2 of full scale, then a full-scale 1 kHz sine
(the worst case for the modulator), and checks:
  - the 1-bit stream equals the Python model of the RTL, bit for bit;
  - AUD_PWM is only ever driven low or released (open-drain), AUD_SD stays high;
  - after a stand-in for the board's analog filter, the tones come out at
    0.75 x their level (the modulator's input scale) within 0.3 dB, with at
    least 45 dB signal-to-noise in a 16 kHz band, and the loop stays stable at
    full scale.

    python sim/check_pwm.py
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

N_TONES, N_FULL = 800, 400
VALID_UPDATE = 7     # y arrives at pos 199: the update at pos 224 (index 7) is the first to use it


def snr_db(seg, freqs):
    """Signal-to-noise of seg (48 kHz) after removing the best-fit sines at freqs."""
    n = np.arange(len(seg))
    cols = [np.ones(len(seg))]
    for f in freqs:
        cols += [np.sin(2 * np.pi * f * n / am.FS), np.cos(2 * np.pi * f * n / am.FS)]
    A = np.array(cols).T
    coef, *_ = np.linalg.lstsq(A, seg, rcond=None)
    fit = A @ coef
    sig = fit - coef[0]
    return 10 * np.log10(np.mean(sig ** 2) / np.mean((seg - fit) ** 2))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sim", choices=["auto", "xsim", "iverilog"], default="auto")
    a = ap.parse_args(argv)
    sim = cs.pick_simulator(a.sim)
    t0 = time.time()

    t = np.arange(N_TONES + N_FULL) / am.FS
    y = np.where(np.arange(len(t)) < N_TONES,
                 0.5 * np.sin(2 * np.pi * 1000 * t) + 0.2 * np.sin(2 * np.pi * 5000 * t),
                 np.sin(2 * np.pi * 1000 * t))
    y = np.clip(np.round(y * 32767), -32768, 32767).astype(np.int64)

    build = cs.build_root() / "pwm"
    build.mkdir(parents=True, exist_ok=True)
    with open(build / "y.mem", "w", newline="\n") as f:
        f.write("\n".join(f"{int(v) & 0xFFFF:04x}" for v in y) + "\n")
    sim.compile(build, [cs.RTL / "frame_timer.v", cs.RTL / "audio_pwm.v", cs.SIM / "tb_pwm.v"],
                [], False, top="tb_pwm")
    print(f"headphone modulator: {len(y)} frames, simulator={sim.name}")
    sim.simulate(build, [f"NFRAMES={len(y)}", "OUT=pwm_log.txt"])

    log = [l.split() for l in open(build / "pwm_log.txt") if l.strip()]
    fails = [" ".join(l) for l in log if l[0] == "ERROR"][:3]
    chars = "".join(l[1] for l in log if l[0] == "F")
    if not any(l[0] == "D" for l in log):
        fails.append("simulation did not finish")
    bad = sorted(set(chars) - set("01"))
    if bad:
        fails.append(f"AUD_PWM showed {bad} (must only be driven low or released)")
    got = np.array([c == "1" for c in chars], dtype=np.uint8)

    # model: frame f's sample is held from update VALID_UPDATE of frame f
    held = np.zeros(len(got), dtype=np.int64)
    for f in range(len(got) // am.OSR):
        held[f * am.OSR + VALID_UPDATE:] = y[f] if f < len(y) else 0
    exp = am.pwm_bits(held)
    mism = int(np.sum(exp != got))
    if mism:
        fails.append(f"{mism} of {len(got)} bits differ from the model")
    print(f"  bit-exact: {len(got)} bits, {mism} mismatches; AUD_PWM only low or released: "
          f"{'yes' if not bad else 'no'}")

    audio = am.pwm_to_audio(got)
    seg = audio[N_TONES - 480:N_TONES]
    for f, amp in ((1000, 0.5), (5000, 0.2)):
        lv = am.tone_level_db(seg, f, ref=amp * 0.75)
        print(f"  {f / 1000:g} kHz: {lv:+.2f} dB relative to 0.75 x input")
        if abs(lv) > 0.3:
            fails.append(f"{f} Hz tone at {lv:+.2f} dB (expected 0 +- 0.3)")
    snr = snr_db(seg, (1000, 5000))
    print(f"  signal-to-noise, 16 kHz band: {snr:.1f} dB")
    if snr < 45:
        fails.append(f"signal-to-noise only {snr:.1f} dB")
    seg = audio[len(y) - 384:len(y)]          # inside the full-scale section, whole cycles
    lv = am.tone_level_db(seg, 1000, ref=0.75)
    snr_full = snr_db(seg, (1000,))
    print(f"  full-scale input: 1 kHz at {lv:+.2f} dB, signal-to-noise {snr_full:.1f} dB (stable)")
    if abs(lv) > 0.3 or snr_full < 40:
        fails.append(f"full-scale input: {lv:+.2f} dB, {snr_full:.1f} dB SNR (loop unstable?)")

    for f in fails:
        print("  FAIL: " + f)
    print(f"({time.time() - t0:.0f} s)")
    print("PASS" if not fails else "FAIL")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
