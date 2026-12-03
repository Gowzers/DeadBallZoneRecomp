#!/usr/bin/env python3
"""Reference measurement of GAME's goal replay pacing in DuckStation (GDB server).

Same quantities as `tools/dbgtrace.py replay` gives on our runtime:
  - interstitial (blue wipe + sponsor card): vblanks from GAME setting its flag
    (0x8007CC98 = 1, store at 0x80030838) to clearing it (0x80030ACC);
  - each camera angle of the multi-angle replay: replay steps (the store of the replay
    position gp+0x404 at 0x8003E9FC, one per played-back recorded frame) per vblank.
Vblanks come from GAME's own absolute counter (gp+0xFC0 = 0x8007CDB4, +1 per VSync
callback), so the numbers are guest time, independent of how fast DuckStation runs.

Setup as for tools/ds_refclock.py (DuckStation portable, GDB server on port 2345, a key
bound to pad 1 Cross). The script presses Cross until a match runs (TUSSLE / 1UP / CPU /
default weapons, like match_clock.txt), then stops pressing and waits for the CPU team
to score; the replay plays unskipped. Run with a Windows Python:
  python tools/ds_replay_pace.py --out ds-replay.json
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ds_refclock import Gdb, navigate  # noqa: E402

ABS_VBL = 0x8007CDB4   # gp+0xFC0, +1 per GAME VSync callback, never reset
POS = 0x8007C1F8       # gp+0x404 replay position (s16)
ANGLE = 0x8007CB68     # gp+0xD74 camera angle index (s16)
PCS = {
    0x8003E47C: "replay_on",   # sh 1 -> 0x800AFA1A
    0x8003E6C4: "replay_off",  # sh 0 -> 0x800AFA1A
    0x80030838: "inter_on",    # sh 1 -> 0x8007CC98
    0x80030ACC: "inter_off",   # sh 0 -> 0x8007CC98
    0x8003E9FC: "step",        # sh pos -> gp+0x404 (playback step)
}


def summarize(events):
    """events: (name, abs_vbl, angle). Interstitial lengths and steps/vblank per angle."""
    out = dict(interstitials=[], angles=[])
    on = None
    for name, v, _ in events:
        if name == "inter_on":
            on = v
        elif name == "inter_off" and on is not None:
            out["interstitials"].append(v - on)
            on = None
    seg = None
    for name, v, ang in events + [("end", None, None)]:
        if name == "step" and seg and seg["angle"] == ang:
            seg["last"] = v
            seg["steps"] += 1
            continue
        if seg and seg["steps"] > 1:
            span = seg["last"] - seg["first"]
            out["angles"].append(dict(angle=seg["angle"], steps=seg["steps"] - 1, vblanks=span,
                                      steps_per_vblank=round((seg["steps"] - 1) / span, 3)))
        seg = dict(angle=ang, first=v, last=v, steps=1) if name == "step" else None
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2345)
    ap.add_argument("--vk", type=lambda s: int(s, 0), default=0x58, help="key bound to Cross (VK code)")
    ap.add_argument("--press-every", type=float, default=2.5)
    ap.add_argument("--max-seconds", type=int, default=400)
    ap.add_argument("--replays", type=int, default=1, help="stop after this many replays end")
    ap.add_argument("--skip-navigate", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    if not a.skip_navigate:
        navigate(a.port, a.vk, a.press_every, a.max_seconds)
    g = Gdb(a.port)
    events, ended = [], 0
    try:
        g.cmd("?")
        for pc in PCS:
            if g.cmd("Z0,%x,4" % pc) != "OK":
                raise RuntimeError("could not set the breakpoint at 0x%08X" % pc)
        t0 = time.time()
        while ended < a.replays:
            g.send("c")
            stop = g.wait_stop(600)
            if not stop.startswith(("S", "T")):
                raise RuntimeError("unexpected stop reply %r" % stop)
            pc = int.from_bytes(bytes.fromhex(g.cmd("p25")), "little")
            name = PCS.get(pc, hex(pc))
            ang = g.read32(ANGLE) & 0xFFFF
            ev = (name, g.read32(ABS_VBL), ang)
            events.append(ev)
            if name != "step":
                print("%7.1fs %s" % (time.time() - t0, ev), flush=True)
            if name == "replay_off":
                ended += 1
        for pc in PCS:
            g.cmd("z0,%x,4" % pc)
    finally:
        g.close()
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(events, f)
    print(json.dumps(summarize(events), indent=1))


if __name__ == "__main__":
    sys.exit(main())
