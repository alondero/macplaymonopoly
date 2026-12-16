"""Extract Monopoly's color and black-and-white application resource forks.

Monopoly_2.1.sit contains three DiskCopy images.  The installer segments on
those disks each have a 100-byte Aladdin segment header; stripping those
headers and concatenating the segments in sequence yields a second StuffIt
archive.  That inner archive contains the two resource-only MONOPOLY
applications.
"""
import os
import struct
import subprocess
import sys
import tempfile

import machfs

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
from fetch_unar import ensure_unar  # noqa: E402


def apple_double_fork(data: bytes, entry_id: int = 2) -> bytes:
    """Extract a fork from an AppleDouble/AppleSingle wrapper if present."""
    if len(data) >= 26 and data[:4] == b"\x00\x05\x16\x07":
        count = struct.unpack(">H", data[24:26])[0]
        for i in range(count):
            o = 26 + i * 12
            eid, off, length = struct.unpack(">III", data[o:o + 12])
            if eid == entry_id:
                return data[off:off + length]
    return data


def diskcopy_payload(image: bytes) -> bytes:
    data_size = struct.unpack(">I", image[64:68])[0]
    if image[82:84] != b"\x01\x00":
        raise ValueError("not a DiskCopy 4.2 image")
    return image[84:84 + data_size]


def walk_hfs(folder):
    for node in folder.values():
        if isinstance(node, machfs.File):
            yield node
        else:
            yield from walk_hfs(node)


def read_volume(image_path):
    with open(image_path, "rb") as f:
        image = f.read()
    vol = machfs.Volume()
    vol.read(diskcopy_payload(image))
    return vol


def installer_segments(outer_dir):
    """Return the numbered Aladdin installer segments from DiskCopy images."""
    segments = {}
    for root, _, files in os.walk(outer_dir):
        for name in files:
            if not name.endswith(".image"):
                continue
            vol = read_volume(os.path.join(root, name))
            for node in walk_hfs(vol):
                data = bytes(node.data)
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


def inner_stuffit_archive(segments):
    return b"".join(segment[100:] for segment in segments)


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def extract_archive(sit_path: str):
    """Return (color_resource_fork, bw_resource_fork)."""
    unar = ensure_unar()
    with tempfile.TemporaryDirectory(prefix="monopoly-") as tmp:
        outer = os.path.join(tmp, "outer")
        os.makedirs(outer)
        subprocess.run([unar, "-q", "-k", "visible", "-o", outer, sit_path],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        inner = inner_stuffit_archive(installer_segments(outer))
        inner_path = os.path.join(tmp, "inner.sit")
        with open(inner_path, "wb") as f:
            f.write(inner)

        inner_out = os.path.join(tmp, "inner-out")
        os.makedirs(inner_out)
        subprocess.run([unar, "-q", "-k", "visible", "-o", inner_out, inner_path],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        candidates = []
        for root, _, files in os.walk(inner_out):
            for name in files:
                if not name.endswith(".rsrc"):
                    continue
                path = os.path.join(root, name)
                fork = apple_double_fork(_read(path), 2)
                if len(fork) > 16:
                    candidates.append((name, path, fork))
        color = None
        bw = None
        for name, _, fork in candidates:
            if "B&W" in name:
                bw = fork
            elif name.startswith("MONOPOLY"):
                color = fork
        if color is None and candidates:
            # The color build is the larger of the two applications in this release.
            color = max((c for c in candidates if "B&W" not in c[0]), key=lambda c: len(c[2]), default=None)[2] \
                if any("B&W" not in c[0] for c in candidates) else None
        if color is None or bw is None:
            raise ValueError("color or black-and-white Monopoly resource fork not found")
        for label, fork in (("color", color), ("black-and-white", bw)):
            if struct.unpack(">II", fork[:8])[0] < 16:
                raise ValueError(f"invalid {label} Monopoly resource fork")
        return color, bw


if __name__ == "__main__":
    color, bw = extract_archive(sys.argv[1])
    with open(sys.argv[2], "wb") as f:
        f.write(color)
    if len(sys.argv) > 3:
        with open(sys.argv[3], "wb") as f:
            f.write(bw)
    print(f"wrote color {len(color)} bytes" + (f", bw {len(bw)} bytes" if len(sys.argv) > 3 else ""))
