/*
* Copyright (c) 2026 Brendan Ang
* SPDX-License-Identifier: Apache-2.0
*/

`default_nettype none

(* keep_hierarchy = "yes" *)
module full_adder (
  input  wire a,
  input  wire b,
  input  wire cin,
  output wire sum,
  output wire cout
);

  assign sum  = a ^ b ^ cin;
  assign cout = (a & b) | (cin & (a | b));

endmodule
