-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- Atan2 CORDIC
-- A pipelined CORDIC in vectoring mode, phase_o = atan2(imag_i, real_i).
--
-- phase_o is in units of pi: a signed fraction where 2**(OUTPUT_DATA_W-1)
-- would be +pi, so the range is [-pi, pi). +pi and -pi are the same angle
-- and both come out as -pi. atan2(0, 0) is defined as 0.
--
-- Pipeline, ITERATIONS + 2 clocks from vld_i to vld_o
--   clock 1                : fold the left half plane onto the right by
--                            negating the vector, which is a rotation by pi
--   clocks 2..ITERATIONS+1 : one micro-rotation per clock, rotation i by
--                            +/-atan(2**-i), driving y towards zero
--   clock ITERATIONS+2     : add back the pi from the fold
--
-- Internal width
-- After the fold |x|, |y| <= 2**(INPUT_DATA_W-1), and the rotations grow the
-- vector by the CORDIC gain of about 1.647, so x reaches
-- 1.647 * sqrt(2) * 2**(INPUT_DATA_W-1) < 2**(INPUT_DATA_W+1). Two extra MSBs
-- hold that, including the negation of the most negative input. FRAC_GUARD
-- extra LSBs keep the truncation in each shift from building up over the
-- iterations.
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.all;

entity atan2_cordic is
  generic(
    ITERATIONS         : positive := 16;
    INPUT_DATA_W       : positive := 16;
    OUTPUT_DATA_W      : positive := 32
  );
  port(
    clk_i   : in  std_logic;
    srst_i  : in  std_logic;
    real_i  : in  signed(INPUT_DATA_W-1 downto 0);
    imag_i  : in  signed(INPUT_DATA_W-1 downto 0);
    vld_i   : in  std_logic := '1';
    phase_o : out signed(OUTPUT_DATA_W-1 downto 0);
    vld_o   : out std_logic
  );
end atan2_cordic;

architecture rtl of atan2_cordic is

  constant FRAC_GUARD : positive := ceil_log2(ITERATIONS) + 1;
  constant XY_W       : positive := INPUT_DATA_W + 2 + FRAC_GUARD;

  type array_signed_t is array (natural range <>) of signed;
  subtype xy_t    is signed(XY_W-1 downto 0);
  subtype phase_t is signed(OUTPUT_DATA_W-1 downto 0);

  -- atan(2**-i) / pi for i = 0 to 31, as double precision literals. These
  -- are not computed with math_real.arctan, which some simulators only
  -- evaluate to about 8 significant digits. Beyond i = 31, atan(2**-i) equals
  -- 2**-i to double precision.
  type real_array_t is array (natural range <>) of real;
  constant ATAN_OVER_PI : real_array_t(0 to 31) := (
    0.25,
    0.14758361765043326,
    0.07797913037736932,
    0.039583424160565546,
    0.01986852430554084,
    0.009943947823589275,
    0.0049731872789504136,
    0.0024867453936697394,
    0.0012433916687141005,
    0.0006216982059233716,
    0.0003108493994100204,
    0.00015542473676113155,
    7.771237301258342e-05,
    3.8856187085293995e-05,
    1.9428093615022284e-05,
    9.714046816558053e-06,
    4.85702340940989e-06,
    2.428511704846303e-06,
    1.2142558524408213e-06,
    6.071279262226194e-07,
    3.0356396311158577e-07,
    1.517819815558274e-07,
    7.589099077791801e-08,
    3.7945495388959543e-08,
    1.897274769447984e-08,
    9.486373847239929e-09,
    4.743186923619965e-09,
    2.371593461809983e-09,
    1.1857967309049915e-09,
    5.928983654524958e-10,
    2.964491827262479e-10,
    1.4822459136312394e-10
  );

  -- x in [0, 1) rounded to nearest in the phase_o format, built one bit at a
  -- time. Doubling and subtracting 1.0 are exact in floating point, so this
  -- is exact for any OUTPUT_DATA_W.
  function to_phase(x : real) return phase_t is
    variable frac   : real := x;
    variable result : phase_t := (others => '0');
  begin
    for b in OUTPUT_DATA_W-2 downto 0 loop
      frac := frac * 2.0;
      if frac >= 1.0 then
        result(b) := '1';
        frac      := frac - 1.0;
      end if;
    end loop;
    if frac >= 0.5 then
      result := result + 1;
    end if;
    return result;
  end function to_phase;

  -- atan(2**-i) / pi for each micro-rotation, in the phase_o format
  function gen_atan2_theta_table(iters : positive) return array_signed_t is
    variable theta_table : array_signed_t(0 to iters-1)(OUTPUT_DATA_W-1 downto 0);
  begin
    for i in 0 to iters-1 loop
      if i <= ATAN_OVER_PI'high then
        theta_table(i) := to_phase(ATAN_OVER_PI(i));
      else
        theta_table(i) := to_phase(2.0**(-i) * MATH_1_OVER_PI);
      end if;
    end loop;
    return theta_table;
  end function;

  constant theta_table : array_signed_t(0 to ITERATIONS-1)(OUTPUT_DATA_W-1 downto 0) := gen_atan2_theta_table(ITERATIONS);

  -- folded vector, the input to micro-rotation 0, and whether it was
  -- folded or was zero
  signal fold_x    : xy_t := (others => '0');
  signal fold_y    : xy_t := (others => '0');
  signal fold_neg  : std_logic := '0';
  signal fold_zero : std_logic := '0';

  -- index i holds the vector and angle after micro-rotation i-1
  signal x_s     : array_signed_t(1 to ITERATIONS)(XY_W-1 downto 0) := (others => (others => '0'));
  signal y_s     : array_signed_t(1 to ITERATIONS)(XY_W-1 downto 0) := (others => (others => '0'));
  signal theta_s : array_signed_t(1 to ITERATIONS)(OUTPUT_DATA_W-1 downto 0) := (others => (others => '0'));

  -- fold_neg and fold_zero delayed alongside x_s
  signal folded_sr : std_logic_vector(1 to ITERATIONS) := (others => '0');
  signal zero_sr   : std_logic_vector(1 to ITERATIONS) := (others => '0');
  signal vld_sr    : std_logic_vector(0 to ITERATIONS+1) := (others => '0');

  signal phase : phase_t := (others => '0');

begin

  -- Folds vectors with a negative real part into the right half plane by
  -- negating both parts, a rotation by pi that p_unfold adds back. The
  -- CORDIC then only needs to cover -pi/2 < angle <= pi/2. The inputs are
  -- widened to XY_W first, so negating the most negative value is exact.
  p_fold : process(clk_i)
    variable re, im : xy_t;
  begin
    if rising_edge(clk_i) then
      re := shift_left(resize(real_i, XY_W), FRAC_GUARD);
      im := shift_left(resize(imag_i, XY_W), FRAC_GUARD);
      if real_i(INPUT_DATA_W-1) = '1' then
        fold_x   <= -re;
        fold_y   <= -im;
        fold_neg <= '1';
      else
        fold_x   <= re;
        fold_y   <= im;
        fold_neg <= '0';
      end if;
      if real_i = 0 and imag_i = 0 then
        fold_zero <= '1';
      else
        fold_zero <= '0';
      end if;
    end if;
  end process p_fold;

  -- One micro-rotation per pipeline stage. Rotation i turns the vector by
  -- atan(2**-i) towards the positive real axis, clockwise when y is above
  -- it, and accumulates the angle turned.
  p_rotate : process(clk_i)
    variable x_in, y_in : xy_t;
    variable theta_in   : phase_t;
  begin
    if rising_edge(clk_i) then
      for i in 0 to ITERATIONS-1 loop
        if i = 0 then
          x_in     := fold_x;
          y_in     := fold_y;
          theta_in := (others => '0');
        else
          x_in     := x_s(i);
          y_in     := y_s(i);
          theta_in := theta_s(i);
        end if;
        if y_in > 0 then
          x_s(i+1)     <= x_in + shift_right(y_in, i);
          y_s(i+1)     <= y_in - shift_right(x_in, i);
          theta_s(i+1) <= theta_in + theta_table(i);
        else
          x_s(i+1)     <= x_in - shift_right(y_in, i);
          y_s(i+1)     <= y_in + shift_right(x_in, i);
          theta_s(i+1) <= theta_in - theta_table(i);
        end if;
      end loop;
      folded_sr <= fold_neg  & folded_sr(1 to ITERATIONS-1);
      zero_sr   <= fold_zero & zero_sr(1 to ITERATIONS-1);
    end if;
  end process p_rotate;

  -- Adds back the pi removed by p_fold. In this format pi is half the full
  -- range, so the addition wraps: a folded angle in (-pi/2, 0] lands in
  -- (pi/2, pi] and one in (0, pi/2) lands in (-pi, -pi/2). A zero input
  -- gives a zero phase.
  p_unfold : process(clk_i)
    constant PI_PHASE : phase_t := ('1', others => '0');
  begin
    if rising_edge(clk_i) then
      if zero_sr(ITERATIONS) = '1' then
        phase <= (others => '0');
      elsif folded_sr(ITERATIONS) = '1' then
        phase <= theta_s(ITERATIONS) + PI_PHASE;
      else
        phase <= theta_s(ITERATIONS);
      end if;
      if srst_i = '1' then
        phase <= (others => '0');
      end if;
    end if;
  end process p_unfold;

  -- Delays vld_i by the ITERATIONS + 2 clocks of the pipeline
  p_valid : process(clk_i)
  begin
    if rising_edge(clk_i) then
      vld_sr(0)                 <= vld_i;
      vld_sr(1 to ITERATIONS+1) <= vld_sr(0 to ITERATIONS);
      if srst_i = '1' then
        vld_sr <= (others => '0');
      end if;
    end if;
  end process p_valid;

  phase_o <= phase;
  vld_o   <= vld_sr(ITERATIONS+1);

end rtl;
