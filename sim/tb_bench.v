// tb_bench.v - one AXI4-Stream testbench for both rtl/fir_axis.v and Xilinx FIR
// Compiler (module fir_ref), used by `python vivado/run_vivado.py bench`.
//
//   (default)            fir_axis, TB_NCH channels, 16-bit rounded output
//   +define CORE_FIRCOMP FIR Compiler, TB_NCH channels, OUTW-bit full-precision output
//
// stim.mem: one 64-bit hex word per sample, channels in order (0, 1, 0, 1, ...):
//   [15:0] sample   [17:16] coefficient set (changes only at a channel-0 sample)
// The set is sent on the config channel whenever it changes; samples are sent
// as fast as the core accepts them. Output is always accepted (FIR Compiler is
// built without m_axis_data_tready).
// Plusargs: +NSAMP=<n> +STIM=<file> +OUT=<log>.
// Log lines: "A idx cycle" sample accepted, "O value cycle" result, "D cycle".
`timescale 1ns/1ps
`ifndef TB_NCH
`define TB_NCH 1
`endif
`ifndef OUTW
`define OUTW 16
`endif

module tb_bench;
    localparam integer NCH  = `TB_NCH;
    localparam integer CHW  = (NCH > 1) ? $clog2(NCH) : 1;
    localparam integer OUTW = `OUTW;
    localparam integer MAXS = 65536;

    reg clk = 1'b0, rst = 1'b1;
    always #5.0863 clk = ~clk;      // 98.304 MHz

    reg  [15:0]      s_tdata = 0;
    reg              s_tvalid = 1'b0;
    wire             s_tready;
    reg  [7:0]       c_tdata = 0;
    reg              c_tvalid = 1'b0;
    wire             c_tready;
    wire [OUTW-1:0]  m_tdata;
    wire             m_tvalid;

`ifdef CORE_FIRCOMP
    fir_ref dut (
        .aclk(clk), .aresetn(!rst),
        .s_axis_config_tvalid(c_tvalid), .s_axis_config_tready(c_tready), .s_axis_config_tdata(c_tdata),
        .s_axis_data_tvalid(s_tvalid), .s_axis_data_tready(s_tready), .s_axis_data_tdata(s_tdata),
        .m_axis_data_tvalid(m_tvalid), .m_axis_data_tdata(m_tdata));
`else
    reg [CHW-1:0] s_tuser = 0;
    fir_axis #(.NCH(NCH)) dut (
        .clk(clk), .rst(rst),
        .s_axis_data_tdata(s_tdata), .s_axis_data_tuser(s_tuser),
        .s_axis_data_tvalid(s_tvalid), .s_axis_data_tready(s_tready),
        .s_axis_config_tdata(c_tdata), .s_axis_config_tvalid(c_tvalid), .s_axis_config_tready(c_tready),
        .m_axis_data_tdata(m_tdata), .m_axis_data_tuser(), .m_axis_data_tvalid(m_tvalid),
        .m_axis_data_tready(1'b1), .overrun());
`endif

    reg [63:0] stim [0:MAXS-1];
    reg [8*512-1:0] stim_name, out_name;
    integer nsamp, fd, n, cycle = 0, accepts = 0, outs = 0, wait_c;
    reg acc_seen = 1'b0, cfg_seen = 1'b0;

    always @(posedge clk) begin
        cycle    <= cycle + 1;
        acc_seen <= s_tvalid && s_tready;
        cfg_seen <= c_tvalid && c_tready;
        if (!rst && s_tvalid && s_tready) begin
            $fdisplay(fd, "A %0d %0d", n, cycle);
            accepts = accepts + 1;
        end
        if (!rst && m_tvalid) begin
            $fdisplay(fd, "O %0d %0d", $signed(m_tdata), cycle);
            outs = outs + 1;
        end
    end

    initial begin
        if (!$value$plusargs("NSAMP=%d", nsamp)) nsamp = 0;
        if (!$value$plusargs("STIM=%s", stim_name)) stim_name = "stim.mem";
        if (!$value$plusargs("OUT=%s", out_name)) out_name = "bench_log.txt";
        $readmemh(stim_name, stim, 0, nsamp - 1);
        fd = $fopen(out_name, "w");
        repeat (24) @(negedge clk);   // past the netlist's power-up reset (GSR, 100 ns)
        rst = 1'b0;
        repeat (8) @(negedge clk);
        for (n = 0; n < nsamp; n = n + 1) begin
            if (n == 0 || stim[n][17:16] != c_tdata[1:0]) begin
                c_tdata  = {6'd0, stim[n][17:16]};
                c_tvalid = 1'b1;
                @(posedge clk); #1;
                while (!cfg_seen) begin @(posedge clk); #1; end
                c_tvalid = 1'b0;
            end
            s_tdata  = stim[n][15:0];
`ifndef CORE_FIRCOMP
            s_tuser  = n % NCH;
`endif
            s_tvalid = 1'b1;
            @(posedge clk); #1;
            while (!acc_seen) begin @(posedge clk); #1; end
            s_tvalid = 1'b0;
        end
        wait_c = 0;
        while (outs < accepts && wait_c < 50000) begin
            @(negedge clk);
            wait_c = wait_c + 1;
        end
        $fdisplay(fd, "D %0d", cycle);
        $fclose(fd);
        $display("tb_bench: %0d accepted, %0d results", accepts, outs);
        $finish;
    end
endmodule
