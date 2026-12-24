/* Parrot: listens to an unknown bus, then talks back. Top level + host SPI link.
 * SPDX-License-Identifier: Apache-2.0 */
`default_nettype none
module tt_um_parrot (
    input  wire [7:0] ui_in,  output wire [7:0] uo_out,
    input  wire [7:0] uio_in, output wire [7:0] uio_out, output wire [7:0] uio_oe,
    input  wire ena, clk, rst_n
);
  // ---- synchronisers
  reg [7:0] p0, p1; wire [7:0] pins; reg [1:0] fsel_r; reg [2:0] sck_s, cs_s; reg [1:0] mosi_s;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin p0<=0; p1<=0; sck_s<=0; cs_s<=3'b111; mosi_s<=0; end
    else begin p0<=uio_in; p1<=p0; sck_s<={sck_s[1:0],ui_in[0]};
               cs_s<={cs_s[1:0],ui_in[1]}; mosi_s<={mosi_s[0],ui_in[2]}; end
  genvar f;
  generate for (f=0; f<8; f=f+1) begin : flt
    parrot_filter i(.clk(clk),.rst_n(rst_n),.sel(fsel_r),.in(p1[f]),.out(pins[f]));
  end endgenerate
  wire rise = sck_s[1]&~sck_s[2], fall = ~sck_s[1]&sck_s[2], sel = ~cs_s[1];

  // ---- host SPI target, mode 0: {write,addr[6:0]} then data bytes
  reg [2:0] bc; reg [7:0] si, so; reg have_cmd, wr; reg [6:0] addr;
  reg [7:0] rdata;
  wire [7:0] byte_in = {si[6:0], mosi_s[1]};
  wire byte_done = sel & rise & (bc==7);
  wire we = byte_done & have_cmd & wr;
  wire rd_start = sel & rise & (bc==0) & have_cmd & ~wr;   // byte really is being read
  wire hold = (addr==7'h05) | (addr==7'h26) | (addr[6:4]==3'd1 & addr[2:0]==3'd3);  // no auto-increment
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin bc<=0; si<=0; so<=0; have_cmd<=0; wr<=0; addr<=0; end
    else if (!sel) begin bc<=0; have_cmd<=0; so<=0; end
    else begin
      if (rise) begin
        bc<=bc+3'd1; si<=byte_in;
        if (bc==7) begin
          if (!have_cmd) begin have_cmd<=1; wr<=byte_in[7]; addr<=byte_in[6:0]; end
          else if (!hold) addr<=addr+7'd1;
        end
      end
      if (fall) so <= (bc==0) ? rdata : {so[6:0],1'b0};
    end

  // ---- registers and program memory
  reg [2:0] ctrl; reg lclr; reg [7:0] watch, quiet; reg [1:0] cbyte; reg [6:0] iptr; reg ihalf; reg [7:0] ihi;
  reg [15:0] per [0:1]; reg [7:0] mask [0:1]; reg [2:0] jp [0:1];
  reg [7:0] match [0:1]; reg [15:0] trap [0:1];
  reg [15:0] imem0 [0:63], imem1 [0:63];
  wire iwe = we & addr==7'h05 & ihalf;
  always @(posedge clk) if (iwe) begin
    if (iptr[6]) imem1[iptr[5:0]]<={ihi,byte_in}; else imem0[iptr[5:0]]<={ihi,byte_in}; end
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin
      ctrl<=0; lclr<=0; watch<=8'hff; quiet<=0; cbyte<=0; fsel_r<=0;
      match[0]<=0; match[1]<=0; trap[0]<=0; trap[1]<=0; iptr<=0; ihalf<=0; ihi<=0;
      per[0]<=16'd100; per[1]<=16'd100; mask[0]<=0; mask[1]<=0; jp[0]<=0; jp[1]<=0;
    end else begin
      lclr<=0;
      if (cpop) cbyte <= (cbyte==2) ? 2'd0 : cbyte+2'd1;      // recording: level, time high, time low
      if (we) begin
        case (addr)
          7'h01: begin ctrl<=byte_in[2:0]; lclr<=byte_in[3]; end
          7'h04: begin iptr<=byte_in[6:0]; ihalf<=0; end
          7'h05: begin ihalf<=~ihalf; if (!ihalf) ihi<=byte_in; else iptr<=iptr+7'd1; end
          7'h20: watch<=byte_in;
          7'h21: quiet<=byte_in;
          7'h22: fsel_r<=byte_in[1:0];
          7'h25: cbyte<=0;
          default: if (addr[6:4]==3'd1) case (addr[2:0])
            3'd0: per[addr[3]][7:0]<=byte_in;
            3'd1: per[addr[3]][15:8]<=byte_in;
            3'd2: mask[addr[3]]<=byte_in;
            3'd4: begin jp[addr[3]]<=byte_in[2:0]; trap[addr[3]][15]<=byte_in[7];
                        trap[addr[3]][14:13]<=byte_in[6:5]; end
            3'd5: match[addr[3]]<=byte_in;
            3'd6: trap[addr[3]][5:0]<=byte_in[5:0];
            3'd7: trap[addr[3]][11:6]<=byte_in[5:0];
            default: ;
          endcase
        endcase
      end
    end

  wire cpop = rd_start & addr==7'h26;
  wire cnext = cpop & cbyte==2 & ~ctrl[2];       // reading uses the recording up

  // ---- two engines
  wire [15:0] eo, ee, rxd; wire [5:0] rxc, txc;   // {engine1, engine0}
  wire [1:0] halted, flag, late;
  genvar g;
  generate for (g=0; g<2; g=g+1) begin : e
    wire [5:0] pc; wire [15:0] ir; wire te, tf, re, rf, tpop, rpush; wire [7:0] td, rd;
    if (g==0) assign ir=imem0[pc]; else assign ir=imem1[pc];
    wire fsel = addr=={3'd1,g[0],3'd3};
    parrot_engine eng(.clk(clk),.rst_n(rst_n),.run(ctrl[g]),.pc_o(pc),.ir(ir),.period(per[g]),
      .jpin(jp[g]),.match(match[g]),.trap_en(trap[g][15]),.trap_any(trap[g][14]),.trap_lvl(trap[g][13]),
      .trap_vec(trap[g][5:0]),.trap_pin(trap[g][8:6]),.trap_lpin(trap[g][11:9]),.pins(pins),.out(eo[8*g +: 8]),.oe(ee[8*g +: 8]),.tx_empty(te),.rx_full(rf),.tx_data(td),
      .tx_pop(tpop),.rx_push(rpush),.rx_data(rd),.halted(halted[g]),.flag(flag[g]),.late(late[g]));
    parrot_fifo tx(.clk(clk),.rst_n(rst_n),.clr(~ctrl[g]),.push(we&fsel),.pop(tpop),.din(byte_in),
      .dout(td),.empty(te),.full(tf),.count(txc[3*g +: 3]));
    parrot_fifo rx(.clk(clk),.rst_n(rst_n),.clr(~ctrl[g]),.push(rpush),.pop(rd_start&fsel),.din(rd),
      .dout(rxd[8*g +: 8]),.empty(re),.full(rf),.count(rxc[3*g +: 3]));
  end endgenerate
  // an engine can only touch pins the host gave it
  wire [7:0] d0=ee[7:0]&mask[0], d1=ee[15:8]&mask[1];
  assign uio_oe  = d0|d1;
  assign uio_out = (eo[7:0]&d0)|(eo[15:8]&d1);

  wire [7:0] ldata, lcount, level0; wire [23:0] cdata;
  parrot_listener lis(.clk(clk),.rst_n(rst_n),.en(ctrl[2]),.clr(lclr),.watch(watch),.quiet(quiet),
                      .pins(pins),.raddr(addr),.rdata(ldata),
                      .cnext(cnext),.cdata(cdata),.level0(level0),.count(lcount));
  always @* case (addr)
    7'h00: rdata=8'hB2;
    7'h01: rdata={5'd0,ctrl};
    7'h02: rdata={2'b0,late,flag,halted};
    7'h03: rdata=pins;
    7'h23: rdata=lcount;
    7'h24: rdata=level0;
    7'h26: rdata=cbyte==0 ? cdata[23:16] : cbyte==1 ? cdata[15:8] : cdata[7:0];
    default: if (addr[6:4]==3'd1) case (addr[2:0])
        3'd3: rdata=addr[3] ? rxd[15:8] : rxd[7:0];
        3'd5: rdata=addr[3] ? {1'b0,txc[5:3],1'b0,rxc[5:3]} : {1'b0,txc[2:0],1'b0,rxc[2:0]};
        default: rdata=8'h00;
      endcase else rdata=ldata;
  endcase

  assign uo_out = {2'b0, late, halted, rxc!=0, so[7]};
  wire _unused = &{ena, ui_in[7:3], si[7], trap[0][12], trap[1][12], 1'b0};
endmodule
