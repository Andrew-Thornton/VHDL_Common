-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : VHDL 2008
-------------------------------------------------------------------------------
-- Description:
-- Integer helper functions. VHDL-2008 also provides these as the built-in
-- maximum and minimum.
-------------------------------------------------------------------------------

package common_int_tools_pkg is

  function integer_max(a, b : integer) return integer;
  function integer_min(a, b : integer) return integer;

end package common_int_tools_pkg;

package body common_int_tools_pkg is

  function integer_max(a, b : integer) return integer is
  begin
    if a > b then
      return a;
    else
      return b;
    end if;
  end function;

  function integer_min(a, b : integer) return integer is
  begin
    if a < b then
      return a;
    else
      return b;
    end if;
  end function;

end package body common_int_tools_pkg;
