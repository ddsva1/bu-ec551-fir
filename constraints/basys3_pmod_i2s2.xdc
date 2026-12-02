# basys3_pmod_i2s2.xdc - pins and timing for rtl/top_basys3.v
# Board: Digilent Basys 3 (xc7a35tcpg236-1); Digilent Pmod I2S2 on header JA
# (jumper JP1 on SLV). Pin numbers follow Digilent's Basys-3-Master.xdc.

## 100 MHz oscillator. The MMCM output (98.305 MHz) is derived automatically.
set_property -dict { PACKAGE_PIN W5  IOSTANDARD LVCMOS33 } [get_ports clk]
create_clock -name sys_clk_pin -period 10.000 -waveform {0 5} [get_ports clk]

## Switches: SW0 bypass, SW1-SW2 coefficient set
set_property -dict { PACKAGE_PIN V17 IOSTANDARD LVCMOS33 } [get_ports {sw[0]}]
set_property -dict { PACKAGE_PIN V16 IOSTANDARD LVCMOS33 } [get_ports {sw[1]}]
set_property -dict { PACKAGE_PIN W16 IOSTANDARD LVCMOS33 } [get_ports {sw[2]}]

## Centre button: reset
set_property -dict { PACKAGE_PIN U18 IOSTANDARD LVCMOS33 } [get_ports btnC]

## LEDs: output level meter
set_property -dict { PACKAGE_PIN U16 IOSTANDARD LVCMOS33 } [get_ports {led[0]}]
set_property -dict { PACKAGE_PIN E19 IOSTANDARD LVCMOS33 } [get_ports {led[1]}]
set_property -dict { PACKAGE_PIN U19 IOSTANDARD LVCMOS33 } [get_ports {led[2]}]
set_property -dict { PACKAGE_PIN V19 IOSTANDARD LVCMOS33 } [get_ports {led[3]}]
set_property -dict { PACKAGE_PIN W18 IOSTANDARD LVCMOS33 } [get_ports {led[4]}]
set_property -dict { PACKAGE_PIN U15 IOSTANDARD LVCMOS33 } [get_ports {led[5]}]
set_property -dict { PACKAGE_PIN U14 IOSTANDARD LVCMOS33 } [get_ports {led[6]}]
set_property -dict { PACKAGE_PIN V14 IOSTANDARD LVCMOS33 } [get_ports {led[7]}]
set_property -dict { PACKAGE_PIN V13 IOSTANDARD LVCMOS33 } [get_ports {led[8]}]
set_property -dict { PACKAGE_PIN V3  IOSTANDARD LVCMOS33 } [get_ports {led[9]}]
set_property -dict { PACKAGE_PIN W3  IOSTANDARD LVCMOS33 } [get_ports {led[10]}]
set_property -dict { PACKAGE_PIN U3  IOSTANDARD LVCMOS33 } [get_ports {led[11]}]
set_property -dict { PACKAGE_PIN P3  IOSTANDARD LVCMOS33 } [get_ports {led[12]}]
set_property -dict { PACKAGE_PIN N3  IOSTANDARD LVCMOS33 } [get_ports {led[13]}]
set_property -dict { PACKAGE_PIN P1  IOSTANDARD LVCMOS33 } [get_ports {led[14]}]
set_property -dict { PACKAGE_PIN L1  IOSTANDARD LVCMOS33 } [get_ports {led[15]}]

## 7-segment display (active low)
set_property -dict { PACKAGE_PIN W7  IOSTANDARD LVCMOS33 } [get_ports {seg[0]}]
set_property -dict { PACKAGE_PIN W6  IOSTANDARD LVCMOS33 } [get_ports {seg[1]}]
set_property -dict { PACKAGE_PIN U8  IOSTANDARD LVCMOS33 } [get_ports {seg[2]}]
set_property -dict { PACKAGE_PIN V8  IOSTANDARD LVCMOS33 } [get_ports {seg[3]}]
set_property -dict { PACKAGE_PIN U5  IOSTANDARD LVCMOS33 } [get_ports {seg[4]}]
set_property -dict { PACKAGE_PIN V5  IOSTANDARD LVCMOS33 } [get_ports {seg[5]}]
set_property -dict { PACKAGE_PIN U7  IOSTANDARD LVCMOS33 } [get_ports {seg[6]}]
set_property -dict { PACKAGE_PIN V7  IOSTANDARD LVCMOS33 } [get_ports dp]
set_property -dict { PACKAGE_PIN U2  IOSTANDARD LVCMOS33 } [get_ports {an[0]}]
set_property -dict { PACKAGE_PIN U4  IOSTANDARD LVCMOS33 } [get_ports {an[1]}]
set_property -dict { PACKAGE_PIN V4  IOSTANDARD LVCMOS33 } [get_ports {an[2]}]
set_property -dict { PACKAGE_PIN W4  IOSTANDARD LVCMOS33 } [get_ports {an[3]}]

## Pmod I2S2 on JA: D/A on the top row (JA1-JA4), A/D on the bottom row (JA7-JA10)
set_property -dict { PACKAGE_PIN J1  IOSTANDARD LVCMOS33 } [get_ports tx_mclk]
set_property -dict { PACKAGE_PIN L2  IOSTANDARD LVCMOS33 } [get_ports tx_lrck]
set_property -dict { PACKAGE_PIN J2  IOSTANDARD LVCMOS33 } [get_ports tx_sclk]
set_property -dict { PACKAGE_PIN G2  IOSTANDARD LVCMOS33 } [get_ports tx_sdin]
set_property -dict { PACKAGE_PIN H1  IOSTANDARD LVCMOS33 } [get_ports rx_mclk]
set_property -dict { PACKAGE_PIN K2  IOSTANDARD LVCMOS33 } [get_ports rx_lrck]
set_property -dict { PACKAGE_PIN H2  IOSTANDARD LVCMOS33 } [get_ports rx_sclk]
set_property -dict { PACKAGE_PIN G3  IOSTANDARD LVCMOS33 } [get_ports rx_sdout]

## Timing exceptions
# Switches and the button are asynchronous; they pass through synchronizers.
set_false_path -from [get_ports {sw[*] btnC}]
# LEDs and the display are slow human-visible outputs.
set_false_path -to [get_ports {led[*] seg[*] dp an[*]}]
# The I2S signals change at most every 16 system clocks (163 ns), far slower
# than the clock: SDOUT is synchronized and sampled 16 clocks after the edge
# that launches it, and the outputs come straight from flip-flops.
set_false_path -from [get_ports rx_sdout]
set_false_path -to [get_ports {tx_mclk tx_lrck tx_sclk tx_sdin rx_mclk rx_lrck rx_sclk}]

## Configuration
set_property CONFIG_VOLTAGE 3.3 [current_design]
set_property CFGBVS VCCO [current_design]
