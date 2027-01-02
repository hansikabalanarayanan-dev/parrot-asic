// Runs one program on the real engine with random wires and random data, the host always in time. Used by test/timing_check.py.
`timescale 1ns/1ps
module tb;
  reg clk=0, rst_n=0, run=0; reg [15:0] m[0:63]; reg [1023:0] f; integer echo, tick, seed, clocks, calm, trap, i, worst=0, n=0, half=0, lates=0;
  reg [7:0] pins=8'hff, tx=0, match=0; reg [2:0] jpin=0, tp=0; reg te=0; wire [5:0] pc; wire [15:0] ir=m[pc]; wire [7:0] out, oe, rxd; wire pop, push, halted, flag, late;
  wire [7:0] seen = echo ? {8{out[1]|~oe[1]}} : pins;           // echo: every wire repeats what the program says on pin 1, as a bus does
  wire empty = te & ir[15:12]!=7;
  parrot_engine e(.clk(clk),.rst_n(rst_n),.run(run),.pc_o(pc),.ir(ir),.period(tick[15:0]),.jpin(jpin),.match(match),.trap_en(trap>=0),.trap_vec(trap[5:0]),
    .trap_pin(tp),.trap_lpin(3'd0),.trap_any(1'b1),.trap_lvl(1'b0),.pins(seen),.out(out),.oe(oe),.tx_empty(empty),.rx_full(1'b0),.tx_data(tx),.tx_pop(pop),.rx_push(push),.rx_data(rxd),.halted(halted),.flag(flag),.late(late));
  always #5 clk=~clk;
  always @(negedge clk) begin
    if ($urandom(seed)%calm==0) pins <= pins ^ (8'd1 << ($urandom%8)); if ($urandom%50000==0) calm <= 1 << ($urandom%9);
    if (pop || $urandom%64==0) tx <= ($urandom%3==0) ? $urandom%4 : $urandom; if ($urandom%16==0) te <= $urandom; if ($urandom%999==0) match <= $urandom;
    if (run && late) begin lates=lates+1; run<=0; end else run<=~halted;              // after a miss or a halt, start again
  end
  initial begin
    if (!$value$plusargs("f=%s",f) || !$value$plusargs("tick=%d",tick) || !$value$plusargs("seed=%d",seed) || !$value$plusargs("clocks=%d",clocks) || !$value$plusargs("trap=%d",trap)) $finish;
    if (!$value$plusargs("echo=%d",echo)) echo=0;
    calm=16; $readmemh(f,m); repeat(3) @(negedge clk); rst_n=1;
    for (i=0;i<8;i=i+1) begin jpin=i; tp=i; repeat(clocks/8) @(negedge clk); end
    $display("lates %0d",lates); $finish; end
endmodule
