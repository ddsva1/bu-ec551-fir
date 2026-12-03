// frame_timer.v - position within the 48 kHz audio frame
//
// At 98.304 MHz one 48 kHz frame is exactly 2,048 clocks. pos counts 0..2047
// and wraps; every block that works per frame (mic decimator, input sample,
// headphone modulator, UART stream) times itself from it, so they all stay in
// step. frame_start pulses for one clock when pos is 0.
//
// pos[4:0] also divides the frame into 64 periods of 32 clocks (3.072 MHz),
// used for the microphone clock and the headphone modulator.

module frame_timer (
    input  wire        clk,
    input  wire        rst,           // synchronous, active high
    output reg  [10:0] pos,
    output wire        frame_start
);
    always @(posedge clk) begin
        if (rst) pos <= 11'd0;
        else     pos <= pos + 1'b1;
    end
    assign frame_start = (pos == 11'd0) && !rst;
endmodule
