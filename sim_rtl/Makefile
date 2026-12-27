# Self-checking test benches for the blocks in src/. Needs Icarus Verilog 13, Verilator and Yosys in PATH, and IHP's SRAM model.
#   make -C sim_rtl             every test bench, then lint. Stops at the first FAIL
#   make -C sim_rtl -j4         the same, several at a time
#   make -C sim_rtl fifo        one of them
#   make -C sim_rtl lint
# PDK_ROOT is a folder with ihp-sg13g2 in it (github.com/IHP-GmbH/IHP-Open-PDK). Without it, test/sram_model is used.
SHELL   := /bin/bash
.SHELLFLAGS := -o pipefail -c
S       := ../src
B       := build
ifdef PDK_ROOT
RAM     := $(PDK_ROOT)/ihp-sg13g2/libs.ref/sg13g2_sram/verilog
else
RAM     := ../test/sram_model
endif
RAMSRC  := $(RAM)/RM_IHPSG13_1P_512x32_c2_bm_bist.v $(RAM)/RM_IHPSG13_1P_1024x32_c2_bm_bist.v \
           $(RAM)/RM_IHPSG13_1P_core_behavioral_bm_bist.v
IV      := iverilog -g2012 -Wall -Wno-timescale -DSIM -DFUNCTIONAL
BLOCKS  := fifo actq pads mem walk50
# Long benches come in parts with their own random numbers, so that make -j runs them side by side.
LOGPARTS := log.0 log.1 log.2 log.3 log.4 log.5
WPARTS  := walker.0 walker.1 walker.2 walker.3 walker.4 walker.5 walker.6
# core: 0 to 3 programs, 4 illegal words, 5 start, marks and overtaking, 6 to 10 long sleeps,
# 11 reaction time, 12 and 13 long WAITs, 14 real programs, 15 and 16 FIFOs and memory. core2 is the build with two threads.
CPARTS  := core.0 core.1 core.2 core.3 core.4 core.5 core.6 core.7 core.8 core.9 core.10 core.11 core.12 core.13 core.14 core.15 core.16
C2PARTS := core2.0 core2.1 core2.2 core2.3 core2.4
# host: 0 registers, 1 memories and FIFOs, 2 CS high after every bit, 3 to 9 one SCK rate each, 10 the fastest SCK
HPARTS  := host.0 host.1 host.2 host.3 host.4 host.5 host.6 host.7 host.8 host.9 host.10
H2PARTS := host2.0 host2.1 host2.2 host2.3
# top: the whole chip through its pins. The parts are listed in tb_top.v
TPARTS  := top.0 top.1 top.2 top.3 top.4 top.5 top.6
PARTS   := $(LOGPARTS) $(WPARTS) $(CPARTS) $(C2PARTS) $(HPARTS) $(H2PARTS) $(TPARTS)
# Verilator cannot build in a folder whose path has a space, so its files go to the system's folder for temporary files.
VW      := $(or $(TMPDIR),/tmp)/hs_sim_$(shell echo "$(CURDIR)/$(B)" | cksum | cut -d' ' -f1)

all: $(BLOCKS) $(PARTS) v2005 lint struct
	@echo "ALL PASS"

fifo: SRCS := $(S)/hs_fifo.v
actq: SRCS := $(S)/hs_actq.v $(S)/hs_fifo.v $(S)/hs_pads.v
walk50: SRCS := $(S)/hs_walker.v $(S)/hs_log.v $(S)/hs_fifo.v $(S)/hs_log_mem.v $(RAMSRC)
pads: SRCS := $(S)/hs_pads.v
log: $(LOGPARTS)
$(B)/log.vvp: SRCS := $(S)/hs_log.v $(S)/hs_fifo.v $(S)/hs_log_mem.v $(RAMSRC)
mem:  SRCS := $(S)/hs_prog_mem.v $(S)/hs_log_mem.v $(RAMSRC)

$(BLOCKS):
	@mkdir -p $(B)
	@$(IV) -o $(B)/$@.vvp -s tb_$@ tb_$@.v $(SRCS)
	@vvp -n $(B)/$@.vvp | tee $(B)/$@.log
	@grep -q '^PASS tb_$@$$' $(B)/$@.log && ! grep -q '^FAIL' $(B)/$@.log

$(B)/%.vvp: tb_%.v $(S)/*.v
	@mkdir -p $(B)
	@$(IV) -o $@ -s tb_$* tb_$*.v $(SRCS)
$(LOGPARTS): $(B)/log.vvp
walker: $(WPARTS)
WSRC    := tb_walker.sv $(S)/hs_walker.v $(S)/hs_log.v $(S)/hs_fifo.v $(S)/hs_log_mem.v $(S)/hs_sram_bb.v
$(VW)/tb_walker: $(WSRC)
	@mkdir -p $(VW)
	@verilator --binary --timing -j 4 -O3 -Wno-fatal -Wno-lint -Wno-style --top-module tb_walker --Mdir $(VW) \
	  -o tb_walker $(WSRC) > $(VW)/build.log 2>&1 || { grep -A4 -i error $(VW)/build.log | head -40; exit 1; }
$(WPARTS): $(VW)/tb_walker
	@mkdir -p $(B)
	@$(VW)/tb_walker +part=$(subst .,,$(suffix $@)) +verilator+seed+$(subst walker.,1,$@) > $(B)/$@.log; cat $(B)/$@.log
	@grep -q '^PASS tb_' $(B)/$@.log && ! grep -q '^FAIL' $(B)/$@.log
core: $(CPARTS) $(C2PARTS)
CSRC    := tb_core.sv $(S)/hs_core.v $(S)/hs_actq.v $(S)/hs_pads.v $(S)/hs_walker.v $(S)/hs_log.v $(S)/hs_fifo.v $(S)/hs_log_mem.v $(S)/hs_prog_mem.v $(S)/hs_sram_bb.v
$(VW)/core/tb_core: NT = 4
$(VW)/core2/tb_core: NT = 2
$(VW)/core/tb_core $(VW)/core2/tb_core: $(CSRC)
	@mkdir -p $(@D)
	@verilator --binary --timing -j 4 -O3 -Wno-fatal -Wno-lint -Wno-style +define+HS_TRACE -GNT=$(NT) --top-module tb_core \
	  --Mdir $(@D) -o tb_core $(CSRC) > $(@D)/build.log 2>&1 || { grep -A4 -i error $(@D)/build.log | head -40; exit 1; }
$(B)/core/count.txt: gen_core.py ../tools/hindsight/isa.py
	@python3 -B gen_core.py $(B)/core
$(CPARTS): $(VW)/core/tb_core $(B)/core/count.txt
$(C2PARTS): $(VW)/core2/tb_core $(B)/core/count.txt
$(CPARTS) $(C2PARTS):
	@$(VW)/$(basename $@)/tb_core +part=$(subst .,,$(suffix $@)) +dir=$(B)/core +verilator+seed+1$(subst .,,$(suffix $@)) \
	  > $(B)/$@.log; cat $(B)/$@.log
	@grep -q '^PASS tb_' $(B)/$@.log && ! grep -q '^FAIL' $(B)/$@.log
host: $(HPARTS) $(H2PARTS)
HSRC    := tb_host.sv $(S)/hs_host.v $(filter-out tb_core.sv,$(CSRC))
$(VW)/host/tb_host: NT = 4
$(VW)/host2/tb_host: NT = 2
$(VW)/host/tb_host $(VW)/host2/tb_host: $(HSRC)
	@mkdir -p $(@D)
	@verilator --binary --timing -j 4 -O3 -Wno-fatal -Wno-lint -Wno-style -GNT=$(NT) --top-module tb_host \
	  --Mdir $(@D) -o tb_host $(HSRC) > $(@D)/build.log 2>&1 || { grep -A4 -i error $(@D)/build.log | head -40; exit 1; }
$(HPARTS): $(VW)/host/tb_host $(B)/core/count.txt
$(H2PARTS): $(VW)/host2/tb_host $(B)/core/count.txt
$(HPARTS) $(H2PARTS):
	@$(VW)/$(basename $@)/tb_host +part=$(subst .,,$(suffix $@)) +dir=$(B)/core +verilator+seed+1$(subst .,,$(suffix $@)) \
	  > $(B)/$@.log; cat $(B)/$@.log
	@grep -q '^PASS tb_' $(B)/$@.log && ! grep -q '^FAIL' $(B)/$@.log
top: $(TPARTS)
TSRC    := $(S)/tt_um_halolb39102_hindsight.v $(S)/hs_host.v $(filter-out tb_core.sv %/hs_sram_bb.v,$(CSRC))
$(B)/top.vvp: SRCS := $(TSRC) $(RAMSRC)
$(B)/top/uart.txt: gen_top.py ../tools/hindsight/isa.py $(wildcard ../programs/*.hs)
	@python3 -B gen_top.py $(B)/top
$(TPARTS): $(B)/top.vvp $(B)/top/uart.txt
$(LOGPARTS) $(TPARTS):
	@vvp -n $(B)/$(basename $@).vvp +part=$(subst .,,$(suffix $@)) > $(B)/$@.log; cat $(B)/$@.log
	@grep -q '^PASS tb_' $(B)/$@.log && ! grep -q '^FAIL' $(B)/$@.log

# The sources must be plain Verilog-2005.
v2005:
	@iverilog -g2005 -Wall -t null $(S)/*.v && echo "PASS verilog-2005"

lint:
	@verilator --lint-only -Wall $(S)/*.v && echo "PASS lint"
	@verilator --lint-only -Wall +define+HS_TRACE $(S)/*.v && echo "PASS lint with HS_TRACE"
	@verilator --lint-only -Wall -GNT=2 $(S)/*.v && echo "PASS lint of two threads"

# The whole chip in Yosys: no latch of any kind, no combinational loop, no net without a driver, before and after synthesis.
struct:
	@mkdir -p $(B)
	@yosys -p 'read_verilog $(wildcard $(S)/*.v); hierarchy -check -top tt_um_halolb39102_hindsight; proc; select -assert-none t:*latch*; check -assert; synth -flatten; select -assert-none t:*latch* t:*DLATCH*; check -assert' \
	  > $(B)/struct.log 2>&1 && echo "PASS struct: no latches, loops or undriven nets" || { grep "ERROR\|Latch" $(B)/struct.log; exit 1; }

clean:
	rm -rf $(B) $(VW)
.PHONY: all lint v2005 struct clean log walker core host top $(BLOCKS) $(PARTS)
