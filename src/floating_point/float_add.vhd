-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description
-- IEEE-754 single precision adder, c_o = a_i + b_i, rounded to nearest even.
--
-- Pipeline, five registers from a_i/b_i to c_o (unchanged from the previous
-- version of this module)
--   clock 1 : unpack, order the operands by magnitude, detect special values
--   clock 2 : align the smaller significand, keeping guard, round and sticky
--   clock 3 : add or subtract the significands
--   clock 4 : normalise, right by one on a carry or left after cancellation
--   clock 5 : round to nearest even, pack, override special values
--
-- Significands are carried as 24 bits (hidden bit and fraction) followed by
-- a guard, a round and a sticky bit. The sticky bit is the OR of every bit
-- shifted out during alignment, which is what makes the rounding exact.
--
-- Results
--   * subnormal inputs and outputs are supported, nothing is flushed to zero
--   * any NaN input, or +Inf + -Inf, gives the canonical quiet NaN 0x7FC00000
--   * an exact zero sum is +0, except (-0) + (-0) = -0
--   * a finite result that rounds above the largest normal gives +/-Inf
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity float_add is
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    a_i    : in  std_logic_vector(31 downto 0);
    b_i    : in  std_logic_vector(31 downto 0);
    c_o    : out std_logic_vector(31 downto 0)
  );
end float_add;

architecture rtl of float_add is

  constant EXP_MAX   : unsigned(7 downto 0) := x"FF";
  constant QUIET_NAN : std_logic_vector(31 downto 0) := x"7FC00000";

  -- significand plus guard, round and sticky bits
  constant EXT_W : positive := 27;

  -- stage 1, operands ordered so that |big| >= |small|
  signal s1_sign      : std_logic := '0';
  signal s1_sub       : std_logic := '0';
  signal s1_exp       : unsigned(7 downto 0)  := (others => '0');
  signal s1_exp_diff  : unsigned(7 downto 0)  := (others => '0');
  signal s1_big       : unsigned(23 downto 0) := (others => '0');
  signal s1_small     : unsigned(23 downto 0) := (others => '0');
  signal s1_zero_sign : std_logic := '0';
  signal s1_nan       : std_logic := '0';
  signal s1_inf       : std_logic := '0';
  signal s1_inf_sign  : std_logic := '0';

  -- stage 2, aligned significands
  signal s2_sign      : std_logic := '0';
  signal s2_sub       : std_logic := '0';
  signal s2_exp       : unsigned(7 downto 0) := (others => '0');
  signal s2_big       : unsigned(EXT_W-1 downto 0) := (others => '0');
  signal s2_small     : unsigned(EXT_W-1 downto 0) := (others => '0');
  signal s2_zero_sign : std_logic := '0';
  signal s2_nan       : std_logic := '0';
  signal s2_inf       : std_logic := '0';
  signal s2_inf_sign  : std_logic := '0';

  -- stage 3, sum with one carry bit
  signal s3_sign      : std_logic := '0';
  signal s3_exp       : unsigned(7 downto 0) := (others => '0');
  signal s3_sum       : unsigned(EXT_W downto 0) := (others => '0');
  signal s3_zero_sign : std_logic := '0';
  signal s3_nan       : std_logic := '0';
  signal s3_inf       : std_logic := '0';
  signal s3_inf_sign  : std_logic := '0';

  -- stage 4, normalised significand, exponent one bit wider for overflow
  signal s4_sign      : std_logic := '0';
  signal s4_exp       : unsigned(8 downto 0) := (others => '0');
  signal s4_norm      : unsigned(EXT_W-1 downto 0) := (others => '0');
  signal s4_zero      : std_logic := '0';
  signal s4_zero_sign : std_logic := '0';
  signal s4_nan       : std_logic := '0';
  signal s4_inf       : std_logic := '0';
  signal s4_inf_sign  : std_logic := '0';

  -- stage 5, packed result
  signal result : std_logic_vector(31 downto 0) := (others => '0');

begin

  -- Clock 1. Splits both inputs into sign, exponent and significand, adding
  -- the hidden bit for normal numbers. A subnormal is treated as exponent 1
  -- with a hidden 0, so the exponent difference needs no special case.
  -- The operand with the larger magnitude is routed to "big"; comparing
  -- bits 30..0 as an unsigned number orders IEEE-754 magnitudes.
  p_unpack : process(clk_i)
    variable a_nan, b_nan : boolean;
    variable a_inf, b_inf : boolean;
    variable swap         : boolean;
    variable big, small   : std_logic_vector(31 downto 0);
    variable big_exp      : unsigned(7 downto 0);
    variable small_exp    : unsigned(7 downto 0);
  begin
    if rising_edge(clk_i) then
      a_nan := unsigned(a_i(30 downto 23)) = EXP_MAX and unsigned(a_i(22 downto 0)) /= 0;
      b_nan := unsigned(b_i(30 downto 23)) = EXP_MAX and unsigned(b_i(22 downto 0)) /= 0;
      a_inf := unsigned(a_i(30 downto 23)) = EXP_MAX and unsigned(a_i(22 downto 0)) = 0;
      b_inf := unsigned(b_i(30 downto 23)) = EXP_MAX and unsigned(b_i(22 downto 0)) = 0;

      swap := unsigned(b_i(30 downto 0)) > unsigned(a_i(30 downto 0));
      if swap then
        big   := b_i;
        small := a_i;
      else
        big   := a_i;
        small := b_i;
      end if;

      big_exp   := unsigned(big(30 downto 23));
      small_exp := unsigned(small(30 downto 23));
      if big_exp = 0 then
        s1_big  <= '0' & unsigned(big(22 downto 0));
        big_exp := to_unsigned(1, 8);
      else
        s1_big  <= '1' & unsigned(big(22 downto 0));
      end if;
      if small_exp = 0 then
        s1_small  <= '0' & unsigned(small(22 downto 0));
        small_exp := to_unsigned(1, 8);
      else
        s1_small  <= '1' & unsigned(small(22 downto 0));
      end if;

      s1_sign      <= big(31);
      s1_sub       <= big(31) xor small(31);
      s1_exp       <= big_exp;
      s1_exp_diff  <= big_exp - small_exp;
      s1_zero_sign <= a_i(31) and b_i(31);

      s1_nan      <= '0';
      s1_inf      <= '0';
      s1_inf_sign <= '0';
      if a_nan or b_nan or (a_inf and b_inf and a_i(31) /= b_i(31)) then
        s1_nan <= '1';
      elsif a_inf then
        s1_inf      <= '1';
        s1_inf_sign <= a_i(31);
      elsif b_inf then
        s1_inf      <= '1';
        s1_inf_sign <= b_i(31);
      end if;

      if srst_i = '1' then
        s1_big   <= (others => '0');
        s1_small <= (others => '0');
        s1_exp   <= (others => '0');
        s1_nan   <= '0';
        s1_inf   <= '0';
      end if;
    end if;
  end process p_unpack;

  -- Clock 2. Shifts the smaller significand right by the exponent
  -- difference. Every bit that falls off the end is ORed into the sticky
  -- bit, so the rounding stage can tell an exact half from just above it.
  p_align : process(clk_i)
    variable ext     : unsigned(EXT_W-1 downto 0);
    variable shifted : unsigned(EXT_W-1 downto 0);
    variable sticky  : std_logic;
    variable shift   : natural range 0 to 255;
  begin
    if rising_edge(clk_i) then
      ext   := s1_small & "000";
      shift := to_integer(s1_exp_diff);
      if shift >= EXT_W then
        shifted := (others => '0');
        if ext /= 0 then
          sticky := '1';
        else
          sticky := '0';
        end if;
      else
        shifted := shift_right(ext, shift);
        sticky  := '0';
        for i in 0 to EXT_W-1 loop
          if i < shift and ext(i) = '1' then
            sticky := '1';
          end if;
        end loop;
      end if;
      shifted(0) := shifted(0) or sticky;

      s2_big       <= s1_big & "000";
      s2_small     <= shifted;
      s2_sign      <= s1_sign;
      s2_sub       <= s1_sub;
      s2_exp       <= s1_exp;
      s2_zero_sign <= s1_zero_sign;
      s2_nan       <= s1_nan;
      s2_inf       <= s1_inf;
      s2_inf_sign  <= s1_inf_sign;

      if srst_i = '1' then
        s2_big   <= (others => '0');
        s2_small <= (others => '0');
        s2_exp   <= (others => '0');
        s2_nan   <= '0';
        s2_inf   <= '0';
      end if;
    end if;
  end process p_align;

  -- Clock 3. Adds the aligned significands, or subtracts them when the signs
  -- differ. As |big| >= |small| the difference is never negative, and the
  -- result takes the sign of the bigger operand.
  p_add : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if s2_sub = '1' then
        s3_sum <= ('0' & s2_big) - ('0' & s2_small);
      else
        s3_sum <= ('0' & s2_big) + ('0' & s2_small);
      end if;
      s3_sign      <= s2_sign;
      s3_exp       <= s2_exp;
      s3_zero_sign <= s2_zero_sign;
      s3_nan       <= s2_nan;
      s3_inf       <= s2_inf;
      s3_inf_sign  <= s2_inf_sign;

      if srst_i = '1' then
        s3_sum <= (others => '0');
        s3_exp <= (others => '0');
        s3_nan <= '0';
        s3_inf <= '0';
      end if;
    end if;
  end process p_add;

  -- Clock 4. Brings the hidden bit back to bit 26. A carry shifts right by
  -- one, folding the lost bit into sticky. Otherwise the sum is shifted left
  -- by its leading zero count, but never below exponent 1, so a result too
  -- small for a normal number is left as a subnormal.
  p_normalise : process(clk_i)
    variable lz        : natural range 0 to EXT_W;
    variable max_shift : natural range 0 to 254;
    variable shift     : natural range 0 to EXT_W;
  begin
    if rising_edge(clk_i) then
      -- the exponent may not drop below 1, the subnormal exponent
      if s3_exp > 1 then
        max_shift := to_integer(s3_exp) - 1;
      else
        max_shift := 0;
      end if;

      if s3_sum(EXT_W) = '1' then
        s4_norm    <= s3_sum(EXT_W downto 1);
        s4_norm(0) <= s3_sum(1) or s3_sum(0);
        s4_exp     <= ('0' & s3_exp) + 1;
      else
        lz := EXT_W;
        for i in 0 to EXT_W-1 loop
          if s3_sum(i) = '1' then
            lz := EXT_W-1 - i;
          end if;
        end loop;
        if lz < max_shift then
          shift := lz;
        else
          shift := max_shift;
        end if;
        s4_norm <= shift_left(s3_sum(EXT_W-1 downto 0), shift);
        s4_exp  <= ('0' & s3_exp) - shift;
      end if;

      if s3_sum = 0 then
        s4_zero <= '1';
      else
        s4_zero <= '0';
      end if;
      s4_sign      <= s3_sign;
      s4_zero_sign <= s3_zero_sign;
      s4_nan       <= s3_nan;
      s4_inf       <= s3_inf;
      s4_inf_sign  <= s3_inf_sign;

      if srst_i = '1' then
        s4_norm <= (others => '0');
        s4_exp  <= (others => '0');
        s4_zero <= '1';
        s4_nan  <= '0';
        s4_inf  <= '0';
      end if;
    end if;
  end process p_normalise;

  -- Clock 5. Rounds to nearest, ties to even: round up when the guard bit is
  -- set and any lower bit, or the result LSB, is set. Rounding can carry into
  -- a new exponent, lift a subnormal into the normal range, or overflow to
  -- infinity. Special values found in clock 1 override the datapath.
  p_round_pack : process(clk_i)
    variable sig      : unsigned(24 downto 0);
    variable exp      : unsigned(8 downto 0);
    variable round_up : std_logic;
  begin
    if rising_edge(clk_i) then
      round_up := s4_norm(2) and (s4_norm(1) or s4_norm(0) or s4_norm(3));
      sig      := ('0' & s4_norm(EXT_W-1 downto 3)) + round_up;
      exp      := s4_exp;
      if sig(24) = '1' then
        exp := exp + 1;
      elsif sig(23) = '0' then
        exp := (others => '0'); -- subnormal
      end if;

      if s4_nan = '1' then
        result <= QUIET_NAN;
      elsif s4_inf = '1' then
        result <= s4_inf_sign & x"FF" & 23x"0";
      elsif s4_zero = '1' then
        result <= s4_zero_sign & 31x"0";
      elsif exp >= 255 then
        result <= s4_sign & x"FF" & 23x"0";
      else
        result <= s4_sign & std_logic_vector(exp(7 downto 0)) & std_logic_vector(sig(22 downto 0));
      end if;

      if srst_i = '1' then
        result <= (others => '0');
      end if;
    end if;
  end process p_round_pack;

  c_o <= result;

end rtl;
