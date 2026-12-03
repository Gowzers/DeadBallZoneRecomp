#!/usr/bin/env python3
"""Find PsyQ SDK library objects inside PS-X EXEs.

Uses the per-version JSON signatures from
https://github.com/lab313ru/psx_psyq_signatures (clone it anywhere; pass the
path with --sigs). Each signature is a whole .OBJ's text section with
relocated bytes masked as "??", plus function labels at offsets.

For every EXE it reports, per library object found:
  address, LIB/OBJ, the set of SDK versions whose bytes match exactly,
and the public functions inside (labels not starting with loc_/text_).

Usage:
  psyq_scan.py --sigs DIR --out-dir docs/psyq EXE [EXE...]
Writes <out-dir>/<exe>.objs.tsv, <out-dir>/<exe>.funcs.tsv and prints a
per-library version summary.
"""
import argparse
import collections
import json
import os
import re
import struct
import sys

MIN_FIXED_BYTES = 24   # ignore objects with fewer non-wildcard bytes
MIN_FIXED_RATIO = 0.5  # ...or that are mostly wildcards
WEAK_SIZE = 64         # hits smaller than this are reported but don't vote


def version_key(v):
    return float(v[0] + "." + v[1:])


def pretty_version(v):
    return ".".join(v)  # "440" -> "4.4.0", "3610" -> "3.6.1.0"


def load_signatures(sigdir):
    """Return {(lib, obj, sig): {"versions": set, "labels": [...]}}"""
    table = {}
    for ver in sorted(os.listdir(sigdir)):
        vdir = os.path.join(sigdir, ver)
        if not (os.path.isdir(vdir) and ver.isdigit()):
            continue
        for fn in sorted(os.listdir(vdir)):
            if not fn.endswith(".json"):
                continue
            lib = fn[:-5]
            with open(os.path.join(vdir, fn)) as f:
                objs = json.load(f)
            if isinstance(objs, dict):
                objs = [objs]
            for o in objs:
                sig = o.get("sig", "").strip()
                if not sig:
                    continue
                key = (lib, o["name"], sig)
                ent = table.setdefault(key, {"versions": set(), "labels": o.get("labels", [])})
                ent["versions"].add(ver)
    return table


def compile_sig(sig):
    toks = sig.split()
    fixed = sum(t != "??" for t in toks)
    if fixed < MIN_FIXED_BYTES or fixed < MIN_FIXED_RATIO * len(toks):
        return None, len(toks)
    pat = b"".join(b"." if t == "??" else re.escape(bytes([int(t, 16)])) for t in toks)
    return re.compile(pat, re.DOTALL), len(toks)


def load_exe(path):
    data = open(path, "rb").read()
    if data[:8] != b"PS-X EXE":
        sys.exit(f"{path}: not a PS-X EXE")
    t_addr, t_size = struct.unpack_from("<II", data, 0x18)
    return data[0x800:0x800 + t_size], t_addr


def scan(text, base, table, compiled):
    hits = []  # (addr, size, lib, obj, versions, labels)
    rejected = set()
    for key, (rx, size) in compiled.items():
        if rx is None:
            continue
        lib, obj, _ = key
        addrs = [m.start() for m in rx.finditer(text) if m.start() % 4 == 0]
        # A library object is linked at most once per executable: a signature
        # that occurs at several addresses is a coincidental (short) match.
        if len(addrs) > 1:
            rejected.add((lib, obj))
            continue
        for a in addrs:
            ent = table[key]
            hits.append((base + a, size, lib, obj, ent["versions"], ent["labels"]))
    # Several signature variants (different SDK versions) of one object can
    # match at the same address; only the longest exact match counts, and the
    # versions of equally long matches are combined.
    merged = {}
    for addr, size, lib, obj, vers, labels in hits:
        k = (addr, lib, obj)
        m = merged.get(k)
        if m is None or size > m[1]:
            merged[k] = [addr, size, lib, obj, set(vers), labels]
        elif size == m[1]:
            m[4] |= vers
    found = {(k[1], k[2]) for k in merged}
    rejected = sorted(rejected - found)
    # Drop hits fully contained in a larger hit at an overlapping address
    # (a tiny object pattern that also occurs inside a bigger object).
    out = sorted(merged.values(), key=lambda h: (h[0], -h[1]))
    kept = []
    for h in out:
        if any(k[0] <= h[0] and h[0] + h[1] <= k[0] + k[1] and k[1] > h[1] for k in kept[-8:]):
            continue
        kept.append(h)
    return kept, rejected


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sigs", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("exes", nargs="+")
    a = ap.parse_args()

    table = load_signatures(a.sigs)
    compiled = {k: compile_sig(k[2]) for k in table}
    usable = sum(1 for v in compiled.values() if v[0] is not None)
    print(f"{len(table)} distinct object signatures, {usable} usable", file=sys.stderr)
    os.makedirs(a.out_dir, exist_ok=True)

    for exe in a.exes:
        text, base = load_exe(exe)
        hits, rejected = scan(text, base, table, compiled)
        name = os.path.basename(exe)
        covered = sum(h[1] for h in hits)
        print(f"\n=== {name}: {len(hits)} library objects, {covered:#x} bytes "
              f"({100 * covered / len(text):.1f}% of text); rejected as multi-address: "
              + (", ".join(f"{l}:{o}" for l, o in rejected) or "none"))

        with open(os.path.join(a.out_dir, f"{name}.objs.tsv"), "w") as f:
            f.write("addr\tsize\tlib\tobj\tversions\tconfidence\n")
            for addr, size, lib, obj, vers, _ in hits:
                vs = ",".join(pretty_version(v) for v in sorted(vers, key=version_key))
                conf = "weak" if size < WEAK_SIZE else "strong"
                f.write(f"{addr:08X}\t{size:#x}\t{lib}\t{obj}\t{vs}\t{conf}\n")

        with open(os.path.join(a.out_dir, f"{name}.funcs.tsv"), "w") as f:
            f.write("addr\tname\tlib\tobj\tconfidence\n")
            for addr, size, lib, obj, vers, labels in hits:
                for lab in labels:
                    n = lab["name"]
                    if n.startswith(("loc_", "text_", "def_", "jpt_")):
                        continue
                    conf = "weak" if size < WEAK_SIZE else "strong"
                    f.write(f"{addr + lab['offset']:08X}\t{n}\t{lib}\t{obj}\t{conf}\n")

        # Per-library version consensus: versions consistent with the most objects.
        bylib = collections.defaultdict(list)
        for h in hits:
            if h[1] >= WEAK_SIZE:
                bylib[h[2]].append(h[4])
        for lib in sorted(bylib):
            sets = bylib[lib]
            counts = collections.Counter(v for s in sets for v in s)
            n = len(sets)
            best = max(counts.values())
            all_match = sorted((v for v, c in counts.items() if c == n), key=version_key)
            top = sorted((v for v, c in counts.items() if c == best), key=version_key)
            desc = ("consistent with " + ", ".join(map(pretty_version, all_match))) if all_match \
                else (f"no single version fits all; best {best}/{n}: " + ", ".join(map(pretty_version, top)))
            print(f"  {lib:16s} {n:3d} strong objs  {desc}")


if __name__ == "__main__":
    main()
