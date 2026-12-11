// seg7_display.v - 7-segment display for the audio filter (4 or 8 digits)
//
// Right four digits: the selected cutoff in Hz (FIR_CUTOFF_0..3 from
// fir_params.vh, so they follow design/fir_design.py), or "bYP " in bypass.
// Cutoffs of 10 kHz and above are shown in kHz with one decimal (" 12.5").
// Left four digits (NDIG = 8, the Nexys A7): the input source, "nIC " for the
// on-board microphone or "PC  " for audio from the laptop.
// The rightmost decimal point lights while err is high.
//
// The display is multiplexed: one digit is lit at a time, each for
// 2^(REFRESH_BITS - log2(NDIG)) clocks (8 digits: 2^15 = 0.33 ms at
// 98.304 MHz, the whole display 375 times a second). Segments and anodes are
// active low; an[0] is the rightmost digit; seg[0..6] = segments a..g.

`include "fir_params.vh"

module seg7_display #(
    parameter integer REFRESH_BITS = 18,
    parameter integer NDIG         = 8        // 4 or 8
) (
    input  wire            clk,
    input  wire            rst,
    input  wire            bypass,
    input  wire [1:0]      set_sel,
    input  wire            src_laptop,
    input  wire            err,
    output reg  [6:0]      seg,
    output reg             dp,
    output reg  [NDIG-1:0] an
);
    localparam integer DW = (NDIG > 4) ? 3 : 2;   // digit counter bits

    // 5-bit character codes: 0..9 digits, then letters
    localparam [4:0] C_B = 5'd10, C_Y = 5'd11, C_P = 5'd12, C_N = 5'd13, C_I = 5'd14,
                     C_C = 5'd15, C_BLANK = 5'd31;

    // Character for digit position pos (3 = leftmost of the cutoff) of a cutoff in Hz
    function [4:0] cutoff_char(input integer v, input integer pos);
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

    function [19:0] cutoff_chars(input integer v);
        cutoff_chars = {cutoff_char(v, 3), cutoff_char(v, 2), cutoff_char(v, 1), cutoff_char(v, 0)};
    endfunction

    localparam [19:0] CH0 = cutoff_chars(`FIR_CUTOFF_0);
    localparam [19:0] CH1 = cutoff_chars(`FIR_CUTOFF_1);
    localparam [19:0] CH2 = cutoff_chars(`FIR_CUTOFF_2);
    localparam [19:0] CH3 = cutoff_chars(`FIR_CUTOFF_3);
    // decimal point after the units of kHz (digit 1) for cutoffs >= 10 kHz
    localparam [3:0] KHZ = {`FIR_CUTOFF_3 >= 10000, `FIR_CUTOFF_2 >= 10000,
                            `FIR_CUTOFF_1 >= 10000, `FIR_CUTOFF_0 >= 10000};

    function [6:0] segments(input [4:0] c);   // active low, {g,f,e,d,c,b,a}
        case (c)
            5'd0: segments = 7'b1000000;  5'd1: segments = 7'b1111001;
            5'd2: segments = 7'b0100100;  5'd3: segments = 7'b0110000;
            5'd4: segments = 7'b0011001;  5'd5: segments = 7'b0010010;
            5'd6: segments = 7'b0000010;  5'd7: segments = 7'b1111000;
            5'd8: segments = 7'b0000000;  5'd9: segments = 7'b0010000;
            C_B:  segments = 7'b0000011;  C_Y:  segments = 7'b0010001;
            C_P:  segments = 7'b0001100;  C_N:  segments = 7'b0101011;
            C_I:  segments = 7'b1001111;  C_C:  segments = 7'b1000110;
            default: segments = 7'b1111111;
        endcase
    endfunction

    reg  [REFRESH_BITS-1:0] cnt;
    wire [DW-1:0] digit = cnt[REFRESH_BITS-1 -: DW];
    reg  [39:0]   chars;                       // digit 7 .. digit 0, 5 bits each
    reg           khz;

    always @(*) begin
        case (set_sel)
            2'd0: chars[19:0] = CH0;
            2'd1: chars[19:0] = CH1;
            2'd2: chars[19:0] = CH2;
            default: chars[19:0] = CH3;
        endcase
        khz = KHZ[set_sel];
        if (bypass) begin
            chars[19:0] = {C_B, C_Y, C_P, C_BLANK};
            khz         = 1'b0;
        end
        chars[39:20] = src_laptop ? {C_P, C_C, C_BLANK, C_BLANK} : {C_N, C_I, C_C, C_BLANK};
    end

    always @(posedge clk) begin
        if (rst) begin
            cnt <= 0;
            an  <= {NDIG{1'b1}};
            seg <= 7'b1111111;
            dp  <= 1'b1;
        end else begin
            cnt <= cnt + 1'b1;
            an  <= ~({{(NDIG-1){1'b0}}, 1'b1} << digit);
            seg <= segments(chars[digit*5 +: 5]);
            dp  <= ~((digit == 1 && khz) || (digit == 0 && err));
        end
    end
endmodule
