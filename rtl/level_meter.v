// level_meter.v - 16-LED peak meter, 3 dB per LED
//
// Tracks the peak |sample| over a window of WINDOW samples (default 1,024 =
// 21 ms at 48 kHz). At the end of each window the bar jumps up to the new
// peak at once, or falls by one LED per DECAY_WINDOWS windows (default 4:
// 3 dB per 85 ms) when the sound gets quieter.
//
// LED i (0..15) lights when the peak reaches 32767 x 10^(-3(15-i)/20):
// LED 15 at full scale, LED 0 at -45 dB.

module level_meter #(
    parameter integer WINDOW        = 1024,
    parameter integer DECAY_WINDOWS = 4
) (
    input  wire               clk,
    input  wire               rst,
    input  wire               in_valid,
    input  wire signed [15:0] in_sample,
    output reg  [15:0]        led
);
    function [15:0] threshold(input integer i);
        case (i)
            0: threshold = 16'd184;    1: threshold = 16'd260;    2: threshold = 16'd368;
            3: threshold = 16'd519;    4: threshold = 16'd734;    5: threshold = 16'd1036;
            6: threshold = 16'd1464;   7: threshold = 16'd2067;   8: threshold = 16'd2920;
            9: threshold = 16'd4125;  10: threshold = 16'd5827;  11: threshold = 16'd8231;
           12: threshold = 16'd11626; 13: threshold = 16'd16422; 14: threshold = 16'd23197;
           default: threshold = 16'd32767;
        endcase
    endfunction

    // |sample|, with -32768 counted as 32767
    wire [15:0] mag = in_sample[15] ? ((in_sample == -16'sd32768) ? 16'd32767 : -in_sample)
                                    : in_sample;

    reg [15:0] peak;
    reg [$clog2(WINDOW)-1:0] n;
    reg [$clog2(DECAY_WINDOWS+1)-1:0] hold;
    reg [4:0] level, shown;                // number of LEDs lit, 0..16

    integer i;
    always @(*) begin
        level = 0;
        for (i = 0; i < 16; i = i + 1)
            if (peak >= threshold(i)) level = i + 1;
    end

    always @(posedge clk) begin
        if (rst) begin
            peak  <= 0;
            n     <= 0;
            hold  <= 0;
            shown <= 0;
            led   <= 0;
        end else if (in_valid) begin
            if (n == WINDOW - 1) begin
                n    <= 0;
                peak <= mag;
                if (level >= shown) begin
                    shown <= level;
                    hold  <= 0;
                end else if (hold == DECAY_WINDOWS - 1) begin
                    shown <= shown - 1'b1;
                    hold  <= 0;
                end else begin
                    hold <= hold + 1'b1;
                end
            end else begin
                n <= n + 1'b1;
                if (mag > peak) peak <= mag;
            end
        end else begin
            led <= (shown >= 16) ? 16'hFFFF : ((16'd1 << shown) - 1'b1);
        end
    end
endmodule
