# FPGA Audio FIR Filter

FIR filter team project for EC551 class (Fall 2026) with Francis, Tanner, Alex and Dill.

This project shows a digital filter working in real time, in a way people can hear and see. Sound from the board's own microphone, or audio sent from a laptop, goes into an FPGA. A low-pass FIR (finite impulse response) filter removes the high frequencies, and the result plays on headphones plugged into the board. At the same time the board streams every input and output sample back to the laptop. There, a live dashboard plots them next to the output a Python model of the filter predicts, and counts any sample that differs by even one bit.

On the board:
- **SW0** toggles between raw and filtered audio, so the treble cutting out is obvious straight away.
- **SW1–2** choose the cutoff: 1, 2, 4 or 8 kHz.
- **SW3** chooses the input: the microphone or the laptop.
- **SW4–5** set the microphone gain.
- **The LEDs** show the output level, and the 8-digit display shows the input and the cutoff.

The laptop can play the output on its own speakers and record it as WAV files. See [Features and controls](#features-and-controls) for everything the board and the laptop software can do.

The code covers the whole path, from filter design to a board you can program and a laptop app to watch it with:

- **Filter design (Python):** `design/fir_design.py` designs four 371-tap low-pass filters with a Kaiser window, from a specification or from a cutoff and tap count you give it. It rounds the coefficients to 16 bits, checks that each set still meets its specification, and writes the coefficient files and Verilog parameters the hardware uses.
- **Filter cores (Verilog):** each core uses a single DSP slice.
  - `fir_serial` does one multiply-accumulate per tap.
  - `fir_sym` uses the coefficients' symmetry and the DSP slice's pre-adder to do half as many, and can filter several channels with one multiplier.
  - `fir_axis` wraps `fir_sym` in AXI4-Stream ports like Xilinx FIR Compiler's.
- **Board design (Verilog):**
  - the microphone front end (PDM decimation);
  - a delta-sigma modulator for the headphone output;
  - the UART link to the laptop in both directions;
  - clocking, debounced switches, the level meter and the display.
- **Laptop software (Python):** `host/dashboard.py` is the live dashboard, and `host/run_file.py` runs a WAV file through the board and checks the result bit for bit. Both are built on `host/fir_link.py`.
- **Verification:**
  - self-checking simulations of every core, the microphone front end, the headphone modulator and the whole board, all against bit-exact Python models;
  - Vivado synthesis checks that also simulate the synthesized netlist;
  - tests of the laptop software, including a replay of the bytes the simulated RTL sent;
  - a benchmark against Xilinx FIR Compiler.

The target is a **Digilent Nexys A7-100T**. It needs no extra hardware: the microphone, the headphone output and the USB-UART link are all on the board. The filter cores are portable to any FPGA with a multiplier and block RAM.

| Status | |
| --- | --- |
| Simulation | Every test passes: the cores, the post-synthesis netlists, the microphone and headphone paths, the whole board, and the laptop software; see [Verification](#verification) |
| Bitstream | Builds for the Nexys A7-100T, meets timing at 98.3 MHz, no DRC errors |
| Hardware | Runs on a Nexys A7-100T. The live stream checks bit-exact against the model: 0 mismatches in 2.5 million samples (60 s). See [Features and controls](#features-and-controls) |

## Features and controls

### Switches and button

Settings are debounced (10 ms) and take effect from the next sample.

| Control | Function |
| --- | --- |
| SW0 | Bypass. Down: filtered. Up: unfiltered (y = x), with the same timing as the filtered path, so flipping it gives a direct A/B comparison |
| SW2:SW1 | Cutoff (coefficient set): 00 = 1 kHz, 01 = 2 kHz, 10 = 4 kHz, 11 = 8 kHz. The cutoffs come from `coeffs/fir_params.vh` (see [Changing the filter](#changing-the-filter)) |
| SW3 | Input. Down: the on-board microphone. Up: audio from the laptop |
| SW5:SW4 | Microphone gain: 00 = 0 dB, 01 = +12 dB, 10 = +24 dB, 11 = +36 dB. Microphone only; the laptop's audio is never changed. Too much gain clips cleanly (the result saturates rather than wrapping around) |
| CPU_RESET | Reset |

### Display and LEDs

| Indicator | Shows |
| --- | --- |
| LED0–15 | Output level, 3 dB per LED: LED0 lights at −45 dB, LED15 at full scale |
| 7-segment, left 4 digits | The input: `nIC` (microphone) or `PC` (laptop) |
| 7-segment, right 4 digits | The cutoff in Hz (`1000`, `2000`, `4000`, `8000`), or `bYP` in bypass |
| Rightmost decimal point | An error in the last 0.5 s. In laptop mode: the board's buffer ran dry or overflowed, or a laptop packet was lost or damaged (a brief flash when the laptop stops sending is normal). In either mode: the filter missed a sample (should never happen) |

### Inputs

| Input | Selected by | Details |
| --- | --- | --- |
| On-board PDM microphone | SW3 down | Decimated to 48 kHz, 16-bit; gain set by SW4–5 |
| Audio from the laptop, over the USB cable | SW3 up | From the dashboard: a 1 kHz + 5 kHz tone, a 50 Hz–20 kHz sweep, noise, a WAV file (looping) or the laptop's microphone. From `run_file.py`: a WAV file. Any WAV file works: it is converted to 48 kHz mono, 16-bit |

### Outputs

All of these work with either input, at the same time.

| Output | Details |
| --- | --- |
| Board's headphone jack | Mono, always on. Headphones or a powered speaker |
| Live dashboard on the laptop | Every input and output sample is streamed back to the laptop and plotted against the Python model's prediction (below) |
| Laptop speakers or headphones | Dashboard **Play**: the output, the input or the expected output, about 0.5 s behind the board. The buffer is deliberately large, so that plot redraws can't make it cut out, and it is kept at a steady level by resampling by a fraction of a percent, which absorbs the samples the USB driver loses |
| WAV recordings | Dashboard **Record WAV**, or `run_file.py` (below) |

**The dashboard:**
- **Scope:** the last 20 ms of the input x, the board's output y, and the expected output from the Python model, triggered on the input. The dashed expected line sits exactly on y while the board is bit-exact.
- **Spectrum:** the input and output over the last 4,096 samples. A third curve is the input shaped by the designed response of the set in use (from `coeffs/response.csv`), which is where the output should be.
- **Board panel:** the input, the filter setting, the packet rate, lost packets and the board's error flags.
- **Bit-exact check:** how many outputs were compared with the model and how many differed. In bypass the expected output is x.
- **Laptop audio to the board:** the source used when SW3 is up. With the laptop's microphone, use headphones, or the speakers feed back into the mic.
- **Hover** over either plot to read values; **Freeze plots** holds the picture.

### Recording

- **Dashboard (Record WAV):** click to start, click again to stop.
  - **Files:** `input.wav`, `output.wav` and `expected.wav`, all 48 kHz mono 16-bit and sample-aligned.
  - **Where:** `recordings/<date-time>/` under the folder the dashboard was started from. The status line shows the path. `recordings/` is ignored by git.
  - **Switch changes:** the recording follows whatever the board does, so switch changes made while recording (bypass, cutoff, input, gain) are in it.
- **`run_file.py`:** runs a whole WAV file through the board at the current switch settings (SW3 up). It saves the board's output as `<name>_filtered.wav` (or the `-o` name), including the filter's tail, and reports whether every output was bit-exact.
- **Lost bytes:** Windows' USB serial driver occasionally drops a few bytes, typically a few packets' worth several times a minute (see [The laptop link](#the-laptop-link-host_inv-host_outv-hostfir_linkpy)). Those samples are missing from a recording: it ends up a few ms short and may have a faint tick. `run_file.py` reports any lost sample as a failure. Setting the COM port's FTDI latency timer to 1 ms makes the losses rarer.

### Commands

```bash
pip install -r host/requirements.txt                # once: the laptop software's packages

python vivado/run_vivado.py program                 # load the bitstream into the board (lost at power-off)
python host/dashboard.py --list-ports               # find the board's COM port

python host/dashboard.py --port COM3                # live dashboard
python host/dashboard.py --port COM3 --capture capture.bin   # ... also saving the board's raw bytes
python host/dashboard.py --replay capture.bin       # play a capture back, no board needed
python host/dashboard.py --simulate                 # no board: a model of it, with switches in the window

python host/run_file.py --port COM3 song.wav        # a WAV file through the board -> song_filtered.wav
python host/run_file.py --port COM3 song.wav -o out.wav
python host/run_file.py --simulate song.wav --sim-set 2      # the same against the model, set 0-3
```

Use your own port in place of `COM3` (`/dev/ttyUSB1` on Linux). `run_file.py` exits with status 1 if any output differs from the model, a sample was lost or the board flagged an error. Building the bitstream and running the tests are covered in [Step-by-step setup](#step-by-step-setup).

## Repository layout

```
design/        fir_design.py: coefficient design (command line)
               fir_model.py: the bit-exact Python model of the filter (used by the tests and the laptop software)
coeffs/        generated by design/fir_design.py; do not edit by hand
               fir_coeffs.mem       ROM image for fir_serial (4 sets x 512 words)
               fir_coeffs_sym.mem   ROM image for fir_sym (4 sets x 256 words: half of each symmetric set)
               fir_coeffs.coe       same as fir_coeffs.mem, for a Vivado Block Memory Generator
               fir_coeffs_fircomp.coe  the 4 sets for Xilinx FIR Compiler (benchmark)
               fir_coeffs.csv       coefficients as a table; response.csv: magnitude response
               fir_params.vh        Verilog defines (taps, address widths, cutoffs) read by the RTL
               fir_params.json      the same plus measured results, read by the scripts
rtl/           fir_serial.v, fir_sym.v, fir_axis.v              filter cores
               top_nexys_a7.v                                   board top level
               pdm_mic.v, audio_pwm.v                           microphone in, headphones out
               uart_rx.v, uart_tx.v, host_in.v, host_out.v      laptop link
               clock_gen.v, frame_timer.v, debounce.v, level_meter.v, seg7_display.v
constraints/   nexys_a7_100t.xdc: pins and timing for the Nexys A7-100T
host/          dashboard.py      live dashboard (PyQt6 + pyqtgraph)
               run_file.py       a WAV file through the board, checked bit for bit
               fir_link.py       the link: packet parser, checker, pacing, sources, a model of the board
               test_link.py      tests for all of the above
               requirements.txt  Python packages for the laptop software
sim/           check_sim.py + tb_fir.v      core tests
               check_mic.py + tb_mic.v      microphone front end
               check_pwm.py + tb_pwm.v      headphone modulator
               check_top.py + tb_top.v      whole board; models/pdm_mic_model.v: the microphone
               audio_models.py              bit-exact models of the microphone and headphone paths
               tb_bench.v                   AXI4-Stream testbench shared with FIR Compiler
vivado/        run_vivado.py: synthesis checks, bitstream, benchmark (with the .tcl scripts it runs)
docs/          system diagram (.mmd source, .png, render_diagram.py), benchmark results, proposal slides
legacy/        pmod_i2s2/: the earlier Basys 3 + Pmod I2S2 version (see its README)
               parameter-entry.py, csv-params/: an early script from the first UART design (unused)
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

**Key:**
- **Color** says where a block is:
  - **blue:** logic inside the FPGA;
  - **red:** the FIR filter core and its coefficient ROM;
  - **yellow:** outside the FPGA (the board's microphone, headphone jack, oscillator, button, switches, LEDs and display, and the laptop).
- **Line style** says what a link carries:
  - **solid:** audio samples and filter coefficients;
  - **dashed:** clocks and timing;
  - **dotted:** control and display signals.

The laptop appears twice because the one USB cable carries audio both ways: samples to the board (in laptop mode) and the stream of every input and output sample back.

The source is [`docs/system_diagram.mmd`](docs/system_diagram.mmd). The image [`docs/system_diagram.png`](docs/system_diagram.png) is rendered from it by `python docs/render_diagram.py`. That script runs Mermaid in a headless Chrome or Edge. It needs no Node.js, but it loads Mermaid from a CDN, so it needs an internet connection.

## How it works

**One audio frame (48 kHz: 20.8 µs = 2,048 system clocks; `frame_timer` counts the position 0–2,047):**

| Position | What happens |
| --- | --- |
| 0 | The switch settings for this sample are latched. In laptop mode one sample is taken from the laptop FIFO |
| 4 | x is chosen: the microphone sample finished at the end of the previous frame, or the laptop sample |
| 5 | x goes into `fir_axis` (one channel); the result comes out 193 clocks later |
| ≈ 200 | y = the filter result, or x in bypass. y goes to the headphone modulator, the level meter and a 6-byte packet to the laptop |
| ≈ 200–2,120 | The packet goes out over the UART (1,920 clocks); it ends just after the next frame starts, before the next one is due |

Two latencies:
- **Microphone to headphones:** one frame (21 µs), plus the filter's 3.85 ms group delay in filtered mode.
- **Laptop to board:** the laptop keeps 171 ms of audio buffered on the board (see below).

`clock_gen` makes the 98.304 MHz system clock from the 100 MHz oscillator and holds everything in reset until it is stable. After a reset the filter spends about 512 clocks clearing its memory, so the first frame produces no output.

### The microphone (`pdm_mic.v`)

The Nexys A7's ADMP421 MEMS microphone outputs a 1-bit PDM stream. From that stream to one 16-bit sample per frame:

1. **Clock:** the FPGA drives `M_CLK` at 98.304 MHz ÷ 32 = **3.072 MHz**, which is exactly 64 bits per frame. `M_LRSEL` is low, so the mic presents each bit after the falling edge.
2. **Capture:** each bit passes through a 2-flip-flop synchronizer and is captured just before the rising edge, at clock 16 of each 32-clock period. This point is set by the `MIC_SAMPLE_PHASE` parameter.
3. **Decimation:** a 5th-order CIC filter decimates by 64. Its integrators run at 3.072 MHz and its combs once per frame, all 32-bit and wrapping, which is exact integer arithmetic.
4. **Scaling:** the CIC output is scaled to 16 bits (`>>> 15`), so a mic at full PDM density gives full scale.
5. **DC blocker:** a one-pole high-pass with its corner at 7.5 Hz removes the mic's DC offset.
6. **Gain:** SW4–5 set 0, +12, +24 or +36 dB, saturated to 16 bits.

The ADMP421 gives −26 dBFS at 94 dB SPL, so speech at arm's length is around −60 dBFS at 0 dB gain. **Use +36 dB (SW4 and SW5 up) for a voice**, and less for loud sources.

The CIC droops by 0.03, 0.12, 0.5 and 2.0 dB at 1, 2, 4 and 8 kHz. That is in the microphone path, before the filter.

### The headphone output (`audio_pwm.v`)

`AUD_PWM` feeds the board's analog low-pass filter and the mono headphone jack.

- **Modulator:** a second-order delta-sigma modulator turns y into a 1-bit stream at 3.072 MHz, 64 bits per sample. It runs on 0.75 × y, which keeps the loop stable at full scale.
- **Why 3.072 MHz:** updating at this rate, rather than at the 98 MHz system clock, keeps the number of edges low. The pin is open-drain with a pull-up, so its rising edges are slow, and fewer edges means less distortion.
- **Pins:** `AUD_PWM` is driven low for a 0 and released (high impedance) for a 1. `AUD_SD` is high to enable the amplifier.
- **Quality:** simulated through a model of the board's analog filter, it gives 73 dB signal-to-noise in a 16 kHz band, and the level is correct to within 0.15 dB.

### The laptop link (`host_in.v`, `host_out.v`, `host/fir_link.py`)

The link uses the board's USB-UART: the same micro-USB cable that powers and programs the board (the FT2232 chip's second port).

- **Format:** 8N1 at **3.072 Mbaud**, which is 98.304 MHz ÷ 32 and about 307 kB/s each way.
- **Baud rate:** the laptop asks for 3,072,000 baud. The FT2232 can only make 3.0968 Mbaud, 0.8% off, which is well within what a UART tolerates.

**Board → laptop:** one 6-byte packet per sample, whichever input is selected. That is 288 kB/s, 94% of the link. It takes 1,920 of the frame's 2,048 clocks, so the board needs no buffer on this side.

| Byte | Content |
| --- | --- |
| 0 | sync: `0xA` in the high nibble, sequence number bits 5..2 in the low nibble |
| 1 | status: [7:6] coefficient set, [5] bypass, [4] source is the laptop, [3] an error since the last packet, [2] x was taken from the laptop FIFO, [1:0] sequence number bits 1..0 |
| 2–3 | x, the filter's input (signed 16-bit, big-endian) |
| 4–5 | y, the output for that same sample, as sent to the headphones |

The packet carries the set and bypass setting the sample actually used. So the laptop's bit-exact check never depends on when a switch moved.

The laptop locks on after 8 packets in a row with a sync byte six bytes apart and the 6-bit sequence number counting up. After that it counts lost packets and the times it had to re-lock.

**Lost bytes on the laptop side.** Windows' USB serial driver occasionally drops a short run of bytes (seen every few seconds at this rate, more often while the dashboard redraws). The parser therefore trusts a packet only once the next packet's sync byte and sequence number confirm it, and drops the packet just before any break. A damaged packet is never decoded, and the outputs that depend on it are left unchecked rather than counted as mismatches. The sequence number is 6 bits (mod 64) so that a loss which happens to keep the sync bytes aligned (any multiple of 6 bytes) is still caught. The count of lost packets is modulo 64, so a long run (they reach several hundred packets) is under-counted. Nothing depends on the exact count: the bit-exact check restarts after any break, and the laptop's pacing finds the true size of each loss by matching samples (below). Setting the COM port's FTDI latency timer to 1 ms (Device Manager → Port Settings → Advanced) makes these losses rarer.

**Laptop → board (SW3 up):** one 4-byte packet per sample: `0x5A`, a sequence number (8 bits), and the sample (big-endian). That is 192 kB/s.

- **FIFO:** samples go into a 16,384-sample (341 ms) FIFO in block RAM. Each frame takes one, so the **board's clock sets the sample rate**, as a sound card's crystal would.
- **Pacing:** the laptop keeps (samples sent − samples taken) at 8,192 (171 ms). Its sending therefore follows the board's clock exactly, with no drift, and the FIFO never overflows.
  - **Why so much:** Windows' USB serial link stalls for up to about 100 ms now and then, in both directions at once. With 43 ms queued (the first version), the board ran dry every few seconds.
  - **Counting what the board took:** the laptop doesn't just count status bit 2. Lost bytes (in either direction) would make that count drift, and the laptop would send too little. Instead it matches the x values the board sends back (each is a sample it took) against the samples it sent, and a jump in the match is a run of lost samples. The dashboard's 1 kHz + 5 kHz tone carries a 1-LSB dither (−96 dB) so that it never repeats exactly, which keeps the match unambiguous.
- **Start of playback:** playback starts once 1,024 samples are waiting.
- **Running dry:** if the FIFO runs dry (the laptop stalled for more than 171 ms), the board plays silence, flags an error, and waits for 1,024 samples again.
- **Error flag:** a wrong sequence number or a bad stop bit is also flagged.
- **Switching back:** selecting the microphone empties the FIFO.

## Filter

### Filter at a glance

Values from `coeffs/fir_params.json`, measured on the rounded coefficients.

| Parameter | Value |
| --- | --- |
| Sample rate | 48 kHz |
| Type | Linear-phase low-pass, Kaiser window (β = 5.984), 371 taps (Type I) |
| Cutoffs (−6 dB) | 1, 2, 4, 8 kHz, selected by SW1–2 (−3 dB at 944, 1944, 3944, 7944 Hz) |
| Transition width | 500 Hz (passband edge = cutoff − 250 Hz, stopband edge = cutoff + 250 Hz) |
| Stopband attenuation | 63.0–63.7 dB after rounding to 16 bits (spec: 60 dB, designed for 63 dB) |
| Passband ripple | ≤ 0.015 dB |
| Group delay | 185 samples = 3.85 ms |
| Coefficients | 16-bit signed Q1.15 |
| Peak gain | Σ\|h\| up to 2.36, so worst-case input patterns reach 2.36 × full scale; the cores saturate instead of wrapping |

### The filter cores

All three produce bit-identical results, checked against the same Python model (`design/fir_model.py`). The board uses `fir_axis` with one channel; all three are tested and benchmarked.

| | `fir_serial` | `fir_sym` | `fir_axis` |
| --- | --- | --- | --- |
| Method | One multiply-accumulate per tap | Adds the two samples that share a coefficient (DSP48 pre-adder), then multiplies: (N + 1) / 2 multiply-accumulates | `fir_sym` with AXI4-Stream ports |
| Clocks per sample (N = 371) | 376 (N + 5) | 192 ((N + 1) / 2 + 6) | 193 |
| Channels | 1 | `NCH` (any number, time-shared) | `NCH` (default 2; the board uses 1) |
| Coefficient ROM | 4 × 512 words (`fir_coeffs.mem`) | 4 × 256 words (`fir_coeffs_sym.mem`) | as `fir_sym` |
| Resources at 98.3 MHz (Artix-7 100T, out of context) | 92 LUT, 73 FF, 1 DSP48, 1 RAMB36 + 1 RAMB18 | 105 LUT, 76 FF, 1 DSP48, 2 RAMB18 (1 channel) | 121 LUT, 107 FF, 1 DSP48, 2 RAMB18 (2 channels) |
| Timing slack at 98.3 MHz | +4.7 ns | +4.9 ns | +4.8 ns |

The resource and slack figures come from `python vivado/run_vivado.py synth` (see [step 4](#4-synthesis-checks)). LUT and FF are Vivado's utilization figures (Slice LUTs, Slice Registers). Clocks per sample are measured by `sim/check_sim.py`.

What all three have in common:

- **Rounding and saturation:** the result is rounded half up and saturated to 16 bits. The rounding constant is loaded into the accumulator with the first product, so no separate adder is needed.
- **Coefficient set:** `set_sel` (or the config stream) is latched when each sample is accepted, so changing it mid-calculation cannot mix two sets.
- **Reset:** clears the delay line, which takes 512 clocks per channel with `busy` high, so the output after a reset depends only on samples received after it.
- **Overrun:** a sample that arrives while the core is busy is dropped and sets the sticky `overrun` flag. `fir_axis` never drops samples: it holds `s_axis_data_tready` low instead.
- **Parameter checks:** an invalid parameter (taps beyond the delay line, an accumulator too narrow, an even tap count for `fir_sym`) stops simulation and synthesis with an error naming the problem.
- **Memories:** both are block RAMs (the delay line of `fir_sym` is true dual-port), and the multiply-accumulate pipeline sits inside the DSP48 slice.

**`fir_serial` and `fir_sym` ports**

| Port | Dir | Width | Description |
| --- | --- | --- | --- |
| `clk` | in | 1 | System clock |
| `rst` | in | 1 | Synchronous reset, active high |
| `in_valid` | in | 1 | One-cycle strobe when a new sample arrives |
| `in_sample` | in | 16 | Signed sample, Q1.15 |
| `in_ch` | in | `CHW` | `fir_sym` only: channel of `in_sample`, 0 to `NCH` − 1 |
| `set_sel` | in | 2 | Coefficient set, latched with each sample |
| `out_valid` | out | 1 | One-cycle strobe when the result is ready |
| `out_sample` | out | 16 | Result, rounded and saturated |
| `out_ch` | out | `CHW` | `fir_sym` only: channel of `out_sample` |
| `busy` | out | 1 | High while a sample is being filtered or the delay line is being cleared |
| `overrun` | out | 1 | Sticky: a sample arrived while busy and was dropped; cleared by reset |

Parameters:
- `N` (taps), `CW` (coefficient width) and `LW` (log2 of the delay-line depth per channel) default to the values in `coeffs/fir_params.vh`.
- `DW` (data width) is 16, `AW` (accumulator width) is 40, and `COEF_FILE` names the ROM image.
- `fir_sym` adds `SLW` (log2 of the ROM words per set) and `NCH` (channels, default 1).

**`fir_axis` ports** (names as in Xilinx FIR Compiler)

| Port | Dir | Width | Description |
| --- | --- | --- | --- |
| `clk`, `rst` | in | 1 | Clock; synchronous reset, active high (FIR Compiler uses active-low `aresetn`) |
| `s_axis_data_tdata`, `_tuser`, `_tvalid`, `_tready` | | 16, `CHW`, 1, 1 | Input samples; `tuser` = channel |
| `s_axis_config_tdata`, `_tvalid`, `_tready` | | 8, 1, 1 | `tdata[1:0]` = coefficient set, used from the next sample; always ready |
| `m_axis_data_tdata`, `_tuser`, `_tvalid`, `_tready` | | 16, `CHW`, 1, 1 | Results; held until `tready` |
| `overrun` | out | 1 | Debug: stays 0 |

### Board design

| Block | Detail |
| --- | --- |
| Clocking | One clock domain at 98.305 MHz (MMCM: × 7.25, ÷ 7.375, +11 ppm). The microphone clock and the UART bit time are both ÷ 32 (3.072 MHz) |
| Audio frame | 2,048 system clocks per sample (`frame_timer`); everything lines up to the frame position |
| Input | SW3 down: the microphone (above). SW3 up: the laptop FIFO |
| Filter | `fir_axis`, one channel, 193 clocks per sample |
| Bypass | y = x with the same timing as the filtered path (without the filter's 3.85 ms group delay), so SW0 switches between two time-aligned signals |
| Outputs | Always both: the headphone modulator and the packet to the laptop |
| Reset | CPU_RESET, or the MMCM not yet locked; released synchronously two clocks later |
| Controls | SW0–SW5 each pass through a 2-flip-flop synchronizer and a 10 ms debounce; the settings are latched once per frame |
| LEDs | Peak of \|output\| over 1,024 samples (21 ms). The bar rises at once and falls one LED (3 dB) per 85 ms. LED 15 lights at full scale and LED 0 at −45 dB |
| Display | Left four digits: the input, `nIC ` or `PC  `. Right four: the cutoff in Hz from `fir_params.vh` (10 kHz and above in kHz with a decimal point), or `bYP`. The rightmost decimal point lights for 0.5 s after any error |

Errors that light the decimal point (and set the status bit to the laptop):
- in laptop mode, the FIFO ran dry or overflowed, a sequence number was wrong, or a byte had a bad stop bit;
- in either mode, the filter dropped a sample or a packet could not be sent; neither should ever happen.

## Hardware

| Item | Purpose | Notes |
| --- | --- | --- |
| Digilent Nexys A7-100T (Artix-7 `xc7a100tcsg324-1`) | Runs the design | Uses the 100 MHz clock, CPU_RESET, SW0–SW5, 16 LEDs, the 8-digit display, the PDM microphone, the mono audio output and the USB-UART |
| Micro-USB cable | Power, programming and the laptop link | Plug into the **PROG UART** port |
| Headphones or a powered speaker | Audible output | Plug into the board's 3.5 mm audio jack |
| Laptop with Python 3 | Dashboard and audio from the laptop | Windows, Linux or macOS |

The Nexys A7-50T has the same board and pins. To build for it, change `PART` in `vivado/run_vivado.py` to `xc7a50tcsg324-1`.

### Pin assignments (Nexys A7)

From `constraints/nexys_a7_100t.xdc`, which follows Digilent's `Nexys-A7-100T-Master.xdc`.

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

All commands run from the repository root (they also work from any other folder).

### 1. Install the tools

- **Python 3** with NumPy and SciPy, for the design script and the tests: `pip install -r requirements.txt`
- **The laptop software** adds pyserial, pyqtgraph, PyQt6 and sounddevice: `pip install -r host/requirements.txt`
- **AMD Vivado:**
  - The free Standard edition supports the Artix-7 100T. It includes the **xsim** simulator that the tests use.
  - The scripts find Vivado on `PATH` or in the usual install folders (`C:\AMDDesignTools`, `C:\Xilinx`, `/tools/Xilinx`, `/opt/Xilinx`).
  - This project was built with Vivado 2025.2 on Windows.
- **Icarus Verilog** (optional): `python sim/check_sim.py --sim iverilog` runs the core tests with it. The real-MMCM part of the system test needs xsim, because it uses Xilinx's MMCM model. The Icarus path has not been tested in this version.

**Where output goes:**
- Simulation and Vivado output goes to `sim/build/` and `vivado/build/`.
- If the repository is inside a OneDrive folder, it goes to `%TEMP%\bu-ec551-fir-build` instead, because OneDrive locks the simulator's temporary files.
- Set `FIR_BUILD_DIR` to choose another folder. Every script prints the folder it uses.

### 2. Design the coefficients (optional)

The coefficient files are already in `coeffs/`. Regenerate them only to change the filter:

```bash
python design/fir_design.py                                   # the default: 371 taps from a 60 dB, 500 Hz spec
python design/fir_design.py --cutoffs 1500 3000 --taps 255    # your cutoffs and tap count
python design/fir_design.py --taps 201 --transition 1400      # tap count and transition width
python design/fir_design.py --help
```

A Kaiser design has three linked knobs: the tap count, the transition width and the stopband attenuation. Any two fix the third:

| You give | The script works out |
| --- | --- |
| Neither `--taps` nor `--transition` (defaults: `--atten 60 --margin 3 --transition 500`) | The tap count |
| `--taps` | The transition width, for `--atten` + `--margin` dB |
| `--taps` and `--transition` | The attenuation; it fails, naming the minimum tap count, if that is below `--atten` + `--margin` |

Other options are `--cutoffs` (1 to 4 values in Hz; fewer than 4 repeat the last), `--fs`, `--clk`, `--coef-bits`, `--out-dir` and `--force`. An even tap count is rounded up to odd. The script exits with status 1 without writing any files in these cases:
- a cutoff and its transition band do not fit between 0 and fs/2;
- a coefficient does not fit in the chosen width;
- a set misses the stopband spec after rounding;
- the filter would not fit in the clocks available per sample.

Use `--force` to write the files anyway. Expected output with the defaults:

```
taps=371 beta=5.984 delay=185 samples (3.85 ms)
set 0: fc=1000 fp=750 fstop=1250 ripple=0.0149 dB stop=63.4 dB f-3dB=944 dc=1.00021 max|h|=1365 sum|h|=1.660
set 1: fc=2000 fp=1750 fstop=2250 ripple=0.0125 dB stop=63.5 dB f-3dB=1944 dc=0.99988 max|h|=2730 sum|h|=1.936
set 2: fc=4000 fp=3750 fstop=4250 ripple=0.0121 dB stop=63.0 dB f-3dB=3944 dc=1.00009 max|h|=5461 sum|h|=2.193
set 3: fc=8000 fp=7750 fstop=8250 ripple=0.0135 dB stop=63.7 dB f-3dB=7944 dc=1.00040 max|h|=10923 sum|h|=2.359
cycle budget: 2048 clocks/sample; fir_serial (mono) needs 376, fir_axis/fir_sym (2 channels) needs 386
```

### 3. Simulate

**Core tests** (`sim/check_sim.py`, about a minute per run):

```bash
python sim/check_sim.py                      # fir_serial
python sim/check_sim.py --core sym           # fir_sym, 1 channel
python sim/check_sim.py --core sym --nch 2   # fir_sym, 2 channels
python sim/check_sim.py --core axis          # fir_axis, 2 channels
python sim/check_sim.py --core axis --nch 1  # fir_axis, 1 channel (as on the board)
```

Each test compares every output sample with the Python model and fails on any difference. The testbench also checks the handshakes.

| Test | What it checks |
| --- | --- |
| `impulse` | A −32768 impulse returns exactly −h for every set (and channel), reading back the whole coefficient ROM |
| `tones` | 500 Hz + 3 kHz + 10 kHz through each set; passband tones within 0.1 dB, stopband tones below −60 dB |
| `random` | 20,000 full-scale random samples (`--long`: 100,000), with the coefficient set changing every sample |
| `worst_case` | The input pattern that gives each set's maximum gain, both polarities: saturation and accumulator headroom |
| `crosstalk` | (2 channels) a full-scale channel next to a silent one; the silent one must stay exactly 0 |
| `overrun` | (`fir_serial`, `fir_sym`) samples sent while busy are dropped and set `overrun`; nothing else changes |
| `reset` | Two resets mid-stream; afterwards the output matches a filter starting from zero |
| `backpressure` | (`fir_axis`) 30% random stalls on both `tvalid` and `tready`; nothing is lost or repeated |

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
python sim/check_mic.py     # pdm_mic: 1 kHz + 6 kHz as a PDM stream, gain 0 to +36 dB
python sim/check_pwm.py     # audio_pwm: tones, then a full-scale sine
```

`check_mic.py` turns a tone pair into a 3.072 MHz PDM stream. A model of the microphone plays it with the real timing, and every sample must equal the Python model of the RTL. Levels must follow the gain and the CIC droop to within 0.1 dB. It also checks that sampling on the wrong clock edge reads an undriven line, so a timing mistake cannot pass unnoticed.

`check_pwm.py` checks the modulator's bit stream against its model bit for bit, and checks that `AUD_PWM` is only ever driven low or released. It then measures level and signal-to-noise through a model of the board's analog filter.

```
mic front end: 1600 frames, 102528 PDM bits, simulator=xsim
  bit-exact: 1600 samples, 0 mismatches (model aligned with 1 bit(s) captured before the first mic bit)
  gain +0 dB: 1 kHz -30.50 dB (expected -30.50), 6 kHz -41.57 dB (expected -41.57), peak 1215
  gain +12 dB: 1 kHz -18.46 dB (expected -18.46), 6 kHz -29.52 dB (expected -29.53), peak 4852
  gain +24 dB: 1 kHz -6.41 dB (expected -6.42), 6 kHz -17.48 dB (expected -17.49), peak 19440
  gain +36 dB: 1 kHz +1.47 dB (expected +5.62), 6 kHz -14.19 dB (expected -5.45), peak 32768
  SAMPLE_PHASE=0 (wrong edge for M_LRSEL=0): 40 of 40 samples undefined, as expected
PASS
headphone modulator: 1200 frames, simulator=xsim
  bit-exact: 76800 bits, 0 mismatches; AUD_PWM only low or released: yes
  1 kHz: -0.01 dB relative to 0.75 x input
  5 kHz: -0.15 dB relative to 0.75 x input
  signal-to-noise, 16 kHz band: 73.3 dB
  full-scale input: 1 kHz at -0.01 dB, signal-to-noise 79.1 dB (stable)
PASS
```

At +36 dB the tones are pushed past full scale and clip, so only the bit-exact match and the saturation are checked there.

**Whole-board test** (`sim/check_top.py`, about 2 minutes). This runs `top_nexys_a7` with:
- a model of the microphone playing 1 kHz + 6 kHz;
- a model of the laptop on the UART, at the FT2232's real 3.0968 Mbaud. It sends samples paced by the board's status bit, as `host/fir_link.py` does, and logs every byte the board sends.

The switches step through eight phases:
- microphone at 8 kHz, then 1 kHz with +12 dB gain, then bypass;
- laptop at 4 kHz;
- the laptop pausing until the FIFO runs dry, then resuming;
- laptop in bypass;
- microphone at +36 dB (saturating).

The board's bytes are decoded with `host/fir_link.py`, so the RTL and the laptop software are tested against each other. A second, shorter run uses the real MMCM model.

```
top_nexys_a7, 98.304 MHz clock driven directly: 8 phases, 2490 frames, simulator=xsim
  link: 14940 bytes, 2490 packets in 2491 frames; lost 0, resyncs 0, bytes skipped 0
  output: 2120 samples checked bit-exact, 0 mismatches (370 at start-up not checked)
  microphone: 1450 samples equal the front-end model: 1450 (model aligned: 1 bit(s) before the first mic bit, sample offset 0)
  laptop session, packets 1151-2190: 972 samples taken, equal to the samples sent (from #0) in order: yes; ...
  error flag in packets [1714] (expected: once, when the paused laptop's FIFO ran dry)
  pause: FIFO ran dry 64 frames after the laptop stopped; playback restarted 21 frames after it resumed
  headphone pin: 159424 bits, 0 differ from the modulator model (new sample used from update 7); only low or released: yes
  headphone audio: 1 kHz at -14.42 dBFS, output samples -11.89 dBFS (-0.03 dB from the expected 0.75 x)
  display: 8 of 8 phases correct; LEDs: 8 of 8 match the level-meter model (last: 1111111111111111)
top_nexys_a7, real MMCM from 100 MHz: 2 phases, 600 frames, simulator=xsim
  MMCM locked after 101 clocks of 100 MHz
  ...
PASS
```

To shorten the simulation, the testbench uses smaller settings than the board:

| Setting | Testbench | Board |
| --- | --- | --- |
| Debounce | 64 clocks | 10 ms |
| Display digit time | 8 clocks | 0.33 ms |
| Level-meter window | 32 samples | 1,024 samples |
| Error-point hold | 40 frames | 0.5 s |
| Laptop FIFO start level | 32 samples | 1,024 samples |
| Laptop samples ahead | 64 | 2,048 |

**Laptop software** (about 20 seconds):

```bash
python host/test_link.py
```

This tests:
- the packet parser, on junk, sync bytes inside the data, and lost bytes and packets;
- the pacing;
- the block-by-block model against the batch model;
- the checker;
- a replay of the system test's capture of the RTL's bytes (0 mismatches, 0 lost);
- `run_file.py` against the model board;
- the dashboard's offscreen self-test.

Don't go to hardware until all of these pass.

### 4. Synthesis checks

```bash
python vivado/run_vivado.py synth --core serial    # also: --core sym, --core axis --nch 2
```

This synthesizes, places and routes one core on its own (out of context) at 98.304 MHz. It fails unless:
- the core uses exactly one DSP48 with its multiplier and accumulator registers inside it (and the pre-adder for `sym`/`axis`);
- the memories are block RAMs, not LUT RAM;
- timing is met.

It then reruns the core tests on the synthesized netlist, which also proves that the coefficient files reached the block RAM. Results are in the table under [The filter cores](#the-filter-cores). Each run takes 2 to 3 minutes, plus about 7 minutes of netlist simulation (`--no-netlist-sim` skips it).

### 5. Build the bitstream

**From the command line** (about 4 minutes):

```bash
python vivado/run_vivado.py bitstream
python vivado/run_vivado.py bitstream --generic MIC_SAMPLE_PHASE=0    # change a top-level parameter
```

It fails unless timing is met (setup and hold) and there are no DRC errors or critical warnings, and it prints where the `.bit` file is. Result:

| Build | LUT | FF | DSP48 | Block RAM | MMCM | Setup slack | Hold slack |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `top_nexys_a7` | 959 | 1,067 | 1 | 2 RAMB18 (filter) + 8 RAMB36 (laptop FIFO) | 1 | +2.237 ns | +0.080 ns |

LUT and FF are Vivado's utilization figures (Slice LUTs, Slice Registers) for the whole design. The Nexys A7-100T's FPGA has 63,400 LUTs and 126,800 flip-flops, so the design uses under 2% of it.

**In the Vivado GUI:**

1. **Create a project:** File → Project → New → RTL Project. Part: `xc7a100tcsg324-1`, or select the Nexys A7-100T if its board files are installed.
2. **Add design sources:** everything in `rtl/`, plus `coeffs/fir_params.vh`, `coeffs/fir_coeffs.mem` and `coeffs/fir_coeffs_sym.mem`. Vivado picks up the `.mem` files when they are design sources.
3. **Add constraints:** `constraints/nexys_a7_100t.xdc`.
4. **Set the top module** to `top_nexys_a7`. Do not add the testbenches.
5. **Run synthesis.** In the log, check that `$readmemh` read the coefficient file (`... is read successfully`).
6. **Run implementation** and check the reports: timing must be met (positive WNS and WHS), and the design uses 1 DSP48.
7. **Generate the bitstream**, open the Hardware Manager, connect to the board and program it.

### 6. Program the board

1. Plug the board's **PROG UART** port into the laptop and switch the board on.
2. Run `python vivado/run_vivado.py program`. It loads the bitstream from step 5 (`--bit FILE` loads another). The FPGA keeps the design until the board is switched off.
3. Find the COM port with `python host/dashboard.py --list-ports`. The board shows up as an FTDI USB serial port; if there are two, the UART is usually the higher-numbered one.
4. **Optional (Windows):** Device Manager → Ports → the board's COM port → Properties → Port Settings → Advanced → set **Latency Timer** to 1 ms.

From here, see [Features and controls](#features-and-controls) for what the board does and the commands to run.

**On a different board revision:** two settings come from Digilent's documentation and were confirmed on our board. Both are parameters, so a mismatch costs a rebuild, not a redesign.
- **Microphone edge:** a loud constant hiss with no response to speech means the mic data is read on the wrong clock edge. Rebuild with `--generic MIC_SAMPLE_PHASE=0`.
- **Amplifier enable:** silence on the headphone jack while the LEDs move means the amplifier enable is active low. Invert `AUD_SD` in `rtl/audio_pwm.v`.

## Benchmark against Xilinx FIR Compiler

`python vivado/run_vivado.py bench` builds FIR Compiler v7.2 from the same coefficients (`coeffs/fir_coeffs_fircomp.coe`):
- **Settings:** the same 4 switchable sets, 16-bit data and coefficients, and the board's sample rate.
- **Implementation:** every design is implemented out of context on the board's part.
- **Simulation:** one testbench (`sim/tb_bench.v`) drives all the AXI4-Stream designs, and every output is compared with the Python model.
- **Output:** it writes [`docs/bench_results.md`](docs/bench_results.md). The run takes about 1.5 hours (`--no-fmax` skips the maximum-clock runs).

Results on the Nexys A7-100T's part (`xc7a100tcsg324-1`):

| Design | Ch | Interface | Symmetry used | LUT | FF | DSP48 | BRAM (18K) | Fmax (est.) | Clocks per sample | Latency (clocks) | Bit-exact |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `fir_serial` | 1 | strobe | no | 92 | 73 | 1 | 3 | 232 MHz | 376 | 376 | yes |
| FIR Compiler, non-symmetric | 1 | AXI4-Stream | no | 74 | 178 | 1 | 2 | 384 MHz | 371 | 383 | yes |
| `fir_sym` | 1 | strobe | yes | 105 | 76 | 1 | 2 | 241 MHz | 192 | 192 | yes |
| `fir_axis` | 1 | AXI4-Stream | yes | 104 | 94 | 1 | 2 | 234 MHz | 193 | 193 | yes |
| FIR Compiler, symmetric | 1 | AXI4-Stream | yes | 69 | 180 | 1 | 2 | 365 MHz | 186 | 198 | yes |
| `fir_axis` | 2 | AXI4-Stream | yes | 121 | 107 | 1 | 2 | 234 MHz | 193 | 193 | yes |
| FIR Compiler, symmetric | 2 | AXI4-Stream | yes | 74 | 206 | 1 | 2 | 330 MHz | 186 | 198 | yes |

What it shows:

- **Even:** the same DSP and block RAM count (except `fir_serial`, whose ROM takes a RAMB36 because it stores every tap), and the same results bit for bit.
- **Ours better:** our cores use about half the flip-flops and have slightly lower latency, and they saturate the output.
- **FIR Compiler better:** it uses 20–40% fewer LUTs, reaches a much higher clock (about 330–385 MHz against 230–240 MHz) through deeper pipelining, and takes 186 clocks per sample to our 193.
- **For this board:** at 98.3 MHz and 48 kHz none of the speed differences matter (2,048 clocks per sample are available).
- **Closing the gap:** the main ways are deeper pipelining of the address and control logic, and sizing the accumulator from the coefficients as FIR Compiler does (33 bits here, against our general-purpose 40).

Fmax is estimated as 1 / (period − WNS) from a run targeting 3 ns. FIR Compiler outputs the full-precision 33-bit sum (it cannot saturate), so its output is compared with the model before rounding. See [`docs/bench_results.md`](docs/bench_results.md) for the timing slack at 98.3 MHz and the exact settings.

## Verification

| Test | Result |
| --- | --- |
| Core tests (`sim/check_sim.py`): `fir_serial`; `fir_sym` with 1 and 2 channels; `fir_axis` with 1 and 2 channels | All pass: 0 mismatches against the Python model in every test (impulse, tones, 20,000 random samples, worst-case gain, crosstalk, overrun, reset, backpressure) |
| Mutation check | Deliberately wrong rounding (in each core) and a wrong centre tap (in `fir_sym`) both make the tests fail |
| Synthesis checks (`run_vivado.py synth`), with the core tests rerun on each post-synthesis netlist | All pass: 1 DSP48, block RAM only, timing met; netlists bit-exact |
| Microphone front end (`sim/check_mic.py`) | Bit-exact with the model at all four gains; tone levels within 0.1 dB of the expected (gain, CIC droop); saturates cleanly at +36 dB; sampling on the wrong edge is detected |
| Headphone modulator (`sim/check_pwm.py`) | Bit-exact with the model; only driven low or released; 73 dB signal-to-noise in a 16 kHz band; stable at full scale |
| Whole board (`sim/check_top.py`), microphone and laptop inputs, bypass, set and gain changes, the laptop pausing | All pass: one packet every frame, none lost; every output bit-exact; microphone samples equal the model; the laptop's samples arrive complete and in order; the FIFO running dry is flagged once and playback recovers; headphone bits equal the model; display and LEDs correct. With the real MMCM model the clock locks and everything works |
| Laptop software (`host/test_link.py`) | All pass, including a replay of the RTL's own UART bytes (0 mismatches) and the dashboard's self-test |
| Bitstream (`run_vivado.py bitstream`) | Timing met, no DRC errors or critical warnings |
| Benchmark (`run_vivado.py bench`) | Our cores and FIR Compiler all bit-exact against the model; see above |
| Hardware (Nexys A7-100T, dashboard on the USB-UART) | 60 s live: 2.5 million samples checked, 0 mismatches; 3 short byte losses on the laptop's USB side were caught and skipped, not counted as mismatches |

## Changing the filter

1. Run `python design/fir_design.py` with the new specification (see [step 2](#2-design-the-coefficients-optional)). It rewrites everything in `coeffs/`, including `fir_params.vh`. Nothing needs editing by hand:
   - the RTL reads the tap count, the address widths and the cutoffs shown on the display from `fir_params.vh`;
   - the test scripts and the laptop software read `fir_params.json` and the coefficient files.
2. Run the simulations (step 3) and confirm they pass.
3. Rebuild the bitstream (step 5) and program the board (step 6). The display, the dashboard and `run_file.py` pick up the new cutoffs and coefficients by themselves. The board and `coeffs/` must match: with an old bitstream the dashboard reports mismatches.

Limits:
- **Cutoffs:** at most 4 (the two switches select one of four sets).
- **Clocks per sample:** the filter has to finish within its frame. On the board `fir_axis` filters one channel in (N + 1) / 2 + 7 clocks, so up to about 4,000 taps would fit in the 2,048. The design script checks a stricter budget (two channels, about 2,000 taps).
- **Display:** cutoffs of 10 kHz and above are shown in kHz.

A narrower transition band needs more taps: halving it to 250 Hz roughly doubles the count to about 740. That fits in the time available, and the script sizes the memories to suit.

## Project history

1. **A UART filter:** the project began as an FIR filter that a PC would feed over a UART link and compare against a software model. The proposal slides are in [`docs/ProjectProposal_slides.pdf`](docs/ProjectProposal_slides.pdf).
2. **Real-time audio:** it then moved to real-time audio on a Basys 3 with a Pmod I2S2 (line in, line out, stereo), which makes the filter audible. That version is kept in [`legacy/pmod_i2s2/`](legacy/pmod_i2s2/README.md).
3. **This version:** the Nexys A7 has a microphone and an audio output on the board, so it needs no Pmod. The original idea of a PC feeding and checking the filter returned as the laptop link and dashboard.

`legacy/parameter-entry.py` (with `legacy/csv-params/`) is an early helper from the first UART design. It saves a few test parameters to a CSV file (run it from `legacy/`), and nothing in the current design uses it.
