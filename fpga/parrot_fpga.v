/* Parrot on a Sipeed Tang Nano 20K, for trying the design before the real chip exists.
 * Runs from the board's 27 MHz crystal, so times are counted in 27 MHz clocks.
 * SPDX-License-Identifier: Apache-2.0 */
`default_nettype none
module parrot_fpga (
    input  wire clk27, btn_reset,             // button S1 reads high when pressed
    input  wire host_sck, host_cs_n, host_mosi, output wire host_miso, rx_ready,
    inout  wire [7:0] p,                      // the 8 protocol wires
    output wire led_run_n                     // blinks when the design is alive
);
  reg [3:0] por = 0;                          // power-on reset
  always @(posedge clk27) if (btn_reset) por <= 0; else if (~&por) por <= por + 4'd1;
  wire [7:0] uo, out, oe;
  tt_um_parrot chip (.ui_in({5'b0, host_mosi, host_cs_n, host_sck}), .uo_out(uo),
                     .uio_in(p), .uio_out(out), .uio_oe(oe), .ena(1'b1), .clk(clk27), .rst_n(&por));
  assign host_miso = uo[0];
  assign rx_ready  = uo[1];
  genvar i;
  generate for (i=0;i<8;i=i+1) begin : io assign p[i] = oe[i] ? out[i] : 1'bz; end endgenerate
  reg [24:0] beat = 0; always @(posedge clk27) beat <= beat + 25'd1;
  assign led_run_n = beat[24];
endmodule
