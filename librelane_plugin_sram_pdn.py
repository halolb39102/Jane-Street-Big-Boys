"""
LibreLane plugin: extend the tile's Metal4 power stripes over the IHP SRAM
macro (see odb_stripes.py for what the step does and why).

Based on Ken Pettit's librelane_plugin_prism_pdn.py from
https://github.com/kdp1965/ihp-um-janestreet-prism.

LibreLane loads this file automatically, as it imports any librelane_plugin_*
module from the directory it runs in (the repository root). The "meta" block
in src/config.json runs the step right after OpenROAD.GeneratePDN.

Added for Hindsight: Project.SramIRDropReport, which replaces OpenROAD.IRDropReport.
See the comment above that class.
"""
import os
import re
import struct
from decimal import Decimal

from librelane.config import Variable
from librelane.state import DesignFormat
from librelane.steps import Step
from librelane.steps.odb import OdbpyStep
from librelane.steps.openroad import IRDropReport
from librelane.steps.step import StepException

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class ExtendPowerStripes(OdbpyStep):
    id = "Project.ExtendPowerStripes"
    name = "Extend Power Stripes Over the IHP SRAM"

    config_vars = [
        Variable("EXTEND_STRIPES_LAYER", str, "The tile's vertical single-layer PDN layer, which is also the layer of the IHP SRAM's power columns.", default="Metal4"),
        Variable("EXTEND_STRIPES_CLEARANCE", Decimal, "Spacing kept between a drawn stripe and the tile's signal pins on the stripe layer.", units="µm", default=Decimal("0.24")),
        Variable("EXTEND_STRIPES_PIN_FACE_MARGIN", Decimal, "No rail via stack within this distance of a macro edge that carries pins (the stack would block the pins' escape); 0 leaves pdngen's stacks alone.", units="µm", default=Decimal("3")),
        Variable("EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER", bool, "In each bit-cell array of an IHP SRAM, add a VPWR/VGND stripe pair on every other available pair position (the grid's pairs stay; the macro's standard-cell band is left as the grid gives it).", default=False),
    ]

    def get_script_path(self):
        return os.path.join(HERE, "odb_stripes.py")

    def get_command(self):
        cmd = super().get_command() + [
            "--layer", self.config["EXTEND_STRIPES_LAYER"],
            "--clearance", str(self.config["EXTEND_STRIPES_CLEARANCE"]),
            "--pin-face-margin", str(self.config["EXTEND_STRIPES_PIN_FACE_MARGIN"]),
        ]
        if self.config["EXTEND_STRIPES_SRAM_ARRAY_EVERY_OTHER"]:
            cmd += ["--sram-array-every-other"]
        return cmd


# ---------------------------------------------------------------------------
# IR drop report with the memories' Metal4 as it really is.
#
# In each power column of an IHP memory, VDD! ends and VDDARRAY! starts 6.64 um
# further up. The LEF marks the gap as blocked Metal4. The GDS has no metal
# there. Our VPWR stripes feed both pins, so they cross the gap, and OpenROAD
# 26.4 calls every crossing a short (PSM-0043) and stops (PSM-0069).
# https://github.com/TinyTapeout/ttihp-cmos5l-sram-example/issues/1
#
# This step runs the stock analysis on a private copy of the layout, loaded with
# LEFs that have those gaps opened. It first reads the memory's GDS, and fails if
# there is any metal in a gap. The copies stay in the step's own directory and
# the step has no outputs, so routing, DRC, LVS and the final files use the PDK's
# own LEF and GDS. Any other short or open still fails the step.
# ---------------------------------------------------------------------------
LOWER_PIN, UPPER_PIN = "VDD!", "VDDARRAY!"
POWER_LAYER = "Metal4"
POWER_LAYER_GDS = 50  # drawing and pin are both on this layer number
EPS = 1e-6


def overlaps(a, b):
    return a[0] < b[2] - EPS and b[0] < a[2] - EPS and a[1] < b[3] - EPS and b[1] < a[3] - EPS


def lef_rects(text, layer=POWER_LAYER):
    """[(line number, pin name or "OBS", (x0, y0, x1, y1))] on one layer of a one-macro LEF."""
    rects, owner, current = [], None, None
    for number, line in enumerate(text.splitlines()):
        t = line.split()
        if not t:
            continue
        if t[0] == "PIN":
            owner, current = t[1], None
        elif t[0] == "OBS":
            owner, current = "OBS", None
        elif t[0] == "END":
            if len(t) == 1 or t[1] == owner:
                owner = owner if len(t) == 1 and owner != "OBS" else None
        elif t[0] == "LAYER":
            current = t[1]
        elif owner and current == layer and t[0] in ("RECT", "POLYGON"):
            if t[0] == "POLYGON" or len(t) != 6:
                raise StepException(f"LEF line {number + 1}: only plain RECTs are supported: {line.strip()}")
            rects.append((number, owner, tuple(float(v) for v in t[1:5])))
    return rects


def power_gaps(rects):
    """[(lower pin rect, gap)] for every column where VDD! ends below the start of VDDARRAY!."""
    lower = [r for _, owner, r in rects if owner == LOWER_PIN]
    upper = [r for _, owner, r in rects if owner == UPPER_PIN]
    gaps = []
    for u in upper:
        below = [r for r in lower if r[0] == u[0] and r[2] == u[2] and r[3] < u[1]]
        if len(below) != 1:
            raise StepException(f"{UPPER_PIN} column at x = {u[0]} has {len(below)} {LOWER_PIN} pins below it, expected 1")
        gaps.append((below[0], (u[0], below[0][3], u[2], u[1])))
    if not gaps:
        raise StepException(f"no {LOWER_PIN} / {UPPER_PIN} columns found in the LEF")
    return gaps


def cut(rect, hole):
    """What is left of rect without hole, as rects."""
    if not overlaps(rect, hole):
        return [rect]
    x0, y0, x1, y1 = rect
    hx0, hy0, hx1, hy1 = max(x0, hole[0]), max(y0, hole[1]), min(x1, hole[2]), min(y1, hole[3])
    parts = [(x0, y0, x1, hy0), (x0, hy1, x1, y1), (x0, hy0, hx0, hy1), (hx1, hy0, x1, hy1)]
    return [p for p in parts if p[2] - p[0] > EPS and p[3] - p[1] > EPS]


def open_gaps(text, gaps):
    """(LEF text with the gaps cut out of the Metal4 OBS, number of OBS rects cut)."""
    lines, count = text.splitlines(), 0
    for number, owner, rect in lef_rects(text):
        if owner != "OBS":
            continue
        parts = [rect]
        for _, gap in gaps:
            parts = [q for p in parts for q in cut(p, gap)]
        if parts != [rect]:
            indent = lines[number][: len(lines[number]) - len(lines[number].lstrip())]
            lines[number] = "\n".join(indent + "RECT " + " ".join(f"{round(v, 4):g}" for v in p) + " ;" for p in parts)
            count += 1
    return "\n".join(lines) + "\n", count


def gds_boxes(data, layer=POWER_LAYER_GDS):
    """Bounding boxes in um of every shape on one GDS layer, with the hierarchy flattened."""

    def real(b):
        value = int.from_bytes(b[1:8], "big") / 2**56 * 16.0 ** ((b[0] & 127) - 64)
        return -value if b[0] & 128 else value

    cells, cell, element, unit, at = {}, None, None, None, 0
    while at + 4 <= len(data):
        size, kind = struct.unpack(">HB", data[at : at + 3])
        if size < 4:
            break  # padding after ENDLIB
        body = data[at + 4 : at + size]
        at += size
        if kind == 0x03:  # UNITS
            unit = real(body[:8])
        elif kind == 0x06:  # STRNAME
            cell = cells.setdefault(body.rstrip(b"\0").decode(), [])
        elif kind in (0x08, 0x09, 0x0A, 0x0B, 0x2D):  # BOUNDARY PATH SREF AREF BOX
            element = {"rot": 0.0, "mag": 1.0, "mirror": False, "width": 0}
        elif element is None:
            continue
        elif kind == 0x0D:  # LAYER
            element["layer"] = struct.unpack(">h", body)[0]
        elif kind == 0x0F:  # WIDTH
            element["width"] = abs(struct.unpack(">i", body)[0])
        elif kind == 0x10:  # XY
            v = struct.unpack(f">{len(body) // 4}i", body)
            element["xy"] = list(zip(v[::2], v[1::2]))
        elif kind == 0x12:  # SNAME
            element["ref"] = body.rstrip(b"\0").decode()
        elif kind == 0x13:  # COLROW
            element["array"] = struct.unpack(">hh", body)
        elif kind == 0x1A:  # STRANS
            element["mirror"] = bool(body[0] & 0x80)
        elif kind == 0x1B:
            element["mag"] = real(body)
        elif kind == 0x1C:
            element["rot"] = real(body)
        elif kind == 0x11:  # ENDEL
            cell.append(element)
            element = None

    quarter = {0: (1, 0), 1: (0, 1), 2: (-1, 0), 3: (0, -1)}
    boxes = {}

    def cell_boxes(name):
        if name in boxes:
            return boxes[name]
        if name not in cells:
            raise StepException(f"GDS cell {name} is used but not defined")
        found = []
        for e in cells[name]:
            if "ref" not in e:
                if e.get("layer") == layer:
                    xs, ys = zip(*e["xy"])
                    h = e["width"] / 2  # a path end can reach half a width further, never more
                    found.append((min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h))
                continue
            inner = cell_boxes(e["ref"])
            if not inner:
                continue
            if e["rot"] % 90:
                raise StepException(f"GDS cell {e['ref']} is rotated by {e['rot']} degrees")
            c, s = quarter[int(e["rot"] // 90) % 4]
            origins = [e["xy"][0]]
            if "array" in e:
                (ox, oy), (cx, cy), (rx, ry) = e["xy"]
                cols, rows = e["array"]
                origins = [
                    (ox + (cx - ox) * i / cols + (rx - ox) * j / rows, oy + (cy - oy) * i / cols + (ry - oy) * j / rows)
                    for i in range(cols)
                    for j in range(rows)
                ]
            for x0, y0, x1, y1 in inner:
                m, f = e["mag"], -1 if e["mirror"] else 1
                xs = [m * (c * x - s * f * y) for x in (x0, x1) for y in (y0, y1)]
                ys = [m * (s * x + c * f * y) for x in (x0, x1) for y in (y0, y1)]
                found += [(min(xs) + ox, min(ys) + oy, max(xs) + ox, max(ys) + oy) for ox, oy in origins]
        boxes[name] = found
        return found

    used = {e["ref"] for shapes in cells.values() for e in shapes if "ref" in e}
    tops = [name for name in cells if name not in used]
    if len(tops) != 1:
        raise StepException(f"expected one top cell in the GDS, found {tops}")
    return [tuple(v * unit for v in box) for box in cell_boxes(tops[0])]


def corrected_lef(lef_text, gds_data):
    """(corrected LEF text, columns, OBS rects cut). Fails if a gap holds metal in the GDS."""
    gaps = power_gaps(lef_rects(lef_text))
    metal = gds_boxes(gds_data)
    for pin, gap in gaps:
        # The pin's own metal must be where the LEF says. If not, this is the
        # wrong layer or origin, and an empty gap would mean nothing.
        if not any(m[0] < pin[0] + 1e-3 and m[1] < pin[1] + 1e-3 and m[2] > pin[2] - 1e-3 and m[3] > pin[3] - 1e-3 for m in metal):
            raise StepException(f"the GDS has no {POWER_LAYER} over the {LOWER_PIN} pin at {pin}")
        inside = (gap[0] + 1e-3, gap[1] + 1e-3, gap[2] - 1e-3, gap[3] - 1e-3)
        hits = [m for m in metal if overlaps(m, inside)]
        if hits:
            raise StepException(f"real {POWER_LAYER} in the {LOWER_PIN} / {UPPER_PIN} gap {gap}: {hits[0]}. A stripe may short here")
    text, count = open_gaps(lef_text, gaps)
    return text, len(gaps), count


@Step.factory.register()
class SramIRDropReport(IRDropReport):
    id = "Project.SramIRDropReport"
    name = "IR Drop Report With the Memories' Real Metal4"

    inputs = [DesignFormat.ODB, DesignFormat.DEF, DesignFormat.SPEF]
    outputs = []

    LOAD = """# The final layout, with the corrected memory LEFs in this directory.
read_pnr_libs
set ::env(MACRO_LEFS) $::env(SRAM_IR_LEFS)
read_lefs
log_cmd read_def $::env(SRAM_IR_DEF)
set_global_vars
log_cmd read_current_sdc
set_dont_use_cells"""

    def get_script_path(self):
        return os.path.join(self.step_dir, "irdrop_sram.tcl")

    def check_same_supply(self):
        """Opening the gap is only right if both pins are on the same net."""
        nets = {}
        for entry in self.config["PDN_MACRO_CONNECTIONS"] or []:
            instance, power, _, pin, _ = str(entry).split()
            nets.setdefault(instance, {})[pin] = power
        for macro in self.config["MACROS"].values():
            for instance in macro.instances:
                found = nets.get(instance, {})
                if not found.get(LOWER_PIN) or found.get(LOWER_PIN) != found.get(UPPER_PIN):
                    raise StepException(f"{instance}: {LOWER_PIN} and {UPPER_PIN} are not on the same net: {found}")

    def run(self, state_in, **kwargs):
        kwargs, env = self.extract_env(kwargs)
        self.check_same_supply()

        lefs = []
        for name, macro in self.config["MACROS"].items():
            if len(macro.lef) != 1 or len(macro.gds) != 1:
                raise StepException(f"{name}: expected one LEF and one GDS")
            with open(str(macro.lef[0])) as f:
                lef = f.read()
            with open(str(macro.gds[0]), "rb") as f:
                gds = f.read()
            text, columns, count = corrected_lef(lef, gds)
            path = os.path.join(self.step_dir, f"{name}.ir_only.lef")
            with open(path, "w") as f:
                f.write(text)
            lefs.append(path)
            print(f"{name}: no {POWER_LAYER} in the GDS in any of {columns} gaps, {count} OBS rects opened for IR drop only")

        with open(super().get_script_path()) as f:
            stock = f.read()
        script, count = re.subn(r"(?m)^read_current_odb$", lambda _: self.LOAD, stock)
        if count != 1:
            raise StepException("LibreLane's irdrop.tcl has changed: read_current_odb not found exactly once")
        with open(self.get_script_path(), "w") as f:
            f.write(script)

        env["SRAM_IR_LEFS"] = " ".join(lefs)
        env["SRAM_IR_DEF"] = str(state_in[DesignFormat.DEF])
        return super().run(state_in, env=env, **kwargs)
