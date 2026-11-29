"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for float_add, the IEEE-754 single precision adder.
--
--   Every result is compared bit-exactly against numpy float32 addition,
--   which rounds to nearest even and keeps subnormals. The only deliberate
--   difference is NaN: the DUT always returns the canonical quiet NaN
--   0x7FC00000, so every expected NaN is replaced by that pattern.
--
--   The DUT is fully pipelined, so the stimulus streams one (a, b) pair per
--   clock and the result for a pair is read PIPELINE_DEPTH rising edges
--   after the edge that sampled it.
--
--   Tests
--     test_special_value_matrix : every ordered pair of zeros, subnormals,
--                                 normals, tie cases, extremes, Inf and NaN
--     test_random_*             : seeded random pairs aimed at uniform bits,
--                                 close exponents, cancellation, the sticky
--                                 boundary, subnormals and overflow
--     test_reset                : output is zero in reset and the pipeline
--                                 restarts cleanly
-------------------------------------------------------------------------------
"""

import itertools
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

PIPELINE_DEPTH  = 5            # registers from a_i/b_i to c_o
CLOCK_PERIOD_NS = 10
QUIET_NAN       = 0x7FC0_0000
RANDOM_VECTORS  = 10_000       # per random test

# Zeros, subnormals, normals around 1.0 (including ties), extremes, Inf, NaN
SPECIAL_BITS = [
    0x0000_0000, 0x8000_0000,  # +0, -0
    0x0000_0001, 0x8000_0001,  # smallest subnormal
    0x007F_FFFF, 0x807F_FFFF,  # largest subnormal
    0x0080_0000, 0x8080_0000,  # smallest normal
    0x3F80_0000, 0xBF80_0000,  # 1.0
    0x3F80_0001, 0xBF80_0001,  # 1.0 + 1 ulp
    0x3F7F_FFFF,               # 1.0 - 1/2 ulp
    0x3380_0000, 0xB380_0000,  # 2**-24, half an ulp of 1.0 (tie)
    0x33C0_0000,               # 1.5 * 2**-24
    0x4B00_0000,               # 2**23
    0x449A_522B,               # 1234.5678
    0x7F00_0000,               # 2**127
    0x7F7F_FFFF, 0xFF7F_FFFF,  # largest normal
    0x7F80_0000, 0xFF80_0000,  # +Inf, -Inf
    0x7FC0_0000,               # quiet NaN
    0x7F80_0001,               # signalling NaN
    0xFFFF_FFFF,               # negative NaN with full payload
]

# ---------------------------------------------------------------------------
# Reference model
# ---------------------------------------------------------------------------

def expected_sum(a_bits, b_bits):
    """Bit patterns of a + b in float32, with NaN made canonical."""
    a = np.asarray(a_bits, dtype=np.uint32).view(np.float32)
    b = np.asarray(b_bits, dtype=np.uint32).view(np.float32)
    with np.errstate(all="ignore"):
        result = a + b
    bits = result.view(np.uint32).copy()
    bits[np.isnan(result)] = QUIET_NAN
    return bits


def pack(sign, exponent, fraction):
    return (sign << 31) | (exponent << 23) | fraction


def describe(bits):
    value = np.uint32(bits).view(np.float32)
    return f"0x{bits:08X} ({value!r})"

# ---------------------------------------------------------------------------
# Driver and checker
# ---------------------------------------------------------------------------

async def initialise(dut):
    """Start the clock and hold reset for a few cycles."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_NS, unit="ns").start())
    dut.srst_i.value = 1
    dut.a_i.value    = 0
    dut.b_i.value    = 0
    await ClockCycles(dut.clk_i, 4)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


async def stream(dut, pairs):
    """
    Drive one pair per clock on the falling edge and sample c_o after every
    rising edge. Returns the result for each pair, in order.
    """
    outputs = []
    for i in range(len(pairs) + PIPELINE_DEPTH):
        await FallingEdge(dut.clk_i)
        a, b = pairs[i] if i < len(pairs) else (0, 0)
        dut.a_i.value = int(a)
        dut.b_i.value = int(b)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        outputs.append(int(dut.c_o.value))
    # the pair sampled on edge i reaches c_o on edge i + PIPELINE_DEPTH - 1
    return outputs[PIPELINE_DEPTH - 1 : PIPELINE_DEPTH - 1 + len(pairs)]


async def check_pairs(dut, name, pairs):
    """Stream the pairs through the DUT and require a bit-exact match."""
    got      = await stream(dut, pairs)
    expected = expected_sum([a for a, _ in pairs], [b for _, b in pairs])

    failures = [
        (a, b, g, int(e))
        for (a, b), g, e in zip(pairs, got, expected)
        if g != int(e)
    ]
    for a, b, g, e in failures[:10]:
        dut._log.error(f"{describe(a)} + {describe(b)}: got {describe(g)}, expected {describe(e)}")
    dut._log.info(f"{name}: {len(pairs) - len(failures)}/{len(pairs)} bit-exact")
    assert not failures, f"{name}: {len(failures)} of {len(pairs)} results were not bit-exact"

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_special_value_matrix(dut):
    """Every ordered pair of SPECIAL_BITS."""
    await initialise(dut)
    await check_pairs(dut, "special value matrix", list(itertools.product(SPECIAL_BITS, repeat=2)))


@cocotb.test()
async def test_random_uniform_bits(dut):
    """Uniformly random bit patterns, which hit every category of value."""
    await initialise(dut)
    rng = random.Random(1)
    pairs = [(rng.getrandbits(32), rng.getrandbits(32)) for _ in range(RANDOM_VECTORS)]
    await check_pairs(dut, "uniform bits", pairs)


@cocotb.test()
async def test_random_close_exponents(dut):
    """Exponents within 3 of each other, where most rounding happens."""
    await initialise(dut)
    rng = random.Random(2)
    pairs = []
    for _ in range(RANDOM_VECTORS):
        exp_a = rng.randint(1, 254)
        exp_b = min(254, max(1, exp_a + rng.randint(-3, 3)))
        pairs.append((pack(rng.getrandbits(1), exp_a, rng.getrandbits(23)),
                      pack(rng.getrandbits(1), exp_b, rng.getrandbits(23))))
    await check_pairs(dut, "close exponents", pairs)


@cocotb.test()
async def test_random_cancellation(dut):
    """Opposite signs and nearly equal magnitudes, so the sum loses leading bits."""
    await initialise(dut)
    rng = random.Random(3)
    pairs = []
    for _ in range(RANDOM_VECTORS):
        sign  = rng.getrandbits(1)
        exp_a = rng.randint(1, 254)
        frac  = rng.getrandbits(23)
        exp_b = min(254, max(1, exp_a + rng.randint(-1, 1)))
        frac_b = frac ^ rng.getrandbits(rng.randint(1, 23))
        pairs.append((pack(sign, exp_a, frac), pack(sign ^ 1, exp_b, frac_b)))
    await check_pairs(dut, "cancellation", pairs)


@cocotb.test()
async def test_random_sticky_boundary(dut):
    """Exponent differences of 22 to 30, where the smaller operand ends up in sticky."""
    await initialise(dut)
    rng = random.Random(4)
    pairs = []
    for _ in range(RANDOM_VECTORS):
        exp_a = rng.randint(31, 254)
        exp_b = exp_a - rng.randint(22, 30)
        a = pack(rng.getrandbits(1), exp_a, rng.getrandbits(23))
        b = pack(rng.getrandbits(1), exp_b, rng.getrandbits(23))
        pairs.append((a, b) if rng.getrandbits(1) else (b, a))
    await check_pairs(dut, "sticky boundary", pairs)


@cocotb.test()
async def test_random_subnormal(dut):
    """Exponents 0 to 2, so subnormal inputs and outputs and the transitions between them."""
    await initialise(dut)
    rng = random.Random(5)
    pairs = [(pack(rng.getrandbits(1), rng.randint(0, 2), rng.getrandbits(23)),
              pack(rng.getrandbits(1), rng.randint(0, 2), rng.getrandbits(23)))
             for _ in range(RANDOM_VECTORS)]
    await check_pairs(dut, "subnormal", pairs)


@cocotb.test()
async def test_random_overflow(dut):
    """Large exponents with equal signs, so many sums round up to infinity."""
    await initialise(dut)
    rng = random.Random(6)
    pairs = []
    for _ in range(RANDOM_VECTORS):
        sign = rng.getrandbits(1)
        pairs.append((pack(sign, rng.randint(250, 254), rng.getrandbits(23)),
                      pack(sign, rng.randint(250, 254), rng.getrandbits(23))))
    await check_pairs(dut, "overflow", pairs)


@cocotb.test()
async def test_reset(dut):
    """c_o is zero while srst_i is high, and the pipeline restarts cleanly."""
    await initialise(dut)
    await check_pairs(dut, "before reset", [(0x3F80_0000, 0x3F80_0000)] * 8)

    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 1
    for _ in range(PIPELINE_DEPTH + 2):
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        assert int(dut.c_o.value) == 0, f"c_o was 0x{int(dut.c_o.value):08X} in reset"
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0

    await check_pairs(dut, "after reset", [(0x3F80_0000, 0x4000_0000), (0xC000_0000, 0x3F80_0000)])

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/float_add_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
def test_float_add_runner():
    """Build float_add with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")

    runner.build(
        sources=[SRC_DIR / "floating_point" / "float_add.vhd"],
        hdl_toplevel="float_add",
        build_args=["--std=2008"],
        build_dir=BUILD_DIR,
    )

    runner.test(
        hdl_toplevel="float_add",
        test_module="float_add_tb",
        test_dir=TB_DIR,
        test_args=["--wave=wave.vcd"],
    )
