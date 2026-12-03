#!/usr/bin/env python3
"""Rob Northen Compression (RNC ProPack) method 2 unpacker.

Written from the format as implemented by lab313ru/rnc_propack_source
(https://github.com/lab313ru/rnc_propack_source; its LICENSING file allows use in
commercial and non-commercial projects). Credit to Dr. MefistO (lab313ru).
Verifies both header CRCs (CRC-16/ARC, poly 0xA001 reflected).

Usage: rnc_unpack.py IN.rnc OUT.bin [--key HEX]

Header (18 bytes, big-endian):
  0  "RNC" + method byte (1 or 2; only 2 supported here)
  4  u32 unpacked size
  8  u32 packed size (excluding header)
  12 u16 CRC of unpacked data
  14 u16 CRC of packed data
  16 u8  leeway, u8 chunk count
Bitstream (method 2): bits read MSB-first, one byte at a time, from the same
stream that literal bytes and offset low bytes are read from.
"""
import struct
import sys


def _crc_table():
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
        t.append(c)
    return t


CRC_TABLE = _crc_table()


def crc16(data):
    crc = 0
    for b in data:
        crc = CRC_TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc


class RncError(Exception):
    pass


def unpack(buf, key=0):
    if buf[:3] != b"RNC":
        raise RncError("missing RNC signature")
    method = buf[3]
    if method != 2:
        raise RncError(f"unsupported RNC method {method}")
    usize, psize, ucrc, pcrc = struct.unpack_from(">IIHH", buf, 4)
    src = buf[18:18 + psize]
    if len(src) != psize:
        raise RncError("truncated input")
    if crc16(src) != pcrc:
        raise RncError("packed CRC mismatch")

    pos = 0
    bitbuf = 0
    bitcnt = 0

    def byte():
        nonlocal pos
        b = src[pos]
        pos += 1
        return b

    def bit():
        nonlocal bitbuf, bitcnt
        if not bitcnt:
            bitbuf = byte()
            bitcnt = 8
        r = (bitbuf >> 7) & 1
        bitbuf = (bitbuf << 1) & 0xFF
        bitcnt -= 1
        return r

    def bits(n):
        v = 0
        for _ in range(n):
            v = (v << 1) | bit()
        return v

    def ror(k):
        return ((k >> 1) | 0x8000) if k & 1 else k >> 1

    def match_offset():
        off = 0
        if bit():
            off = bit()
            if bit():
                off = ((off << 1) | bit()) | 4
                if not bit():
                    off = (off << 1) | bit()
            elif not off:
                off = bit() + 2
        return ((off << 8) | byte()) + 1

    out = bytearray()

    def copy(count, off):
        if off > len(out):
            raise RncError(f"match offset {off} before start at {len(out)}")
        start = len(out) - off
        for i in range(count):  # may overlap: byte-by-byte
            out.append(out[start + i])

    bit()  # "locked" flag
    if bit() and not key:
        raise RncError("data is encrypted; pass --key")

    while len(out) < usize:
        if not bit():
            out.append((key ^ byte()) & 0xFF)
            key = ror(key)
        elif bit():          # 11x
            if bit():        # 111x
                if bit():    # 1111: long match or chunk end
                    count = byte() + 8
                    if count == 8:
                        bit()  # "more chunks" flag; loop condition decides
                        continue
                else:        # 1110
                    count = 3
                copy(count, match_offset())
            else:            # 110: short match
                copy(2, byte() + 1)
        else:                # 10: variable count
            count = bit() + 4
            if bit():
                count = ((count - 1) << 1) + bit()
            if count != 9:
                copy(count, match_offset())
            else:            # literal run
                n = (bits(4) << 2) + 12
                for _ in range(n):
                    out.append((key ^ byte()) & 0xFF)
                key = ror(key)

    if len(out) != usize:
        raise RncError(f"size mismatch: got {len(out)}, expected {usize}")
    if crc16(out) != ucrc:
        raise RncError("unpacked CRC mismatch")
    return bytes(out)


def main():
    args = sys.argv[1:]
    key = 0
    if "--key" in args:
        i = args.index("--key")
        key = int(args[i + 1], 16)
        del args[i:i + 2]
    src, dst = args
    data = unpack(open(src, "rb").read(), key)
    with open(dst, "wb") as f:
        f.write(data)
    print(f"{src}: unpacked {len(data)} bytes -> {dst} (CRCs OK)")


if __name__ == "__main__":
    main()
