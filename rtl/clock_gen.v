// Nexys A7-100T oscillator -> 98.305085 MHz (48.00053 kHz audio at /2048).
module clock_gen (
    input wire clk,
    output wire clk_sys,
    output wire locked
);
    wire feedback_raw;
    wire feedback;
    wire audio_clock_raw;

    MMCME2_BASE #(
        .BANDWIDTH("OPTIMIZED"),
        .CLKIN1_PERIOD(10.0),
        .DIVCLK_DIVIDE(1),
        .CLKFBOUT_MULT_F(7.250),
        .CLKOUT0_DIVIDE_F(7.375),
        .STARTUP_WAIT("FALSE")
    ) mmcm (
        .CLKIN1(clk),
        .CLKFBIN(feedback),
        .CLKFBOUT(feedback_raw),
        .CLKOUT0(audio_clock_raw),
        .LOCKED(locked),
        .PWRDWN(1'b0),
        .RST(1'b0)
    );

    BUFG feedback_buf (.I(feedback_raw), .O(feedback));
    BUFG system_buf (.I(audio_clock_raw), .O(clk_sys));
endmodule
