#!/usr/bin/env python3
"""GPU drawing-time bench: one small PS-X EXE, run in DuckStation and in our runtime.

Measures how long the GPU takes to draw controlled primitive streams, as a black box:
the same program runs in both, and only its timer readings are compared. Used to
measure the terms PSX-SPX "GPU Rendering Timings" names without numbers (time outside
vblank, memory refresh, DMA list overhead), for psxrecomp's
runtime/include/gpu_draw_time.h. No emulator source is involved.

The program (our own code, assembled here; no SDK):
  * sets up a 512x240 NTSC 15bpp display, drawing area 0..1023 x 0..511, fills an
    opaque white texture page at (512,256) and CLUT row at (0,480);
  * for each test: waits until the GPU is idle, syncs to the start of vblank (I_STAT
    bit 0, IRQs masked) and, for "mid-frame" tests, waits a further delay; reads root
    counter 2 (sysclk/8), starts a GPU linked-list DMA of the test's packets, polls
    until the DMA ends (t_dma) and until GPUSTAT bit 26 says ready (t_idle);
  * stores t_dma, t_idle (8-cycle units) per test, then writes a done word.

Subcommands:
  build OUT              EXE + manifest (OUT/test.exe, OUT/manifest.json), a boot disc
                         (OUT/disc/test.cue) and OUT/game.toml for the conformance
                         runtime target; with --recompiler also recompiles it
  ours OUT --exe EXE     run the built conformance runtime, read the results
  ds OUT                 read the results from DuckStation's GDB server (DuckStation
                         must already be running OUT/test.exe; run with a Windows Python)
  compare A.json B.json  print both result sets side by side

Results JSON: {"tests": [{"name", "n", "mode", "t_dma", "t_idle"} ...]} in CPU cycles.
"""
import argparse
import json
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

LOAD = 0x80010000
RESULTS_MAX = 128
DONE_MAGIC = 0x600DF00D

# ---------------------------------------------------------------- assembler

REGS = {n: i for i, n in enumerate(
    "zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 "
    "s0 s1 s2 s3 s4 s5 s6 s7 t8 t9 k0 k1 gp sp fp ra".split())}


class Asm:
    """Tiny MIPS I assembler: two passes over a list of (op, args). Branches and
    jumps get a nop in their delay slot, loads a nop in their load-delay slot
    (MIPS I: the next instruction still sees the old register value)."""

    R = {"addu": 0x21, "subu": 0x23, "and": 0x24, "or": 0x25, "sltu": 0x2B}
    I = {"addiu": 0x09, "andi": 0x0C, "ori": 0x0D}
    MEM = {"lw": 0x23, "lhu": 0x25, "sw": 0x2B, "sh": 0x29}

    def __init__(self, base):
        self.base = base
        self.items = []  # ("label", name) | ("ins", op, args)

    def label(self, name):
        self.items.append(("label", name))

    def __getattr__(self, op):
        def emit(*args):
            self.items.append(("ins", op.rstrip("_"), args))
        return emit

    def _size(self, op):
        if op in ("li", "la"):
            return 2
        if op in ("beq", "bne", "j", "jal", "jr"):
            return 2  # + delay-slot nop
        if op in ("lw", "lhu"):
            return 2  # + load-delay nop
        return 1

    def assemble(self, extra=None):
        extra = extra or {}
        labels, pc = dict(extra), self.base
        for it in self.items:
            if it[0] == "label":
                labels[it[1]] = pc
            else:
                pc += 4 * self._size(it[1])
        words, pc = [], self.base

        def val(x):
            return labels[x] if isinstance(x, str) and x in labels else x

        def r(x):
            return REGS[x]
        for it in self.items:
            if it[0] == "label":
                continue
            _, op, a = it
            if op in self.R:
                words.append((r(a[1]) << 21) | (r(a[2]) << 16) | (r(a[0]) << 11) | self.R[op])
            elif op in ("sll", "srl"):
                words.append((r(a[1]) << 16) | (r(a[0]) << 11) | ((a[2] & 31) << 6) |
                             (0 if op == "sll" else 2))
            elif op in self.I:
                words.append((self.I[op] << 26) | (r(a[1]) << 21) | (r(a[0]) << 16) |
                             (val(a[2]) & 0xFFFF))
            elif op == "lui":
                words.append((0x0F << 26) | (r(a[0]) << 16) | (val(a[1]) & 0xFFFF))
            elif op in self.MEM:  # op rt, off(base) as (rt, off, base)
                words.append((self.MEM[op] << 26) | (r(a[2]) << 21) | (r(a[0]) << 16) |
                             (val(a[1]) & 0xFFFF))
                if op in ("lw", "lhu"):
                    words.append(0)
            elif op in ("li", "la"):
                v = val(a[1]) & 0xFFFFFFFF
                words.append((0x0F << 26) | (r(a[0]) << 16) | (v >> 16))
                words.append((0x0D << 26) | (r(a[0]) << 21) | (r(a[0]) << 16) | (v & 0xFFFF))
            elif op in ("beq", "bne"):
                off = (val(a[2]) - (pc + 4)) >> 2
                words.append(((4 if op == "beq" else 5) << 26) | (r(a[0]) << 21) |
                             (r(a[1]) << 16) | (off & 0xFFFF))
                words.append(0)
            elif op in ("j", "jal"):
                words.append(((2 if op == "j" else 3) << 26) | ((val(a[0]) >> 2) & 0x3FFFFFF))
                words.append(0)
            elif op == "jr":
                words.append((r(a[0]) << 21) | 0x08)
                words.append(0)
            elif op == "nop":
                words.append(0)
            else:
                raise ValueError(f"unknown op {op}")
            pc = self.base + 4 * len(words)
        return words, labels


# ---------------------------------------------------------------- primitives

def xy(x, y):
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


TEXPAGE_X, TEXPAGE_Y = 512, 256          # page N = 8, Y bit = 1
TP_BITS = (TEXPAGE_X // 64) | (1 << 4)   # E1/texpage attribute base
CLUT_ID = (480 << 6) | (0 // 16)         # CLUT at (0, 480)
BLANK_TP = (768 // 64) | (1 << 4)        # never filled: every texel is 0000h


def e1(depth, base=TP_BITS):
    return 0xE1000000 | base | (depth << 7)


def rect(w, h, x=0, y=0, semi=False, tex=False, clut=CLUT_ID, color=0x808080):
    op = 0x60 | (0x02 if semi else 0) | (0x04 if tex else 0)
    words = [(op << 24) | color, xy(x, y)]
    if tex:
        words.append((clut << 16) | 0)
    words.append(xy(w, h))
    return words


def tri(pts, gouraud=False, tex=False, semi=False, depth=2, uvs=None, base=TP_BITS):
    op = 0x20 | (0x10 if gouraud else 0) | (0x04 if tex else 0) | (0x02 if semi else 0)
    words = []
    for i, (x, y) in enumerate(pts):
        if i == 0:
            words.append((op << 24) | 0x808080)
        elif gouraud:
            words.append(0x404040 + i * 0x101010)
        words.append(xy(x, y))
        if tex:
            u, v = uvs[i]
            attr = CLUT_ID if i == 0 else ((base | (depth << 7)) if i == 1 else 0)
            words.append((attr << 16) | (v << 8) | u)
    return words


def quad(x, y, s, **kw):
    pts = [(x, y), (x + s, y), (x, y + s), (x + s, y + s)]
    gouraud, tex = kw.get("gouraud", False), kw.get("tex", False)
    semi, depth, base = kw.get("semi", False), kw.get("depth", 2), kw.get("base", TP_BITS)
    uvs = [(0, 0), (s - 1, 0), (0, s - 1), (s - 1, s - 1)]
    out = []
    for i, (px, py) in enumerate(pts):
        if i == 0:
            out.append(((0x28 | (0x10 if gouraud else 0) | (0x04 if tex else 0) |
                         (0x02 if semi else 0)) << 24) | 0x808080)
        elif gouraud:
            out.append(0x404040)
        out.append(xy(px, py))
        if tex:
            u, v = uvs[i]
            attr = CLUT_ID if i == 0 else ((base | (depth << 7)) if i == 1 else 0)
            out.append((attr << 16) | (v << 8) | u)
    return out


def line(x0, y0, x1, y1, semi=False):
    return [((0x40 | (0x02 if semi else 0)) << 24) | 0xFFFFFF, xy(x0, y0), xy(x1, y1)]


def fill(x, y, w, h, color=0xFFFFFF):
    return [0x02000000 | color, xy(x, y), xy(w, h)]


def copy(sx, sy, dx, dy, w, h):
    return [0x80000000, xy(sx, sy), xy(dx, dy), xy(w, h)]


def tests():
    """(name, setup words, primitive words, n). Sizes keep each test well under the
    timer's 524,288-cycle range."""
    T = []

    def add(name, prim, n, setup=None):
        T.append((name, setup or [e1(2)], prim, n, 1))
    add("empty", [0x00000000], 1)
    add("empty_packets_x256", [0x00000000], 256)
    add("fill_256x128", fill(0, 0, 256, 128), 8)
    add("fill_16x16", fill(0, 0, 16, 16), 64)
    add("rect_flat_64x64", rect(64, 64), 16)
    add("rect_flat_256x32", rect(256, 32), 8)
    add("rect_flat_8x8", rect(8, 8), 128)
    add("rect_flat_2x64", rect(2, 64), 64)
    add("rect_semi_64x64", rect(64, 64, semi=True), 16)
    add("rect_tex15_64x64", rect(64, 64, tex=True), 16, [e1(2)])
    add("rect_tex8_64x64", rect(64, 64, tex=True), 16, [e1(1)])
    add("rect_tex4_64x64", rect(64, 64, tex=True), 16, [e1(0)])
    add("rect_tex4_transparent_64x64", rect(64, 64, tex=True), 16, [e1(0, BLANK_TP)])
    add("tri_flat_128", tri([(0, 0), (128, 0), (0, 128)]), 16)
    add("tri_flat_semi_128", tri([(0, 0), (128, 0), (0, 128)], semi=True), 16)
    add("tri_gouraud_128", tri([(0, 0), (128, 0), (0, 128)], gouraud=True), 16)
    add("tri_tex4_128", tri([(0, 0), (128, 0), (0, 128)], tex=True, depth=0,
                            uvs=[(0, 0), (127, 0), (0, 127)]), 16)
    add("tri_tex15_128", tri([(0, 0), (128, 0), (0, 128)], tex=True, depth=2,
                             uvs=[(0, 0), (127, 0), (0, 127)]), 16)
    add("tri_tiny_2", tri([(0, 0), (2, 0), (0, 2)]), 256)
    add("quad_flat_8", quad(0, 0, 8), 256)
    add("quad_tex4_16", quad(0, 0, 16, tex=True, depth=0), 128)
    add("quad_gouraud_tex8_32", quad(0, 0, 32, tex=True, gouraud=True, depth=1), 64)
    add("line_h_128", line(0, 10, 127, 10), 64)
    add("line_diag_128", line(0, 0, 127, 127), 32)
    add("line_steep_128", line(0, 0, 32, 127), 32)
    add("copy_64x64", copy(0, 0, 256, 0, 64, 64), 8)
    return T


def sweep_tests():
    """Parameter sweeps that separate per-packet, per-word, per-command, per-row and
    per-pixel terms. (name, setup, prim, n packets, k primitives per packet)."""
    T = []

    def add(name, prim, n, k=1, setup=None):
        T.append((name, setup or [e1(2)], prim, n, k))
    for k in (1, 2, 4, 8, 16):
        add(f"nop_p256_k{k}", [0x00000000], 256, k)
    add("empty_nodes_p1024", [], 1024)              # an ordering table: headers only
    add("empty_nodes_p4096", [], 4096)
    add("nop_p1_k255", [0x00000000], 1, 255)
    add("nop_p64_k255", [0x00000000], 64, 255)
    add("e1_p256_k1", [e1(2)], 256)
    add("e1_p16_k16", [e1(2)], 16, 16)
    add("rect1_p256_k1", rect(1, 1), 256)
    add("rect1_p16_k16", rect(1, 1), 16, 16)
    add("rect1_tex4_p256_k1", rect(1, 1, tex=True), 256, 1, [e1(0)])
    add("rect1_tex4_p16_k16", rect(1, 1, tex=True), 16, 16, [e1(0)])
    add("tri1_p256_k1", tri([(0, 0), (1, 0), (0, 1)]), 256)
    add("tri1_p16_k16", tri([(0, 0), (1, 0), (0, 1)]), 16, 16)
    add("tri0_p16_k16", tri([(0, 0), (0, 0), (0, 0)]), 16, 16)
    add("tri1_g_p16_k16", tri([(0, 0), (1, 0), (0, 1)], gouraud=True), 16, 16)
    add("tri1_tex4_p16_k16", tri([(0, 0), (1, 0), (0, 1)], tex=True, depth=0,
                                 uvs=[(0, 0), (1, 0), (0, 1)]), 16, 16)
    add("tri1_gtex4_p16_k16", tri([(0, 0), (1, 0), (0, 1)], tex=True, gouraud=True,
                                  depth=0, uvs=[(0, 0), (1, 0), (0, 1)]), 16, 16)
    add("line1_p16_k16", line(0, 0, 1, 0), 16, 16)
    add("fill16x1_p16_k16", fill(0, 0, 16, 1), 16, 16)
    add("copy1_p16_k16", copy(0, 0, 256, 0, 1, 1), 16, 16)
    for w in (2, 4, 8, 16, 32, 64, 128, 256):
        add(f"rect_w{w}_h16", rect(w, 16), 8, 4)
    for h in (1, 4, 64):
        add(f"rect_w16_h{h}", rect(16, h), 8, 4)
    for d, nm in ((0, "tex4"), (1, "tex8"), (2, "tex15")):
        for w in (8, 64):
            add(f"rect_{nm}_w{w}_h16", rect(w, 16, tex=True), 8, 2, [e1(d)])
    for sz in (4, 16, 64):
        pts = [(0, 0), (sz, 0), (0, sz)]
        uv = [(0, 0), (sz - 1, 0), (0, sz - 1)]
        k = 1 if sz == 64 else 4
        add(f"tri_flat_{sz}", tri(pts), 8, k)
        add(f"tri_g_{sz}", tri(pts, gouraud=True), 8, k)
        add(f"tri_tex4_{sz}", tri(pts, tex=True, depth=0, uvs=uv), 8, k)
        add(f"tri_tex15_{sz}", tri(pts, tex=True, depth=2, uvs=uv), 8, k)
        add(f"tri_semi_{sz}", tri(pts, semi=True), 8, k)
    for ln in (8, 32, 128):
        add(f"line_h_{ln}", line(0, 10, ln - 1, 10), 8, 4)
        add(f"line_v_{ln}", line(10, 0, 10, ln - 1), 8, 4)
    for w, h in ((16, 16), (64, 16), (16, 64)):
        add(f"copy_{w}x{h}", copy(0, 0, 256, 0, w, h), 8, 1)
        add(f"fill_{w}x{h}", fill(0, 0, w, h), 8, 1)
    return T


TEST_SETS = {"main": (tests, ("vblank", "midframe")), "sweep": (sweep_tests, ("vblank",))}


# ---------------------------------------------------------------- program

IO = 0x1F801000
GPU_MODES = [("vblank", 0), ("midframe", 1)]
MIDFRAME_DELAY_TICKS = 100000 // 8  # ~100k cycles after vblank start: active display


def build_program(test_list, modes=("vblank", "midframe")):
    a = Asm(LOAD)
    a.label("start")
    a.li("s0", IO)
    a.sw("zero", 0x074, "s0")                       # I_MASK = 0: no IRQs
    a.li("t0", 0x0200); a.sw("t0", 0x124, "s0")     # root counter 2: sysclk/8, free run
    a.lw("t0", 0x0F0, "s0"); a.ori("t0", "t0", 0x0800); a.sw("t0", 0x0F0, "s0")  # DPCR ch2
    for w in (0x00000000, 0x08000002, 0x06C60260, 0x07040010, 0x05000000,
              0x03000000, 0x04000002):
        a.li("t1", w); a.sw("t1", 0x814, "s0")
    init = [0xE1000000, 0xE2000000, 0xE3000000, 0xE407FFFF, 0xE5000000, 0xE6000000,
            *fill(TEXPAGE_X, TEXPAGE_Y, 256, 256), *fill(0, 480, 256, 1)]
    for w in init:
        a.li("a0", w); a.jal("gp0_write")
    a.jal("wait_idle")
    a.la("s1", "table"); a.la("s2", "results"); a.li("s3", "TESTCOUNT")
    a.label("loop")
    a.jal("wait_idle")
    a.lw("a0", 0, "s1"); a.lw("a1", 4, "s1")
    a.li("t0", 0xFFFFFFFE); a.sw("t0", 0x070, "s0")  # acknowledge vblank
    a.label("vb")
    a.lw("t0", 0x070, "s0"); a.andi("t0", "t0", 1); a.beq("t0", "zero", "vb")
    a.andi("t1", "a1", 1); a.beq("t1", "zero", "go")
    a.lhu("t3", 0x120, "s0"); a.li("t2", MIDFRAME_DELAY_TICKS)
    a.label("mf")
    a.lhu("t4", 0x120, "s0"); a.subu("t5", "t4", "t3"); a.andi("t5", "t5", 0xFFFF)
    a.sltu("t6", "t5", "t2"); a.bne("t6", "zero", "mf")
    a.label("go")
    a.lhu("t7", 0x120, "s0")
    a.sw("a0", 0x0A0, "s0"); a.sw("zero", 0x0A4, "s0")
    a.li("t0", 0x01000401); a.sw("t0", 0x0A8, "s0")
    a.lui("t1", 0x0100)
    a.label("dm")
    a.lw("t0", 0x0A8, "s0"); a.and_("t0", "t0", "t1"); a.bne("t0", "zero", "dm")
    a.lhu("t8", 0x120, "s0")
    a.lui("t1", 0x0400)
    a.label("gi")
    a.lw("t0", 0x814, "s0"); a.and_("t0", "t0", "t1"); a.beq("t0", "zero", "gi")
    a.lhu("t9", 0x120, "s0")
    a.subu("t8", "t8", "t7"); a.andi("t8", "t8", 0xFFFF); a.sh("t8", 0, "s2")
    a.subu("t9", "t9", "t7"); a.andi("t9", "t9", 0xFFFF); a.sh("t9", 2, "s2")
    a.addiu("s2", "s2", 4); a.addiu("s1", "s1", 8); a.addiu("s3", "s3", -1)
    a.bne("s3", "zero", "loop")
    a.li("t0", DONE_MAGIC); a.la("t1", "done"); a.sw("t0", 0, "t1")
    a.label("spin")
    a.j("spin")
    a.label("wait_idle")                              # GPUSTAT bits 26 and 28
    a.lui("t1", 0x1400)
    a.label("wi")
    a.lw("t0", 0x814, "s0"); a.and_("t0", "t0", "t1"); a.bne("t0", "t1", "wi")
    a.jr("ra")
    a.label("gp0_write")                              # GPUSTAT bit 28: FIFO accepts a word
    a.lui("t1", 0x1000)                               # (bit 26 stays 0 mid-command)
    a.label("gw")
    a.lw("t0", 0x814, "s0"); a.and_("t0", "t0", "t1"); a.beq("t0", "zero", "gw")
    a.sw("a0", 0x810, "s0")
    a.jr("ra")

    # data after the code: table, results, done, packet lists
    syms = ("table", "results", "done", "TESTCOUNT")
    code_words = len(a.assemble({k: 0 for k in syms})[0])
    entries = [(t, m) for m in GPU_MODES if m[0] in modes for t in test_list]
    data_base = LOAD + 4 * code_words
    table_at = data_base
    results_at = table_at + 8 * len(entries)
    done_at = results_at + 4 * len(entries)
    lists_at = (done_at + 4 + 15) & ~15
    lists, list_addr, cursor = [], [], lists_at
    for (name, setup, prim, n, k), _ in entries:
        list_addr.append(cursor)
        packets = [setup] + [prim * k] * n
        words = []
        for i, p in enumerate(packets):
            nxt = cursor + 4 * (len(words) + 1 + len(p)) if i + 1 < len(packets) else None
            words.append(((len(p) & 0xFF) << 24) | ((nxt & 0xFFFFFF) if nxt else 0xFFFFFF))
            words.extend(p)
        lists.append(words)
        cursor += 4 * len(words)
    words, _ = a.assemble({"table": table_at, "results": results_at, "done": done_at,
                           "TESTCOUNT": len(entries)})
    assert len(words) == code_words
    data = []
    for (_, (mname, mflag)), addr in zip(entries, list_addr):
        data += [addr, mflag]
    data += [0] * len(entries) + [0]
    while LOAD + 4 * (len(words) + len(data)) < lists_at:
        data.append(0)
    for l in lists:
        data += l
    image = words + data
    manifest = {
        "load": LOAD, "entry": LOAD, "results": results_at, "done": done_at,
        "done_magic": DONE_MAGIC, "timer_unit_cycles": 8,
        "entries": [{"name": t[0], "n": t[3] * t[4], "packets": t[3], "mode": m[0]}
                    for t, m in entries],
    }
    return image, manifest


def psx_exe(image_words, entry, load):
    body = struct.pack(f"<{len(image_words)}I", *image_words)
    body += b"\0" * (-len(body) % 2048)
    hdr = bytearray(2048)
    hdr[0:8] = b"PS-X EXE"
    struct.pack_into("<IIIIIIIIII", hdr, 0x10, entry, 0, load, len(body), 0, 0, 0, 0,
                     0x801FFFF0, 0)
    hdr[0x4C:0x4C + 31] = b"Sony Computer Entertainment Inc"[:31]
    return bytes(hdr) + body


# ---------------------------------------------------------------- boot disc

def _edc(data):
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xD8018001 if c & 1 else c >> 1
        table.append(c)
    crc = 0
    for b in data:
        crc = table[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc


def _bcd(n):
    return ((n // 10) << 4) | (n % 10)


def raw_sector(lba, user):
    """Mode 2 Form 1 raw sector (ECC left zero: our runtime reads user data only)."""
    f = lba + 150
    m, s, fr = f // (75 * 60), (f // 75) % 60, f % 75
    sub = bytes([0, 0, 0x08, 0]) * 2
    edc = struct.pack("<I", _edc(sub + user))
    return (b"\x00" + b"\xFF" * 10 + b"\x00" + bytes([_bcd(m), _bcd(s), _bcd(fr), 2]) +
            sub + user + edc + b"\x00" * 276)


def _both16(v):
    return struct.pack("<H", v) + struct.pack(">H", v)


def _both32(v):
    return struct.pack("<I", v) + struct.pack(">I", v)


def _dirrec(name, lba, size, is_dir):
    n = len(name)
    rec = bytearray(33 + n + ((n + 1) & 1))
    rec[0] = len(rec)
    rec[2:10] = _both32(lba)
    rec[10:18] = _both32(size)
    rec[18:25] = bytes([97, 1, 1, 0, 0, 0, 0])
    rec[25] = 2 if is_dir else 0
    rec[28:32] = _both16(1)
    rec[32] = n
    rec[33:33 + n] = name
    return bytes(rec)


def build_disc(out_dir, exe_bytes):
    cnf = b"BOOT = cdrom:\\TEST_000.01;1\r\nTCB = 4\r\nEVENT = 10\r\nSTACK = 801FFFF0\r\n"
    root_lba, cnf_lba, exe_lba = 20, 21, 22
    exe_secs = (len(exe_bytes) + 2047) // 2048
    total = exe_lba + exe_secs
    root = (_dirrec(b"\x00", root_lba, 2048, True) + _dirrec(b"\x01", root_lba, 2048, True) +
            _dirrec(b"SYSTEM.CNF;1", cnf_lba, len(cnf), False) +
            _dirrec(b"TEST_000.01;1", exe_lba, len(exe_bytes), False))
    pt_entry_l = bytes([1, 0]) + struct.pack("<I", root_lba) + struct.pack("<H", 1) + b"\0\0"
    pt_entry_m = bytes([1, 0]) + struct.pack(">I", root_lba) + struct.pack(">H", 1) + b"\0\0"
    pvd = bytearray(2048)
    pvd[0], pvd[1:6], pvd[6] = 1, b"CD001", 1
    pvd[8:40] = b"PLAYSTATION".ljust(32)
    pvd[40:72] = b"GPUBENCH".ljust(32)
    pvd[80:88] = _both32(total)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(2048)
    pvd[132:140] = _both32(len(pt_entry_l) - 2)
    pvd[140:144] = struct.pack("<I", 18)
    pvd[148:152] = struct.pack(">I", 19)
    pvd[156:190] = _dirrec(b"\x00", root_lba, 2048, True)
    pvd[190:813] = b" " * 623
    pvd[813:881] = b"0" * 68
    pvd[881] = 1
    term = bytearray(2048)
    term[0], term[1:6], term[6] = 255, b"CD001", 1
    sectors = [bytes(2048)] * 16 + [bytes(pvd), bytes(term),
                                    pt_entry_l.ljust(2048, b"\0"), pt_entry_m.ljust(2048, b"\0"),
                                    root.ljust(2048, b"\0"), cnf.ljust(2048, b"\0")]
    for i in range(exe_secs):
        sectors.append(exe_bytes[i * 2048:(i + 1) * 2048].ljust(2048, b"\0"))
    disc = out_dir / "disc"
    disc.mkdir(parents=True, exist_ok=True)
    with open(disc / "test.bin", "wb") as f:
        for lba, user in enumerate(sectors):
            f.write(raw_sector(lba, user))
    (disc / "test.cue").write_text(
        'FILE "test.bin" BINARY\n  TRACK 01 MODE2/2352\n    INDEX 01 00:00:00\n',
        encoding="ascii", newline="\n")


GAME_TOML = """[game]
name = "GPU bench"
id = "TEST-00001"   # must match the boot file name TEST_000.01
exe = "test.exe"
disc = "disc/test.cue"
load_address = "0x{load:08X}"
entry_pc = "0x{load:08X}"
text_size = "0x{text:08X}"
stack_base = "0x801FFFF0"

[recompiler]
seeds = ""
discovery = "reachable"
out_dir = "generated"
bios_config = "{bios}"

[runtime]
debug_port = {port}
"""


# ---------------------------------------------------------------- runners

def results_from_words(manifest, words):
    out = []
    unit = manifest["timer_unit_cycles"]
    for e, w in zip(manifest["entries"], words):
        out.append({**e, "t_dma": (w & 0xFFFF) * unit, "t_idle": (w >> 16) * unit})
    return {"tests": out}


def cmd_build(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    make, modes = TEST_SETS[args.set]
    image, manifest = build_program(make(), modes)
    exe = psx_exe(image, LOAD, LOAD)
    (out / "test.exe").write_bytes(exe)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    build_disc(out, exe)
    fw = Path(__file__).resolve().parent.parent / "psxrecomp"
    text = (len(exe) - 2048 + 0xFFF) & ~0xFFF
    (out / "game.toml").write_text(GAME_TOML.format(
        load=LOAD, text=text, bios=(fw / "bios" / "OpenBIOS.toml").as_posix(),
        port=args.port), encoding="utf-8", newline="\n")
    print(f"built {out / 'test.exe'} ({len(exe)} bytes, {len(manifest['entries'])} tests)")
    if args.recompiler:
        subprocess.run([str(Path(args.recompiler).resolve()), "--config", "game.toml"],
                       cwd=out, check=True)


def _ours_query(port, payload, timeout=10.0):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    s.sendall((json.dumps(payload) + "\n").encode())
    buf = b""
    while not buf.endswith(b"\n"):
        chunk = s.recv(1 << 20)
        if not chunk:
            break
        buf += chunk
    s.close()
    return json.loads(buf)


def _read_words(port, addr, count):
    r = _ours_query(port, {"cmd": "read_ram", "addr": f"0x{addr:08X}", "len": 4 * count})
    raw = bytes.fromhex(r["hex"])
    return list(struct.unpack(f"<{count}I", raw))


def cmd_ours(args):
    out = Path(args.out)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    bios = Path(__file__).resolve().parent.parent / "psxrecomp" / "bios" / "openbios.bin"
    argv = [str(Path(args.exe).resolve()), "--no-launcher", "--headless",
            "--game", str(out / "game.toml"), "--bios", str(bios),
            "--disc", str(out / "disc" / "test.cue")]
    log = open(out / "run.log", "wb")
    proc = subprocess.Popen(argv, cwd=out, stdout=log, stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + args.timeout
        while True:
            try:
                if _read_words(args.port, manifest["done"], 1)[0] == DONE_MAGIC:
                    break
            except (OSError, ValueError, KeyError):
                pass
            if time.time() > deadline or proc.poll() is not None:
                raise SystemExit("bench did not finish")
            time.sleep(0.5)
        words = _read_words(args.port, manifest["results"], len(manifest["entries"]))
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    res = results_from_words(manifest, words)
    Path(args.json).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {args.json}")


def cmd_ds(args):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from ds_refclock import Gdb  # GDB remote client (DuckStation's GDB server)
    out = Path(args.out)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))

    def read(addr, count):
        g = Gdb(args.port)
        try:
            g.cmd("?")
            return [g.read32(addr + 4 * i) for i in range(count)]
        finally:
            g.close()
    deadline = time.time() + args.timeout
    while read(manifest["done"], 1)[0] != DONE_MAGIC:
        if time.time() > deadline:
            raise SystemExit("bench did not finish in DuckStation")
        time.sleep(1.0)
    res = results_from_words(manifest, read(manifest["results"], len(manifest["entries"])))
    Path(args.json).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {args.json}")


def cmd_compare(args):
    sets = [json.loads(Path(p).read_text(encoding="utf-8"))["tests"] for p in args.files]
    print(f"{'test':34s} {'mode':8s} " + "  ".join(f"{Path(p).stem[:18]:>18s}" for p in args.files))
    for i, t in enumerate(sets[0]):
        row = "  ".join(f"{s[i]['t_dma']:8d}/{s[i]['t_idle']:<9d}" for s in sets)
        print(f"{t['name']:34s} {t['mode']:8s} {row}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("out")
    b.add_argument("--recompiler", help="psxrecomp-game binary: also recompile the bench")
    b.add_argument("--port", type=int, default=4602)
    b.add_argument("--set", choices=sorted(TEST_SETS), default="main")
    o = sub.add_parser("ours")
    o.add_argument("out")
    o.add_argument("--exe", required=True, help="built PSXConformance runtime")
    o.add_argument("--port", type=int, default=4602)
    o.add_argument("--json", required=True)
    o.add_argument("--timeout", type=float, default=300)
    d = sub.add_parser("ds")
    d.add_argument("out")
    d.add_argument("--port", type=int, default=2345)
    d.add_argument("--json", required=True)
    d.add_argument("--timeout", type=float, default=120)
    c = sub.add_parser("compare")
    c.add_argument("files", nargs="+")
    args = ap.parse_args()
    {"build": cmd_build, "ours": cmd_ours, "ds": cmd_ds, "compare": cmd_compare}[args.cmd](args)


if __name__ == "__main__":
    main()
