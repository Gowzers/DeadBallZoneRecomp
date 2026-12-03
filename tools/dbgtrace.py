#!/usr/bin/env python3
"""Trace a running debug-tools build of the runtime over its TCP debug server.

The runtime must be built with -DPSX_DEBUG_TOOLS=ON (e.g. build-dbg/) and started
through tools/scripted_run.py --debug-server with an input script: fresh blank memory
cards (never saves/), PSX_OVERLAY_AUTOCOMPILE_OFF=1, capture mode, so frame numbers are
guest vblanks and runs are reproducible.

Subcommands (frame numbers are guest frames; A = arm, B = dump):
  wtrace A B OUT LO:HI[:NAME] ...   RAM-write trace of each range (PC, $ra, frame)
  fntrace A B OUT ADDR ...          call trace of each function entry ($ra, a0, frame)
  clock A B                         DBZ match clock: guest vblanks per clock second
                                    (clock seconds live in the word at 0x8007CBB4;
                                    real time = 60)
  frames A B OUT                    DBZ per-frame timing, same summary as
                                    tools/ds_refclock.py gives for DuckStation:
                                    clock rate, draw-time meter; --split adds the
                                    frame period, CPU part and GPU wait
  fingerprint END OUT               per-frame write fingerprints (frame_fingerprint:
                                    guest cycles, RAM / scratchpad / MMIO write hashes)
                                    for frames 0..END; compare two runs with
                                    tools/parity_diff.py fingerprint
  replay A B OUT                    DBZ goal replay pacing, same summary as
                                    tools/ds_replay_pace.py gives for DuckStation:
                                    sponsor-card length (vblanks) and replay steps
                                    per vblank for each camera angle
  record F OUT                      ordered log of frame F's RAM writes and MMIO reads /
                                    writes (record_frame); must be started before F;
                                    compare with tools/parity_diff.py record.
                                    Fingerprint entry N holds the writes made during
                                    frame N-1: record N-1 (parity_diff prints it)
Each command ends the runtime with "quit" when done.

Example (from the repo root, runtime started in the background first):
  python3 tools/scripted_run.py --exe build-dbg/Dead_Ball_Zone --debug-server \
      --script tests/input_scripts/match_clock.txt -- --exit-at-frame 20000 &
  python3 tools/dbgtrace.py clock 7500 8400
"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "psxrecomp" / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import debug_client  # noqa: E402

CLOCK_ADDR = 0x8007CBB4  # DBZ GAME.EXE: match clock, seconds (word)
T_ADDR = 0x800AF9A0      # match clock in logic ticks (60 per second, -1 per tick)
METER_ADDR = 0x8007CE98  # gp+0x10A4: GetRCnt(1)/2 stored by the DrawSync callback
DRAWSYNC_FN = 0x8005E9B0     # libgpu DrawSync
PUTDISPENV_FN = 0x8005F1E0   # libgpu PutDispEnv
FRAME_CALL_RA = (0x8002299C,  # $ra of the frame routine's DrawSync(0) call
                 0x8005C098)  # ... made from the 30 fps lock stub (game.toml code_patch)
FRAME_SWAP_RA = 0x800229A8   # $ra of its PutDispEnv call


def q(cmd, port, timeout=120.0, **kw):
    return debug_client.query("127.0.0.1", port, dict(cmd=cmd, **kw), timeout=timeout)


def wait_server(port, seconds=300.0):
    # The Windows debug server can take a while to start listening.
    deadline = time.time() + seconds
    while True:
        try:
            return q("ping", port, timeout=5.0)
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.2)


def wait_frame(port, frame):
    while True:
        r = q("frame", port)
        if r.get("frame", r.get("frame_count", 0)) >= frame:
            return
        time.sleep(0.02)


def do_wtrace(port, arm, dump, ranges):
    wait_frame(port, arm)
    q("wtrace_disarm_all", port)
    q("wtrace_clear", port)
    for lo, hi, _ in ranges:
        q("wtrace_arm", port, lo=lo, hi=hi)
    wait_frame(port, dump)
    out = {}
    for lo, hi, name in ranges:
        out[name] = q("wtrace_dump", port, addr_lo=lo, addr_hi=hi, count=20000).get("entries", [])
    return out


def do_fingerprint(port, end):
    wait_frame(port, end)
    rows = []
    for lo in range(0, end + 1, 1024):
        r = q("frame_fingerprint", port, count=1024, frame_lo=lo, frame_hi=min(lo + 1023, end))
        rows += r.get("entries", [])
    return rows


def do_record(port, frame):
    r = q("record_frame", port, frame=frame)
    if r.get("cur_frame", 0) >= frame:
        raise SystemExit("record: frame %d already reached (now %d); start earlier"
                         % (frame, r["cur_frame"]))
    wait_frame(port, frame + 2)
    rows, off = [], 0
    while True:
        r = q("record_frame_dump", port, offset=off, count=4000)
        rows += r.get("entries", [])
        if r.get("overflow"):
            print("record: WARNING: %d accesses lost (recorder full)" % r["overflow"])
        off += 4000
        if off >= r.get("total", 0):
            return rows


def clock_steps(points):
    """points: (vblank, T) in time order. Clock second = (T + 30) // 60, as GAME shows
    it. Returns vblanks per one-second step for consecutive steps of <= 75 vblanks
    (longer ones contain a stopped clock), without the first, partial step."""
    steps, last = [], None
    for v, t in points:
        sec = (t + 30) // 60
        if last is not None and sec == last[0] - 1:
            steps.append(v - last[1])
        if last is None or sec != last[0]:
            last = (sec, v)
    return [s for s in steps[1:] if s <= 75]


def frames_summary(meter, ticks):
    """Clock rate from clock-second steps (GAME's DrawSync callback, which writes the
    meter, fires twice per frame, so per-callback deltas are half-frames)."""
    pts = [(e["frame"], int(e["new"], 16)) for e in sorted(ticks, key=lambda e: e.get("seq", 0))]
    steps = clock_steps(pts)
    out = dict(clock_steps=steps)
    if steps:
        out["vblanks_per_clock_second"] = round(sum(steps) / len(steps), 1)
    return out


def split_summary(calls, ticks):
    """Same as tools/ds_refclock.py split_summary: swap -> DrawSync call = CPU part,
    call -> swap = GPU wait, over frames whose clock ran (a T write in the frame)."""
    tick_frames = sorted(e["frame"] for e in ticks)
    import bisect

    def live(f0, f1):
        i = bisect.bisect_right(tick_frames, f0)
        return i < len(tick_frames) and tick_frames[i] <= f1
    cpu, wait = [], []
    last_swap = last_call = None
    for e in sorted(calls, key=lambda e: e.get("seq", 0)):
        ra = int(str(e.get("ra")), 16) if isinstance(e.get("ra"), str) else e.get("ra")
        f = e["frame"]
        if ra in FRAME_CALL_RA:
            last_call = f
        elif ra == FRAME_SWAP_RA and last_call is not None:
            if last_swap is not None and f - last_swap <= 6 and live(last_swap, f):
                cpu.append(last_call - last_swap)
                wait.append(f - last_call)
            last_swap = f
    if not cpu:
        return dict(split_frames=0)
    return dict(split_frames=len(cpu), mean_frame_vblanks=round((sum(cpu) + sum(wait)) / len(cpu), 3),
                mean_cpu_vblanks=round(sum(cpu) / len(cpu), 3),
                mean_gpu_wait_vblanks=round(sum(wait) / len(wait), 3))


REPLAY_PCS = {  # same stores as tools/ds_replay_pace.py breaks on
    0x8003E47C: "replay_on", 0x8003E6C4: "replay_off",
    0x80030838: "inter_on", 0x80030ACC: "inter_off",
    0x8003E9FC: "step",
}


def replay_events(res):
    """wtrace dump -> (name, frame, angle) events in write order, for
    ds_replay_pace.summarize. Only the listed stores count: the replay position is
    written twice per step (0x8003E9F8 and 0x8003E9FC)."""
    rows = []
    for k in ("pos", "replay", "inter", "angle"):
        for e in res[k]:
            rows.append((e.get("seq", 0), k, e))
    rows.sort(key=lambda r: r[0])
    angle, ev = 0, []
    for _, k, e in rows:
        if k == "angle":
            angle = int(e["new"], 16) & 0xFFFF
            continue
        name = REPLAY_PCS.get(int(str(e.get("pc")), 16))
        if name:
            ev.append((name, e["frame"], angle))
    return ev


def parse_ranges(specs):
    ranges = []
    for s in specs:
        parts = s.split(":")
        ranges.append((parts[0], parts[1], parts[2] if len(parts) > 2 else parts[0]))
    return ranges


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=4370)
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("wtrace")
    w.add_argument("arm", type=int); w.add_argument("dump", type=int); w.add_argument("out")
    w.add_argument("ranges", nargs="+")
    f = sub.add_parser("fntrace")
    f.add_argument("arm", type=int); f.add_argument("dump", type=int); f.add_argument("out")
    f.add_argument("targets", nargs="+")
    fr = sub.add_parser("frames")
    fr.add_argument("arm", type=int); fr.add_argument("dump", type=int); fr.add_argument("out")
    fr.add_argument("--split", action="store_true",
                    help="also trace DrawSync/PutDispEnv calls from the frame routine: mean "
                         "CPU part and GPU wait per frame, in vblanks")
    fp = sub.add_parser("fingerprint")
    fp.add_argument("end", type=int); fp.add_argument("out")
    rp = sub.add_parser("replay")
    rp.add_argument("arm", type=int); rp.add_argument("dump", type=int); rp.add_argument("out")
    rc = sub.add_parser("record")
    rc.add_argument("frame", type=int); rc.add_argument("out")
    c = sub.add_parser("clock")
    c.add_argument("arm", type=int); c.add_argument("dump", type=int)
    a = ap.parse_args()

    wait_server(a.port)
    try:
        if a.cmd == "wtrace":
            res = do_wtrace(a.port, a.arm, a.dump, parse_ranges(a.ranges))
            Path(a.out).write_text(json.dumps(res), encoding="utf-8")
            print({k: len(v) for k, v in res.items()})
        elif a.cmd == "fntrace":
            wait_frame(a.port, a.arm)
            q("fntrace_clear", a.port)
            for t in a.targets:
                q("fntrace_arm", a.port, target=t)
            wait_frame(a.port, a.dump)
            res = q("fntrace_dump", a.port, count=4000)
            Path(a.out).write_text(json.dumps(res), encoding="utf-8")
            print("entries", len(res.get("entries", [])), "total", res.get("total"))
        elif a.cmd in ("fingerprint", "record"):
            rows = do_fingerprint(a.port, a.end) if a.cmd == "fingerprint" else do_record(a.port, a.frame)
            Path(a.out).write_text(json.dumps(rows), encoding="utf-8")
            print(a.cmd, "entries", len(rows))
        elif a.cmd == "replay":
            from ds_replay_pace import summarize as replay_summary
            rng = [("0x8007C1F8", "0x8007C1FA", "pos"), ("0x800AFA1A", "0x800AFA1C", "replay"),
                   ("0x8007CC98", "0x8007CC9A", "inter"), ("0x8007CB68", "0x8007CB6A", "angle")]
            res = do_wtrace(a.port, a.arm, a.dump, rng)
            ev = replay_events(res)
            Path(a.out).write_text(json.dumps(ev), encoding="utf-8")
            for e in ev:
                if e[0] != "step":
                    print(e)
            print(json.dumps(replay_summary(ev), indent=1))
        elif a.cmd == "frames":
            rng = [("0x%08X" % METER_ADDR, "0x%08X" % (METER_ADDR + 4), "meter"),
                   ("0x%08X" % T_ADDR, "0x%08X" % (T_ADDR + 4), "T")]
            if a.split:
                wait_frame(a.port, a.arm)
                q("fntrace_clear", a.port)
                for t in (DRAWSYNC_FN, PUTDISPENV_FN):
                    q("fntrace_arm", a.port, target="0x%08X" % t)
            res = do_wtrace(a.port, a.arm, a.dump, rng)
            summary = frames_summary(res["meter"], res["T"])
            if a.split:
                res["calls"] = q("fntrace_dump", a.port, count=20000).get("entries", [])
                summary.update(split_summary(res["calls"], res["T"]))
            Path(a.out).write_text(json.dumps(res), encoding="utf-8")
            print(json.dumps(summary, indent=1))
        else:
            lo = "0x%08X" % CLOCK_ADDR
            hi = "0x%08X" % (CLOCK_ADDR + 4)
            es = do_wtrace(a.port, a.arm, a.dump, [(lo, hi, "clock")])["clock"]
            pts = [(e["frame"], int(e["new"], 16)) for e in es]
            print("clock writes (frame, seconds):", pts)
            steps = [b[0] - a_[0] for a_, b in zip(pts, pts[1:]) if a_[1] - b[1] == 1]
            if steps:
                # Only consecutive one-second steps; gaps over 75 vblanks contain
                # a stopped clock (dead ball), not live play.
                live = [s for s in steps if s <= 75]
                if live:
                    print("vblanks per clock second: %s  mean %.1f  (real time = 60)"
                          % (live, sum(live) / len(live)))
    finally:
        try:
            q("quit", a.port, timeout=5.0)
        except OSError:
            pass


if __name__ == "__main__":
    main()
