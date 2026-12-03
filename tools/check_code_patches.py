#!/usr/bin/env python3
"""Check that game.toml's [[code_patch]] entries and their AOT twins agree.

The 30 fps match lock (and any later code patch) is declared twice: in game.toml
([[code_patch]], applied by the runtime when GAME.EXE's entry is dispatched) and
in aot/overlays.json (a `guarded_words` prepared file, so the static build also
compiles the patched variant). If the two word lists drift apart, the runtime
patches bytes no static variant was built for and those functions silently run
on the interpreter. This tool fails when:
  - a code patch has no prepared file whose `words` are identical, or vice versa;
  - with --exe (the unpacked GAME.EXE, e.g. disc/files/GAME.EXE): an expected
    word does not match the original image.

Usage (from the repo root; -I because --exe reads disc-derived data):
  python3 -I tools/check_code_patches.py [--exe disc/files/GAME.EXE]
Map: game.toml patch id -> prepared file name, in PAIRS below.
"""
import argparse
import json
import struct
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAIRS = {"match_30fps_lock": "PREPARED/GAME_LOCK30.IMG"}


def norm(words):
    return [(int(w["address"], 16), int(w["expected"], 16), int(w["replace"], 16)) for w in words]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", type=Path, help="original unpacked GAME.EXE (PS-X EXE) to check expected words")
    a = ap.parse_args()
    with open(ROOT / "game.toml", "rb") as f:
        toml_patches = {p["id"]: p for p in tomllib.load(f).get("code_patch", [])}
    profile = json.loads((ROOT / "aot" / "overlays.json").read_text(encoding="utf-8"))
    prepared = {p["name"]: p for p in profile.get("prepared_files", []) if p.get("method") == "guarded_words"}
    errors = []
    for pid, name in PAIRS.items():
        if pid not in toml_patches:
            errors.append(f"game.toml has no [[code_patch]] {pid}")
            continue
        if name not in prepared:
            errors.append(f"aot/overlays.json has no guarded_words prepared file {name}")
            continue
        if norm(toml_patches[pid]["words"]) != norm(prepared[name]["words"]):
            errors.append(f"{pid} (game.toml) and {name} (aot/overlays.json) list different words")
    for pid in toml_patches:
        if pid not in PAIRS:
            errors.append(f"[[code_patch]] {pid} has no AOT twin listed in PAIRS")
    for name in prepared:
        if name not in PAIRS.values():
            errors.append(f"guarded_words prepared file {name} has no game.toml twin listed in PAIRS")
    if a.exe:
        data = a.exe.read_bytes()
        load = struct.unpack_from("<I", data, 0x18)[0]
        for pid in PAIRS:
            for addr, expected, _ in norm(toml_patches.get(pid, {}).get("words", [])):
                off = 0x800 + addr - load
                live = struct.unpack_from("<I", data, off)[0] if 0x800 <= off <= len(data) - 4 else None
                if live != expected:
                    errors.append(f"{pid}: {a.exe.name} word 0x{addr:08X} is "
                                  f"{'outside' if live is None else f'0x{live:08X}'}, expected 0x{expected:08X}")
    for e in errors:
        print("FAIL:", e)
    if errors:
        return 1
    print(f"OK: {len(PAIRS)} code patch(es) match their AOT twins"
          + (f" and the original bytes of {a.exe.name}" if a.exe else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
