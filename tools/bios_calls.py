#!/usr/bin/env python3
"""List PsyQ-style BIOS call thunks in PS-X EXEs.

Matches   addiu $t2,$zero,0xA0|0xB0|0xC0 ; jr $t2 ; addiu $t1,$zero,N
(the order PsyQ's LIBAPI/LIBC thunks use) and names well-known calls.
Usage: bios_calls.py EXE [EXE...]
"""
import struct
import sys

NAMES = {
    ("A", 0x00): "FileOpen", ("A", 0x02): "FileRead", ("A", 0x13): "setjmp",
    ("A", 0x17): "strcmp", ("A", 0x2A): "memcpy", ("A", 0x2B): "memset",
    ("A", 0x39): "InitHeap", ("A", 0x3F): "printf", ("A", 0x41): "LoadTest",
    ("A", 0x42): "Load", ("A", 0x43): "Exec", ("A", 0x44): "FlushCache",
    ("A", 0x49): "GPU_cw", ("A", 0x51): "LoadExec", ("A", 0x72): "_96_remove",
    ("A", 0x71): "_96_init", ("A", 0x9F): "SetMemSize", ("A", 0xA0): "_boot",
    ("A", 0xA1): "SystemError", ("A", 0xA2): "EnqueueCdIntr", ("A", 0xA3): "DequeueCdIntr",
    ("B", 0x07): "DeliverEvent", ("B", 0x08): "OpenEvent", ("B", 0x09): "CloseEvent",
    ("B", 0x0A): "WaitEvent", ("B", 0x0B): "TestEvent", ("B", 0x0C): "EnableEvent",
    ("B", 0x0D): "DisableEvent", ("B", 0x12): "InitPAD", ("B", 0x13): "StartPAD",
    ("B", 0x14): "StopPAD", ("B", 0x17): "ReturnFromException", ("B", 0x18): "ResetEntryInt",
    ("B", 0x19): "HookEntryInt", ("B", 0x20): "UnDeliverEvent", ("B", 0x32): "open",
    ("B", 0x34): "read", ("B", 0x36): "close", ("B", 0x3F): "puts", ("B", 0x42): "firstfile",
    ("B", 0x43): "nextfile", ("B", 0x4A): "InitCARD", ("B", 0x4B): "StartCARD",
    ("B", 0x4C): "StopCARD", ("B", 0x4E): "_card_write", ("B", 0x4F): "_card_read",
    ("B", 0x50): "_new_card", ("B", 0x56): "GetC0Table", ("B", 0x57): "GetB0Table",
    ("B", 0x5B): "ChangeClearPad", ("C", 0x00): "EnqueueTimerAndVblankIrqs",
    ("C", 0x02): "SysEnqIntRP", ("C", 0x03): "SysDeqIntRP", ("C", 0x0A): "ChangeClearRCnt",
}


def main():
    for p in sys.argv[1:]:
        d = open(p, "rb").read()
        t_addr, t_size = struct.unpack_from("<II", d, 0x18)
        text = d[0x800:0x800 + t_size]
        print(f"=== {p}")
        for off in range(0, len(text) - 12, 4):
            a, b, c = struct.unpack_from("<III", text, off)
            if (a & 0xFFFFFF0F) == 0x240A0000 and (a & 0xFF) in (0xA0, 0xB0, 0xC0) \
                    and b == 0x01400008 and (c & 0xFFFF0000) == 0x24090000:
                tab = "ABC"[((a & 0xFF) >> 4) - 0xA]
                n = c & 0xFFFF
                print(f"  {t_addr + off:08X}  {tab}({n:02X}h)  {NAMES.get((tab, n), '?')}")


if __name__ == "__main__":
    main()
