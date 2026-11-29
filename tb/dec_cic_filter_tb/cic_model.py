"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : Python 3
-------------------------------------------------------------------------------
-- Description
--   Reference model for dec_cic_filter.vhd.
--
--   The model is deliberately *not* built from integrators and combs. It
--   uses the closed form of a CIC filter, N cascaded R*M point moving sums
--   sampled at every R-th input, with exact integers:
--
--       h = ones(R*M) convolved with itself N times
--       y[m] = (h * x)[m*R]                     with x[n] = 0 for n < 0
--
--   then applies the RTL output scaling, the top OUTPUT_DATA_W bits of the
--   ACCUM_W = INPUT_DATA_W + N*ceil(log2(R*M)) bit result:
--
--       b_o[m] = floor(y[m] * 2**(OUTPUT_DATA_W - ACCUM_W))
--
--   A match therefore shows that the wrapping integrators, the decimator and
--   the combs together equal the textbook filter, with no overflow.
-------------------------------------------------------------------------------
"""

import numpy as np


def ceil_log2(n):
    """Matches math_utils_pkg.ceil_log2."""
    return 0 if n <= 1 else (n - 1).bit_length()


def cic_growth(rate, delay, stages):
    """Bit growth N*ceil(log2(R*M)), GROWTH in the RTL."""
    return stages * ceil_log2(rate * delay)


def cic_impulse_response(rate, delay, stages):
    """Full rate impulse response, N cascaded R*M point moving sums."""
    h = np.ones(1, dtype=object)
    for _ in range(stages):
        h = np.convolve(h, np.ones(rate * delay, dtype=object))
    return h


def cic_model(x, rate, delay, stages, input_width, output_width):
    """
    b_o for the valid inputs x, as Python ints. The first valid input after
    reset is kept by the decimator, so outputs are at inputs 0, R, 2R, ...
    """
    x = np.asarray(x, dtype=object)
    full_rate = np.convolve(x, cic_impulse_response(rate, delay, stages))[: len(x)]
    y = full_rate[::rate]

    shift = input_width + cic_growth(rate, delay, stages) - output_width
    if shift >= 0:
        return [int(v) >> shift for v in y]
    return [int(v) << -shift for v in y]


def cic_magnitude(f, rate, delay, stages):
    """|H(f)| / H(0) for a normalised input frequency f (cycles per input sample)."""
    rm = rate * delay
    f = np.asarray(f, dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = np.abs(np.sin(np.pi * f * rm) / (rm * np.sin(np.pi * f)))
    ratio = np.where(f == 0, 1.0, ratio)
    return ratio ** stages
