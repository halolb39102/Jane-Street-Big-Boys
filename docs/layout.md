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
| LibreLane | 3.1.0 | MEASURED: `pdk.json` |
| PDK | `e73adb4045731ddec21634146d536380057f6a26` | MEASURED: `pdk.json` |
| Icarus Verilog, gate level | 13.0 | SOURCED: [gl_test action](https://github.com/TinyTapeout/tt-gds-action/blob/ttihp27a/gl_test/action.yml) |
| Yosys | 0.72 | MEASURED: `06-yosys-synthesis` |
| OpenROAD | 26.4.post5, LibreLane's build | MEASURED: header of the final SPEF |
| Magic | 8.3.706 | MEASURED: `63-magic-drc` |
| Netgen | 1.5.336 | MEASURED: `67-netgen-lvs` |
| KLayout | MISSING | the logs do not print it |

Our prompts name LibreLane 3.1.0.dev8. The `ttihp27a` tag moved to 3.1.0 on [Dec 23](https://github.com/TinyTapeout/tt-gds-action/commit/cb8b42247b1281559588339aa31dc0229e10a273). A tag can move again, so write the version down for every run.

### Size and timing

MEASURED, from `final/metrics.json` in that run's [GDS_logs](https://github.com/halolb39102/Jane-Street-Big-Boys/actions/runs/52061436270/artifacts/17956583053). GitHub only gives it to people who are signed in.

| | Value |
|---|---|
| Cells, without fill | 188, of which 20 are flip-flops and 34 are buffers added for hold |
| Cell area | 2,988 um² |
| Use of the core area | 10.3 % of 28,942 um² |
| Routing DRC, Magic DRC, LVS errors | 0, 0, 0 |

| Corner | Worst setup slack | Worst hold slack |
|---|---|---|
| slow, 1.08 V, 125 C | 15.01 ns | 0.60 ns |
| typical, 1.20 V, 25 C | 15.28 ns | 0.28 ns |
| fast, 1.32 V, -40 C | 15.43 ns | 0.11 ns |

## Phase 1: trial of the two memories (branch `zihong/sram-trial`, never merged)

8x4 tile, 16.67 ns, LOG `1024x32` and PROG `512x32` at x = 1295.96. Run 2 answers all six checks. Run 1 failed.

### Run 1: [gds 52148803118](https://github.com/halolb39102/Jane-Street-Big-Boys/actions/runs/52148803118), Dec 27, 2026, commit `4b8b232`, failed

MEASURED, from that run's `GDS_logs`. LibreLane 3.1.0.

| Check | Result | Where |
|---|---|---|
| 1. Stripes on both memories | 18 VPWR and 18 VGND on each | `22-project-extendpowerstripes` |
| 2. LVS | not reached | |
| 3. IR drop report | failed on VPWR: 32 x PSM-0043, then PSM-0069. VGND not checked | `58-openroad-irdropreport` |
| 4. Precheck | skipped by GitHub | |
| 5. Gate-level read-back | skipped by GitHub | |
| 6. Timing | met at all three corners, see below | `57-openroad-stapostpnr` |

| Corner | Setup slack | Hold slack | LOG clock to output, max | PROG clock to output, max |
|---|---|---|---|---|
| slow, 1.08 V, 125 C | 8.44 ns | 0.60 ns | 7.68 ns | 6.76 ns |
| typical, 1.20 V, 25 C | 11.65 ns | 0.28 ns | 4.59 ns | 4.03 ns |
| fast, 1.32 V, -40 C | 12.12 ns | 0.11 ns | 2.82 ns | 2.48 ns |

Routing DRC errors: 0. Antenna violations: 0.

**Why it failed.** In each power column, the pin `VDD!` ends and `VDDARRAY!` starts 6.64 um further up. The LEF marks the gap as blocked Metal4. Our VPWR stripes feed both pins and cross it, and the OpenROAD in LibreLane 3.1.0 calls that a short. The PDK's GDS has no Metal4 in the gap in any of the 32 columns of either memory (MEASURED on PDK `e73adb4`). Others report the same on the unmodified example: [issue 1](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example/issues/1), [issue 4](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example/issues/4). We saw no answer from the maintainers.

**What we changed.** `Project.SramIRDropReport` in `librelane_plugin_sram_pdn.py` replaces the stock IR drop step. It runs the stock analysis on a private copy of the layout whose memory LEFs have those gaps opened. It fails if the GDS has metal in a gap, or if the two pins are on different nets. Routing, LVS, precheck and the final files still use the PDK's own LEF and GDS. Run 2 is its first use.

### Run 2: [gds 52152180617](https://github.com/halolb39102/Jane-Street-Big-Boys/actions/runs/52152180617), Dec 27, 2026, commit `c3be0b0`, passed

MEASURED, from that run's `GDS_logs` and `precheck_reports`, unless the row says otherwise. LibreLane 3.1.0. Jobs: `gds` 1162 s, `precheck` 347 s, `gl_test` 111 s, `viewer` 19 s.

| Check | Result | Where |
|---|---|---|
| 1. Stripes on both memories | 18 VPWR and 18 VGND on each | `22-project-extendpowerstripes` |
| 2. LVS | "Circuits match uniquely", 0 errors. Both memories compared as black boxes, with `VDD!` and `VDDARRAY!` on VPWR and `VSS!` on VGND | `66-netgen-lvs` |
| 3. IR drop report | all shapes on VPWR and VGND are connected, no shorts. Worst drop 0.09 mV on each | `58-project-sramirdropreport` |
| 4. Precheck | all 10 checks pass, KLayout DRC has 0 items | `results.md`, `drc_sg13cmos5l.xml` |
| 5. Gate-level read-back | GitHub's `gl_test` passed. The same netlist passes 4 of 4 on Zihong's Mac, Icarus 13.0, seed 12345 | `final/nl` |
| 6. Timing | same as run 1, met at all three corners | `57-openroad-stapostpnr` |

What these results do not say:
- **IR drop** is for the corrected outline, the typical corner and the tool's estimate of 1.8 mW. It is not a figure for the real chip under load.
- **Magic** reports 88 illegal overlaps, 44 per memory. All are in the known gap, on the memories' own supply columns, and none are elsewhere. Magic's DRC is switched off, as in the example, so there is no list of Magic DRC errors.
- **LVS** does not look inside the memories. **Gate level** runs without delays.
- **Timing** is for this test chip, which has almost no logic between the memories and the registers.

## Phase 2: the real chip at 8x4, 60 MHz

**Not started.** Nothing here has been run. `hs_core.v`, `hs_host.v` and the top came to `yisheng/rtl` on Dec 27 (`eee7224`). The trial needs a branch with that RTL and the settings below.

| Date | Commit | Cells | Area | Setup slack | Hold slack | Run time | Result |
|---|---|---|---|---|---|---|---|

The last green commit to go back to is still `38b1640`, the fixed UART.

### What the trial branch needs

1. The RTL of `yisheng/rtl`.
2. From `zihong/sram-trial`: `src/config.json`, `src/pdn_cfg.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`. In `MACROS` and `PDN_MACRO_CONNECTIONS`, the names `prog_sram` and `log_sram` must become the instance names in his top, with the path.
3. `info.yaml`: remove the `# ` before the ten files, `clock_hz: 60000000`, `tiles: "8x4"`.
4. The constraints below as `src/hindsight.sdc`, and in `src/config.json` both `"PNR_SDC_FILE": "dir::hindsight.sdc"` and `"SIGNOFF_SDC_FILE": "dir::hindsight.sdc"`. This file is in nobody's list in `docs/interfaces.md`, so it is only a draft here.

### Draft of the constraints

Made from LibreLane 3.1.0's [base.sdc](https://github.com/librelane/librelane/blob/3.1.0/librelane/scripts/base.sdc), which it replaces. Changed: the delays, and two exceptions. **Not run in any tool.**

```tcl
set period $::env(CLOCK_PERIOD)
create_clock [get_ports clk] -name clk -period $period
set clk [get_clocks clk]
set_clock_uncertainty $::env(CLOCK_UNCERTAINTY_CONSTRAINT) $clk
set_clock_transition  $::env(CLOCK_TRANSITION_CONSTRAINT)  $clk

# Pads, mux and back take about 10 ns (Tiny Tapeout's estimate). Half of it on each side.
# Outputs come straight from flip-flops, so they have room.
set inputs [list]
foreach p [all_inputs] { if {[get_property $p full_name] ne "clk"} { lappend inputs $p } }
set_input_delay  5.0 -clock $clk $inputs
set_output_delay 5.0 -clock $clk [all_outputs]

# These go into two flip-flops in a row and have no relation to the clock. ena is not used.
set_false_path -from [get_ports {ui_in[*] uio_in[*]}]
# Only as far as the synchronizer. If rst_n reaches any other flip-flop directly, this line hides an error.
set_false_path -from [get_ports rst_n]

set drive [split $::env(SYNTH_DRIVING_CELL) "/"]
set_driving_cell -lib_cell [lindex $drive 0] -pin [lindex $drive 1] [all_inputs]
set_load [expr $::env(OUTPUT_CAP_LOAD) / 1000.0] [all_outputs]
set_max_fanout $::env(MAX_FANOUT_CONSTRAINT) [current_design]
if {[info exists ::env(MAX_TRANSITION_CONSTRAINT)]}  { set_max_transition  $::env(MAX_TRANSITION_CONSTRAINT)  [current_design] }
if {[info exists ::env(MAX_CAPACITANCE_CONSTRAINT)]} { set_max_capacitance $::env(MAX_CAPACITANCE_CONSTRAINT) [current_design] }
set derate [expr $::env(TIME_DERATING_CONSTRAINT) / 100.0]
set_timing_derate -early [expr 1 - $derate]
set_timing_derate -late  [expr 1 + $derate]

if {[info exists ::env(OPENLANE_SDC_IDEAL_CLOCKS)] && $::env(OPENLANE_SDC_IDEAL_CLOCKS)} {
    unset_propagated_clock [all_clocks]
} else {
    set_propagated_clock [all_clocks]
}
```

Before use, check in the RTL that every `ui_in`, `uio_in` and `rst_n` bit ends in a synchronizer and nowhere else.

### The decision on the memories

Not made. For keeping them: run 2 of the trial passed LVS, IR drop and precheck, and gate level works. Against: the power scheme needs our corrected IR drop step, and is not proven in silicon. Missing: area and slack with the real logic. That comes from the first run.

### Final run (Z11)

Not started. It needs merge 4.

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
