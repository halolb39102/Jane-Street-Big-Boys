import pytest
from zipfile import ZipFile
from host.hindsight import Hindsight
from tools.hindsight.host import Host
from tools.hindsight.isa import assemble
from tools.hindsight.sigrok import export
from tools.demos import first, burst, fault


@pytest.mark.parametrize("seed",range(20))
def test_demos(seed,tmp_path):
    first.run(seed)
    burst.run(seed)
    fault.run(seed,tmp_path/"fault.vcd")
    assert (tmp_path/"fault.vcd").read_text().count("#")==1024


def test_driver():
    io = Host()
    d = Hindsight(io).connect()
    d.load(assemble("again: pull lsb\nmov X, OSR\npush x\njmp again"))
    t = d.thread(2).start(pins=(2,3),open_drain=(1,),poly=0x8000)
    t.send(b"demo")
    assert t.receive(4,1)==b"demo" and not any(t.flags().values())
    with pytest.raises(TimeoutError):
        t.receive(1,0)
    io.reset()
    with pytest.raises(RuntimeError,match="reload"):
        t.send(b"h")


def test_history_wrap_and_export(tmp_path):
    io = Host()
    d = Hindsight(io).connect()
    io.chip.now = (1<<22)-2200
    for i in range(2680):
        io.chip.clock(i&1023)
    hist = d.history()
    assert len(hist)==1024
    assert hist[0][0]==0 and hist[-1][0]==17050
    assert [v for _,v in hist] == [i&1023 for i in range(1656,2680)]
    path = tmp_path/"test.sr"
    export(path,[0,1023],list("abcdefghij"))
    with ZipFile(path) as z:
        assert z.read("logic-1-1")==bytes([0,0,255,3])
        assert b"unitsize=2" in z.read("metadata")


def test_id_and_verify():
    class Broken(Host):
        def read(self,space,addr,count=1):
            if space==1 and addr==7:
                return [42]
            return super().read(space,addr,count)
    d = Hindsight(Broken()).connect()
    with pytest.raises(RuntimeError,match="Word 7"):
        d.load({6:0,7:0})
    d.io.read = lambda *args:[0]
    with pytest.raises(RuntimeError,match="HSD1"):
        d.connect()
