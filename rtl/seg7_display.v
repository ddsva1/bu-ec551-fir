// seg7_display.v - 4-digit 7-segment display for the audio filter
//
// Shows the selected cutoff in Hz (FIR_CUTOFF_0..3 from fir_params.vh, so it
// follows design/fir_design.py), or "bYP " in bypass. Cutoffs of 10 kHz and
// above are shown in kHz with one decimal, e.g. 12500 -> " 12.5".
// The rightmost decimal point lights when the filter has dropped a sample
// (overrun).
//
// The Basys 3 display is multiplexed: one digit is lit at a time, each for
// 2^(REFRESH_BITS-2) clocks (default 2^16 = 0.67 ms at 98.304 MHz, so the
// whole display refreshes at 375 Hz). Segments and anodes are active low;
// an[3] is the leftmost digit; seg[0..6] = segments a..g.

`include "fir_params.vh"

module seg7_display #(
    parameter integer REFRESH_BITS = 18
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       bypass,
    input  wire [1:0] set_sel,
    input  wire       overrun,
    output reg  [6:0] seg,
    output reg        dp,
    output reg  [3:0] an
);
    localparam [3:0] C_B = 4'hA, C_Y = 4'hB, C_P = 4'hC, C_BLANK = 4'hF;

    // Character for digit position pos (3 = leftmost) of a cutoff in Hz
    function [3:0] cutoff_char(input integer v, input integer pos);
        integer t;
        begin
            if (v < 10000) begin
                if (pos > 0 && v < 10 ** pos) cutoff_char = C_BLANK;     // leading blank
                else                          cutoff_char = (v / 10 ** pos) % 10;
            end else begin
                t = (v + 50) / 100;                                    // tenths of kHz
                if (pos == 3) cutoff_char = C_BLANK;
                else          cutoff_char = (t / 10 ** pos) % 10;
            end
        end
    endfunction

    function [15:0] cutoff_chars(input integer v);
        cutoff_chars = {cutoff_char(v, 3), cutoff_char(v, 2), cutoff_char(v, 1), cutoff_char(v, 0)};
    endfunction

    localparam [15:0] CH0 = cutoff_chars(`FIR_CUTOFF_0);
    localparam [15:0] CH1 = cutoff_chars(`FIR_CUTOFF_1);
    localparam [15:0] CH2 = cutoff_chars(`FIR_CUTOFF_2);
    localparam [15:0] CH3 = cutoff_chars(`FIR_CUTOFF_3);
    // decimal point after the units of kHz (digit 1) for cutoffs >= 10 kHz
    localparam [3:0] KHZ = {`FIR_CUTOFF_3 >= 10000, `FIR_CUTOFF_2 >= 10000,
                            `FIR_CUTOFF_1 >= 10000, `FIR_CUTOFF_0 >= 10000};

    function [6:0] segments(input [3:0] c);   // active low, {g,f,e,d,c,b,a}
        case (c)
            4'd0: segments = 7'b1000000;  4'd1: segments = 7'b1111001;
            4'd2: segments = 7'b0100100;  4'd3: segments = 7'b0110000;
            4'd4: segments = 7'b0011001;  4'd5: segments = 7'b0010010;
            4'd6: segments = 7'b0000010;  4'd7: segments = 7'b1111000;
            4'd8: segments = 7'b0000000;  4'd9: segments = 7'b0010000;
            C_B:  segments = 7'b0000011;  C_Y:  segments = 7'b0010001;
            C_P:  segments = 7'b0001100;  default: segments = 7'b1111111;
        endcase
    endfunction

    reg  [REFRESH_BITS-1:0] cnt;
    wire [1:0]  digit = cnt[REFRESH_BITS-1 -: 2];
    reg  [15:0] chars;
    reg         khz;

    always @(*) begin
        case (set_sel)
            2'd0: chars = CH0;
            2'd1: chars = CH1;
            2'd2: chars = CH2;
            default: chars = CH3;
        endcase
        khz = KHZ[set_sel];
        if (bypass) begin
            chars = {C_B, C_Y, C_P, C_BLANK};
            khz   = 1'b0;
        end
    end

    always @(posedge clk) begin
        if (rst) begin
            cnt <= 0;
            an  <= 4'b1111;
            seg <= 7'b1111111;
            dp  <= 1'b1;
        end else begin
            cnt <= cnt + 1'b1;
            an  <= ~(4'b0001 << digit);
            seg <= segments(chars[digit*4 +: 4]);
            dp  <= ~((digit == 2'd1 && khz) || (digit == 2'd0 && overrun));
        end
    end
endmodule
