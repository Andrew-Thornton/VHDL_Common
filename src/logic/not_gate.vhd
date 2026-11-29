-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Creation Date : 2023-Dec-08
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Rev  Author        Description
-- 1.0  A. Thornton   Module Creation
-------------------------------------------------------------------------------
-- Description:
-- Registered NOT gate, b_o = not a_i on each rising edge, one clock of
-- latency. A synchronous, active-high srst_i forces b_o low.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity not_gate is
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    a_i    : in  std_logic;
    b_o    : out std_logic
  );
end not_gate;

architecture rtl of not_gate is

begin

  -- Registers the NOT of the inputs, cleared by srst_i
  p_not_gate : process(clk_i)
  begin
    if rising_edge(clk_i) then
      b_o <= not(a_i);
      if srst_i = '1' then
        b_o <= '0';
      end if;
    end if;
  end process p_not_gate;

end rtl;