`timescale 1ns/1ps
module tb_top;
    localparam integer FRAMES = 446;
    reg clk = 0;
    reg reset = 1;
    reg [2:0] sw;
    reg adc_data = 0;
    wire [15:0] led;
    wire [6:0] seg;
    wire [7:0] an;
    wire dp, mclk, sclk, lrck, dac_data;
    wire rx_mclk, rx_sclk, rx_lrck;

    reg [47:0] stimulus [0:FRAMES-1];
    reg [15:0] expected [0:FRAMES-1];
    reg [15:0] expected_led [0:FRAMES-1];
    reg [23:0] received;
    reg [3:0] seen_digits;
    integer mode, run, frame, channel, slot;
    reg [6:0] expected_seg;

    top_nexys_a7 #(.DEBOUNCE_CYCLES(4)) dut (
        .clk(clk), .btnC(reset), .sw(sw), .led(led), .seg(seg), .an(an), .dp(dp),
        .tx_mclk(mclk), .tx_sclk(sclk), .tx_lrck(lrck), .tx_sdin(dac_data),
        .rx_mclk(rx_mclk), .rx_sclk(rx_sclk), .rx_lrck(rx_lrck), .rx_sdout(adc_data)
    );
    always #5 clk = ~clk;
    initial begin
        #35000000;
        $fatal(1, "Timed out waiting for I2S frames");
    end

    task check_display;
        begin
            if (an[7:4] !== 4'hf)
                $fatal(1, "Leftmost display digits should be blank: %b", an);
            case (an[3:0])
                4'b0111: begin
                    seen_digits[3] = 1;
                    case (mode)
                        1: expected_seg = 7'h03;
                        0: expected_seg = 7'h79;
                        2: expected_seg = 7'h24;
                        4: expected_seg = 7'h19;
                        6: expected_seg = 7'h00;
                        default: $fatal(1, "Unexpected switch setting");
                    endcase
                end
                4'b1011: begin
                    seen_digits[2] = 1;
                    expected_seg = sw[0] ? 7'h11 : 7'h40;
                end
                4'b1101: begin
                    seen_digits[1] = 1;
                    expected_seg = sw[0] ? 7'h0c : 7'h40;
                end
                4'b1110: begin
                    seen_digits[0] = 1;
                    expected_seg = sw[0] ? 7'h7f : 7'h40;
                end
                default: $fatal(1, "Bad anodes: %b", an);
            endcase
            if (seg !== expected_seg || dp !== 1'b1)
                $fatal(1, "Bad display: mode=%d an=%b seg=%h expected=%h", mode, an, seg, expected_seg);
        end
    endtask

    initial begin
        if (!$value$plusargs("MODE=%d", mode)) $fatal(1, "Specify +MODE");
        sw = mode[2:0];
        $readmemh("stereo.mem", stimulus);
        $readmemh("expected.mem", expected);
        $readmemh("led.mem", expected_led);

        // Repeat after a live reset to check that retained BRAM history is masked.
        for (run = 0; run < 2; run = run + 1) begin
            repeat (8) @(negedge clk);
            adc_data = 0;
            seen_digits = 0;
            reset = 0;
            for (frame = 0; frame < FRAMES; frame = frame + 1) begin
                for (channel = 0; channel < 2; channel = channel + 1) begin
                    received = 0;
                    for (slot = 0; slot < 32; slot = slot + 1) begin
                        if (slot >= 1 && slot <= 24)
                            adc_data = stimulus[frame][(1 - channel) * 24 + 24 - slot];
                        else
                            adc_data = 0;
                        @(posedge sclk);
                        #1;
                        if (lrck !== channel[0] || rx_lrck !== lrck ||
                            rx_sclk !== sclk || rx_mclk !== mclk)
                            $fatal(1, "Unexpected I2S clocks");
                        if (slot >= 1 && slot <= 24)
                            received = {received[22:0], dac_data};
                        @(negedge sclk);
                    end
                    if (received !== {expected[frame], 8'h00})
                        $fatal(1, "DAC mismatch run=%d frame=%d channel=%d got=%h expected=%h",
                               run, frame, channel, received, {expected[frame], 8'h00});
                end
                if (frame >= 2)
                    check_display;
            end
            if (seen_digits !== 4'hf)
                $fatal(1, "Did not observe all display digits");
            reset = 1;
        end
        $display("PASS SW=%03b: %0d stereo DAC frames across two runs; LEDs and display match",
                 sw, 2 * FRAMES);
        $finish;
    end

    // Sample after frame-start updates the DAC word and meter.
    always @(posedge sclk) begin
        #1;
        if (!reset && channel == 0 && slot == 0 && led !== expected_led[frame])
            $fatal(1, "LED mismatch frame=%d got=%h expected=%h", frame, led, expected_led[frame]);
    end
endmodule
