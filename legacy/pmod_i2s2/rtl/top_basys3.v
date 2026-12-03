// top_basys3.v - real-time audio low-pass filter on a Digilent Basys 3 + Pmod I2S2 (header JA)
//
// Audio path, one 48 kHz frame = 2,048 clocks at 98.304 MHz:
//   Pmod A/D --I2S--> i2s_codec --> filter --> output mux --> i2s_codec --I2S--> Pmod D/A
//
// STEREO = 1 (default): left and right are filtered separately by fir_axis
//   (the symmetric core, two channels, AXI4-Stream), 384 clocks per frame.
// STEREO = 0 (fallback): (L + R) / 2 is filtered by fir_serial and the same
//   result is sent to both D/A channels, 376 clocks per frame.
// Either way the filter takes the top 16 bits of the 24-bit samples, and
// results go out as the top 16 bits of the 24-bit D/A words.
//
// Controls (all debounced, 10 ms):
//   SW0      bypass: send the unfiltered input instead (time-aligned with the
//            filter path, without the filter's 3.85 ms group delay)
//   SW2:SW1  coefficient set: 0..3 = FIR_CUTOFF_0..3 (1, 2, 4, 8 kHz by default)
//   BTNC     reset
// Display: LED0-15 = output level (3 dB per LED); 7-segment = cutoff or "bYP";
// rightmost decimal point = the filter dropped a sample (should never light).
//
// Latency: a sample received in frame f is sent in frame f + 2 (both paths).

`include "fir_params.vh"

module top_basys3 #(
    parameter integer STEREO          = 1,
    parameter integer DEBOUNCE_CLOCKS = 983040,   // 10 ms
    parameter integer REFRESH_BITS    = 18,
    parameter integer METER_WINDOW    = 1024
) (
    input  wire        clk,        // 100 MHz oscillator
    input  wire        btnC,
    input  wire [2:0]  sw,
    output wire [15:0] led,
    output wire [6:0]  seg,
    output wire        dp,
    output wire [3:0]  an,
    output wire        tx_mclk,    // JA1  D/A master clock
    output wire        tx_lrck,    // JA2  D/A word select
    output wire        tx_sclk,    // JA3  D/A bit clock
    output wire        tx_sdin,    // JA4  D/A data
    output wire        rx_mclk,    // JA7  A/D master clock
    output wire        rx_lrck,    // JA8  A/D word select
    output wire        rx_sclk,    // JA9  A/D bit clock
    input  wire        rx_sdout    // JA10 A/D data
);
    // ---- Clock, reset, controls
    wire sysclk, locked, rst;
    clock_gen u_clk (.clk_in(clk), .btn_rst(btnC), .clk_out(sysclk), .locked(locked), .rst(rst));

    wire       bypass;
    wire [1:0] set_sel;
    debounce #(.STABLE_CLOCKS(DEBOUNCE_CLOCKS)) u_db0 (.clk(sysclk), .rst(rst), .in(sw[0]), .out(bypass));
    debounce #(.STABLE_CLOCKS(DEBOUNCE_CLOCKS)) u_db1 (.clk(sysclk), .rst(rst), .in(sw[1]), .out(set_sel[0]));
    debounce #(.STABLE_CLOCKS(DEBOUNCE_CLOCKS)) u_db2 (.clk(sysclk), .rst(rst), .in(sw[2]), .out(set_sel[1]));

    // ---- Codec interface
    wire signed [23:0] rx_l, rx_r;
    wire               rx_valid;
    reg  signed [23:0] tx_l, tx_r;
    i2s_codec u_i2s (
        .clk(sysclk), .rst(rst),
        .tx_mclk(tx_mclk), .tx_lrck(tx_lrck), .tx_sclk(tx_sclk), .tx_sdin(tx_sdin),
        .rx_mclk(rx_mclk), .rx_lrck(rx_lrck), .rx_sclk(rx_sclk), .rx_sdout(rx_sdout),
        .rx_l(rx_l), .rx_r(rx_r), .rx_valid(rx_valid), .tx_l(tx_l), .tx_r(tx_r));

    // ---- Filter path
    reg                meter_valid;      // one strobe per output sample, for the meter
    reg  signed [15:0] meter_sample;
    wire               overrun;

    generate
        if (STEREO) begin : g_stereo
            // Two AXI4-Stream transfers per frame: left (tuser 0), then right (tuser 1)
            reg               pend_l, pend_r;
            reg signed [15:0] raw_l, raw_r;
            wire              s_tready, m_tvalid, m_tuser;
            wire       [15:0] m_tdata;
            wire              s_tvalid = pend_l | pend_r;

            always @(posedge sysclk) begin
                if (rst) begin
                    pend_l <= 1'b0; pend_r <= 1'b0; raw_l <= 0; raw_r <= 0;
                end else if (rx_valid) begin
                    pend_l <= 1'b1; pend_r <= 1'b1;
                    raw_l  <= rx_l[23:8];
                    raw_r  <= rx_r[23:8];
                end else if (s_tvalid && s_tready) begin
                    if (pend_l) pend_l <= 1'b0;
                    else        pend_r <= 1'b0;
                end
            end

            fir_axis #(.NCH(2)) u_fir (
                .clk(sysclk), .rst(rst),
                .s_axis_data_tdata(pend_l ? raw_l : raw_r), .s_axis_data_tuser(pend_l ? 1'b0 : 1'b1),
                .s_axis_data_tvalid(s_tvalid), .s_axis_data_tready(s_tready),
                .s_axis_config_tdata({6'd0, set_sel}), .s_axis_config_tvalid(1'b1),
                .s_axis_config_tready(),
                .m_axis_data_tdata(m_tdata), .m_axis_data_tuser(m_tuser),
                .m_axis_data_tvalid(m_tvalid), .m_axis_data_tready(1'b1),
                .overrun(overrun));

            // A result (or, in bypass, the raw sample of the same frame) goes to the D/A.
            // The left result is held until the right one arrives and both D/A words
            // change together: the left result alone would be ready just before the
            // next frame starts and would go out one frame ahead of the right.
            // The meter gets one sample per frame: the louder of the two channels.
            wire signed [15:0] y = bypass ? (m_tuser ? raw_r : raw_l) : m_tdata;
            reg  signed [15:0] y_l;
            wire        [15:0] mag_y  = y[15]   ? -y   : y;     // -32768 reads as 32768: fine here
            wire        [15:0] mag_yl = y_l[15] ? -y_l : y_l;
            always @(posedge sysclk) begin
                if (rst) begin
                    tx_l <= 0; tx_r <= 0; y_l <= 0; meter_valid <= 1'b0; meter_sample <= 0;
                end else begin
                    meter_valid <= m_tvalid && m_tuser;
                    if (m_tvalid) begin
                        if (m_tuser) begin
                            tx_l <= {y_l, 8'h00};
                            tx_r <= {y, 8'h00};
                            meter_sample <= (mag_y > mag_yl) ? y : y_l;
                        end else begin
                            y_l <= y;
                        end
                    end
                end
            end
        end else begin : g_mono
            // (L + R) / 2, top 16 bits
            wire signed [24:0] sum  = rx_l + rx_r;
            wire signed [15:0] mono = sum[24:9];
            reg  signed [15:0] raw;
            wire               f_valid;
            wire signed [15:0] f_sample;

            always @(posedge sysclk) begin
                if (rst)           raw <= 0;
                else if (rx_valid) raw <= mono;
            end

            fir_serial u_fir (
                .clk(sysclk), .rst(rst), .in_valid(rx_valid), .in_sample(mono), .set_sel(set_sel),
                .out_valid(f_valid), .out_sample(f_sample), .busy(), .overrun(overrun));

            wire signed [15:0] y = bypass ? raw : f_sample;
            always @(posedge sysclk) begin
                if (rst) begin
                    tx_l <= 0; tx_r <= 0; meter_valid <= 1'b0; meter_sample <= 0;
                end else begin
                    meter_valid <= f_valid;
                    if (f_valid) begin
                        tx_l <= {y, 8'h00};
                        tx_r <= {y, 8'h00};
                        meter_sample <= y;
                    end
                end
            end
        end
    endgenerate

    // ---- Display
    level_meter #(.WINDOW(METER_WINDOW)) u_meter (
        .clk(sysclk), .rst(rst), .in_valid(meter_valid), .in_sample(meter_sample), .led(led));

    seg7_display #(.REFRESH_BITS(REFRESH_BITS)) u_seg (
        .clk(sysclk), .rst(rst), .bypass(bypass), .set_sel(set_sel), .overrun(overrun),
        .seg(seg), .dp(dp), .an(an));
endmodule
