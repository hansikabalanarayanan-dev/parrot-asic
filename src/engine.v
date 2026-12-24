/* Parrot protocol engine: one instruction per clock, optional "@" = wait for tick.
 * SPDX-License-Identifier: Apache-2.0 */
`default_nettype none
module parrot_engine (
    input  wire        clk, rst_n, run,
    output wire [5:0]  pc_o,
    input  wire [15:0] ir,
    input  wire [15:0] period,      // tick length in clocks (>= 2)
    input  wire [2:0]  jpin,        // pin tested by JMP PIN
    input  wire [7:0]  match,       // address compared by JMP MATCH (bits 7:1)
    input  wire        trap_en,     // trap: jump to trap_vec when trap_pin changes
    input  wire [5:0]  trap_vec,    //       while trap_lpin is at trap_lvl
    input  wire [2:0]  trap_pin, trap_lpin,
    input  wire        trap_any, trap_lvl,   // trap_any: ignore the level condition
    input  wire [7:0]  pins,        // synchronised pins
    output reg  [7:0]  out, oe,
    input  wire        tx_empty, rx_full,
    input  wire [7:0]  tx_data,
    output wire        tx_pop, rx_push,
    output wire [7:0]  rx_data,
    output reg         halted, flag, late
);
  localparam NOP=0, SET=1, OUT=2, IN=3, WAIT=4, JMP=5, LDI=6, PULL=7,
             PUSH=8, SYNC=9, SIG=10, MOV=11;
  reg [5:0]  pc;
  reg [7:0]  x, y, txsr, rxsr;
  reg [15:0] tmr;
  reg        pend;                  // a tick happened and nobody used it yet
  assign pc_o = pc;
  assign rx_data = rxsr;

  wire [3:0] op  = ir[15:12];
  wire       at  = ir[11];
  wire [2:0] pin = ir[2:0];
  wire       tick = (tmr == 16'd0);
  wire       active = run & ~halted;
  reg [7:0] prev;
  wire trap = active & trap_en & (pins[trap_pin] != prev[trap_pin]) &
              (trap_any | (pins[trap_lpin] == trap_lvl & prev[trap_lpin] == trap_lvl));

  wire       tick_ok = ~at | tick | pend;
  wire       blocked = (op==WAIT & pins[pin] != ir[3]) |
                       (op==PULL & tx_empty) | (op==PUSH & rx_full);
  wire       go = active & tick_ok & ~blocked & ~trap;
  assign tx_pop  = go & (op==PULL);
  assign rx_push = go & (op==PUSH);

  reg taken;
  always @* if (ir[7]) taken = ir[8] ? rxsr[0] : (rxsr[7:1] == match[7:1]);
  else case (ir[10:8])
    3'd0: taken = 1'b1;
    3'd1: taken = (x != 0);
    3'd2: taken = (y != 0);
    3'd3: taken = tx_empty;
    3'd4: taken = rx_full;
    3'd5: taken = pins[jpin];
    3'd6: taken = ~pins[jpin];
    default: taken = flag;
  endcase

  wire bit_out = ir[4] ? txsr[7] : txsr[0];
  wire resync  = go & ((op==SYNC) | (op==WAIT & ir[4]));
  wire half    = (op==SYNC) ? ir[0] : ir[5];

  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      pc<=0; x<=0; y<=0; txsr<=0; rxsr<=0; tmr<=0; pend<=0;
      out<=0; oe<=0; halted<=0; flag<=0; late<=0; prev<=0;
    end else if (!run) begin
      pc<=0; pend<=0; tmr<=period-16'd1; oe<=0; out<=0; halted<=0; flag<=0; late<=0; prev<=pins;
    end else begin
      prev <= pins;
      // tick generator: SYNC restarts it, so timing never drifts between ticks
      if (resync)    begin tmr <= (half ? {1'b0,period[15:1]} : period) - 16'd1; pend<=0; end
      else begin
        tmr  <= tick ? period-16'd1 : tmr-16'd1;
        if (go & at)   pend <= pend & tick;
        else if (tick) pend <= 1'b1;
      end
      if (go & at & pend) late <= 1'b1;     // program missed its slot: tell the host
      if (trap) pc <= trap_vec;
      if (go) begin
        pc <= (op==JMP & taken) ? ir[5:0] : pc + 6'd1;
        case (op)
          SET: case (ir[5:4])
                 2'd0: begin out[pin]<=0; oe[pin]<=1; end
                 2'd1: begin out[pin]<=1; oe[pin]<=1; end
                 2'd2: oe[pin]<=0;                       // release (open drain high)
                 default: begin out[pin]<=~out[pin]; oe[pin]<=1; end
               endcase
          OUT: begin
                 out[pin] <= bit_out & ~ir[3];
                 oe[pin]  <= ~(ir[3] & bit_out);         // ir[3]: open drain
                 txsr <= ir[4] ? {txsr[6:0],1'b0} : {1'b0,txsr[7:1]};
               end
          IN:   rxsr <= ir[4] ? {rxsr[6:0],pins[pin]} : {pins[pin],rxsr[7:1]};
          JMP:  if (!ir[7]) begin if (ir[10:8]==1 & taken) x<=x-8'd1;
                      if (ir[10:8]==2 & taken) y<=y-8'd1; end
          LDI:  if (ir[8]) y<=ir[7:0]; else x<=ir[7:0];
          PULL: txsr <= tx_data;
          SIG:  if (ir[0]) flag<=1'b1; else begin halted<=1'b1; end
          MOV:  case (ir[1:0]) 2'd0: x<=txsr; 2'd1: y<=txsr;
                               2'd2: txsr<=rxsr; default: rxsr<=txsr; endcase
          default: ;
        endcase
      end
    end
`ifdef FORMAL
  // Checked by formal/engine.sby for every possible program and input.
  reg past=0; reg [15:0] p_per; initial assume(!rst_n);
  always @(posedge clk) begin
    past<=1; p_per<=period;
    assume(period >= 2); if (past) assume(period==p_per);          // host sets it before running
    if (rst_n) begin
      A_pop:   assert(!(tx_pop & tx_empty));                       // never reads an empty buffer
      A_push:  assert(!(rx_push & rx_full));                       // never overruns a full one
      A_tmr:   assert(tmr < period || !$past(run) || !$past(rst_n)); // ticks are never late
      if (past && $past(rst_n)) begin
        if (!$past(run)) A_off: assert(oe==0 && pc==0);            // stopped engine lets go of pins
        if ($past(active & ir[11] & ~tick & ~pend & ~trap)) begin      // "@" really waits
          A_wait: assert(pc==$past(pc) && out==$past(out) && oe==$past(oe)); end
        if ($past(trap & run)) A_trap: assert(pc==$past(trap_vec) && oe==$past(oe));
        if ($past(halted & run)) A_halt: assert(halted && pc==$past(pc) && oe==$past(oe));
        if ($past(run & go & at & pend)) A_late: assert(late);     // a missed slot is always reported
        if ($past(run & ~(go & at & pend)) && !$past(late)) A_nolate: assert(!late); // no false alarms
        C_late: cover(late);                                       // the rules above are not vacuous
        C_trap: cover($past(trap) && pc==6'd9);
        C_halt: cover(halted && oe!=0);
      end
    end
  end
`endif
endmodule

module parrot_fifo (input wire clk, rst_n, clr, push, pop, input wire [7:0] din,
                    output wire [7:0] dout, output wire empty, full, output reg [2:0] count);
  reg [7:0] m [0:3]; reg [1:0] r, w;
  // reads as 0 when empty: never leak stale or power-up data
  assign dout = empty ? 8'h00 : m[r];
  assign empty=(count==0); assign full=count[2];
  wire pu = push & ~full, po = pop & ~empty;
  always @(posedge clk) if (pu) m[w]<=din;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin r<=0; w<=0; count<=0; end
    else if (clr) begin r<=0; w<=0; count<=0; end
    else begin
      if (pu) w<=w+2'd1;
      if (po) r<=r+2'd1;
      count <= count + {2'b0,pu} - {2'b0,po};
    end
endmodule
