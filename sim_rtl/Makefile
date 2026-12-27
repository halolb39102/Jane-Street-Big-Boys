# Self-checking test benches for the blocks in src/. Needs Icarus Verilog 13 and Verilator in PATH, and IHP's SRAM model.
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
PARTS   := $(LOGPARTS) $(WPARTS)
# Verilator cannot build in a folder whose path has a space, so its files go to the system's folder for temporary files.
VW      := $(or $(TMPDIR),/tmp)/hs_sim_$(shell echo "$(CURDIR)/$(B)" | cksum | cut -d' ' -f1)

all: $(BLOCKS) $(PARTS) v2005 lint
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
$(LOGPARTS):
	@vvp -n $(B)/$(basename $@).vvp +part=$(subst .,,$(suffix $@)) > $(B)/$@.log; cat $(B)/$@.log
	@grep -q '^PASS tb_' $(B)/$@.log && ! grep -q '^FAIL' $(B)/$@.log

# The sources must be plain Verilog-2005.
v2005:
	@iverilog -g2005 -Wall -t null $(S)/*.v && echo "PASS verilog-2005"

# Until the top uses every block, the blocks are tops of their own.
lint:
	@verilator --lint-only -Wall -Wno-MULTITOP $(S)/*.v && echo "PASS lint"

clean:
	rm -rf $(B) $(VW)
.PHONY: all lint v2005 clean log walker $(BLOCKS) $(PARTS)
