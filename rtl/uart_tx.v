// uart_tx.v - UART transmitter, 8 data bits, no parity, 1 stop bit (8N1)
//
// CLKS_PER_BIT clocks per bit: 32 at 98.304 MHz = 3.072 Mbaud. A byte is
// accepted when in_valid and in_ready are both high, and takes 10 bit times
// (320 clocks at the default rate). tx idles high.

module uart_tx #(
    parameter integer CLKS_PER_BIT = 32
) (
    input  wire       clk,
    input  wire       rst,
    input  wire [7:0] in_data,
    input  wire       in_valid,
    output wire       in_ready,
    output reg        tx
);
    localparam integer CW = $clog2(CLKS_PER_BIT);

    reg [8:0]    shift;     // {stop bit, data}, sent LSB first after the start bit
    reg [3:0]    bits;      // bit times left, including the one on tx now
    reg [CW-1:0] cnt;

    assign in_ready = (bits == 4'd0);

    always @(posedge clk) begin
        if (rst) begin
            tx    <= 1'b1;
            bits  <= 4'd0;
            cnt   <= 0;
            shift <= 9'h1FF;
        end else if (bits == 4'd0) begin
            if (in_valid) begin
                tx    <= 1'b0;                      // start bit
                shift <= {1'b1, in_data};
                bits  <= 4'd10;
                cnt   <= CLKS_PER_BIT - 1;
            end
        end else if (cnt != 0) begin
            cnt <= cnt - 1'b1;
        end else begin
            bits <= bits - 1'b1;
            cnt  <= CLKS_PER_BIT - 1;
            if (bits != 4'd1) begin                 // next bit: d0..d7, then the stop bit
                tx    <= shift[0];
                shift <= {1'b1, shift[8:1]};
            end                                     // else: the stop bit has had its full time
        end
    end
endmodule
