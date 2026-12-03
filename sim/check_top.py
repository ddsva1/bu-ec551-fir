#!/usr/bin/env python3
"""System test for rtl/top_nexys_a7.v: the whole board in simulation.

The testbench (sim/tb_top.v) plays a microphone (a PDM stream of two tones),
acts as the laptop on the USB-UART (logs every byte the board sends; in laptop
mode sends samples, paced by the board's 'sample taken' status bit the way
host/fir_link.py does), and logs the headphone pin, the display and the LEDs.
The switches step through these phases:

    0  mic, 8 kHz cutoff, gain 0       4  laptop, sending paused (FIFO runs dry)
    1  mic, 1 kHz, gain +12 dB          5  laptop, sending again
    2  mic, bypass                      6  laptop, 2 kHz, bypass
    3  laptop, 4 kHz cutoff             7  mic, 8 kHz, gain +36 dB (saturates)

The bytes from the board are decoded with host/fir_link.py (Parser, Checker),
so the laptop software and the RTL are tested against each other. Checks:
  - one packet every frame, no bytes lost or out of place;
  - every output y equals the bit-exact model (filter with the set and bypass
    the packet reports; bypass: y = x);
  - mic mode: x equals the model of the microphone front end at the phase's gain;
  - laptop mode: the samples taken are exactly the samples sent, in order, none
    lost or repeated; x = 0 when no sample was taken; pausing makes the FIFO run
    dry: one error flag, playback stops, then restarts when samples arrive again;
  - the headphone pin equals the model of the modulator bit for bit, is only
    ever driven low or released, and carries the tone at the right level;
  - the 7-segment display (source, cutoff or bYP, error point) and the LEDs;
  - a second, shorter run with the real MMCM model (xsim only).

    python sim/check_top.py [--fast-only] [--save-capture FILE]
Exit status is 0 only if everything passes.
"""
import argparse
import shutil
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "host"))
import audio_models as am     # noqa: E402
import check_sim as cs        # noqa: E402
import fir_link as fl         # noqa: E402

RTL_FILES = ["clock_gen.v", "frame_timer.v", "debounce.v", "pdm_mic.v", "uart_rx.v", "uart_tx.v",
             "host_in.v", "host_out.v", "fir_sym.v", "fir_axis.v", "audio_pwm.v", "level_meter.v",
             "seg7_display.v", "top_nexys_a7.v"]
TB_TARGET = 64              # samples the testbench laptop keeps ahead (tb_top.v)
METER_WINDOW = 32           # level_meter WINDOW in tb_top.v
MIC_TONES = ((1000, 0.3), (6000, 0.1))


def sw(set_sel=0, bypass=0, laptop=0, gain=0, pause=0):
    return bypass | (set_sel << 1) | (laptop << 3) | (gain << 4) | (pause << 6)


FAST_PHASES = [
    (sw(set_sel=3), 600),
    (sw(set_sel=0, gain=1), 400),
    (sw(set_sel=0, gain=1, bypass=1), 150),
    (sw(set_sel=2, laptop=1), 500),
    (sw(set_sel=2, laptop=1, pause=1), 90),
    (sw(set_sel=2, laptop=1), 300),
    (sw(set_sel=1, laptop=1, bypass=1), 150),
    (sw(set_sel=3, gain=3), 300),
]
MMCM_PHASES = [
    (sw(set_sel=3), 450),
    (sw(set_sel=1, laptop=1), 150),
]

# 7-segment glyphs (rtl/seg7_display.v), active low, bit 0 = segment a
GLYPH = {"0": 0b1000000, "1": 0b1111001, "2": 0b0100100, "3": 0b0110000, "4": 0b0011001,
         "5": 0b0010010, "6": 0b0000010, "7": 0b1111000, "8": 0b0000000, "9": 0b0010000,
         "b": 0b0000011, "Y": 0b0010001, "P": 0b0001100, "n": 0b0101011, "I": 0b1001111,
         "C": 0b1000110, " ": 0b1111111}
METER_THRESH = [184, 260, 368, 519, 734, 1036, 1464, 2067, 2920, 4125, 5827, 8231,
                11626, 16422, 23197, 32767]


def cutoffs():
    vals = {}
    for line in open(cs.COEFFS / "fir_params.vh"):
        t = line.split()
        if len(t) >= 3 and t[0] == "`define" and t[1].startswith("FIR_CUTOFF_"):
            vals[int(t[1][-1])] = int(t[2])
    return [vals[i] for i in range(4)]


def display_text(set_sel, bypass, laptop):
    """The 8 characters the display should show, leftmost first, and the kHz point."""
    left = "PC  " if laptop else "nIC "
    if bypass:
        return left + "bYP ", False
    v = cutoffs()[set_sel]
    if v < 10000:
        return left + f"{v:>4d}", False
    return left + f" {(v + 50) // 100:>3d}", True


def mic_pre_gain(bits):
    """rtl/pdm_mic.v up to the gain stage (DC blocker output, before gain and saturation)."""
    cic = am.cic_decimate(bits)
    out = np.empty(len(cic), dtype=np.int64)
    acc = xp = 0
    for j, v in enumerate(cic):
        x = min(int(v) >> 15, 32767)
        acc = acc + ((x - xp) << 10) - (acc >> 10)
        xp = x
        out[j] = acc >> 10
    return out


def with_gain(pre, g):
    return np.clip(pre << (2 * g), -32768, 32767)


def meter_model(y):
    """rtl/level_meter.v, sample by sample: the LED word after each sample."""
    peak = n = hold = shown = 0
    leds = np.empty(len(y), dtype=np.int64)
    for i, v in enumerate(y):
        mag = 32767 if v == -32768 else abs(int(v))
        if n == METER_WINDOW - 1:
            level = sum(1 for t in METER_THRESH if peak >= t)
            n, peak = 0, mag
            if level >= shown:
                shown, hold = level, 0
            elif hold == 3:
                shown, hold = shown - 1, 0
            else:
                hold += 1
        else:
            n += 1
            peak = max(peak, mag)
        leds[i] = 0xFFFF if shown >= 16 else (1 << shown) - 1
    return leds


# --------------------------------------------------------------------------- run

def run(sim, fast, phases):
    tag = "top" if fast else "top_mmcm"
    build = cs.build_root() / tag
    build.mkdir(parents=True, exist_ok=True)
    for f in cs.COEFFS.glob("*.mem"):
        shutil.copy(f, build / f.name)

    nframes = sum(n for _, n in phases) + 100
    t = np.arange(nframes) / am.FS
    mic = sum(a * np.sin(2 * np.pi * f * t) for f, a in MIC_TONES)
    bits = am.pdm_encode(mic)
    with open(build / "pdm.mem", "w", newline="\n") as f:
        f.write("\n".join(str(int(b)) for b in bits) + "\n")

    rng = np.random.default_rng(7)
    nhost = nframes
    th = np.arange(nhost) / am.FS
    host = 0.35 * np.sin(2 * np.pi * 1500 * th) + 0.15 * np.sin(2 * np.pi * 9000 * th) \
        + rng.normal(0, 0.05, nhost)
    host = np.clip(np.round(host * 32767), -32768, 32767).astype(np.int64)
    with open(build / "host.mem", "w", newline="\n") as f:
        f.write("\n".join(f"{int(v) & 0xFFFF:04x}" for v in host) + "\n")
    with open(build / "phases.mem", "w", newline="\n") as f:
        f.write("\n".join(f"{(n << 16) | s:08x}" for s, n in phases) + "\n")

    defines = [f"TB_TARGET={TB_TARGET}"] + (["SIM_FAST_CLK"] if fast else [])
    sources = [cs.RTL / f for f in RTL_FILES] + [cs.SIM / "models" / "pdm_mic_model.v", cs.SIM / "tb_top.v"]
    sim.compile(build, sources, defines, netlist=not fast, top="tb_top")
    t0 = time.time()
    sim.simulate(build, [f"NPHASES={len(phases)}", f"NHOST={nhost}"])
    secs = time.time() - t0

    log = [l.split() for l in open(build / "top_log.txt") if l.strip()]
    raw = bytes(int(l, 16) for l in open(build / "uart.txt") if l.strip())
    (build / "uart_capture.bin").write_bytes(raw)
    pwm = "".join(l.split()[1] for l in open(build / "pwm.txt") if l.startswith("F"))
    return build, log, raw, pwm, bits, host, secs


# --------------------------------------------------------------------------- checks

def check(fast, phases, log, raw, pwm, bits, host, secs):
    fails, out = [], []
    say = out.append
    fails += [" ".join(l) for l in log if l[0] == "ERROR"][:5]
    if not any(l[0] == "D" for l in log):
        return fails + ["simulation did not finish"], out
    if not fast:
        k = [int(l[1]) for l in log if l[0] == "K"]
        say(f"MMCM locked after {k[0]} clocks of 100 MHz" if k else "MMCM never locked")
        if not k:
            fails.append("MMCM never locked")
    starts = [int(l[3]) for l in log if l[0] == "P"] + [10 ** 9]
    snaps = [l for l in log if l[0] == "S"]
    leds = [(int(l[1], 16), int(l[2])) for l in log if l[0] == "L"]

    # ---- link: one packet per frame, nothing lost
    parser = fl.Parser()
    blk = fl.Block.concat([parser.feed(raw), parser.flush()])   # the capture is complete
    n = len(blk) if blk is not None else 0
    nfr = len(pwm) // am.OSR
    say(f"link: {len(raw)} bytes, {n} packets in {nfr} frames; lost {parser.lost}, "
        f"resyncs {parser.resyncs}, bytes skipped {parser.skipped}")
    if n == 0:
        return fails + ["no packets from the board"], out
    if parser.lost or parser.resyncs or parser.skipped or len(raw) % fl.BOARD_PKT:
        fails.append("the packet stream from the board has gaps or stray bytes")
    if not nfr - 2 <= n <= nfr:
        fails.append(f"{n} packets in {nfr} frames (expected one per frame)")
    phase_of = np.searchsorted(np.array(starts), np.arange(n), side="right") - 1

    # ---- y: bit-exact against the model
    chk = fl.Checker()
    exp, ok = chk.process(blk)
    say(f"output: {chk.checked} samples checked bit-exact, {chk.mismatches} mismatches "
        f"({chk.unchecked} at start-up not checked)")
    if chk.mismatches:
        i = int(np.nonzero(ok & (exp != blk.y))[0][0])
        fails.append(f"{chk.mismatches} outputs differ from the model (first: packet {i}, "
                     f"y {blk.y[i]}, expected {exp[i]})")

    # ---- settings in the status follow the switches (after debounce and the frame latch)
    for p, (s, nf) in enumerate(phases):
        a, b = starts[p] + 3, min(starts[p + 1], n)
        sl = slice(a, b)
        want = ((s >> 1) & 3, s & 1, (s >> 3) & 1)
        got = set(zip(blk.set[sl].tolist(), blk.bypass[sl].astype(int).tolist(),
                      blk.laptop[sl].astype(int).tolist()))
        if got != {want}:
            fails.append(f"phase {p}: status shows {sorted(got)}, switches say {want}")

    # ---- mic: x equals the front-end model at the phase's gain
    pre_all = None
    best = None
    pre_bits = None
    m0 = np.nonzero(~blk.laptop)[0]
    for pre in range(4):
        cand = mic_pre_gain(np.concatenate([np.zeros(pre, np.uint8), bits]))
        for off in range(-3, 4):
            idx = m0[:200] + off
            if idx.min() < 0 or idx.max() >= len(cand):
                continue
            g0 = (phases[0][0] >> 4) & 3
            mism = int(np.sum(with_gain(cand[idx], g0) != blk.x[m0[:200]]))
            if best is None or mism < best[0]:
                best, pre_all, pre_bits = (mism, off), cand, pre
    off = best[1]
    mic_bad = 0
    for i in m0:
        j = i + off
        if j >= len(pre_all):
            mic_bad += 1
            continue
        p = phase_of[i]
        gains = {(phases[p][0] >> 4) & 3}
        if p > 0 and i < starts[p] + 3:
            gains.add((phases[p - 1][0] >> 4) & 3)
        if not any(with_gain(pre_all[j:j + 1], g)[0] == blk.x[i] for g in gains):
            mic_bad += 1
    say(f"microphone: {len(m0)} samples equal the front-end model: {len(m0) - mic_bad} "
        f"(model aligned: {pre_bits} bit(s) before the first mic bit, sample offset {off})")
    if mic_bad:
        fails.append(f"{mic_bad} microphone samples differ from the model")
    sat = [p for p, (s, _) in enumerate(phases) if not (s >> 3) & 1 and (s >> 4) & 3 == 3]
    for p in sat:
        seg = blk.x[starts[p] + 5:min(starts[p + 1], n)]
        if seg.max() != 32767 or seg.min() != -32768:
            fails.append(f"phase {p}: +36 dB gain should saturate the mic samples")

    # ---- laptop: samples taken = samples sent, in order
    lap = blk.laptop
    edges = np.nonzero(np.diff(np.concatenate([[0], lap.astype(int), [0]])))[0]
    sessions = list(zip(edges[::2], edges[1::2]))
    for a, b in sessions:
        pop = blk.popped[a:b]
        xs = blk.x[a:b]
        took = xs[pop]
        bad_zero = int(np.sum(xs[~pop] != 0))
        if len(took) < 8:
            fails.append(f"laptop session at packet {a}: only {len(took)} samples taken")
            continue
        hits = [k for k in range(len(host) - 8) if np.array_equal(host[k:k + 8], took[:8])]
        s0 = hits[0] if hits else None
        same = s0 is not None and s0 + len(took) <= len(host) and np.array_equal(host[s0:s0 + len(took)], took)
        runs = np.nonzero(np.diff(np.concatenate([[0], pop.astype(int), [0]])))[0]
        n_runs = len(runs) // 2
        first = int(np.argmax(pop))
        say(f"laptop session, packets {a}-{b - 1}: {len(took)} samples taken, equal to the samples "
            f"sent (from #{s0}) in order: {'yes' if same else 'NO'}; playback started after "
            f"{first} frames; {n_runs} run(s) of playback; x = 0 when nothing taken: "
            f"{'yes' if not bad_zero else 'NO'}")
        if not same:
            fails.append(f"laptop session at packet {a}: samples taken differ from those sent "
                         "(lost, repeated or reordered)")
        if bad_zero:
            fails.append(f"laptop session at packet {a}: {bad_zero} frames without a sample have x != 0")

    # ---- errors: exactly the pause's FIFO underrun
    pause_ph = [p for p, (s, _) in enumerate(phases) if (s >> 6) & 1]
    errs = np.nonzero(blk.err)[0].tolist()
    say(f"error flag in packets {errs} (expected: "
        + ("once, when the paused laptop's FIFO ran dry)" if pause_ph else "never)"))
    if pause_ph:
        p = pause_ph[0]
        a, b = starts[p], starts[p + 1]
        pop = blk.popped[a:b]
        dry = int(np.argmin(pop)) if not pop.all() else None
        if dry is None or pop[dry:].any():
            fails.append("pausing the laptop did not stop playback (FIFO never ran dry)")
        if len(errs) != 1 or not a <= errs[0] < b:
            fails.append(f"expected one error flag during the pause (packets {a}-{b - 1}), got {errs}")
        after = blk.popped[b:starts[p + 2] if p + 2 < len(starts) else n]
        if not after.any():
            fails.append("playback did not restart after the laptop resumed sending")
        else:
            say(f"pause: FIFO ran dry {dry} frames after the laptop stopped; playback restarted "
                f"{int(np.argmax(after))} frames after it resumed")
    elif errs:
        fails.append(f"unexpected error flags in packets {errs}")

    # ---- headphone pin
    bad = sorted(set(pwm) - set("01"))
    if bad:
        fails.append(f"AUD_PWM showed {bad} (must only be driven low or released)")
    got = np.array([c == "1" for c in pwm], dtype=np.uint8)
    y = blk.y

    def held(vu, lag):
        h = np.zeros(len(got), dtype=np.int64)
        for f in range(nfr):
            i = f - lag
            if 0 <= i < len(y):
                h[f * am.OSR + vu:(f + 1) * am.OSR + vu] = y[i]
        return h

    trial = 300 * am.OSR
    found = None
    for lag in (0, 1, 2):
        for vu in range(3, 12):
            if np.array_equal(am.pwm_bits(held(vu, lag)[:trial]), got[:trial]):
                found = (vu, lag)
                break
        if found:
            break
    if not found:
        fails.append("headphone bits do not match the modulator model at any alignment")
    else:
        vu, lag = found
        mism = int(np.sum(am.pwm_bits(held(vu, lag)) != got))
        say(f"headphone pin: {len(got)} bits, {mism} differ from the modulator model "
            f"(new sample used from update {vu}); only low or released: {'yes' if not bad else 'no'}")
        if mism:
            fails.append(f"{mism} headphone bits differ from the model")
    # tone level through a stand-in for the board's analog filter: the last 480 frames
    # of phase 0 (mic tone, filter passing 1 kHz), once the filter has settled
    a, b = starts[1] - 480, starts[1]
    if a >= 400:
        audio = am.pwm_to_audio(got)
        ytone = am.tone_level_db(y[a:b] / 32768, 1000)
        ptone = am.tone_level_db(audio[a + 1:b + 1], 1000)
        diff = ptone - ytone - 20 * np.log10(0.75)
        say(f"headphone audio: 1 kHz at {ptone:+.2f} dBFS, output samples {ytone:+.2f} dBFS "
            f"({diff:+.2f} dB from the expected 0.75 x)")
        if not abs(diff) <= 0.5:
            fails.append(f"headphone tone level off by {diff:+.2f} dB")

    # ---- display and LEDs at the end of each phase
    meter = meter_model(y)
    disp_ok = led_ok = 0
    for p, (s, nf) in enumerate(phases):
        segs = [int(v, 16) for v in snaps[p][1:9]]
        dps = snaps[p][9]                        # digit 7 .. digit 0, 0 = lit
        text, khz = display_text((s >> 1) & 3, s & 1, (s >> 3) & 1)
        want = [GLYPH[c] for c in text]
        err_lit = dps[7] == "0"
        err_want = bool(pause_ph) and p == pause_ph[0]
        if segs != want or (dps[6] == "0") != khz or err_lit != err_want:
            shown = "".join(next((k for k, v in GLYPH.items() if v == g), "?") for g in segs)
            fails.append(f"phase {p}: display shows '{shown}' dp {dps}, expected '{text}'"
                         f"{' with the error point' if err_want else ''}")
        else:
            disp_ok += 1
        lv, npk = leds[p]
        cands = {int(meter[i]) for i in (npk - 1, npk) if 0 <= i < len(meter)}
        if lv not in cands:
            fails.append(f"phase {p}: LEDs {lv:04x}, expected {sorted(cands)}")
        else:
            led_ok += 1
    say(f"display: {disp_ok} of {len(phases)} phases correct; LEDs: {led_ok} of {len(phases)} "
        f"match the level-meter model (last: {leds[-1][0]:016b})")
    say(f"({secs:.0f} s of simulation)")
    return fails, out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sim", choices=["auto", "xsim", "iverilog"], default="auto")
    ap.add_argument("--fast-only", action="store_true", help="skip the real-MMCM run")
    ap.add_argument("--save-capture", type=Path, help="copy the board's UART bytes (fast run) to this file")
    a = ap.parse_args(argv)
    sim = cs.pick_simulator(a.sim)
    runs = [(True, FAST_PHASES)]
    if not a.fast_only:
        if sim.name == "xsim":
            runs.append((False, MMCM_PHASES))
        else:
            print("note: the real-MMCM run needs xsim (Xilinx unisim models); skipped")
    all_fails = []
    for fast, phases in runs:
        print(f"top_nexys_a7, {'98.304 MHz clock driven directly' if fast else 'real MMCM from 100 MHz'}: "
              f"{len(phases)} phases, {sum(n for _, n in phases)} frames, simulator={sim.name}")
        build, log, raw, pwm, bits, host, secs = run(sim, fast, phases)
        fails, out = check(fast, phases, log, raw, pwm, bits, host, secs)
        for line in out:
            print("  " + line)
        for f in fails:
            print("  FAIL: " + f)
        all_fails += fails
        if fast and a.save_capture:
            shutil.copy(build / "uart_capture.bin", a.save_capture)
            print(f"  UART capture saved to {a.save_capture}")
    print("PASS" if not all_fails else "FAIL")
    return 0 if not all_fails else 1


if __name__ == "__main__":
    sys.exit(main())
