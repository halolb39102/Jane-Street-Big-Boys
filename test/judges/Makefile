# Tests of the judges, without our chip.   make   |   SEED=1234 make   |   COCOTB_TEST_MODULES=test_i2c make
SIM ?= icarus
TOPLEVEL_LANG = verilog
VERILOG_SOURCES = $(CURDIR)/tb_judges.v
TOPLEVEL = tb_judges
COCOTB_TEST_MODULES ?= test_pads,test_uart,test_spi,test_i2c
export PYTHONPATH := $(CURDIR)/..:$(CURDIR):$(PYTHONPATH)
include $(shell cocotb-config --makefiles)/Makefile.sim
