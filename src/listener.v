/* Parrot listener: records and measures unknown wires. It has no output to any pin.
 * SPDX-License-Identifier: Apache-2.0 */
`default_nettype none
module parrot_listener (
    input  wire       clk, rst_n, en, clr,
    input  wire [7:0] watch,        // wires whose changes are recorded
    input  wire [7:0] quiet,        // start after this many x256 clocks of silence
    input  wire [7:0] pins,
    input  wire [6:0] raddr,        // 40-4F edge counts, 50-5F shortest pulses
    output reg  [7:0] rdata,
    input  wire       cnext,        // move the recording along by one entry
    output wire [23:0] cdata,       // {level of all wires, clocks since previous change}
    output reg  [7:0] level0,       // wire levels before the first change
    output reg  [7:0] count
);
  localparam FULL = 8'd128;
  reg [7:0]  prev, seen;
  reg [15:0] width [0:7], minw [0:7], edges [0:7];
  // The recording is a conveyor belt, not a RAM: entries only ever move to their neighbour,
  // so there is no 128-way multiplexer and the wiring stays short. Oldest entry leaves first.
  reg [24*128-1:0] belt;
  reg [7:0]        moved;
  reg [15:0] dt;
  reg        armed;
  wire [7:0] chg = pins ^ prev;
  wire       hit = |(chg & watch);
  wire       store = en & ~clr & armed & hit & count!=FULL;
  // the first 128-count entries read out are empty slots and read as 0
  assign cdata = (moved + count >= FULL) ? belt[24*128-1 -: 24] : 24'd0;
  always @(posedge clk) if (store | cnext) belt <= {belt[24*127-1:0], pins, dt};

  integer i;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      prev<=0; seen<=0; dt<=1; count<=0; moved<=0; level0<=0; armed<=0;
      for (i=0;i<8;i=i+1) begin width[i]<=1; minw[i]<=16'hffff; edges[i]<=0; end
    end else begin
      prev<=pins;
      if (clr) begin
        seen<=0; dt<=1; count<=0; moved<=0; armed<=0;
        for (i=0;i<8;i=i+1) begin width[i]<=1; minw[i]<=16'hffff; edges[i]<=0; end
      end else if (cnext) begin
        if (moved!=FULL) moved<=moved+8'd1;
      end else if (en) begin
        dt <= hit ? 16'd1 : (&dt ? dt : dt+16'd1);          // saturates: FFFF means "long gap"
        if (!armed && !hit && dt >= {quiet,8'd0}) begin armed<=1; level0<=pins; end
        if (store) count<=count+8'd1;
        for (i=0;i<8;i=i+1)
          if (chg[i]) begin
            width[i]<=1; seen[i]<=1'b1;
            if (seen[i] && width[i]<minw[i]) minw[i]<=width[i];
            if (~&edges[i]) edges[i]<=edges[i]+16'd1;
          end else if (~&width[i]) width[i]<=width[i]+16'd1;
      end
    end

  wire [15:0] e = edges[raddr[3:1]], m = minw[raddr[3:1]];
  always @* case (raddr[6:4])
    3'd4: rdata = raddr[0] ? e[15:8] : e[7:0];
    3'd5: rdata = raddr[0] ? m[15:8] : m[7:0];
    default: rdata = 8'h00;
  endcase
endmodule

/* A wire must hold its new level for 1, 2, 4 or 8 clocks before the chip believes it. */
module parrot_filter (input wire clk, rst_n, input wire [1:0] sel, input wire in, output reg out);
  reg [2:0] n;
  wire [2:0] need = (sel==0) ? 3'd0 : (sel==1) ? 3'd1 : (sel==2) ? 3'd3 : 3'd7;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin out<=0; n<=0; end
    else if (in==out) n<=0;
    else if (n>=need) begin out<=in; n<=0; end
    else n<=n+3'd1;
endmodule
