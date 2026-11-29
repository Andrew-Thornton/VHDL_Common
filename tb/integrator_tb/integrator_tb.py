"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for integrator and integrator_stage, the integrator
--   section of the CIC filter.
--
--   The model is N cascaded running sums of the valid inputs, each wrapped to
--   the accumulator width as the RTL does. integrator_stage is a single stage
--   with equal input and output widths. Inputs are full scale, so the
--   accumulators wrap many times during each test.
--
--   Tests
--     test_impulse      : a full scale impulse, the N-th order ramp it gives
--     test_random_noise : random full scale samples with gaps on a_vld_i
--     test_reset        : reset mid-stream clears every stage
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
NOISE_SAMPLES   = 3000

# (toplevel, generics) run by the pytest runner
CONFIGS = [
    ("integrator_stage", {"DATA_W": 16}),
    ("integrator_stage", {"DATA_W": 5}),
    ("integrator", {"NUMBER_TAPS_N": 1, "INPUT_DATA_W": 16, "OUTPUT_DATA_W": 16}),
    ("integrator", {"NUMBER_TAPS_N": 3, "INPUT_DATA_W": 16, "OUTPUT_DATA_W": 24}),
    ("integrator", {"NUMBER_TAPS_N": 4, "INPUT_DATA_W": 12, "OUTPUT_DATA_W": 28}),
]

# ---------------------------------------------------------------------------
# Model and helpers
# ---------------------------------------------------------------------------

def wrap(value, width):
    """Two's complement wrap of value into width bits."""
    value &= (1 << width) - 1
    return value - (1 << width) if value >> (width - 1) else value


class Config:
    """Generics of the DUT, read for either toplevel."""

    def __init__(self, dut):
        if cocotb.top._name.lower() == "integrator_stage":
            self.stages = 1
            self.input_width = self.output_width = int(dut.DATA_W.value)
        else:
            self.stages       = int(dut.NUMBER_TAPS_N.value)
            self.input_width  = int(dut.INPUT_DATA_W.value)
            self.output_width = int(dut.OUTPUT_DATA_W.value)
        self.min = -(1 << (self.input_width - 1))
        self.max = (1 << (self.input_width - 1)) - 1

    def model(self, samples):
        values = list(samples)
        for _ in range(self.stages):
            total, out = 0, []
            for v in values:
                total = wrap(total + v, self.output_width)
                out.append(total)
            values = out
        return values


async def initialise(dut):
    """Start the clock and hold reset for a few cycles."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_NS, unit="ns").start())
    dut.srst_i.value  = 1
    dut.a_i.value     = 0
    dut.a_vld_i.value = 0
    await ClockCycles(dut.clk_i, 4)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


async def check_stream(dut, config, name, samples, gaps=None, junk=None):
    """
    Drive the samples with gaps[k] idle clocks before sample k, and check
    every valid output against the model and the latency of N clocks.
    """
    gaps = gaps or [0] * len(samples)
    schedule = []
    for sample, gap in zip(samples, gaps):
        schedule += [None] * gap + [sample]
    schedule += [None] * (config.stages + 2)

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
            latencies.append(edge - sampled_at[len(outputs)] + 1)
            outputs.append(dut.b_o.value.to_signed())

    expected = config.model(samples)
    assert len(outputs) == len(expected), f"{name}: {len(samples)} inputs gave {len(outputs)} outputs"
    assert set(latencies) == {config.stages}, f"{name}: latencies {sorted(set(latencies))}"
    mismatches = [(k, g, e) for k, (g, e) in enumerate(zip(outputs, expected)) if g != e]
    for k, g, e in mismatches[:10]:
        dut._log.error(f"{name}: output {k} was {g}, expected {e}")
    dut._log.info(f"{name}: {len(outputs) - len(mismatches)}/{len(outputs)} bit-exact")
    assert not mismatches, f"{name}: {len(mismatches)} outputs differ from the model"

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_impulse(dut):
    """A full scale impulse gives an N-th order ramp, wrapping at the output width."""
    config = Config(dut)
    await initialise(dut)
    await check_stream(dut, config, "impulse", [config.max] + [0] * 200)


@cocotb.test()
async def test_random_noise(dut):
    """Random full scale samples with 0 to 2 idle clocks and junk between them."""
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(1)
    samples = [rng.randint(config.min, config.max) for _ in range(NOISE_SAMPLES)]
    gaps = [rng.choice((0, 0, 1, 2)) for _ in samples]
    await check_stream(dut, config, "random noise", samples, gaps,
                       junk=lambda: rng.randint(config.min, config.max))


@cocotb.test()
async def test_reset(dut):
    """A reset mid-stream clears every accumulator."""
    config = Config(dut)
    await initialise(dut)
    await check_stream(dut, config, "before reset", [config.max] * 50)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 1
    await ClockCycles(dut.clk_i, 2)
    await ReadOnly()
    assert dut.b_vld_o.value == 0, "b_vld_o high in reset"
    assert dut.b_o.value.to_signed() == 0, "b_o not cleared by reset"
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0
    await check_stream(dut, config, "after reset", [config.min] * 50)

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/integrator_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
@pytest.mark.parametrize("toplevel, parameters", CONFIGS,
                         ids=lambda c: c if isinstance(c, str) else "_".join(str(v) for v in c.values()))
def test_integrator_runner(toplevel, parameters):
    """Build the integrator with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")
    build_dir = BUILD_DIR / (toplevel + "_" + "_".join(str(v) for v in parameters.values()))

    runner.build(
        sources=[SRC_DIR / "dsp" / "integrator_stage.vhd"],
        hdl_library="vhdl_common",
        build_args=["--std=2008"],
        build_dir=build_dir,
    )

    runner.build(
        sources=[SRC_DIR / "dsp" / f"{toplevel}.vhd"],
        hdl_toplevel=toplevel,
        build_args=["--std=2008"],
        build_dir=build_dir,
        parameters=parameters,
    )

    runner.test(
        hdl_toplevel=toplevel,
        test_module="integrator_tb",
        test_dir=build_dir,
        parameters=parameters,
        test_args=["--wave=wave.vcd", "--dump-arrays"],
    )
