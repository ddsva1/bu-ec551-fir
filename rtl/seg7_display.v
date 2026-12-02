// Common-anode Nexys A7-100T display. seg[0] is segment A; an[0] is rightmost.
module seg7_display (
    input wire clk,
    input wire rst,
    input wire bypass,
    input wire [1:0] set_sel,
    output reg [6:0] seg,
    output reg [3:0] an,
    output wire dp
);
    localparam [6:0] ZERO = 7'b1000000, ONE = 7'b1111001,
        TWO = 7'b0100100, FOUR = 7'b0011001, EIGHT = 7'b0000000,
        LOWER_B = 7'b0000011, Y = 7'b0010001, P = 7'b0001100,
        BLANK = 7'b1111111;

    reg [17:0] scan;
    assign dp = 1'b1;
    always @(posedge clk) begin
        if (rst)
            scan <= 0;
        else
            scan <= scan + 1'b1;
    end

    always @* begin
        an = ~(4'b0001 << scan[17:16]);
        if (bypass) begin
            case (scan[17:16])
                2'd3: seg = LOWER_B;
                2'd2: seg = Y;
                2'd1: seg = P;
                default: seg = BLANK;
            endcase
        end else if (scan[17:16] == 2'd3) begin
            case (set_sel)
                2'd0: seg = ONE;
                2'd1: seg = TWO;
                2'd2: seg = FOUR;
                default: seg = EIGHT;
            endcase
        end else begin
            seg = ZERO;
        end
    end
endmodule
