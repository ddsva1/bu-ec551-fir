// pdm_mic_model.v - behavioural model of the Nexys A7's PDM microphone (ADMP421)
//
// Plays a 1-bit stream from pdm.mem (one 0/1 per line). With M_LRSEL low the
// mic puts each new bit on M_DATA T_DV after a falling edge of M_CLK and keeps
// it until T_HOLD after the next rising edge; between those times the line is
// not driven by this mic (shown as X here, so sampling at the wrong point in
// the clock period shows up as X in the results). Before the first falling
// edge the line holds 0.

`timescale 1ns/1ps
module pdm_mic_model #(
    parameter real T_DV   = 30.0,     // data valid after the falling edge
    parameter real T_HOLD = 15.0      // data held after the rising edge
) (
    input  wire m_clk,
    input  wire m_lrsel,
    output wire m_data
);
    reg     bits [0:(1 << 22) - 1];
    integer k = 0;
    reg     d = 1'b0, ok = 1'b1, prev = 1'b0;
    reg [8*256-1:0] fname;

    initial begin
        if (!$value$plusargs("PDM=%s", fname)) fname = "pdm.mem";
        $readmemb(fname, bits);
    end

    always @(m_clk) begin
        if (prev === 1'b1 && m_clk === 1'b0) begin          // falling edge: next bit
            d  <= #(T_DV) bits[k];
            ok <= #(T_DV) 1'b1;
            k = k + 1;
        end
        if (prev === 1'b0 && m_clk === 1'b1)                // rising edge: let go soon after
            ok <= #(T_HOLD) 1'b0;
        prev = m_clk;
    end

    assign m_data = (m_lrsel === 1'b0 && ok) ? d : 1'bx;
endmodule
