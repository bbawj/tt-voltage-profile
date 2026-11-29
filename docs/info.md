## How it works

The project is a design of a 19-stage RO sensor and a 50-stage TDC sensor. Alongside are 16 slices of 32 3-stage RO power wasters.

### Power Wasters

Each power waster slice is enabled by a thermometer coded input. Progressively increasing the input value would progressively start each slice oscillating. The RO themselves "waste" power because of their high switching activity. The RO frequency is given roughly by $'f ≈ 1/(2·N·t_pd)'$ where $'t_pd'$ is the propagation delay through 1 inverter. Based on the SDF annotated gate delays, this calculates to 1/941ps or 1 Ghz. Of course, this is only theoretical, and taping this out is also partly to learn if it works.

### RO Sensor Operation

The final stage of the RO sensor delay chain is used to clock a counter. Hence, if you read the counter value and 1 cycle after, the difference is the number of times the oscillation completed in that cycle. Since the $'t_pd'$ part of the RO frequency is voltage dependent, a drop in voltage caused by the activation of the power wasters should lead to a drop in the observed counter values.

### TDC carry-chain delay line

The TDC (`tdc.sv`) launches a single edge into a 50-stage carry chain (`carry_chain.sv`, sized via `project.v`'s `TDC_STAGES` parameter), built from `gf180mcu_fd_sc_mcu7t5v0__addf_1` full adders with `A=0, B=1` tied to activate the `CI->CO` pass-through arc. The per-tap position the edge reaches when sampled gives the Hamming-weight readout. The chain is capped at 50 taps rather than run out to 64: nominal-corner sim puts the per-stage delay at ~0.8 ns with a Hamming weight around ~28, and a 64-tap chain would push cell utilization past 80%, so 50 is kept for placement margin.

Per-stage `CI->CO` delay, measured post-route via `report_checks` with `set_case_analysis` forcing the conditional arc active (worst corner, `max_ss_125C_3v00`):

| Stage | CI->CO delay (ns) |
|---|---|
| `genblk1[0].fa` | 2.047 |
| `genblk1[1].fa` | 2.011 |
| `genblk1[2].fa` | 1.985 |
| `genblk1[3].fa` | 2.001 |
| `genblk1[4].fa` | 2.062 |

~2.0 ns/stage, consistent with the pre-placement idealized-wireload estimate. Note: without `set_case_analysis`, OpenSTA could not resolve the arc's `when` condition (A/B are driven through resizer-inserted fanout buffers rather than a tie cell directly) and silently excluded it from all setup/hold checking — the chain never appeared in any violation report prior to adding the case analysis, which was a blind spot rather than evidence the chain was fast.

## How to test

Pin functions (per `info.yaml` / `src/project.v`):

| Pin | Name | Function |
|---|---|---|
| `ui[0]` | `RO_SENSOR_EN` | Enables the 19-stage RO voltage sensor |
| `ui[1]` | `TDC_EN` | TDC trigger source, used when `TDC_EN_SEL`=0 |
| `ui[2]` | `TDC_EN_SEL` | Selects the TDC's trigger: 0 = `TDC_EN`, 1 = `WASTER_EN` |
| `ui[3]` | `WASTER_EN` | Enables the power waster arrays (both `wasters_1` and, when `ui[7]`=1, `wasters_2`) |
| `ui[4:6]` | `WASTER_SEL[2:0]` | Thermometer-coded select: how many waster slices in `wasters_1` (and, when `ui[7]`=1, `wasters_2`) are active |
| `ui[7]` | `WASTER_SEL3` | Forces all of `wasters_1` fully on, and additionally gates `wasters_2` on (ANDed with `WASTER_EN`) so it can be exercised independently of `wasters_1` |
| `uo[7:0]` | `RO_COUNT[7:0]` | RO sensor's free-running oscillation counter, registered one clock after the sensor's internal counter |
| `uio[5:0]` | `TDC_COUNT[5:0]` | TDC Hamming-weight readout (output) |
| `uio[6]` | `TDC_DONE` | High once the TDC's count has settled (output) |
| `uio[7]` | `TDC_DELAY_EN` | Input: routes the TDC's launch edge through an extra delay buffer before the carry chain, shifting the sampled tap position later |

Basic sequence:

1. Reset the design (`rst_n` low then high).
2. Set `ui[0]`=1 to start the RO sensor; sample `uo[7:0]` once per cycle — the difference between two consecutive readings is the number of oscillations that cycle. Enabling the waster arrays (below) should reduce this count as rail voltage droops.
3. Set `ui[3]`=1 with `ui[7:4]` set to the desired thermometer-coded select value to activate power wasters and observe the resulting RO count drop.
4. To run the TDC: set `ui[2]`=1 and `ui[1]`=1 (or `ui[2]`=0 and `ui[3]`=1) to trigger it off a rising edge, then watch `uio[6]` (`TDC_DONE`) go high and read the settled Hamming-weight on `uio[5:0]`. Toggle `uio[7]` to compare the delayed vs. undelayed launch edge.

## External hardware

Optional: Oscilloscope to observe the voltage drops on the power rail caused by activation of the wasters
