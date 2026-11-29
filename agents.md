# VHDL_Common project
The aim of this project is to create multiple re-usable vhdl 2008 code modules which can be re-used in a variety of FPGA / ASIC projects.

# Rules
all modules should follow a coding style with elements such as
_o for outputs
_i for inputs
p_ for process
All processes should have a name
All processes and instantiations should have a description above describing what it is doing.
All modules that are not packages must have a cocotb pytest marked prod.
All testbenches should be run in .github/workflows/run_testbenches.yml through pytest -n auto -m prod
All modules that are not packages must synthesise with GHDL; list each one in tb/synthesis_tb/synthesis_tb.py.

# Simulator
Use the latest NVC simulator and cocotb testbenches.

