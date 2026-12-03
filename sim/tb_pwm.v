// tb_pwm.v - unit testbench for rtl/audio_pwm.v (driven by sim/check_pwm.py)
//
// A frame timer at 98.304 MHz; one new sample per frame from y.mem, presented at
// pos 200 (about where the top level's filter result arrives). After each
// modulator update the AUD_PWM pin is logged as one character: '1' when it is
// released (high impedance), '0' when driven low, 'H' if ever driven high
// (an error: the pin must be open-drain), 'X' otherwise. One line per frame:
// "F <64 characters>". AUD_SD is checked to stay high.
`timescale 1ns/1ps

module tb_pwm;
    reg clk = 1'b0;
    always #5.0863 clk = ~clk;
    reg rst = 1'b1;

    wire [10:0] pos;
    wire        frame_start;
    frame_timer u_ft (.clk(clk), .rst(rst), .pos(pos), .frame_start(frame_start));

    reg  signed [15:0] y = 0;
    reg                y_valid = 1'b0;
    wire               aud_pwm, aud_sd, pdm_bit;
    audio_pwm dut (.clk(clk), .rst(rst), .pos(pos[4:0]), .in_sample(y), .in_valid(y_valid),
                   .aud_pwm(aud_pwm), .aud_sd(aud_sd), .pdm_bit(pdm_bit));

    reg [15:0] ys [0:65535];
    integer    nframes, frame = 0, fd, k;
    reg [8*64-1:0] line;
    reg [8*256-1:0] out_name;

    always @(posedge clk) begin
        y_valid <= 1'b0;
        if (frame_start) frame <= frame + 1;
        if (pos == 11'd199) begin
            y       <= ys[frame - 1];
            y_valid <= 1'b1;
        end
    end

    // after each update (pos[4:0] == 0 edge), sample the pin
    always @(posedge clk) begin
        if (!rst && pos[4:0] == 5'd2) begin
            k = pos[10:5];
            line[8*(63-k) +: 8] = (aud_pwm === 1'bz) ? "1" : (aud_pwm === 1'b0) ? "0" :
                                  (aud_pwm === 1'b1) ? "H" : "X";
            if (k == 63) $fdisplay(fd, "F %s", line);
            if (aud_sd !== 1'b1) $fdisplay(fd, "ERROR AUD_SD is not high");
        end
    end

    initial begin
        if (!$value$plusargs("NFRAMES=%d", nframes)) nframes = 10;
        if (!$value$plusargs("OUT=%s", out_name)) out_name = "pwm_log.txt";
        $readmemh("y.mem", ys);
        fd = $fopen(out_name, "w");
        repeat (10) @(posedge clk);
        rst <= 1'b0;
        wait (frame == nframes + 1);
        $fdisplay(fd, "D");
        $fclose(fd);
        $finish;
    end
endmodule
