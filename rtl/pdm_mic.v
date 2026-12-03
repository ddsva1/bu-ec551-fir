// pdm_mic.v - on-board PDM microphone (Nexys A7: ADMP421) to 16-bit samples at 48 kHz
//
// Clock: M_CLK = pos[4] of the frame timer = 98.304 MHz / 32 = 3.072 MHz
// (the mic accepts 1 to 3.3 MHz), so each 48 kHz frame holds exactly 64 mic
// bits. M_LRSEL is tied low.
//
// Capture: M_DATA goes through a two-flip-flop synchronizer and is taken when
// pos[4:0] == SAMPLE_PHASE. M_CLK rises at pos[4:0] = 16, so the default
// phase 16 takes the line as it was about 2 clocks (20 ns) before the rising
// edge, about 140 ns after the falling edge. With M_LRSEL low the mic drives
// its data after the falling edge for the rising edge (Nexys A7 reference
// manual). If a board only gives noise, try SAMPLE_PHASE = 0 (the other edge).
//
// Arithmetic (all integer, bit-exact with sim/audio_models.py):
//   1. CIC decimator, 5 stages, ratio 64: each bit counts as +1 or -1; five
//      cascaded integrators (32-bit, wrapping) run at 3.072 MHz, five combs at
//      48 kHz. Gain 64^5 = 2^30, so the output spans +-2^30.
//   2. Scale to 16 bits: cic >>> 15, saturated to -32768..32767.
//   3. DC blocker: acc += ((x - x_prev) << 10) - (acc >>> 10); y = acc >>> 10
//      (one pole at 1 - 2^-10: corner about 7.5 Hz).
//   4. Gain: y << (2 * gain) (0, +12, +24, +36 dB), saturated to 16 bits.
// The CIC's sinc^5 response is down about 2 dB at 8 kHz and 13 dB at 20 kHz.
//
// The sample for a frame is ready (sample_valid) about 10 clocks after the
// frame's last mic bit, i.e. before the next frame starts at the default phase.

module pdm_mic #(
    parameter integer SAMPLE_PHASE = 16     // 0..31: point in the mic clock period
) (
    input  wire               clk,
    input  wire               rst,
    input  wire [10:0]        pos,          // frame_timer position
    input  wire [1:0]         gain,
    output wire               m_clk,
    output wire               m_lrsel,
    input  wire               m_data,       // asynchronous
    output reg  signed [15:0] sample,
    output reg                sample_valid
);
    assign m_clk   = pos[4];
    assign m_lrsel = 1'b0;

    (* ASYNC_REG = "TRUE" *) reg [1:0] sync;
    always @(posedge clk) sync <= {sync[0], m_data};

    wire capture = (pos[4:0] == SAMPLE_PHASE);
    wire last    = capture && (pos[10:5] == 6'd63);

    // ---- 1. Integrators (one update per mic bit)
    reg signed [31:0] i1, i2, i3, i4, i5;
    reg               decim;
    always @(posedge clk) begin
        decim <= 1'b0;
        if (rst) begin
            i1 <= 0; i2 <= 0; i3 <= 0; i4 <= 0; i5 <= 0;
        end else if (capture) begin
            i1 <= i1 + (sync[1] ? 32'sd1 : -32'sd1);
            i2 <= i2 + i1;
            i3 <= i3 + i2;
            i4 <= i4 + i3;
            i5 <= i5 + i4;
            decim <= last;
        end
    end

    // ---- 1. Combs: one subtractor, used for five clocks per output
    reg signed [31:0] v, z0, z1, z2, z3, z4;
    reg [2:0]         k;                       // comb stage in progress, 5 = idle
    reg               comb_done;
    always @(posedge clk) begin
        comb_done <= 1'b0;
        if (rst) begin
            z0 <= 0; z1 <= 0; z2 <= 0; z3 <= 0; z4 <= 0;
            k  <= 3'd5;
        end else if (decim) begin
            v <= i5;
            k <= 3'd0;
        end else if (k != 3'd5) begin
            case (k)
                3'd0: begin v <= v - z0; z0 <= v; end
                3'd1: begin v <= v - z1; z1 <= v; end
                3'd2: begin v <= v - z2; z2 <= v; end
                3'd3: begin v <= v - z3; z3 <= v; end
                default: begin v <= v - z4; z4 <= v; end
            endcase
            k         <= k + 1'b1;
            comb_done <= (k == 3'd4);
        end
    end

    // ---- 2. Scale, 3. DC blocker, 4. gain
    wire signed [16:0] cic_s = v >>> 15;                  // -32768..32768
    wire signed [15:0] x16   = (cic_s > 17'sd32767) ? 16'sd32767 : cic_s[15:0];
    reg  signed [15:0] x_prev;
    reg  signed [31:0] acc;
    reg                dc_done;
    wire signed [17:0] y18 = acc >>> 10;
    wire signed [23:0] boosted = $signed({{6{y18[17]}}, y18}) <<< (2 * gain);

    always @(posedge clk) begin
        dc_done      <= 1'b0;
        sample_valid <= 1'b0;
        if (rst) begin
            x_prev <= 0;
            acc    <= 0;
            sample <= 0;
        end else begin
            if (comb_done) begin
                acc     <= acc + ($signed({{16{x16[15]}}, x16} - {{16{x_prev[15]}}, x_prev}) <<< 10)
                               - (acc >>> 10);
                x_prev  <= x16;
                dc_done <= 1'b1;
            end
            if (dc_done) begin
                sample       <= (boosted > 24'sd32767)  ? 16'sd32767 :
                                (boosted < -24'sd32768) ? -16'sd32768 : boosted[15:0];
                sample_valid <= 1'b1;
            end
        end
    end
endmodule
