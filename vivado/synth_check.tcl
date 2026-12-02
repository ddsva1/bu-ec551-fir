# synth_check.tcl - out-of-context synthesis, place and route of one FIR core.
#
# Run by vivado/run_vivado.py, which writes args.tcl into the build folder (the
# current directory) with these variables:
#   top       top module (fir_serial, fir_sym, fir_axis, or an IP wrapper)
#   sources   Verilog source files
#   mems      memory initialization files for $readmemh
#   ips       .xci files to synthesize first (may be empty)
#   incdirs   include folders
#   generics  list of NAME=VALUE generics for the top module
#   period    clock period, ns
#   part      FPGA part
#   funcsim   1 to write a post-synthesis functional netlist
# Results: report.json, util.rpt, timing.rpt, and <top>_funcsim.v if requested.

source args.tcl

create_project -in_memory -part $part
foreach f $sources { read_verilog [list $f] }
foreach f $mems    { read_mem [list $f] }
foreach f $ips {
    read_ip [list $f]
    set_property generate_synth_checkpoint false [get_files $f]
    generate_target all [get_files $f]
}

set fp [open ooc.xdc w]
puts $fp "create_clock -period $period -name clk \[get_ports $clkport\]"
close $fp
read_xdc -mode out_of_context ooc.xdc

set gopts {}
foreach g $generics { lappend gopts -generic $g }
synth_design -top $top -part $part -mode out_of_context -include_dirs [list $incdirs] {*}$gopts
if {$funcsim} { write_verilog -force -mode funcsim ${top}_funcsim.v }

opt_design
place_design
route_design
report_utilization -file util.rpt
report_timing_summary -file timing.rpt

proc count {filter} { return [llength [get_cells -hierarchical -quiet -filter $filter]] }
set wns [get_property SLACK [get_timing_paths -setup -max_paths 1 -nworst 1]]
if {$wns eq ""} { set wns 0 }

# DSP48 register usage: shows which pipeline registers moved into the slice
set dsps {}
foreach d [get_cells -hierarchical -quiet -filter {REF_NAME == DSP48E1}] {
    set props {}
    foreach p {AREG BREG ADREG DREG MREG PREG USE_DPORT USE_MULT} {
        lappend props "\"$p\": \"[get_property $p $d]\""
    }
    lappend dsps "{[join $props {, }]}"
}

set fp [open report.json w]
puts $fp "{"
puts $fp "  \"top\": \"$top\", \"part\": \"$part\", \"period_ns\": $period, \"wns_ns\": $wns,"
puts $fp "  \"lut\": [count {REF_NAME =~ LUT*}], \"ff\": [count {REF_NAME =~ FD*}],"
puts $fp "  \"srl\": [count {REF_NAME =~ SRL*}], \"carry4\": [count {REF_NAME == CARRY4}],"
puts $fp "  \"lutram\": [count {REF_NAME =~ RAM* && REF_NAME !~ RAMB*}],"
puts $fp "  \"dsp48\": [count {REF_NAME == DSP48E1}],"
puts $fp "  \"ramb18\": [count {REF_NAME == RAMB18E1}], \"ramb36\": [count {REF_NAME == RAMB36E1}],"
puts $fp "  \"dsp_regs\": \[[join $dsps {, }]\]"
puts $fp "}"
close $fp
