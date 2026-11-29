-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- Cascade of NUMBER_TAPS_N comb stages, the comb section of a CIC filter.
-- NUMBER_TAPS_N is the number of stages, N in Hogenauer's notation, and
-- DIFFERENTIAL_DELAY is M. Latency is NUMBER_TAPS_N clocks.
--
-- Every stage runs at DATA_W bits and wraps modulo 2**DATA_W. In a CIC filter
-- DATA_W is the same full-growth width as the integrators, so the combs undo
-- the integrators' wrap and the result is exact.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;

entity comb_filter is
  generic(
    DIFFERENTIAL_DELAY : positive := 1;
    NUMBER_TAPS_N      : positive := 1;
    DATA_W             : positive := 16
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    a_i     : in  signed(DATA_W-1 downto 0);
    a_vld_i : in  std_logic := '1';
    b_o     : out signed(DATA_W-1 downto 0);
    b_vld_o : out std_logic
  );
end comb_filter;

architecture rtl of comb_filter is

  type signed_array_t is array (natural range <>) of signed;

  -- tap_signal(k) is the input to stage k, tap_signal(NUMBER_TAPS_N) the output
  signal tap_signal : signed_array_t(0 to NUMBER_TAPS_N)(DATA_W-1 downto 0) := (others => (others => '0'));
  signal tap_vld    : std_logic_vector(0 to NUMBER_TAPS_N) := (others => '0');

begin

  -- Input mapping
  tap_signal(0) <= a_i;
  tap_vld(0)    <= a_vld_i;

  tap_generator_g : for tap in 0 to NUMBER_TAPS_N-1 generate
  begin

    -- Comb stage tap, differencing the output of the stage before it
    my_tap_i : entity vhdl_common.comb_filter_stage
      generic map(
        DIFFERENTIAL_DELAY => DIFFERENTIAL_DELAY,
        DATA_W             => DATA_W
      )
      port map(
        clk_i   => clk_i,
        srst_i  => srst_i,
        a_i     => tap_signal(tap),
        a_vld_i => tap_vld(tap),
        b_o     => tap_signal(tap + 1),
        b_vld_o => tap_vld(tap + 1)
      );

  end generate tap_generator_g;

  -- Output mapping
  b_o     <= tap_signal(NUMBER_TAPS_N);
  b_vld_o <= tap_vld(NUMBER_TAPS_N);

end rtl;
