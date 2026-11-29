"""
-------------------------------------------------------------------------------
-- Author        : Andrew Thornton
-- Standard      : pytest / Python 3
-------------------------------------------------------------------------------
-- Description
--   Synthesis check: every entity in src/ must synthesise with GHDL
--   (ghdl --synth), so "synthesisable" in the README is tested, not assumed.
--
--   All of src/ is analysed into the vhdl_common library in a temporary
--   directory. Files are retried until every one analyses, which finds the
--   dependency order without a hand-written list. Each top level is then
--   synthesised with the generics in TOPS.
--
--   GHDL is not needed for the simulations, so locally these tests skip
--   when ghdl is not on the PATH. In CI (CI=true) a missing ghdl fails.
--
--   Running
--   -------
--       pytest tb/synthesis_tb        these checks only
--       pytest -m prod                every testbench, as CI does
-------------------------------------------------------------------------------
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

TB_DIR  = Path(__file__).resolve().parent
SRC_DIR = TB_DIR.parents[1] / "src"  # tb/synthesis_tb -> repo root
GHDL    = shutil.which("ghdl")

# (top level entity, generics) to synthesise; generics only where an entity
# has no defaults for them
TOPS = [
    ("and_gate", {}),
    ("nand_gate", {}),
    ("nor_gate", {}),
    ("not_gate", {}),
    ("or_gate", {}),
    ("xor_gate", {}),
    ("integrator_stage", {}),
    ("integrator", {}),
    ("comb_filter_stage", {}),
    ("comb_filter", {}),
    ("raw_decimator", {}),
    ("dec_cic_filter", {}),
    ("fir_filter", {}),
    ("polyphase_decimator", {}),
    ("polyphase_decimator_symmetrical", {}),
    ("atan2_cordic", {}),
    ("complex_mult", {}),
    pytest.param(
        "fixed_to_floating", {"INT_BITS": 8, "FRAC_BITS": 8},
        marks=pytest.mark.xfail(
            strict=False,
            reason="left_most_one is assigned INT_BITS, outside its range; fixed by PR #17",
        ),
    ),
    ("float_add", {}),
    ("float_mult", {}),
]


def ghdl(*args, cwd):
    return subprocess.run([GHDL, *args], cwd=cwd, capture_output=True, text=True)


@pytest.fixture(scope="session")
def library(tmp_path_factory):
    """Analyse every file in src/ into vhdl_common, in dependency order."""
    if GHDL is None:
        if os.environ.get("CI"):
            pytest.fail("ghdl is not installed; CI must install it to check synthesis")
        pytest.skip("ghdl is not installed")

    workdir = tmp_path_factory.mktemp("ghdl")
    pending = sorted(SRC_DIR.rglob("*.vhd"))
    errors = {}
    while pending:
        failed = []
        for source in pending:
            result = ghdl("-a", "--std=08", "--work=vhdl_common", str(source), cwd=workdir)
            if result.returncode != 0:
                failed.append(source)
                errors[source] = result.stderr
        if len(failed) == len(pending):
            details = "\n".join(f"{s.relative_to(SRC_DIR)}:\n{errors[s]}" for s in failed)
            pytest.fail(f"these files never analysed:\n{details}")
        pending = failed
    return workdir


@pytest.mark.prod
@pytest.mark.parametrize("top, generics", TOPS, ids=lambda v: v if isinstance(v, str) else "")
def test_synthesis(library, top, generics):
    """ghdl --synth elaborates and synthesises the entity without errors."""
    args = ["--synth", "--std=08", "--work=vhdl_common"]
    args += [f"-g{name}={value}" for name, value in generics.items()]
    result = ghdl(*args, top, cwd=library)
    assert result.returncode == 0, f"ghdl --synth {top} failed:\n{result.stderr}"
