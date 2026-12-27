# SPDX-License-Identifier: Apache-2.0
"""Records wires, writes them as VCD and as a sigrok session, and asks sigrok for a second opinion."""
import os
import re
import shutil
import subprocess
import zipfile

from .wires import now


class SigrokMissing(AssertionError):
    pass


class Recorder:
    def __init__(self, wires):
        """wires: Wire objects. They keep their names."""
        self.names = [w.name for w in wires]
        self.start = now()
        self.initial = [w.level for w in wires]
        self.changes = []  # (time, index, level)
        for i, w in enumerate(wires):
            w.on_level(lambda level, t, i=i: self.changes.append((t, i, level)))

    def write_vcd(self, path):
        with open(path, "w") as f:
            f.write("$timescale 1 ps $end\n$scope module pads $end\n")
            for i, name in enumerate(self.names):
                f.write(f"$var wire 1 {chr(33 + i)} {name} $end\n")
            f.write("$upscope $end\n$enddefinitions $end\n")
            f.write(f"#{round(self.start * 1000)}\n$dumpvars\n")
            f.writelines(f"{level}{chr(33 + i)}\n" for i, level in enumerate(self.initial))
            f.write("$end\n")
            last = None
            for t, i, level in self.changes:
                ps = round(t * 1000)
                if ps != last:
                    f.write(f"#{ps}\n")
                    last = ps
                f.write(f"{level}{chr(33 + i)}\n")
            f.write(f"#{round(now() * 1000)}\n")
        return path

    def write_sigrok(self, path, rate_hz):
        """A sigrok session file, sampled at rate_hz."""
        size = (len(self.names) + 7) // 8
        state = sum(level << i for i, level in enumerate(self.initial))
        data, done = bytearray(), 0
        for t, i, level in self.changes:
            sample = int((t - self.start) * rate_hz / 1e9) + 1
            data += state.to_bytes(size, "little") * (sample - done)
            done = sample
            state = state & ~(1 << i) | level << i
        end = int((now() - self.start) * rate_hz / 1e9) + 1
        data += state.to_bytes(size, "little") * max(end - done, 1)
        assert len(data) < 200_000_000, "recording too long for this sample rate"
        meta = f"[global]\nsigrok version=0.5.2\n\n[device 1]\ncapturefile=logic-1\ntotal probes={len(self.names)}\n"
        meta += f"samplerate={rate_hz} Hz\ntotal analog=0\n"
        meta += "".join(f"probe{i + 1}={name}\n" for i, name in enumerate(self.names)) + f"unitsize={size}\n"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("version", "2")
            z.writestr("metadata", meta)
            z.writestr("logic-1-1", bytes(data))
        return path


def sigrok(path, decoder, options, classes):
    """The annotations of a sigrok decoder, as text lines. Missing sigrok is a failure, never a silent pass."""
    tool = shutil.which("sigrok-cli")
    if tool is None:
        raise SigrokMissing("sigrok-cli is not installed, so nobody gave a second opinion. "
                            "Mac: brew install sigrok-cli. Ubuntu: sudo apt-get install sigrok-cli")
    spec = ":".join([decoder] + [f"{k}={v}" for k, v in options.items()])
    # sigrok brings its own Python, which must not see the settings of ours.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
    run = subprocess.run([tool, "-i", str(path), "-P", spec, "-A", f"{decoder}={':'.join(classes)}"],
                         capture_output=True, text=True, timeout=60, env=env)
    assert run.returncode == 0, f"sigrok-cli failed: {run.stderr}"
    return [re.sub(r"^[\w-]+: ", "", line) for line in run.stdout.splitlines()]
