"""Check the Nexys A7-100T RTL through simulated stereo I2S converter interfaces."""
from pathlib import Path
import shutil
import subprocess
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parent
FRAMES = 446
TAPS = 371
MODES = (1, 0, 2, 4, 6)


def write_hex(directory, filename, values, bits):
    mask = (1 << bits) - 1
    (directory / filename).write_text(
        "".join(f"{int(value) & mask:0{bits // 4}x}\n" for value in values)
    )


def meter_model(samples):
    thresholds = [round(32768 * 10 ** (-3 * step / 20)) for step in range(16, 0, -1)]
    bar = 0
    age = 0
    for sample in samples:
        peak = (1 << sum(abs(int(sample)) >= threshold for threshold in thresholds)) - 1
        if peak >= bar:
            bar, age = peak, 0
        elif age == 479:
            bar, age = bar >> 1, 0
        else:
            age += 1
        yield bar


def main():
    index = np.arange(FRAMES)
    angle = 2 * np.pi * index / 48_000
    left = np.rint(2**23 * (0.35 * np.sin(500 * angle) + 0.35 * np.sin(3000 * angle))).astype(np.int64)
    right = np.rint(2**23 * (0.25 * np.cos(500 * angle) + 0.25 * np.sin(10_000 * angle))).astype(np.int64)
    left[80:115] = 2**23 - 1
    right[80:115] = 2**23 - 1
    left[115:140] = -(2**23)
    right[115:140] = -(2**23)
    stereo = ((left & 0xFFFFFF) << 24) | (right & 0xFFFFFF)
    mono = (left + right) >> 9

    coeff_path = ROOT / "fir_design" / "fir_coeffs.mem"
    coeffs = np.array([int(word, 16) for word in coeff_path.read_text().split()], dtype=np.int64)
    coeffs = np.where(coeffs >= 32768, coeffs - 65536, coeffs).reshape(4, 512)

    sources = [
        ROOT / "sim" / "clock_gen_sim.v",
        ROOT / "sim" / "tb_top.v",
        ROOT / "fir_design" / "fir_serial.v",
        *sorted(path for path in (ROOT / "rtl").glob("*.v") if path.name != "clock_gen.v"),
    ]
    with tempfile.TemporaryDirectory(prefix="ec551-i2s-") as tmp:
        directory = Path(tmp)
        shutil.copy2(coeff_path, directory)
        write_hex(directory, "stereo.mem", stereo, 48)
        subprocess.run(
            ["iverilog", "-g2012", "-s", "tb_top", "-o", "sim", *map(str, sources)],
            cwd=directory, check=True,
        )
        for mode in MODES:
            if mode & 1:
                output = mono
            else:
                acc = np.convolve(mono, coeffs[mode >> 1, :TAPS])[:FRAMES]
                output = np.clip((acc + (1 << 14)) >> 15, -32768, 32767)
            dac = np.concatenate(([0, 0], output[:-2]))
            write_hex(directory, "expected.mem", dac, 16)
            write_hex(directory, "led.mem", meter_model(dac), 16)
            subprocess.run(["vvp", "sim", f"+MODE={mode}"], cwd=directory, check=True)


if __name__ == "__main__":
    main()
