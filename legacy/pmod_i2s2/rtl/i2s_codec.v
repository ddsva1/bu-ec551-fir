// i2s_codec.v - I2S master for the Digilent Pmod I2S2 (CS5343 A/D, CS4344 D/A)
//
// Both converters run as slaves (Pmod jumper JP1 on SLV): this module drives
// MCLK, SCLK and LRCK to both from one 11-bit frame counter at 98.304 MHz:
//   MCLK = clk / 4    = 24.576 MHz (512 x fs)
//   SCLK = clk / 32   =  3.072 MHz (64 x fs: 32 bit slots per channel)
//   LRCK = clk / 2048 = 48 kHz     (low = left, high = right)
// Format: I2S, 24-bit words, MSB in the bit slot after each LRCK edge (slots
// 1..24 of 32). Outgoing data changes on SCLK falling edges; incoming data is
// sampled at SCLK rising edges.
//
// rx_l / rx_r hold the last words received; rx_valid pulses for one clock
// when the right-channel word is complete (once per frame, near counter
// value 1,810). tx_l / tx_r are latched at the start of each frame (counter 0)
// and sent during that frame.

module i2s_codec (
    input  wire               clk,         // 98.304 MHz
    input  wire               rst,         // synchronous, active high
    // D/A (Pmod JA1-JA4)
    output wire               tx_mclk,
    output wire               tx_lrck,
    output wire               tx_sclk,
    output reg                tx_sdin,
    // A/D (Pmod JA7-JA10)
    output wire               rx_mclk,
    output wire               rx_lrck,
    output wire               rx_sclk,
    input  wire               rx_sdout,
    // Samples
    output reg  signed [23:0] rx_l,
    output reg  signed [23:0] rx_r,
    output reg                rx_valid,
    input  wire signed [23:0] tx_l,
    input  wire signed [23:0] tx_r
);
    reg [10:0] cnt;               // position in the 2,048-clock frame
    wire [4:0] slot = cnt[9:5];   // bit slot within the current channel (0..31)

    // Clock outputs come straight from counter flip-flops (no glitches)
    assign tx_mclk = cnt[1];
    assign tx_sclk = cnt[4];
    assign tx_lrck = cnt[10];
    assign rx_mclk = cnt[1];
    assign rx_sclk = cnt[4];
    assign rx_lrck = cnt[10];

    // ---- Transmit: change data at SCLK falling edges (cnt[4:0] wraps to 0)
    reg [23:0] tx_l_q, tx_r_q;
    reg [23:0] tx_word;
    always @(posedge clk) begin
        if (rst) begin
            cnt     <= 0;
            tx_l_q  <= 0;
            tx_r_q  <= 0;
            tx_sdin <= 1'b0;
        end else begin
            cnt <= cnt + 1'b1;
            if (cnt == 11'd2047) begin           // next clock starts a new frame
                tx_l_q <= tx_l;
                tx_r_q <= tx_r;
            end
            if (cnt[4:0] == 5'd31) begin         // SCLK falls on the next clock
                // the next slot is (slot + 1); MSB goes in slot 1
                if (slot + 1'b1 >= 5'd1 && slot + 1'b1 <= 5'd24)
                    tx_sdin <= tx_word[5'd23 - slot];
                else
                    tx_sdin <= 1'b0;
            end
        end
    end
    always @(*) tx_word = cnt[10] ? tx_r_q : tx_l_q;

    // ---- Receive: synchronize SDOUT, sample it 2 clocks after the SCLK rising
    // edge (cnt[4:0] = 16) to cancel the synchronizer delay
    (* ASYNC_REG = "TRUE" *) reg [1:0] sdout_sync;
    reg [23:0] rx_sh;
    always @(posedge clk) begin
        sdout_sync <= {sdout_sync[0], rx_sdout};
        if (rst) begin
            rx_sh    <= 0;
            rx_l     <= 0;
            rx_r     <= 0;
            rx_valid <= 1'b0;
        end else begin
            rx_valid <= 1'b0;
            if (cnt[4:0] == 5'd18 && slot >= 5'd1 && slot <= 5'd24) begin
                rx_sh <= {rx_sh[22:0], sdout_sync[1]};
                if (slot == 5'd24) begin
                    if (cnt[10]) begin
                        rx_r     <= {rx_sh[22:0], sdout_sync[1]};
                        rx_valid <= 1'b1;
                    end else begin
                        rx_l     <= {rx_sh[22:0], sdout_sync[1]};
                    end
                end
            end
        end
    end
endmodule
