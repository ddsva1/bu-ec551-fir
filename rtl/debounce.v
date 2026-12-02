// debounce.v - synchronize a switch or button and ignore bounce
//
// The input passes through a two-flip-flop synchronizer; the output changes
// only after the synchronized input has differed from it for STABLE_CLOCKS
// consecutive clocks (default 983,040 = 10 ms at 98.304 MHz).

module debounce #(
    parameter integer STABLE_CLOCKS = 983040
) (
    input  wire clk,
    input  wire rst,       // synchronous, active high: output goes to 0
    input  wire in,        // asynchronous switch input
    output reg  out
);
    localparam integer CW = $clog2(STABLE_CLOCKS + 1);

    (* ASYNC_REG = "TRUE" *) reg [1:0] sync;
    reg [CW-1:0] count;

    always @(posedge clk) begin
        sync <= {sync[0], in};
        if (rst) begin
            out   <= 1'b0;
            count <= 0;
        end else if (sync[1] == out) begin
            count <= 0;
        end else if (count == STABLE_CLOCKS - 1) begin
            out   <= sync[1];
            count <= 0;
        end else begin
            count <= count + 1'b1;
        end
    end
endmodule
