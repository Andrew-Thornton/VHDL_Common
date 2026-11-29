"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for float_mult, the IEEE-754 single precision
--   multiplier.
--
--   Every result is compared bit-exactly against numpy float32
--   multiplication, which rounds to nearest even and keeps subnormals. The
--   only deliberate difference is NaN: the DUT always returns the canonical
--   quiet NaN 0x7FC00000, so every expected NaN is replaced by that pattern.
--
--   The DUT is fully pipelined, so the stimulus streams one (a, b) pair per
--   clock and the result for a pair is read PIPELINE_DEPTH rising edges
--   after the edge that sampled it.
--
--   Tests
--     test_special_value_matrix : every ordered pair of zeros, subnormals,
--                                 normals, extremes, Inf and NaN
--     test_random_*             : seeded random pairs aimed at uniform bits,
--                                 normal products, ties, subnormal operands,
--                                 underflow and overflow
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

PIPELINE_DEPTH  = 7            # registers from a_i/b_i to c_o
CLOCK_PERIOD_NS = 10
QUIET_NAN       = 0x7FC0_0000
RANDOM_VECTORS  = 10_000       # per random test

# Zeros, subnormals, normals, values whose products tie, extremes, Inf, NaN
SPECIAL_BITS = [
    0x0000_0000, 0x8000_0000,  # +0, -0
    0x0000_0001, 0x8000_0001,  # smallest subnormal
    0x0040_0000,               # 2**-127, a subnormal
    0x007F_FFFF, 0x807F_FFFF,  # largest subnormal
    0x0080_0000, 0x8080_0000,  # smallest normal
    0x3400_0000,               # 2**-23
    0x3F00_0000,               # 0.5
    0x3F80_0000, 0xBF80_0000,  # 1.0
    0x3F80_0001, 0xBF80_0001,  # 1.0 + 1 ulp
    0x3F80_1000,               # 1 + 2**-12, squares to an exact tie
    0x3FC0_0000,               # 1.5
    0x3FFF_FFFF,               # just below 2.0
    0x449A_522B,               # 1234.5678
    0x5F80_0000,               # 2**64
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

def expected_product(a_bits, b_bits):
    """Bit patterns of a * b in float32, with NaN made canonical."""
    a = np.asarray(a_bits, dtype=np.uint32).view(np.float32)
    b = np.asarray(b_bits, dtype=np.uint32).view(np.float32)
    with np.errstate(all="ignore"):
        result = a * b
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
    expected = expected_product([a for a, _ in pairs], [b for _, b in pairs])

    failures = [
        (a, b, g, int(e))
        for (a, b), g, e in zip(pairs, got, expected)
        if g != int(e)
    ]
    for a, b, g, e in failures[:10]:
        dut._log.error(f"{describe(a)} * {describe(b)}: got {describe(g)}, expected {describe(e)}")
    dut._log.info(f"{name}: {len(pairs) - len(failures)}/{len(pairs)} bit-exact")
    assert not failures, f"{name}: {len(failures)} of {len(pairs)} results were not bit-exact"


def random_pairs(seed, exp_a_range, exp_b_range, low_zero_bits=0):
    """
    Random sign and fraction, exponents drawn from the given ranges. The
    lowest low_zero_bits fraction bits are cleared, which makes exact ties
    common in the product.
    """
    rng = random.Random(seed)
    mask = ~((1 << low_zero_bits) - 1) & 0x7F_FFFF
    return [
        (pack(rng.getrandbits(1), rng.randint(*exp_a_range), rng.getrandbits(23) & mask),
         pack(rng.getrandbits(1), rng.randint(*exp_b_range), rng.getrandbits(23) & mask))
        for _ in range(RANDOM_VECTORS)
    ]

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
async def test_random_normal_products(dut):
    """Exponents whose product stays well inside the normal range."""
    await initialise(dut)
    await check_pairs(dut, "normal products", random_pairs(2, (64, 190), (64, 190)))


@cocotb.test()
async def test_random_ties(dut):
    """Significands with 10 trailing zeros, so many products are exact ties."""
    await initialise(dut)
    await check_pairs(dut, "ties", random_pairs(3, (64, 190), (64, 190), low_zero_bits=10))


@cocotb.test()
async def test_random_subnormal_operand(dut):
    """A subnormal times a normal, which needs a left normalising shift."""
    await initialise(dut)
    pairs = random_pairs(4, (0, 0), (100, 254))
    rng = random.Random(40)
    pairs = [(b, a) if rng.getrandbits(1) else (a, b) for a, b in pairs]
    await check_pairs(dut, "subnormal operand", pairs)


@cocotb.test()
async def test_random_underflow(dut):
    """Products around and below the smallest normal, so subnormal results."""
    await initialise(dut)
    await check_pairs(dut, "underflow", random_pairs(5, (1, 70), (40, 90)))


@cocotb.test()
async def test_subnormal_ties(dut):
    """
    Subnormal results that need a right shift of k bits and land exactly on
    the guard bit. With a = 1 and b = 1 + 2**(k-23) the product is an exact
    tie, so it rounds to even (down). With a = 1 + 2**-23 and
    b = 1 + (2**k - 1) * 2**-23 the only bits below the guard are the k bits
    shifted out, so it must round up. Random operands almost never reach the
    second case, which checks that shifted-out bits reach the sticky bit.
    """
    await initialise(dut)
    pairs = []
    for k in range(1, 22):
        exp_sum = 127 - k        # biased exponents giving a product exponent of -k
        for exp_a in (1, exp_sum // 2, exp_sum - 1):
            exp_b = exp_sum - exp_a
            for sign in (0, 1):
                pairs.append((pack(sign, exp_a, 0), pack(0, exp_b, 1 << k)))
                pairs.append((pack(sign, exp_a, 1), pack(0, exp_b, (1 << k) - 1)))
    await check_pairs(dut, "subnormal ties", pairs + [(b, a) for a, b in pairs])


@cocotb.test()
async def test_random_overflow(dut):
    """Products around the largest normal, so many overflow to infinity."""
    await initialise(dut)
    await check_pairs(dut, "overflow", random_pairs(6, (180, 254), (190, 254)))


@cocotb.test()
async def test_reset(dut):
    """c_o is zero while srst_i is high, and the pipeline restarts cleanly."""
    await initialise(dut)
    await check_pairs(dut, "before reset", [(0x3FC0_0000, 0x4000_0000)] * 10)

    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 1
    for _ in range(PIPELINE_DEPTH + 2):
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        assert int(dut.c_o.value) == 0, f"c_o was 0x{int(dut.c_o.value):08X} in reset"
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0

    await check_pairs(dut, "after reset", [(0x3F80_0000, 0x4000_0000), (0xC000_0000, 0x3FC0_0000)])

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/float_mult_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
def test_float_mult_runner():
    """Build float_mult with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")

    runner.build(
        sources=[SRC_DIR / "floating_point" / "float_mult.vhd"],
        hdl_toplevel="float_mult",
        build_args=["--std=2008"],
        build_dir=BUILD_DIR,
    )

    runner.test(
        hdl_toplevel="float_mult",
        test_module="float_mult_tb",
        test_dir=TB_DIR,
        test_args=["--wave=wave.vcd"],
    )
