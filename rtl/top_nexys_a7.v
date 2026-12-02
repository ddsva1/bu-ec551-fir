module top_nexys_a7 #(
    parameter integer DEBOUNCE_CYCLES = 983051
) (
    input wire clk,
    input wire btnC,
    input wire [2:0] sw,
    output wire [15:0] led,
    output wire [6:0] seg,
    output wire [7:0] an,
    output wire dp,
    output wire tx_mclk,
    output wire tx_lrck,
    output wire tx_sclk,
    output wire tx_sdin,
    output wire rx_mclk,
    output wire rx_lrck,
    output wire rx_sclk,
    input wire rx_sdout
);
    wire clk_sys;
    wire locked;
    (* ASYNC_REG = "TRUE" *) reg [2:0] reset_pipe = 3'b111;
    wire reset_request = btnC | !locked;
    wire rst = reset_pipe[2];
    wire [2:0] sw_clean;
    wire in_valid, out_valid, frame_start;
    wire signed [15:0] in_sample, filtered;
    reg signed [15:0] raw_pending, raw_hold, filtered_hold;
    wire signed [15:0] selected = sw_clean[0] ? raw_hold : filtered_hold;

    clock_gen clocks (.clk(clk), .clk_sys(clk_sys), .locked(locked));
    always @(posedge clk_sys or posedge reset_request) begin
        if (reset_request)
            reset_pipe <= 3'b111;
        else
            reset_pipe <= {reset_pipe[1:0], 1'b0};
    end

    genvar s;
    generate for (s = 0; s < 3; s = s + 1) begin : switches
        debounce #(.STABLE_CYCLES(DEBOUNCE_CYCLES)) debounce_switch (
            .clk(clk_sys), .rst(rst), .switch_in(sw[s]), .stable(sw_clean[s])
        );
    end endgenerate

    i2s_codec codec (
        .clk(clk_sys), .rst(rst), .adc_data(rx_sdout), .play_sample(selected),
        .mclk(tx_mclk), .sclk(tx_sclk), .lrck(tx_lrck), .dac_data(tx_sdin),
        .input_sample(in_sample), .input_valid(in_valid), .frame_start(frame_start)
    );
    assign rx_mclk = tx_mclk;
    assign rx_sclk = tx_sclk;
    assign rx_lrck = tx_lrck;

    fir_serial filter (
        .clk(clk_sys), .rst(rst), .in_valid(in_valid), .in_sample(in_sample),
        .set_sel(sw_clean[2:1]), .out_valid(out_valid), .out_sample(filtered), .busy()
    );

    always @(posedge clk_sys) begin
        if (rst) begin
            raw_pending <= 0;
            raw_hold <= 0;
            filtered_hold <= 0;
        end else begin
            if (in_valid)
                raw_pending <= in_sample;
            // Commit both results from the same transaction before DAC playback.
            if (out_valid) begin
                raw_hold <= raw_pending;
                filtered_hold <= filtered;
            end
        end
    end

    level_meter meter (
        .clk(clk_sys), .rst(rst), .sample_valid(frame_start), .sample(selected), .led(led)
    );

    // The four leftmost digits stay off on the eight-digit display.
    assign an[7:4] = 4'b1111;

    seg7_display display (
        .clk(clk_sys), .rst(rst), .bypass(sw_clean[0]),
        .set_sel(sw_clean[2:1]), .seg(seg), .an(an[3:0]), .dp(dp)
    );
endmodule
