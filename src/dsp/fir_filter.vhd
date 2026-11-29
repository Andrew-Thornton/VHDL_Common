-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- Transposed form FIR filter, one output per valid input, one clock latency.
--
--   y[n] = sum_k COEFFICIENTS(k) * x[n-k]
--
-- Each valid input is multiplied by every coefficient at once, and the
-- products are summed along a chain of registers, so COEFFICIENTS(0) applies
-- to the newest sample. A coefficient of zero leaves only a register in its
-- place: the multiply by a constant zero is removed by synthesis.
--
-- The accumulator is INPUT_DATA_WIDTH + COEFFICIENT_BITS + ceil(log2(TAPS))
-- bits, which cannot overflow. The output is the accumulator shifted right by
-- SHIFT_RIGHT_BITS (truncated, rounding towards minus infinity) and saturated
-- to OUTPUT_DATA_WIDTH bits:
--
--   data_o = saturate(floor(y / 2**SHIFT_RIGHT_BITS), OUTPUT_DATA_WIDTH)
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.all;
use vhdl_common.common_types_pkg.all;
use vhdl_common.fir_filter_pkg.all;

entity fir_filter is
  generic(
    TAPS              : positive := RFSOC_FIR3_TAPS;
    COEFFICIENT_BITS  : positive := RFSOC_FIR3_COEF_BITS;
    COEFFICIENTS      : array_signed_t(0 to TAPS-1)(COEFFICIENT_BITS-1 downto 0) := RFSOC_FIR3_COEF;
    INPUT_DATA_WIDTH  : positive := 16;
    OUTPUT_DATA_WIDTH : positive := 16;
    SHIFT_RIGHT_BITS  : natural  := 0
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    data_i  : in  signed(INPUT_DATA_WIDTH-1 downto 0);
    vld_i   : in  std_logic := '1';
    data_o  : out signed(OUTPUT_DATA_WIDTH-1 downto 0);
    vld_o   : out std_logic
  );
end fir_filter;

architecture rtl of fir_filter is

  constant ACCUM_WIDTH : positive := INPUT_DATA_WIDTH + COEFFICIENT_BITS + ceil_log2(TAPS);
  signal accum_terms : array_signed_t(0 to TAPS-1)(ACCUM_WIDTH-1 downto 0) := (others => (others => '0'));
  signal vld_z       : std_logic := '0';

  -- arg clamped to the range of a width bit signed number
  function saturate(arg : signed; width : positive) return signed is
    constant MAX : signed(width-1 downto 0) := ('0', others => '1');
    constant MIN : signed(width-1 downto 0) := ('1', others => '0');
  begin
    if arg > MAX then
      return MAX;
    elsif arg < MIN then
      return MIN;
    else
      return resize(arg, width);
    end if;
  end function saturate;

begin

  -- Transposed FIR. On each valid input, tap k registers its product plus
  -- the running sum from tap k+1, so accum_terms(0) holds the whole sum.
  p_transpose_fir : process(clk_i)
    variable product : signed(INPUT_DATA_WIDTH+COEFFICIENT_BITS-1 downto 0);
  begin
    if rising_edge(clk_i) then
      vld_z <= vld_i;
      if vld_i = '1' then
        for tap in 0 to TAPS-1 loop
          product := data_i * COEFFICIENTS(tap);
          if tap = TAPS-1 then
            accum_terms(tap) <= resize(product, ACCUM_WIDTH);
          else
            accum_terms(tap) <= resize(product, ACCUM_WIDTH) + accum_terms(tap+1);
          end if;
        end loop;
      end if;
      if srst_i = '1' then
        vld_z       <= '0';
        accum_terms <= (others => (others => '0'));
      end if;
    end if;
  end process p_transpose_fir;

  data_o <= saturate(shift_right(accum_terms(0), SHIFT_RIGHT_BITS), OUTPUT_DATA_WIDTH);
  vld_o  <= vld_z;

end rtl;
