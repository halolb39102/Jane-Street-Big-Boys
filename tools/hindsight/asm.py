"""Command-line assembler and disassembler for Hindsight."""
import argparse
from pathlib import Path
import struct
import sys

from .checker import check
from .isa import AsmError, Assembly, assemble_source, disassemble_image


def _image(paths, origin, defines):
    image = Assembly({}, {}, {}, [])
    for path in paths:
        part = assemble_source(path.read_text(encoding="utf-8"), origin, defines, filename=path)
        for address in sorted(part.words.keys() & image.words.keys()):
            first = image.entries[address].diagnostic
            overlap = part.entries[address].diagnostic
            raise AsmError(f"{overlap.filename}:{overlap.line}:{overlap.column}: error: "
                           f"address {address} overlaps {first.filename}:{first.line}; choose different .org addresses")
        image.words.update(part.words)
        image.entries.update(part.entries)
        image.warnings.extend(part.warnings)
    return image


def _listing(image):
    lines = ["Addr Word     Turns Source"]
    for turns, (address, word) in enumerate(sorted(image.words.items()), 1):
        lines.append(f"{address:03x}  {word:08x} {turns:5} {image.entries[address].source}")
    return "\n".join(lines) + "\n"


def _number(value):
    try:
        return int(value, 0)
    except ValueError:
        raise argparse.ArgumentTypeError("expected an integer, e.g. 32 or 0x20") from None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Assemble Hindsight source or disassemble a 32-bit word image.",
        epilog=("--check reports static paths to the next drive before a fresh WAIT. Data-dependent loops, "
                "register advances, synchronization, stalls, and ownership of indexed memory may require manual review. "
                "Listing turns count words in address order; branches and stalls can change elapsed turns."))
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--org", type=_number, default=0, help="starting word address for each source")
    parser.add_argument("-D", "--define", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--hex", type=Path, metavar="PATH", help="write one hexadecimal word per line")
    parser.add_argument("--bin", type=Path, metavar="PATH", help="write big-endian 32-bit words")
    parser.add_argument("--list", type=Path, metavar="PATH", help="write the source listing")
    parser.add_argument("--check", action="store_true", help="print static promise and timing findings")
    parser.add_argument("--disassemble", action="store_true", help="decode one input image to assembly on stdout")
    parser.add_argument("--format", choices=["hex", "bin"], default="hex", help="input format for --disassemble")
    args = parser.parse_args(argv)
    try:
        defines = {}
        for setting in args.define:
            name, separator, value = setting.partition("=")
            if not separator or not name.isidentifier() or not value:
                parser.error(f"invalid definition '{setting}'; use -D NAME=VALUE")
            defines[name] = value
        if args.disassemble:
            if len(args.inputs) != 1:
                parser.error("--disassemble takes exactly one word image")
            path = args.inputs[0]
            if args.format == "bin":
                data = path.read_bytes()
                if len(data) % 4:
                    raise AsmError(f"{path}:1:1: error: binary size must be divisible by 4 bytes")
                values = [word for (word,) in struct.iter_unpack(">I", data)]
            else:
                values = []
                for line, source in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if not source.strip():
                        continue
                    try:
                        value = int(source, 16)
                        if not 0 <= value <= 0xffffffff:
                            raise ValueError
                    except ValueError:
                        raise AsmError(f"{path}:{line}:1: error: expected one 32-bit hexadecimal word") from None
                    values.append(value)
            if not 0 <= args.org < 512 or len(values) + args.org > 512:
                raise AsmError(f"{path}:1:1: error: word image must fit in addresses 0 through 511")
            sys.stdout.write(disassemble_image(dict(enumerate(values, args.org))))
            return 0

        image = _image(args.inputs, args.org, defines)
        values = [image.words.get(address, 0) for address in range(max(image.words, default=-1) + 1)]
        hex_image = "".join(f"{word:08x}\n" for word in values)
        if args.hex:
            args.hex.write_text(hex_image, encoding="utf-8")
        if args.bin:
            args.bin.write_bytes(b"".join(struct.pack(">I", word) for word in values))
        if args.list:
            args.list.write_text(_listing(image), encoding="utf-8")
        for note in image.warnings:
            print(note, file=sys.stderr)
        if args.check:
            for note in check(image):
                print(note, file=sys.stderr)
        if not (args.hex or args.bin or args.list or args.check):
            sys.stdout.write(hex_image)
        return 0
    except (AsmError, OSError, UnicodeError) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
