#!/usr/bin/env python3
"""Count GAME.EXE objects rejected by its screen-edge tests although inside the 16:9 view.

Widescreen step 2 (docs/widescreen.md). Needs the debug-tools build started with
tools/scripted_run.py --debug-server (default port 4370) on a deterministic script, e.g.
tests/input_scripts/match_clock.txt. Samples the newest complete frame from the
runtime's GTE projection ring ("gte_ring_dump") and attributes projections to GAME's
edge-tested draw functions by the guest $ra the ring records:

  players  0x80032F70  RTPT, ra 0x8003305C          x = mid of S0/S1; drawn if -40 <= x <= W+40
  objD     0x80036450  RTPS, ra 0x8003657C          x = S2;          drawn if -40 <= x <= W+40
  pointA   0x80032530  RTPS, ra 0x80032910/80033338 x = S2;          drawn if 0 < x < W, 1 <= y <= 239
  pointB   0x800326CC  RTPS, ra 0x800332EC          same test as pointA; otherwise the edge clamp

W = 512 (GAME's match display width); the 16:9 view is [-M, W + M) with M = 85.
"band_culled" = rejected by the test the build applies but inside the wide view (visible
pop-in); "revealed" = drawn only because the test is widened (the vanilla test rejects it).

--tests widened (default) applies the step-4 cull sites (game.toml [widescreen.cull]) with
the live margin m the runtime reports (gpu_state ws.x_margin; 0 with widescreen off):
players/objD -40-m <= x <= W+40+m; markers -m < x < W+m. Objects the vertical test
rejects (players/objD y < 0, markers outside 1..239) count as "outside". --tests vanilla
is the step-2 measurement (a build without cull sites).

--truth players checks the classification against what the game really did: the
function-entry trace counts the calls 0x80032F70 makes only when it accepts a player
(0x8002D080 from ra 0x80033414), and each sampled frame's predicted drawn + revealed count
is compared with it ("truth_mismatch" frames). Expect a few percent of mismatches with or
without revealed players (extra RTPTs under the same ra, trace window edges); what matters
is that frames with a revealed player match the widened count, not the vanilla one
(step 4: 421 of 455). objD has no usable equivalent: its accepted-path call
(0x8003BB8C from ra 0x80036624) is traced in frames without objD projections, so the
trace's frame attribution does not line up with them.

Sampling, not every frame: the host keeps running (host_pause does not stop a headless
capture run) and the ring holds only ~100 frames. Frames without projections (the 30 fps
lock's second vblank) are recorded with n = 0.

usage: python3 tools/ws_bandcull.py FIRST LAST OUT.json [--port N] [--margin M]
                                    [--tests widened|vanilla] [--truth players]
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dbgtrace as dt  # noqa: E402

W = 512
RTPS, RTPT = 0x01, 0x30  # low 6 bits of the GTE command (the ring stores it masked)
KINDS = (
    ("players", RTPT, (0x8003305C,)),
    ("objD", RTPS, (0x8003657C,)),
    ("pointA", RTPS, (0x80032910, 0x80033338)),
    ("pointB", RTPS, (0x800332EC,)),
)


# Accepted-path call per kind: (function, return address of its jal).
TRUTH = {"players": (0x8002D080, 0x80033414)}


def x_passes(kind, x, m):
    """The game's screen-X test with both bounds moved out by m (m = 0: vanilla)."""
    if kind in ("players", "objD"):
        return -40 - m <= x <= W + 40 + m
    return -m < x < W + m


def y_passes(kind, y):
    """The game's vertical test; widescreen does not change it."""
    return y >= 0 if kind in ("players", "objD") else 1 <= y <= 239


def classify(kind, x, y, margin, m):
    if not y_passes(kind, y):
        return "outside"  # above/below the screen: not a side-band pop-in
    if x_passes(kind, x, m):
        return "drawn" if x_passes(kind, x, 0) else "revealed"
    return "band_culled" if -margin <= x < W + margin else "outside"


def truth_counts(port, func, ra):
    """Accepted-path calls per frame, from the newest entries of the function trace."""
    ents = dt.q("fn_entry_tail", port, count=4096).get("entries", [])
    counts = {}
    for e in ents:
        if int(e["func"], 16) == func and int(e["ra"], 16) == ra:
            counts[e["frame"]] = counts.get(e["frame"], 0) + 1
    return counts


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("first", type=int)
    ap.add_argument("last", type=int)
    ap.add_argument("out")
    ap.add_argument("--port", type=int, default=4370)
    ap.add_argument("--margin", type=int, default=85, help="wide-view margin per side")
    ap.add_argument("--tests", choices=("widened", "vanilla"), default="widened",
                    help="edge tests the build applies (default: step-4 cull sites)")
    ap.add_argument("--truth", choices=sorted(TRUTH),
                    help="check the classification against accepted-path calls")
    a = ap.parse_args()

    dt.wait_server(a.port)
    if a.truth:
        func, _ = TRUTH[a.truth]
        dt.q("fn_filter", a.port, lo="0x%08X" % func, hi="0x%08X" % (func + 4))
    dt.wait_frame(a.port, a.first)
    m = dt.q("gpu_state", a.port).get("ws", {}).get("x_margin", 0) if a.tests == "widened" else 0
    print("tests %s, cull margin m = %d, view margin %d" % (a.tests, m, a.margin))
    result = {}
    try:
        while True:
            cur = dt.q("frame", a.port)
            f = cur.get("frame", cur.get("frame_count", 0)) - 1
            if f > a.last:
                break
            if f in result:
                continue
            ents = dt.q("gte_ring_dump", a.port, count=4096, newest=0, frame=f).get("entries", [])
            rec = {"n": len(ents)}
            for kind, cmd, ras in KINDS:
                hits = []
                for e in ents:
                    if (int(e["cmd"], 16) & 0x3F) != cmd or int(e["ra"], 16) not in ras:
                        continue
                    if kind == "players":
                        x = (e["S0"][0] + e["S1"][0]) // 2
                        y = (e["S0"][1] + e["S1"][1]) // 2
                    else:
                        x, y = e["S2"]
                    hits.append((x, y, classify(kind, x, y, a.margin, m)))
                rec[kind] = hits
            if a.truth:
                rec["truth"] = truth_counts(a.port, *TRUTH[a.truth])
            result[f] = rec
    except OSError as exc:
        print("runtime gone:", exc, file=sys.stderr)

    Path(a.out).write_text(json.dumps(result), encoding="utf-8")
    totals = {}
    for rec in result.values():
        for kind, _, _ in KINDS:
            for _, _, c in rec[kind]:
                totals.setdefault(kind, {}).setdefault(c, 0)
                totals[kind][c] += 1
    print("frames sampled %d (with projections %d)" %
          (len(result), sum(1 for r in result.values() if r["n"])))
    print(json.dumps(totals, indent=1, sort_keys=True))
    if a.truth:
        # The trace's frame counter may be offset from the GTE ring's: report the
        # mismatches at the offset that fits best, and that offset.
        best = None
        for off in (-2, -1, 0, 1, 2):
            checked = bad = 0
            for f, rec in result.items():
                if not rec["n"]:
                    continue
                truth = {int(k): v for k, v in rec["truth"].items()}
                if f + off not in truth and not any(t > f + off for t in truth):
                    continue  # that frame is not in the trace window yet
                pred = sum(1 for _, _, c in rec[a.truth] if c in ("drawn", "revealed"))
                checked += 1
                bad += pred != truth.get(f + off, 0)
            if checked and (best is None or bad < best[2]):
                best = (off, checked, bad)
        if best:
            print("truth (%s): frame offset %+d, %d frames checked, %d truth_mismatch"
                  % (a.truth, best[0], best[1], best[2]))
        else:
            print("truth (%s): no frame could be checked" % a.truth)


if __name__ == "__main__":
    main()
