"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for complex_mult, the 4 multiplier complex multiplier.
--
--   Every output is compared exactly with Python's integer complex product.
--   Inputs stream one per clock (or with gaps on vld_i); outputs are taken
--   whenever vld_o is high and must arrive exactly PIPELINE_DEPTH clocks
--   after their input.
--
--   Tests
--     test_complex_mult_matrix : every ordered pair of complex values built
--                                from 0, +/-1, 2, 406 and both extremes
--     test_random              : uniformly random full scale inputs
--     test_valid_gaps          : random gaps on vld_i with junk inputs between
--     test_reset               : vld_o clears in reset; the data registers
--                                have no reset, so only vld_o is checked
-------------------------------------------------------------------------------
"""

import itertools
import random
from pathlib import Path

import pytest
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from cocotb_tools.runner import get_runner

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PIPELINE_DEPTH  = 2      # registers from the inputs to the outputs
CLOCK_PERIOD_NS = 10
RANDOM_VECTORS  = 5000
INPUT_WIDTHS    = [16, 8, 25]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def limits(dut):
    width = int(dut.INPUT_DATA_W.value)
    return -(1 << (width - 1)), (1 << (width - 1)) - 1


async def initialise(dut):
    """Start the clock and hold reset for a few cycles."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_NS, unit="ns").start())
    dut.srst_i.value = 1
    for port in (dut.a_real_i, dut.a_imag_i, dut.b_real_i, dut.b_imag_i):
        port.value = 0
    dut.vld_i.value = 0
    await ClockCycles(dut.clk_i, 4)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


def drive(dut, a, b, valid):
    dut.a_real_i.value = a.real
    dut.a_imag_i.value = a.imag
    dut.b_real_i.value = b.real
    dut.b_imag_i.value = b.imag
    dut.vld_i.value    = valid


class Pair:
    """Integer complex operands; Python's complex type would lose precision."""

    def __init__(self, a, b):
        self.a, self.b = a, b

    def product(self):
        (ar, ai), (br, bi) = self.a, self.b
        return ar * br - ai * bi, ar * bi + ai * br


class Value:
    def __init__(self, real, imag):
        self.real, self.imag = real, imag


async def check_pairs(dut, name, pairs, gaps=None, junk=None):
    """Stream the pairs and require exact products at the right latency."""
    gaps = gaps or [0] * len(pairs)
    schedule = []
    for pair, gap in zip(pairs, gaps):
        schedule += [None] * gap + [pair]
    schedule += [None] * (PIPELINE_DEPTH + 2)

    outputs, sampled_at, latencies = [], [], []
    for edge, pair in enumerate(schedule):
        await FallingEdge(dut.clk_i)
        if pair is None:
            a, b = junk() if junk else ((0, 0), (0, 0))
            drive(dut, Value(*a), Value(*b), 0)
        else:
            drive(dut, Value(*pair.a), Value(*pair.b), 1)
            sampled_at.append(edge)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if dut.vld_o.value == 1:
            latencies.append(edge - sampled_at[len(outputs)] + 1)
            outputs.append((dut.c_real_o.value.to_signed(), dut.c_imag_o.value.to_signed()))

    assert len(outputs) == len(pairs), f"{name}: {len(pairs)} inputs gave {len(outputs)} outputs"
    assert set(latencies) == {PIPELINE_DEPTH}, f"{name}: latencies {sorted(set(latencies))}"
    mismatches = [(p, got) for p, got in zip(pairs, outputs) if got != p.product()]
    for p, got in mismatches[:10]:
        dut._log.error(f"{name}: {p.a} * {p.b} gave {got}, expected {p.product()}")
    dut._log.info(f"{name}: {len(pairs) - len(mismatches)}/{len(pairs)} exact")
    assert not mismatches, f"{name}: {len(mismatches)} wrong products"


def random_value(rng, low, high):
    return rng.randint(low, high), rng.randint(low, high)

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_complex_mult_matrix(dut):
    """Every ordered pair of complex values built from a set of edge cases."""
    await initialise(dut)
    low, high = limits(dut)
    parts = sorted({0, 1, -1, 2, min(406, high), high, low})
    values = list(itertools.product(parts, repeat=2))
    pairs = [Pair(a, b) for a, b in itertools.product(values, repeat=2)]
    await check_pairs(dut, "matrix", pairs)


@cocotb.test()
async def test_random(dut):
    """Uniformly random full scale inputs, one per clock."""
    await initialise(dut)
    low, high = limits(dut)
    rng = random.Random(1)
    pairs = [Pair(random_value(rng, low, high), random_value(rng, low, high))
             for _ in range(RANDOM_VECTORS)]
    await check_pairs(dut, "random", pairs)


@cocotb.test()
async def test_valid_gaps(dut):
    """0 to 3 idle clocks between inputs, with junk driven while vld_i is low."""
    await initialise(dut)
    low, high = limits(dut)
    rng = random.Random(2)
    pairs = [Pair(random_value(rng, low, high), random_value(rng, low, high))
             for _ in range(1000)]
    gaps = [rng.randint(0, 3) for _ in pairs]
    junk = lambda: (random_value(rng, low, high), random_value(rng, low, high))
    await check_pairs(dut, "valid gaps", pairs, gaps, junk)


@cocotb.test()
async def test_reset(dut):
    """
    vld_o stays low in reset, even with inputs held valid and the pipeline
    full, and no stale output appears after it. The data registers are not
    reset, so c_real_o and c_imag_o are not checked while vld_o is low.
    """
    await initialise(dut)
    low, high = limits(dut)
    await FallingEdge(dut.clk_i)
    drive(dut, Value(low, low), Value(low, high), 1)
    await ClockCycles(dut.clk_i, PIPELINE_DEPTH + 1)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 1
    for _ in range(PIPELINE_DEPTH + 2):
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        assert dut.vld_o.value == 0, "vld_o high in reset"
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0
    drive(dut, Value(0, 0), Value(0, 0), 0)
    await check_pairs(dut, "after reset", [Pair((3, -4), (5, 6)), Pair((low, low), (low, low))])

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/complex_mult_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
@pytest.mark.parametrize("input_width", INPUT_WIDTHS, ids=lambda w: f"w{w}")
def test_complex_mult_runner(input_width):
    """Build complex_mult with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")
    build_dir = BUILD_DIR / f"w{input_width}"
    parameters = {"INPUT_DATA_W": input_width}

    runner.build(
        sources=[SRC_DIR / "dsp" / "complex_mult.vhd"],
        hdl_toplevel="complex_mult",
        build_args=["--std=2008"],
        build_dir=build_dir,
        parameters=parameters,
    )

    runner.test(
        hdl_toplevel="complex_mult",
        test_module="complex_mult_tb",
        test_dir=build_dir,
        parameters=parameters,
        test_args=["--wave=wave.vcd", "--dump-arrays"],
    )
