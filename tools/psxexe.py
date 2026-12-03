#!/usr/bin/env python3
"""Print and sanity-check PS-X EXE headers.

Usage: psxexe.py FILE [FILE...]
"""
import struct
import sys

FIELDS = ("pc0", "gp0", "t_addr", "t_size", "d_addr", "d_size",
          "b_addr", "b_size", "s_addr", "s_size")


def parse(data):
    if data[:8] != b"PS-X EXE":
        raise ValueError("not a PS-X EXE")
    h = dict(zip(FIELDS, struct.unpack_from("<10I", data, 0x10)))
    h["marker"] = data[0x4C:0x800].split(b"\0")[0].decode("ascii", "replace")
    return h


def check(h, filesize):
    problems = []
    if not 0x80010000 <= h["t_addr"] < 0x80200000:
        problems.append("load address outside user RAM")
    if not h["t_addr"] <= h["pc0"] < h["t_addr"] + h["t_size"]:
        problems.append("entry point outside text")
    if h["t_size"] % 0x800:
        problems.append("text size not a multiple of 2048")
    if filesize < 0x800 + h["t_size"]:
        problems.append("file shorter than header claims")
    if h["t_addr"] + h["t_size"] > 0x80200000:
        problems.append("image runs past end of 2MB RAM")
    return problems


def main():
    for p in sys.argv[1:]:
        data = open(p, "rb").read()
        h = parse(data)
        end = h["t_addr"] + h["t_size"]
        print(f"{p}: {len(data)} bytes")
        print(f"  load   {h['t_addr']:#010x} .. {end:#010x}  (text {h['t_size']:#x})")
        print(f"  entry  {h['pc0']:#010x}   gp {h['gp0']:#010x}")
        print(f"  bss    {h['b_addr']:#010x} +{h['b_size']:#x}   stack {h['s_addr']:#010x} +{h['s_size']:#x}")
        print(f"  marker {h['marker']!r}")
        probs = check(h, len(data))
        print("  OK" if not probs else "  PROBLEMS: " + "; ".join(probs))


if __name__ == "__main__":
    main()
