#!/usr/bin/env python3
"""Disassemble part of a PS-X EXE with rabbitizer, labelled with PsyQ names.

Needs the repo venv:  python3 -m venv .venv && .venv/bin/pip install rabbitizer

Usage:
  .venv/bin/python tools/disasm.py EXE START END [--syms docs/psyq/X.funcs.tsv]
  .venv/bin/python tools/disasm.py EXE --refs LO HI [--syms ...]
      list every instruction in the EXE whose jal/j target, branch target or
      lui/addiu|ori|load|store address pair lands in [LO, HI)
Addresses are hex.
"""
import argparse
import struct
import sys

import rabbitizer


def load_exe(path):
    d = open(path, "rb").read()
    if d[:8] != b"PS-X EXE":
        sys.exit(f"{path}: not a PS-X EXE")
    t_addr, t_size = struct.unpack_from("<II", d, 0x18)
    return d[0x800:0x800 + t_size], t_addr


def load_syms(path):
    syms = {}
    if path:
        for line in open(path):
            if line.startswith("addr"):
                continue
            f = line.rstrip("\n").split("\t")
            syms[int(f[0], 16)] = f[1]
    return syms


def instr_at(text, base, addr):
    word = struct.unpack_from("<I", text, addr - base)[0]
    return rabbitizer.Instruction(word, vram=addr), word


def disasm(text, base, start, end, syms):
    for addr in range(start, end, 4):
        if addr in syms:
            print(f"\n{syms[addr]}:")
        ins, word = instr_at(text, base, addr)
        note = ""
        if ins.isJumpWithAddress():
            t = ins.getInstrIndexAsVram()
            note = f"  -> {syms.get(t, hex(t))}"
        print(f"  {addr:08X}: {word:08X}  {ins.disassemble()}{note}")


BRANCH_LIKELY = {"beql", "bnel", "blezl", "bgtzl", "bltzl", "bgezl", "bltzall", "bgezall"}


def written_regs(ins, word):
    regs = set()
    try:
        if ins.modifiesRt():
            regs.add((word >> 16) & 31)
    except RuntimeError:
        pass
    try:
        if ins.modifiesRd():
            regs.add((word >> 11) & 31)
    except RuntimeError:
        pass
    if ins.isJumpWithAddress() or ins.getOpcodeName() in ("jalr", "bltzal", "bgezal"):
        regs.add(31)
    return regs


def references(text, base, lo, hi, syms, scan=None):
    """Direct jumps/branches into [lo,hi) plus %hi/%lo address pairs into it.

    scan=(start, end) limits which instructions are examined (use the code
    range; data decodes as junk instructions). Branch-likely opcodes are
    reserved on the R3000A and are ignored."""
    out = []
    lui = {}  # reg -> (value, addr) of the live lui into that register
    start, end = scan if scan else (base, base + len(text))
    for addr in range(start, end, 4):
        ins, word = instr_at(text, base, addr)
        if not ins.isValid() or ins.getOpcodeName() in BRANCH_LIKELY:
            lui.clear()
            continue
        if ins.isJumpWithAddress():
            t = ins.getInstrIndexAsVram()
            if lo <= t < hi:
                out.append((addr, "jump", t, ins.disassemble()))
        elif ins.isBranch():
            t = addr + 4 + ins.getBranchOffset()
            if lo <= t < hi:
                out.append((addr, "branch", t, ins.disassemble()))
        name = ins.getOpcodeName()
        if name == "lui":
            lui[(word >> 16) & 31] = ((word & 0xFFFF) << 16, addr)
            continue
        rs = (word >> 21) & 31  # base / source register field (I-type)
        if rs in lui and addr - lui[rs][1] <= 64 and name in (
                "addiu", "ori", "lw", "lh", "lhu", "lb", "lbu", "sw", "sh", "sb",
                "lwl", "lwr", "swl", "swr", "lwc2", "swc2"):
            hi16 = lui[rs][0]
            imm = ins.getProcessedImmediate()
            full = (hi16 | (imm & 0xFFFF)) if name == "ori" else (hi16 + imm) & 0xFFFFFFFF
            if lo <= full < hi:
                out.append((addr, f"addr({name})", full, ins.disassemble()))
        for r in written_regs(ins, word):
            lui.pop(r, None)
    for addr, kind, t, text_ in out:
        owner = max((a for a in syms if a <= addr), default=None)
        where = f"{syms[owner]}+{addr - owner:#x}" if owner is not None else ""
        print(f"  {addr:08X} {kind:12s} -> {t:08X}   {text_:40s} {where}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("start", nargs="?")
    ap.add_argument("end", nargs="?")
    ap.add_argument("--syms")
    ap.add_argument("--refs", nargs=2, metavar=("LO", "HI"))
    ap.add_argument("--scan", nargs=2, metavar=("START", "END"),
                    help="with --refs: only examine instructions in [START, END)")
    a = ap.parse_args()
    text, base = load_exe(a.exe)
    syms = load_syms(a.syms)
    if a.refs:
        scan = (int(a.scan[0], 16), int(a.scan[1], 16)) if a.scan else None
        references(text, base, int(a.refs[0], 16), int(a.refs[1], 16), syms, scan)
    else:
        disasm(text, base, int(a.start, 16), int(a.end, 16), syms)


if __name__ == "__main__":
    main()
