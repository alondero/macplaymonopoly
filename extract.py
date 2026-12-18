"""Custom extractor for Monopoly 2.1.

Monopoly_2.1.sit contains three DiskCopy images. The installer segments on those disks each
have a 100-byte Aladdin segment header; stripping the headers and concatenating the segments
in order yields a second StuffIt archive, which contains the colour and the black-and-white
application. This build uses the colour one.
"""
import os
import tempfile

from centris.formats import archive


def installer_segments(files):
    segments = {}
    for f in files:
        data = f.data
        if len(data) > 100 and data[:2] == b"\x41\xa7":
            number = data[3]
            if number in segments:
                raise ValueError(f"duplicate installer segment {number}")
            segments[number] = data
    if not segments:
        raise ValueError("no Aladdin installer segments found")
    if set(segments) != set(range(1, len(segments) + 1)):
        raise ValueError(f"non-contiguous installer segments: {sorted(segments)}")
    return [segments[i] for i in range(1, len(segments) + 1)]


def extract(source):
    outer = archive.unpack(source)
    inner = b"".join(segment[100:] for segment in installer_segments(outer))
    with tempfile.TemporaryDirectory(prefix="monopoly-") as tmp:
        inner_path = os.path.join(tmp, "inner.sit")
        with open(inner_path, "wb") as f:
            f.write(inner)
        apps = [f for f in archive.unpack(inner_path) if f.kind == "m68k"]
    colour = [f for f in apps if "B&W" not in f.name]
    if not colour:
        raise ValueError("colour Monopoly application not found in the installer")
    app = max(colour, key=lambda f: len(f.rsrc))
    return {"rsrc": app.rsrc}
