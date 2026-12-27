# Layout report

Numbers are MEASURED (a tool or GitHub printed it), SOURCED (linked) or ESTIMATE. MISSING means nobody has read it yet.

## Phase 0: the fixed UART transmitter

The path from Verilog to a layout that Tiny Tapeout's precheck accepts works for this small design. It says nothing yet about the memories, 8x4 tiles or 60 MHz.

| | |
|---|---|
| Run | [gds 52061436270](https://github.com/halolb39102/Jane-Street-Big-Boys/actions/runs/52061436270), Dec 27, 2026 |
| Commit | `38b1640`, branch `main` |
| Settings | 1x1 tile, `ihp-sg13cmos5l`, clock period 20 ns (50 MHz) |

### Jobs

MEASURED, from GitHub's start and end time of each job in that run.

| Job | Result | Time |
|---|---|---|
| `gds` | passed | 157 s |
| `precheck` | passed | 106 s |
| `gl_test` | passed | 37 s |
| `viewer` | passed | 20 s |

### Tool versions

| Tool | Version | Label |
|---|---|---|
| LibreLane | 3.1.0 | SOURCED: default in [the action at `ttihp27a`](https://github.com/TinyTapeout/tt-gds-action/blob/ttihp27a/action.yml), which we do not override. Confirm in the log |
| PDK | `e73adb4045731ddec21634146d536380057f6a26` | SOURCED: [LibreLane 3.1.0](https://github.com/librelane/librelane/blob/3.1.0/librelane/pdk_hashes.yaml) and [precheck](https://github.com/TinyTapeout/tt-gds-action/blob/ttihp27a/precheck/action.yml) name the same one. Confirm in the log |
| Icarus Verilog, gate level | 13.0 | SOURCED: [gl_test action](https://github.com/TinyTapeout/tt-gds-action/blob/ttihp27a/gl_test/action.yml) |
| Yosys, OpenROAD, Magic, KLayout, Netgen | MISSING | in `GDS_logs` |

Our prompts name LibreLane 3.1.0.dev8. The `ttihp27a` tag moved to 3.1.0 on [Dec 23](https://github.com/TinyTapeout/tt-gds-action/commit/cb8b42247b1281559588339aa31dc0229e10a273). A tag can move again, so write the version down for every run.

### Size and timing

These need the artifact [GDS_logs](https://github.com/halolb39102/Jane-Street-Big-Boys/actions/runs/52061436270/artifacts/17956583053), which GitHub only gives to people who are signed in.

| | Value |
|---|---|
| Cells | MISSING |
| Use of the area | MISSING |
| Worst setup slack at each corner | MISSING |
| Worst hold slack at each corner | MISSING |

## Running LibreLane on your own computer

Not tried yet, so there is no comparison with GitHub's result.

Checked for Zihong's Mac (Apple silicon, 16 GB memory):
- LibreLane 3.1.0 has a container image for `arm64`, so no emulation is needed. MEASURED: the registry lists it, 1.6 GB compressed.
- Docker is not installed, and about 16 GB of disk is free. The unpacked image, the PDK and Docker itself need several times the 1.6 GB (ESTIMATE), so free some space first.

Install Docker Desktop and start it. Then, following [Tiny Tapeout's guide](https://www.tinytapeout.com/guides/local-hardening/), with the version that GitHub uses. The work happens in a second clone, because `tt/` is not in our `.gitignore`.

```bash
brew install libpng qhull cairo
mkdir -p ~/ttsetup
git clone https://github.com/halolb39102/Jane-Street-Big-Boys.git ~/ttsetup/hindsight
cd ~/ttsetup/hindsight
git checkout 38b1640
git clone https://github.com/TinyTapeout/tt-support-tools tt
python3 -m venv ~/ttsetup/venv
source ~/ttsetup/venv/bin/activate
pip install -r tt/requirements.txt
export PDK_ROOT=~/ttsetup/pdk
export PDK=ihp-sg13cmos5l
export LIBRELANE_TAG=3.1.0
pip install librelane==$LIBRELANE_TAG
./tt/tt_tool.py --pdk $PDK --create-user-config
./tt/tt_tool.py --pdk $PDK --harden
./tt/tt_tool.py --pdk $PDK --print-warnings
./tt/tt_tool.py --pdk $PDK --print-stats
```

To compare, put `runs/wokwi/final/metrics.json` next to the same file in `GDS_logs`: cells, area, and setup and hold slack at each corner.
