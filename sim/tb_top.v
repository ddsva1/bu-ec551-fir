// tb_top.v - whole-system testbench for rtl/top_nexys_a7.v (driven by sim/check_top.py)
//
// Around the board:
//   - the on-board microphone: sim/models/pdm_mic_model.v playing pdm.mem;
//   - the laptop: a UART at the FTDI chip's real rate (3.0968 Mbaud, 0.8% off the
//     board's 3.072 Mbaud) in both directions. It logs every byte the board sends
//     and, while the board reports laptop mode, sends samples from host.mem,
//     keeping (sent - taken) at TB_TARGET like host/fir_link.py does;
//   - the headphone pin: AUD_PWM is logged after every modulator update.
// The test runs a list of phases from phases.mem, one per line:
//   [5:0] switches SW5..SW0   [6] laptop pauses sending   [31:16] frames to run
// At the end of each phase it records the display and the LEDs.
//
// Defines: SIM_FAST_CLK drives the system clock directly at 98.304 MHz (no MMCM);
// without it the real MMCM model runs from 100 MHz. TB_TARGET (default 64).
// Plusargs: +NPHASES=<n> +NHOST=<samples in host.mem>.
// Files written: top_log.txt ("P phase sw packets" phase start, "S d7..d0 dp"
// display segments (hex), "L leds packets", "K cycle" MMCM locked, "ERROR ...", "D" done),
// uart.txt (every byte from the board, hex), pwm.txt ("F <64 chars>" per frame:
// 1 = released, 0 = driven low, H = driven high, X = unknown).
`timescale 1ns/1ps
`ifndef TB_TARGET
`define TB_TARGET 64
`endif

module tb_top;
    reg clk = 1'b0;
`ifdef SIM_FAST_CLK
    always #5.0863 clk = ~clk;     // 98.304 MHz
`else
    always #5.0 clk = ~clk;        // 100 MHz oscillator
`endif
    localparam real BIT_NS = 1.0e9 / 3096774.0;   // the FTDI chip's actual rate

    reg         resetn = 1'b0;
    reg  [5:0]  sw = 6'd0;
    wire [15:0] led;
    wire [6:0]  seg;
    wire        dp;
    wire [7:0]  an;
    wire        m_clk, m_data, m_lrsel, aud_pwm, aud_sd, uart_out;
    reg         uart_in = 1'b1;

    top_nexys_a7 #(
        .DEBOUNCE_CLOCKS(64),        // 0.65 us instead of 10 ms
        .REFRESH_BITS(6),            // 8 clocks per digit
        .METER_WINDOW(32),
        .HOST_START_LEVEL(32),       // the laptop keeps TB_TARGET samples ahead
        .ERR_HOLD_FRAMES(40)
    ) dut (
        .CLK100MHZ(clk), .CPU_RESETN(resetn), .SW(sw), .LED(led), .SEG(seg), .DP(dp), .AN(an),
        .M_CLK(m_clk), .M_DATA(m_data), .M_LRSEL(m_lrsel), .AUD_PWM(aud_pwm), .AUD_SD(aud_sd),
        .UART_TXD_IN(uart_in), .UART_RXD_OUT(uart_out));

    pdm_mic_model u_mic (.m_clk(m_clk), .m_lrsel(m_lrsel), .m_data(m_data));

    integer fd, fu, fp, cycle = 0;
    always @(posedge clk) cycle <= cycle + 1;

    // ---- Laptop: receive the board's bytes
    integer nbytes = 0, sent = 0, taken = 0, bi;
    reg     laptop_mode = 1'b0, pause = 1'b0;
    reg [7:0] rb;
    always begin
        @(negedge uart_out);
        #(BIT_NS * 1.5);
        for (bi = 0; bi < 8; bi = bi + 1) begin
            rb[bi] = uart_out;
            #(BIT_NS);
        end
        if (uart_out !== 1'b1) $fdisplay(fd, "ERROR stop bit missing after byte %0d", nbytes);
        $fdisplay(fu, "%h", rb);
        if (nbytes % 6 == 1) begin                 // status byte
            laptop_mode = rb[4];
            if (!rb[4]) begin sent = 0; taken = 0; end
            else if (rb[2]) taken = taken + 1;
        end
        nbytes = nbytes + 1;
    end

    // ---- Laptop: send samples while the board is in laptop mode
    reg [15:0] host [0:262143];
    integer    nhost, hidx = 0, k;
    reg [7:0]  hseq = 8'd0;
    task send_byte(input [7:0] b);
        begin
            uart_in = 1'b0; #(BIT_NS);
            for (k = 0; k < 8; k = k + 1) begin uart_in = b[k]; #(BIT_NS); end
            uart_in = 1'b1; #(BIT_NS);
        end
    endtask
    always begin
        wait (laptop_mode && !pause && (sent - taken) < `TB_TARGET && hidx < nhost);
        send_byte(8'h5A);
        send_byte(hseq);
        send_byte(host[hidx][15:8]);
        send_byte(host[hidx][7:0]);
        hseq = hseq + 1;
        hidx = hidx + 1;
        sent = sent + 1;
    end

    // ---- Headphone pin, after each modulator update
    reg [8*64-1:0] line;
    integer pk;
    always @(posedge clk) begin
        if (resetn && dut.pos[4:0] == 5'd2) begin
            pk = dut.pos[10:5];
            line[8*(63-pk) +: 8] = (aud_pwm === 1'bz) ? "1" : (aud_pwm === 1'b0) ? "0" :
                                   (aud_pwm === 1'b1) ? "H" : "X";
            if (pk == 63) $fdisplay(fp, "F %s", line);
        end
    end

    // ---- Display: segments each digit shows (one multiplexing cycle)
    reg [6:0] segs [0:7];
    reg [7:0] dps;
    integer d;
    task snapshot;
        begin
            for (d = 7; d >= 0; d = d - 1) begin
                @(negedge clk);
                while (an !== ~(8'b0000_0001 << d)) @(negedge clk);
                repeat (2) @(negedge clk);
                segs[d] = seg;
                dps[d]  = dp;
            end
            $fdisplay(fd, "S %h %h %h %h %h %h %h %h %b", segs[7], segs[6], segs[5], segs[4],
                      segs[3], segs[2], segs[1], segs[0], dps);
            $fdisplay(fd, "L %h %0d", led, nbytes / 6);
        end
    endtask

    // ---- Phases
    reg [31:0] phases [0:63];
    integer nph, p, target;
    initial begin
        if (!$value$plusargs("NPHASES=%d", nph)) nph = 0;
        if (!$value$plusargs("NHOST=%d", nhost)) nhost = 0;
        $readmemh("phases.mem", phases);
        if (nhost) $readmemh("host.mem", host);
        fd = $fopen("top_log.txt", "w");
        fu = $fopen("uart.txt", "w");
        fp = $fopen("pwm.txt", "w");
        repeat (20) @(negedge clk);
        resetn = 1'b1;
`ifndef SIM_FAST_CLK
        wait (dut.locked === 1'b1);
        $fdisplay(fd, "K %0d", cycle);
`endif
        if (m_lrsel !== 1'b0) $fdisplay(fd, "ERROR M_LRSEL is not low");
        if (aud_sd !== 1'b1)  $fdisplay(fd, "ERROR AUD_SD is not high");
        for (p = 0; p < nph; p = p + 1) begin
            sw    = phases[p][5:0];
            pause = phases[p][6];
            $fdisplay(fd, "P %0d %b %0d", p, phases[p][6:0], nbytes / 6);
            target = nbytes / 6 + phases[p][31:16];
            while (nbytes / 6 < target) @(negedge clk);
            snapshot;
        end
        $fdisplay(fd, "D %0d", hidx);
        $fclose(fd);
        $fclose(fu);
        $fclose(fp);
        $finish;
    end
endmodule
