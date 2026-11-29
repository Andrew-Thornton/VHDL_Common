# VHDL Common

A growing library of reusable VHDL components for digital signal processing and FPGA development. This repository is designed as a central resource where common DSP building blocks can be grabbed and dropped into any project.

---

## Overview

VHDL Common provides VHDL-2008 components written without vendor primitives, so they can be integrated into a wide range of FPGA projects. The library is actively expanding — contributions and suggestions are welcome.

Current highlights:

- **Open-source floating-point mathematics** — IEEE 754 single precision arithmetic components suitable for FPGA targets
- **Testbenches included** — every module has a cocotb testbench under `tb/`, run by CI on every push and pull request
- **Synthesis checked** — CI synthesises every entity with GHDL, so a construct that only works in simulation fails the build

---

## Components

| Area | Module | Description |
|---|---|---|
| Floating point | `float_add`, `float_mult` | Pipelined IEEE 754 single precision adder and multiplier |
| | `fixed_to_floating` | Signed fixed point (`sfixed`) to single precision |
| DSP | `fir_filter` | Transposed form FIR filter |
| | `polyphase_decimator` | Decimate-by-2 polyphase FIR with time-shared multipliers |
| | `polyphase_decimator_symmetrical` | `polyphase_decimator` for symmetric coefficients: mirrored taps share a multiply and zero taps are skipped |
| | `dec_cic_filter` | CIC decimation filter, built from `integrator`, `raw_decimator` and `comb_filter` |
| | `atan2_cordic` | Pipelined CORDIC atan2 |
| | `complex_mult` | Four multiplier complex multiplier |
| Logic | `and_gate`, `nand_gate`, `nor_gate`, `not_gate`, `or_gate`, `xor_gate` | Registered logic gates |
| Packages | `common_types_pkg` | Unconstrained signed and unsigned array types |
| | `math_utils_pkg` | `ceil_log2` |
| | `fir_filter_pkg` | AMD PG269 RF-ADC half-band coefficient sets |
| | `common_float_tools_pkg`, `common_int_tools_pkg` | Floating, fixed point and integer helpers |

Each module's header comment describes its ports, latency and number format.

---

## Repository Structure

```
VHDL_Common/
├── src/                  # VHDL source files, all compiled into library vhdl_common
│   ├── common_pkg/       #   shared types
│   ├── dsp/              #   filters, CORDIC, complex multiplier and their packages
│   ├── floating_point/   #   floating point arithmetic and helpers
│   └── logic/            #   logic gates
├── tb/                   # cocotb testbenches and reference models, one directory per module
│   └── synthesis_tb/     #   GHDL synthesis check of every entity
├── .github/workflows/    # CI: runs every testbench and the synthesis check
├── agents.md             # coding rules for contributors and AI agents
├── requirements.txt      # Python dependencies for simulation tooling
├── setup_venv.py         # Script to set up the Python virtual environment
├── vhdl_ls.toml          # VHDL Language Server configuration
├── .gitattributes
├── .gitignore
└── LICENSE               # MIT License
```

---

## Getting Started

### Prerequisites

- [NVC](https://github.com/nickg/nvc) simulator, for the testbenches
- Python 3.x, for cocotb and the reference models
- [GHDL](https://github.com/ghdl/ghdl) (optional locally), for the synthesis check; without it those tests are skipped

### Setup

1. Clone the repository:

   ```bash
   git clone https://github.com/Andrew-Thornton/VHDL_Common.git
   cd VHDL_Common
   ```

2. Set up the Python virtual environment for simulation tooling:

   ```bash
   python setup_venv.py
   ```

3. Activate the virtual environment:

   ```bash
   source .venv/bin/activate
   ```

### Running the testbenches

Each testbench under `tb/` is a cocotb module with a pytest runner that builds the design with NVC. From the repository root:

```bash
pytest -n auto -m prod            # every production testbench, in parallel (as CI does)
pytest tb/fir_filter_tb           # a single testbench
pytest tb/synthesis_tb            # synthesise every entity with GHDL
```

Build output goes to each testbench's `sim_build/`. Waveforms (`wave.vcd`, `wave.fst`) and plots are written where the simulation runs, the testbench directory or its `sim_build/<configuration>/`, and git ignores them.

---

## License

This project is licensed under the [MIT License](LICENSE) — free to use, modify, and distribute in any project.
