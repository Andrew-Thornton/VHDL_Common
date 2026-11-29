-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Creation Date : 2023-Dec-08
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Rev  Author        Description
-- 1.0  A. Thornton   Module Creation
-------------------------------------------------------------------------------
-- Description:
-- Registered XOR gate, c_o = a_i xor b_i on each rising edge, one clock of
-- latency. A synchronous, active-high srst_i forces c_o low.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity xor_gate is
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    a_i    : in  std_logic;
    b_i    : in  std_logic;
    c_o    : out std_logic
  );
end xor_gate;

architecture rtl of xor_gate is

begin

  -- Registers the XOR of the inputs, cleared by srst_i
  p_xor_gate : process(clk_i)
  begin
    if rising_edge(clk_i) then
      c_o <= a_i xor b_i;
      if srst_i = '1' then
        c_o <= '0';
      end if;
    end if;
  end process p_xor_gate;

end rtl;