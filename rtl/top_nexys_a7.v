// top_nexys_a7.v - real-time audio low-pass filter on a Digilent Nexys A7-100T
//
// Inputs (SW3 selects):  0 = on-board PDM microphone, 1 = audio from the laptop
//                        over the USB-UART (the same cable that programs the board)
// Outputs (always both): the board's mono headphone jack, and a stream of every
//                        input and output sample to the laptop over the USB-UART
//
// One 48 kHz frame = 2,048 clocks at 98.304 MHz (frame_timer pos 0..2047):
//   pos 0      latch the switches for this sample; take one laptop sample from
//              the FIFO (laptop mode)
//   pos 4      x = mic sample (finished at the end of the previous frame) or
//              the laptop sample
//   pos 5      x goes into fir_axis (one channel; 193 clocks). The first frame
//              after reset is skipped while the filter clears its memory.
//   result     y = filter result, or x in bypass: to the headphone modulator,
//              the level meter, and a 6-byte packet (status, x, y) to the laptop
// The packet carries the set and bypass setting this sample actually used, so
// the laptop's bit-exact check never depends on when a switch moved.
//
// Controls (all debounced, 10 ms):
//   SW0      bypass: y = x (same timing as the filter path)
//   SW2:SW1  coefficient set: 0..3 = FIR_CUTOFF_0..3 (1, 2, 4, 8 kHz by default)
//   SW3      source: 0 = microphone, 1 = laptop
//   SW5:SW4  microphone gain: 0, +12, +24, +36 dB
//   CPU_RESETN  reset
// Display: LED0-15 = output level (3 dB per LED); 7-segment = source (left),
// cutoff or "bYP" (right); rightmost decimal point = an error in the last
// ERR_HOLD_FRAMES frames (laptop FIFO ran dry or overflowed, a laptop packet
// was lost or garbled, or the filter dropped a sample).

`include "fir_params.vh"

module top_nexys_a7 #(
    parameter integer DEBOUNCE_CLOCKS  = 983040,  // 10 ms
    parameter integer REFRESH_BITS     = 18,
    parameter integer METER_WINDOW     = 1024,
    parameter integer MIC_SAMPLE_PHASE = 16,
    parameter integer HOST_FIFO_LOG2   = 14,      // 16,384-sample laptop FIFO (341 ms: rides out USB stalls)
    parameter integer HOST_START_LEVEL = 1024,    // samples buffered before playback starts
    parameter integer ERR_HOLD_FRAMES  = 24000,   // error decimal point stays lit 0.5 s
    parameter integer CLKS_PER_BIT     = 32       // UART: 3.072 Mbaud
) (
    input  wire        CLK100MHZ,
    input  wire        CPU_RESETN,
    input  wire [5:0]  SW,
    output wire [15:0] LED,
    output wire [6:0]  SEG,       // a..g, active low
    output wire        DP,
    output wire [7:0]  AN,
    output wire        M_CLK,
    input  wire        M_DATA,
    output wire        M_LRSEL,
    output wire        AUD_PWM,   // open-drain
    output wire        AUD_SD,
    input  wire        UART_TXD_IN,   // laptop -> board
    output wire        UART_RXD_OUT   // board -> laptop
);
    // ---- Clock, reset, frame timing, switches
    wire clk, locked, rst;
    clock_gen u_clk (.clk_in(CLK100MHZ), .btn_rst(~CPU_RESETN), .clk_out(clk), .locked(locked), .rst(rst));

    wire [10:0] pos;
    wire        frame_start;
    frame_timer u_frame (.clk(clk), .rst(rst), .pos(pos), .frame_start(frame_start));

    wire [5:0] sw;
    genvar g;
    generate
        for (g = 0; g < 6; g = g + 1) begin : g_db
            debounce #(.STABLE_CLOCKS(DEBOUNCE_CLOCKS)) u_db (.clk(clk), .rst(rst), .in(SW[g]), .out(sw[g]));
        end
    endgenerate
    wire       sw_bypass = sw[0];
    wire [1:0] sw_set    = sw[2:1];
    wire       sw_laptop = sw[3];
    wire [1:0] sw_gain   = sw[5:4];

    // ---- Sources
    wire signed [15:0] mic_sample;
    pdm_mic #(.SAMPLE_PHASE(MIC_SAMPLE_PHASE)) u_mic (
        .clk(clk), .rst(rst), .pos(pos), .gain(sw_gain),
        .m_clk(M_CLK), .m_lrsel(M_LRSEL), .m_data(M_DATA),
        .sample(mic_sample), .sample_valid());

    wire signed [15:0] host_sample;
    wire host_popped, host_underrun, host_overflow, host_seq_err, host_frame_err;
    host_in #(.CLKS_PER_BIT(CLKS_PER_BIT), .DEPTH_LOG2(HOST_FIFO_LOG2), .START_LEVEL(HOST_START_LEVEL)) u_host_in (
        .clk(clk), .rst(rst), .enable(sw_laptop), .rx(UART_TXD_IN), .pop(frame_start && sw_laptop),
        .sample(host_sample), .popped(host_popped), .underrun(host_underrun), .overflow(host_overflow),
        .seq_err(host_seq_err), .frame_err(host_frame_err), .level());

    // ---- This frame's sample and settings
    reg               bypass_q, laptop_q, popped_q;
    reg        [1:0]  set_q;
    reg signed [15:0] x, y;
    reg               s_tvalid;
    wire              s_tready, m_tvalid, fir_overrun;
    wire       [15:0] m_tdata;

    always @(posedge clk) begin
        if (rst) begin
            bypass_q <= 1'b0; laptop_q <= 1'b0; popped_q <= 1'b0; set_q <= 2'd0;
            x <= 0; s_tvalid <= 1'b0;
        end else begin
            if (frame_start) begin
                bypass_q <= sw_bypass;
                laptop_q <= sw_laptop;
                set_q    <= sw_set;
            end
            if (pos == 11'd4) begin
                x        <= laptop_q ? host_sample : mic_sample;
                popped_q <= laptop_q && host_popped;
            end
            // The filter is always ready here except in the first frame after
            // reset, while it clears its memory (about 512 clocks). That frame is
            // skipped (no output, no packet): a result that late would still be
            // going out to the laptop when the next one is due. The laptop FIFO
            // cannot have played a sample yet, so nothing is lost.
            if (pos == 11'd5) s_tvalid <= s_tready;
            else if (s_tready) s_tvalid <= 1'b0;
        end
    end

    fir_axis #(.NCH(1)) u_fir (
        .clk(clk), .rst(rst),
        .s_axis_data_tdata(x), .s_axis_data_tuser(1'b0),
        .s_axis_data_tvalid(s_tvalid), .s_axis_data_tready(s_tready),
        .s_axis_config_tdata({6'd0, set_q}), .s_axis_config_tvalid(1'b1), .s_axis_config_tready(),
        .m_axis_data_tdata(m_tdata), .m_axis_data_tuser(),
        .m_axis_data_tvalid(m_tvalid), .m_axis_data_tready(1'b1),
        .overrun(fir_overrun));

    // ---- Output sample, errors, stream to the laptop
    reg       y_valid;
    reg [5:0] seq;                         // packet sequence number, mod 64
    reg       err_pending;                 // any error since the last packet
    wire      out_missed;
    wire      err_now = fir_overrun || out_missed ||
                        (sw_laptop && (host_underrun || host_overflow || host_seq_err || host_frame_err));

    always @(posedge clk) begin
        y_valid <= 1'b0;
        if (rst) begin
            y   <= 0;
            seq <= 6'd0;
            err_pending <= 1'b0;
        end else begin
            if (m_tvalid) begin
                y       <= bypass_q ? x : $signed(m_tdata);
                y_valid <= 1'b1;
            end
            if (y_valid) begin
                seq         <= seq + 1'b1;
                err_pending <= 1'b0;             // reported in this packet (with err_now)
            end else if (err_now) begin
                err_pending <= 1'b1;
            end
        end
    end

    host_out #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_host_out (
        .clk(clk), .rst(rst), .start(y_valid),
        .seq_hi(seq[5:2]), .status({set_q, bypass_q, laptop_q, err_pending || err_now, popped_q, seq[1:0]}),
        .x(x), .y(y), .tx(UART_RXD_OUT), .busy(), .missed(out_missed));

    // ---- Headphone jack
    audio_pwm u_pwm (
        .clk(clk), .rst(rst), .pos(pos[4:0]), .in_sample(y), .in_valid(y_valid),
        .aud_pwm(AUD_PWM), .aud_sd(AUD_SD), .pdm_bit());

    // ---- Display
    level_meter #(.WINDOW(METER_WINDOW)) u_meter (
        .clk(clk), .rst(rst), .in_valid(y_valid), .in_sample(y), .led(LED));

    localparam integer EW = $clog2(ERR_HOLD_FRAMES + 1);
    reg [EW-1:0] err_hold;
    always @(posedge clk) begin
        if (rst)                         err_hold <= 0;
        else if (err_now)                err_hold <= ERR_HOLD_FRAMES;
        else if (frame_start && err_hold != 0) err_hold <= err_hold - 1'b1;
    end

    seg7_display #(.REFRESH_BITS(REFRESH_BITS), .NDIG(8)) u_seg (
        .clk(clk), .rst(rst), .bypass(bypass_q), .set_sel(set_q), .src_laptop(laptop_q),
        .err(err_hold != 0), .seg(SEG), .dp(DP), .an(AN));
endmodule
