"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for raw_decimator.
--
--   The decimator keeps the first valid input after reset and then every
--   DECIMATION_RATE_R-th valid input, so the expected output is simply
--   samples[0::R], each one clock after its input.
--
--   Tests
--     test_continuous : a valid input every clock
--     test_valid_gaps : random gaps on a_vld_i with junk on a_i
--     test_reset      : reset part way through a count restarts the phase
-------------------------------------------------------------------------------
"""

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

CLOCK_PERIOD_NS = 10
LATENCY         = 1
RATES           = [1, 2, 3, 5, 8]
INPUT_DATA_W    = 16

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def initialise(dut):
    """Start the clock and hold reset for a few cycles."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_NS, unit="ns").start())
    dut.srst_i.value  = 1
    dut.a_i.value     = 0
    dut.a_vld_i.value = 0
    await ClockCycles(dut.clk_i, 4)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


async def check_stream(dut, name, samples, gaps=None, junk=None):
    """Drive the samples and check the kept ones and their latency."""
    rate = int(dut.DECIMATION_RATE_R.value)
    gaps = gaps or [0] * len(samples)
    schedule = []
    for sample, gap in zip(samples, gaps):
        schedule += [None] * gap + [sample]
    schedule += [None] * (LATENCY + 2)

    outputs, sampled_at, latencies = [], [], []
    for edge, sample in enumerate(schedule):
        await FallingEdge(dut.clk_i)
        dut.a_vld_i.value = 0 if sample is None else 1
        dut.a_i.value     = (junk() if junk else 0) if sample is None else sample
        if sample is not None:
            sampled_at.append(edge)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if dut.b_vld_o.value == 1:
            latencies.append(edge - sampled_at[len(outputs) * rate] + 1)
            outputs.append(dut.b_o.value.to_signed())

    expected = samples[0::rate]
    assert outputs == expected, f"{name}: kept {outputs[:8]}..., expected {expected[:8]}..."
    assert set(latencies) == {LATENCY}, f"{name}: latencies {sorted(set(latencies))}"
    dut._log.info(f"R={rate} {name}: {len(outputs)} outputs from {len(samples)} inputs")

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_continuous(dut):
    """A counting input with a valid sample every clock."""
    await initialise(dut)
    await check_stream(dut, "continuous", list(range(1000)))


@cocotb.test()
async def test_valid_gaps(dut):
    """0 to 3 idle clocks between valid inputs, with junk driven in the gaps."""
    await initialise(dut)
    rng = random.Random(1)
    limit = 1 << (INPUT_DATA_W - 1)
    samples = [rng.randint(-limit, limit - 1) for _ in range(1000)]
    gaps = [rng.randint(0, 3) for _ in samples]
    await check_stream(dut, "valid gaps", samples, gaps, junk=lambda: rng.randint(-limit, limit - 1))


@cocotb.test()
async def test_reset(dut):
    """Reset with the count part way through, then the first new input is kept."""
    await initialise(dut)
    rate = int(dut.DECIMATION_RATE_R.value)
    await check_stream(dut, "before reset", list(range(rate + 1)))
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 1
    await ClockCycles(dut.clk_i, 2)
    await ReadOnly()
    assert dut.b_vld_o.value == 0, "b_vld_o high in reset"
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0
    await check_stream(dut, "after reset", list(range(100, 100 + 4 * rate)))

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/raw_decimator_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
@pytest.mark.parametrize("rate", RATES, ids=lambda r: f"r{r}")
def test_raw_decimator_runner(rate):
    """Build raw_decimator with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")
    build_dir = BUILD_DIR / f"r{rate}"
    parameters = {"DECIMATION_RATE_R": rate, "INPUT_DATA_W": INPUT_DATA_W}

    runner.build(
        sources=[SRC_DIR / "dsp" / "math_utils_pkg.vhd"],
        hdl_library="vhdl_common",
        build_args=["--std=2008"],
        build_dir=build_dir,
    )

    runner.build(
        sources=[SRC_DIR / "dsp" / "raw_decimator.vhd"],
        hdl_toplevel="raw_decimator",
        build_args=["--std=2008"],
        build_dir=build_dir,
        parameters=parameters,
    )

    runner.test(
        hdl_toplevel="raw_decimator",
        test_module="raw_decimator_tb",
        test_dir=build_dir,
        parameters=parameters,
        test_args=["--wave=wave.vcd"],
    )
