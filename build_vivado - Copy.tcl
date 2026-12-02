# Run from the Vivado Tcl Console: source {C:/path/to/build_vivado.tcl}
set root [file dirname [file normalize [info script]]]
set build [file join $root vivado_build]
set xpr [file join $build ec551_audio_fir.xpr]
if {[file exists $xpr]} {
    error "Vivado project already exists. Open $xpr and rebuild it, or use a fresh extract."
}
create_project ec551_audio_fir $build -part xc7a100tcsg324-1
add_files -norecurse [list \
    [file join $root rtl top_nexys_a7.v] \
    [file join $root rtl clock_gen.v] \
    [file join $root rtl i2s_codec.v] \
    [file join $root rtl debounce.v] \
    [file join $root rtl level_meter.v] \
    [file join $root rtl seg7_display.v] \
    [file join $root fir_design fir_serial.v] \
    [file join $root fir_design fir_coeffs.mem]]
add_files -fileset constrs_1 -norecurse [file join $root constraints nexys_a7_100t_pmod_i2s2.xdc]
set_property top top_nexys_a7 [current_fileset]
update_compile_order -fileset sources_1

launch_runs synth_1 -jobs 4
wait_on_run synth_1
if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {
    error "Synthesis did not complete. Check the synthesis log."
}

launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1
set bitstream [file join [get_property DIRECTORY [get_runs impl_1]] top_nexys_a7.bit]
if {[get_property PROGRESS [get_runs impl_1]] ne "100%" || ![file exists $bitstream]} {
    error "Bitstream generation did not complete. Check the implementation log."
}
open_run impl_1
report_timing_summary -file [file join $build timing_summary.rpt]
report_utilization -file [file join $build utilization.rpt]
puts "Bitstream: $bitstream"
puts "Review timing_summary.rpt before programming."
