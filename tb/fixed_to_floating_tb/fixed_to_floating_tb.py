"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for fixed_to_floating, signed fixed point to IEEE-754
--   single precision.
--
--   The input is driven as its raw W = INT_BITS + FRAC_BITS bit integer n,
--   whose value is n * 2**-FRAC_BITS. The expected result is numpy's float32
--   conversion of that value, which rounds to nearest even. Every
--   configuration keeps W <= 53, so the value is exact as a float64 first and
--   only the float32 conversion rounds.
--
--   The DUT is fully pipelined, so values stream one per clock and the
--   result for a value is read PIPELINE_DEPTH rising edges after the edge
--   that sampled it.
--
--   Tests
--     test_all_values       : every input, for configurations up to 16 bits
--     test_boundary_values  : zero, +/-1 LSB, the extremes, and values either
--                             side of each rounding boundary
--     test_random_values    : seeded random magnitudes of every length
--     test_reset            : output is zero in reset and restarts cleanly
-------------------------------------------------------------------------------
"""

import random
from pathlib import Path

import numpy as np

import pytest
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from cocotb_tools.runner import get_runner

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

PIPELINE_DEPTH  = 3            # registers from a_i to c_o
CLOCK_PERIOD_NS = 10
EXHAUSTIVE_MAX  = 16           # widths up to this are tested exhaustively
RANDOM_VALUES   = 20_000

# (INT_BITS, FRAC_BITS) configurations run by the pytest runner
CONFIGS = [
    (4, 4),     # the original configuration, exhaustive
    (0, 12),    # no integer bits, exhaustive
    (1, 15),    # Q1.15, exhaustive
    (16, 16),   # 32 bits, needs rounding
    (32, 0),    # 32 bit integers
    (24, 24),   # 48 bits
    (8, 40),    # 48 bits of mostly fraction
]

# ---------------------------------------------------------------------------
# Reference model
# ---------------------------------------------------------------------------

class Config:
    """Generics of the DUT under test."""

    def __init__(self, dut):
        self.int_bits  = int(dut.INT_BITS.value)
        self.frac_bits = int(dut.FRAC_BITS.value)
        self.width     = self.int_bits + self.frac_bits
        self.min       = -(1 << (self.width - 1))
        self.max       = (1 << (self.width - 1)) - 1


def expected_bits(config, values):
    """float32 bit patterns of n * 2**-FRAC_BITS for each raw integer n."""
    exact = np.asarray(values, dtype=np.float64) * 2.0 ** -config.frac_bits
    return exact.astype(np.float32).view(np.uint32)


def describe(bits):
    return f"0x{bits:08X} ({np.uint32(bits).view(np.float32)!r})"

# ---------------------------------------------------------------------------
# Driver and checker
# ---------------------------------------------------------------------------

async def initialise(dut):
    """Start the clock and hold reset for a few cycles."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_NS, unit="ns").start())
    dut.srst_i.value = 1
    dut.a_i.value    = 0
    await ClockCycles(dut.clk_i, 4)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


def raw(config, n):
    """Two's complement bit pattern of n in W bits."""
    return n & ((1 << config.width) - 1)


async def stream(dut, config, values):
    """
    Drive one value per clock on the falling edge and sample c_o after every
    rising edge. Returns the result for each value, in order.
    """
    outputs = []
    for i in range(len(values) + PIPELINE_DEPTH):
        await FallingEdge(dut.clk_i)
        dut.a_i.value = raw(config, values[i]) if i < len(values) else 0
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        outputs.append(int(dut.c_o.value))
    # the value sampled on edge i reaches c_o on edge i + PIPELINE_DEPTH - 1
    return outputs[PIPELINE_DEPTH - 1 : PIPELINE_DEPTH - 1 + len(values)]


async def check_values(dut, config, name, values):
    """Stream the values through the DUT and require a bit-exact match."""
    got      = await stream(dut, config, values)
    expected = expected_bits(config, values)

    failures = [(n, g, int(e)) for n, g, e in zip(values, got, expected) if g != int(e)]
    for n, g, e in failures[:10]:
        value = n * 2.0 ** -config.frac_bits
        dut._log.error(f"input {n} ({value!r}): got {describe(g)}, expected {describe(e)}")
    dut._log.info(
        f"Q{config.int_bits}.{config.frac_bits} {name}: "
        f"{len(values) - len(failures)}/{len(values)} bit-exact"
    )
    assert not failures, f"{name}: {len(failures)} of {len(values)} results were not bit-exact"

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_all_values(dut):
    """Every input value, when the input is at most EXHAUSTIVE_MAX bits."""
    config = Config(dut)
    await initialise(dut)
    if config.width > EXHAUSTIVE_MAX:
        dut._log.info(f"{config.width} bit input, covered by the boundary and random tests")
        return
    await check_values(dut, config, "all values", list(range(config.min, config.max + 1)))


@cocotb.test()
async def test_boundary_values(dut):
    """
    Zero, +/-1 LSB, the extremes, powers of two, and for inputs wider than
    24 bits the values either side of each rounding boundary: exact ties
    that round to even both ways, and all ones that carry into the exponent.
    """
    config = Config(dut)
    await initialise(dut)

    values = {0, 1, -1, config.min, config.max, config.min + 1}
    for bit in range(config.width - 1):
        values.update({1 << bit, -(1 << bit), (1 << bit) - 1, -(1 << bit) + 1})

    patterns = [(1 << 24) - 1, 1 << 24, (1 << 24) + 1, (1 << 24) + 2, (1 << 24) + 3,
                (1 << 25) - 1, (1 << 25) - 2, (1 << 25) - 3, (1 << 25) + 2]
    for pattern in patterns:
        shift = 0
        while (pattern << shift) <= config.max:
            values.update({pattern << shift, -(pattern << shift)})
            values.add((pattern << shift) | ((1 << shift) - 1) if shift else pattern)
            shift += 1

    values = sorted(v for v in values if config.min <= v <= config.max)
    await check_values(dut, config, "boundary values", values)


@cocotb.test()
async def test_random_values(dut):
    """Random signs and magnitudes, with the magnitude length itself random."""
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(config.width * 1000 + config.frac_bits)
    values = []
    for _ in range(RANDOM_VALUES):
        magnitude = rng.getrandbits(rng.randint(1, config.width - 1)) if config.width > 1 else 0
        value = -magnitude if rng.getrandbits(1) else magnitude
        values.append(min(max(value, config.min), config.max))
    await check_values(dut, config, "random values", values)


@cocotb.test()
async def test_reset(dut):
    """c_o is zero while srst_i is high, and conversion restarts cleanly."""
    config = Config(dut)
    await initialise(dut)
    one = 1 << config.frac_bits if config.int_bits > 1 else 1
    await check_values(dut, config, "before reset", [one] * 5)

    await FallingEdge(dut.clk_i)
    dut.a_i.value = raw(config, config.min)
    dut.srst_i.value = 1
    for _ in range(PIPELINE_DEPTH + 2):
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        assert int(dut.c_o.value) == 0, f"c_o was 0x{int(dut.c_o.value):08X} in reset"
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0

    await check_values(dut, config, "after reset", [config.min, -one, one, config.max])

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/fixed_to_floating_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
@pytest.mark.parametrize("int_bits, frac_bits", CONFIGS, ids=lambda c: str(c))
def test_fixed_to_floating_runner(int_bits, frac_bits):
    """Build fixed_to_floating with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")
    build_dir = BUILD_DIR / f"q{int_bits}_{frac_bits}"

    runner.build(
        sources=[SRC_DIR / "floating_point" / "fixed_to_floating.vhd"],
        hdl_toplevel="fixed_to_floating",
        build_args=["--std=2008"],
        build_dir=build_dir,
        parameters={"INT_BITS": int_bits, "FRAC_BITS": frac_bits},
    )

    runner.test(
        hdl_toplevel="fixed_to_floating",
        test_module="fixed_to_floating_tb",
        test_dir=build_dir,
        parameters={"INT_BITS": int_bits, "FRAC_BITS": frac_bits},
        test_args=["--wave=wave.vcd"],
    )
