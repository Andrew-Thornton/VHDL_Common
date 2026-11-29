"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : Python 3
-------------------------------------------------------------------------------
-- Description
--   Bit-exact reference model for atan2_cordic.vhd.
--
--   The model repeats the RTL integer arithmetic with unbounded Python
--   integers, so any overflow of the RTL's fixed width x/y registers shows
--   up as a mismatch. Python's >> on a negative integer is a floor shift,
--   like numeric_std shift_right on a signed.
--
--   Phases are integers in the phase_o format: 2**(OUTPUT_DATA_W-1) would be
--   +pi and the range wraps to [-pi, pi).
--
--   accuracy_bound gives the worst case error against the true atan2, which
--   the testbench checks separately so a mistake shared by the RTL and this
--   model is still caught.
-------------------------------------------------------------------------------
"""

import math


def ceil_log2(n):
    """Matches math_utils_pkg.ceil_log2."""
    return 0 if n <= 1 else (n - 1).bit_length()


def frac_guard_bits(iterations):
    """Extra LSBs on the x/y registers, FRAC_GUARD in the RTL."""
    return ceil_log2(iterations) + 1


def xy_width(iterations, input_width):
    """Width of the x/y registers, XY_W in the RTL."""
    return input_width + 2 + frac_guard_bits(iterations)


def wrap(value, width):
    """Two's complement wrap of value into width bits."""
    value &= (1 << width) - 1
    return value - (1 << width) if value >> (width - 1) else value


def atan2_cordic_model(real, imag, table, input_width, output_width):
    """
    Returns (phase, peak): the phase_o the RTL produces for one input, and
    the largest |x| or |y| reached, which must fit in xy_width bits.
    `table` is the RTL's theta_table, one entry per iteration.
    """
    if real == 0 and imag == 0:
        return 0, 0

    iterations = len(table)
    guard = frac_guard_bits(iterations)

    folded = real < 0
    x, y = (-real, -imag) if folded else (real, imag)
    x <<= guard
    y <<= guard
    peak = max(abs(x), abs(y))

    theta = 0
    for i, step in enumerate(table):
        if y > 0:
            x, y, theta = x + (y >> i), y - (x >> i), theta + step
        else:
            x, y, theta = x - (y >> i), y + (x >> i), theta - step
        peak = max(peak, abs(x), abs(y))

    if folded:
        theta += 1 << (output_width - 1)
    return wrap(theta, output_width), peak


def ideal_table(iterations, output_width):
    """atan(2**-i) / pi in the phase_o format, rounded to nearest."""
    return [round(math.atan(2.0 ** -i) / math.pi * 2 ** (output_width - 1)) for i in range(iterations)]


def phase_to_radians(phase, output_width):
    return phase * math.pi / 2 ** (output_width - 1)


def angle_error(phase, real, imag, output_width):
    """Error of a phase_o value against atan2, in radians, wrapped to [-pi, pi)."""
    error = phase_to_radians(phase, output_width) - math.atan2(imag, real)
    return (error + math.pi) % (2 * math.pi) - math.pi


def accuracy_bound(real, imag, iterations, output_width):
    """
    Worst case |error| in radians for one input:
      * after n rotations the residual angle is at most atan(2**-(n-1))
      * each table entry is within half a phase LSB
      * the x/y truncation leaves y within about one input LSB of exact, which
        tilts the angle by at most 1/|v|
    """
    residual = math.atan(2.0 ** -(iterations - 1))
    table    = iterations * 0.5 * math.pi / 2 ** (output_width - 1)
    rounding = 1.0 / math.hypot(real, imag)
    return residual + table + rounding
