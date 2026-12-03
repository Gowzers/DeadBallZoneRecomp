#!/usr/bin/env python3
"""Extract files from a raw PS1 disc image (MODE2/2352 .bin).

Dependency-free ISO9660 + CD-XA reader.

* Files whose sectors are all Mode 2 Form 1 are written as plain 2048-byte
  user data (the normal file contents).
* Files containing any Form 2 sectors (XA audio, STR video, interleaved
  data) are written as raw 2352-byte sectors so nothing is lost; tools such
  as jPSXdec accept that layout. These are flagged "RAW2352" in the manifest.

Usage: extract_disc.py IMAGE.bin OUT_DIR
Writes OUT_DIR/... plus OUT_DIR/../files_manifest.tsv
"""
import os
import struct
import sys

SECTOR = 2352


class Disc:
    def __init__(self, path):
        self.f = open(path, "rb")
        self.nsectors = os.path.getsize(path) // SECTOR

    def raw(self, lba):
        self.f.seek(lba * SECTOR)
        return self.f.read(SECTOR)

    @staticmethod
    def is_form2(raw):
        return raw[15] == 2 and bool(raw[18] & 0x20)

    def user(self, lba):
        r = self.raw(lba)
        if r[15] == 1:
            return r[16:16 + 2048]
        return r[24:24 + 2048]  # Mode 2 Form 1


def parse_dirrec(buf, off):
    ln = buf[off]
    if ln == 0:
        return None, ln
    lba = struct.unpack_from("<I", buf, off + 2)[0]
    size = struct.unpack_from("<I", buf, off + 10)[0]
    flags = buf[off + 25]
    nlen = buf[off + 32]
    name = buf[off + 33:off + 33 + nlen]
    su_off = off + 33 + nlen + (1 - nlen % 2)
    su = buf[su_off:off + ln]
    xa_attr = None
    if len(su) >= 14 and su[6:8] == b"XA":
        xa_attr = struct.unpack_from(">H", su, 4)[0]
    return dict(lba=lba, size=size, flags=flags, name=name, xa=xa_attr), ln


def walk(disc, lba, size, path, out):
    nsec = (size + 2047) // 2048
    for i in range(nsec):
        buf = disc.user(lba + i)
        off = 0
        while off < 2048:
            rec, ln = parse_dirrec(buf, off)
            if rec is None:
                break
            off += ln
            if rec["name"] in (b"\x00", b"\x01"):
                continue
            name = rec["name"].decode("ascii", "replace").split(";")[0]
            full = f"{path}/{name}" if path else name
            if rec["flags"] & 2:
                out.append(("DIR", full, rec))
                walk(disc, rec["lba"], rec["size"], full, out)
            else:
                out.append(("FILE", full, rec))


def main():
    img, outdir = sys.argv[1], sys.argv[2]
    disc = Disc(img)
    pvd = disc.user(16)
    assert pvd[1:6] == b"CD001", "no ISO9660 PVD at sector 16"
    root = parse_dirrec(pvd, 156)[0]
    vol_id = pvd[40:72].decode().strip()
    entries = []
    walk(disc, root["lba"], root["size"], "", entries)
    os.makedirs(outdir, exist_ok=True)
    manifest = [f"# volume={vol_id} sectors={disc.nsectors}",
                "path\tlba\tsize\tsectors\tmode\txa_attr"]
    for kind, full, rec in entries:
        dst = os.path.join(outdir, full)
        if kind == "DIR":
            os.makedirs(dst, exist_ok=True)
            continue
        nsec = (rec["size"] + 2047) // 2048
        raws = [disc.raw(rec["lba"] + i) for i in range(nsec)]
        form2 = any(Disc.is_form2(r) for r in raws) or (
            rec["xa"] is not None and rec["xa"] & 0x3000)
        os.makedirs(os.path.dirname(dst) or outdir, exist_ok=True)
        with open(dst, "wb") as o:
            if form2:
                for r in raws:
                    o.write(r)
                mode = "RAW2352"
            else:
                data = b"".join(r[24:24 + 2048] for r in raws)
                o.write(data[:rec["size"]])
                mode = "FORM1"
        xa = f"0x{rec['xa']:04x}" if rec["xa"] is not None else "-"
        manifest.append(f"{full}\t{rec['lba']}\t{rec['size']}\t{nsec}\t{mode}\t{xa}")
    mpath = os.path.join(os.path.dirname(os.path.abspath(outdir)), "files_manifest.tsv")
    with open(mpath, "w") as m:
        m.write("\n".join(manifest) + "\n")
    print("\n".join(manifest))


if __name__ == "__main__":
    main()
