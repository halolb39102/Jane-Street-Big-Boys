# make                    chip tests on the RTL in ../src, with IHP's models of the two memories
# make SRAM=0             the same with flip-flop memories, faster
# make BACKEND=model      the same tests on Kaan's model (tools/hindsight), behind the same pins
# make BACKEND=empty      the same tests on an empty chip. They must all fail, clearly
# make GATES=yes          on the netlist, needs PDK_ROOT and Icarus 13
# make NIGHT=1            the long random tests (test_faults.py) instead of the first set
# make WAVES=1            writes tb.fst, for gtkwave or surfer
# SEED=1 COCOTB_TEST_FILTER=test_reset_values make ...     one test with one seed

SIM ?= icarus
ifeq ($(WAVES),1)
FST = -fst
COMPILE_ARGS += -DWAVES
else
FST =
endif
TOPLEVEL_LANG ?= verilog
BACKEND ?= rtl
SRAM ?= 1
SRC_DIR = $(CURDIR)/../src

# The one list of source files is in info.yaml. Tiny Tapeout reads the same one.
PROJECT_SOURCES := $(shell sed -n '/^  source_files:/,/^[^ ]/s/^ *- *"\(.*\)".*/\1/p' ../info.yaml)
# As long as info.yaml lists only the Phase 0 UART, its own test runs.
CHIP := $(filter hs_core.v,$(PROJECT_SOURCES))

COMPILE_ARGS += -DSIM -I$(SRC_DIR)

ifeq ($(SRAM),0)
SRAM_MODEL = $(CURDIR)/sram_model/fast.v
else
SRAM_MODEL = $(addprefix $(CURDIR)/sram_model/,RM_IHPSG13_1P_1024x32_c2_bm_bist.v RM_IHPSG13_1P_512x32_c2_bm_bist.v RM_IHPSG13_1P_core_behavioral_bm_bist.v)
endif

ifeq ($(GATES),yes)
SIM_BUILD     = sim_build/gl$(SRAM)
COMPILE_ARGS += -DGL_TEST -DFUNCTIONAL
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
VERILOG_SOURCES += $(if $(CHIP),$(SRAM_MODEL))
# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v
else ifeq ($(BACKEND),rtl)
SIM_BUILD        = sim_build/rtl$(SRAM)
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES)) $(if $(CHIP),$(SRAM_MODEL))
else
SIM_BUILD        = sim_build/$(BACKEND)
VERILOG_SOURCES += $(CURDIR)/stub/$(BACKEND).v
endif

VERILOG_SOURCES += $(CURDIR)/tb.v
TOPLEVEL = tb

ifeq ($(BACKEND)$(CHIP),rtl)
COCOTB_TEST_MODULES ?= test
else ifeq ($(NIGHT),1)
COCOTB_TEST_MODULES ?= test_faults
else
COCOTB_TEST_MODULES ?= test_chip
endif

export BACKEND
export PYTHONPATH := $(CURDIR):$(PYTHONPATH)

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
