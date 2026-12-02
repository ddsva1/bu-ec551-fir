// fir_serial.v - serial-MAC FIR low-pass filter
//
// One multiply-accumulate per clock, mapped to a single DSP48 slice; the delay
// line and the coefficient ROM are block RAMs.
// N taps (default from fir_params.vh), 4 coefficient sets selected by set_sel.
// It is clock-agnostic. Counting clock edges, a sample accepted at edge t has
// its result captured (out_valid high) at edge t + N + 5, and the next sample
// can be accepted at edge t + N + 5 at the earliest: 376 clocks for N = 371.
// sim/check_sim.py measures both.
//
// Data:   16-bit signed samples (Q1.15)
// Coefs:  CW-bit signed (Q1.15 by default), 4 sets x 2^LW words in COEF_FILE
// Output: rounded (half up) and saturated back to DW bits
//
// The delay line is cleared after reset (2^LW clocks, busy stays high), so the
// output after a reset depends only on samples received after it. A sample
// that arrives while busy is dropped and sets the sticky overrun flag.
//
// The filter's own group delay is (N-1)/2 samples (185 samples = 3.85 ms at
// N = 371 and 48 kHz).

`include "fir_params.vh"

module fir_serial #(
    parameter integer N         = `FIR_N,
    parameter integer DW        = 16,          // sample width
    parameter integer CW        = `FIR_CW,     // coefficient width (Q1.15)
    parameter integer AW        = 40,          // accumulator width
    parameter integer LW        = `FIR_LW,     // log2(delay-line depth = words per set)
    parameter         COEF_FILE = "fir_coeffs.mem"
) (
    input  wire                 clk,
    input  wire                 rst,           // synchronous, active high
    input  wire                 in_valid,      // one-cycle strobe per new sample
    input  wire signed [DW-1:0] in_sample,
    input  wire [1:0]           set_sel,       // coefficient set, latched per sample
    output reg                  out_valid,     // one-cycle strobe
    output reg  signed [DW-1:0] out_sample,
    output wire                 busy,          // high while filtering or clearing
    output reg                  overrun        // sticky: a sample arrived while busy
);
    localparam integer DEPTH = 1 << LW;

    // Elaboration-time checks: an unknown module name stops both simulation
    // and synthesis with the reason in the error message.
    generate
        if (N > DEPTH) begin : g_check_depth
            ERROR_fir_serial_N_exceeds_delay_line_depth u_err ();
        end
        if (AW < DW + CW - 1 + $clog2(N + 1)) begin : g_check_acc
            ERROR_fir_serial_accumulator_too_narrow u_err ();
        end
    endgenerate

    // Control
    reg [LW-1:0] wr_ptr;       // next write position
    reg [LW-1:0] cur;          // position of the newest sample
    reg [LW-1:0] tap;          // k = 0 .. N-1
    reg [1:0]    set_q;
    reg          running;
    reg          clearing;     // zeroing the delay line after reset
    reg [LW-1:0] clr_addr;
    reg v1, v2, v3, v4, first1, first2, first3, last1, last2, last3, last4;

    assign busy = clearing | running | v1 | v2 | v3 | v4;
    wire accept = in_valid && !busy;

    // ---- Memories, written in Vivado's block-RAM templates: one write port and
    // a read register in its own always block (no reset).
    (* ram_style = "block" *) reg signed [DW-1:0] dline [0:DEPTH-1];   // circular buffer
    (* rom_style = "block" *) reg signed [CW-1:0] crom  [0:4*DEPTH-1]; // 4 sets of h[k]

    integer i;
    initial begin
        for (i = 0; i < DEPTH; i = i + 1) dline[i] = 0;
        $readmemh(COEF_FILE, crom);
    end

    wire                 we    = clearing | accept;
    wire [LW-1:0]        waddr = clearing ? clr_addr : wr_ptr;
    wire signed [DW-1:0] wdata = clearing ? {DW{1'b0}} : in_sample;
    reg  signed [DW-1:0] x_r;
    reg  signed [CW-1:0] c_r;

    always @(posedge clk) begin
        if (we) dline[waddr] <= wdata;
    end
    always @(posedge clk) begin
        x_r <= dline[cur - tap];               // x[n-k], wraps mod DEPTH
    end
    always @(posedge clk) begin
        c_r <= crom[{set_q, tap}];             // h_set[k]
    end

    // ---- Stage 0/1: accept a sample, then step through the taps (memory read)
    always @(posedge clk) begin
        if (rst) begin
            wr_ptr   <= 0;
            cur      <= 0;
            tap      <= 0;
            set_q    <= 0;
            running  <= 1'b0;
            clearing <= 1'b1;
            clr_addr <= 0;
            overrun  <= 1'b0;
            v1 <= 1'b0; first1 <= 1'b0; last1 <= 1'b0;
        end else begin
            v1     <= running;
            first1 <= running && (tap == 0);
            last1  <= running && (tap == N - 1);
            if (in_valid && busy) overrun <= 1'b1;

            if (clearing) begin
                clr_addr <= clr_addr + 1'b1;
                if (&clr_addr) clearing <= 1'b0;
            end else if (running) begin
                if (tap == N - 1) running <= 1'b0;
                tap <= tap + 1'b1;
            end else if (accept) begin
                cur     <= wr_ptr;
                wr_ptr  <= wr_ptr + 1'b1;
                set_q   <= set_sel;
                tap     <= 0;
                running <= 1'b1;
            end
        end
    end

    // ---- Stage 2: DSP48 input registers (A, B)
    reg signed [DW-1:0] x_q;
    reg signed [CW-1:0] c_q;
    always @(posedge clk) begin
        if (rst) begin
            v2 <= 1'b0; first2 <= 1'b0; last2 <= 1'b0;
        end else begin
            v2 <= v1; first2 <= first1; last2 <= last1;
        end
        x_q <= x_r;
        c_q <= c_r;
    end

    // ---- Stage 3: multiply (DSP48 M register)
    reg signed [DW+CW-1:0] prod;
    always @(posedge clk) begin
        if (rst) begin
            v3 <= 1'b0; first3 <= 1'b0; last3 <= 1'b0;
        end else begin
            v3 <= v2; first3 <= first2; last3 <= last2;
        end
        prod <= x_q * c_q;
    end

    // ---- Stage 4: accumulate (DSP48 P register). The first product of each
    // sample is added to HALF instead of the old sum, which clears the
    // accumulator and adds the rounding constant in one step (DSP48 Z-mux: C or P).
    localparam signed [AW-1:0] HALF = {{(AW-CW+1){1'b0}}, 1'b1, {(CW-2){1'b0}}};  // 2^(CW-2)
    wire signed [AW-1:0] prod_ext = {{(AW-DW-CW){prod[DW+CW-1]}}, prod};
    reg  signed [AW-1:0] acc;
    always @(posedge clk) begin
        if (rst) begin
            v4 <= 1'b0; last4 <= 1'b0; acc <= 0;
        end else begin
            v4    <= v3;
            last4 <= v3 && last3;
            if (v3) acc <= (first3 ? HALF : acc) + prod_ext;
        end
    end

    // ---- Stage 5: shift back to Q1.15 (rounding already added), saturate
    localparam signed [AW-1:0] MAXV =  (1 <<< (DW-1)) - 1;
    localparam signed [AW-1:0] MINV = -(1 <<< (DW-1));
    wire signed [AW-1:0] rounded = acc >>> (CW - 1);

    always @(posedge clk) begin
        if (rst) begin
            out_valid  <= 1'b0;
            out_sample <= 0;
        end else begin
            out_valid <= last4;
            if (last4)
                out_sample <= (rounded > MAXV) ? MAXV[DW-1:0] :
                              (rounded < MINV) ? MINV[DW-1:0] :
                                                 rounded[DW-1:0];
        end
    end
endmodule
