"""Animate the EC551 Nexys A7 fixed-point FIR reference design.

Default stimulus: the core testbench's 500 Hz, 3 kHz and 10 kHz mix.
Use --input demo for the presentation's 3 kHz tone and bypass sequence.
Keys 1–4 select the cutoff, B toggles bypass, and A resumes cycling.
Use --coeff-mem to verify the regenerated coefficient banks against a ROM.
The analog waveform and audio codec samples are modeled. The causal FIR
delay is preserved. Captures show steady state for each selected bank.
Times New Roman is used when installed, with Liberation Serif as a fallback.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.animation import FuncAnimation, PillowWriter
from matplotlib.font_manager import findfont
from matplotlib.lines import Line2D
import numpy as np
from scipy.signal import firwin, kaiserord
from scipy.signal.windows import hann


FS = 48_000
TRANSITION_HZ = 500
DESIGN_ATTENUATION_DB = 63
Q15 = 1 << 15
Q23 = 1 << 23
ROM_STRIDE = 512
TAPS, BETA = kaiserord(DESIGN_ATTENUATION_DB, TRANSITION_HZ / (FS / 2))
TAPS |= 1
CUTOFFS = (1000, 2000, 4000, 8000)
TAP_INDEX = np.arange(TAPS)
DELAY = (TAPS - 1) // 2
WAVE_SAMPLES = 288
ADC_SAMPLES = 33
FFT_SAMPLES = 960
TEST_TONES = (500, 3000, 10_000)
DEMO_TONES = (3000,)
FRAMES_PER_CUTOFF = 24
FRAME_MS = 100

INK = "#18283f"
MUTED = "#50647d"
GRID = "#dce5ef"
BLUE = "#205fa8"
TEAL = "#007960"
ORANGE = "#a74605"
PURPLE = "#6952a3"


def analog_signal(sample_position, tones):
    """Evaluate the source at arbitrary positions in sample units."""
    seconds = sample_position / FS
    return sum(0.3 * np.sin(2 * np.pi * tone * seconds) for tone in tones)


def digitize(samples):
    """Model the same source on both 24-bit channels, then keep 16 bits."""
    adc_words = np.clip(np.rint(samples * Q23), -Q23, Q23 - 1).astype(np.int64)
    # Averaging two identical channels leaves the original 24-bit word.
    return adc_words, adc_words >> 8


def output_words(accumulator):
    """Apply the serial core's rounding, arithmetic shift and saturation."""
    return np.clip((accumulator + Q15 // 2) >> 15, -Q15, Q15 - 1)


def decibels(amplitude, floor=-90):
    return 20 * np.log10(np.maximum(np.abs(amplitude), 10 ** (floor / 20)))


def spectrum(samples):
    """Return a one-sided Hann-windowed peak-amplitude spectrum in dBFS."""
    window = hann(len(samples), sym=False)
    magnitude = np.abs(np.fft.rfft(samples * window)) / window.sum()
    magnitude[1:-1] *= 2
    return decibels(magnitude, floor=-120)


@dataclass
class FilterDesign:
    sinc: np.ndarray
    window: np.ndarray
    words: np.ndarray
    response_khz: np.ndarray
    response_db: np.ndarray


def design_filter(cutoff):
    ratio = 2 * cutoff / FS
    sinc = ratio * np.sinc(ratio * (TAP_INDEX - DELAY))
    window = np.kaiser(TAPS, BETA)
    taps = firwin(TAPS, cutoff, window=("kaiser", BETA), fs=FS)
    words = np.rint(taps * Q15).astype(np.int64)
    response_length = 8192
    response = np.fft.rfft(words / Q15, n=response_length)
    frequencies = np.fft.rfftfreq(response_length, 1 / FS)
    return FilterDesign(sinc, window, words, frequencies / 1000, decibels(response))


def verify_rom(path, designs):
    expected = np.zeros((len(CUTOFFS), ROM_STRIDE), dtype=np.int64)
    for bank, cutoff in enumerate(CUTOFFS):
        expected[bank, :TAPS] = designs[cutoff].words & 0xFFFF
    actual = np.array([int(word, 16) for word in path.read_text().split()])
    if not np.array_equal(expected.ravel(), actual):
        raise ValueError("ROM contents do not match the four regenerated banks")


def styled_panel(axis, title, xlabel, ylabel, xlim, ylim):
    title_artist = axis.set_title(title, loc="left", color=INK, fontsize=12, weight="bold", pad=8)
    axis.set(xlabel=xlabel, ylabel=ylabel, xlim=xlim, ylim=ylim)
    axis.xaxis.label.set_color(MUTED)
    axis.yaxis.label.set_color(MUTED)
    axis.tick_params(colors=MUTED, labelsize=8, length=0)
    axis.grid(color=GRID, linewidth=0.7)
    axis.set_axisbelow(True)
    for spine in axis.spines.values():
        spine.set_color(GRID)
    return title_artist


def stem_segments(positions, values, baseline=0):
    return [[(position, baseline), (position, value)] for position, value in zip(positions, values)]


def legend(axis, entries, **options):
    handles = [Line2D([], [], **kwargs) for kwargs in entries]
    axis.legend(handles=handles, fontsize=8, frameon=False, labelcolor=INK, **options)


def build_animation(designs, input_mode):
    font = "Times New Roman"
    try:
        findfont(font, fallback_to_default=False)
    except ValueError:
        font = "Liberation Serif"
    plt.rcParams.update({
        "font.family": [font, "serif"],
        "mathtext.fontset": "custom",
        "mathtext.rm": font,
        "mathtext.it": f"{font}:italic",
        "mathtext.cal": f"{font}:italic",
        "mathtext.bf": f"{font}:bold",
        "mathtext.bfit": f"{font}:italic:bold",
    })
    is_demo = input_mode == "demo"
    tones = DEMO_TONES if is_demo else TEST_TONES
    sequence = ((1000, True), (1000, False), (4000, False)) if is_demo else tuple(
        (cutoff, False) for cutoff in CUTOFFS
    )
    fig, grid = plt.subplots(4, 2, figsize=(13.6, 10.3))
    fig.patch.set_facecolor("#f4f7fb")
    fig.subplots_adjust(left=0.078, right=0.966, bottom=0.06, top=0.855, wspace=0.28, hspace=0.88)
    fig.text(0.078, 0.956, "EC551 FPGA Audio Filter", color=INK, fontsize=25, weight="bold")
    fig.text(
        0.079, 0.916,
        f"Fixed-point simulation   /   {'3 kHz demo' if is_demo else '0.5 + 3 + 10 kHz testbench'}"
        f"   /   48 kHz   /   {TAPS} taps   /   Kaiser β = {BETA:.3f}",
        color=MUTED, fontsize=11,
    )
    cutoff_label = fig.text(0.964, 0.916, "", ha="right", color=INK, fontsize=12, weight="bold")

    analog_ax, adc_ax, sinc_ax, taps_ax, response_ax, products_ax, output_ax, spectrum_ax = grid.flat
    wave_ms = np.arange(WAVE_SAMPLES) * 1000 / FS
    adc_ms = wave_ms[:ADC_SAMPLES]
    analog_positions = np.linspace(0, WAVE_SAMPLES - 1, WAVE_SAMPLES * 8)
    zoom_positions = np.linspace(0, ADC_SAMPLES - 1, ADC_SAMPLES * 8)
    wave_xlim = (0, wave_ms[-1])
    wave_ylim = (-1.03, 1.03)
    tap_xlim = (-4, TAPS + 3)
    styled_panel(analog_ax, "1. Analog Input  $x(t)$", "Time in capture (ms)", "Amplitude", wave_xlim, wave_ylim)
    styled_panel(adc_ax, "2. Sampling and 24-Bit Digitization", "Time in capture (ms)", "Amplitude",
                 (adc_ms[0], adc_ms[-1]), (-1.30, 1.05))
    adc_ax.set_yticks([-1, -0.5, 0, 0.5, 1])
    styled_panel(sinc_ax, "3. Ideal Sinc and Kaiser Window", "Tap index $k$", "Sinc amplitude", tap_xlim, (-0.11, 0.37))
    styled_panel(taps_ax, "4. Q1.15 Windowed-Sinc Coefficients  $h[k]$", "Tap index $k$", "Coefficient", tap_xlim, (-0.11, 0.37))
    styled_panel(response_ax, "5. FIR Magnitude Response  $|H(f)|$", "Frequency (kHz)", "Gain (dB)", (0, 12), (-90, 5))
    styled_panel(products_ax, "6. Convolution at the Marked Sample", "Tap index $k$", "Product", tap_xlim, (-0.27, 0.27))
    output_title = styled_panel(output_ax, "7. Filtered Output  $y[n]$", "Time in capture (ms)", "Amplitude", wave_xlim, wave_ylim)
    styled_panel(spectrum_ax, "8. Input and Output Spectra (Hann Window)", "Frequency (kHz)",
                 "Amplitude (dBFS)", (0, 12), (-120, 3))

    analog, = analog_ax.plot(analog_positions * 1000 / FS, np.zeros_like(analog_positions), color=BLUE, lw=1.8)
    zoom, = adc_ax.plot(zoom_positions * 1000 / FS, np.zeros_like(zoom_positions), color=BLUE, lw=1, alpha=0.55)
    adc_stems = adc_ax.vlines(adc_ms, 0, 0, color=ORANGE, alpha=0.8, lw=0.9)
    sampled, = adc_ax.plot(adc_ms, np.zeros(ADC_SAMPLES), "o", ms=5, mfc="white", mec=BLUE, mew=0.9, zorder=3)
    digitized, = adc_ax.plot(adc_ms, np.zeros(ADC_SAMPLES), ".", ms=4, color=ORANGE, zorder=4)
    legend(adc_ax, [
        dict(label="Ideal sample", marker="o", linestyle="none", mfc="white", mec=BLUE),
        dict(label="24-bit ADC code", marker=".", linestyle="none", color=ORANGE),
    ], loc="lower right", ncols=2)

    adc_ax.text(0.02, 0.06, "FIR input uses the top 16 bits", transform=adc_ax.transAxes,
                color=MUTED, fontsize=8, bbox=dict(fc="white", ec="none", alpha=0.88))

    window_ax = sinc_ax.twinx()
    window_ax.set(ylim=(0, 1.17), ylabel="Window weight", yticks=[0, 0.5, 1])
    window_ax.yaxis.label.set_color(PURPLE)
    window_ax.tick_params(colors=PURPLE, labelsize=8, length=0)
    for spine in window_ax.spines.values():
        spine.set_visible(False)
    sinc_line, = sinc_ax.plot(TAP_INDEX, np.zeros(TAPS), "o-", color=BLUE, ms=3, lw=1.2)
    window_ax.plot(TAP_INDEX, designs[CUTOFFS[0]].window, "--", color=PURPLE, lw=1.4)
    legend(sinc_ax, [
        dict(label="Ideal sinc", color=BLUE, marker="o"),
        dict(label="Kaiser window", color=PURPLE, linestyle="--"),
    ], loc="upper left", ncols=2)

    taps_ax.text(0.98, 0.93, "Sinc × Kaiser, DC-normalized, then rounded",
                 transform=taps_ax.transAxes, ha="right", va="top", color=MUTED, fontsize=8)
    tap_stems = taps_ax.vlines(TAP_INDEX, 0, 0, color=TEAL, lw=1.15)
    tap_dots, = taps_ax.plot(TAP_INDEX, np.zeros(TAPS), ".", color=TEAL, ms=5)

    response, = response_ax.plot([], [], color=TEAL, lw=1.65)
    cutoff_marker = response_ax.axvline(1, color=PURPLE, ls="--", lw=1)
    tone_khz = np.array(tones) / 1000
    tone_gain = response_ax.scatter(tone_khz, np.zeros(len(tones)), color=ORANGE, s=23, zorder=3)
    legend(response_ax, [
        dict(label="Design cutoff", color=PURPLE, linestyle="--"),
        dict(label="Input tones", color=ORANGE, marker="o", linestyle="none"),
    ], loc="lower left", ncols=2)

    products_ax.axhline(0, color=GRID, lw=1)
    product_stems = products_ax.vlines(TAP_INDEX, 0, 0, color=PURPLE, lw=1.4)
    sum_label = products_ax.text(0.98, 0.92, "", transform=products_ax.transAxes,
                                 ha="right", va="top", color=INK, fontsize=9,
                                 bbox=dict(fc="white", ec="none", alpha=0.92))

    output, = output_ax.plot(wave_ms, np.zeros(WAVE_SAMPLES), ".-", ms=2.6, color=TEAL, lw=1.25)
    output_marker = output_ax.axvline(0, color=PURPLE, ls="--", lw=0.9)
    output_dot, = output_ax.plot([], [], "o", ms=6, color=PURPLE, zorder=4)
    delay_label = output_ax.text(
        0.98, 0.90, "", transform=output_ax.transAxes, ha="right", va="top",
        color=MUTED, fontsize=8, bbox=dict(fc="white", ec="none", alpha=0.9),
    )

    fft_khz = np.fft.rfftfreq(FFT_SAMPLES, 1 / FS) / 1000
    raw_fft, = spectrum_ax.plot(fft_khz, np.full_like(fft_khz, -120), color=BLUE, lw=1.5, label="Input")
    output_fft, = spectrum_ax.plot(fft_khz, np.full_like(fft_khz, -120), color=ORANGE, lw=1.15,
                                  linestyle=(0, (3, 1.5)), label="Filtered Output")
    spectrum_legend = spectrum_ax.legend(loc="upper center", fontsize=8, ncols=2,
                                         frameon=False, labelcolor=INK)
    spectrum_ax.set_xticks([0, 0.5, 3, 6, 10, 12])
    spectrum_ax.set_yticks(np.arange(-120, 1, 20))
    tone_basis = np.exp(-2j * np.pi * tone_khz[:, None] * 1000 * TAP_INDEX / FS)
    keys = {str(index): cutoff for index, cutoff in enumerate(CUTOFFS, 1)}

    manual = None
    state = sequence[0]

    def update(frame):
        nonlocal state
        cutoff_index, local_frame = divmod(frame, FRAMES_PER_CUTOFF)
        state = manual if manual is not None else sequence[cutoff_index]
        cutoff, bypass = state
        design = designs[cutoff]
        start = TAPS + 2 * frame
        sample_positions = start + np.arange(-TAPS + 1, FFT_SAMPLES)
        samples = analog_signal(sample_positions, tones)
        adc_words, x = digitize(samples)
        accumulators = np.convolve(x, design.words, mode="valid")
        x_now = x[TAPS - 1:]
        y = x_now if bypass else output_words(accumulators)
        q15_taps = design.words / Q15
        mode = "Bypass" if bypass else "FIR active"
        cutoff_label.set_text(f"{mode}   /   {cutoff / 1000:g} kHz bank")

        analog.set_ydata(analog_signal(start + analog_positions, tones))
        zoom.set_ydata(analog_signal(start + zoom_positions, tones))
        adc_slice = slice(TAPS - 1, TAPS - 1 + ADC_SAMPLES)
        sampled.set_ydata(samples[adc_slice])
        digitized.set_ydata(adc_words[adc_slice] / Q23)
        adc_stems.set_segments(stem_segments(adc_ms, adc_words[adc_slice] / Q23))

        sinc_line.set_ydata(design.sinc)
        tap_stems.set_segments(stem_segments(TAP_INDEX, q15_taps))
        tap_dots.set_ydata(q15_taps)
        response.set_data(design.response_khz, design.response_db)
        cutoff_marker.set_xdata([cutoff / 1000] * 2)
        tone_gain.set_offsets(np.column_stack((tone_khz, decibels(tone_basis @ q15_taps))))

        cursor = 6 + round((WAVE_SAMPLES - 13) * local_frame / (FRAMES_PER_CUTOFF - 1))
        delay_line = x[cursor + TAPS - 1 - TAP_INDEX]
        products = design.words * delay_line
        product_stems.set_segments(stem_segments(TAP_INDEX, products / Q15**2))
        fir_word = output_words(products.sum())
        annotation = f"FIR word = {fir_word:,d}"
        if bypass:
            annotation += "  (bypassed)"
        sum_label.set_text(annotation)
        output.set_ydata(y[:WAVE_SAMPLES] / Q15)
        output_marker.set_xdata([wave_ms[cursor]] * 2)
        output_dot.set_data([wave_ms[cursor]], [y[cursor] / Q15])
        output_title.set_text(r"7. Bypass Output  $y[n]$" if bypass else r"7. Filtered Output  $y[n]$")
        delay_label.set_text("Output uses raw samples" if bypass else "FIR group delay  185 samples / 3.85 ms")

        raw_fft.set_ydata(spectrum(x_now / Q15))
        output_fft.set_ydata(spectrum(y / Q15))
        spectrum_legend.get_texts()[1].set_text("Bypass Output" if bypass else "Filtered Output")

    def select_cutoff(event):
        nonlocal manual
        if event.key in keys:
            manual = (keys[event.key], False)
        elif event.key == "b":
            cutoff, bypass = manual if manual is not None else state
            manual = (cutoff, not bypass)
        elif event.key == "a":
            manual = None

    fig.canvas.mpl_connect("key_press_event", select_cutoff)
    frames = FRAMES_PER_CUTOFF * len(sequence)
    animation = FuncAnimation(fig, update, frames=frames, interval=FRAME_MS, cache_frame_data=False)
    return fig, animation


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", choices=("testbench", "demo"), default="testbench")
    parser.add_argument("--coeff-mem", type=Path, help="Verify the four coefficient banks against this ROM")
    parser.add_argument("--gif", type=Path, help="Export the animation as a GIF")
    args = parser.parse_args()

    designs = {cutoff: design_filter(cutoff) for cutoff in CUTOFFS}
    if args.coeff_mem:
        try:
            verify_rom(args.coeff_mem, designs)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    fig, animation = build_animation(designs, args.input)
    if args.gif:
        animation.save(args.gif, writer=PillowWriter(fps=1000 / FRAME_MS), dpi=88)
    else:
        plt.show()
    plt.close(fig)


if __name__ == "__main__":
    main()
