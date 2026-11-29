"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for atan2_cordic, the pipelined CORDIC atan2.
--
--   Every output is checked two ways:
--     * bit-exactly against atan2_cordic_model.py, which repeats the RTL
--       integer arithmetic with unbounded integers, so an overflow of the
--       RTL's x/y registers shows up as a mismatch
--     * against math.atan2, within accuracy_bound, so a mistake shared by
--       the RTL and the model is still caught
--
--   Inputs stream one per clock (or with gaps on vld_i). Outputs are
--   collected whenever vld_o is high and must arrive exactly
--   ITERATIONS + 2 clocks after their input.
--
--   Tests
--     test_theta_values      : the rotation table matches atan(2**-i) / pi
--     test_directed          : axes, diagonals, every octant, the most
--                              negative input, tiny vectors and (0, 0)
--     test_random_full_scale : uniformly random inputs over the full range
--     test_random_magnitudes : random angles at log-uniform magnitudes
--     test_valid_gaps        : random gaps on vld_i with junk inputs between
--     test_reset             : vld_o stays low in reset, and restarts cleanly
-------------------------------------------------------------------------------
"""

import math
import random
from pathlib import Path

import pytest
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from cocotb_tools.runner import get_runner

from atan2_cordic_model import (
    accuracy_bound,
    angle_error,
    atan2_cordic_model,
    ideal_table,
    xy_width,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CLOCK_PERIOD_NS = 10
RANDOM_VECTORS  = 10_000

# (ITERATIONS, INPUT_DATA_W, OUTPUT_DATA_W) configurations run by the runner
CONFIGS = [
    (16, 16, 32),   # the defaults
    (12, 12, 24),
    (24, 24, 32),
    (1, 8, 12),     # a single rotation, the smallest pipeline
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class Config:
    """Generics of the DUT, and its rotation table read back from the RTL."""

    def __init__(self, dut):
        self.iterations   = int(dut.ITERATIONS.value)
        self.input_width  = int(dut.INPUT_DATA_W.value)
        self.output_width = int(dut.OUTPUT_DATA_W.value)
        self.latency      = self.iterations + 2
        self.min          = -(1 << (self.input_width - 1))
        self.max          = (1 << (self.input_width - 1)) - 1
        self.table        = [dut.theta_table[i].value.to_signed() for i in range(self.iterations)]


async def initialise(dut):
    """Start the clock and hold reset for a few cycles."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_NS, unit="ns").start())
    dut.srst_i.value = 1
    dut.real_i.value = 0
    dut.imag_i.value = 0
    dut.vld_i.value  = 0
    await ClockCycles(dut.clk_i, 4)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


async def stream(dut, config, vectors, gaps=None, junk=None):
    """
    Drive the vectors on falling edges, with gaps[k] idle clocks before
    vector k, and collect phase_o whenever vld_o is high. Returns
    (phases, latencies), the latency of each output in clocks.
    """
    gaps = gaps or [0] * len(vectors)
    schedule = []
    for (re, im), gap in zip(vectors, gaps):
        schedule += [None] * gap + [(re, im)]
    schedule += [None] * (config.latency + 2)

    phases, latencies, sampled_at = [], [], []
    for edge, item in enumerate(schedule):
        await FallingEdge(dut.clk_i)
        if item is None:
            re, im = junk() if junk else (0, 0)
            dut.vld_i.value = 0
        else:
            re, im = item
            dut.vld_i.value = 1
            sampled_at.append(edge)
        dut.real_i.value = re
        dut.imag_i.value = im
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if dut.vld_o.value == 1:
            phases.append(dut.phase_o.value.to_signed())
            # an input sampled on edge k is registered config.latency times
            latencies.append(edge - sampled_at[len(phases) - 1] + 1)
    return phases, latencies


async def check_vectors(dut, config, name, vectors, gaps=None, junk=None):
    """Stream the vectors and check each phase bit-exactly and for accuracy."""
    phases, latencies = await stream(dut, config, vectors, gaps, junk)
    assert len(phases) == len(vectors), f"{name}: {len(vectors)} inputs gave {len(phases)} outputs"
    assert set(latencies) == {config.latency}, f"{name}: latencies {sorted(set(latencies))}, expected {config.latency}"

    xy_limit = 1 << (xy_width(config.iterations, config.input_width) - 1)
    mismatches, inaccurate, worst = [], [], 0.0
    for (re, im), got in zip(vectors, phases):
        expected, peak = atan2_cordic_model(re, im, config.table, config.input_width, config.output_width)
        assert peak < xy_limit, f"model x/y reached {peak} for ({re}, {im}), more than the RTL holds"
        if got != expected:
            mismatches.append((re, im, got, expected))
        if (re, im) != (0, 0):
            error = abs(angle_error(got, re, im, config.output_width))
            worst = max(worst, error)
            if error > accuracy_bound(re, im, config.iterations, config.output_width):
                inaccurate.append((re, im, got, error))

    for re, im, got, expected in mismatches[:10]:
        dut._log.error(f"atan2({im}, {re}): got {got}, model {expected}")
    for re, im, got, error in inaccurate[:10]:
        dut._log.error(f"atan2({im}, {re}): got {got}, error {math.degrees(error):.4f} deg")
    dut._log.info(
        f"{name}: {len(vectors) - len(mismatches)}/{len(vectors)} bit-exact, "
        f"worst error {math.degrees(worst):.5f} deg"
    )
    assert not mismatches, f"{name}: {len(mismatches)} outputs differ from the model"
    assert not inaccurate, f"{name}: {len(inaccurate)} outputs outside the accuracy bound"

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_theta_values(dut):
    """Each rotation angle is atan(2**-i) / pi to within one phase LSB."""
    config = Config(dut)
    for i, (got, ideal) in enumerate(zip(config.table, ideal_table(config.iterations, config.output_width))):
        dut._log.info(f"theta[{i}] = {got}, ideal {ideal}")
        assert abs(got - ideal) <= 1, f"theta[{i}] is {got}, expected {ideal}"


@cocotb.test()
async def test_directed(dut):
    """Axes, diagonals and each octant at several magnitudes, plus the extremes."""
    config = Config(dut)
    await initialise(dut)

    vectors = [(0, 0), (config.min, 0), (config.min, config.min), (0, config.min),
               (config.min, config.max), (config.max, config.min), (config.min, -1),
               (config.min, 1), (-1, 0), (1, 0), (0, 1), (0, -1)]
    for magnitude in (1, 3, 1000 % config.max + 1, config.max // 2, config.max):
        for degrees in range(0, 360, 15):
            angle = math.radians(degrees)
            vectors.append((round(magnitude * math.cos(angle)), round(magnitude * math.sin(angle))))
        for re, im in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            vectors.append((re * magnitude, im * magnitude))
    vectors = [(min(max(re, config.min), config.max), min(max(im, config.min), config.max))
               for re, im in vectors]
    await check_vectors(dut, config, "directed", vectors)


@cocotb.test()
async def test_random_full_scale(dut):
    """Uniformly random real and imaginary parts over the full input range."""
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(1)
    vectors = [(rng.randint(config.min, config.max), rng.randint(config.min, config.max))
               for _ in range(RANDOM_VECTORS)]
    await check_vectors(dut, config, "random full scale", vectors)


@cocotb.test()
async def test_random_magnitudes(dut):
    """Random angles at magnitudes from 1 LSB to full scale, log-uniformly."""
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(2)
    vectors = []
    for _ in range(RANDOM_VECTORS):
        magnitude = 2 ** rng.uniform(0, config.input_width - 1)
        angle = rng.uniform(-math.pi, math.pi)
        re = min(max(round(magnitude * math.cos(angle)), config.min), config.max)
        im = min(max(round(magnitude * math.sin(angle)), config.min), config.max)
        vectors.append((re, im))
    await check_vectors(dut, config, "random magnitudes", vectors)


@cocotb.test()
async def test_valid_gaps(dut):
    """Gaps of 0 to 3 clocks between inputs, with random junk driven while vld_i is low."""
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(3)
    vectors = [(rng.randint(config.min, config.max), rng.randint(config.min, config.max))
               for _ in range(2000)]
    gaps = [rng.randint(0, 3) for _ in vectors]
    junk = lambda: (rng.randint(config.min, config.max), rng.randint(config.min, config.max))
    await check_vectors(dut, config, "valid gaps", vectors, gaps, junk)


@cocotb.test()
async def test_reset(dut):
    """vld_o stays low through reset even with the pipeline full, then restarts."""
    config = Config(dut)
    await initialise(dut)

    await FallingEdge(dut.clk_i)
    dut.real_i.value = config.max
    dut.imag_i.value = config.max
    dut.vld_i.value  = 1
    await ClockCycles(dut.clk_i, config.latency // 2 + 1)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 1
    for _ in range(config.latency + 2):
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        assert dut.vld_o.value == 0, "vld_o went high during reset"
        assert dut.phase_o.value.to_signed() == 0, "phase_o is not zero in reset"
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0
    dut.vld_i.value  = 0
    for _ in range(config.latency + 2):
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        assert dut.vld_o.value == 0, "vld_o went high after reset without an input"

    await check_vectors(dut, config, "after reset", [(config.max, 0), (0, config.max), (config.min, 0)])

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/atan2_cordic_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
@pytest.mark.parametrize("iterations, input_width, output_width", CONFIGS,
                         ids=lambda c: str(c))
def test_atan2_cordic_runner(iterations, input_width, output_width):
    """Build atan2_cordic with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")
    build_dir = BUILD_DIR / f"it{iterations}_in{input_width}_out{output_width}"
    parameters = {
        "ITERATIONS": iterations,
        "INPUT_DATA_W": input_width,
        "OUTPUT_DATA_W": output_width,
    }

    runner.build(
        sources=[SRC_DIR / "dsp" / "math_utils_pkg.vhd"],
        hdl_library="vhdl_common",
        build_args=["--std=2008"],
        build_dir=build_dir,
    )

    runner.build(
        sources=[SRC_DIR / "dsp" / "atan2_cordic.vhd"],
        hdl_toplevel="atan2_cordic",
        build_args=["--std=2008"],
        build_dir=build_dir,
        parameters=parameters,
    )

    runner.test(
        hdl_toplevel="atan2_cordic",
        test_module="atan2_cordic_tb",
        test_dir=build_dir,
        parameters=parameters,
        test_args=["--wave=wave.vcd", "--dump-arrays"],
    )
