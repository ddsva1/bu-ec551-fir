# Legacy: Basys 3 + Pmod I2S2 version

This folder holds the project's first hardware version. It ran on a Digilent Basys 3 with a Pmod I2S2 on header JA: a stereo line-in A/D converter (CS5343) and a line-out D/A converter (CS4344), both on one I2S bus.

It is kept for reference only. Nothing in the current build, tests or scripts uses it. The current design runs on a Nexys A7-100T. Its input is the on-board microphone or audio sent from the laptop over the USB-UART. Its output goes to the board's headphone jack and back to the laptop. See the main [README](../../README.md).

| File | What it was |
|---|---|
| `rtl/top_basys3.v` | Top level: I2S in, filter (stereo `fir_axis`, or mono `fir_serial` with `STEREO = 0`), bypass mux, I2S out, level meter, 4-digit display |
| `rtl/i2s_codec.v` | I2S master for the Pmod: MCLK 24.576 MHz, LRCK 48 kHz, 24-bit frames, plus the 2,048-clock frame counter that `rtl/frame_timer.v` now provides |
| `constraints/basys3_pmod_i2s2.xdc` | Basys 3 pins (xc7a35tcpg236-1), Pmod I2S2 on JA |
| `sim/tb_top.v`, `sim/check_top.py` | Whole-system test with A/D and D/A models |
| `sim/models/adc_cs5343.v`, `sim/models/dac_cs4344.v` | Behavioural models of the Pmod's converters |

## Why it was replaced

- **Laptop input covers line-in.** Audio sent from the laptop over the UART does the line-in's job, with no extra hardware.
- **Built-in outputs cover line-out.** The Nexys A7's headphone jack and playback on the laptop do the line-out's job.
- **The on-board microphone adds live input.** It needs no Pmod.

## Running it

The files were moved without changes. To run them again, put them back where they were:

| File | Back to |
|---|---|
| `i2s_codec.v`, `top_basys3.v` | `rtl/` |
| the converter models | `sim/models/` |
| `tb_top.v`, `check_top.py` | `sim/`, replacing the current system test |
| the constraints | `constraints/` |

Then build with part `xc7a35tcpg236-1`, using `top_basys3` as the top level.
