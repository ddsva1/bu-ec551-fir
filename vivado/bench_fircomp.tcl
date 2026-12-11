# bench_fircomp.tcl - create Xilinx FIR Compiler v7.2 IPs from our coefficients.
#
# Run by `python vivado/run_vivado.py bench`, which writes args.tcl into the build
# folder (the current directory) with:
#   part      FPGA part
#   coe       fir_coeffs_fircomp.coe (4 sets x N taps, integers)
#   variants  list of {name structure channels}
# For each variant: an IP in ip_<name>/fir_ref/fir_ref.xci, and a line in
# ip_info.txt with its name, output width, padded TDATA width and .xci path.
# run_vivado.py then synthesizes each IP with synth_check.tcl and simulates
# the post-synthesis netlist with sim/tb_bench.v.
#
# The IP is set up like our cores: 4 coefficient sets chosen on the config
# channel, 16-bit integer data and coefficients, active-low reset, no input
# FIFO, sample rate 48 kHz at a 98.304 MHz clock. Output is full precision
# (FIR Compiler cannot saturate); the Python side compares it before rounding.

source args.tcl
set info [open ip_info.txt w]

foreach v $variants {
    lassign $v name structure nch
    create_project -force prj_$name prj_$name -part $part
    file mkdir ip_$name
    create_ip -name fir_compiler -vendor xilinx.com -library ip -version 7.2         -module_name fir_ref -dir ip_$name
    set ip [get_ips fir_ref]
    set_property -dict [list         CONFIG.CoefficientSource           COE_File         CONFIG.Coefficient_File            $coe         CONFIG.Coefficient_Sets            4         CONFIG.Filter_Type                 Single_Rate         CONFIG.Coefficient_Structure       $structure         CONFIG.Number_Channels             $nch         CONFIG.RateSpecification           Frequency_Specification         CONFIG.Sample_Frequency            0.048         CONFIG.Clock_Frequency             98.304         CONFIG.Coefficient_Sign            Signed         CONFIG.Coefficient_Width           16         CONFIG.Coefficient_Fractional_Bits 0         CONFIG.Quantization                Integer_Coefficients         CONFIG.Data_Width                  16         CONFIG.Data_Fractional_Bits        0         CONFIG.Output_Rounding_Mode        Full_Precision         CONFIG.Has_ARESETn                 true         CONFIG.S_DATA_Has_FIFO             false     ] $ip
    set xci [get_property IP_FILE $ip]
    generate_target all [get_files $xci]
    set outw [get_property CONFIG.Output_Width $ip]
    set tdw  [expr {(($outw + 7) / 8) * 8}]
    puts $info "$name $outw $tdw $xci"
    flush $info
    close_project
}
close $info
