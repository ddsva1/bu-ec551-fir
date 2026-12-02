// I2S master. Two 32-bit slots per frame; bits 1..24 carry signed audio.
// Clock outputs come from register bits. Audio logic uses clk with enables.
module i2s_codec (
    input wire clk,
    input wire rst,
    input wire adc_data,
    input wire signed [15:0] play_sample,
    output wire mclk,
    output wire sclk,
    output wire lrck,
    output reg dac_data,
    output reg signed [15:0] input_sample,
    output reg input_valid,
    output wire frame_start
);
    reg [10:0] phase;
    // Register the ADC return close to the pin. The valid I2S aperture is
    // around the forwarded SCLK rising edge.
    (* IOB = "TRUE" *) reg adc_q;
    always @(posedge clk)
        adc_q <= adc_data;

    reg [23:0] rx_shift;
    reg signed [23:0] left_sample;
    reg [15:0] play_word;
    wire [4:0] slot = phase[9:5];
    wire [4:0] next_slot = slot + 5'd1;
    wire signed [23:0] right_sample = {rx_shift[22:0], adc_q};
    wire signed [24:0] stereo_sum =
        {left_sample[23], left_sample} + {right_sample[23], right_sample};

    assign mclk = phase[1];
    assign sclk = phase[4];
    assign lrck = phase[10];
    assign frame_start = !rst && phase == 11'd2047;

    always @(posedge clk) begin
        if (rst) begin
            phase <= 0;
            rx_shift <= 0;
            left_sample <= 0;
            play_word <= 0;
            dac_data <= 0;
            input_sample <= 0;
            input_valid <= 0;
        end else begin
            phase <= phase + 1'b1;
            input_valid <= 0;

            if (frame_start)
                play_word <= play_sample;

            // Launch at the falling bit-clock edge. Slot zero is the I2S delay.
            if (phase[4:0] == 5'd31) begin
                if (next_slot >= 1 && next_slot <= 16)
                    dac_data <= play_word[16 - next_slot];
                else
                    dac_data <= 0;
            end

            // adc_q was captured two system clocks after SCLK rose.
            if (phase[4:0] == 5'd18 && slot >= 1 && slot <= 24) begin
                rx_shift <= {rx_shift[22:0], adc_q};
                if (slot == 24) begin
                    if (lrck) begin
                        // Divide the 25-bit sum by two, then take its upper 16 bits.
                        input_sample <= stereo_sum[24:9];
                        input_valid <= 1;
                    end else begin
                        left_sample <= right_sample;
                    end
                end
            end
        end
    end
endmodule
