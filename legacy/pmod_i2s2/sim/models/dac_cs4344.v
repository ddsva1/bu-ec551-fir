// dac_cs4344.v - behavioural model of the Pmod I2S2's D/A converter (CS4344)
//
// Captures I2S data at SCLK rising edges (MSB in the bit slot after each LRCK
// edge, 24 bits) and writes one line per complete frame to a file:
//   F <frame> <left> <right>      (signed decimal, 24-bit)
// Frame 0 is the first full LRCK period after reset, as in adc_cs5343.v.
// `frames` counts the frames written. Plusarg +DAC=<file> (default dac.txt).

`timescale 1ns/1ps
module dac_cs4344 (
    input  wire mclk,
    input  wire lrck,
    input  wire sclk,
    input  wire sdin
);
    reg [8*256-1:0] fname;
    integer fd, frames = 0, slot = 0;
    reg lrck_prev = 1'bx;
    reg have_left = 1'b0;
    reg [23:0] sh, left;

    initial begin
        if (!$value$plusargs("DAC=%s", fname)) fname = "dac.txt";
        fd = $fopen(fname, "w");
    end

    always @(posedge sclk) begin
        #1;
        if (lrck_prev === 1'bx) begin
            lrck_prev = lrck;
            slot = 99;
        end else if (lrck !== lrck_prev) begin
            lrck_prev = lrck;
            slot = 0;
        end else begin
            slot = slot + 1;
        end
        if (slot >= 1 && slot <= 24) begin
            sh = {sh[22:0], sdin};
            if (slot == 24) begin
                if (!lrck) begin
                    left = sh;
                    have_left = 1'b1;
                end else if (have_left) begin
                    $fdisplay(fd, "F %0d %0d %0d", frames, $signed(left), $signed(sh));
                    $fflush(fd);
                    frames = frames + 1;
                end
            end
        end
    end
endmodule
