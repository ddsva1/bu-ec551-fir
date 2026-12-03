// tb_mic.v - unit testbench for rtl/pdm_mic.v (driven by sim/check_mic.py)
//
// A frame timer and the mic front end run at 98.304 MHz against the PDM mic
// model (sim/models/pdm_mic_model.v). The gain changes at frame starts from
// gain.mem (one value per frame). Each sample is logged as "S <frame> <value>";
// an X in a sample is logged as "X <frame>".
// Define TB_PHASE to override SAMPLE_PHASE. Plusargs: +NFRAMES=<n> +OUT=<log>.
`timescale 1ns/1ps
`ifndef TB_PHASE
`define TB_PHASE 16
`endif

module tb_mic;
    reg clk = 1'b0;
    always #5.0863 clk = ~clk;
    reg rst = 1'b1;

    wire [10:0] pos;
    wire        frame_start;
    frame_timer u_ft (.clk(clk), .rst(rst), .pos(pos), .frame_start(frame_start));

    reg  [1:0]         gain = 2'd0;
    wire               m_clk, m_lrsel, m_data;
    wire signed [15:0] sample;
    wire               sample_valid;
    pdm_mic #(.SAMPLE_PHASE(`TB_PHASE)) dut (
        .clk(clk), .rst(rst), .pos(pos), .gain(gain),
        .m_clk(m_clk), .m_lrsel(m_lrsel), .m_data(m_data),
        .sample(sample), .sample_valid(sample_valid));
    pdm_mic_model u_mic (.m_clk(m_clk), .m_lrsel(m_lrsel), .m_data(m_data));

    reg [1:0] gains [0:65535];
    integer   nframes, frame = 0, fd;
    reg [8*256-1:0] out_name;

    always @(posedge clk) begin
        if (frame_start) begin
            gain  <= gains[frame];
            frame <= frame + 1;
        end
        if (sample_valid) begin
            if (^sample === 1'bx) $fdisplay(fd, "X %0d", frame);
            else                  $fdisplay(fd, "S %0d %0d", frame, sample);
        end
    end

    initial begin
        if (!$value$plusargs("NFRAMES=%d", nframes)) nframes = 10;
        if (!$value$plusargs("OUT=%s", out_name)) out_name = "mic_log.txt";
        $readmemh("gain.mem", gains);
        fd = $fopen(out_name, "w");
        repeat (10) @(posedge clk);
        rst <= 1'b0;
        wait (frame == nframes + 1);
        repeat (100) @(posedge clk);
        $fdisplay(fd, "D");
        $fclose(fd);
        $finish;
    end
endmodule
