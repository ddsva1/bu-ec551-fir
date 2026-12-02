# EC551 FIR audio demo on a Nexys A7-100T

This package contains the original project files and the board-level sources for
the **Digilent Nexys A7-100T + Pmod I2S2** demo. Begin here for the build and bench
instructions. The companion slides document earlier design iterations.

## Build in Vivado

1. Extract this entire ZIP. Open Vivado with Artix-7 device support installed.
2. In the Vivado **Tcl Console**, enter the following, with the full path to the
   extracted script. Keep the braces if there are spaces in the path, and use
   forward slashes on Windows.

   ```tcl
   source {C:/path/to/bu-ec551-fir-main/build_vivado.tcl}
   ```

3. The script creates the project for `xc7a100tcsg324-1`, adds the sources, sets
   `top_nexys_a7` as top, and runs synthesis, implementation, and bitstream
   generation. On success, the bitstream should be at
   `vivado_build/ec551_audio_fir.runs/impl_1/top_nexys_a7.bit`. Check
   `vivado_build/timing_summary.rpt` for internal timing closure and
   `utilization.rpt` for the DSP and block RAM mapping before proceeding.
4. For manual setup, add all six `rtl/*.v` files, `fir_design/fir_serial.v`,
   and `fir_design/fir_coeffs.mem` as **Design Sources**. Add
   `constraints/nexys_a7_100t_pmod_i2s2.xdc` as a **Constraints** file. Select the
   Nexys A7-100T part above, select `top_nexys_a7` as top, and run **Generate Bitstream**.
   The files under `sim/` are for the Icarus test. The coefficient file must
   remain available to `$readmemh` during the build.

## Connect and run

1. With board power off, set the Pmod I2S2 jumper **JP1 to SLV** and plug the Pmod
   into **JA**, with pin 1 aligned. Connect the player's analog output to
   **line in** and a powered speaker to **line out**. For a scope measurement,
   compare the source and line output at a fixed player volume.
2. Connect the Nexys A7-100T's programming port to your computer with a USB data
   cable. Power on the board. In Vivado, choose **Open Hardware Manager → Open
   Target → Auto Connect → Program Device** and select the generated bitstream.
   Press and release **BTNC** to reset the logic.
3. Play `demo/3kHz_test.wav` on a loop at a moderate volume. Compare bypass,
   1 kHz, and 4 kHz using the table. Then repeat with a voice or music clip so the
   audience can hear the effect across a wider range of frequencies. The
   four rightmost 7-segment digits show the mode.

| SW2 SW1 SW0 | Mode | Display | 3 kHz test tone |
| --- | --- | --- | --- |
| `xx1` | Bypass | `bYP` | Passes |
| `000` | 1 kHz cutoff | `1000` | Strongly attenuated |
| `010` | 2 kHz cutoff | `2000` | Strongly attenuated |
| `100` | 4 kHz cutoff | `4000` | Passes |
| `110` | 8 kHz cutoff | `8000` | Passes |

`x` means either position. The LEDs show a peak bar for the selected output,
in 3 dB steps with a slow decay. If the scope shows residual signal in the
stopband, the bench reading includes codec noise and analog feedthrough.

## Simulate on Windows

With Python, NumPy and Icarus Verilog installed, run this from the extracted
project root. Adjust the Icarus path if needed.

```powershell
$env:Path += ';C:\iverilog\bin'
python -m pip install numpy
Push-Location fir_design
python check_sim.py
Pop-Location
python check_top.py
```

The first test compares 1,200 Verilog outputs per cutoff to a fixed-point
reference. The second drives stereo I2S into the board design for bypass and
all four filter settings. It compares both DAC channels, the LED bar, and
the display, then repeats each mode after reset. It substitutes a simulation
clock pass-through for the physical MMCM.

## Design details

- The clock generator uses a 100 MHz board oscillator and a Xilinx MMCM to
  produce approximately 98.305 MHz. The Pmod receives approximately 24.576 MHz
  MCLK, 3.072 MHz SCLK, and 48 kHz LRCK.
- Incoming I2S is 24-bit stereo. The core filters the upper 16 bits of the mono
  average. Bypass outputs that same mono average, and both DAC channels get the
  same selected 16-bit word with eight zero low bits.
- Each cutoff uses 371 symmetric coefficients in Q1.15. The existing core uses
  a single serial multiply-accumulate datapath. It now masks stored samples
  after reset so the stream restarts with zero history.
- Both paths use the same two-frame digital transport latency. The filtered
  path has an additional FIR group delay of 185 samples (about 3.85 ms).
- Simulation validates the digital data path. Vivado implementation and
  physical-board testing are still required to validate the bitstream, pin
  timing at the codec, and analog audio performance.

Pin and interface references: [Digilent Nexys A7-100T pin mappings](https://github.com/Digilent/digilent-xdc/blob/master/Nexys-A7-100T-Master.xdc),
[Digilent Pmod I2S2 schematic](https://digilent.com/reference/_media/reference/pmod/pmodi2s2/pmodi2s2_sch.pdf),
[Cirrus Logic ADC](https://statics.cirrus.com/pubs/proDatasheet/CS5343-44_F5.pdf),
[Cirrus Logic DAC](https://statics.cirrus.com/pubs/proDatasheet/CS4344-45-48_F2.pdf).
