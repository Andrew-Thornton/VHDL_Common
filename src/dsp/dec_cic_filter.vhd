-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- CIC decimation filter (Hogenauer, 1981)
--
--   NUMBER_TAPS_N integrators -> keep 1 in DECIMATION_RATE_R -> NUMBER_TAPS_N
--   combs with differential delay DIFFERENTIAL_DELAY
--
-- In Hogenauer's notation N = NUMBER_TAPS_N (stages), R = DECIMATION_RATE_R
-- and M = DIFFERENTIAL_DELAY. The response is that of N cascaded R*M point
-- moving sums, sampled at every R-th input:
--
--   H(z) = ((1 - z**-(R*M)) / (1 - z**-1))**N,    DC gain (R*M)**N
--
-- Word length
-- The filter grows by GROWTH = N*ceil(log2(R*M)) bits, so every integrator
-- and comb runs at ACCUM_W = INPUT_DATA_W + GROWTH bits. The integrators wrap,
-- but at that width the combs undo the wrap exactly.
--
-- Output
-- b_o is the top OUTPUT_DATA_W bits of the ACCUM_W bit result, truncated
-- (rounded towards minus infinity), or the result padded with zero LSBs if
-- OUTPUT_DATA_W > ACCUM_W:
--
--   b_o = floor(y * 2**(OUTPUT_DATA_W - ACCUM_W))
--
-- With OUTPUT_DATA_W = INPUT_DATA_W and R*M a power of two the DC gain is
-- exactly 1; otherwise it is (R*M)**N / 2**GROWTH, just below 1.
--
-- Latency is 2*N + 1 clocks from the kept input to b_vld_o.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.all;

entity dec_cic_filter is
  generic(
    DECIMATION_RATE_R  : positive := 2;
    DIFFERENTIAL_DELAY : positive := 1;
    NUMBER_TAPS_N      : positive := 1;
    INPUT_DATA_W       : positive := 16;
    OUTPUT_DATA_W      : positive := INPUT_DATA_W
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    a_i     : in  signed(INPUT_DATA_W-1 downto 0);
    a_vld_i : in  std_logic := '1';
    b_o     : out signed(OUTPUT_DATA_W-1 downto 0);
    b_vld_o : out std_logic
  );
end dec_cic_filter;

architecture rtl of dec_cic_filter is

  constant GROWTH  : natural  := NUMBER_TAPS_N * ceil_log2(DECIMATION_RATE_R * DIFFERENTIAL_DELAY);
  constant ACCUM_W : positive := INPUT_DATA_W + GROWTH;

  signal integrator_data : signed(ACCUM_W-1 downto 0) := (others => '0');
  signal integrator_vld  : std_logic := '0';

  signal decimate_data : signed(ACCUM_W-1 downto 0) := (others => '0');
  signal decimate_vld  : std_logic := '0';

  signal comb_data : signed(ACCUM_W-1 downto 0) := (others => '0');
  signal comb_vld  : std_logic := '0';

begin

  -- Integrator stages at the full-growth width
  integrator_i : entity vhdl_common.integrator
  generic map(
    NUMBER_TAPS_N      => NUMBER_TAPS_N,
    INPUT_DATA_W       => INPUT_DATA_W,
    OUTPUT_DATA_W      => ACCUM_W
  )port map(
    clk_i   => clk_i,
    srst_i  => srst_i,
    a_i     => a_i,
    a_vld_i => a_vld_i,
    b_o     => integrator_data,
    b_vld_o => integrator_vld
  );

  -- Decimator, keeps one integrator output in every DECIMATION_RATE_R
  dec_i : entity vhdl_common.raw_decimator
  generic map(
    DECIMATION_RATE_R => DECIMATION_RATE_R,
    INPUT_DATA_W      => ACCUM_W
  )port map(
    clk_i   => clk_i,
    srst_i  => srst_i,
    a_i     => integrator_data,
    a_vld_i => integrator_vld,
    b_o     => decimate_data,
    b_vld_o => decimate_vld
  );

  -- Comb stages at the decimated rate, undoing the integrator wrap
  comb_i : entity vhdl_common.comb_filter
  generic map(
    DIFFERENTIAL_DELAY => DIFFERENTIAL_DELAY,
    NUMBER_TAPS_N      => NUMBER_TAPS_N,
    DATA_W             => ACCUM_W
  )port map(
    clk_i   => clk_i,
    srst_i  => srst_i,
    a_i     => decimate_data,
    a_vld_i => decimate_vld,
    b_o     => comb_data,
    b_vld_o => comb_vld
  );

  -- output mapping, the top OUTPUT_DATA_W bits of the full-growth result
  output_truncate_g : if OUTPUT_DATA_W <= ACCUM_W generate
    b_o <= comb_data(ACCUM_W-1 downto ACCUM_W-OUTPUT_DATA_W);
  end generate output_truncate_g;

  output_pad_g : if OUTPUT_DATA_W > ACCUM_W generate
    b_o <= shift_left(resize(comb_data, OUTPUT_DATA_W), OUTPUT_DATA_W - ACCUM_W);
  end generate output_pad_g;

  b_vld_o <= comb_vld;

end rtl;
