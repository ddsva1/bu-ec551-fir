// adc_cs5343.v - behavioural model of the Pmod I2S2's A/D converter (CS5343) in slave mode
//
// Plays 24-bit stereo words from a file over I2S, timed by the FPGA's LRCK and
// SCLK: data changes on SCLK falling edges, MSB in the bit slot after each LRCK
// edge. Frame f of the file (left word, then right word, one hex word per line)
// is sent in the first full LRCK period after reset, plus f.
// Plusarg +ADC=<file> (default adc.mem), +ADC_FRAMES=<n>.

`timescale 1ns/1ps
module adc_cs5343 (
    input  wire mclk,
    input  wire lrck,
    input  wire sclk,
    output reg  sdout
);
    localparam integer MAXF = 65536;
    reg [23:0] words [0:2*MAXF-1];
    reg [8*256-1:0] fname;
    integer nframes, frame = -1, slot = 0;
    reg lrck_prev = 1'bx;
    reg [23:0] word = 0;

    initial begin
        if (!$value$plusargs("ADC=%s", fname)) fname = "adc.mem";
        if (!$value$plusargs("ADC_FRAMES=%d", nframes)) nframes = 0;
        $readmemh(fname, words, 0, 2 * nframes - 1);
        sdout = 1'b0;
    end

    always @(negedge sclk) begin
        #1;                                    // LRCK changes in the same time step
        if (lrck_prev === 1'bx) begin
            lrck_prev = lrck;                  // ignore the partial half-frame after reset
            slot = 99;
        end else if (lrck !== lrck_prev) begin
            lrck_prev = lrck;
            slot = 0;
            if (!lrck) frame = frame + 1;      // a new frame starts with the left channel
            word = (frame >= 0 && frame < nframes) ? words[2 * frame + lrck] : 24'd0;
        end else begin
            slot = slot + 1;
        end
        #4 sdout = (slot >= 1 && slot <= 24) ? word[24 - slot] : 1'b0;   // ~5 ns output delay
    end
endmodule
