-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- Raw decimator, keeps one valid input in every DECIMATION_RATE_R with no
-- filtering, one clock of latency.
--
-- The first valid input after reset is kept, then every DECIMATION_RATE_R-th
-- valid input after it. DECIMATION_RATE_R = 1 passes every input through.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.all;

entity raw_decimator is
  generic(
    DECIMATION_RATE_R  : positive := 2;
    INPUT_DATA_W       : positive := 16
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    a_i     : in  signed(INPUT_DATA_W-1 downto 0);
    a_vld_i : in  std_logic := '1';
    b_o     : out signed(INPUT_DATA_W-1 downto 0);
    b_vld_o : out std_logic
  );
end raw_decimator;

architecture rtl of raw_decimator is

  -- at least one bit, so DECIMATION_RATE_R = 1 still has a counter
  constant COUNTER_BITS : positive := maximum(1, ceil_log2(DECIMATION_RATE_R));
  signal cntr : unsigned(COUNTER_BITS-1 downto 0) := (others => '0');

  signal result  : signed(INPUT_DATA_W-1 downto 0) := (others => '0');
  signal res_vld : std_logic := '0';

begin

  -- Counts valid inputs down from DECIMATION_RATE_R-1 and passes on the
  -- input that arrives when the count is zero
  p_decimate : process(clk_i) is
  begin
    if rising_edge(clk_i) then
      res_vld <= '0';
      if a_vld_i = '1' then
        if cntr = 0 then
          cntr    <= to_unsigned(DECIMATION_RATE_R-1, COUNTER_BITS);
          result  <= a_i;
          res_vld <= '1';
        else
          cntr <= cntr-1;
        end if;
      end if;
      if srst_i = '1' then
        res_vld <= '0';
        cntr    <= (others => '0');
        result  <= (others => '0');
      end if;
    end if;
  end process p_decimate;

  b_o     <= result;
  b_vld_o <= res_vld;

end rtl;
