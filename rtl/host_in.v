// host_in.v - audio samples from the laptop over the USB-UART
//
// The laptop sends one 4-byte packet per sample:
//   0x5A (sync), sequence number (8 bits, +1 per packet), sample high byte,
//   sample low byte (signed 16-bit, big-endian).
// Samples go into a FIFO (2^DEPTH_LOG2 deep, block RAM). The top level takes
// one per 48 kHz frame (pop), so the board's clock sets the sample rate. The
// laptop keeps the FIFO topped up: it sends a head start, then one sample for
// every packet the board sends back (see host/fir_link.py).
//
// popped tells the laptop whether a frame really took a sample, so it can keep
// (samples sent - samples taken) at its target and the FIFO never overflows.
// Playback starts once START_LEVEL samples are waiting. If the FIFO then runs
// empty, the frame gets 0, underrun pulses, and playback waits for
// START_LEVEL samples again. A full FIFO drops the sample (overflow); a
// sequence number that is not the last one + 1 pulses seq_err. While enable is
// low (the mic is selected) the FIFO is kept empty and packets are ignored,
// so switching to the laptop always starts from a clean buffer.

module host_in #(
    parameter integer CLKS_PER_BIT = 32,
    parameter integer DEPTH_LOG2   = 12,       // 4,096 samples (85 ms)
    parameter integer START_LEVEL  = 1024      // 21 ms buffered before playback starts
) (
    input  wire               clk,
    input  wire               rst,
    input  wire               enable,
    input  wire               rx,              // UART_TXD_IN (laptop -> board)
    input  wire               pop,             // once per frame
    output reg  signed [15:0] sample,          // valid 3 clocks after pop until the next pop
    output reg                popped,          // this pop took a sample from the FIFO (else sample = 0)
    output reg                underrun,        // one-clock pulses
    output reg                overflow,
    output reg                seq_err,
    output wire               frame_err,
    output wire [DEPTH_LOG2:0] level
);
    localparam integer DEPTH = 1 << DEPTH_LOG2;

    wire [7:0] b;
    wire       b_valid;
    uart_rx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_rx (
        .clk(clk), .rst(rst), .rx(rx), .out_data(b), .out_valid(b_valid), .frame_err(frame_err));

    // ---- Packet parser
    reg [1:0]  state;
    reg [7:0]  hi, expect_seq;
    reg        seq_known;
    reg        wr;
    reg [15:0] wr_data;

    always @(posedge clk) begin
        wr      <= 1'b0;
        seq_err <= 1'b0;
        if (rst || !enable) begin
            state     <= 2'd0;
            seq_known <= 1'b0;
        end else if (b_valid) begin
            case (state)
                2'd0: if (b == 8'h5A) state <= 2'd1;
                2'd1: begin
                    if (seq_known && b != expect_seq) seq_err <= 1'b1;
                    expect_seq <= b + 1'b1;
                    seq_known  <= 1'b1;
                    state      <= 2'd2;
                end
                2'd2: begin hi <= b; state <= 2'd3; end
                default: begin
                    wr_data <= {hi, b};
                    wr      <= 1'b1;
                    state   <= 2'd0;
                end
            endcase
        end
    end

    // ---- FIFO (simple dual-port block RAM)
    (* ram_style = "block" *) reg [15:0] mem [0:DEPTH-1];
    reg [DEPTH_LOG2:0] wp, rp;
    reg [15:0]         rd_q;
    reg                rd_en, rd_d1, running;
    assign level = wp - rp;

    always @(posedge clk) begin
        if (wr && level != DEPTH) mem[wp[DEPTH_LOG2-1:0]] <= wr_data;
    end
    always @(posedge clk) begin
        if (rd_en) rd_q <= mem[rp[DEPTH_LOG2-1:0]];
    end

    always @(posedge clk) begin
        rd_en    <= 1'b0;
        underrun <= 1'b0;
        overflow <= 1'b0;
        rd_d1    <= rd_en;
        if (rst || !enable) begin
            wp      <= 0;
            rp      <= 0;
            running <= 1'b0;
            sample  <= 16'sd0;
            popped  <= 1'b0;
        end else begin
            if (wr) begin
                if (level != DEPTH) wp <= wp + 1'b1;
                else                overflow <= 1'b1;
            end
            if (pop) begin
                sample <= 16'sd0;                        // unless a read below replaces it
                popped <= 1'b0;
                if (level != 0 && (running || level >= START_LEVEL)) begin
                    running <= 1'b1;
                    rd_en   <= 1'b1;                     // address uses rp before the increment
                    popped  <= 1'b1;
                end else if (running) begin
                    running  <= 1'b0;                    // ran dry: wait for START_LEVEL again
                    underrun <= 1'b1;
                end
            end
            if (rd_en) rp <= rp + 1'b1;
            if (rd_d1) sample <= rd_q;
        end
    end
endmodule
