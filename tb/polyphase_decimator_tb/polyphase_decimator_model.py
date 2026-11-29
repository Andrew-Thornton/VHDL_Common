"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : Python 3
-------------------------------------------------------------------------------
-- Description
--   Reference model for polyphase_decimator.vhd and
--   polyphase_decimator_symmetrical.vhd, which give the same outputs.
--
--   The model is deliberately *not* polyphase: it runs the full rate FIR and
--   keeps every second output, then applies the same truncating shift as the
--   RTL
--
--       y[m] = floor( (h * x)[2m+1] / 2**SHIFT_RIGHT_BITS )
--
--   with x[n] = 0 for n < 0. Output m is the FIR output at the odd input
--   sample 2m+1, matching the RTL which outputs after each odd input.
--
--   Integers are exact in int64: 16 bit data x 18 bit coefficients x 59 taps
--   is ~2^40, and >> on a numpy int64 is an arithmetic (floor) shift like
--   numeric_std shift_right on a signed.
--
--   The resource and timing helpers mirror the constants in the RTL, one set
--   per entity. polyphase_decimator issues every tap of a polyphase branch;
--   polyphase_decimator_symmetrical issues one product per non-zero tap in
--   the first half of the filter, each shared with its mirror tap.
"""

import numpy as np


def polyphase_decimator_model(x, coefficients, shift_right_bits):
    """
    Bit-exact decimate-by-2 output for input samples `x`.

    Returns an int64 array of len(x)//2 outputs, in output LSBs, assuming the
    result fits the output width (see safe_amplitude).
    """
    x = np.asarray(x, dtype=np.int64)
    h = np.asarray(coefficients, dtype=np.int64)

    full_rate = np.convolve(x, h)[: len(x)]
    return full_rate[1::2] >> shift_right_bits


def branch_taps(taps):
    """Length of the longer polyphase branch, ceil(TAPS/2)."""
    return (taps + 1) // 2


def multipliers(taps, clocks_per_input):
    """Multipliers the RTL instantiates, ceil(ceil(TAPS/2) / CLOCKS_PER_INPUT)."""
    return -(-branch_taps(taps) // clocks_per_input)


def slots(taps, clocks_per_input):
    """Clocks the RTL spends issuing products for each input."""
    return -(-branch_taps(taps) // multipliers(taps, clocks_per_input))


def latency_clocks(taps, clocks_per_input):
    """Clocks from the odd input of a pair being registered to vld_o rising."""
    return slots(taps, clocks_per_input) + 3


def symmetrical_products(coefficients):
    """
    Products per output pair in polyphase_decimator_symmetrical, PRODUCTS in
    the RTL: one per non-zero tap in the first half of the filter, centre tap
    included, as tap j shares its product with its mirror h[TAPS-1-j].
    """
    h = list(coefficients)
    first_half = h[: (len(h) + 1) // 2]
    return max(1, sum(1 for c in first_half if c != 0))


def symmetrical_multipliers(coefficients, clocks_per_input):
    """
    Multipliers polyphase_decimator_symmetrical instantiates,
    ceil(PRODUCTS / (2*CLOCKS_PER_INPUT)).
    """
    return -(-symmetrical_products(coefficients) // (2 * clocks_per_input))


def symmetrical_slots(coefficients, clocks_per_input):
    """Clocks polyphase_decimator_symmetrical spends issuing products for each pair."""
    return -(-symmetrical_products(coefficients)
             // symmetrical_multipliers(coefficients, clocks_per_input))


def symmetrical_latency_clocks(coefficients, clocks_per_input):
    """
    Clocks from the odd input of a pair being registered to vld_o rising in
    polyphase_decimator_symmetrical.
    """
    return symmetrical_slots(coefficients, clocks_per_input) + 2


def safe_amplitude(coefficients, shift_right_bits, input_width, output_width):
    """
    Largest input amplitude A for which no output can overflow: the worst case
    input lines up with the sign of every coefficient, |y| = A*sum|h|/2**shift.
    """
    input_max = 2 ** (input_width - 1) - 1
    output_max = 2 ** (output_width - 1) - 1
    gain = np.sum(np.abs(coefficients)) / 2.0 ** shift_right_bits
    return int(min(input_max, np.floor(output_max / gain)))
