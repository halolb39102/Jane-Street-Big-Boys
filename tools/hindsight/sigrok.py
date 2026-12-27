"""Export samples (one integer bit mask per clock) as sigrok session v2."""
from zipfile import ZipFile, ZIP_DEFLATED


def export(path, samples, names, hz=60000000):
    if not 1 <= len(names) <= 10 or hz <= 0:
        raise ValueError("Expected 1..10 probes and a positive sample rate")
    width = (len(names)+7)//8
    header = ["[global]", "sigrok version=0.5.2", "[device 1]",
              "capturefile=logic-1", f"total probes={len(names)}",
              f"samplerate={hz} Hz", f"unitsize={width}"]
    header.extend(f"probe{i}={name}" for i,name in enumerate(names,1))
    with ZipFile(path,"w",ZIP_DEFLATED) as z:
        z.writestr("version","2")
        z.writestr("metadata","\n".join(header)+"\n")
        with z.open("logic-1-1","w") as out:
            for sample in samples:
                out.write((sample & ((1<<len(names))-1)).to_bytes(width,"little"))
