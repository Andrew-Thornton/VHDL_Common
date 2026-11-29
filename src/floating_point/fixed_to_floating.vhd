-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description
-- Converts a signed fixed point number, sfixed(INT_BITS-1 downto -FRAC_BITS),
-- into IEEE-754 single precision, rounded to nearest even.
--
-- Pipeline, three registers from a_i to c_o (unchanged from the previous
-- version of this module)
--   clock 1 : sign and magnitude
--   clock 2 : position of the leading one
--   clock 3 : normalise, round to nearest even, pack
--
-- An input of W = INT_BITS + FRAC_BITS bits has at most W significant bits.
-- Up to 24 of them fit the single precision significand exactly; beyond that
-- the remainder is rounded with a guard and a sticky bit.
--
-- Every result is a normal number or zero, which the generics are checked
-- for at elaboration: the largest magnitude 2**(INT_BITS-1) needs
-- INT_BITS <= 128, and the smallest 2**-FRAC_BITS needs FRAC_BITS <= 126.
-- Zero converts to +0.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.fixed_pkg.all;

entity fixed_to_floating is
  generic(
    INT_BITS  : natural;
    FRAC_BITS : natural
  );
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    a_i    : in  sfixed(INT_BITS-1 downto -FRAC_BITS);
    c_o    : out std_logic_vector(31 downto 0)
  );
end fixed_to_floating;

architecture rtl of fixed_to_floating is

  constant W    : positive := INT_BITS + FRAC_BITS;
  constant BIAS : natural  := 127;

  -- normalised magnitude padded so a guard and a sticky bit always exist
  constant EXT_W : positive := maximum(W, 26);

  -- clock 1, sign and magnitude
  signal s1_sign : std_logic := '0';
  signal s1_mag  : unsigned(W-1 downto 0) := (others => '0');

  -- clock 2, magnitude and the bit index of its leading one
  signal s2_sign : std_logic := '0';
  signal s2_mag  : unsigned(W-1 downto 0) := (others => '0');
  signal s2_lz   : natural range 0 to W := W;

  -- clock 3, packed result
  signal result : std_logic_vector(31 downto 0) := (others => '0');

begin

  assert W >= 1
    report "fixed_to_floating: INT_BITS + FRAC_BITS must be at least 1" severity failure;
  assert INT_BITS <= 128
    report "fixed_to_floating: INT_BITS > 128 can overflow single precision" severity failure;
  assert FRAC_BITS <= 126
    report "fixed_to_floating: FRAC_BITS > 126 gives subnormal results" severity failure;

  -- Clock 1. Splits the input into a sign and a W bit magnitude. The most
  -- negative input, -2**(INT_BITS-1), has magnitude 2**(W-1), which still
  -- fits in W unsigned bits.
  p_magnitude : process(clk_i)
    variable value : signed(W-1 downto 0);
  begin
    if rising_edge(clk_i) then
      value   := signed(to_slv(a_i));
      s1_sign <= value(W-1);
      if value(W-1) = '1' then
        s1_mag <= unsigned(not value) + 1;
      else
        s1_mag <= unsigned(value);
      end if;

      if srst_i = '1' then
        s1_sign <= '0';
        s1_mag  <= (others => '0');
      end if;
    end if;
  end process p_magnitude;

  -- Clock 2. Counts the leading zeros of the magnitude. A count of W means
  -- the input was zero.
  p_leading_one : process(clk_i)
    variable lz : natural range 0 to W;
  begin
    if rising_edge(clk_i) then
      lz := W;
      for i in 0 to W-1 loop
        if s1_mag(i) = '1' then
          lz := W-1 - i;
        end if;
      end loop;
      s2_lz   <= lz;
      s2_mag  <= s1_mag;
      s2_sign <= s1_sign;

      if srst_i = '1' then
        s2_lz   <= W;
        s2_mag  <= (others => '0');
        s2_sign <= '0';
      end if;
    end if;
  end process p_leading_one;

  -- Clock 3. Shifts the leading one to the top, takes 24 significand bits,
  -- and rounds the rest to nearest even. Rounding up from all ones carries
  -- into the next exponent with a zero fraction. The leading one at bit
  -- W-1-lz is worth 2**(INT_BITS-1-lz), which sets the exponent.
  p_round_pack : process(clk_i)
    variable norm     : unsigned(EXT_W-1 downto 0);
    variable sig      : unsigned(24 downto 0);
    variable sticky   : std_logic;
    variable exponent : integer range -256 to 511;
  begin
    if rising_edge(clk_i) then
      norm := shift_left(resize(s2_mag, EXT_W), EXT_W - W + s2_lz);

      sticky := '0';
      if norm(EXT_W-26 downto 0) /= 0 then
        sticky := '1';
      end if;
      sig := ('0' & norm(EXT_W-1 downto EXT_W-24))
             + (norm(EXT_W-25) and (sticky or norm(EXT_W-24)));

      exponent := INT_BITS - 1 - s2_lz + BIAS;
      if sig(24) = '1' then
        exponent := exponent + 1;
      end if;

      if s2_lz = W then
        result <= (others => '0');
      else
        result <= s2_sign & std_logic_vector(to_unsigned(exponent, 8)) & std_logic_vector(sig(22 downto 0));
      end if;

      if srst_i = '1' then
        result <= (others => '0');
      end if;
    end if;
  end process p_round_pack;

  c_o <= result;

end rtl;
