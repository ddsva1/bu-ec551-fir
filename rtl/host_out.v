// host_out.v - one 6-byte packet per audio frame to the laptop over the USB-UART
//
// Packet (sent when start pulses, bytes in this order):
//   0xA, seq[5:2]      sync: high nibble 0xA, low nibble = sequence number bits 5..2
//   status             [7:6] coefficient set  [5] bypass  [4] source (1 = laptop)
//                      [3] error since the last packet
//                      [2] x was taken from the laptop FIFO (laptop mode; else x = 0)
//                      [1:0] sequence number bits 1..0
//                      The 6-bit sequence number (mod 64) lets the laptop catch lost
//                      bytes even when the sync bytes happen to stay 6 apart.
//   x high, x low      the filter's input sample (signed 16-bit, big-endian)
//   y high, y low      the output sample for that same input, as sent to the
//                      headphone jack (the filter result, or x in bypass)
// At 3.072 Mbaud a packet takes 6 x 10 x 32 = 1,920 clocks, less than the
// 2,048-clock frame, so one packet per frame always fits. In laptop mode bit 2
// tells the laptop the board took a sample, so it can send the next one and
// keep a fixed number buffered (see host/fir_link.py).
// missed pulses if start arrives while a packet is still going out (it cannot
// at one start per frame; it is reported as an error if it ever does).

module host_out #(
    parameter integer CLKS_PER_BIT = 32
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        start,
    input  wire [3:0]  seq_hi,      // sequence number bits 5..2 (in the sync byte)
    input  wire [7:0]  status,
    input  wire [15:0] x,
    input  wire [15:0] y,
    output wire        tx,          // UART_RXD_OUT (board -> laptop)
    output wire        busy,
    output reg         missed
);
    reg [47:0] pkt;
    reg [2:0]  left;                // bytes still to hand to the UART
    wire       ready;
    wire       valid = (left != 3'd0);

    uart_tx #(.CLKS_PER_BIT(CLKS_PER_BIT)) u_tx (
        .clk(clk), .rst(rst), .in_data(pkt[47:40]), .in_valid(valid), .in_ready(ready), .tx(tx));

    assign busy = valid || !ready;

    always @(posedge clk) begin
        missed <= 1'b0;
        if (rst) begin
            left <= 3'd0;
        end else if (start) begin
            if (busy) missed <= 1'b1;
            else begin
                pkt  <= {4'hA, seq_hi, status, x, y};
                left <= 3'd6;
            end
        end else if (valid && ready) begin
            pkt  <= {pkt[39:0], 8'h00};
            left <= left - 1'b1;
        end
    end
endmodule
