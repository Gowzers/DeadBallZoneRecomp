#!/usr/bin/env python3
"""Compare two runs of the same scripted input (e.g. Linux vs Windows, two builds).

Inputs come from tools/dbgtrace.py on each run (fresh blank cards via
tools/scripted_run.py, debug-tools build):

  parity_diff.py fingerprint A.json B.json   first frame where the runs part
  parity_diff.py record A.json B.json        first differing access in a recorded frame

fingerprint: compares the judge columns (cyc = guest cycles, wc/ws = main-RAM write
count / order-independent sum, mmio/mc = device-register writes, sp/sc = scratchpad
writes, qc = writes FMV-quiet kept out). Columns are cumulative, so the first differing
frame is where the runs part. A difference in one frame only (wc off by a few writes,
equal again on the next frame) is a device write straddling the snapshot, not a fork.
The locator columns (wr, pc) are reported too but can differ with identical state.
Fingerprint entry N holds the writes made while the frame counter was N - 1, so the
frame to record is printed as N - 1.

record: walks both ordered logs (kind, addr, val, pc, cyc) and prints the first
differences with the accesses just before them.

Exit status 0 = identical, 1 = different, 2 = bad input.
"""
import argparse
import json
import sys
from pathlib import Path

JUDGE = ["cyc", "wc", "ws", "mmio", "mc", "sp", "sc", "qc"]
LOCATOR = ["wr", "pc"]


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def cmp_fingerprint(a_rows, b_rows, show):
    a = {r["frame"]: r for r in a_rows}
    b = {r["frame"]: r for r in b_rows}
    common = sorted(set(a) & set(b))
    print("frames: A %d, B %d, common %d (%s..%s)" % (len(a), len(b), len(common),
          common[0] if common else "-", common[-1] if common else "-"))
    if set(a) != set(b):
        print("frames only in A: %s, only in B: %s"
              % (sorted(set(a) - set(b))[:10], sorted(set(b) - set(a))[:10]))
    first = {}
    straddles = 0
    for i, f in enumerate(common):
        diff = [k for k in JUDGE if a[f][k] != b[f][k]]
        if diff and i + 1 < len(common):
            n = common[i + 1]
            if not [k for k in JUDGE if k not in ("wc", "ws") and a[f][k] != b[f][k]] \
                    and all(a[n][k] == b[n][k] for k in JUDGE):
                straddles += 1
                continue
        for k in diff:
            first.setdefault(k, f)
    loc = {k: next((f for f in common if a[f][k] != b[f][k]), None) for k in LOCATOR}
    if straddles:
        print("one-frame straddles ignored: %d" % straddles)
    if not first:
        print("judge columns identical at every common frame")
        print("locator columns: %s" % ", ".join("%s first differs at %s" % (k, v)
                                                for k, v in loc.items()))
        return 0
    f0 = min(first.values())
    print("FIRST DIVERGENCE: fingerprint frame %d (columns: %s)"
          % (f0, ", ".join(k for k in JUDGE if first.get(k) == f0)))
    print("first frame per column: %s" % ", ".join("%s %d" % (k, first[k])
                                                   for k in JUDGE if k in first))
    print("record it with: dbgtrace.py record %d OUT (on both runs)" % (f0 - 1))
    for f in [x for x in common if x >= f0][:show]:
        print("  %d  wc %+d  %s" % (f, a[f]["wc"] - b[f]["wc"],
              " ".join(k for k in JUDGE if a[f][k] != b[f][k])))
    return 1


def cmp_record(a, b, show, context):
    key = lambda e: (e["kind"], e["addr"], e["val"], e["pc"], e["cyc"])
    print("accesses: A %d, B %d" % (len(a), len(b)))
    diffs = [i for i in range(min(len(a), len(b))) if key(a[i]) != key(b[i])]
    if not diffs and len(a) == len(b):
        print("identical")
        return 0
    i0 = diffs[0] if diffs else min(len(a), len(b))
    fmt = lambda e: "%-5s %s val %s pc %s ra %s cyc %d" % (
        e["kind"], e["addr"], e["val"], e["pc"], e["ra"], e["cyc"])
    print("FIRST DIFFERENCE at access %d (%d differing in the common part)" % (i0, len(diffs)))
    for i in range(max(0, i0 - context), i0):
        print("   %6d  %s" % (i, fmt(a[i])))
    for i in diffs[:show] if diffs else []:
        print("A  %6d  %s" % (i, fmt(a[i])))
        print("B  %6d  %s" % (i, fmt(b[i])))
    if len(a) != len(b):
        print("logs differ in length from access %d" % min(len(a), len(b)))
    return 1


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("kind", choices=["fingerprint", "record"])
    ap.add_argument("a"); ap.add_argument("b")
    ap.add_argument("--show", type=int, default=12, help="differences to print")
    ap.add_argument("--context", type=int, default=6,
                    help="record: equal accesses to print before the first difference")
    args = ap.parse_args()
    try:
        a, b = load(args.a), load(args.b)
    except (OSError, ValueError) as e:
        print("parity_diff: %s" % e, file=sys.stderr)
        return 2
    if args.kind == "fingerprint":
        return cmp_fingerprint(a, b, args.show)
    return cmp_record(a, b, args.show, args.context)


if __name__ == "__main__":
    sys.exit(main())
