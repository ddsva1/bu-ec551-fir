#!/usr/bin/env python3
"""FIR low-pass design for the FPGA audio filter.

Designs up to four switchable low-pass coefficient sets (selected by SW1-2 on
the board), all the same length so the hardware is identical: only the
coefficient-ROM address offset changes. Every set is designed with a Kaiser
window, rounded to signed fixed point, measured after rounding, and checked
against the specification.

A Kaiser design has three linked knobs: tap count N, transition width df and
stopband attenuation A. Any two fix the third:

    no --taps                 N  from A and df (scipy kaiserord)       [default]
    --taps                    df from N and A  (A = --atten + --margin)
    --taps and --transition   A  from N and df (scipy kaiser_atten)

Examples (run from anywhere):
    python design/fir_design.py
    python design/fir_design.py --cutoffs 1500 3000 --taps 255
    python design/fir_design.py --taps 201 --transition 800 --out-dir /tmp/coefs

Outputs (default folder: coeffs/ next to this script's folder):
    fir_coeffs.mem          ROM image for rtl/fir_serial.v ($readmemh, 4 sets x stride)
    fir_coeffs_sym.mem      half-length ROM image for rtl/fir_sym.v (symmetric taps only)
    fir_coeffs.coe          same image as fir_coeffs.mem for a Vivado Block Memory Generator
    fir_coeffs_fircomp.coe  the 4 sets back to back, unpadded, for Xilinx FIR Compiler
    fir_coeffs.csv          coefficients as a table (tap x set)
    response.csv            magnitude response, 0-12 kHz in 100 Hz steps
    fir_params.vh           Verilog defines (taps, address widths, cutoffs) used by the RTL
    fir_params.json         the same parameters plus measured results, used by the scripts

Exit status is 1 if the inputs are invalid or any set misses the spec (files are
then left untouched unless --force is given).
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy.signal import firwin, freqz, kaiser_atten, kaiser_beta, kaiserord

REPO = Path(__file__).resolve().parent.parent
NSETS = 4              # SW1-2 select one of four sets
SERIAL_OVERHEAD = 5    # clocks per sample beyond N: rtl/fir_serial.v (measured by sim/check_sim.py)
SYM_OVERHEAD = 7       # clocks per sample beyond (N+1)/2: rtl/fir_sym.v + rtl/fir_axis.v (measured)
BOARD_CHANNELS = 2     # the board top level filters left and right separately


class SpecError(Exception):
    """An input or result that makes the design unusable."""


def next_pow2(n):
    return 1 << (int(n) - 1).bit_length()


def choose_length(fs, atten, margin, taps=None, transition=None):
    """Return (numtaps, beta, transition_hz, design_atten_db, notes)."""
    nyq = fs / 2
    notes = []
    if taps is None:
        df = 500.0 if transition is None else float(transition)
        numtaps, beta = kaiserord(atten + margin, df / nyq)
        numtaps |= 1                     # odd -> Type I, integer group delay
        return numtaps, beta, df, atten + margin, notes

    if taps < 3:
        raise SpecError(f"--taps must be at least 3 (got {taps})")
    numtaps = taps
    if numtaps % 2 == 0:
        numtaps += 1
        notes.append(f"--taps {taps} is even; using {numtaps} (odd = Type I, needed by fir_sym)")

    if transition is None:
        design_atten = atten + margin
        beta = kaiser_beta(design_atten)
        # Kaiser's formula, N - 1 = (A - 7.95) / (2.285 * dw), solved for df
        df = (design_atten - 7.95) * fs / (2.285 * 2 * math.pi * (numtaps - 1))
    else:
        df = float(transition)
        design_atten = kaiser_atten(numtaps, df / nyq)
        if design_atten < atten + margin:
            need = kaiserord(atten + margin, df / nyq)[0] | 1
            raise SpecError(
                f"{numtaps} taps with a {df:.0f} Hz transition reach only about "
                f"{design_atten:.1f} dB; {atten + margin:.0f} dB ({atten:.0f} dB spec + "
                f"{margin:.0f} dB margin) needs at least {need} taps")
        beta = kaiser_beta(design_atten)
    return numtaps, beta, df, design_atten, notes


def design(fc, numtaps, beta, fs, coef_bits):
    """Windowed-sinc low-pass; returns (float taps, rounded integer taps)."""
    h = firwin(numtaps, fc, window=("kaiser", beta), fs=fs)
    q = np.round(h * 2**(coef_bits - 1)).astype(int)
    return h, q


def measure(hq, fc, fs, transition, coef_bits):
    """Measure a rounded coefficient set; returns (metrics, freq axis, magnitude dB)."""
    w, H = freqz(hq / 2**(coef_bits - 1), worN=1 << 15, fs=fs)
    mag = 20 * np.log10(np.maximum(np.abs(H), 1e-12))
    fp, fst = fc - transition / 2, fc + transition / 2
    ripple = mag[w <= fp].max() - mag[w <= fp].min()
    stop = -mag[w >= fst].max()
    f3 = w[np.argmax(mag < -3)]
    return dict(fp=fp, fstop=fst, ripple_db=ripple, stop_db=stop, f3=f3,
                dc_gain=hq.sum() / 2**(coef_bits - 1), max_coef=int(np.abs(hq).max()),
                abs_sum=np.abs(hq).sum() / 2**(coef_bits - 1)), w, mag


def design_sets(cutoffs, fs=48_000, atten=60, margin=3, taps=None, transition=None,
                coef_bits=16):
    """Design one rounded coefficient set per cutoff.

    Returns a dict with numtaps, beta, transition, design_atten, notes, and per
    set: the integer taps, the metrics and the response curve. Raises SpecError
    for invalid inputs. Importable, e.g. by a future coefficient uploader.
    """
    if not 1 <= len(cutoffs) <= NSETS:
        raise SpecError(f"give 1 to {NSETS} cutoffs (got {len(cutoffs)})")
    numtaps, beta, df, design_atten, notes = choose_length(fs, atten, margin, taps, transition)
    for fc in cutoffs:
        if not (0 < fc - df / 2 and fc + df / 2 < fs / 2):
            raise SpecError(f"cutoff {fc} Hz with a {df:.0f} Hz transition does not fit "
                            f"between 0 and fs/2 = {fs / 2:.0f} Hz")
    sets = []
    for fc in cutoffs:
        _, q = design(fc, numtaps, beta, fs, coef_bits)
        lim = 2**(coef_bits - 1)
        if q.max() > lim - 1 or q.min() < -lim:
            raise SpecError(f"cutoff {fc} Hz: a coefficient does not fit in {coef_bits} bits")
        m, w, mag = measure(q, fc, fs, df, coef_bits)
        sets.append(dict(fc=fc, q=q, metrics=m, w=w, mag=mag))
    return dict(numtaps=numtaps, beta=beta, transition=df, design_atten=design_atten,
                notes=notes, sets=sets)


def write_outputs(out, d, fs, clk, coef_bits, atten):
    out.mkdir(parents=True, exist_ok=True)
    numtaps = d["numtaps"]
    sets = d["sets"]
    stride = next_pow2(numtaps)
    half = (numtaps + 1) // 2                      # taps 0 .. (N-1)/2
    sym_stride = next_pow2(half)
    qs = [s["q"] for s in sets]
    fcs = [s["fc"] for s in sets]

    def wr(name, text):
        with open(out / name, "w", newline="\n") as f:
            f.write(text)

    # ROM image for fir_serial: NSETS x stride words, zero padded
    img = np.zeros(NSETS * stride, dtype=int)
    for i, q in enumerate(qs):
        img[i * stride: i * stride + numtaps] = q
    wr("fir_coeffs.mem", "".join(f"{v & 0xFFFF:04x}\n" for v in img))
    wr("fir_coeffs.coe",
       f"; FIR demo coefficients, Q1.15, {NSETS} sets x {stride} words\n"
       "memory_initialization_radix=16;\nmemory_initialization_vector=\n"
       + ",\n".join(f"{v & 0xFFFF:04x}" for v in img) + ";\n")

    # Half-length image for fir_sym: h[0 .. (N-1)/2] per set
    simg = np.zeros(NSETS * sym_stride, dtype=int)
    for i, q in enumerate(qs):
        simg[i * sym_stride: i * sym_stride + half] = q[:half]
    wr("fir_coeffs_sym.mem", "".join(f"{v & 0xFFFF:04x}\n" for v in simg))

    # FIR Compiler: all sets back to back, unpadded, decimal
    wr("fir_coeffs_fircomp.coe",
       f"; FIR Compiler coefficients: {NSETS} sets x {numtaps} taps, integers (Q1.15)\n"
       "radix=10;\ncoefdata=\n"
       + ",\n".join(str(int(v)) for q in qs for v in q) + ";\n")

    wr("fir_coeffs.csv",
       "tap," + ",".join(f"set{i}_{fc}Hz" for i, fc in enumerate(fcs)) + "\n"
       + "".join(f"{n}," + ",".join(str(q[n]) for q in qs) + "\n" for n in range(numtaps)))

    # Response rows for charts: 0..12 kHz (or fs/2), 100 Hz steps
    rows = ["freq_hz," + ",".join(f"{fc}" for fc in fcs) + "\n"]
    for fr in range(0, int(min(12000, fs / 2)) + 1, 100):
        vals = [f"{max(np.interp(fr, s['w'], s['mag']), -100):.1f}" for s in sets]
        rows.append(f"{fr}," + ",".join(vals) + "\n")
    wr("response.csv", "".join(rows))

    lw, sym_lw = stride.bit_length() - 1, sym_stride.bit_length() - 1
    vh = [
        "// fir_params.vh - generated by design/fir_design.py; do not edit by hand.",
        "// Rerun the script to change the filter; the RTL takes its defaults from here.",
        "`ifndef FIR_PARAMS_VH",
        "`define FIR_PARAMS_VH",
        f"`define FIR_N        {numtaps}    // taps (odd)",
        f"`define FIR_CW       {coef_bits}     // coefficient width, Q1.{coef_bits - 1}",
        f"`define FIR_LW       {lw}      // log2(words per set) in fir_coeffs.mem",
        f"`define FIR_SYM_LW   {sym_lw}      // log2(words per set) in fir_coeffs_sym.mem",
        f"`define FIR_NSETS    {NSETS}",
        f"`define FIR_FS       {fs}",
    ]
    vh += [f"`define FIR_CUTOFF_{i}  {fc}   // Hz, shown on the 7-segment display"
           for i, fc in enumerate(fcs)]
    vh += ["`endif", ""]
    wr("fir_params.vh", "\n".join(vh))

    params = dict(
        generated_by="design/fir_design.py", fs=fs, clk_hz=clk, taps=numtaps, coef_bits=coef_bits,
        lw=lw, stride=stride, sym_lw=sym_lw, sym_stride=sym_stride, nsets=NSETS,
        cutoffs=fcs, beta=round(float(d["beta"]), 4), transition_hz=round(float(d["transition"]), 1),
        atten_spec_db=atten, design_atten_db=round(float(d["design_atten"]), 2),
        group_delay_samples=(numtaps - 1) // 2,
        sets=[dict(fc=s["fc"], **{k: (round(float(v), 4) if isinstance(v, float) else v)
                                  for k, v in s["metrics"].items()}) for s in sets])
    wr("fir_params.json", json.dumps(params, indent=2) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:3]))
    ap.add_argument("--fs", type=int, default=48_000, help="sample rate, Hz (default 48000)")
    ap.add_argument("--clk", type=float, default=98.304e6,
                    help="FPGA clock, Hz, for the cycle-budget check (default 98.304e6)")
    ap.add_argument("--cutoffs", type=int, nargs="+", default=[1000, 2000, 4000, 8000],
                    help="-6 dB cutoff per set, Hz; 1 to 4 values (default 1000 2000 4000 8000)")
    ap.add_argument("--taps", type=int, help="tap count (rounded up to odd); default: from the spec")
    ap.add_argument("--transition", type=float,
                    help="transition width, Hz (default 500, or derived when --taps is given)")
    ap.add_argument("--atten", type=float, default=60, help="stopband spec after rounding, dB (default 60)")
    ap.add_argument("--margin", type=float, default=3,
                    help="extra dB designed in so rounding still meets --atten (default 3)")
    ap.add_argument("--coef-bits", type=int, default=16, help="coefficient width (default 16, Q1.15)")
    ap.add_argument("--out-dir", type=Path, default=REPO / "coeffs", help="output folder (default coeffs/)")
    ap.add_argument("--force", action="store_true", help="write the files even if the spec is missed")
    a = ap.parse_args(argv)

    if a.fs <= 0 or not 2 <= a.coef_bits <= 25:
        print("error: --fs must be positive and --coef-bits between 2 and 25", file=sys.stderr)
        return 1
    try:
        d = design_sets(a.cutoffs, fs=a.fs, atten=a.atten, margin=a.margin, taps=a.taps,
                        transition=a.transition, coef_bits=a.coef_bits)
    except SpecError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    # Fewer than four cutoffs: repeat the last set so every switch setting is valid
    while len(d["sets"]) < NSETS:
        d["sets"].append(d["sets"][-1])

    numtaps = d["numtaps"]
    for n in d["notes"]:
        print(f"note: {n}")
    print(f"taps={numtaps} beta={d['beta']:.3f} delay={(numtaps-1)//2} samples "
          f"({(numtaps-1)/2/a.fs*1e3:.2f} ms)")
    if a.taps is not None:
        print(f"transition={d['transition']:.0f} Hz, designed for {d['design_atten']:.1f} dB")

    failures = []
    for i, s in enumerate(d["sets"]):
        m = s["metrics"]
        print(f"set {i}: fc={s['fc']} fp={m['fp']:.0f} fstop={m['fstop']:.0f} "
              f"ripple={m['ripple_db']:.4f} dB stop={m['stop_db']:.1f} dB "
              f"f-3dB={m['f3']:.0f} dc={m['dc_gain']:.5f} max|h|={m['max_coef']} "
              f"sum|h|={m['abs_sum']:.3f}")
        if m["stop_db"] < a.atten:
            failures.append(f"set {i} ({s['fc']} Hz): stopband {m['stop_db']:.1f} dB "
                            f"is below the {a.atten:.0f} dB spec")

    clocks = int(round(a.clk / a.fs))
    serial = numtaps + SERIAL_OVERHEAD
    sym = BOARD_CHANNELS * ((numtaps + 1) // 2 + SYM_OVERHEAD)
    print(f"cycle budget: {clocks} clocks/sample; fir_serial (mono) needs {serial}, "
          f"fir_axis/fir_sym ({BOARD_CHANNELS} channels) needs {sym}")
    if serial > clocks:
        failures.append(f"fir_serial needs {serial} clocks per sample; only {clocks} are available")
    if sym > clocks:
        failures.append(f"fir_sym needs {sym} clocks per sample for {BOARD_CHANNELS} channels; "
                        f"only {clocks} are available")

    if failures:
        for f in failures:
            print(f"FAIL: {f}", file=sys.stderr)
        if not a.force:
            print("no files written (use --force to write them anyway)", file=sys.stderr)
            return 1
    write_outputs(a.out_dir, d, a.fs, a.clk, a.coef_bits, a.atten)
    print(f"wrote coefficient files to {a.out_dir}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
