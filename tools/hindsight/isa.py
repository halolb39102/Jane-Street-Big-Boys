"""Hindsight ISA v1 tables: encoder, decoder and a small text assembler.
Written from docs/isa.md. 32-bit words, 512-word program memory."""
import ast
from dataclasses import dataclass
from fractions import Fraction
import operator
import re
OP = dict(STEP=0, WAIT=1, JMP=2, ALU=3, TIME=4, IO=5, CTL=6)
VAL = {'-':0, '0':1, '1':2, 'z':3, 'bit':4, 'inv':5, 'nrzi':6, 'crc':7}
ADV = dict(none=0, per=1, half=2)              # 3 = immediate
WMODE = dict(any=0, rise=1, fall=2, high=3, low=4)
COND = dict(always=0, cnt0=1, decnz=2, x0=3, y0=4, xeq=5, isreq=6, pin0=7, pin1=8, pin2=9, pin3=10,
            lin=11, mis=12, run=13, crcy=14, to=15, ev0=16, ev1=17, ev2=18, ev3=19, xlty=20, xeqy=21,
            agelt=22, txempty=23, lost=24)
ALU = dict(mov=0, add=1, sub=2, shl=3, shr=4, xor=5, **{'and':6, 'or':7})
REG = dict(X=0, Y=1, OSR=2, CNT=3, CRC=4, PER=5, PERF=6, AGE=7, GAP=8, ISR=9)
TFN = dict(adv=0, advr=1, mark=2, back=3, sync=4)
IFN = dict(pull=0, push=1, ld=2, st=3, irq=4)
CFN = dict(nop=0, halt=1, freeze=2)


@dataclass(frozen=True)
class Diagnostic:
    filename: str
    line: int
    column: int
    message: str
    severity: str = "error"

    def __str__(self):
        return f"{self.filename}:{self.line}:{self.column}: {self.severity}: {self.message}"


class AsmError(Exception):
    def __init__(self, message, diagnostics=(), token=None):
        super().__init__(message)
        self.diagnostics = diagnostics
        self.token = token


@dataclass(frozen=True)
class Entry:
    address: int
    source: str
    diagnostic: Diagnostic


@dataclass
class Assembly:
    words: dict[int, int]
    entries: dict[int, Entry]
    labels: dict[str, int]
    warnings: list[Diagnostic]


NAME = r"[A-Za-z_]\w*"
IMM_COND = {"xeq", "isreq", "run", "agelt"}
OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
    ast.LShift: operator.lshift, ast.RShift: operator.rshift, ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_, ast.BitXor: operator.xor,
}
COMPARISONS = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
    ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
}


def _expression(text, names):
    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if isinstance(node.value, int):
                return node.value
            return Fraction(ast.get_source_segment(text, node))
        if isinstance(node, ast.Name):
            if node.id in names:
                value = names[node.id]
                if isinstance(value, str) and not re.fullmatch(NAME, value):
                    return _expression(value, {})
                return value
            if re.fullmatch(r"W[0-3]", node.id):
                return node.id
            raise AsmError(f"unknown name '{node.id}'; define it before use", token=node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Invert, ast.Not)):
            operand = visit(node.operand)
            return {ast.UAdd: operator.pos, ast.USub: operator.neg,
                    ast.Invert: operator.invert, ast.Not: operator.not_}[type(node.op)](operand)
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, (ast.LShift, ast.RShift)) and not 0 <= right <= 64:
                raise AsmError("shift must be between 0 and 64 in an expression")
            if isinstance(node.op, ast.Div):
                return Fraction(left) / right
            return OPERATORS[type(node.op)](left, right)
        if isinstance(node, ast.Compare) and all(type(op) in COMPARISONS for op in node.ops):
            values = [visit(node.left)] + [visit(item) for item in node.comparators]
            return int(all(COMPARISONS[type(op)](a, b)
                           for op, a, b in zip(node.ops, values, values[1:])))
        raise AsmError("expected a number, name, or simple arithmetic expression")

    text = text.strip()
    try:
        return visit(ast.parse(text, mode="eval").body)
    except (SyntaxError, ArithmeticError, TypeError, ValueError, RecursionError):
        raise AsmError(f"invalid expression '{text}'; use simple numeric arithmetic", token=text) from None


def _literal(value):
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return str(value.numerator)
        return f"{value.numerator}/{value.denominator}"
    return str(int(value)) if isinstance(value, bool) else str(value)


def _number(value, what):
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError):
        try:
            return Fraction(int(value, 0))
        except ValueError:
            raise AsmError(f"{what}: expected a number, got '{value}'", token=value) from None


def _num(value, bits, what):
    number = _number(value, what)
    if number.denominator != 1 or not 0 <= number < 1 << bits:
        raise AsmError(f"{what}: use an integer from 0 to {(1 << bits) - 1}, got '{value}'", token=value)
    return int(number)


def _wire(value):
    if not re.fullmatch(r"W[0-3]", value):
        raise AsmError(f"expected a wire W0..W3, got '{value}'", token=value)
    return int(value[1])


def enc_tmo(n):
    """Return the 7-bit timeout encoding, rounding toward a later timeout."""
    if n < 0:
        raise AsmError(f"timeout {n} is negative; use 0 through 245760 clocks")
    for exponent in range(8):
        unit = 1 << (2 * exponent)
        mantissa = -(-n // unit)
        if mantissa <= 15:
            return (exponent << 4) | mantissa
    raise AsmError(f"timeout {n} is above 245760 clocks; use 0 through 245760")


def assemble(text, org=0, defs=None, *, filename="<string>"):
    return assemble_source(text, org, defs, filename=filename).words


def assemble_source(text, org=0, defs=None, *, filename="<string>"):
    definitions = dict(defs or {})
    labels, entries, pending, errors, warnings = {}, {}, {}, [], []
    conditions = []
    pc = org

    def diagnostic(line, column, message, severity="error"):
        return Diagnostic(str(filename), line, column, message, severity)

    def error(line, column, message):
        if len(errors) < 20:
            errors.append(diagnostic(line, column, message))

    def label(name):
        if name in labels or name in definitions:
            raise AsmError(f"'{name}' is already defined; choose a distinct label", token=name)
        labels[name] = pc

    def reserve(source, instruction, location, environment):
        nonlocal pc
        if pc in entries:
            raise AsmError(f"address {pc} overlaps line {entries[pc].diagnostic.line}; choose a different .org")
        if not 0 <= pc < 512:
            raise AsmError(f"address {pc} lies outside 512-word memory; use addresses 0 through 511")
        entries[pc] = Entry(pc, source, location)
        pending[pc] = instruction, environment
        pc += 1

    if not isinstance(org, int) or not 0 <= org < 512:
        error(1, 1, "origin must be an integer from 0 to 511")
        pc = 0

    for line, raw in enumerate(text.splitlines(), 1):
        source = raw.partition(";")[0]
        column = len(source) - len(source.lstrip()) + 1
        instruction = source.strip()
        if not instruction:
            continue
        op, _, operands = instruction.partition(" ")
        directive = instruction.split(None, 1)
        if op.startswith(".") or directive[0].startswith("."):
            op, operands = directive[0], directive[1] if len(directive) == 2 else ""
        active = conditions[-1][0] if conditions else True
        try:
            if op == ".if":
                result = bool(_expression(operands, definitions)) if active else False
                conditions.append((active and result, active, False, line))
                continue
            if op in {".else", ".endif"}:
                if not conditions:
                    raise AsmError(f"{op} has no matching .if")
                if operands:
                    raise AsmError(f"{op} takes no operands")
                selected, parent, seen_else, opening = conditions.pop()
                if op == ".else":
                    if seen_else:
                        conditions.append((selected, parent, seen_else, opening))
                        raise AsmError("only one .else is permitted per .if")
                    conditions.append((parent and not selected, parent, True, opening))
                continue
            if not active:
                continue
            match = re.match(rf"({NAME}):\s*", instruction)
            if match:
                label(match[1])
                column += match.end()
                instruction = instruction[match.end():]
                if not instruction:
                    continue
            parts = instruction.split(None, 1)
            op, operands = parts[0], parts[1] if len(parts) == 2 else ""
            if op == ".def":
                parts = operands.split(None, 1)
                if len(parts) != 2 or not re.fullmatch(NAME, parts[0]):
                    raise AsmError("use .def NAME expression")
                name, value = parts
                if name in labels:
                    raise AsmError(f"'{name}' is already a label; choose a distinct constant", token=name)
                if name not in definitions:
                    definitions[name] = _expression(value, definitions)
                continue
            if op == ".org":
                pc = _num(_literal(_expression(operands, definitions)), 9, "origin")
                continue
            location = diagnostic(line, column, "")
            if op == ".table":
                named = re.match(rf"({NAME})(?::|\s+)\s*(.+)$", operands)
                if not match and named and not named[2].startswith(","):
                    label(named[1])
                    operands = named[2]
                if not match and not named:
                    raise AsmError("name the table with label: .table or .table label")
                values = operands.split(",")
                if not operands or any(not item.strip() for item in values):
                    raise AsmError("use label: .table expression, expression or .table label expression, expression")
                for value in values:
                    reserve(raw, f".word {value}", location, definitions.copy())
            else:
                reserve(raw, instruction, location, definitions.copy())
        except AsmError as exc:
            where = raw.find(exc.token, column - 1) + 1 if exc.token else 0
            error(line, where or column, str(exc))

    for _, _, _, line in conditions:
        error(line, 1, ".if has no matching .endif")

    words = {}
    for address, (instruction, environment) in pending.items():
        location = entries[address].diagnostic

        def warn(token, message):
            where = entries[address].source.find(token, location.column - 1) + 1
            warnings.append(diagnostic(location.line, where or location.column, message, "warning"))

        try:
            if instruction.split()[0] == ".word":
                expression = instruction.split(None, 1)[1] if len(instruction.split(None, 1)) == 2 else ""
                value = _expression(expression, labels | environment)
                words[address] = _num(_literal(value), 32, ".word")
            else:
                # Do not replace identifiers inside a numeric literal such as 0xff.
                expanded = re.sub(rf"\b({NAME})\b", lambda m: _literal(environment.get(m[1], m[1])), instruction)
                words[address] = _encode(expanded.replace(",", " ").split(), address, labels, warn)
        except AsmError as exc:
            where = entries[address].source.find(exc.token, location.column - 1) + 1 if exc.token else 0
            if not where and exc.token:
                aliases = [key for key, value in environment.items() if _literal(value) == exc.token]
                offsets = [entries[address].source.find(key, location.column - 1) + 1 for key in aliases]
                where = next((offset for offset in offsets if offset), 0)
            error(location.line, where or location.column, str(exc))
    if errors:
        errors.sort(key=lambda item: (item.line, item.column))
        raise AsmError("\n".join(map(str, errors)), errors)
    return Assembly(words, entries, labels, warnings)


def _encode(tokens, pc, labels, warn):
    op, args = tokens[0], tokens[1:]

    def arity(low, high, usage):
        if not low <= len(args) <= high:
            raise AsmError(f"use {usage}")

    def target(value):
        if value in labels:
            value = str(labels[value])
        elif re.fullmatch(NAME, value):
            raise AsmError(f"unknown label '{value}'; define it or use an address 0 through 511", token=value)
        return _num(value, 9, "address")

    def register(value, writable=False):
        if value not in REG or writable and REG[value] > 6:
            choices = "X, Y, OSR, CNT, CRC, PER, or PERF" if writable else "an ISA register"
            raise AsmError(f"invalid register '{value}'; use {choices}", token=value)
        return REG[value]

    def fields(keys, flags, items):
        values, enabled = {}, set()
        for item in items:
            key, sep, value = item.partition("=")
            if key in values or key in enabled:
                raise AsmError(f"duplicate '{key}'; specify it once", token=item)
            if sep and key in keys and value and "=" not in value:
                values[key] = value
            elif not sep and key in flags:
                enabled.add(key)
            else:
                options = ", ".join(sorted(keys | flags))
                raise AsmError(f"invalid {op} option '{item}'; expected one of {options}", token=item)
        return values, enabled

    if op == "step":
        options, flags = fields({"a", "b", "in", "adv", "loop"}, {"chk", "trk", "lsb"}, args)
        word = 0
        for port, value_bit, wire_bit in (("a", 26, 24), ("b", 21, 19)):
            if port in options:
                wire, _, value = options[port].partition(":")
                if value not in VAL:
                    raise AsmError(f"use {port}=W0:value with value -, 0, 1, z, bit, inv, nrzi, or crc",
                                   token=options[port])
                word |= VAL[value] << value_bit | _wire(wire) << wire_bit
        driven_wires = [word >> wire & 3 for value, wire in ((26, 24), (21, 19))
                        if word >> value & 7]
        if driven_wires and ("in" in options or "trk" in flags):
            raise AsmError("STEP drive with sample or trk is always late; use separate STEPs")
        if len(driven_wires) == 2 and driven_wires[0] == driven_wires[1]:
            raise AsmError("STEP drives the same wire twice; name two distinct wires")
        if "in" in options:
            word |= 1 << 18 | _wire(options["in"]) << 16
        word |= ("chk" in flags) << 15 | ("trk" in flags) << 14 | ("lsb" in flags)
        advance = options.get("adv", "none")
        if advance in ADV:
            word |= ADV[advance] << 12
        else:
            word |= 3 << 12 | _num(advance, 6, "STEP advance") << 6
        if "loop" in options:
            distance = pc - target(options["loop"])
            if not 0 <= distance <= 15:
                raise AsmError(f"loop distance {distance}; target this STEP or one of the previous 15 words",
                               token=options["loop"])
            word |= 1 << 5 | distance << 1
        return word

    if op == "wait":
        arity(2, 11, "wait any|rise|fall|high|low W0 [options]")
        mode, *items = args
        if mode not in WMODE:
            raise AsmError(f"unknown wait mode '{mode}'; use any, rise, fall, high, or low", token=mode)
        words = []
        while items and items[0].startswith("W"):
            wire = items.pop(0)
            words.append(_wire(wire))
        if not words:
            raise AsmError("wait needs at least one wire W0..W3", token=items[0] if items else mode)
        word = OP["WAIT"] << 29 | WMODE[mode] << 22
        for wire in words:
            word |= 1 << (25 + wire)
        destination = None
        if "->" in items:
            if len(items) < 2 or items.count("->") != 1 or items[-2] != "->":
                raise AsmError("put exactly one '-> label' at the end of a WAIT", token="->")
            destination = items[-1]
            items = items[:-2]
        options, flags = fields({"in", "tmo", "esc"}, {"chk", "lsb"}, items)
        if ("tmo" in options) + ("esc" in options) != (destination is not None):
            raise AsmError("use either tmo=clocks -> label or esc=W1 -> label")
        if "in" in options:
            word |= 1 << 21 | _wire(options["in"]) << 19
        word |= ("chk" in flags) << 18 | ("lsb" in flags) << 17
        if destination is not None:
            word |= target(destination)
        if "tmo" in options:
            timeout = _number(options["tmo"], "timeout")
            if timeout < 0:
                raise AsmError("timeout must be between 0 and 245760 clocks", token=options["tmo"])
            encoded = enc_tmo(-(-timeout.numerator // timeout.denominator))
            actual = (encoded & 15) << (2 * (encoded >> 4))
            if actual != timeout:
                warn(options["tmo"], f"timeout {options['tmo']} rounded up to {actual} clocks")
            word |= encoded << 9
        if "esc" in options:
            escape = options["esc"]
            if not re.fullmatch(r"(?:W[0-3]){1,4}", escape):
                raise AsmError(f"invalid escape wires '{escape}'; use W0..W3, e.g. esc=W0W3", token=escape)
            word |= 1 << 16
            for wire in re.findall(r"W[0-3]", escape):
                word |= 1 << (9 + _wire(wire))
        return word

    if op == "jmp":
        arity(1, 3, "jmp [condition [number]] target")
        cond = args[0] if len(args) > 1 else "always"
        invert = cond.startswith("!")
        cond = cond.removeprefix("!")
        if cond not in COND:
            raise AsmError(f"unknown jump condition '{cond}'; use an ISA JMP condition", token=args[0])
        expected = 3 if cond in IMM_COND else 2
        if len(args) > 1 and len(args) != expected:
            raise AsmError(f"use jmp {args[0]}{' number' if expected == 3 else ''} target")
        immediate = _num(args[1], 8, "jump operand") if len(args) == 3 else 0
        return OP["JMP"] << 29 | COND[cond] << 24 | invert << 23 | immediate << 15 | target(args[-1])

    if op in ALU:
        arity(2, 2, f"{op} destination, source")
        word = OP["ALU"] << 29 | ALU[op] << 26 | register(args[0], True) << 23
        if args[1] in REG:
            return word | register(args[1]) << 19
        immediate = str(labels[args[1]]) if args[1] in labels else args[1]
        return word | 1 << 18 | _num(immediate, 16, "ALU immediate")

    if op == "adv":
        arity(1, 1, "adv clocks|register")
        word = OP["TIME"] << 29
        if args[0] in REG:
            return word | TFN["advr"] << 26 | register(args[0])
        value = _number(args[0], "advance")
        scaled = value * 16
        if not 0 <= scaled <= (1 << 20) - 1:
            raise AsmError("advance is out of range; use 0 through 65535.9375 clocks", token=args[0])
        return word | round(scaled)

    if op in {"mark", "back", "sync"}:
        word = OP["TIME"] << 29 | TFN[op] << 26
        if op == "mark":
            arity(0, 0, "mark")
        elif op == "back":
            arity(0, 1, "back [thread]")
            if args:
                word |= 1 << 25 | _num(args[0], 2, "thread") << 23
        else:
            arity(1, 1, "sync clocks")
            word |= _num(args[0], 16, "sync clocks")
        return word

    if op in {"pull", "push"}:
        allowed = {"lsb"} if op == "pull" else {"lsb", "x", "t0", "t1", "t2", "t3"}
        _, flags = fields(set(), allowed, args)
        threads = flags & {"t0", "t1", "t2", "t3"}
        if len(threads) > 1:
            raise AsmError("push accepts only one destination thread")
        thread = (4 | int(next(iter(threads))[1])) if threads else 0
        return OP["IO"] << 29 | IFN[op] << 26 | ("lsb" in flags) << 25 | ("x" in flags) << 24 | thread << 21

    if op in {"ld", "st"}:
        arity(3, 3, f"{op} register, X|Y, address")
        if args[1] not in {"X", "Y"}:
            raise AsmError("memory index must be X or Y", token=args[1])
        reg = register(args[0], True)
        return OP["IO"] << 29 | IFN[op] << 26 | reg << 23 | REG[args[1]] << 20 | target(args[2])

    if op == "irq":
        arity(1, 1, "irq 0..3")
        return OP["IO"] << 29 | IFN[op] << 26 | _num(args[0], 2, "interrupt")

    if op in CFN:
        arity(0, 0, op)
        return OP["CTL"] << 29 | CFN[op] << 26

    raise AsmError(f"unknown instruction '{op}'; use an ISA mnemonic or assembler directive", token=op)


_REVERSE = {id(table): {value: key for key, value in table.items()}
            for table in (VAL, ADV, WMODE, COND, ALU, REG)}


def disassemble(word, address=0):
    """Render one word. .word preserves reserved or noncanonical bits exactly."""
    def field(low, width):
        return word >> low & ((1 << width) - 1)

    def name(table, low, width):
        return _REVERSE[id(table)][field(low, width)]

    def wire_mask(low):
        return [f"W{index}" for index in range(4) if field(low + index, 1)]

    group = field(29, 3)
    function = field(26, 3)
    parts = []
    try:
        if group == OP["STEP"]:
            parts = ["step"]
            for port, value, wire in (("a", 26, 24), ("b", 21, 19)):
                if field(value, 3) or field(wire, 2):
                    parts.append(f"{port}=W{field(wire, 2)}:{name(VAL, value, 3)}")
            if field(18, 1):
                parts.append(f"in=W{field(16, 2)}")
            advance = field(12, 2)
            if advance:
                parts.append(f"adv={field(6, 6) if advance == 3 else name(ADV, 12, 2)}")
            if field(5, 1):
                parts.append(f"loop={address - field(1, 4)}")
            parts.extend(flag for flag, bit in (("chk", 15), ("trk", 14), ("lsb", 0)) if field(bit, 1))
        elif group == OP["WAIT"]:
            parts = ["wait", name(WMODE, 22, 3), *wire_mask(25)]
            if field(21, 1):
                parts.append(f"in=W{field(19, 2)}")
            parts.extend(flag for flag, bit in (("chk", 18), ("lsb", 17)) if field(bit, 1))
            if field(16, 1):
                parts += ["esc=" + "".join(wire_mask(9)), "->", str(field(0, 9))]
            elif field(9, 7) or field(0, 9):
                timeout = field(9, 4) << (2 * field(13, 3))
                parts += [f"tmo={timeout}", "->", str(field(0, 9))]
        elif group == OP["JMP"]:
            condition = name(COND, 24, 5)
            parts = ["jmp", ("!" if field(23, 1) else "") + condition]
            if condition in IMM_COND:
                parts.append(str(field(15, 8)))
            parts.append(str(field(0, 9)))
        elif group == OP["ALU"]:
            source = str(field(0, 16)) if field(18, 1) else name(REG, 19, 4)
            parts = [name(ALU, 26, 3), name(REG, 23, 3), source]
        elif group == OP["TIME"]:
            if function == TFN["adv"]:
                parts = ["adv", str(field(0, 20) / 16)]
            elif function == TFN["advr"]:
                parts = ["adv", name(REG, 0, 4)]
            elif function == TFN["mark"]:
                parts = ["mark"]
            elif function == TFN["back"]:
                parts = ["back"] + ([str(field(23, 2))] if field(25, 1) else [])
            elif function == TFN["sync"]:
                parts = ["sync", str(field(0, 16))]
        elif group == OP["IO"]:
            if function in (IFN["pull"], IFN["push"]):
                parts = ["pull" if function == IFN["pull"] else "push"]
                if field(25, 1):
                    parts.append("lsb")
                if field(24, 1):
                    parts.append("x")
                if field(23, 1):
                    parts.append(f"t{field(21, 2)}")
            elif function in (IFN["ld"], IFN["st"]):
                parts = ["ld" if function == IFN["ld"] else "st", name(REG, 23, 3),
                         "Y" if field(20, 1) else "X", str(field(0, 9))]
            elif function == IFN["irq"]:
                parts = ["irq", str(field(0, 2))]
        elif group == OP["CTL"]:
            parts = [next(key for key, code in CFN.items() if code == function)]
        if parts and _encode(parts, address, {}, lambda *_: None) == word:
            return " ".join(parts)
    except (AsmError, KeyError, StopIteration):
        pass
    return f".word 0x{word:08x}"


def disassemble_image(words):
    """Render sparse address-to-word mappings with .org directives as needed."""
    lines = []
    next_address = 0
    for address, word in sorted(words.items()):
        if address != next_address:
            lines.append(f".org {address}")
        lines.append(disassemble(word, address))
        next_address = address + 1
    return "\n".join(lines) + ("\n" if lines else "")

