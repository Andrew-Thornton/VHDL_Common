-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description
-- IEEE-754 single precision multiplier, c_o = a_i * b_i, rounded to nearest
-- even.
--
-- Pipeline, seven registers from a_i/b_i to c_o (unchanged from the previous
-- version of this module)
--   clock 1   : unpack, detect special values, result sign
--   clock 2-3 : 24 x 24 significand multiply, registered twice so synthesis
--               can map the pipeline into DSP blocks; exponent sum
--   clock 4   : leading zero count, normalising shift and exponent
--   clock 5   : normalising shift, left for a subnormal operand or right
--               (with sticky) for a subnormal result
--   clock 6   : round to nearest even
--   clock 7   : pack, override special values
--
-- The product P of two 24 bit significands is 48 bits, value P * 2**-46.
-- It is shifted so its leading one lands on bit 47; bits 47..24 are the
-- result significand, bit 23 the guard bit, and bits 22..0 plus anything
-- shifted out to the right form the sticky bit.
--
-- Results
--   * subnormal inputs and outputs are supported, nothing is flushed to zero
--   * any NaN input, or Inf * 0, gives the canonical quiet NaN 0x7FC00000
--   * zeros and infinities carry the XOR of the input signs
--   * a result above the largest normal after rounding gives +/-Inf
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

entity float_mult is
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    a_i    : in  std_logic_vector(31 downto 0);
    b_i    : in  std_logic_vector(31 downto 0);
    c_o    : out std_logic_vector(31 downto 0)
  );
end float_mult;

architecture rtl of float_mult is

  constant EXP_MAX   : unsigned(7 downto 0) := x"FF";
  constant QUIET_NAN : std_logic_vector(31 downto 0) := x"7FC00000";
  constant BIAS      : natural := 127;

  -- the exponent carried through the pipeline, signed as it can drop below 1
  subtype exp_t is signed(10 downto 0);

  -- special value flags and result sign, delayed alongside the datapath
  type flags_t is record
    sign : std_logic;
    nan  : std_logic;
    inf  : std_logic;
    zero : std_logic;
  end record flags_t;
  constant FLAGS_RESET : flags_t := (others => '0');
  type flags_array_t is array (natural range <>) of flags_t;

  -- s1_flags is formed in clock 1, flags(k) lines up with clock k
  signal s1_flags : flags_t := FLAGS_RESET;
  signal flags    : flags_array_t(2 to 6) := (others => FLAGS_RESET);

  -- clock 1, unpacked operands
  signal s1_mant_a : unsigned(23 downto 0) := (others => '0');
  signal s1_mant_b : unsigned(23 downto 0) := (others => '0');
  signal s1_exp_a  : unsigned(7 downto 0)  := (others => '0');
  signal s1_exp_b  : unsigned(7 downto 0)  := (others => '0');

  -- clocks 2 and 3, product and biased exponent of the product
  signal s2_prod : unsigned(47 downto 0) := (others => '0');
  signal s2_exp  : exp_t := (others => '0');
  signal s3_prod : unsigned(47 downto 0) := (others => '0');
  signal s3_exp  : exp_t := (others => '0');

  -- clock 4, shift to apply, positive is left
  signal s4_prod  : unsigned(47 downto 0) := (others => '0');
  signal s4_shift : integer range -128 to 64 := 0;
  signal s4_exp   : exp_t := (others => '0');

  -- clock 5, significand, guard and sticky
  signal s5_sig    : unsigned(23 downto 0) := (others => '0');
  signal s5_guard  : std_logic := '0';
  signal s5_sticky : std_logic := '0';
  signal s5_exp    : exp_t := (others => '0');

  -- clock 6, rounded finite result
  signal s6_overflow : std_logic := '0';
  signal s6_exp      : unsigned(7 downto 0)  := (others => '0');
  signal s6_frac     : unsigned(22 downto 0) := (others => '0');

  -- clock 7, packed result
  signal result : std_logic_vector(31 downto 0) := (others => '0');

begin

  -- Clock 1. Splits both inputs into exponent and significand, adding the
  -- hidden bit for normal numbers. A subnormal is treated as exponent 1 with
  -- a hidden 0. Also flags NaN, Inf and zero results and forms the sign.
  p_unpack : process(clk_i)
    variable a_nan, b_nan   : boolean;
    variable a_inf, b_inf   : boolean;
    variable a_zero, b_zero : boolean;
  begin
    if rising_edge(clk_i) then
      a_nan  := unsigned(a_i(30 downto 23)) = EXP_MAX and unsigned(a_i(22 downto 0)) /= 0;
      b_nan  := unsigned(b_i(30 downto 23)) = EXP_MAX and unsigned(b_i(22 downto 0)) /= 0;
      a_inf  := unsigned(a_i(30 downto 23)) = EXP_MAX and unsigned(a_i(22 downto 0)) = 0;
      b_inf  := unsigned(b_i(30 downto 23)) = EXP_MAX and unsigned(b_i(22 downto 0)) = 0;
      a_zero := unsigned(a_i(30 downto 0)) = 0;
      b_zero := unsigned(b_i(30 downto 0)) = 0;

      if unsigned(a_i(30 downto 23)) = 0 then
        s1_mant_a <= '0' & unsigned(a_i(22 downto 0));
        s1_exp_a  <= to_unsigned(1, 8);
      else
        s1_mant_a <= '1' & unsigned(a_i(22 downto 0));
        s1_exp_a  <= unsigned(a_i(30 downto 23));
      end if;
      if unsigned(b_i(30 downto 23)) = 0 then
        s1_mant_b <= '0' & unsigned(b_i(22 downto 0));
        s1_exp_b  <= to_unsigned(1, 8);
      else
        s1_mant_b <= '1' & unsigned(b_i(22 downto 0));
        s1_exp_b  <= unsigned(b_i(30 downto 23));
      end if;

      s1_flags      <= FLAGS_RESET;
      s1_flags.sign <= a_i(31) xor b_i(31);
      if a_nan or b_nan or (a_inf and b_zero) or (b_inf and a_zero) then
        s1_flags.nan <= '1';
      elsif a_inf or b_inf then
        s1_flags.inf <= '1';
      elsif a_zero or b_zero then
        s1_flags.zero <= '1';
      end if;

      if srst_i = '1' then
        s1_mant_a <= (others => '0');
        s1_mant_b <= (others => '0');
        s1_exp_a  <= (others => '0');
        s1_exp_b  <= (others => '0');
        s1_flags  <= FLAGS_RESET;
      end if;
    end if;
  end process p_unpack;

  -- Clocks 2 and 3. Multiplies the significands and forms the biased
  -- exponent of the product, exp_a + exp_b - 127. The product is registered
  -- twice so synthesis can absorb both registers into the DSP pipeline.
  p_multiply : process(clk_i)
  begin
    if rising_edge(clk_i) then
      s2_prod <= s1_mant_a * s1_mant_b;
      s2_exp  <= signed(resize(s1_exp_a, 11)) + signed(resize(s1_exp_b, 11)) - BIAS;
      s3_prod <= s2_prod;
      s3_exp  <= s2_exp;

      if srst_i = '1' then
        s2_prod <= (others => '0');
        s2_exp  <= (others => '0');
        s3_prod <= (others => '0');
        s3_exp  <= (others => '0');
      end if;
    end if;
  end process p_multiply;

  -- Clock 4. Counts the leading zeros of the product. Shifting left by that
  -- count gives exponent exp + 1 - lz; if that is below 1 the result is
  -- subnormal, the exponent is held at 1 and the shift becomes exp, which is
  -- a right shift when exp is negative.
  p_shift_amount : process(clk_i)
    variable lz : natural range 0 to 48;
  begin
    if rising_edge(clk_i) then
      lz := 48;
      for i in 0 to 47 loop
        if s3_prod(i) = '1' then
          lz := 47 - i;
        end if;
      end loop;

      if s3_exp >= lz then
        s4_shift <= lz;
        s4_exp   <= s3_exp + 1 - lz;
      else
        -- subnormal result, a shift beyond 50 only feeds the sticky bit
        if s3_exp < -50 then
          s4_shift <= -50;
        else
          s4_shift <= to_integer(s3_exp);
        end if;
        s4_exp <= to_signed(1, exp_t'length);
      end if;
      s4_prod <= s3_prod;

      if srst_i = '1' then
        s4_prod  <= (others => '0');
        s4_shift <= 0;
        s4_exp   <= (others => '0');
      end if;
    end if;
  end process p_shift_amount;

  -- Clock 5. Applies the shift. A right shift folds every bit that falls off
  -- the end into sticky, along with the bits below the guard bit.
  p_shift : process(clk_i)
    variable shifted : unsigned(47 downto 0);
    variable sticky  : std_logic;
  begin
    if rising_edge(clk_i) then
      sticky := '0';
      if s4_shift >= 0 then
        shifted := shift_left(s4_prod, s4_shift);
      else
        shifted := shift_right(s4_prod, -s4_shift);
        for i in 0 to 47 loop
          if i < -s4_shift and s4_prod(i) = '1' then
            sticky := '1';
          end if;
        end loop;
      end if;
      if shifted(22 downto 0) /= 0 then
        sticky := '1';
      end if;

      s5_sig    <= shifted(47 downto 24);
      s5_guard  <= shifted(23);
      s5_sticky <= sticky;
      s5_exp    <= s4_exp;

      if srst_i = '1' then
        s5_sig    <= (others => '0');
        s5_guard  <= '0';
        s5_sticky <= '0';
        s5_exp    <= (others => '0');
      end if;
    end if;
  end process p_shift;

  -- Clock 6. Rounds to nearest, ties to even. A rounding carry moves to the
  -- next exponent and can lift a subnormal into the normal range. Exponents
  -- of 255 and above overflow to infinity.
  p_round : process(clk_i)
    variable sig : unsigned(24 downto 0);
    variable exp : exp_t;
  begin
    if rising_edge(clk_i) then
      sig := ('0' & s5_sig) + (s5_guard and (s5_sticky or s5_sig(0)));
      exp := s5_exp;
      if sig(24) = '1' then
        exp := exp + 1;
      end if;

      if exp >= 255 then
        s6_overflow <= '1';
      else
        s6_overflow <= '0';
      end if;
      if sig(24) = '0' and sig(23) = '0' then
        s6_exp <= (others => '0'); -- subnormal
      else
        s6_exp <= unsigned(exp(7 downto 0));
      end if;
      s6_frac <= sig(22 downto 0);

      if srst_i = '1' then
        s6_overflow <= '0';
        s6_exp      <= (others => '0');
        s6_frac     <= (others => '0');
      end if;
    end if;
  end process p_round;

  -- Clock 7. Packs the result, letting NaN, Inf, zero and overflow found
  -- earlier override the datapath.
  p_pack : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if flags(6).nan = '1' then
        result <= QUIET_NAN;
      elsif flags(6).inf = '1' or s6_overflow = '1' then
        result <= flags(6).sign & x"FF" & 23x"0";
      elsif flags(6).zero = '1' then
        result <= flags(6).sign & 31x"0";
      else
        result <= flags(6).sign & std_logic_vector(s6_exp) & std_logic_vector(s6_frac);
      end if;

      if srst_i = '1' then
        result <= (others => '0');
      end if;
    end if;
  end process p_pack;

  -- Delays the special value flags so flags(k) lines up with clock k
  p_flags : process(clk_i)
  begin
    if rising_edge(clk_i) then
      flags(2)      <= s1_flags;
      flags(3 to 6) <= flags(2 to 5);
      if srst_i = '1' then
        flags <= (others => FLAGS_RESET);
      end if;
    end if;
  end process p_flags;

  c_o <= result;

end rtl;
