/*
 * Copyright (c) 2026 Brendan Ang
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

module tt_um_bbawj_volt_profile (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);

  // All output pins must be assigned. If not used, assign to 0.
  assign uio_oe = 8'b01111111;
  assign uio_out[7] = 'b0;

  // List all unused inputs to prevent warnings
  wire _unused = &{ena, uio_in[6:0], 1'b0};

  wire ro_sensor_en, waster_en, tdc_en_sel, tdc_en;
  assign ro_sensor_en = ui_in[0];
  assign tdc_en = ui_in[1];
  assign tdc_en_sel = ui_in[2];
  assign waster_en = ui_in[3];

  wire [7:0] sensor_reading;
  ro_sensor ro_sensor_ (
      .en_i(ro_sensor_en),
      .rst_n_i(rst_n),
      .counter_o(sensor_reading)
  );

  tdc tdc_ (
      .clk(clk),
      .rst_n(rst_n),
      .delay_en_i(uio_in[7]),
      .en_i(tdc_en_sel ? tdc_en : waster_en),
      .done(uio_out[6]),
      .hamming_weight(uio_out[5:0])
  );

  (* keep = "true" *) waster_array_sel wasters_1 (
      .clk  (clk),
      .rst_n(rst_n),
      .en_i (waster_en),
      .sel_i(ui_in[7] ? 3'b111 : ui_in[6:4])
  );

  (* keep = "true" *) waster_array_sel wasters_2 (
      .clk  (clk),
      .rst_n(rst_n),
      .en_i (ui_in[7] & waster_en),
      .sel_i(ui_in[6:4])
  );

  reg [7:0] sensor_reading_sync;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) sensor_reading_sync <= 0;
    else sensor_reading_sync <= sensor_reading;
  end

  assign uo_out = sensor_reading_sync;

endmodule
