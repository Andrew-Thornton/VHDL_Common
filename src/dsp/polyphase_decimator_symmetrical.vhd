-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- Polyphase decimate-by-2 FIR filter for symmetric coefficients, with
-- time-shared multipliers and the mirrored taps sharing one product
--
-- COEFFICIENTS must be symmetric, h[j] = h[TAPS-1-j], as in a linear phase
-- filter; elaboration fails otherwise. For any other filter use
-- polyphase_decimator, which has the same ports and gives the same outputs.
--
-- The filter h (COEFFICIENTS, TAPS long) is split into two polyphase branches
--   even input samples x[2m]   are filtered by the odd  taps h[1], h[3], ...
--   odd  input samples x[2m+1] are filtered by the even taps h[0], h[2], ...
-- and one output is produced for every pair of inputs
--
--   y[m] = sum_k h[2k+1]*x[2m-2k] + sum_k h[2k]*x[2m+1-2k]
--
-- which is the full rate FIR output at input sample 2m+1. The first valid
-- input after reset is sample 0 (even), so the output follows every odd input.
--
-- Products
-- The products of a pair are listed at elaboration from the first half of
-- the taps, taking two savings from the coefficients:
--   * tap j and its mirror TAPS-1-j share one product of the summed samples,
--     h[j]*(x_a + x_b). The centre tap of an odd length filter has no mirror.
--   * a zero coefficient needs no product. A half-band filter is zero at
--     every other tap, which leaves one branch with only its centre tap.
-- PRODUCTS is the number left. For the PG269 FIR1A half-band, 59 taps need
-- 16 products: 15 symmetric pairs and the centre tap.
--
-- Multiplier sharing
-- Inputs arrive at most once every CLOCKS_PER_INPUT clocks, so a pair takes
-- at least 2*CLOCKS_PER_INPUT clocks. Its products are spread over the clocks
-- after its odd input
--
--   MULTIPLIERS = ceil(PRODUCTS / (2*CLOCKS_PER_INPUT))
--   SLOTS       = ceil(PRODUCTS / MULTIPLIERS)    (clocks per pair, <= 2*CPI)
--
-- With an input every CLOCKS_PER_INPUT clocks an output is produced every
-- 2*CLOCKS_PER_INPUT clocks.
--
-- The next even input can arrive while a pair is still being read. It shifts
-- the even delay line by one, so reads after it add one to their even index;
-- the even line has one spare entry for this. The next odd input cannot
-- arrive before the last slot.
--
-- Pipeline, per pair
--   clock 0          : odd vld_i, sample written into its delay line
--   clocks 1..SLOTS  : slot s operands selected, mirrored samples pre-added
--   +1 clock         : MULTIPLIERS products registered
--   +1 clock         : products summed and accumulated, output on the last
-- so vld_o rises SLOTS+2 clocks after the odd input of each pair.
--
-- The output is truncated, as fir_filter:
--   data_o = resize(shift_right(y, SHIFT_RIGHT_BITS), OUTPUT_DATA_WIDTH)
-------------------------------------------------------------------------------

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vhdl_common;
use vhdl_common.math_utils_pkg.all;
use vhdl_common.common_types_pkg.all;
use vhdl_common.fir_filter_pkg.all;

entity polyphase_decimator_symmetrical is
  generic(
    TAPS              : positive := RFSOC_FIR1A_TAPS;
    COEFFICIENT_BITS  : positive := RFSOC_FIR1A_COEF_BITS;
    COEFFICIENTS      : array_signed_t(0 to TAPS-1)(COEFFICIENT_BITS-1 downto 0) := RFSOC_FIR1A_COEF;
    CLOCKS_PER_INPUT  : positive := 4;
    INPUT_DATA_WIDTH  : positive := 16;
    OUTPUT_DATA_WIDTH : positive := 16;
    SHIFT_RIGHT_BITS  : natural  := RFSOC_FIR1A_GAIN_BITS
  );
  port(
    clk_i  : in  std_logic;
    srst_i : in  std_logic;
    data_i : in  signed(INPUT_DATA_WIDTH-1 downto 0);
    vld_i  : in  std_logic;
    data_o : out signed(OUTPUT_DATA_WIDTH-1 downto 0);
    vld_o  : out std_logic
  );
end polyphase_decimator_symmetrical;

architecture rtl of polyphase_decimator_symmetrical is

  -- stops elaboration unless h[j] = h[TAPS-1-j] for every tap, as the
  -- product list only covers the first half of the taps
  function check_symmetric return boolean is
  begin
    for j in 0 to TAPS-1 loop
      assert COEFFICIENTS(j) = COEFFICIENTS(TAPS-1-j)
        report "polyphase_decimator_symmetrical: COEFFICIENTS are not symmetric, tap " &
               integer'image(j) & " is not equal to tap " & integer'image(TAPS-1-j) &
               ". Use polyphase_decimator for this filter"
        severity failure;
    end loop;
    return true;
  end function check_symmetric;

  constant SYMMETRIC : boolean := check_symmetric;

  -- polyphase branch lengths, odd input samples meet the longer branch
  constant ODD_BRANCH_TAPS  : positive := (TAPS+1)/2;
  constant EVEN_BRANCH_TAPS : natural  := TAPS/2;

  -- the first half of the taps, including the centre tap of an odd length
  -- filter. Each stands for itself and its mirror.
  constant HALF_TAPS : positive := (TAPS+1)/2;

  -- one product of the pair: coef * (sample of tap_a + sample of tap_b).
  -- tap_b is the mirror of tap_a, or tap_a itself for the centre tap.
  type product_t is record
    coef  : signed(COEFFICIENT_BITS-1 downto 0);
    tap_a : natural;
    tap_b : natural;
  end record product_t;
  type product_array_t is array (natural range <>) of product_t;

  -- products per pair, one per non-zero tap in the first half
  function count_products return natural is
    variable count : natural := 0;
  begin
    for j in 0 to HALF_TAPS-1 loop
      if COEFFICIENTS(j) /= 0 then
        count := count + 1;
      end if;
    end loop;
    return count;
  end function count_products;

  -- at least one product, so an all-zero filter still produces outputs
  constant PRODUCTS    : positive := maximum(1, count_products);
  constant MULTIPLIERS : positive := (PRODUCTS + 2*CLOCKS_PER_INPUT - 1) / (2*CLOCKS_PER_INPUT);
  constant SLOTS       : positive := (PRODUCTS + MULTIPLIERS - 1) / MULTIPLIERS;
  constant PADDED      : positive := SLOTS * MULTIPLIERS;

  constant PRE_ADD_W   : positive := INPUT_DATA_WIDTH + 1;
  constant MULT_W      : positive := PRE_ADD_W + COEFFICIENT_BITS;
  constant ACCUM_WIDTH : positive := INPUT_DATA_WIDTH + COEFFICIENT_BITS + ceil_log2(TAPS);

  -- the products of a pair in issue order, zero padded to whole slots.
  -- The padding is written out as an aggregate: initialising list from a
  -- record constant, (others => <constant>), made NVC 1.23.1 share one coef
  -- between every entry, so all of them held the last coefficient written.
  function schedule return product_array_t is
    variable list  : product_array_t(0 to PADDED-1) :=
      (others => (coef => (others => '0'), tap_a => 0, tap_b => 0));
    variable index : natural := 0;
  begin
    for j in 0 to HALF_TAPS-1 loop
      if COEFFICIENTS(j) /= 0 then
        list(index) := (coef => COEFFICIENTS(j), tap_a => j, tap_b => TAPS-1-j);
        index := index + 1;
      end if;
    end loop;
    return list;
  end function schedule;

  constant PRODUCT_LIST : product_array_t(0 to PADDED-1) := schedule;

  -- branch delay lines, newest sample at index 0. The even line has a spare
  -- entry for the shift of an even input arriving mid-pair.
  signal even_samples : array_signed_t(0 to EVEN_BRANCH_TAPS)(INPUT_DATA_WIDTH-1 downto 0) := (others => (others => '0'));
  signal odd_samples  : array_signed_t(0 to ODD_BRANCH_TAPS-1)(INPUT_DATA_WIDTH-1 downto 0) := (others => (others => '0'));
  signal in_phase     : std_logic := '0';

  -- slot sequencer, even_shift is set once the next even input has arrived
  signal seq_active : std_logic := '0';
  signal seq_slot   : natural range 0 to SLOTS-1 := 0;
  signal even_shift : std_logic := '0';

  -- stage 1, selected operands
  signal sel_vld   : std_logic := '0';
  signal sel_first : std_logic := '0';
  signal sel_last  : std_logic := '0';
  signal sel_coef  : array_signed_t(0 to MULTIPLIERS-1)(COEFFICIENT_BITS-1 downto 0) := (others => (others => '0'));
  signal sel_data  : array_signed_t(0 to MULTIPLIERS-1)(PRE_ADD_W-1 downto 0) := (others => (others => '0'));

  -- stage 2, products
  signal mult_vld   : std_logic := '0';
  signal mult_first : std_logic := '0';
  signal mult_last  : std_logic := '0';
  signal mult_terms : array_signed_t(0 to MULTIPLIERS-1)(MULT_W-1 downto 0) := (others => (others => '0'));

  -- stage 3, running sum and output
  signal accum      : signed(ACCUM_WIDTH-1 downto 0) := (others => '0');
  signal result     : signed(ACCUM_WIDTH-1 downto 0) := (others => '0');
  signal result_vld : std_logic := '0';

begin

  -- Writes each valid input into its polyphase branch delay line, newest
  -- sample at index 0, alternating between the even and odd branches
  p_delay_lines : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if vld_i = '1' then
        if in_phase = '0' then
          even_samples(0) <= data_i;
          for k in 1 to EVEN_BRANCH_TAPS loop
            even_samples(k) <= even_samples(k-1);
          end loop;
        else
          odd_samples(0) <= data_i;
          for k in 1 to ODD_BRANCH_TAPS-1 loop
            odd_samples(k) <= odd_samples(k-1);
          end loop;
        end if;
        in_phase <= not in_phase;
      end if;
      if srst_i = '1' then
        even_samples <= (others => (others => '0'));
        odd_samples  <= (others => (others => '0'));
        in_phase     <= '0';
      end if;
    end if;
  end process p_delay_lines;

  -- Steps through the SLOTS slots of a pair, starting with its odd input.
  -- An even input during the pair sets even_shift. The next odd input may
  -- arrive on the last slot, as the reads of that slot see the old samples.
  p_sequencer : process(clk_i)
  begin
    if rising_edge(clk_i) then
      if seq_active = '1' then
        if seq_slot = SLOTS-1 then
          seq_active <= '0';
        else
          seq_slot <= seq_slot + 1;
        end if;
      end if;

      if vld_i = '1' then
        if in_phase = '1' then
          seq_active <= '1';
          seq_slot   <= 0;
          even_shift <= '0';
        elsif seq_active = '1' then
          even_shift <= '1';
        end if;
      end if;

      assert srst_i = '1' or vld_i /= '1' or in_phase = '0' or seq_active = '0' or seq_slot = SLOTS-1
        report "polyphase_decimator_symmetrical: vld_i arrived before the previous pair was processed, " &
               "inputs must be at least CLOCKS_PER_INPUT clocks apart"
        severity error;

      if srst_i = '1' then
        seq_active <= '0';
        seq_slot   <= 0;
        even_shift <= '0';
      end if;
    end if;
  end process p_sequencer;

  -- Selects the coefficient and samples for each multiplier in the current
  -- slot, multiplier j handles product seq_slot*MULTIPLIERS + j. The two
  -- samples of a mirrored pair are added here, before the multiplier.
  -- Looping over the slots keeps every tap index a constant, so each operand
  -- is a SLOTS way multiplexer of fixed delay line taps.
  p_select : process(clk_i)
    variable entry : product_t;
    variable a, b  : signed(INPUT_DATA_WIDTH-1 downto 0);

    -- the input sample tap j of the filter meets in the current pair
    impure function tap_sample(j : natural) return signed is
    begin
      if j mod 2 = 0 then
        return odd_samples(j / 2);
      elsif even_shift = '1' then
        return even_samples((j - 1) / 2 + 1);
      else
        return even_samples((j - 1) / 2);
      end if;
    end function tap_sample;
  begin
    if rising_edge(clk_i) then
      sel_vld <= seq_active;
      if seq_slot = 0 then
        sel_first <= '1';
      else
        sel_first <= '0';
      end if;
      if seq_slot = SLOTS-1 then
        sel_last <= '1';
      else
        sel_last <= '0';
      end if;
      for j in 0 to MULTIPLIERS-1 loop
        a := (others => '0');
        b := (others => '0');
        sel_coef(j) <= (others => '0');
        for s in 0 to SLOTS-1 loop
          if seq_slot = s then
            entry := PRODUCT_LIST(s*MULTIPLIERS + j);
            a := tap_sample(entry.tap_a);
            if entry.tap_b /= entry.tap_a then
              b := tap_sample(entry.tap_b);
            end if;
            sel_coef(j) <= entry.coef;
          end if;
        end loop;
        sel_data(j) <= resize(a, PRE_ADD_W) + resize(b, PRE_ADD_W);
      end loop;
      if srst_i = '1' then
        sel_vld <= '0';
      end if;
    end if;
  end process p_select;

  -- Multiplies each selected sample sum by its coefficient, MULTIPLIERS
  -- multipliers each used once per slot
  p_multiply : process(clk_i)
  begin
    if rising_edge(clk_i) then
      mult_vld   <= sel_vld;
      mult_first <= sel_first;
      mult_last  <= sel_last;
      for j in 0 to MULTIPLIERS-1 loop
        mult_terms(j) <= sel_data(j) * sel_coef(j);
      end loop;
      if srst_i = '1' then
        mult_vld <= '0';
      end if;
    end if;
  end process p_multiply;

  -- Sums each slot's products and accumulates them over the SLOTS slots.
  -- The last slot completes the output.
  p_accumulate : process(clk_i)
    variable slot_sum : signed(ACCUM_WIDTH-1 downto 0);
    variable pair_sum : signed(ACCUM_WIDTH-1 downto 0);
  begin
    if rising_edge(clk_i) then
      result_vld <= '0';
      if mult_vld = '1' then
        slot_sum := (others => '0');
        for j in 0 to MULTIPLIERS-1 loop
          slot_sum := slot_sum + resize(mult_terms(j), ACCUM_WIDTH);
        end loop;
        if mult_first = '1' then
          pair_sum := slot_sum;
        else
          pair_sum := accum + slot_sum;
        end if;
        accum <= pair_sum;
        if mult_last = '1' then
          result     <= pair_sum;
          result_vld <= '1';
        end if;
      end if;
      if srst_i = '1' then
        result_vld <= '0';
        accum      <= (others => '0');
        result     <= (others => '0');
      end if;
    end if;
  end process p_accumulate;

  -- currently a truncation rounding method depending on the generics
  data_o <= resize(shift_right(result, SHIFT_RIGHT_BITS), OUTPUT_DATA_WIDTH);
  vld_o  <= result_vld;

end rtl;
