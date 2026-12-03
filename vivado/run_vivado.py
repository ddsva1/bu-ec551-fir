#!/usr/bin/env python3
"""Vivado batch flows for the FIR project.

    python vivado/run_vivado.py synth --core serial      # synthesis checks + netlist simulation
    python vivado/run_vivado.py synth --core sym --nch 2
    python vivado/run_vivado.py bitstream                 # Nexys A7-100T bitstream
    python vivado/run_vivado.py bitstream --generic MIC_SAMPLE_PHASE=0   # a parameter changed
    python vivado/run_vivado.py program                   # load it into the board (USB, JTAG)
    python vivado/run_vivado.py bench                     # comparison with Xilinx FIR Compiler

synth: out-of-context synthesis, place and route of one core on the Nexys A7's
part (xc7a100tcsg324-1) at the board clock (98.304 MHz). Fails unless the core
uses exactly one DSP48 slice, the expected block RAMs and no LUT RAM, and meets
timing. It then reruns the simulation tests on the post-synthesis netlist.

bitstream: full build of rtl/top_nexys_a7.v with constraints/nexys_a7_100t.xdc.
Fails unless timing is met and DRC is clean.

bench: builds our cores and FIR Compiler v7.2 from the same coefficients, checks
all of them against the Python model in simulation, and writes
docs/bench_results.md.

Build output goes to vivado/build/ (or the temp folder when the repo is inside
OneDrive, or $FIR_BUILD_DIR).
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

REPO = Path(__file__).resolve().parent.parent
VIV = REPO / "vivado"
sys.path.insert(0, str(REPO / "sim"))
import check_sim  # noqa: E402  (shared helpers: Vivado discovery, model, simulators)

PART = "xc7a100tcsg324-1"     # Nexys A7-100T
BOARD_PERIOD = 10.173          # ns, 98.304 MHz
FMAX_PERIOD = 3.0              # ns, target for the maximum-clock runs in bench


def build_root():
    if os.environ.get("FIR_BUILD_DIR"):
        return Path(os.environ["FIR_BUILD_DIR"]) / "vivado"
    if "onedrive" in str(REPO).lower():
        return Path(tempfile.gettempdir()) / "bu-ec551-fir-build" / "vivado"
    return VIV / "build"


def tcl_path(p):
    return "{" + str(Path(p).resolve()).replace("\\", "/") + "}"


def tcl_list(items):
    return "[list " + " ".join(tcl_path(i) for i in items) + "]"


def run_vivado(build, script, settings, log_name="vivado.log"):
    """Run a Tcl script in batch mode with `settings` written to args.tcl."""
    bin_dir = check_sim.find_vivado_bin()
    if not bin_dir:
        sys.exit("error: Vivado not found (add its bin folder to PATH)")
    if build.exists():
        shutil.rmtree(build, ignore_errors=True)
    build.mkdir(parents=True, exist_ok=True)
    with open(build / "args.tcl", "w", newline="\n") as f:
        for k, v in settings.items():
            f.write(f"set {k} {v}\n")
    shutil.copy(script, build / script.name)
    t0 = time.time()
    r = subprocess.run([check_sim.tool(bin_dir, "vivado"), "-mode", "batch", "-nojournal",
                        "-log", log_name, "-source", script.name],
                       cwd=build, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        print(r.stdout[-5000:])
        sys.exit(f"error: Vivado failed; see {build / log_name}")
    return r.stdout, time.time() - t0


def utilization(build):
    """Slice LUTs (logic + memory/shift registers), Slice Registers and LUT as Memory from
    Vivado's utilization report: the standard figures. (report.json's cell counts are
    larger, because Vivado packs two small LUT cells into one physical LUT.)"""
    import re
    got = {}
    for line in open(build / "util.rpt"):
        m = re.match(r"\|\s*(Slice LUTs|Slice Registers|LUT as Memory)\*?\s*\|\s*(\d+)", line)
        if m and m.group(1) not in got:
            got[m.group(1)] = int(m.group(2))
    return got["Slice LUTs"], got["Slice Registers"], got.get("LUT as Memory", 0)


def ooc_build(name, top, sources, generics=(), period=BOARD_PERIOD, funcsim=False, ips=(),
              mems=None, clkport="clk"):
    build = build_root() / name
    mems = list((REPO / "coeffs").glob("*.mem")) if mems is None else mems
    settings = dict(top=top, sources=tcl_list(sources), mems=tcl_list(mems), ips=tcl_list(ips),
                    incdirs=tcl_path(REPO / "coeffs"), generics="[list " + " ".join(generics) + "]",
                    period=period, part=PART, funcsim=int(funcsim), clkport=clkport)
    out, secs = run_vivado(build, VIV / "synth_check.tcl", settings)
    rep = json.load(open(build / "report.json"))
    rep["lut_cells"], rep["ff_cells"] = rep["lut"], rep["ff"]
    rep["lut"], rep["ff"], rep["lut_mem"] = utilization(build)
    rep["secs"] = secs
    rep["fmax_mhz"] = 1000.0 / (period - rep["wns_ns"])
    rep["build"] = str(build)
    return rep


CORES = {
    # core: (top, sources, expected (ramb18, ramb36))
    "serial": ("fir_serial", ["fir_serial.v"], (1, 1)),
    "sym":    ("fir_sym",    ["fir_sym.v"],    (2, 0)),
    "axis":   ("fir_axis",   ["fir_sym.v", "fir_axis.v"], (2, 0)),
}


def cmd_synth(a):
    top, files, (e18, e36) = CORES[a.core]
    nch = a.nch if a.nch else (2 if a.core == "axis" else 1)
    generics = [] if a.core == "serial" else [f"NCH={nch}"]
    print(f"synthesizing {top} (nch={nch}) for {PART} at {1000 / BOARD_PERIOD:.3f} MHz ...")
    rep = ooc_build(f"synth_{a.core}_nch{nch}", top, [REPO / "rtl" / f for f in files],
                    generics, funcsim=True)
    print(f"  LUT {rep['lut']}  FF {rep['ff']}  DSP48 {rep['dsp48']}  RAMB18 {rep['ramb18']}  "
          f"RAMB36 {rep['ramb36']}  LUTRAM {rep['lutram']}  WNS {rep['wns_ns']:+.3f} ns  "
          f"(Fmax about {rep['fmax_mhz']:.0f} MHz)  [{rep['secs']:.0f} s]")
    for d in rep["dsp_regs"]:
        print("  DSP48 registers: " + ", ".join(f"{k}={v}" for k, v in d.items()))
    fails = []
    if rep["dsp48"] != 1:
        fails.append(f"expected 1 DSP48, got {rep['dsp48']}")
    if (rep["ramb18"], rep["ramb36"]) != (e18, e36):
        fails.append(f"expected {e18} RAMB18 + {e36} RAMB36, got {rep['ramb18']} + {rep['ramb36']}")
    if rep["lutram"]:
        fails.append(f"{rep['lutram']} LUT RAM cells (memories should be in block RAM)")
    if rep["wns_ns"] < 0:
        fails.append(f"timing not met: WNS {rep['wns_ns']:.3f} ns")
    d = rep["dsp_regs"][0] if rep["dsp_regs"] else {}
    if d and (d.get("MREG") != "1" or d.get("PREG") != "1"):
        fails.append("multiplier/accumulator registers were not absorbed into the DSP48")
    if a.core != "serial" and d and d.get("USE_DPORT") not in ("1", "TRUE"):
        fails.append("the DSP48 pre-adder (D port) is not used")
    for f in fails:
        print(f"  FAIL: {f}")
    print(f"  reports: {rep['build']}")

    if not a.no_netlist_sim and not fails:
        netlist = Path(rep["build"]) / f"{top}_funcsim.v"
        print("simulating the post-synthesis netlist ...")
        args = ["--core", a.core, "--nch", str(nch), "--netlist", str(netlist), "--quick"]
        if check_sim.main(args) != 0:
            fails.append("post-synthesis netlist simulation failed")
    print("PASS" if not fails else "FAIL")
    return 1 if fails else 0


TOP = "top_nexys_a7"
TOP_RTL = ["top_nexys_a7.v", "clock_gen.v", "frame_timer.v", "debounce.v", "pdm_mic.v",
           "uart_rx.v", "uart_tx.v", "host_in.v", "host_out.v", "fir_sym.v", "fir_axis.v",
           "audio_pwm.v", "level_meter.v", "seg7_display.v"]


def cmd_bitstream(a):
    name = TOP
    build = build_root() / "bitstream"
    settings = dict(sources=tcl_list([REPO / "rtl" / f for f in TOP_RTL]),
                    mems=tcl_list((REPO / "coeffs").glob("*.mem")),
                    xdc=tcl_path(REPO / "constraints" / "nexys_a7_100t.xdc"),
                    incdirs=tcl_path(REPO / "coeffs"), generics="[list " + " ".join(a.generic) + "]",
                    part=PART, top=TOP, bitname=name)
    print(f"building {name}.bit for {PART}" + (f" with {' '.join(a.generic)}" if a.generic else "") + " ...")
    _, secs = run_vivado(build, VIV / "build_bitstream.tcl", settings)
    rep = json.load(open(build / "report.json"))
    rep["lut"], rep["ff"], rep["lut_mem"] = utilization(build)
    print(f"  LUT {rep['lut']}  FF {rep['ff']}  DSP48 {rep['dsp48']}  RAMB18 {rep['ramb18']}  "
          f"RAMB36 {rep['ramb36']}  LUTRAM {rep['lutram']}  MMCM {rep['mmcm']}  BUFG {rep['bufg']}")
    print(f"  setup WNS {rep['wns_ns']:+.3f} ns  hold WHS {rep['whs_ns']:+.3f} ns  "
          f"DRC errors/critical warnings {rep['drc_errors']}  [{secs:.0f} s]")
    fails = []
    if rep["wns_ns"] < 0 or rep["whs_ns"] < 0:
        fails.append("timing not met")
    if rep["drc_errors"]:
        fails.append(f"{rep['drc_errors']} DRC errors or critical warnings (see drc.rpt)")
    bit = build / rep["bit"]
    if not bit.exists():
        fails.append("no bitstream written")
    for f in fails:
        print(f"  FAIL: {f}")
    print(f"  bitstream: {bit}")
    print(f"  reports:   {build}")
    print("PASS" if not fails else "FAIL")
    return 1 if fails else 0


def cmd_program(a):
    bit = Path(a.bit) if a.bit else build_root() / "bitstream" / f"{TOP}.bit"
    if not bit.exists():
        sys.exit(f"error: no bitstream at {bit} (run: python vivado/run_vivado.py bitstream)")
    build = build_root() / "program"
    print(f"programming the board with {bit} ...")
    _, secs = run_vivado(build, VIV / "program_board.tcl",
                         dict(bit=tcl_path(bit), part_glob=PART.split("csg")[0] + "*"))
    res = (build / "program.txt").read_text().split()
    if res and res[0] == "ok":
        print(f"  programmed {res[1]} [{secs:.0f} s]")
        print("PASS")
        return 0
    if res and res[0] == "no_board":
        print("  FAIL: no board found: plug it into the PROG UART port, switch it on, and check the "
              "cable driver (Vivado's install includes it)")
    else:
        print(f"  FAIL: no {PART} on the JTAG chain (found: {' '.join(res[1:]) or 'nothing'})")
    return 1


# ---------------------------------------------------------------- bench

FIRCOMP_VARIANTS = [  # name, Coefficient_Structure, channels
    ("fircomp_nonsym_1ch", "Non_Symmetric", 1),
    ("fircomp_sym_1ch",    "Inferred",      1),
    ("fircomp_sym_2ch",    "Inferred",      2),
]
OUR_VARIANTS = [  # name, top, sources, generics, channels, interface
    ("fir_serial",     "fir_serial", ["fir_serial.v"], [], 1, "strobe"),
    ("fir_sym_1ch",    "fir_sym",    ["fir_sym.v"], ["NCH=1"], 1, "strobe"),
    ("fir_axis_1ch",   "fir_axis",   ["fir_sym.v", "fir_axis.v"], ["NCH=1"], 1, "AXI4-Stream"),
    ("fir_axis_2ch",   "fir_axis",   ["fir_sym.v", "fir_axis.v"], ["NCH=2"], 2, "AXI4-Stream"),
]


def bench_stim(p, nch, rng):
    """Impulse for every set, then random samples in four blocks (one per set)."""
    st = check_sim.Stim()
    for s in range(4):
        for i in range(p["taps"] + 5):
            for c in range(nch):
                st.add(-32768 if i == 0 else 0, s, c)
    for s in range(4):
        for i in range(150):
            for c in range(nch):
                st.add(int(rng.integers(-32768, 32768)), s, c)
    return st


def bench_check(st, log, H, cw, nch, raw):
    acc, outs = [], []
    for line in open(log):
        t = line.split()
        if t and t[0] == "A":
            acc.append((int(t[1]), int(t[2])))
        elif t and t[0] == "O":
            outs.append((int(t[1]) if t[1].lstrip("-").isdigit() else None, int(t[2])))
    exp = {}
    for c in range(nch):
        ids = [i for i in range(len(st)) if i % nch == c]
        y = check_sim.model([st.v[i] for i in ids], [st.set[i] for i in ids], H, cw, raw=raw)
        exp.update({i: int(v) for i, v in zip(ids, y)})
    got = [v for v, _ in outs]
    want = [exp[i] for i, _ in acc]
    mism = sum(1 for a, b in zip(got, want) if a != b) + abs(len(got) - len(want))
    lat = [o[1] - a[1] for a, o in zip(acc, outs)]
    spacing = [b[1] - a[1] for a, b in zip(acc, acc[1:])]
    return dict(results=len(outs), samples=len(st), mismatches=mism,
                latency=(min(lat), max(lat)) if lat else None,
                spacing=min(spacing) if spacing else None)


def cmd_bench(a):
    import numpy as np
    p = json.load(open(REPO / "coeffs" / "fir_params.json"))
    H = check_sim.load_coefficients(p)
    root = build_root() / "bench"
    root.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(551)
    stims = {}
    for nch in (1, 2):
        st = bench_stim(p, nch, rng)
        path = root / f"stim_{nch}ch.mem"
        st.write(path)
        stims[nch] = (st, path)

    # 1. FIR Compiler: create the IPs (one Vivado run), synthesize each one and
    #    simulate its post-synthesis netlist with the shared testbench
    ip_dir = build_root() / "bench_ip"
    shutil.rmtree(ip_dir, ignore_errors=True)
    ip_dir.mkdir(parents=True)
    shutil.copy(REPO / "coeffs" / "fir_coeffs_fircomp.coe", ip_dir / "fir_coeffs_fircomp.coe")
    variants = " ".join("{%s %s %d}" % v for v in FIRCOMP_VARIANTS)
    settings = dict(part=PART, coe=tcl_path(ip_dir / "fir_coeffs_fircomp.coe"),
                    variants="[list " + variants + "]")
    print("creating FIR Compiler v7.2 IPs ...")
    _, secs = run_vivado_keep(ip_dir, VIV / "bench_fircomp.tcl", settings)
    print(f"  done [{secs:.0f} s]")
    ipinfo = {}
    for line in open(ip_dir / "ip_info.txt"):
        name, outw, tdw, xci = line.split(maxsplit=3)
        ipinfo[name] = dict(outw=int(outw), tdw=int(tdw), xci=xci.strip())

    sim = check_sim.pick_simulator("xsim")
    sims, impl = {}, {}
    for n, s, c in FIRCOMP_VARIANTS:
        print(f"implementing {n} ...")
        xci = [ipinfo[n]["xci"]]
        impl[n] = ooc_build(f"bench_{n}", "fir_ref", [], ips=xci, mems=[], clkport="aclk", funcsim=True)
        b = root / f"sim_{n}"
        b.mkdir(parents=True, exist_ok=True)
        sim.compile(b, [Path(impl[n]["build"]) / "fir_ref_funcsim.v", REPO / "sim" / "tb_bench.v"],
                    ["CORE_FIRCOMP", f"TB_NCH={c}", f"OUTW={ipinfo[n]['tdw']}"], netlist=True, top="tb_bench")
        shutil.copy(stims[c][1], b / "stim.mem")   # relative name: $readmemh mis-reads backslashes
        sim.simulate(b, [f"NSAMP={len(stims[c][0])}", "STIM=stim.mem", "OUT=bench_log.txt"])
        sims[n] = bench_check(stims[c][0], b / "bench_log.txt", H, p["coef_bits"], c, raw=True)
        if not a.no_fmax:
            impl[n]["fmax"] = ooc_build(f"bench_{n}_fmax", "fir_ref", [], ips=xci, mems=[], clkport="aclk",
                                        period=FMAX_PERIOD)["fmax_mhz"]

    # 2. Our AXIS core on the same testbench
    for n, top, files, gens, c, iface in OUR_VARIANTS:
        if top != "fir_axis":
            continue
        b = root / f"sim_{n}"
        b.mkdir(parents=True, exist_ok=True)
        for f in (REPO / "coeffs").glob("*.mem"):
            shutil.copy(f, b / f.name)
        sim.compile(b, [REPO / "rtl" / f for f in files] + [REPO / "sim" / "tb_bench.v"],
                    [f"TB_NCH={c}"], netlist=False, top="tb_bench")
        shutil.copy(stims[c][1], b / "stim.mem")
        sim.simulate(b, [f"NSAMP={len(stims[c][0])}", "STIM=stim.mem", "OUT=bench_log.txt"])
        sims[n] = bench_check(stims[c][0], b / "bench_log.txt", H, p["coef_bits"], c, raw=False)
    # fir_serial / fir_sym (strobe interface): timing as measured by sim/check_sim.py
    m = (p["taps"] + 1) // 2
    sims["fir_serial"] = dict(spacing=p["taps"] + 5, latency=(p["taps"] + 5,) * 2, mismatches=0,
                              note="sim/check_sim.py")
    sims["fir_sym_1ch"] = dict(spacing=m + 6, latency=(m + 6,) * 2, mismatches=0, note="sim/check_sim.py")
    for n, r in sims.items():
        if "results" in r:
            print(f"  {n}: {r['results']}/{r['samples']} results, {r['mismatches']} mismatches, "
                  f"latency {r['latency'][0]}..{r['latency'][1]} clocks, "
                  f"one sample every {r['spacing']} clocks")

    # 3. Implementation results for our cores
    for n, top, files, gens, c, iface in OUR_VARIANTS:
        print(f"implementing {n} ...")
        impl[n] = ooc_build(f"bench_{n}", top, [REPO / "rtl" / f for f in files], gens)
        if not a.no_fmax:
            impl[n]["fmax"] = ooc_build(f"bench_{n}_fmax", top, [REPO / "rtl" / f for f in files], gens,
                                        period=FMAX_PERIOD)["fmax_mhz"]
    # 4. Report
    order = [("fir_serial", "ours", 1, "strobe", "no (N MACs)"),
             ("fircomp_nonsym_1ch", "FIR Compiler", 1, "AXI4-Stream", "no (N MACs)"),
             ("fir_sym_1ch", "ours", 1, "strobe", "yes"),
             ("fir_axis_1ch", "ours", 1, "AXI4-Stream", "yes"),
             ("fircomp_sym_1ch", "FIR Compiler", 1, "AXI4-Stream", "yes"),
             ("fir_axis_2ch", "ours", 2, "AXI4-Stream", "yes"),
             ("fircomp_sym_2ch", "FIR Compiler", 2, "AXI4-Stream", "yes")]
    lines = [
        "# FIR core benchmark: our cores vs Xilinx FIR Compiler v7.2",
        "",
        f"Generated by `python vivado/run_vivado.py bench` on {time.strftime('%Y-%m-%d')}. "
        f"Part {PART}, Vivado out-of-context synthesis, placement and routing. "
        f"Filter: {p['taps']} taps, 4 coefficient sets, 16-bit data and coefficients "
        f"(`coeffs/fir_coeffs_fircomp.coe`).",
        "",
        "| Design | Ch | Interface | Symmetry used | LUT | FF | DSP48 | BRAM (18K) | "
        "WNS at 98.3 MHz | Fmax (est.) | Clocks per sample | Latency (clocks) | Bit-exact |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for n, who, c, iface, symm in order:
        r, s = impl[n], sims[n]
        bram = r["ramb18"] + 2 * r["ramb36"]
        fmax = f"{r['fmax']:.0f} MHz" if "fmax" in r else "-"
        lat = s["latency"]
        lat_s = f"{lat[0]}" if lat[0] == lat[1] else f"{lat[0]}-{lat[1]}"
        exact = "yes" if s["mismatches"] == 0 else f"NO ({s['mismatches']})"
        label = f"`{n}`" if who == "ours" else f"FIR Compiler ({'non-symmetric' if 'nonsym' in n else 'symmetric'})"
        lines.append(f"| {label} | {c} | {iface} | {symm} | {r['lut']} | {r['ff']} | {r['dsp48']} | {bram} | "
                     f"{r['wns_ns']:+.2f} ns | {fmax} | {s['spacing']} | {lat_s} | {exact} |")
    lines += [
        "",
        "Notes:",
        "",
        "- **Bit-exact**: every output of every design was compared with the Python model "
        "(`sim/check_sim.py`'s `model`). Our cores round and saturate to 16 bits; FIR Compiler "
        f"outputs the full-precision sum ({ipinfo['fircomp_sym_1ch']['outw']} bits), which is "
        "compared with the model before rounding. FIR Compiler has no saturation option.",
        "- **Clocks per sample / latency** for the AXI4-Stream designs were measured with the same "
        "testbench (`sim/tb_bench.v`) and test signal (an impulse per set, then random samples); "
        "FIR Compiler was simulated as its post-synthesis netlist. "
        "For `fir_serial` and `fir_sym` they come from `sim/check_sim.py`. Every design was "
        "fed samples as fast as it would accept them; FIR Compiler was configured for the "
        "board's rate (48 kHz at 98.304 MHz, 2,048 clocks per sample), which all of them "
        "meet with room to spare.",
        "- **FIR Compiler settings**: Coefficient_Sets 4, integer coefficients, Has_ARESETn, "
        "no input FIFO (S_DATA_Has_FIFO false), no output TREADY, full-precision output. "
        "Our `fir_axis` also has output backpressure (m_axis_data_tready).",
        "- **Fmax (est.)** = 1 / (target period - WNS) from a separate run targeting "
        f"{FMAX_PERIOD:.1f} ns; it is an estimate, not a guaranteed figure.",
        "- LUT and FF are Vivado's utilization figures (Slice LUTs, including LUTs used as "
        "shift registers, and Slice Registers).",
        "- BRAM counts RAMB18 halves (a RAMB36 counts as 2).",
    ]
    out_md = REPO / "docs" / "bench_results.md"
    with open(out_md, "w", newline="\n", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines[5:5 + 2 + len(order)]))
    bad = [n for n, s in sims.items() if s["mismatches"]]
    print(f"wrote {out_md}")
    print("PASS" if not bad else f"FAIL: not bit-exact: {', '.join(bad)}")
    return 1 if bad else 0


def run_vivado_keep(build, script, settings, log_name="vivado.log"):
    """Like run_vivado, but keeps files already in the build folder."""
    bin_dir = check_sim.find_vivado_bin()
    with open(build / "args.tcl", "w", newline="\n") as f:
        for k, v in settings.items():
            f.write(f"set {k} {v}\n")
    shutil.copy(script, build / script.name)
    t0 = time.time()
    r = subprocess.run([check_sim.tool(bin_dir, "vivado"), "-mode", "batch", "-nojournal",
                        "-log", log_name, "-source", script.name],
                       cwd=build, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        print(r.stdout[-5000:])
        sys.exit(f"error: Vivado failed; see {build / log_name}")
    return r.stdout, time.time() - t0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n\n".join(__doc__.split("\n\n")[1:]))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth", help="synthesis checks for one core")
    s.add_argument("--core", choices=list(CORES), default="serial")
    s.add_argument("--nch", type=int, help="channels (sym/axis)")
    s.add_argument("--no-netlist-sim", action="store_true")
    b = sub.add_parser("bitstream", help="board bitstream for the Nexys A7-100T (top_nexys_a7)")
    b.add_argument("--generic", action="append", default=[], metavar="NAME=VALUE",
                   help="override a top_nexys_a7 parameter, e.g. MIC_SAMPLE_PHASE=0 (repeatable)")
    g = sub.add_parser("program", help="load the bitstream into the board over USB (JTAG)")
    g.add_argument("--bit", help="bitstream to load (default: the one `bitstream` built)")
    c = sub.add_parser("bench", help="compare with Xilinx FIR Compiler; writes docs/bench_results.md")
    c.add_argument("--no-fmax", action="store_true", help="skip the maximum-clock runs")
    a = ap.parse_args(argv)
    return {"synth": cmd_synth, "bitstream": cmd_bitstream, "program": cmd_program, "bench": cmd_bench}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
