import json
from pathlib import Path
import random
import re

import pytest

from tools.hindsight import asm, isa
from tools.hindsight.checker import check


ROOT = Path(__file__).parents[3]
GOLDEN = Path(__file__).with_name("fixtures") / "assembler_v1.json"


def test_original_program_words():
    for filename, fixture in json.loads(GOLDEN.read_text(encoding="utf-8")).items():
        actual = isa.assemble(fixture["source"], filename=filename)
        assert actual == {int(pc): int(word, 16) for pc, word in fixture["words"].items()}, filename


def test_directives_conditionals_and_external_wire_alias():
    source = """
.def WIDTH 1 + 2 * 3
.def PAD W0
.org WIDTH + 1
.if WIDTH == 7
    .if 0
        broken!!
    .else
        step a=PAD:1
    .endif
.else
    broken!!
.endif
    mov X, values
values: .table 0x01234567, 1 << 31, values
.table other 0x100, 0x101
.org 20
    .word (values + WIDTH) * 2
"""
    assembled = isa.assemble_source(source, defs={"PAD": "W3"})
    assert assembled.words == {
        8: 0x0b000000, 9: isa.assemble("mov X, 10")[0],
        10: 0x01234567, 11: 0x80000000, 12: 10, 13: 0x100, 14: 0x101, 20: 34,
    }
    assert assembled.labels == {"values": 10, "other": 13}


def test_source_diagnostics_errors_and_timeout_rounding():
    program = """.org 2
first: nop
.org 2
    nop
.org 10
    step adv=64
    wait rise W4
    wait rise W0 tmo=-0.5 -> 11
    wait rise W0 ->
    pull x
    nop extra
    step a=W0:1 in=W1
    step a=W2:1 b=W2:0
.org 512
"""
    with pytest.raises(isa.AsmError) as caught:
        isa.assemble(program, filename="bad.hs")
    diagnostics = caught.value.diagnostics
    assert len(diagnostics) == 10
    assert "bad.hs:6:14: error" in str(caught.value)
    assert any("always late" in item.message for item in diagnostics)
    assert any("same wire" in item.message for item in diagnostics)
    assert len(isa.assemble_source("wait any W0 tmo=16 -> 0").warnings) == 0
    warning, = isa.assemble_source("wait any W0 tmo=17 -> 0").warnings
    assert "rounded up to 20 clocks" in warning.message


def test_errors_stop_at_twenty_and_check_forward_loop_range():
    with pytest.raises(isa.AsmError) as caught:
        isa.assemble("unknown\n" * 50)
    assert len(caught.value.diagnostics) == 20
    with pytest.raises(isa.AsmError, match="loop distance 16"):
        isa.assemble("first: nop\n" + "nop\n" * 15 + "step loop=first")
    with pytest.raises(isa.AsmError, match="loop distance -1"):
        isa.assemble("step loop=next\nnext: halt")


def test_100000_random_legal_words_round_trip():
    rng = random.Random(20261226)
    wanted = 100000
    assembled = 0
    choices = [
        lambda addr: f"step adv={rng.randrange(64)} a=W0:bit b=W2:inv loop={rng.randrange(max(0, addr - 15), addr + 1)}",
        lambda addr: f"step in=W{rng.randrange(4)} adv={rng.choice(['none', 'per', 'half'])} chk lsb trk",
        lambda addr: f"wait {rng.choice(list(isa.WMODE))} W0 W3 in=W{rng.randrange(4)} esc=W1W2 -> {rng.randrange(512)}",
        lambda addr: f"wait any W1 tmo={rng.randrange(245761)} -> {rng.randrange(512)}",
        lambda addr: f"jmp !{rng.choice(sorted(isa.IMM_COND))} {rng.randrange(256)} {rng.randrange(512)}",
        lambda addr: f"jmp {rng.choice(sorted(set(isa.COND) - isa.IMM_COND))} {rng.randrange(512)}",
        lambda addr: f"{rng.choice(list(isa.ALU))} {rng.choice(list(isa.REG)[:7])}, {rng.randrange(65536)}",
        lambda addr: f"{rng.choice(list(isa.ALU))} {rng.choice(list(isa.REG)[:7])}, {rng.choice(list(isa.REG))}",
        lambda addr: f"adv {rng.randrange(1 << 20) / 16}",
        lambda addr: f"adv {rng.choice(list(isa.REG))}",
        lambda addr: rng.choice(["mark", "back", f"back {rng.randrange(4)}", f"sync {rng.randrange(65536)}"]),
        lambda addr: rng.choice(["pull", "pull lsb", "push", f"push lsb x t{rng.randrange(4)}"]),
        lambda addr: f"{rng.choice(['ld','st'])} {rng.choice(list(isa.REG)[:7])}, {rng.choice('XY')}, {rng.randrange(512)}",
        lambda addr: f"irq {rng.randrange(4)}",
        lambda addr: rng.choice(list(isa.CFN)),
    ]
    while assembled < wanted:
        length = min(512, wanted - assembled)
        source = "\n".join(rng.choice(choices)(addr) for addr in range(length))
        words = isa.assemble(source)
        decoded = isa.disassemble_image(words)
        assert ".word " not in decoded
        assert isa.assemble(decoded) == words
        assembled += length


def test_raw_words_and_sparse_disassembler():
    words = {0: 0, 2: 7 << 29, 3: 0x10048000, 511: 0xffffffff}
    assert isa.assemble(isa.disassemble_image(words)) == words


def test_cli_images_are_big_endian_and_overlap_is_a_diagnostic(tmp_path, capsys):
    first, second = [tmp_path / path for path in ("first.hs", "second.hs")]
    first.write_text(".org 1\n.word 0xdeadbeef\n", encoding="utf-8")
    second.write_text(".org 3\nhalt\n", encoding="utf-8")
    binary, hexfile, listing = [tmp_path / path for path in ("image.bin", "image.hex", "image.lst")]
    assert asm.main([str(first), str(second), "--bin", str(binary), "--hex", str(hexfile), "--list", str(listing)]) == 0
    assert binary.read_bytes() == bytes.fromhex("00000000deadbeef00000000c4000000")
    assert hexfile.read_text() == "00000000\ndeadbeef\n00000000\nc4000000\n"
    assert "003  c4000000     2 halt" in listing.read_text()
    assert asm.main(["--disassemble", "--format", "bin", str(binary)]) == 0
    assert isa.assemble(capsys.readouterr().out)[1] == 0xdeadbeef
    second.write_text(".org 1\nhalt\n", encoding="utf-8")
    assert asm.main([str(first), str(second)]) == 1
    captured = capsys.readouterr()
    assert "overlaps" in captured.err and "Traceback" not in captured.err


def test_checker_paths_shortfalls_and_promise_warnings():
    program = """start: wait rise W0 tmo=20 -> fail
    jmp lin out
    adv 24
out: step adv=1 a=W1:1
    pull
    back 2
    step a=W1:0
    ld X, Y, 3
    jmp txempty start
fail: wait high W2
    halt
"""
    notes = [str(note) for note in check(isa.assemble_source(program))]
    assert any("2 turns, 22 clocks needed, 1 clocks advance, short by 21" in note for note in notes)
    assert any("3 turns, 26 clocks needed, 25 clocks advance, short by 1" in note for note in notes)
    assert sum("breaks the promise" in note for note in notes) == 3
    assert any("no SYNC" in note for note in notes)
    assert any("wait forever" in note for note in notes)


def test_encoding_tables_match_isa_document():
    document = (ROOT / "docs/isa.md").read_text(encoding="utf-8")
    sections = {name: body for _, name, body in re.findall(
        r"^### (\d) (\w+)[^\n]*\n(.*?)(?=^### |^## |\Z)", document, re.M | re.S)}
    groups = {name: int(number) for number, name in re.findall(r"^### (\d) (\w+)", document, re.M)}
    assert groups == isa.OP

    condition = {}
    for match in re.finditer(r"(?:^|\|)\s*(\d+(?:[-,]\s*\d+)?)\s*\|\s*([a-z]\w*(?:[,-]\s*[a-z]\w*)?)", sections["JMP"], re.M):
        numbers, names = match.groups()
        if "-" in numbers:
            first, last = map(int, numbers.split("-"))
            prefix, start = names.split("-")[0][:-1], int(names.split("-")[0][-1])
            condition.update({f"{prefix}{start + i}": code for i, code in enumerate(range(first, last + 1))})
        else:
            condition.update(zip((name.strip() for name in names.split(",")), map(int, numbers.split(","))))
    assert condition == isa.COND

    slots = {"TIME": isa.TFN, "IO": isa.IFN}
    for group, names in slots.items():
        rows = re.findall(r"^\| (\d) \| \x60([^\x60 ]+)([^\x60]*)\x60", sections[group], re.M)
        parsed = {(name + "r" if name == "adv" and rest.strip() == "REG" else name): int(number)
                  for number, name, rest in rows}
        assert parsed == names

    for group, marker, names in [("WAIT", "0 any change", isa.WMODE),
                                  ("ALU", "0 mov", isa.ALU), ("CTL", "0 \x60nop", isa.CFN)]:
        entry = next(line for line in sections[group].splitlines() if marker in line)
        normalized = entry.replace("any change", "any").replace("all high", "high").replace("all low", "low")
        clause = normalized.partition("Bits 25:23")[0].partition("Group 7")[0]
        assert {name: int(number) for number, name in re.findall(r"(\d) \x60?(\w+)", clause)
                if name in names} == names

    values = next(line for line in sections["STEP"].splitlines() if line.startswith("Value codes:"))
    phrases = ["nothing", "low", "high", "release", "next bit of OSR", "opposite of drive A", "NRZI", "top bit of CRC"]
    for value, phrase in zip(isa.VAL.values(), phrases):
        assert re.search(rf"\b{value} {phrase}", values)
    assert dict(zip(isa.VAL, range(8))) == isa.VAL
    assert re.search(r"advance: 0 none, 1 PER, 2 PER/2, 3", sections["STEP"])
    assert isa.ADV == {"none": 0, "per": 1, "half": 2}

    registers = re.search(r"destination: (.*)\. Bit 18:.*?plus (.*?)\.", sections["ALU"])
    assert {name: int(code) for code, name in re.findall(r"(\d+) ([A-Z]+)", ", ".join(registers.groups()))} == isa.REG
