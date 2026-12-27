"""Program images for tb_top.v, from programs/. Lines: P address word, S thread start."""
import importlib.util, pathlib, sys
HERE = pathlib.Path(__file__).resolve().parent
# Only this file. The package would also load the reference model, which this side must not see.
spec = importlib.util.spec_from_file_location("isa", HERE.parent / "tools/hindsight/isa.py")
isa = importlib.util.module_from_spec(spec); sys.modules["isa"] = isa; spec.loader.exec_module(isa)
OUT = pathlib.Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)

TIMES = """ sync 100          ; one low pulse of 7 clocks on W0, then released. T stays at the last drive
 step a=W0:0
 step adv=7 a=W0:1
 step adv=20 a=W0:z
 halt"""

def image(out, *progs):
    words, text = {}, []
    org = 0
    for thread, (name, defs) in enumerate(progs):
        src = TIMES if name == "times" else (HERE.parent / "programs" / f"{name}.hs").read_text()
        if name == "i2c_target" and out == "i2c_slack": src = src.replace("step adv=24 a=W1:0", "step adv=32 a=W1:0")
        a = isa.assemble_source(src, org=org, defs=defs)
        assert not set(a.words) & set(words), f"{out}: programs overlap"
        words.update(a.words); text.append(f"S {thread} {org:x}")
        org = max(words) + 1
    top = org
    assert top <= 384, f"{out}: {top} words"          # 384 to 511 is the memory of the I2C target
    (OUT / f"{out}.txt").write_text("".join(f"P {k:x} {w:x}\n" for k, w in sorted(words.items())) + "\n".join(text) + "\n")
    print(f"gen_top: {out}, {len(words)} words")

F1M = dict(P=65, F=2)                                   # 921600 baud
image("times", ("times", {}))
image("uart", ("uart_tx", {}), ("uart_rx", {}))
image("spi", ("spi_ctrl", {}))
image("spi_slow", ("spi_ctrl", dict(H=30)))
image("i2c", ("i2c_ctrl", {}), ("i2c_target", {}))
# i2c_target.hs drives ACK 24 clocks after SCL fell, and after a data byte it can be one clock too late for that. With 32 it is not
image("i2c_slack", ("i2c_ctrl", {}), ("i2c_target", {}))
image("i2c_full", ("i2c_ctrl", dict(FULL=1)), ("i2c_target", dict(FULL=1, MEM_BASE=384, MEM_MASK=127)))
image("mix", ("uart_tx", F1M), ("spi_ctrl", {}), ("uart_rx", F1M))
