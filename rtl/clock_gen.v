// clock_gen.v - system clock and reset for the audio filter (Nexys A7)
//
// MMCM: 100 MHz board oscillator x 7.25 / 7.375 = 98.305 MHz (VCO 725 MHz),
// 2,048 x 48 kHz (+11 ppm), so one 48 kHz audio frame is exactly 2,048 system
// clocks, the microphone clock is clk / 32 = 3.072 MHz and the UART runs at
// clk / 32 = 3.072 Mbaud.
//
// rst is synchronous to clk_out: it is held while the MMCM is not locked or
// the reset button is pressed, and released on a clock edge two cycles later.
//
// For fast system simulation, `define SIM_FAST_CLK replaces the MMCM with a
// pass-through: the testbench then drives clk_in at 98.304 MHz directly.

module clock_gen (
    input  wire clk_in,     // 100 MHz oscillator (E3)
    input  wire btn_rst,    // reset button, active high, asynchronous
    output wire clk_out,    // 98.305 MHz system clock
    output wire locked,
    output wire rst         // synchronous reset for all logic on clk_out
);
`ifdef SIM_FAST_CLK
    assign clk_out = clk_in;
    assign locked  = 1'b1;
`else
    wire clkfb, clkfb_buf, clk0;
    MMCME2_BASE #(
        .CLKIN1_PERIOD    (10.0),
        .DIVCLK_DIVIDE    (1),
        .CLKFBOUT_MULT_F  (7.25),
        .CLKOUT0_DIVIDE_F (7.375),
        .CLKOUT0_PHASE    (0.0),
        .CLKOUT0_DUTY_CYCLE(0.5)
    ) u_mmcm (
        .CLKIN1   (clk_in),
        .CLKFBIN  (clkfb_buf),
        .CLKFBOUT (clkfb),
        .CLKFBOUTB(),
        .CLKOUT0  (clk0),
        .CLKOUT0B (), .CLKOUT1 (), .CLKOUT1B(), .CLKOUT2 (), .CLKOUT2B(),
        .CLKOUT3  (), .CLKOUT3B(), .CLKOUT4 (), .CLKOUT5 (), .CLKOUT6 (),
        .LOCKED   (locked),
        .PWRDWN   (1'b0),
        .RST      (1'b0)
    );
    BUFG u_bufg_fb  (.I(clkfb), .O(clkfb_buf));
    BUFG u_bufg_out (.I(clk0),  .O(clk_out));
`endif

    // Reset synchronizer: asynchronous assert, synchronous release
    (* ASYNC_REG = "TRUE" *) reg [1:0] rst_sync = 2'b11;
    wire rst_req = btn_rst | ~locked;
    always @(posedge clk_out or posedge rst_req) begin
        if (rst_req) rst_sync <= 2'b11;
        else         rst_sync <= {rst_sync[0], 1'b0};
    end
    assign rst = rst_sync[1];
endmodule
