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
BLOCKS  := fifo actq pads mem

all: $(BLOCKS) v2005 lint
	@echo "ALL PASS"

fifo: SRCS := $(S)/hs_fifo.v
actq: SRCS := $(S)/hs_actq.v $(S)/hs_fifo.v $(S)/hs_pads.v
pads: SRCS := $(S)/hs_pads.v
mem:  SRCS := $(S)/hs_prog_mem.v $(S)/hs_log_mem.v $(RAMSRC)

$(BLOCKS):
	@mkdir -p $(B)
	@$(IV) -o $(B)/$@.vvp -s tb_$@ tb_$@.v $(SRCS)
	@vvp -n $(B)/$@.vvp | tee $(B)/$@.log
	@grep -q '^PASS tb_$@$$' $(B)/$@.log && ! grep -q '^FAIL' $(B)/$@.log

# The sources must be plain Verilog-2005.
v2005:
	@iverilog -g2005 -Wall -t null $(S)/*.v && echo "PASS verilog-2005"

# Until the top uses every block, the blocks are tops of their own.
lint:
	@verilator --lint-only -Wall -Wno-MULTITOP $(S)/*.v && echo "PASS lint"

clean:
	rm -rf $(B)
.PHONY: all lint v2005 clean $(BLOCKS)
