// Peak bar graph, -48 to -3 dBFS, with slower downward decay.
module level_meter (
    input wire clk,
    input wire rst,
    input wire sample_valid,
    input wire signed [15:0] sample,
    output reg [15:0] led
);
    wire [15:0] magnitude = sample[15] ? -sample : sample;
    wire [15:0] peak_bar;
    assign peak_bar[0] = magnitude >= 16'd130;
    assign peak_bar[1] = magnitude >= 16'd184;
    assign peak_bar[2] = magnitude >= 16'd260;
    assign peak_bar[3] = magnitude >= 16'd368;
    assign peak_bar[4] = magnitude >= 16'd519;
    assign peak_bar[5] = magnitude >= 16'd734;
    assign peak_bar[6] = magnitude >= 16'd1036;
    assign peak_bar[7] = magnitude >= 16'd1464;
    assign peak_bar[8] = magnitude >= 16'd2068;
    assign peak_bar[9] = magnitude >= 16'd2920;
    assign peak_bar[10] = magnitude >= 16'd4125;
    assign peak_bar[11] = magnitude >= 16'd5827;
    assign peak_bar[12] = magnitude >= 16'd8231;
    assign peak_bar[13] = magnitude >= 16'd11627;
    assign peak_bar[14] = magnitude >= 16'd16423;
    assign peak_bar[15] = magnitude >= 16'd23198;

    reg [8:0] decay_count;
    always @(posedge clk) begin
        if (rst) begin
            led <= 0;
            decay_count <= 0;
        end else if (sample_valid) begin
            if (peak_bar >= led) begin
                led <= peak_bar;
                decay_count <= 0;
            end else if (decay_count == 479) begin
                led <= led >> 1;
                decay_count <= 0;
            end else begin
                decay_count <= decay_count + 1'b1;
            end
        end
    end
endmodule
