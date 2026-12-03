# program_board.tcl - load a bitstream into the board over JTAG (Vivado Hardware Manager, batch).
#
# Run by vivado/run_vivado.py program, which writes args.tcl with: bit, part_glob.
# Writes program.txt: "ok <device>", "no_board", or "no_device <devices found>".
# The FPGA keeps the design until the board is switched off.

source args.tcl
set fp [open program.txt w]

open_hw_manager
connect_hw_server -allow_non_jtag
set targets [get_hw_targets -quiet]
if {[llength $targets] == 0} {
    puts $fp "no_board"
    close $fp
    exit 0
}
open_hw_target [lindex $targets 0]
set dev [lindex [get_hw_devices -quiet $part_glob] 0]
if {$dev eq ""} {
    puts $fp "no_device [get_hw_devices -quiet]"
    close $fp
    exit 0
}
current_hw_device $dev
refresh_hw_device -update_hw_probes false $dev
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev
puts $fp "ok $dev"
close $fp
close_hw_target
disconnect_hw_server
close_hw_manager
