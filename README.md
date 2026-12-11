# FPGA-based FIR Audio Filter

FIR Filter Team Project for EC551 (Fall 2026) with Francis, Tanner, Alex and Dill.

**Demo Video:**  [Final Demo Video](https://drive.google.com/file/d/1fxQGP0Lq9xmNsaSTzBnwmcwA-dK0Nqu0/view?usp=drive_link)

**Project Description:**  A real-time digital filter you can hear and see. Sound from the board's microphone, or audio sent from a laptop, goes into an FPGA. A low-pass FIR filter removes the high frequencies, and the result plays on headphones plugged into the board. The board also streams every input and output sample to the laptop, where a live dashboard plots them next to the output a Python model predicts and counts any sample that differs by even one bit.

On the board:
- **SW0** switches between raw and filtered audio.
- **SW1–2** choose the cutoff: 1, 2, 4 or 8 kHz.
- **SW3** chooses the input: microphone or laptop.
- **SW4–5** set the microphone gain.
- **The LEDs** show the output level; the 8-digit display shows the input and the cutoff.

The laptop can also play the output and record it as WAV files. See [Features and controls](#features-and-controls).

What's in the repository:
- **Filter design (Python):** `design/fir_design.py` designs four 371-tap low-pass filters (Kaiser window), rounds them to 16 bits, checks them, and writes the files the hardware uses.
- **Filter cores (Verilog), one DSP slice each:** `fir_serial` (one multiply per tap), `fir_sym` (uses symmetry to do half as many, multi-channel) and `fir_axis` (`fir_sym` with AXI4-Stream ports).
- **Board design (Verilog):** microphone front end, headphone modulator, UART link, clocking, switches, LEDs and display.
- **Laptop software (Python):** the live dashboard (`host/dashboard.py`) and a WAV-file checker (`host/run_file.py`).
- **Verification:** bit-exact simulations of every part, post-synthesis netlist checks, software tests, and a benchmark against Xilinx FIR Compiler.

The target is a **Digilent Nexys A7-100T**, with no extra hardware: the microphone, headphone output and USB-UART are all on the board. The filter cores work on any FPGA with a multiplier and block RAM.

| Status | |
| --- | --- |
| Simulation | Every test passes; see [Verification](#verification) |
| Bitstream | Builds, meets timing at 98.3 MHz, no DRC errors |
| Hardware | Runs on the Nexys A7-100T: 0 mismatches against the model in 2.5 million live samples (60 s) |

## Features and controls

### Switches and button

Settings are debounced (10 ms) and take effect from the next sample.

| Control | Function |
| --- | --- |
| SW0 | Bypass. Down: filtered. Up: unfiltered, with the same timing, for a direct A/B comparison |
| SW2:SW1 | Cutoff: 00 = 1 kHz, 01 = 2 kHz, 10 = 4 kHz, 11 = 8 kHz (set in `coeffs/fir_params.vh`) |
| SW3 | Input. Down: on-board microphone. Up: laptop |
| SW5:SW4 | Microphone gain: 0, +12, +24, +36 dB. Too much gain clips cleanly (saturates) |
| CPU_RESET | Reset |

### Display and LEDs

| Indicator | Shows |
| --- | --- |
| LED0–15 | Output level, 3 dB per LED: LED0 at −45 dB, LED15 at full scale |
| Left 4 digits | The input: `nIC` (microphone) or `PC` (laptop) |
| Right 4 digits | The cutoff in Hz (`1000` … `8000`), or `bYP` in bypass |
| Rightmost decimal point | An error in the last 0.5 s: in laptop mode, the buffer ran dry or overflowed or a packet was bad (a flash when the laptop stops sending is normal); in either mode, the filter missed a sample (should never happen) |

### Inputs and outputs

| Input | Selected by | Details |
| --- | --- | --- |
| On-board PDM microphone | SW3 down | 48 kHz, 16-bit; gain set by SW4–5 |
| Laptop, over the USB cable | SW3 up | A tone, a sweep, noise, a WAV file (looping) or the laptop's microphone. Any WAV file is converted to 48 kHz mono |

| Output (all at once) | Details |
| --- | --- |
| Headphone jack | Mono, always on |
| Live dashboard | Every input and output sample, plotted against the Python model |
| Laptop speakers | Dashboard **Play**: output, input or expected output, about 0.5 s behind the board (a large buffer keeps it smooth) |
| WAV recordings | Dashboard **Record WAV**, or `run_file.py` |

**The dashboard:**
- **Scope:** the last 20 ms of the input, the board's output and the model's expected output. The dashed expected line sits exactly on the output while the board is bit-exact.
- **Spectrum:** input and output, plus where the output should be according to the designed response.
- **Board panel:** input, filter setting, packet rate, lost packets and error flags.
- **Bit-exact check:** outputs compared with the model, and how many differed.
- **Laptop audio:** the source played when SW3 is up. With the laptop's microphone, use headphones to avoid feedback.
- **Hover** to read values; **Freeze plots** holds the picture.

### Recording

- **Record WAV** (dashboard): click to start and stop. Writes `input.wav`, `output.wav` and `expected.wav` (48 kHz mono, sample-aligned) to `recordings/<date-time>/`. Switch changes during recording are included.
- **`run_file.py`:** runs a whole WAV file through the board (SW3 up), saves `<name>_filtered.wav`, and reports whether every output was bit-exact.
- **Lost bytes:** Windows' USB serial driver occasionally drops a few bytes, so a recording can be a few ms short with a faint tick. `run_file.py` reports this as a failure. Setting the COM port's FTDI latency timer to 1 ms helps.

### Commands

```bash
pip install -r host/requirements.txt                # once

python vivado/run_vivado.py program                 # load the bitstream (lost at power-off)
python host/dashboard.py --list-ports               # find the board's COM port

python host/dashboard.py --port COM3                # live dashboard
python host/dashboard.py --port COM3 --capture capture.bin   # ... also saving the raw bytes
python host/dashboard.py --replay capture.bin       # play a capture back, no board needed
python host/dashboard.py --simulate                 # no board: a model of it

python host/run_file.py --port COM3 song.wav        # -> song_filtered.wav
python host/run_file.py --port COM3 song.wav -o out.wav
python host/run_file.py --simulate song.wav --sim-set 2      # against the model, set 0-3
```

Use your own port in place of `COM3` (`/dev/ttyUSB1` on Linux). `run_file.py` exits with status 1 on any mismatch, lost sample or board error.

## Repository layout

```
design/        fir_design.py: coefficient design; fir_model.py: bit-exact Python model of the filter
coeffs/        generated by fir_design.py; do not edit by hand
               fir_coeffs.mem, fir_coeffs_sym.mem   ROM images (full / half of each symmetric set)
               fir_coeffs.coe, fir_coeffs_fircomp.coe   for Vivado IP and the FIR Compiler benchmark
               fir_coeffs.csv, response.csv         coefficients and magnitude response
               fir_params.vh, fir_params.json       parameters for the RTL and the scripts
rtl/           fir_serial.v, fir_sym.v, fir_axis.v              filter cores
               top_nexys_a7.v                                   board top level
               pdm_mic.v, audio_pwm.v                           microphone in, headphones out
               uart_rx.v, uart_tx.v, host_in.v, host_out.v      laptop link
               clock_gen.v, frame_timer.v, debounce.v, level_meter.v, seg7_display.v
constraints/   nexys_a7_100t.xdc
host/          dashboard.py, run_file.py, fir_link.py (link, parser, pacing, board model), test_link.py
sim/           check_sim.py + tb_fir.v      core tests
               check_mic.py + tb_mic.v      microphone front end
               check_pwm.py + tb_pwm.v      headphone modulator
               check_top.py + tb_top.v      whole board
               audio_models.py, models/, tb_bench.v
vivado/        run_vivado.py: synthesis checks, bitstream, benchmark
docs/          system diagram, benchmark results, proposal slides, final presentation slides, demo presentation slides
plots/         fpga_filter_plot.py

```

## System diagram

```mermaid
flowchart LR
    MIC["<b>On-board microphone</b><br/>ADMP421, PDM<br/>M_CLK / M_DATA"]
    PCI["<b>Laptop: audio in</b><br/>USB-UART (FT2232)<br/>tone, file or laptop mic"]
    PCO["<b>Laptop: dashboard</b><br/>same USB cable<br/>plots, bit-exact check,<br/>play, record"]
    HP["<b>Headphone jack</b><br/>analog low-pass<br/>+ amplifier"]

    subgraph FPGA["<b>Nexys A7-100T FPGA</b><br/>top_nexys_a7.v"]
        PDM["<b>pdm_mic</b><br/>CIC ÷ 64, DC block,<br/>gain 0–36 dB"]
        HIN["<b>host_in</b><br/>uart_rx, 16,384-sample<br/>FIFO (block RAM)"]
        SEL{{"<b>Source</b><br/>mic or laptop"}}
        FIR["<b>fir_axis · fir_sym</b><br/>371-tap low-pass<br/>1 channel, 1 DSP slice<br/>with pre-adder"]
        ROM[("<b>Coefficient ROM</b><br/>4 sets × 186 taps<br/>(symmetric: half stored)<br/>fir_coeffs_sym.mem")]
        MUX{{"<b>Bypass mux</b><br/>raw or filtered"}}
        PWM["<b>audio_pwm</b><br/>2nd-order ΔΣ<br/>3.072 MHz"]
        HOUT["<b>host_out</b><br/>uart_tx, one 6-byte<br/>packet per sample"]
        CLK["<b>clock_gen</b><br/>MMCM<br/>100 → 98.3 MHz"]
        FT["<b>frame_timer</b><br/>2,048 clocks<br/>per sample"]
        DB["<b>debounce</b> × 6<br/>10 ms"]
        MET["<b>level_meter</b><br/>3 dB per LED"]
        SEG["<b>seg7_display</b><br/>source, cutoff"]
    end

    OSC["<b>100 MHz</b><br/>oscillator"]
    BTN["<b>CPU_RESET</b><br/>button"]
    SW["<b>SW0</b> bypass<br/><b>SW1–2</b> cutoff 1/2/4/8 kHz<br/><b>SW3</b> source<br/><b>SW4–5</b> mic gain"]
    LEDS["<b>LED0–15</b><br/>output level"]
    DISP["<b>8-digit display</b><br/>nIC / PC · cutoff or bYP<br/>dp: error"]

    %% solid: audio samples and coefficients (links 0-13)
    MIC -- "M_DATA: PDM bits<br/>(M_CLK 3.072 MHz<br/>from the FPGA)" --> PDM
    PCI -- "UART: samples<br/>(SW3 up)" --> HIN
    PDM -- "mic" --> SEL
    HIN -- "laptop" --> SEL
    SEL -- "x, AXI4-Stream<br/>48 kHz" --> FIR
    FIR -- "filtered" --> MUX
    SEL -- "raw" --> MUX
    MUX -- "y" --> PWM
    PWM -- "AUD_PWM<br/>open-drain" --> HP
    MUX -- "y" --> HOUT
    SEL -- "x" --> HOUT
    HOUT -- "UART: x, y, status<br/>every sample" --> PCO
    ROM -- "taps" --> FIR
    MUX -- "level" --> MET

    %% dashed: clocks and timing (links 14-16)
    OSC --> CLK
    CLK -- "98.3 MHz to<br/>every block" --> FT
    FT -- "frame position" --> SEL

    %% dotted: control and display signals (links 17-26)
    BTN -- "reset" --> CLK
    SW --> DB
    DB -- "set select<br/>(AXIS config)" --> ROM
    DB -- "bypass" --> MUX
    DB -- "source" --> SEL
    DB -- "gain" --> PDM
    DB -- "source, set, bypass" --> SEG
    MET --> LEDS
    SEG --> DISP
    HIN -- "FIFO ran dry,<br/>bad packet" --> SEG

    %% legend (links 27-29); the invisible link (30) places it bottom right
    subgraph LEGEND["<b>Legend</b>"]
        direction LR
        KS1[" "] -- "<b>Solid</b>: audio, coefficients" --> KS2[" "]
        KD1[" "] -- "<b>Dashed</b>: clocks, timing" --> KD2[" "]
        KT1[" "] -- "<b>Dotted</b>: control, display" --> KT2[" "]
        KB["<b>Blue</b>: FPGA logic"]
        KR["<b>Red</b>: FIR filter core<br/>and coefficients"]
        KY["<b>Yellow</b>: outside the FPGA<br/>board parts, laptop"]
    end
    DISP ~~~ LEGEND

    linkStyle 0,1,2,3,4,5,6,7,8,9,10,11,12,13,27 stroke:#333,stroke-width:2.5px
    linkStyle 14,15,16,28 stroke:#555,stroke-width:1.6px,stroke-dasharray:9 5
    linkStyle 17,18,19,20,21,22,23,24,25,26,29 stroke:#555,stroke-width:1.6px,stroke-dasharray:2 4

    classDef blue fill:#dbe9fb,stroke:#2f6fb5,stroke-width:1.5px,color:#111
    classDef red fill:#f8d4d1,stroke:#c0392b,stroke-width:2.5px,color:#111
    classDef yellow fill:#fff2bf,stroke:#c99a06,stroke-width:1.5px,color:#111
    classDef blank fill:none,stroke:none,color:#fff
    class PDM,HIN,SEL,MUX,PWM,HOUT,CLK,FT,DB,MET,SEG,KB blue
    class FIR,ROM,KR red
    class MIC,PCI,PCO,HP,OSC,BTN,SW,LEDS,DISP,KY yellow
    class KS1,KS2,KD1,KD2,KT1,KT2 blank
    style FPGA fill:#f7f7f7,stroke:#888,stroke-width:1.5px,color:#111
    style LEGEND fill:#ffffff,stroke:#888,stroke-width:1px,color:#111
```

The laptop appears twice because one USB cable carries audio both ways. The source is [`docs/system_diagram.mmd`](docs/system_diagram.mmd); `python docs/render_diagram.py` renders [`docs/system_diagram.png`](docs/system_diagram.png) (needs Chrome or Edge and an internet connection).

## How it works

**One audio frame** is 20.8 µs (48 kHz) = 2,048 system clocks. `frame_timer` counts the position 0–2,047:

| Position | What happens |
| --- | --- |
| 0 | Switch settings latched; in laptop mode, one sample taken from the FIFO |
| 4 | x chosen: the microphone sample or the laptop sample |
| 5 | x goes into `fir_axis`; the result comes out 193 clocks later |
| ≈ 200 | y = filter result (or x in bypass), sent to the headphones, the level meter and the laptop |
| ≈ 200–2,120 | The 6-byte packet goes out over the UART |

Latency: microphone to headphones is one frame (21 µs) plus the filter's 3.85 ms group delay. Laptop audio is buffered 171 ms on the board (see below).

`clock_gen` makes the 98.304 MHz clock from the 100 MHz oscillator and holds everything in reset until it is stable.

### The microphone (`pdm_mic.v`)

The ADMP421 microphone outputs a 1-bit PDM stream:

1. **Clock:** `M_CLK` = 98.304 MHz ÷ 32 = **3.072 MHz**, exactly 64 bits per frame.
2. **Capture:** each bit is synchronized and captured just before the rising edge (`MIC_SAMPLE_PHASE`).
3. **Decimation:** a 5th-order CIC filter decimates by 64, in exact integer arithmetic.
4. **Scaling, DC blocker, gain:** scaled to 16 bits, a 7.5 Hz high-pass removes the DC offset, then SW4–5 gain with saturation.

Speech at arm's length is around −60 dBFS at 0 dB gain, so **use +36 dB (SW4 and SW5 up) for a voice**. The CIC droops by up to 2 dB at 8 kHz.

### The headphone output (`audio_pwm.v`)

- **Modulator:** a 2nd-order delta-sigma modulator turns 0.75 × y into a 1-bit stream at 3.072 MHz (64 bits per sample). The slower rate means fewer edges on the open-drain pin, so less distortion.
- **Pins:** `AUD_PWM` is driven low or released; `AUD_SD` high enables the amplifier.
- **Quality:** 73 dB signal-to-noise in a 16 kHz band (simulated through a model of the board's analog filter).

### The laptop link

`host_in.v`, `host_out.v` and `host/fir_link.py` use the board's USB-UART: the same cable that powers and programs the board. It runs 8N1 at **3.072 Mbaud** (98.304 MHz ÷ 32). The FT2232 actually makes 3.0968 Mbaud, 0.8% off, which a UART tolerates.

**Board → laptop:** one 6-byte packet per sample (94% of the link).

| Byte | Content |
| --- | --- |
| 0 | sync: `0xA` in the high nibble, sequence number bits 5..2 in the low nibble |
| 1 | status: [7:6] coefficient set, [5] bypass, [4] source is the laptop, [3] error since the last packet, [2] x was taken from the laptop FIFO, [1:0] sequence number bits 1..0 |
| 2–3 | x, the filter's input (signed 16-bit, big-endian) |
| 4–5 | y, the output for that sample |

Each packet carries the settings that sample actually used, so the bit-exact check never depends on when a switch moved. The laptop locks on after 8 good packets in a row.

**Lost bytes:** Windows' USB driver occasionally drops a run of bytes. The parser only trusts a packet once the next one confirms it, so damaged packets are skipped, not counted as mismatches. The lost-packet count is modulo 64, so long runs are under-counted.

**Laptop → board (SW3 up):** one 4-byte packet per sample: `0x5A`, an 8-bit sequence number, and the sample.

- **FIFO:** a 16,384-sample (341 ms) block-RAM FIFO. The board takes one sample per frame, so **the board's clock sets the sample rate**.
- **Pacing:** the laptop keeps 8,192 samples (171 ms) queued. This much rides out Windows' USB stalls of up to about 100 ms.
- **Counting what the board took:** the laptop matches the x values the board sends back against what it sent, so lost bytes in either direction can't make it fall behind. The test tone has a 1-LSB dither so the match is never ambiguous.
- **Start and running dry:** playback starts at 1,024 samples. If the FIFO runs dry, the board plays silence, flags an error, and waits for 1,024 samples again. Selecting the microphone empties the FIFO.

## Filter

### Filter at a glance

Measured on the rounded coefficients (`coeffs/fir_params.json`).

| Parameter | Value |
| --- | --- |
| Sample rate | 48 kHz |
| Type | Linear-phase low-pass, Kaiser window (β = 5.984), 371 taps |
| Cutoffs (−6 dB) | 1, 2, 4, 8 kHz (−3 dB at 944, 1944, 3944, 7944 Hz) |
| Transition width | 500 Hz |
| Stopband attenuation | 63.0–63.7 dB (spec: 60 dB) |
| Passband ripple | ≤ 0.015 dB |
| Group delay | 185 samples = 3.85 ms |
| Coefficients | 16-bit signed Q1.15 |
| Peak gain | Σ\|h\| up to 2.36, so the cores saturate instead of wrapping |

### The filter cores

All three give bit-identical results, checked against the same Python model. The board uses `fir_axis` with one channel.

| | `fir_serial` | `fir_sym` | `fir_axis` |
| --- | --- | --- | --- |
| Method | One multiply-accumulate per tap | Adds the two samples that share a coefficient (DSP48 pre-adder), then multiplies | `fir_sym` with AXI4-Stream ports |
| Clocks per sample (N = 371) | 376 | 192 | 193 |
| Channels | 1 | `NCH` (any number) | `NCH` (default 2; the board uses 1) |
| Coefficient ROM | 4 × 512 words | 4 × 256 words | as `fir_sym` |
| Resources at 98.3 MHz (Artix-7 100T) | 92 LUT, 73 FF, 1 DSP48, 1 RAMB36 + 1 RAMB18 | 105 LUT, 76 FF, 1 DSP48, 2 RAMB18 (1 ch) | 121 LUT, 107 FF, 1 DSP48, 2 RAMB18 (2 ch) |
| Timing slack at 98.3 MHz | +4.7 ns | +4.9 ns | +4.8 ns |

Resources come from `python vivado/run_vivado.py synth`; clocks per sample from `sim/check_sim.py`.

Common to all three:
- **Rounding and saturation:** rounded half up and saturated to 16 bits. The rounding constant is loaded with the first product, so no extra adder.
- **Coefficient set:** latched with each sample, so a change mid-calculation can't mix two sets.
- **Reset:** clears the delay line (512 clocks per channel, `busy` high).
- **Overrun:** a sample arriving while busy is dropped and sets `overrun`. `fir_axis` never drops: it holds `tready` low instead.
- **Parameter checks:** invalid parameters stop simulation and synthesis with an error.

**`fir_serial` and `fir_sym` ports**

| Port | Dir | Width | Description |
| --- | --- | --- | --- |
| `clk` | in | 1 | System clock |
| `rst` | in | 1 | Synchronous reset, active high |
| `in_valid` | in | 1 | One-cycle strobe when a new sample arrives |
| `in_sample` | in | 16 | Signed sample, Q1.15 |
| `in_ch` | in | `CHW` | `fir_sym` only: channel of `in_sample` |
| `set_sel` | in | 2 | Coefficient set, latched with each sample |
| `out_valid` | out | 1 | One-cycle strobe when the result is ready |
| `out_sample` | out | 16 | Result, rounded and saturated |
| `out_ch` | out | `CHW` | `fir_sym` only: channel of `out_sample` |
| `busy` | out | 1 | High while filtering or clearing |
| `overrun` | out | 1 | Sticky: a sample was dropped; cleared by reset |

Parameters: `N`, `CW` and `LW` default to `coeffs/fir_params.vh`; `DW` = 16, `AW` = 40, `COEF_FILE` names the ROM image; `fir_sym` adds `SLW` and `NCH`.

**`fir_axis` ports** (named as in Xilinx FIR Compiler)

| Port | Width | Description |
| --- | --- | --- |
| `clk`, `rst` | 1 | Clock; synchronous reset, active high |
| `s_axis_data_tdata`, `_tuser`, `_tvalid`, `_tready` | 16, `CHW`, 1, 1 | Input samples; `tuser` = channel |
| `s_axis_config_tdata`, `_tvalid`, `_tready` | 8, 1, 1 | `tdata[1:0]` = coefficient set, from the next sample |
| `m_axis_data_tdata`, `_tuser`, `_tvalid`, `_tready` | 16, `CHW`, 1, 1 | Results; held until `tready` |
| `overrun` | 1 | Debug: stays 0 |

### Board design

| Block | Detail |
| --- | --- |
| Clocking | One clock domain at 98.305 MHz (MMCM: × 7.25, ÷ 7.375, +11 ppm). Mic clock and UART bit time are both ÷ 32 |
| Bypass | y = x with the same timing as the filtered path, so SW0 switches between two time-aligned signals |
| Reset | CPU_RESET, or the MMCM not yet locked |
| Controls | Each switch is synchronized and debounced (10 ms) |
| LEDs | Peak output level over 21 ms; rises at once, falls 3 dB per 85 ms |

## Hardware

| Item | Purpose |
| --- | --- |
| Digilent Nexys A7-100T (`xc7a100tcsg324-1`) | Runs the design |
| Micro-USB cable | Power, programming and the laptop link (**PROG UART** port) |
| Headphones or a powered speaker | Plug into the board's 3.5 mm jack |
| Laptop with Python 3 | Dashboard and laptop audio (Windows, Linux or macOS) |

For a Nexys A7-50T, change `PART` in `vivado/run_vivado.py` to `xc7a50tcsg324-1`.

### Pin assignments

From `constraints/nexys_a7_100t.xdc` (Digilent's master XDC).

| Signal | Pin | Board label | Signal | Pin | Board label |
| --- | --- | --- | --- | --- | --- |
| `CLK100MHZ` | E3 | 100 MHz oscillator | `CPU_RESETN` | C12 | CPU_RESET button |
| `SW[0]` | J15 | SW0: bypass | `M_CLK` | J5 | microphone clock |
| `SW[1]` | L16 | SW1: cutoff bit 0 | `M_DATA` | H5 | microphone data |
| `SW[2]` | M13 | SW2: cutoff bit 1 | `M_LRSEL` | F5 | microphone channel select (low) |
| `SW[3]` | R15 | SW3: source (up = laptop) | `AUD_PWM` | A11 | audio output (open-drain) |
| `SW[4]` | R17 | SW4: mic gain bit 0 | `AUD_SD` | D12 | audio amplifier enable |
| `SW[5]` | T18 | SW5: mic gain bit 1 | `UART_TXD_IN` | C4 | UART, laptop → board |
| `LED[15:0]`, `SEG`, `DP`, `AN[7:0]` | see XDC | LEDs, display | `UART_RXD_OUT` | D4 | UART, board → laptop |

## Step-by-step setup

Run all commands from the repository root.

### 1. Install the tools

- **Python 3:** `pip install -r requirements.txt` (design script and tests) and `pip install -r host/requirements.txt` (laptop software).
- **AMD Vivado** (free Standard edition; built with 2025.2 on Windows). It includes the **xsim** simulator the tests use. The scripts find Vivado on `PATH` or in the usual install folders.
- **Icarus Verilog** (optional, untested in this version): `python sim/check_sim.py --sim iverilog`.

Build output goes to `sim/build/` and `vivado/build/`, or to `%TEMP%\bu-ec551-fir-build` if the repository is in OneDrive (which locks simulator files). Set `FIR_BUILD_DIR` to choose another folder.

### 2. Design the coefficients (optional)

The coefficient files are already in `coeffs/`. Regenerate them only to change the filter:

```bash
python design/fir_design.py                                   # default: 371 taps from a 60 dB, 500 Hz spec
python design/fir_design.py --cutoffs 1500 3000 --taps 255    # your cutoffs and tap count
python design/fir_design.py --taps 201 --transition 1400      # tap count and transition width
python design/fir_design.py --help
```

Tap count, transition width and attenuation are linked: give any two and the script works out the third. It refuses to write files (exit status 1) if a set misses its spec after rounding, a coefficient doesn't fit, a cutoff doesn't fit below fs/2, or the filter wouldn't fit in the clocks available. `--force` writes them anyway. Expected output with the defaults:

```
taps=371 beta=5.984 delay=185 samples (3.85 ms)
set 0: fc=1000 fp=750 fstop=1250 ripple=0.0149 dB stop=63.4 dB f-3dB=944 dc=1.00021 max|h|=1365 sum|h|=1.660
set 1: fc=2000 fp=1750 fstop=2250 ripple=0.0125 dB stop=63.5 dB f-3dB=1944 dc=0.99988 max|h|=2730 sum|h|=1.936
set 2: fc=4000 fp=3750 fstop=4250 ripple=0.0121 dB stop=63.0 dB f-3dB=3944 dc=1.00009 max|h|=5461 sum|h|=2.193
set 3: fc=8000 fp=7750 fstop=8250 ripple=0.0135 dB stop=63.7 dB f-3dB=7944 dc=1.00040 max|h|=10923 sum|h|=2.359
cycle budget: 2048 clocks/sample; fir_serial (mono) needs 376, fir_axis/fir_sym (2 channels) needs 386
```

### 3. Simulate

**Core tests** (about a minute each):

```bash
python sim/check_sim.py                      # fir_serial
python sim/check_sim.py --core sym           # fir_sym, 1 channel
python sim/check_sim.py --core sym --nch 2   # fir_sym, 2 channels
python sim/check_sim.py --core axis          # fir_axis, 2 channels
python sim/check_sim.py --core axis --nch 1  # fir_axis, 1 channel (as on the board)
```

Every output sample is compared with the Python model; any difference fails.

| Test | What it checks |
| --- | --- |
| `impulse` | An impulse returns exactly −h for every set |
| `tones` | Passband tones within 0.1 dB, stopband tones below −60 dB |
| `random` | 20,000 full-scale random samples, the set changing every sample |
| `worst_case` | Each set's maximum-gain input: saturation and accumulator headroom |
| `crosstalk` | (2 channels) a silent channel stays exactly 0 |
| `overrun` | Samples sent while busy are dropped and flagged |
| `reset` | After a reset, the output matches a filter starting from zero |
| `backpressure` | (`fir_axis`) random stalls; nothing lost or repeated |

Output for `fir_serial`:

```
  PASS  impulse       1504 results, 0 mismatches; impulse response = -h for every set
  PASS  tones         4800 results, 0 mismatches; 1000 Hz: 0.5 kHz -0.0 dB, 3 kHz -80.7 dB, 10 kHz -82.1 dB; ...
  PASS  random        20000 results, 0 mismatches; 20000 samples, set changes every sample
  PASS  worst_case    4452 results, 0 mismatches; peaks at 32767 / -32768 (saturated); sum|h| up to 2.36 x full scale
  PASS  overrun       600 results, 0 mismatches; 15 samples dropped while busy, overrun set, other results exact
  PASS  reset         1500 results, 0 mismatches; 2 resets; results after each reset match a filter starting from zero
latency, accepted sample to result: 376 clocks
fastest sample rate seen: one sample every 376 clocks
6/6 tests passed in 43 s
PASS
```

**Microphone and headphone paths** (under a minute each):

```bash
python sim/check_mic.py     # PDM tone pair at four gains: bit-exact, levels within 0.1 dB
python sim/check_pwm.py     # bit-exact, pin only low or released, level and signal-to-noise
```

**Whole board** (`python sim/check_top.py`, about 2 minutes): runs `top_nexys_a7` with a microphone model and a laptop model on the UART, through eight switch phases (microphone, laptop, bypass, gain, the laptop pausing until the FIFO runs dry). The board's bytes are decoded with `host/fir_link.py`, so the RTL and the laptop software are tested against each other. A second run uses the real MMCM model.

```
top_nexys_a7, 98.304 MHz clock driven directly: 8 phases, 2490 frames, simulator=xsim
  link: 14940 bytes, 2490 packets in 2491 frames; lost 0, resyncs 0, bytes skipped 0
  output: 2120 samples checked bit-exact, 0 mismatches (370 at start-up not checked)
  ...
PASS
```

To keep simulation short, the testbench shrinks the debounce, display, level-meter and FIFO settings.

**Laptop software** (about 20 seconds): `python host/test_link.py` tests the parser, pacing, model, checker, `run_file.py`, the dashboard self-test, and a replay of the RTL's own bytes from the board test. Don't go to hardware until everything passes.

### 4. Synthesis checks

```bash
python vivado/run_vivado.py synth --core serial    # also: --core sym, --core axis --nch 2
```

Places and routes one core on its own at 98.304 MHz. It fails unless the core uses exactly one DSP48 (with its pipeline registers inside), block RAM only, and meets timing. It then reruns the core tests on the synthesized netlist (about 10 minutes in all; `--no-netlist-sim` skips that part).

### 5. Build the bitstream

```bash
python vivado/run_vivado.py bitstream                                 # about 4 minutes
python vivado/run_vivado.py bitstream --generic MIC_SAMPLE_PHASE=0    # change a top-level parameter
```

It fails unless timing is met and there are no DRC errors or critical warnings. Result:

| Build | LUT | FF | DSP48 | Block RAM | MMCM | Setup slack | Hold slack |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `top_nexys_a7` | 959 | 1,067 | 1 | 2 RAMB18 (filter) + 8 RAMB36 (laptop FIFO) | 1 | +2.237 ns | +0.080 ns |

That is under 2% of the FPGA.

**In the Vivado GUI:** create an RTL project for `xc7a100tcsg324-1`; add everything in `rtl/` plus `coeffs/fir_params.vh`, `fir_coeffs.mem` and `fir_coeffs_sym.mem`; add `constraints/nexys_a7_100t.xdc`; set the top to `top_nexys_a7`; then run synthesis, implementation and bitstream generation, and check that timing is met.

### 6. Program the board

1. Plug the **PROG UART** port into the laptop and switch the board on.
2. Run `python vivado/run_vivado.py program`. The design is lost at power-off.
3. Find the COM port with `python host/dashboard.py --list-ports` (an FTDI port; if there are two, usually the higher one).
4. **Optional (Windows):** Device Manager → the COM port → Port Settings → Advanced → **Latency Timer** = 1 ms.

Then see [Features and controls](#features-and-controls).

**If something doesn't work on your board revision:**
- **Loud hiss that ignores speech:** the mic is read on the wrong edge. Rebuild with `--generic MIC_SAMPLE_PHASE=0`.
- **Silent headphones while the LEDs move:** the amplifier enable is active low. Invert `AUD_SD` in `rtl/audio_pwm.v`.

## Benchmark against Xilinx FIR Compiler

`python vivado/run_vivado.py bench` builds FIR Compiler v7.2 with the same coefficients and settings, implements every design on the board's part, simulates them all with one testbench, and writes [`docs/bench_results.md`](docs/bench_results.md). It takes about 1.5 hours.

| Design | Ch | Interface | Symmetry used | LUT | FF | DSP48 | BRAM (18K) | Fmax (est.) | Clocks per sample | Latency (clocks) | Bit-exact |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `fir_serial` | 1 | strobe | no | 92 | 73 | 1 | 3 | 232 MHz | 376 | 376 | yes |
| FIR Compiler, non-symmetric | 1 | AXI4-Stream | no | 74 | 178 | 1 | 2 | 384 MHz | 371 | 383 | yes |
| `fir_sym` | 1 | strobe | yes | 105 | 76 | 1 | 2 | 241 MHz | 192 | 192 | yes |
| `fir_axis` | 1 | AXI4-Stream | yes | 104 | 94 | 1 | 2 | 234 MHz | 193 | 193 | yes |
| FIR Compiler, symmetric | 1 | AXI4-Stream | yes | 69 | 180 | 1 | 2 | 365 MHz | 186 | 198 | yes |
| `fir_axis` | 2 | AXI4-Stream | yes | 121 | 107 | 1 | 2 | 234 MHz | 193 | 193 | yes |
| FIR Compiler, symmetric | 2 | AXI4-Stream | yes | 74 | 206 | 1 | 2 | 330 MHz | 186 | 198 | yes |

- **Even:** same DSP and block RAM count (except `fir_serial`, which stores every tap), and bit-identical results.
- **Ours better:** about half the flip-flops, slightly lower latency, and output saturation (FIR Compiler can't saturate).
- **FIR Compiler better:** 20–40% fewer LUTs and a much higher Fmax from deeper pipelining.
- **For this board:** none of the speed differences matter, with 2,048 clocks available per sample.

Fmax is estimated from a run targeting 3 ns. See [`docs/bench_results.md`](docs/bench_results.md) for details.

## Verification

| Test | Result |
| --- | --- |
| Core tests (`sim/check_sim.py`), all cores and channel counts | 0 mismatches in every test |
| Mutation check | Deliberately wrong rounding or centre tap makes the tests fail |
| Synthesis checks, with the netlists re-simulated | 1 DSP48, block RAM only, timing met, netlists bit-exact |
| Microphone front end (`sim/check_mic.py`) | Bit-exact at all four gains; levels within 0.1 dB; wrong clock edge detected |
| Headphone modulator (`sim/check_pwm.py`) | Bit-exact; pin only low or released; 73 dB SNR; stable at full scale |
| Whole board (`sim/check_top.py`) | Every output bit-exact, no packets lost, laptop samples complete and in order, FIFO underrun flagged and recovered, display and LEDs correct; also with the real MMCM |
| Laptop software (`host/test_link.py`) | All pass, including a replay of the RTL's own bytes |
| Bitstream | Timing met, no DRC errors |
| Benchmark | All designs bit-exact |
| Hardware (Nexys A7-100T) | 60 s live: 2.5 million samples, 0 mismatches |

## Changing the filter

1. Run `python design/fir_design.py` with the new spec ([step 2](#2-design-the-coefficients-optional)). It rewrites everything in `coeffs/`; the RTL, tests and laptop software all read from there, so nothing needs editing by hand.
2. Run the simulations (step 3).
3. Rebuild the bitstream (step 5) and program the board (step 6). An old bitstream with new coefficients shows up as mismatches on the dashboard.

Limits: at most 4 cutoffs (two switches); the filter must finish within 2,048 clocks, so about 4,000 taps on the board (the script checks a stricter 2-channel budget, about 2,000); cutoffs of 10 kHz and above are shown in kHz. Halving the transition band roughly doubles the tap count.
