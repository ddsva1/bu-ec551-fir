# build_bitstream.tcl - full build of rtl/top_basys3.v for the Basys 3 (non-project flow).
#
# Run by vivado/run_vivado.py, which writes args.tcl into the build folder (the
# current directory) with: sources, mems, xdc, incdirs, generics, part, bitname.
# Results: <bitname>.bit, report.json, util.rpt, timing.rpt, drc.rpt.

source args.tcl

create_project -in_memory -part $part
foreach f $sources { read_verilog [list $f] }
foreach f $mems    { read_mem [list $f] }
read_xdc [list $xdc]

set gopts {}
foreach g $generics { lappend gopts -generic $g }
synth_design -top top_basys3 -part $part -include_dirs [list $incdirs] {*}$gopts
opt_design
place_design
phys_opt_design
route_design

report_utilization -file util.rpt
report_timing_summary -file timing.rpt
report_drc -file drc.rpt

set setup [get_timing_paths -setup -max_paths 1 -nworst 1]
set hold  [get_timing_paths -hold  -max_paths 1 -nworst 1]
set wns [get_property SLACK $setup]
set whs [get_property SLACK $hold]
set drc_err 0
foreach v [get_drc_violations -quiet] {
    if {[get_property SEVERITY $v] in {Error {Critical Warning}}} { incr drc_err }
}
proc count {filter} { return [llength [get_cells -hierarchical -quiet -filter $filter]] }

write_bitstream -force ${bitname}.bit

set fp [open report.json w]
puts $fp "{"
puts $fp "  \"wns_ns\": $wns, \"whs_ns\": $whs, \"drc_errors\": $drc_err,"
puts $fp "  \"lut\": [count {REF_NAME =~ LUT*}], \"ff\": [count {REF_NAME =~ FD*}],"
puts $fp "  \"lutram\": [count {REF_NAME =~ RAM* && REF_NAME !~ RAMB*}],"
puts $fp "  \"dsp48\": [count {REF_NAME == DSP48E1}],"
puts $fp "  \"ramb18\": [count {REF_NAME == RAMB18E1}], \"ramb36\": [count {REF_NAME == RAMB36E1}],"
puts $fp "  \"mmcm\": [count {REF_NAME == MMCME2_ADV}], \"bufg\": [count {REF_NAME == BUFG}],"
puts $fp "  \"bit\": \"${bitname}.bit\""
puts $fp "}"
close $fp
