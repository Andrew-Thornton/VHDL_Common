-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description   : a 4 multiplier complex multiplier, c = a * b
--
-- Writing a = ar + j*ai and b = br + j*bi
--
--   c = (ar*br - ai*bi) + j*(ar*bi + ai*br)
--
-- Two clocks of latency: the four products are registered, then summed. The
-- outputs are 2*INPUT_DATA_W+1 bits, which holds every result exactly,
-- including (-2**(W-1))*(-2**(W-1)) - (-2**(W-1))*(2**(W-1)-1).
--
-- srst_i clears only the valid pipeline. The data registers have no reset,
-- for timing and so synthesis can place them in the DSP pipeline registers,
-- so c_real_o and c_imag_o are only meaningful while vld_o is high.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity complex_mult is
  generic(
    INPUT_DATA_W      : positive := 16
  );
  port(
    clk_i    : in  std_logic;
    srst_i   : in  std_logic;
    a_real_i : in  signed(INPUT_DATA_W-1 downto 0);
    a_imag_i : in  signed(INPUT_DATA_W-1 downto 0);
    b_real_i : in  signed(INPUT_DATA_W-1 downto 0);
    b_imag_i : in  signed(INPUT_DATA_W-1 downto 0);
    vld_i    : in  std_logic;
    c_real_o : out signed(2*INPUT_DATA_W downto 0);
    c_imag_o : out signed(2*INPUT_DATA_W downto 0);
    vld_o    : out std_logic
  );
end complex_mult;

architecture rtl of complex_mult is

  -- clock 1, the four products
  signal ar_br : signed((2*INPUT_DATA_W)-1 downto 0) := (others => '0');
  signal ai_bi : signed((2*INPUT_DATA_W)-1 downto 0) := (others => '0');
  signal ar_bi : signed((2*INPUT_DATA_W)-1 downto 0) := (others => '0');
  signal ai_br : signed((2*INPUT_DATA_W)-1 downto 0) := (others => '0');
  signal vld_z : std_logic := '0';

  -- clock 2, the real and imaginary sums
  signal c_real : signed(2*INPUT_DATA_W downto 0) := (others => '0');
  signal c_imag : signed(2*INPUT_DATA_W downto 0) := (others => '0');
  signal vld_zz : std_logic := '0';

begin

  -- Forms the four cross products, then combines them into the real and
  -- imaginary parts of the result. No reset, see the description.
  p_complex_mult : process(clk_i)
  begin
    if rising_edge(clk_i) then
      ar_br <= a_real_i * b_real_i;
      ai_bi <= a_imag_i * b_imag_i;
      ar_bi <= a_real_i * b_imag_i;
      ai_br <= a_imag_i * b_real_i;

      c_real <= resize(ar_br, c_real_o'length) - resize(ai_bi, c_real_o'length);
      c_imag <= resize(ar_bi, c_imag_o'length) + resize(ai_br, c_imag_o'length);
    end if;
  end process p_complex_mult;

  -- Delays vld_i alongside the two data stages, cleared by srst_i
  p_valid : process(clk_i)
  begin
    if rising_edge(clk_i) then
      vld_z  <= vld_i;
      vld_zz <= vld_z;
      if srst_i = '1' then
        vld_z  <= '0';
        vld_zz <= '0';
      end if;
    end if;
  end process p_valid;

  c_real_o <= c_real;
  c_imag_o <= c_imag;
  vld_o    <= vld_zz;

end rtl;
