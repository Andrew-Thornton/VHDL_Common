-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- One integrator stage of a CIC filter, y[n] = y[n-1] + x[n], updated on each
-- valid input, one clock of latency.
--
-- The accumulator is DATA_W bits and wraps modulo 2**DATA_W. In a CIC filter
-- that wrap is harmless: the comb stages after the decimator undo it, as
-- long as DATA_W holds the full bit growth of the filter (Hogenauer, 1981).
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity integrator_stage is
  generic(
    DATA_W : positive := 16
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    a_i     : in  signed(DATA_W-1 downto 0);
    a_vld_i : in  std_logic := '1';
    b_o     : out signed(DATA_W-1 downto 0);
    b_vld_o : out std_logic
  );
end integrator_stage;

architecture rtl of integrator_stage is

  signal accum     : signed(DATA_W-1 downto 0) := (others => '0');
  signal vld_delay : std_logic := '0';

begin

  -- Adds each valid input into the accumulator, wrapping on overflow
  p_integrate : process(clk_i)
  begin
    if rising_edge(clk_i) then
      vld_delay <= a_vld_i;
      if a_vld_i = '1' then
        accum <= accum + a_i;
      end if;

      if srst_i = '1' then
        vld_delay <= '0';
        accum     <= (others => '0');
      end if;
    end if;
  end process p_integrate;

  b_o     <= accum;
  b_vld_o <= vld_delay;

end rtl;
