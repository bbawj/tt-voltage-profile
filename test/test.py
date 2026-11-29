# SPDX-FileCopyrightText: © 2026 Brendan Ang
# SPDX-License-Identifier: Apache-2.0

import math
import os
import re
from pathlib import Path

import cocotb
from cocotb.clock import Clock, Timer
from cocotb.triggers import RisingEdge, ClockCycles

GATES = os.environ.get("GATES") == "yes"
TIMING = os.environ.get("TIMING") == "yes"

TDC_EN = 1 << 1
TDC_EN_SEL = 1 << 2
WASTER_EN = 1 << 3

# Cocotb can't read params from the flattened gate-level netlist (parameters
# don't survive synthesis, and every test here only runs in GATES=yes mode), so
# derive it from src/tdc.sv's declaration instead of re-hardcoding the stage
# count here and risking the two drifting apart.
_TDC_V = Path(__file__).parent.parent / "src" / "tdc.sv"
_m = re.search(r"localparam\s+integer\s+N\s*=\s*(\d+)", _TDC_V.read_text())
assert _m, "could not find TDC_STAGES default in src/tdc.sv"
TDC_STAGES = int(_m.group(1))
CW = math.ceil(math.log2(TDC_STAGES + 1))  # matches tdc.sv's $clog2(N+1)

# project.v hardwires `.hamming_weight(uio_out[5:0])` - a fixed 6-bit connection -
# regardless of TDC_STAGES. That's only correct while CW == 6 (true for the
# current default of 50, since $clog2(51) == 6). If TDC_STAGES ever changes to a
# value where this no longer holds, project.v's port wiring needs to change too.
assert CW == 6, (
    f"TDC_STAGES={TDC_STAGES} gives CW={CW}, but src/project.v hardwires "
    f"hamming_weight to uio_out[5:0] (6 bits) - update that port connection's "
    f"width before changing TDC_STAGES"
)
HAMMING_WEIGHT_MASK = (1 << CW) - 1


class TB:
    def __init__(self, dut):
        self.dut = dut
        clock = Clock(dut.clk, 25, unit="ns")
        cocotb.start_soon(clock.start())

    async def reset(self):
        self.dut._log.info("Reset")
        self.dut.ena.value = 1
        self.dut.ui_in.value = 0
        self.dut.uio_in.value = 0
        self.dut.rst_n.value = 0
        await RisingEdge(self.dut.clk)

        self.dut.rst_n.value = 1
        await RisingEdge(self.dut.clk)
        self.dut.rst_n.value = 0
        await RisingEdge(self.dut.clk)
        self.dut.rst_n.value = 1
        await RisingEdge(self.dut.clk)


@cocotb.test(skip=not GATES)
async def test_counter_increments(dut):
    tb = TB(dut)
    await tb.reset()
    dut.ui_in.value = 1
    await ClockCycles(dut.clk, 4)
    assert dut.uo_out.value.to_unsigned() > 0
    await tb.reset()
    dut.ui_in.value = 1
    await ClockCycles(dut.clk, 4)
    assert dut.uo_out.value.to_unsigned() > 0


@cocotb.test(skip=not GATES)
async def test_ro_sensor_disable_freezes_counter(dut):
    """Disabling ro_sensor_en (ui_in[0]) forces ro_sensor.sv's ring feedback
    low (`sig = en_i ? out_N[STAGES-1] : 0`), stopping it from toggling
    further. counter_o - and uo_out, synced one clock behind it - should
    then hold steady rather than keep incrementing.
    """
    tb = TB(dut)
    await tb.reset()

    dut.ui_in.value = 1  # ro_sensor_en
    await ClockCycles(dut.clk, 8)
    assert dut.uo_out.value.to_unsigned() > 0, "sensor should have counted while enabled"

    dut.ui_in.value = 0
    await ClockCycles(dut.clk, 2)  # let sensor_reading_sync settle post-disable
    frozen = dut.uo_out.value.to_unsigned()
    await ClockCycles(dut.clk, 8)
    assert dut.uo_out.value.to_unsigned() == frozen, (
        f"uo_out should stay frozen at {frozen} once ro_sensor_en is deasserted"
    )


@cocotb.test(skip=not GATES)
async def test_ro_sensor_counter_wraps(dut):
    """counter_o (src/ro_sensor.sv) is an 8-bit free-running counter clocked
    by the ring oscillator's own edge. Given enough time it should wrap past
    255 back down to a smaller value rather than saturating or corrupting,
    confirming the 8-bit width is respected end-to-end through uo_out.
    """
    tb = TB(dut)
    await tb.reset()

    dut.ui_in.value = 1  # ro_sensor_en
    prev = dut.uo_out.value.to_unsigned()
    saw_wrap = False
    for _ in range(2000):
        await RisingEdge(dut.clk)
        cur = dut.uo_out.value.to_unsigned()
        if cur < prev:
            saw_wrap = True
            break
        prev = cur
    assert saw_wrap, "expected the 8-bit counter to wrap around at least once"


@cocotb.test(skip=not GATES)
async def test_ro_sensor_reset_clears_counter_midcount(dut):
    """Asserting rst_n mid-count should clear ro_sensor's counter_o
    immediately (it's an async reset: `posedge out_N[STAGES-1] or negedge
    rst_n_i`), not just when reset happens to coincide with tb.reset()'s own
    startup sequence.
    """
    tb = TB(dut)
    await tb.reset()

    dut.ui_in.value = 1  # ro_sensor_en
    await ClockCycles(dut.clk, 8)
    assert dut.uo_out.value.to_unsigned() > 0, "sensor should have counted before reset"

    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 2)  # let sensor_reading_sync's own reset propagate too
    assert dut.uo_out.value.to_unsigned() == 0, "uo_out should clear to 0 while rst_n is held low"
    dut.rst_n.value = 1


async def _toggle_mask(bus, n=50, step_ps=20):
    """Sample an unclocked bus over time; return a bitmask of every bit that changed.

    Only meaningful with real gate delays (GL + SDF timing); a zero-delay RTL
    sim can't resolve the ROs' combinational feedback loops.
    """
    mask = 0
    for _ in range(n):
        await Timer(step_ps, "ps")
        next = bus.value.to_unsigned()
        mask |= 0xFFFF ^ next
    return mask


@cocotb.test(skip=not (GATES and TIMING))
async def test_waster_oscillates(dut):
    tb = TB(dut)
    await tb.reset()

    dut.ui_in.value = WASTER_EN

    for sel in range(16):
        await RisingEdge(dut.clk)
        dut.ui_in.value = WASTER_EN | (sel << 4)
        await RisingEdge(dut.clk)
        # 1 additional clock cycle latency from synchronous enable
        await RisingEdge(dut.clk)
        mask = await _toggle_mask(dut.waster_tap)
        assert mask == ((1 << (sel + 1)) - 1), (
            f"sel_i={sel}: expected only bit {sel} to toggle, got mask {mask:#06x}"
        )


@cocotb.test(skip=not GATES)
async def test_tdc_counter(dut):
    tb = TB(dut)
    await tb.reset()

    assert dut.uio_oe.value.to_unsigned() == 0b0111_1111, (
        "uio_oe should match project.v's hardwired assign uio_oe = 8'b01111111"
    )

    dut.ui_in.value = WASTER_EN
    await ClockCycles(dut.clk, 32)
    assert dut.uio_out.value.to_unsigned() > 0, "waster_en should trigger TDC"

    dut.ui_in.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert dut.uio_out.value != 0, "Input reset to 0 should not affect TDC count"

    dut.ui_in.value = TDC_EN | TDC_EN_SEL
    await ClockCycles(dut.clk, 32)
    assert dut.uio_out.value.to_unsigned(
    ) > 0, "TDC sel should have triggered another count"


@cocotb.test(skip=not (GATES and TIMING))
async def test_tdc_delay_element(dut):
    """delay_en_i (uio_in[7]) routes the carry chain's rising edge through an
    extra dlyb_2 delay buffer (src/delay.sv), so it starts propagating down
    the chain later. Sampled one clock period later, a later-starting edge
    has reached fewer taps, so the hamming weight should be lower with the
    delay element enabled. Only meaningful with real gate delays (GL +
    SDF timing), same as test_waster_oscillates.

    TDC_STAGES (src/project.v) is capped at 50 taps rather than running the
    chain out to 64: nominal-corner sim puts the per-stage delay at ~0.8 ns
    with a Hamming weight around ~28, and a 64-tap chain would push cell
    utilization past 80%, so 50 is kept for placement margin.
    """
    tb = TB(dut)
    await tb.reset()

    async def run_tdc(delay_en):
        dut.uio_in.value = (1 << 7) if delay_en else 0
        dut.ui_in.value = 0
        await RisingEdge(dut.clk)
        dut.ui_in.value = TDC_EN | TDC_EN_SEL
        # TDC_STAGES taps to shift out serially, plus margin for the TDC to settle.
        await ClockCycles(dut.clk, TDC_STAGES + 20)
        weight = dut.uio_out.value.to_unsigned() & HAMMING_WEIGHT_MASK
        dut.ui_in.value = 0
        await ClockCycles(dut.clk, 2)
        return weight

    weight_no_delay = await run_tdc(delay_en=False)
    weight_with_delay = await run_tdc(delay_en=True)

    assert 0 < weight_with_delay < weight_no_delay < TDC_STAGES, (
        f"enabling delay_en_i should shift the edge later and reduce the "
        f"hamming weight sampled next cycle: no-delay={weight_no_delay}, "
        f"with-delay={weight_with_delay}"
    )


@cocotb.test()
async def test_tdc_done(dut):
    """tdc_'s `done` output is wired out to uio_out[6] in project.v, so it's
    checked here straight off the pin (bit 0x40 of uio_out) rather than via
    the tb.v hierarchical tap - this now runs in RTL sim too, not just GATES.
    """
    tb = TB(dut)
    await tb.reset()

    dut.ui_in.value = 0
    await RisingEdge(dut.clk)
    dut.ui_in.value = TDC_EN | TDC_EN_SEL
    await RisingEdge(dut.clk)

    for _ in range(TDC_STAGES - 1):
        assert (dut.uio_out.value.to_unsigned() &
                0x40) == 0, "done should stay low during the counting window"
        await RisingEdge(dut.clk)

    await ClockCycles(dut.clk, 5)
    assert (dut.uio_out.value.to_unsigned() & 0x40) != 0, (
        f"done should assert once the counter reaches TDC_STAGES={TDC_STAGES}"
    )


@cocotb.test()
async def test_tdc_retrigger_restarts_count(dut):
    """Retriggering en_i mid-count (a second rising edge before the first count
    finishes) should restart cleanly: tdc.sv's `pulse` branch unconditionally
    resets counter/hamming_weight/done regardless of the prior count's state.
    `done` is read straight off uio_out[6] (project.v), same as test_tdc_done.
    """
    tb = TB(dut)
    await tb.reset()

    dut.ui_in.value = 0
    await RisingEdge(dut.clk)
    dut.ui_in.value = TDC_EN | TDC_EN_SEL
    await ClockCycles(dut.clk, TDC_STAGES // 4)
    assert (dut.uio_out.value.to_unsigned() &
            0x40) == 0, "should still be counting, not done yet"

    # Retrigger: drop en_i low for one cycle, then raise it again.
    dut.ui_in.value = 0
    await RisingEdge(dut.clk)
    dut.ui_in.value = TDC_EN | TDC_EN_SEL
    await RisingEdge(dut.clk)

    assert (dut.uio_out.value.to_unsigned() & 0x40) == 0, (
        "retrigger should restart the count, not finish early"
    )


@cocotb.test()
async def test_tdc_retrigger_after_done(dut):
    """Retriggering en_i after a count has already completed (done=1) should
    re-arm cleanly from the completed state: tdc.sv's `pulse` branch clears
    done unconditionally, not just while still mid-count like
    test_tdc_retrigger_restarts_count checks.
    """
    tb = TB(dut)
    await tb.reset()

    dut.ui_in.value = 0
    await RisingEdge(dut.clk)
    dut.ui_in.value = TDC_EN | TDC_EN_SEL
    await ClockCycles(dut.clk, TDC_STAGES + 5)
    assert (dut.uio_out.value.to_unsigned() & 0x40) != 0, (
        "done should have asserted after the first full count"
    )

    # Retrigger from the completed state: drop en_i low for one cycle, then
    # raise it again.
    dut.ui_in.value = 0
    await RisingEdge(dut.clk)
    dut.ui_in.value = TDC_EN | TDC_EN_SEL
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    assert (dut.uio_out.value.to_unsigned() & 0x40) == 0, (
        "retrigger from the completed state should clear done, not leave it stuck high"
    )

    for _ in range(TDC_STAGES - 1):
        assert (dut.uio_out.value.to_unsigned() &
                0x40) == 0, "done should stay low during the second counting window"
        await RisingEdge(dut.clk)

    await ClockCycles(dut.clk, 5)
    assert (dut.uio_out.value.to_unsigned() & 0x40) != 0, (
        "done should reassert once the second count reaches TDC_STAGES"
    )


@cocotb.test(skip=not GATES)
async def test_wasters_2_enable_gating(dut):
    """wasters_2's registered enable (en[0], tapped as wasters_2_en in tb.v,
    one clock behind en_i) should equal ui_in[7] & waster_en, matching
    project.v's hardwired gating. Checked in isolation here since wasters_1's
    sel_i mux (ui_in[7] ? 3'b111 : ui_in[6:4]) forces group 1 fully on
    whenever ui_in[7]=1, so group 2 can never be exercised alone through the
    chip's external pins / the combined test_waster_oscillates toggle-mask
    check.
    """
    tb = TB(dut)
    await tb.reset()

    for bit7 in (0, 1):
        for waster_en_bit in (0, 1):
            dut.ui_in.value = (bit7 << 7) | (waster_en_bit << 3)
            await RisingEdge(dut.clk)
            # 1 cycle latency from synchronous enable
            await RisingEdge(dut.clk)
            expected = bit7 & waster_en_bit
            assert dut.wasters_2_en.value == expected, (
                f"ui_in[7]={bit7}, waster_en={waster_en_bit}: "
                f"expected wasters_2_en={expected}, got {dut.wasters_2_en.value}"
            )
