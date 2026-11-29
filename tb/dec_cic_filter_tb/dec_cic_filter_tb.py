"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : cocotb / Python 3
-------------------------------------------------------------------------------
-- Description
--   cocotb testbench for the CIC decimation filter.
--
--   Every output is compared bit-exactly against cic_model.py, which uses
--   the closed form of the filter rather than integrators and combs. Inputs
--   are full scale, so any missing bit growth shows up as a mismatch.
--   Outputs must arrive one per DECIMATION_RATE_R valid inputs, exactly
--   2*N + 1 clocks after the input the decimator keeps.
--
--   Tests
--     test_output_width       : b_o is OUTPUT_DATA_W bits
--     test_impulses           : full scale impulses of both signs at every
--                               decimation phase
--     test_dc_full_scale      : the largest and the most negative DC input
--     test_random_noise       : uniformly random full scale samples
--     test_valid_gaps         : random gaps on a_vld_i with junk on a_i
--     test_reset              : reset mid-stream restarts the filter and the
--                               decimation phase
--     test_frequency_response : a sine sweep, checked bit-exactly and plotted
--                               against the theoretical response
-------------------------------------------------------------------------------
"""

import random
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import pytest
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from cocotb_tools.runner import get_runner

from cic_model import cic_growth, cic_magnitude, cic_model

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CLOCK_PERIOD_NS = 10
NOISE_SAMPLES   = 4000
SWEEP_POINTS    = 48
SWEEP_SAMPLES   = 1024

# (R, M, N, INPUT_DATA_W, OUTPUT_DATA_W) configurations run by the runner
CONFIGS = [
    (2, 1, 1, 16, 16),   # the original configuration
    (4, 1, 3, 16, 16),
    (8, 2, 4, 12, 16),   # 16 bits of growth, wider output than input
    (5, 1, 2, 16, 16),   # R*M not a power of two, DC gain 25/64
    (3, 2, 2, 10, 24),   # output wider than the accumulator
    (1, 3, 2, 8, 8),     # no decimation, a moving sum of 3
]

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class Config:
    """Generics of the DUT under test."""

    def __init__(self, dut):
        self.rate         = int(dut.DECIMATION_RATE_R.value)
        self.delay        = int(dut.DIFFERENTIAL_DELAY.value)
        self.stages       = int(dut.NUMBER_TAPS_N.value)
        self.input_width  = int(dut.INPUT_DATA_W.value)
        self.output_width = int(dut.OUTPUT_DATA_W.value)
        self.latency      = 2 * self.stages + 1
        self.min          = -(1 << (self.input_width - 1))
        self.max          = (1 << (self.input_width - 1)) - 1

    def __str__(self):
        return (f"R={self.rate} M={self.delay} N={self.stages} "
                f"in={self.input_width} out={self.output_width}")

    def model(self, samples):
        return cic_model(samples, self.rate, self.delay, self.stages,
                         self.input_width, self.output_width)


async def initialise(dut):
    """Start the clock and hold reset for a few cycles."""
    cocotb.start_soon(Clock(dut.clk_i, CLOCK_PERIOD_NS, unit="ns").start())
    dut.srst_i.value  = 1
    dut.a_i.value     = 0
    dut.a_vld_i.value = 0
    await ClockCycles(dut.clk_i, 4)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


async def restart(dut):
    """Pulse srst_i so the next stream starts from a cleared filter."""
    await FallingEdge(dut.clk_i)
    dut.srst_i.value  = 1
    dut.a_vld_i.value = 0
    await ClockCycles(dut.clk_i, 2)
    await FallingEdge(dut.clk_i)
    dut.srst_i.value = 0


async def stream(dut, config, samples, gaps=None, junk=None):
    """
    Drive the samples on falling edges with gaps[k] idle clocks before sample
    k, collecting b_o whenever b_vld_o is high. Returns (outputs, latencies),
    the latency of each output from the input the decimator kept.
    """
    gaps = gaps or [0] * len(samples)
    schedule = []
    for sample, gap in zip(samples, gaps):
        schedule += [None] * gap + [sample]
    schedule += [None] * (config.latency + 2)

    outputs, latencies, sampled_at = [], [], []
    for edge, sample in enumerate(schedule):
        await FallingEdge(dut.clk_i)
        if sample is None:
            dut.a_i.value     = junk() if junk else 0
            dut.a_vld_i.value = 0
        else:
            dut.a_i.value     = sample
            dut.a_vld_i.value = 1
            sampled_at.append(edge)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        if dut.b_vld_o.value == 1:
            kept = sampled_at[len(outputs) * config.rate]
            outputs.append(dut.b_o.value.to_signed())
            latencies.append(edge - kept + 1)
    return outputs, latencies


async def check_stream(dut, config, name, samples, gaps=None, junk=None):
    """Stream the samples and compare every output with the model."""
    outputs, latencies = await stream(dut, config, samples, gaps, junk)
    expected = config.model(samples)

    assert len(outputs) == len(expected), (
        f"{name}: {len(samples)} inputs gave {len(outputs)} outputs, expected {len(expected)}"
    )
    assert set(latencies) == {config.latency}, (
        f"{name}: latencies {sorted(set(latencies))}, expected {config.latency}"
    )
    mismatches = [(m, got, exp) for m, (got, exp) in enumerate(zip(outputs, expected)) if got != exp]
    for m, got, exp in mismatches[:10]:
        dut._log.error(f"{name}: output {m} was {got}, expected {exp}")
    dut._log.info(f"{config} {name}: {len(outputs) - len(mismatches)}/{len(outputs)} bit-exact")
    assert not mismatches, f"{name}: {len(mismatches)} of {len(outputs)} outputs differ from the model"
    return outputs

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@cocotb.test()
async def test_output_width(dut):
    """b_o is OUTPUT_DATA_W bits wide."""
    config = Config(dut)
    assert len(dut.b_o) == config.output_width, f"b_o is {len(dut.b_o)} bits"


@cocotb.test()
async def test_impulses(dut):
    """Full scale impulses of both signs at every decimation phase."""
    config = Config(dut)
    await initialise(dut)
    length = config.rate * (config.stages * config.delay + 3)
    for phase in range(config.rate):
        for amplitude in (config.max, config.min):
            await restart(dut)
            samples = [0] * length
            samples[phase] = amplitude
            await check_stream(dut, config, f"impulse {amplitude} at phase {phase}", samples)


@cocotb.test()
async def test_dc_full_scale(dut):
    """The largest and most negative DC inputs, the worst case for bit growth."""
    config = Config(dut)
    await initialise(dut)
    length = config.rate * (config.stages * config.delay + 10)
    for level in (config.max, config.min):
        await restart(dut)
        outputs = await check_stream(dut, config, f"DC {level}", [level] * length)
        dut._log.info(f"DC {level} settles to {outputs[-1]}")


@cocotb.test()
async def test_random_noise(dut):
    """Uniformly random full scale samples, one per clock."""
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(1)
    samples = [rng.randint(config.min, config.max) for _ in range(NOISE_SAMPLES)]
    await check_stream(dut, config, "random noise", samples)


@cocotb.test()
async def test_valid_gaps(dut):
    """Gaps of 0 to 3 clocks between valid inputs, with junk on a_i in the gaps."""
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(2)
    samples = [rng.randint(config.min, config.max) for _ in range(NOISE_SAMPLES // 2)]
    gaps = [rng.randint(0, 3) for _ in samples]
    await check_stream(dut, config, "valid gaps", samples, gaps,
                       junk=lambda: rng.randint(config.min, config.max))


@cocotb.test()
async def test_reset(dut):
    """
    Reset with the filter full and the decimator mid-count; the next stream
    behaves as if from power up, keeping its first sample.
    """
    config = Config(dut)
    await initialise(dut)
    rng = random.Random(3)
    first = [rng.randint(config.min, config.max) for _ in range(5 * config.rate + 1)]
    await check_stream(dut, config, "before reset", first)

    # leave the decimator part way through a count before resetting
    await stream(dut, config, [config.max] * (config.rate + 1))
    await restart(dut)
    second = [rng.randint(config.min, config.max) for _ in range(20 * config.rate)]
    await check_stream(dut, config, "after reset", second)


@cocotb.test()
async def test_frequency_response(dut):
    """
    Full scale sines from DC to half the input rate, checked bit-exactly.
    The measured gain is plotted against the theoretical response in
    cic_freq_response.png in the build directory.
    """
    config = Config(dut)
    await initialise(dut)

    freqs = np.linspace(0.0, 0.5, SWEEP_POINTS)
    settle = config.stages * config.delay + 2
    scale = 2.0 ** (config.input_width - config.output_width)   # back to input LSBs
    gains = []
    for f in freqs:
        await restart(dut)
        n = np.arange(SWEEP_SAMPLES)
        samples = [int(v) for v in np.round(config.max * np.cos(2 * np.pi * f * n))]
        outputs = await check_stream(dut, config, f"sine {f:.4f}", samples)
        steady = np.array(outputs[settle:], dtype=float) * scale
        gains.append(np.sqrt(2 * np.mean(steady ** 2)) / config.max if f > 0 else abs(steady.mean()) / config.max)

    growth = cic_growth(config.rate, config.delay, config.stages)
    dc_gain = (config.rate * config.delay) ** config.stages / 2 ** growth
    fine = np.linspace(0.0, 0.5, 1000)
    theory = cic_magnitude(fine, config.rate, config.delay, config.stages)
    measured = np.array(gains) / max(gains[0], 1e-12)

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(fine, 20 * np.log10(np.maximum(theory, 1e-6)), label="theory |H(f)| / H(0)")
    ax.plot(freqs, 20 * np.log10(np.maximum(measured, 1e-6)), "o", ms=4, label="measured, bit-exact")
    ax.set_xlabel("Normalised input frequency (x Fs in)")
    ax.set_ylabel("Gain relative to DC (dB)")
    ax.set_ylim(-100, 5)
    ax.grid(True, linestyle="--", alpha=0.5)
    ax.set_title(f"CIC decimator, {config}, DC gain {dc_gain:g} relative to unity scaling")
    ax.legend()
    fig.tight_layout()
    fig.savefig("cic_freq_response.png", dpi=120)
    plt.close(fig)
    dut._log.info("frequency response plot saved to cic_freq_response.png")

# ---------------------------------------------------------------------------
# pytest runner
# ---------------------------------------------------------------------------

TB_DIR    = Path(__file__).resolve().parent
SRC_DIR   = TB_DIR.parents[1] / "src"  # tb/dec_cic_filter_tb -> repo root
BUILD_DIR = TB_DIR / "sim_build"


@pytest.mark.prod
@pytest.mark.parametrize("rate, delay, stages, input_width, output_width", CONFIGS,
                         ids=lambda c: str(c))
def test_dec_cic_filter_runner(rate, delay, stages, input_width, output_width):
    """Build dec_cic_filter with NVC and run the cocotb tests in this module."""
    runner = get_runner("nvc")
    build_dir = BUILD_DIR / f"r{rate}_m{delay}_n{stages}_in{input_width}_out{output_width}"
    parameters = {
        "DECIMATION_RATE_R": rate,
        "DIFFERENTIAL_DELAY": delay,
        "NUMBER_TAPS_N": stages,
        "INPUT_DATA_W": input_width,
        "OUTPUT_DATA_W": output_width,
    }

    runner.build(
        sources=[
            SRC_DIR / "dsp" / "math_utils_pkg.vhd",
            SRC_DIR / "dsp" / "comb_filter_stage.vhd",
            SRC_DIR / "dsp" / "comb_filter.vhd",
            SRC_DIR / "dsp" / "raw_decimator.vhd",
            SRC_DIR / "dsp" / "integrator_stage.vhd",
            SRC_DIR / "dsp" / "integrator.vhd",
        ],
        hdl_library="vhdl_common",
        build_args=["--std=2008"],
        build_dir=build_dir,
    )

    runner.build(
        sources=[SRC_DIR / "dsp" / "dec_cic_filter.vhd"],
        hdl_toplevel="dec_cic_filter",
        build_args=["--std=2008"],
        build_dir=build_dir,
        parameters=parameters,
    )

    runner.test(
        hdl_toplevel="dec_cic_filter",
        test_module="dec_cic_filter_tb",
        test_dir=build_dir,
        parameters=parameters,
        test_args=["--wave=wave.vcd", "--dump-arrays"],
    )
