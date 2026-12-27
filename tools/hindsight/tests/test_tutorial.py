import re
from tools.hindsight.bench import ROOT, Bench
from tools.hindsight.isa import assemble


def test_tutorial(tmp_path,monkeypatch):
    text = (ROOT/"docs/tutorial.md").read_text(encoding="utf8")
    first, second, test = re.findall(r"```(?:asm|python)\n(.*?)```",text,re.S)
    b = Bench()
    b.chip.load(assemble(first))
    b.chip.start(0,0)
    b.dev = [lambda t,_:{0:int(not 100<=t<120)}]
    b.run(300)
    assert b.chip.th[0].rx == [1]
    monkeypatch.chdir(tmp_path)
    for offset,expected in [(40,0),(50,1)]:
        (tmp_path/"pulse.hs").write_text(second.replace("adv=40",f"adv={offset}"))
        namespace = {}
        exec(test,namespace)
        namespace["test_pulses"]()
        exec(test.replace("(60, 0)",f"(60, 0), (45, {expected})"),namespace)
        namespace["test_pulses"]()
