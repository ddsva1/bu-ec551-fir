// audio_pwm.v - mono headphone output on the Nexys A7's AUD_PWM pin
//
// A second-order delta-sigma modulator turns 16-bit samples into a 1-bit
// stream at 3.072 MHz (64 bits per 48 kHz sample; one update when
// pos[4:0] == 0). The board's analog low-pass filter turns the bit density
// back into audio. Updating at 3.072 MHz rather than the 98 MHz system clock
// keeps the number of edges low: the pin is open-drain with a pull-up, so its
// rising edges are slow, and fewer edges means less distortion from them.
//
// Structure (Boser-Wooley, integrator gains 1/2, bit-exact with
// sim/audio_models.py):
//   u   = x - (x >>> 2)                  0.75 x: keeps the loop out of overload
//   i1 += (u  - fb) >>> 1
//   i2 += (i1 - fb) >>> 1                using the new i1
//   bit = (i2 >= 0);  fb = bit ? 32767 : -32768 for the next update
// Measured in simulation: stable up to 0.9 of full scale before the 0.75 scale;
// about 73 dB SNR in a 16 kHz band (sim/check_pwm.py, after a model of the
// board's analog filter).
//
// AUD_PWM must be driven open-drain: low for 0, high impedance for 1.
// AUD_SD high enables the board's audio amplifier.

module audio_pwm (
    input  wire               clk,
    input  wire               rst,
    input  wire [4:0]         pos,          // frame_timer pos[4:0]
    input  wire signed [15:0] in_sample,
    input  wire               in_valid,
    output wire               aud_pwm,
    output wire               aud_sd,
    output reg                pdm_bit       // the modulator output, for testing
);
    reg  signed [15:0] x;
    reg  signed [23:0] i1, i2;
    wire signed [23:0] fb  = pdm_bit ? 24'sd32767 : -24'sd32768;
    wire signed [23:0] u   = x - (x >>> 2);
    wire signed [23:0] i1n = i1 + ((u - fb) >>> 1);
    wire signed [23:0] i2n = i2 + ((i1n - fb) >>> 1);

    always @(posedge clk) begin
        if (rst) begin
            x       <= 0;
            i1      <= 0;
            i2      <= 0;
            pdm_bit <= 1'b0;
        end else begin
            if (in_valid) x <= in_sample;
            if (pos == 5'd0) begin
                i1      <= i1n;
                i2      <= i2n;
                pdm_bit <= (i2n >= 0);
            end
        end
    end

    assign aud_pwm = pdm_bit ? 1'bz : 1'b0;
    assign aud_sd  = 1'b1;
endmodule
