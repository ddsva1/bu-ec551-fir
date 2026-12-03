// tb_top.v - whole-system testbench for rtl/top_basys3.v (driven by sim/check_top.py)
//
// The Pmod I2S2 is replaced by models of its converters (sim/models): the A/D
// model plays adc.mem, the D/A model records every frame it receives. The test
// runs a list of switch settings ("phases") from phases.mem, one per line:
//   [2:0] switches (SW2 SW1 SW0)   [31:16] frames to run with them
// At the end of each phase it records the display and the LEDs.
//
// Defines: TB_STEREO (1 or 0); SIM_FAST_CLK drives the system clock directly at
// 98.304 MHz (no MMCM); without it the real MMCM model runs from 100 MHz.
// Plusargs: +NPHASES=<n> +OUT=<log> (+ADC=, +ADC_FRAMES=, +DAC= for the models).
// Log lines: "P phase switches dac_frame" phase start, "S seg3 seg2 seg1 seg0 dp"
// display (segments as hex, digit 3 = leftmost), "L leds", "K cycle" MMCM
// locked, "D" done.
`timescale 1ns/1ps
`ifndef TB_STEREO
`define TB_STEREO 1
`endif

module tb_top;
    reg clk = 1'b0;
`ifdef SIM_FAST_CLK
    always #5.0863 clk = ~clk;     // 98.304 MHz
`else
    always #5.0 clk = ~clk;        // 100 MHz oscillator
`endif

    reg        btnC = 1'b1;
    reg  [2:0] sw = 3'b000;
    wire [15:0] led;
    wire [6:0]  seg;
    wire        dp;
    wire [3:0]  an;
    wire tx_mclk, tx_lrck, tx_sclk, tx_sdin, rx_mclk, rx_lrck, rx_sclk, rx_sdout;

    top_basys3 #(
        .STEREO(`TB_STEREO),
        .DEBOUNCE_CLOCKS(64),        // 0.65 us instead of 10 ms
        .REFRESH_BITS(6),            // 16 clocks per digit
        .METER_WINDOW(32)            // 32-sample meter window instead of 1,024
    ) dut (
        .clk(clk), .btnC(btnC), .sw(sw), .led(led), .seg(seg), .dp(dp), .an(an),
        .tx_mclk(tx_mclk), .tx_lrck(tx_lrck), .tx_sclk(tx_sclk), .tx_sdin(tx_sdin),
        .rx_mclk(rx_mclk), .rx_lrck(rx_lrck), .rx_sclk(rx_sclk), .rx_sdout(rx_sdout));

    adc_cs5343 u_adc (.mclk(rx_mclk), .lrck(rx_lrck), .sclk(rx_sclk), .sdout(rx_sdout));
    dac_cs4344 u_dac (.mclk(tx_mclk), .lrck(tx_lrck), .sclk(tx_sclk), .sdin(tx_sdin));

    reg [31:0] phases [0:63];
    integer nph, p, fd, target, d, cycle = 0;
    reg [8*256-1:0] out_name;
    reg [6:0] segs [0:3];
    reg [3:0] dps;

    always @(posedge clk) cycle <= cycle + 1;

    // Record which segments each digit shows (one full multiplexing cycle)
    task snapshot;
        begin
            for (d = 3; d >= 0; d = d - 1) begin
                @(negedge clk);
                while (an !== ~(4'b0001 << d)) @(negedge clk);
                repeat (2) @(negedge clk);
                segs[d] = seg;
                dps[d]  = dp;
            end
            $fdisplay(fd, "S %h %h %h %h %b", segs[3], segs[2], segs[1], segs[0], dps);
            $fdisplay(fd, "L %h", led);
        end
    endtask

    initial begin
        if (!$value$plusargs("NPHASES=%d", nph)) nph = 0;
        if (!$value$plusargs("OUT=%s", out_name)) out_name = "top_log.txt";
        $readmemh("phases.mem", phases);
        fd = $fopen(out_name, "w");
        repeat (20) @(negedge clk);
        btnC = 1'b0;
`ifndef SIM_FAST_CLK
        wait (dut.locked === 1'b1);
        $fdisplay(fd, "K %0d", cycle);
`endif
        for (p = 0; p < nph; p = p + 1) begin
            sw = phases[p][2:0];
            $fdisplay(fd, "P %0d %b %0d", p, sw, u_dac.frames);
            target = u_dac.frames + phases[p][31:16];
            while (u_dac.frames < target) @(negedge clk);
            snapshot;
        end
        $fdisplay(fd, "D");
        $fclose(fd);
        $finish;
    end
endmodule
