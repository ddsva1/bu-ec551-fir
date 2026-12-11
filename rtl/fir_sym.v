// fir_sym.v - serial-MAC FIR filter using coefficient symmetry and the DSP48 pre-adder
//
// A linear-phase (Type I, odd N) filter has h[k] = h[N-1-k], so
//     y[n] = sum_{k=0}^{M-1} h[k] * (x[n-k] + x[n-(N-1-k)])  +  h[M] * x[n-M],   M = (N-1)/2
// Each clock reads both samples of a pair from a true dual-port delay line, adds
// them (DSP48 pre-adder, A + D) and multiplies by one coefficient. One output
// takes M + 1 multiply-accumulates instead of N, and the coefficient ROM holds
// only h[0..M]. Output is bit-identical to fir_serial.v.
//
// NCH channels share the multiplier and the coefficient ROM (time-division
// multiplexing). Each channel has its own region of the delay line and its own
// write pointer; in_ch tags each input sample and out_ch tags its result.
//
// Timing (clock-agnostic, counting clock edges): a sample accepted at edge t has
// its result captured (out_valid high) at edge t + M + 7, and the next sample
// can be accepted at edge t + M + 7 at the earliest (sim/check_sim.py measures
// both). For N = 371 that is 192 clocks, so two channels need 384 of the 2,048
// clocks in one 48 kHz frame at 98.304 MHz.
//
// After reset the whole delay line is cleared (busy stays high meanwhile). A
// sample that arrives while busy is dropped and sets the sticky overrun flag.

`include "fir_params.vh"

module fir_sym #(
    parameter integer N         = `FIR_N,       // taps, must be odd
    parameter integer DW        = 16,           // sample width
    parameter integer CW        = `FIR_CW,      // coefficient width (Q1.15)
    parameter integer AW        = 40,           // accumulator width
    parameter integer LW        = `FIR_LW,      // log2(delay-line depth per channel)
    parameter integer SLW       = `FIR_SYM_LW,  // log2(ROM words per coefficient set)
    parameter integer NCH       = 1,            // channels
    parameter         COEF_FILE = "fir_coeffs_sym.mem",
    parameter integer CHW       = (NCH > 1) ? $clog2(NCH) : 1   // do not override
) (
    input  wire                  clk,
    input  wire                  rst,           // synchronous, active high
    input  wire                  in_valid,      // one-cycle strobe per new sample
    input  wire signed [DW-1:0]  in_sample,
    input  wire [CHW-1:0]        in_ch,         // channel of in_sample (0 .. NCH-1)
    input  wire [1:0]            set_sel,       // coefficient set, latched per sample
    output reg                   out_valid,     // one-cycle strobe
    output reg  signed [DW-1:0]  out_sample,
    output reg  [CHW-1:0]        out_ch,
    output wire                  busy,          // high while filtering or clearing
    output reg                   overrun        // sticky: a sample arrived while busy
);
    localparam integer DEPTH = 1 << LW;
    localparam integer M     = (N - 1) / 2;
    localparam integer CHB   = (NCH > 1) ? $clog2(NCH) : 0;
    localparam integer ADDRW = LW + CHB;
    localparam integer MW    = DW + 1 + CW;     // pre-added sample x coefficient

    // Elaboration-time checks (an unknown module name stops simulation and synthesis)
    generate
        if (N % 2 == 0) begin : g_check_odd
            ERROR_fir_sym_N_must_be_odd u_err ();
        end
        if (N > DEPTH) begin : g_check_depth
            ERROR_fir_sym_N_exceeds_delay_line_depth u_err ();
        end
        if (M + 1 > (1 << SLW)) begin : g_check_rom
            ERROR_fir_sym_coefficient_set_exceeds_rom_slot u_err ();
        end
        if (AW < DW + CW - 1 + $clog2(N + 1)) begin : g_check_acc
            ERROR_fir_sym_accumulator_too_narrow u_err ();
        end
    endgenerate

    // Control
    reg [LW-1:0]    wr_ptr [0:NCH-1];   // next write position, per channel
    reg [LW-1:0]    cur;                // position of the newest sample
    reg [LW-1:0]    k;                  // pair index 0 .. M
    reg [CHW-1:0]   ch_q;
    reg [1:0]       set_q;
    reg             running;
    reg             clearing;
    reg [ADDRW-1:0] clr_addr;
    reg v1, v2, v3, v4, v5;
    reg first1, first2, first3, first4, last1, last2, last3, last4, last5;

    assign busy = clearing | running | v1 | v2 | v3 | v4 | v5;
    wire accept = in_valid && !busy;

    // ---- Memories, written in Vivado's block-RAM templates.
    // Delay line: true dual-port (port A writes or reads x[n-k], port B reads
    // x[n-(N-1-k)]); all channels share it, each in its own 2^LW-word region.
    (* ram_style = "block" *) reg signed [DW-1:0] dline [0:(1 << ADDRW) - 1];
    (* rom_style = "block" *) reg signed [CW-1:0] crom  [0:4 * (1 << SLW) - 1];

    integer i;
    initial begin
        for (i = 0; i < (1 << ADDRW); i = i + 1) dline[i] = 0;
        $readmemh(COEF_FILE, crom);
    end

    wire [CHW-1:0]       in_ch_s  = (NCH > 1) ? in_ch : {CHW{1'b0}};
    wire [ADDRW-1:0]     base_in  = in_ch_s << LW;
    wire [ADDRW-1:0]     base_cur = ch_q << LW;
    wire [LW-1:0]        off_a    = cur - k;                  // x[n-k]
    wire [LW-1:0]        off_b    = cur + k - (N - 1);        // x[n-(N-1-k)]
    wire                 we_a     = clearing | accept;
    wire [ADDRW-1:0]     addr_a   = clearing ? clr_addr :
                                    running  ? (base_cur | off_a) :
                                               (base_in | wr_ptr[in_ch_s]);
    wire [ADDRW-1:0]     addr_b   = base_cur | off_b;
    wire signed [DW-1:0] wdata    = clearing ? {DW{1'b0}} : in_sample;

    reg signed [DW-1:0] xa_r, xb_r;
    reg signed [CW-1:0] c_r;
    always @(posedge clk) begin                 // port A (read-first)
        if (we_a) dline[addr_a] <= wdata;
        xa_r <= dline[addr_a];
    end
    always @(posedge clk) begin                 // port B
        xb_r <= dline[addr_b];
    end
    always @(posedge clk) begin                 // coefficient ROM
        c_r <= crom[{set_q, k[SLW-1:0]}];
    end

    // ---- Stage 0/1: accept a sample, then step through the M + 1 pairs (memory read)
    integer c;
    always @(posedge clk) begin
        if (rst) begin
            for (c = 0; c < NCH; c = c + 1) wr_ptr[c] <= 0;
            cur      <= 0;
            k        <= 0;
            ch_q     <= 0;
            set_q    <= 0;
            running  <= 1'b0;
            clearing <= 1'b1;
            clr_addr <= 0;
            overrun  <= 1'b0;
            v1 <= 1'b0; first1 <= 1'b0; last1 <= 1'b0;
        end else begin
            v1     <= running;
            first1 <= running && (k == 0);
            last1  <= running && (k == M);        // the last pair is the centre tap
            if (in_valid && busy) overrun <= 1'b1;

            if (clearing) begin
                clr_addr <= clr_addr + 1'b1;
                if (&clr_addr) clearing <= 1'b0;
            end else if (running) begin
                if (k == M) running <= 1'b0;
                k <= k + 1'b1;
            end else if (accept) begin
                cur             <= wr_ptr[in_ch_s];
                wr_ptr[in_ch_s] <= wr_ptr[in_ch_s] + 1'b1;
                ch_q            <= in_ch_s;
                set_q           <= set_sel;
                k               <= 0;
                running         <= 1'b1;
            end
        end
    end

    // ---- Stage 2: DSP48 input registers A, D, B1. The centre tap has no
    // partner, so D is cleared for it (DSP48 RSTD).
    reg signed [DW-1:0] xa, xb;
    reg signed [CW-1:0] c2;
    always @(posedge clk) begin
        if (rst) begin
            v2 <= 1'b0; first2 <= 1'b0; last2 <= 1'b0;
        end else begin
            v2 <= v1; first2 <= first1; last2 <= last1;
        end
        xa <= xa_r;
        xb <= last1 ? {DW{1'b0}} : xb_r;
        c2 <= c_r;
    end

    // ---- Stage 3: pre-add (DSP48 AD register), coefficient B2 register
    reg signed [DW:0]   ad;
    reg signed [CW-1:0] c3;
    always @(posedge clk) begin
        if (rst) begin
            v3 <= 1'b0; first3 <= 1'b0; last3 <= 1'b0;
        end else begin
            v3 <= v2; first3 <= first2; last3 <= last2;
        end
        ad <= xa + xb;
        c3 <= c2;
    end

    // ---- Stage 4: multiply (DSP48 M register)
    reg signed [MW-1:0] m;
    always @(posedge clk) begin
        if (rst) begin
            v4 <= 1'b0; first4 <= 1'b0; last4 <= 1'b0;
        end else begin
            v4 <= v3; first4 <= first3; last4 <= last3;
        end
        m <= ad * c3;
    end

    // ---- Stage 5: accumulate (DSP48 P register); the first pair starts from the
    // rounding constant HALF instead of the old sum
    localparam signed [AW-1:0] HALF = {{(AW-CW+1){1'b0}}, 1'b1, {(CW-2){1'b0}}};  // 2^(CW-2)
    wire signed [AW-1:0] m_ext = {{(AW-MW){m[MW-1]}}, m};
    reg  signed [AW-1:0] p;
    always @(posedge clk) begin
        if (rst) begin
            v5 <= 1'b0; last5 <= 1'b0; p <= 0;
        end else begin
            v5    <= v4;
            last5 <= v4 && last4;
            if (v4) p <= (first4 ? HALF : p) + m_ext;
        end
    end

    // ---- Stage 6: shift back to Q1.15 and saturate
    localparam signed [AW-1:0] MAXV =  (1 <<< (DW-1)) - 1;
    localparam signed [AW-1:0] MINV = -(1 <<< (DW-1));
    wire signed [AW-1:0] rounded = p >>> (CW - 1);
    always @(posedge clk) begin
        if (rst) begin
            out_valid  <= 1'b0;
            out_sample <= 0;
            out_ch     <= 0;
        end else begin
            out_valid <= last5;
            if (last5) begin
                out_sample <= (rounded > MAXV) ? MAXV[DW-1:0] :
                              (rounded < MINV) ? MINV[DW-1:0] :
                                                 rounded[DW-1:0];
                out_ch     <= ch_q;
            end
        end
    end
endmodule
