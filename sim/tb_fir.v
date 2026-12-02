// tb_fir.v - stimulus driver and logger for the FIR cores (driven by sim/check_sim.py)
//
// Core under test, chosen at compile time:
//   (default)       fir_serial
//   +define CORE_SYM  fir_sym   (TB_NCH channels)
//   +define CORE_AXIS fir_axis  (TB_NCH channels, AXI4-Stream, optional backpressure)
//   +define NETLIST   instantiate the core without parameter overrides (post-synthesis netlist)
//
// stim.mem holds one 64-bit hex word per sample:
//   [15:0]  sample            [17:16] coefficient set   [19:18] channel
//   [20]    send while busy (the core must drop it; not used with CORE_AXIS)
//   [21]    reset the core before this sample (after the previous results are out)
//   [47:32] idle clocks after the sample
//
// Plusargs: +NSAMP=<n> +OUT=<log file> +BP=<0..99> (CORE_AXIS: % of clocks with
// tvalid/tready held low, for backpressure testing).
//
// Log lines: "A idx cycle" sample accepted, "O value ch cycle" result,
// "R cycle" reset, "V cycle" overrun flag rose, "D cycle" done.
// Protocol violations print "ERROR ..." to the log; check_sim.py fails on any.
`timescale 1ns/1ps
`ifndef TB_NCH
`define TB_NCH 1
`endif

module tb_fir;
    localparam integer NCH  = `TB_NCH;
    localparam integer CHW  = (NCH > 1) ? $clog2(NCH) : 1;
    localparam integer MAXS = 262144;

    reg clk = 1'b0, rst = 1'b1;
    always #5 clk = ~clk;

    reg [63:0] stim [0:MAXS-1];
    integer nsamp, bp, fd, n, cycle = 0, idx = -1, outs = 0, accepts = 0, drain, gap;
    reg [8*256-1:0] out_name;

    wire               busy, overrun;
    wire               out_ev;            // a result is transferred this cycle
    wire signed [15:0] out_val;
    wire [CHW-1:0]     out_chn;
    wire               acc_ev;            // a sample is accepted this cycle

`ifdef CORE_AXIS
    reg  [15:0]    s_tdata = 0;
    reg  [CHW-1:0] s_tuser = 0;
    reg            s_tvalid = 1'b0;
    wire           s_tready;
    reg  [7:0]     c_tdata = 0;
    reg            c_tvalid = 1'b0;
    wire           c_tready;
    wire [15:0]    m_tdata;
    wire [CHW-1:0] m_tuser;
    wire           m_tvalid;
    reg            m_tready = 1'b1;

    fir_axis `ifndef NETLIST #(.NCH(NCH)) `endif dut (
        .clk(clk), .rst(rst),
        .s_axis_data_tdata(s_tdata), .s_axis_data_tuser(s_tuser),
        .s_axis_data_tvalid(s_tvalid), .s_axis_data_tready(s_tready),
        .s_axis_config_tdata(c_tdata), .s_axis_config_tvalid(c_tvalid),
        .s_axis_config_tready(c_tready),
        .m_axis_data_tdata(m_tdata), .m_axis_data_tuser(m_tuser),
        .m_axis_data_tvalid(m_tvalid), .m_axis_data_tready(m_tready),
        .overrun(overrun));

    assign busy    = !s_tready;
    assign acc_ev  = s_tvalid && s_tready;
    assign out_ev  = m_tvalid && m_tready;
    assign out_val = m_tdata;
    assign out_chn = m_tuser;

    // AXI4-Stream rule: while tvalid && !tready, tvalid stays high and data is stable
    reg        m_stall = 1'b0;
    reg [15:0] m_tdata_q;
    reg [CHW-1:0] m_tuser_q;
    always @(posedge clk) begin
        if (!rst && m_stall && (!m_tvalid || m_tdata !== m_tdata_q || m_tuser !== m_tuser_q))
            $fdisplay(fd, "ERROR cycle %0d: m_axis_data changed or dropped tvalid while stalled", cycle);
        m_stall   <= !rst && m_tvalid && !m_tready;
        m_tdata_q <= m_tdata;
        m_tuser_q <= m_tuser;
    end
`else
    reg                in_valid = 1'b0;
    reg signed [15:0]  in_sample = 0;
    reg [1:0]          set_sel = 0;
    reg [CHW-1:0]      in_ch = 0;
    wire               out_valid;
    wire signed [15:0] out_sample;
    wire [CHW-1:0]     out_ch;

  `ifdef CORE_SYM
    fir_sym `ifndef NETLIST #(.NCH(NCH)) `endif dut (
        .clk(clk), .rst(rst), .in_valid(in_valid), .in_sample(in_sample), .in_ch(in_ch),
        .set_sel(set_sel), .out_valid(out_valid), .out_sample(out_sample), .out_ch(out_ch),
        .busy(busy), .overrun(overrun));
  `else
    fir_serial dut (
        .clk(clk), .rst(rst), .in_valid(in_valid), .in_sample(in_sample), .set_sel(set_sel),
        .out_valid(out_valid), .out_sample(out_sample), .busy(busy), .overrun(overrun));
    assign out_ch = 0;
  `endif

    assign acc_ev  = in_valid && !busy;
    assign out_ev  = out_valid;
    assign out_val = out_sample;
    assign out_chn = out_ch;

    // out_valid must be a one-cycle strobe
    reg out_valid_q = 1'b0;
    always @(posedge clk) begin
        if (!rst && out_valid && out_valid_q)
            $fdisplay(fd, "ERROR cycle %0d: out_valid high for more than one cycle", cycle);
        out_valid_q <= out_valid;
    end
`endif

    // Logging (sampled at the clock edge, so it sees what the DUT sees)
    reg overrun_q = 1'b0;
    reg acc_seen  = 1'b0;   // a sample was accepted at the last clock edge
    always @(posedge clk) begin
        cycle <= cycle + 1;
        acc_seen <= !rst && acc_ev;
        if (!rst && acc_ev) begin
            $fdisplay(fd, "A %0d %0d", idx, cycle);
            accepts = accepts + 1;
        end
        if (!rst && out_ev) begin
            if (^out_val === 1'bx)
                $fdisplay(fd, "ERROR cycle %0d: output has X bits", cycle);
            $fdisplay(fd, "O %0d %0d %0d", out_val, out_chn, cycle);
            outs = outs + 1;
        end
        if (!rst && overrun && !overrun_q) $fdisplay(fd, "V %0d", cycle);
        overrun_q <= rst ? 1'b0 : overrun;
    end

    // Wait until every accepted sample has produced its result
    task wait_drained;
        begin
            drain = 0;
            while (outs < accepts && drain < 100000) begin
                @(negedge clk);
                drain = drain + 1;
            end
            if (outs < accepts)
                $fdisplay(fd, "ERROR cycle %0d: %0d results missing", cycle, accepts - outs);
        end
    endtask

    task do_reset;
        begin
            @(negedge clk) rst = 1'b1;
            repeat (3) @(negedge clk);
            $fdisplay(fd, "R %0d", cycle);
            rst = 1'b0;
        end
    endtask

    initial begin
        if (!$value$plusargs("NSAMP=%d", nsamp)) nsamp = 0;
        if (!$value$plusargs("OUT=%s", out_name)) out_name = "out.txt";
        if (!$value$plusargs("BP=%d", bp)) bp = 0;
        $readmemh("stim.mem", stim);
        fd = $fopen(out_name, "w");
        repeat (4) @(negedge clk);
`ifdef NETLIST
        repeat (30) @(negedge clk);   // let the netlist's power-up reset (glbl GSR, 100 ns) finish
`endif
        rst = 1'b0;

        for (n = 0; n < nsamp; n = n + 1) begin
            if (stim[n][21]) begin
                wait_drained;
                do_reset;
            end
`ifdef CORE_AXIS
            // Coefficient set: a config transfer whenever it changes
            if (c_tdata[1:0] != stim[n][17:16] || n == 0 || stim[n][21]) begin
                @(negedge clk);
                c_tdata  = {6'd0, stim[n][17:16]};
                c_tvalid = 1'b1;
                @(negedge clk);
                c_tvalid = 1'b0;
            end
            while (bp > 0 && ({$random} % 100) < bp) @(negedge clk);
            idx      = n;
            s_tdata  = stim[n][15:0];
            s_tuser  = stim[n][19:18];
            s_tvalid = 1'b1;
            @(posedge clk); #1;
            while (!acc_seen) begin @(posedge clk); #1; end
            s_tvalid = 1'b0;
            s_tdata  = 16'hxxxx;     // must not be used outside a transfer
`else
            if (stim[n][20]) begin
                // send while the core is busy: it must be dropped
                while (!busy) @(negedge clk);
            end else begin
                while (busy) @(negedge clk);
            end
            idx       = n;
            in_sample = stim[n][15:0];
            set_sel   = stim[n][17:16];
            in_ch     = stim[n][19:18];
            in_valid  = 1'b1;
            @(negedge clk);
            in_valid  = 1'b0;
            set_sel   = ~stim[n][17:16];  // scramble: the core must use the latched value
            in_sample = ~stim[n][15:0];
`endif
            gap = stim[n][47:32];
            repeat (gap) @(negedge clk);
        end
        wait_drained;
        repeat (20) @(negedge clk);
        $fdisplay(fd, "D %0d", cycle);
        $fclose(fd);
        $display("tb_fir: %0d samples, %0d accepted, %0d results", nsamp, accepts, outs);
        $finish;
    end

`ifdef CORE_AXIS
    // Random backpressure on the output side
    always @(negedge clk) m_tready = (bp == 0) || (({$random} % 100) >= bp);
`endif
endmodule
