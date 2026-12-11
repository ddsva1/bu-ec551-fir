// uart_rx.v - UART receiver, 8N1, CLKS_PER_BIT clocks per bit (32 = 3.072 Mbaud)
//
// The line passes through a two-flip-flop synchronizer. A falling edge starts
// a byte; the start bit is checked half a bit later, and each following bit
// is sampled in the middle of its bit time. out_valid pulses for one clock per
// byte. A byte whose stop bit is low is discarded and pulses frame_err instead.
// The laptop's FTDI chip runs at 3.0968 Mbaud (0.8% fast): over a 10-bit
// byte the sample point drifts by 8% of a bit, well inside the margin.

module uart_rx #(
    parameter integer CLKS_PER_BIT = 32
) (
    input  wire       clk,
    input  wire       rst,
    input  wire       rx,          // asynchronous line, idles high
    output reg  [7:0] out_data,
    output reg        out_valid,
    output reg        frame_err
);
    localparam integer CW = $clog2(CLKS_PER_BIT);

    (* ASYNC_REG = "TRUE" *) reg [1:0] sync = 2'b11;
    always @(posedge clk) sync <= {sync[0], rx};
    wire line = sync[1];

    reg [CW-1:0] cnt;
    reg [3:0]    bitn;       // 0 = idle, 1 = start bit, 2..9 = data, 10 = stop
    reg [7:0]    data;

    always @(posedge clk) begin
        out_valid <= 1'b0;
        frame_err <= 1'b0;
        if (rst) begin
            bitn <= 4'd0;
            cnt  <= 0;
        end else if (bitn == 4'd0) begin
            if (!line) begin                         // falling edge: start bit
                bitn <= 4'd1;
                cnt  <= CLKS_PER_BIT / 2 - 1;
            end
        end else if (cnt != 0) begin
            cnt <= cnt - 1'b1;
        end else begin
            cnt <= CLKS_PER_BIT - 1;
            case (bitn)
                4'd1:    bitn <= line ? 4'd0 : 4'd2;   // glitch: not a start bit
                4'd10: begin
                    bitn <= 4'd0;
                    if (line) begin out_data <= data; out_valid <= 1'b1; end
                    else      frame_err <= 1'b1;
                end
                default: begin
                    data <= {line, data[7:1]};       // LSB first
                    bitn <= bitn + 1'b1;
                end
            endcase
        end
    end
endmodule
