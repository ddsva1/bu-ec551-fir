// Simulation-only substitute for the Xilinx MMCM. Tests transfer sequencing
// in system clock cycles. The testbench drives the system clock directly.
module clock_gen (
    input wire clk,
    output wire clk_sys,
    output wire locked
);
    assign clk_sys = clk;
    assign locked = 1'b1;
endmodule
