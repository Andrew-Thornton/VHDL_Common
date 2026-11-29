-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- Cascade of NUMBER_TAPS_N integrator stages, the integrator section of a
-- CIC filter. NUMBER_TAPS_N is the number of stages, N in Hogenauer's
-- notation. Latency is NUMBER_TAPS_N clocks.
--
-- The input is sign-extended to OUTPUT_DATA_W and every stage runs at that
-- width, wrapping modulo 2**OUTPUT_DATA_W. For a CIC filter OUTPUT_DATA_W must
-- hold the full bit growth, INPUT_DATA_W + N*ceil(log2(R*M)), so that the
-- comb stages undo the wrap.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;

entity integrator is
  generic(
    NUMBER_TAPS_N      : positive := 1;
    INPUT_DATA_W       : positive := 16;
    OUTPUT_DATA_W      : positive := 16
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    a_i     : in  signed(INPUT_DATA_W-1 downto 0);
    a_vld_i : in  std_logic := '1';
    b_o     : out signed(OUTPUT_DATA_W-1 downto 0);
    b_vld_o : out std_logic
  );
end integrator;

architecture rtl of integrator is

  type signed_array_t is array (natural range <>) of signed;

  -- tap_signal(k) is the input to stage k, tap_signal(NUMBER_TAPS_N) the output
  signal tap_signal : signed_array_t(0 to NUMBER_TAPS_N)(OUTPUT_DATA_W-1 downto 0) := (others => (others => '0'));
  signal tap_vld    : std_logic_vector(0 to NUMBER_TAPS_N) := (others => '0');

begin

  assert OUTPUT_DATA_W >= INPUT_DATA_W
    report "integrator: OUTPUT_DATA_W must be at least INPUT_DATA_W" severity failure;

  -- input mapping, sign-extended to the accumulator width
  tap_signal(0) <= resize(a_i, OUTPUT_DATA_W);
  tap_vld(0)    <= a_vld_i;

  tap_generator_g : for tap in 0 to NUMBER_TAPS_N-1 generate
  begin

    -- Integrator stage tap, accumulating the output of the stage before it
    my_tap_i : entity vhdl_common.integrator_stage
    generic map(
      DATA_W => OUTPUT_DATA_W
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
