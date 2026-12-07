import math
from scipy.signal import kaiser_atten, kaiser_beta, kaiserord


def next_power_of_2(x):
    return 1 if x == 0 else 2 ** (x - 1).bit_length()


def calculate_fir_specs():
    # Default baseline parameters
    fs = 48_000
    atten_db = 60.0
    design_margin_db = 3.0
    transition = 500.0
    cutoffs = [1000, 2000, 4000, 8000]
    coef_bits = 16


    print("--- FIR Filter Interactive Design Tool ---")
    print("Select the primary variable you want to fix:")
    print("1. FS (Sample Rate in Hz)")
    print("2. ATTEN_DB (Stopband Attenuation in dB)")
    print("3. TRANSITION (Transition Width in Hz)")
    print("4. NUMTAPS (Exact Tap Count, e.g., to fit hardware limits)")
    print("5. SET_STRIDE (BRAM Words per Set, power of 2)")
    print("6. COEF_BITS (Coefficient Bit Width, e.g., 16 for Q1.15)")

    choice = input("\nEnter choice (1-6): ").strip()

    if choice == "1":
        fs = float(input("Enter desired FS (Hz) [default 48000]: "))
        # Adjust transition proportionally to keep tap count similar, or keep fixed
        transition = round(fs * (500.0 / 48000.0), 1)
        print(
            f"-> Suggested TRANSITION scaled to {transition} Hz to maintain filter"
            " shape."
        )

    elif choice == "2":
        atten_db = float(input("Enter desired ATTEN_DB (dB) [default 60]: "))

    elif choice == "3":
        transition = float(input("Enter desired TRANSITION (Hz) [default 500]: "))

    elif choice == "4":
        target_taps = int(
            input("Enter desired NUMTAPS (will be forced odd) [default 383]: ")
        )
        target_taps |= 1  # Force odd for Type I linear phase

        sub = (
            input(
                "Solve for (A)ttenuation or (T)ransition width? [A/T]: "
            )
            .strip()
            .upper()
        )
        if sub == "A":
            # kaiser_atten returns the total attenuation (including margin)
            total_atten = kaiser_atten(target_taps, transition / (fs / 2))
            atten_db = round(total_atten - design_margin_db, 2)
        else:
            # Rearranging Kaiser formula: width = (total_atten - 7.95) / (2.285 * (N - 1) * pi)
            total_atten = atten_db + design_margin_db
            norm_width = (total_atten - 7.95) / (2.285 * (target_taps - 1) * math.pi)
            transition = round(norm_width * (fs / 2), 2)

    elif choice == "5":
        stride = int(input("Enter desired SET_STRIDE (power of 2) [default 512]: "))
        stride = next_power_of_2(stride)
        # Maximize taps to fit inside the chosen BRAM stride
        max_taps = stride - 1  # Largest odd number < stride
        total_atten = kaiser_atten(max_taps, transition / (fs / 2))
        atten_db = round(total_atten - design_margin_db, 2)
        print(
            f"-> Maximized filter to {max_taps} taps to utilize your {stride}-word"
            " BRAM stride."
        )

    elif choice == "6":
        coef_bits = int(input("Enter desired COEF_BITS [default 16]: "))
        # Theoretical quantization noise floor is ~6.02 dB per bit
        max_practical_atten = round((coef_bits - 1) * 6.02, 1)
        # Margin shrinks with more bits, grows with fewer bits
        design_margin_db = round(48.0 / coef_bits, 1)
        atten_db = min(atten_db, max_practical_atten - design_margin_db)
        print(
            f"-> Adjusted DESIGN_MARGIN_DB to {design_margin_db} dB for"
            f" Q1.{coef_bits-1} format."
        )

    else:
        print("Invalid choice. Using baseline defaults.")

    # Recalculate dependent variables
    total_atten = atten_db + design_margin_db
    numtaps, beta = kaiserord(total_atten, transition / (fs / 2))
    numtaps |= 1  # Ensure odd
    set_stride = next_power_of_2(numtaps)

    # Ensure cutoffs remain valid (< Nyquist - transition/2)
    nyquist = fs / 2
    valid_cutoffs = [c for c in cutoffs if c < (nyquist - transition)]
    if len(valid_cutoffs) < len(cutoffs):
        # Rescale cutoffs proportionally if FS was lowered significantly
        valid_cutoffs = [
            int(nyquist * ratio) for ratio in [0.04, 0.08, 0.16, 0.33]
        ]

    # Output final configuration
    print("\n=== Suggested Filter Configuration ===")
    print(f"FS               = {int(fs):_}  # audio sample rate (Hz)")
    print(f"ATTEN_DB         = {atten_db}  # stopband attenuation spec (dB)")
    print(
        f"DESIGN_MARGIN_DB = {design_margin_db}  # quantization safety margin"
        " (dB)"
    )
    print(f"TRANSITION       = {transition}  # transition width (Hz)")
    print(f"CUTOFFS          = {valid_cutoffs}  # -6 dB cutoff per set")
    print(f"COEF_BITS        = {coef_bits}  # Q1.{coef_bits - 1}")
    print(f"SET_STRIDE       = {set_stride}  # BRAM words per set (power of 2)")
    print(f"# Calculated Results -> numtaps: {numtaps}, beta: {beta:.4f}")


if __name__ == "__main__":
  calculate_fir_specs()
