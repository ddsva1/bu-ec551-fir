// fir_axis.v - AXI4-Stream wrapper around fir_sym
//
// Port names follow Xilinx FIR Compiler (PG149): a data input stream, a config
// stream that selects the coefficient set, and a data output stream. TUSER
// carries the channel number on both data streams.
//
// Flow control: s_axis_data_tready is low while the core is busy, while a
// result is on its way out of the core, and while the output register holds a
// result the downstream block has not yet taken (unless it is being taken in
// this same cycle). So no input is ever dropped and no output is ever
// overwritten; backpressure from m_axis_data_tready simply pauses the input.
//
// Differences from FIR Compiler: reset is active-high (rst, not aresetn), and
// the output is rounded and saturated to 16 bits (FIR Compiler's default is
// full precision, without saturation).
//
// A config transfer (s_axis_config_tdata[1:0] = set) is always accepted and
// applies from the next data sample, like FIR Compiler's config channel.

`include "fir_params.vh"

module fir_axis #(
    parameter integer N         = `FIR_N,
    parameter integer NCH       = 2,
    parameter         COEF_FILE = "fir_coeffs_sym.mem",
    parameter integer CHW       = (NCH > 1) ? $clog2(NCH) : 1   // do not override
) (
    input  wire               clk,
    input  wire               rst,                    // synchronous, active high

    input  wire [15:0]        s_axis_data_tdata,      // signed Q1.15 sample
    input  wire [CHW-1:0]     s_axis_data_tuser,      // channel
    input  wire               s_axis_data_tvalid,
    output wire               s_axis_data_tready,

    input  wire [7:0]         s_axis_config_tdata,    // [1:0] coefficient set
    input  wire               s_axis_config_tvalid,
    output wire               s_axis_config_tready,

    output reg  [15:0]        m_axis_data_tdata,      // signed Q1.15 result
    output reg  [CHW-1:0]     m_axis_data_tuser,      // channel
    output reg                m_axis_data_tvalid,
    input  wire               m_axis_data_tready,

    output wire               overrun                 // stays 0 unless the core is misused
);
    wire              core_busy, core_out_valid;
    wire signed [15:0] core_out_sample;
    wire [CHW-1:0]     core_out_ch;
    reg  [1:0]         set_q;

    assign s_axis_config_tready = 1'b1;
    assign s_axis_data_tready   = !rst && !core_busy && !core_out_valid &&
                                  (!m_axis_data_tvalid || m_axis_data_tready);

    always @(posedge clk) begin
        if (rst)
            set_q <= 2'd0;
        else if (s_axis_config_tvalid)
            set_q <= s_axis_config_tdata[1:0];
    end

    fir_sym #(.N(N), .NCH(NCH), .COEF_FILE(COEF_FILE)) u_core (
        .clk        (clk),
        .rst        (rst),
        .in_valid   (s_axis_data_tvalid && s_axis_data_tready),
        .in_sample  (s_axis_data_tdata),
        .in_ch      (s_axis_data_tuser),
        .set_sel    (set_q),
        .out_valid  (core_out_valid),
        .out_sample (core_out_sample),
        .out_ch     (core_out_ch),
        .busy       (core_busy),
        .overrun    (overrun)
    );

    // Output register: holds each result until the downstream block takes it
    always @(posedge clk) begin
        if (rst) begin
            m_axis_data_tvalid <= 1'b0;
            m_axis_data_tdata  <= 16'd0;
            m_axis_data_tuser  <= {CHW{1'b0}};
        end else if (core_out_valid) begin
            m_axis_data_tvalid <= 1'b1;
            m_axis_data_tdata  <= core_out_sample;
            m_axis_data_tuser  <= core_out_ch;
        end else if (m_axis_data_tready) begin
            m_axis_data_tvalid <= 1'b0;
        end
    end
endmodule
