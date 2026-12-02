module debounce #(
    parameter integer STABLE_CYCLES = 983051
) (
    input wire clk,
    input wire rst,
    input wire switch_in,
    output reg stable
);
    localparam integer COUNT_BITS = STABLE_CYCLES > 1 ? $clog2(STABLE_CYCLES) : 1;
    (* ASYNC_REG = "TRUE" *) reg sync_meta;
    (* ASYNC_REG = "TRUE" *) reg sync_value;
    reg [COUNT_BITS-1:0] count;

    always @(posedge clk) begin
        sync_meta <= switch_in;
        sync_value <= sync_meta;
        if (rst) begin
            stable <= 0;
            count <= 0;
        end else if (sync_value == stable) begin
            count <= 0;
        end else if (count == STABLE_CYCLES - 1) begin
            stable <= sync_value;
            count <= 0;
        end else begin
            count <= count + 1'b1;
        end
    end
endmodule
