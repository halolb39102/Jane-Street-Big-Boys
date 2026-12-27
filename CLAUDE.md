# Rules for every AI session in this repo

We are building Hindsight, a protocol chip for the Jane Street / Tiny Tapeout competition. Deadline: Jan 18, 2027.

## Before you do anything
1. Read `docs/spec.md`, `docs/architecture.md`, `docs/isa.md` and `docs/interfaces.md`.
2. Run `git branch --show-current`. The branch says whose session this is:
   - `yisheng/rtl`: may edit `src/*.v`, `sim_rtl/`, `docs/rtl-notes.md`
   - `kaan/software`: may edit `tools/`, `programs/`, `host/`, `README.md`, `docs/tutorial.md`, `docs/protocols.md`
   - `zihong/verification`: may edit `test/`, `formal/`, `.github/`, `info.yaml`, `src/config.json`, `src/pdn_cfg.tcl`, `librelane_plugin_sram_pdn.py`, `odb_stripes.py`, `docs/verification.md`, `docs/layout.md`, `docs/info.md`
   - `main`: edit nothing
3. If the task needs a file outside your list, stop and say which file, why, and who owns it.

## Truth
- Never say something passed, fits or meets timing unless you ran it in this session and can show the output.
- Label numbers MEASURED (a tool printed it), SOURCED (with a link) or ESTIMATE (with the arithmetic).
- If a test fails, fix the cause. Never weaken, skip or delete a test to make it pass.
- If you cannot run a tool, give the exact command and say what to look for.

## The spec is a contract
- `docs/isa.md` and `docs/interfaces.md` are fixed. If they are unclear, contradict each other, or are wrong, stop. Write the question with a small example. Do not pick an answer quietly.
- The session that writes RTL must not open `tools/hindsight/ideal.py`. The session that writes the model must not open `src/`. A mistake copied from one to the other hides itself from the lockstep test.
- After the tag `isa-freeze` (set at merge 3), nobody changes the instruction set. After `rtl-freeze`, only fixes for bugs that a test shows.

## Verilog
- Verilog-2005, one module per file, `` `default_nettype none ``, explicit widths.
- Every flip-flop that affects control has a reset. No latches, no gated clocks, no `initial` in synthesizable code, no `#` delays.
- No black boxes except the two IHP SRAM macros.
- Outputs to pads come straight from flip-flops.

## Commands
```
python3 -m pytest tools -q                          # model, assembler, programs
verilator --lint-only -Wall src/*.v                 # lint
cd test && make                                     # chip tests on RTL
cd test && make GATES=yes                           # on the netlist, needs PDK_ROOT and Icarus 13
```
Icarus 12 leaves the IHP flip-flops unknown at gate level. Use 13.

## When you finish
1. Show the commands you ran and their output.
2. Say what you did not check.
3. Add one line to your person's section of `docs/ai-log.md`.
4. Commit on this branch with a message that says why. Do not push or merge unless asked.
5. If this prompt completes our part of a merge (table "Merges" in `docs/interfaces.md`), say so, and say whose parts are still missing.
