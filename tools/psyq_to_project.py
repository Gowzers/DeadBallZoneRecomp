#!/usr/bin/env python3
"""Merge PsyQ library functions (and hand-identified routines) into the
PSXRecomp project's seeds file and symbols.toml. Idempotent.

Only `strong` matches from tools/psyq_scan.py are used (weak = <64-byte
objects, which can be coincidental), and only addresses inside the boot EXE's
analysis bound [load_address, load_address + text_size) from game.toml.

Usage: python3 tools/psyq_to_project.py [--dry-run]
"""
import argparse
import re

FUNCS_TSV = "docs/psyq/SLUS_006.58.funcs.tsv"
SEEDS = "seeds/ghidra_funcs.txt"
SYMBOLS = "symbols.toml"
GAME_TOML = "game.toml"

# Boot-loader routines identified by disassembly (docs/how-it-works.md).
MANUAL = [
    (0x80010BAC, "ExecLoadedProgram", "guessed",
     "stops RCnts/callbacks, Exec(exec struct), then CdInit; returns to loader loop"),
    (0x80010C50, "ReadProgramFile", "guessed",
     "reads FEND.EXE to 0x80020000 or GAME.PAK to 0x80129800 (VSync retry loop)"),
    (0x80010D58, "UnpackOrMoveProgram", "guessed",
     "GAME: RNC-unpack 0x80129800->0x80020000; copies EXE header to exec struct; moves text to t_addr"),
    (0x80011250, "RncUnpack", "guessed",
     "RNC method 2 unpack(src, dst); used for the loading TIM and GAME.PAK"),
]


def game_bound():
    t = open(GAME_TOML).read()
    load = int(re.search(r'^load_address\s*=\s*"(0x[0-9A-Fa-f]+)"', t, re.M).group(1), 16)
    size = int(re.search(r'^text_size\s*=\s*"(0x[0-9A-Fa-f]+)"', t, re.M).group(1), 16)
    return load, load + size


def psyq_funcs(lo, hi):
    out = []
    for line in open(FUNCS_TSV):
        if line.startswith("addr"):
            continue
        addr, name, lib, obj, conf = line.rstrip("\n").split("\t")
        a = int(addr, 16)
        if conf == "strong" and lo <= a < hi:
            out.append((a, name, "confirmed", f"PsyQ {lib}:{obj} (signature match)"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    lo, hi = game_bound()
    entries = psyq_funcs(lo, hi) + [m for m in MANUAL if lo <= m[0] < hi]

    # Seeds: one 0xXXXXXXXX per line; keep existing lines and comments.
    seed_text = open(SEEDS).read()
    have = {int(m, 16) for m in re.findall(r"^(0x[0-9A-Fa-f]{8})\s*$", seed_text, re.M)}
    new_seeds = sorted({e[0] for e in entries} - have)

    # symbols.toml: append [[func]] blocks for PCs not already named.
    sym_text = open(SYMBOLS).read()
    named = {int(m, 16) for m in re.findall(r"^pc\s*=\s*(0x[0-9A-Fa-f]+)", sym_text, re.M)}
    taken = set(re.findall(r'^name\s*=\s*"([^"]+)"', sym_text, re.M))
    blocks = []
    for addr, name, status, note in sorted(entries):
        if addr in named:
            continue
        if name in taken:  # PSX_FN_* macro names must be unique
            name = f"{name}_{addr:08X}"
        taken.add(name)
        named.add(addr)
        blocks.append(f'\n[[func]]\npc = 0x{addr:08X}\nname = "{name}"\nemit = false\n'
                      f'status = "{status}"\nnote = "{note}"\n')

    print(f"bound {lo:#010x}-{hi:#010x}: {len(entries)} candidate entries; "
          f"{len(new_seeds)} new seeds, {len(blocks)} new symbols")
    if a.dry_run:
        return
    if new_seeds:
        with open(SEEDS, "a") as f:
            if not seed_text.endswith("\n"):
                f.write("\n")
            f.write("# PsyQ library functions (tools/psyq_to_project.py, strong matches)\n")
            f.write("".join(f"0x{s:08X}\n" for s in new_seeds))
    if blocks:
        with open(SYMBOLS, "a") as f:
            f.write("\n# --- PsyQ library + identified loader routines (tools/psyq_to_project.py) ---\n")
            f.write("".join(blocks))


if __name__ == "__main__":
    main()
