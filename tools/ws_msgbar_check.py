#!/usr/bin/env python3
"""Regression check: GAME's bottom message bar stays one unit (bar, text, ball).

The replay bar (red bar, blinking "R", "SCORED :" + scorer name, ball icon at the
right end) and the attract demo's "DEMO MODE" bar draw their pieces in the match HUD
packet windows that the widescreen and compact-HUD plugins tag. A piece that is
anchored to a wide edge or raised with the top HUD leaves the bar
(docs/widescreen.md). This check captures the bar and measures, at
854x480, whether the ball and the text sit at their canonical places inside it. The
canonical 4:3 area is centred at both aspects (columns 107-746), so the same boxes
apply with widescreen on or off and with the compact HUD on or off.

Modes (each run goes through tools/scripted_run.py: fresh blank cards, no saves/):

  replay (default)  tests/input_scripts/match_clock.txt on a debug-tools build
                    (--debug-server). GAME prints the scorer only for a goal by a
                    human team, and the scripted goal is the CPU team's, so the check
                    marks the scoring team human (config +0xBD8 = 0) for the frames
                    around the goal and restores it right after (the scorer index is
                    latched at the goal). This changes the test run's game state only;
                    the build under test is not modified. Then it captures the replay.
  demo              tests/input_scripts/demo_clock.txt (any build): the DEMO MODE bar
                    and the quarter-break screen's bar (frames 7600-9500), ball only.
                    (After 9500 GAME unloads: its bar says "Loading - please wait".)

Checks per frame that shows the bar (red strip at row 436):
  ball  gold pixels in the canonical ball box (guest x 409-447) and none where a
        right-edge anchor would put it;
  text  (replay) "SCORED :" and the name: white glyph pixels in their box from
        guest x 90 inside the bar (at least TEXT_MIN).

Exit status 0 = pass, 1 = a check failed, 2 = the run itself failed (no goal in the
poke window, too few bar frames, runtime error).

Examples (repo root):
  python3 tools/ws_msgbar_check.py --exe build-dbg/Dead_Ball_Zone
  python3 tools/ws_msgbar_check.py --exe build-release/Dead_Ball_Zone --mode demo
"""
import argparse
import pathlib
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "psxrecomp" / "tools"))

SCORER_ADDR = 0x8007C1DC     # s16 scorer index, -1 = none (set at the goal, 0x80046EA0)
CONFIG_ADDR = 0x8007BE0C     # GAME's config block pointer
TEAM2_HUMAN_OFF = 0xBD8      # config word: 0 = team 2 human (scorer named)

# Goal frames of match_clock.txt on this build (widescreen changes play, section 11).
ARM_WIDE, ARM_43 = 8195, 7930
# Replay capture window after the goal: inside the first camera angle (goal + ~437 to
# + ~786 since the 30 fps lock is off during replays, 2026-12-02; later angles show
# bright arena floor behind the bar's right end, which the ball test can't tell apart).
CAP_FROM, CAP_TO = 450, 770

# Boxes at 854x480 (x = 107 + 1.25 * guest x, y = 2 * guest y).
BAR_ROW, BAR_X = 436, (150, 700)
BALL_BOX = (612, 672, 386, 432)        # guest x 409-447
BALL_ANCHORED = (748, 790, 386, 432)   # right band: where a right-edge anchor puts it
                                       # (x 725-772); pillarbox black at 4:3
TEXT_BOX = (210, 460, 388, 432)        # from guest x 90 (names up to ~16 letters)
# Glyph pixels expected in TEXT_BOX: "SCORED :" + the harness's scorer names give
# 469-560 (players 11 and 13); with glyphs moved to the edges (pre-fix plugins) 259.
# The bar is translucent, so the scene behind it rules out stricter pixel tests.
TEXT_MIN = 400


def load_png(path):
    """Decode the runtime's 8-bit RGB PNGs (any filter)."""
    data = path.read_bytes()
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", chunk[:10])
            if depth != 8 or ctype != 2:
                raise ValueError(f"{path}: not 8-bit RGB")
        elif kind == b"IDAT":
            idat += chunk
        pos += 12 + n
    raw = zlib.decompress(idat)
    stride = 3 * w
    rows, prev = [], bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - 3] if i >= 3 else 0
            b = prev[i]
            c = prev[i - 3] if i >= 3 else 0
            if f == 1: line[i] = (line[i] + a) & 0xFF
            elif f == 2: line[i] = (line[i] + b) & 0xFF
            elif f == 3: line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        rows.append(bytes(line))
        prev = line
    return w, h, rows


def count(rows, box, pred):
    x0, x1, y0, y1 = box
    n = 0
    for y in range(y0, y1):
        r = rows[y]
        for x in range(x0, x1):
            if pred(r[3 * x], r[3 * x + 1], r[3 * x + 2]):
                n += 1
    return n


def gold(r, g, b): return r > 140 and g > 100 and b < 90 and r - b > 90
def white(r, g, b): return min(r, g, b) > 185 and max(r, g, b) - min(r, g, b) < 45


def bar_shown(rows):
    r = rows[BAR_ROW]
    n = sum(1 for x in range(*BAR_X)
            if r[3 * x] > r[3 * x + 1] + 25 and r[3 * x] > r[3 * x + 2] + 25)
    return n / (BAR_X[1] - BAR_X[0]) >= 0.6


def analyse(frames, want_text):
    shown, failed = 0, 0
    for path in frames:
        w, h, rows = load_png(path)
        if (w, h) != (854, 480):
            raise ValueError(f"{path}: {w}x{h}, expected 854x480")
        if not bar_shown(rows):
            continue
        shown += 1
        ball, ball_out = count(rows, BALL_BOX, gold), count(rows, BALL_ANCHORED, gold)
        ok = ball >= 100 and ball_out <= 10
        line = f"{path.stem}: ball {ball} (outside {ball_out})"
        if want_text:
            text = count(rows, TEXT_BOX, white)
            ok = ok and text >= TEXT_MIN
            line += f", text {text}"
        print(line + ("  ok" if ok else "  FAIL"))
        failed += not ok
    return shown, failed


def widescreen_off(exe):
    state = pathlib.Path(exe).resolve().parent / "mods" / "state.toml"
    if not state.exists():
        return False
    text = state.read_text(encoding="utf-8")
    block = text.split('id = "widescreen"', 1)
    return len(block) == 2 and "enabled = false" in block[1].split("[[", 1)[0]


def poke_scorer(port, arm, result):
    import debug_client as dc

    def q(**kw): return dc.query("127.0.0.1", port, kw, timeout=30)

    def rd(addr, n):
        return int.from_bytes(bytes.fromhex(q(cmd="read_ram", addr=hex(addr), len=n)["hex"]), "little")

    def wr(addr, value):
        for i in range(4):
            q(cmd="write_ram", addr=hex(addr + i), val=hex((value >> (8 * i)) & 0xFF))

    flag, old, state = None, None, "wait"
    deadline = time.time() + 900
    while time.time() < deadline:
        try:
            f = q(cmd="frame")["frame"]
        except OSError:
            time.sleep(0.3)
            continue
        if state == "wait" and f >= arm:
            flag = rd(CONFIG_ADDR, 4) + TEAM2_HUMAN_OFF
            old = rd(flag, 4)
            wr(flag, 0)
            state = "armed"
        elif state == "armed":
            scorer = rd(SCORER_ADDR, 2)
            if scorer < 0x8000 or f > arm + 80:
                wr(flag, old)
                result["scorer"] = scorer if scorer < 0x8000 else -1
                result["frame"] = f
                return
        time.sleep(0.005)


def run(args, script, cap_from, cap_every, end, debug):
    out = pathlib.Path(tempfile.mkdtemp(prefix="msgbar_", dir=args.tmp))
    cmd = [sys.executable, str(REPO / "tools" / "scripted_run.py"), "--exe", args.exe,
           "--script", str(REPO / "tests" / "input_scripts" / script)]
    if debug:
        cmd.append("--debug-server")
    cmd += ["--", "--capture-out", str(out), "--capture-from", str(cap_from),
            "--capture-every", str(cap_every), "--capture-size", "854x480",
            "--capture-format", "png", "--exit-at-frame", str(end)]
    log = open(out / "run.log", "w", encoding="utf-8")
    return out, subprocess.Popen(cmd, cwd=REPO, stdout=log, stderr=subprocess.STDOUT)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True)
    ap.add_argument("--mode", choices=("replay", "demo"), default="replay")
    ap.add_argument("--arm", type=int, help="replay: frame to mark the team human "
                    f"(default {ARM_WIDE} widescreen on, {ARM_43} off)")
    ap.add_argument("--port", type=int, default=4370)
    ap.add_argument("--tmp", help="parent directory for the captures (default: system temp)")
    ap.add_argument("--frames", help="only analyse the 854x480 captures in this directory")
    args = ap.parse_args()

    if args.frames:
        shown, failed = analyse(sorted(pathlib.Path(args.frames).glob("frame_*.png")),
                                args.mode == "replay")
        print(f"{shown} bar frames, {failed} failed: {'PASS' if not failed else 'FAIL'}")
        return 1 if failed or not shown else 0

    result = {}
    if args.mode == "replay":
        arm = args.arm or (ARM_43 if widescreen_off(args.exe) else ARM_WIDE)
        out, proc = run(args, "match_clock.txt", arm + CAP_FROM, 20, arm + CAP_TO, True)
        time.sleep(2)
        poker = threading.Thread(target=poke_scorer, args=(args.port, arm, result))
        poker.start()
        poker.join()
    else:
        out, proc = run(args, "demo_clock.txt", 7600, 100, 9500, False)
    proc.wait()
    if proc.returncode != 0:
        print((out / "run.log").read_text(encoding="utf-8", errors="replace")[-2000:])
        print(f"runtime exit {proc.returncode}")
        return 2
    if args.mode == "replay":
        if result.get("scorer", -1) < 0:
            print(f"no goal between frame {arm} and {arm + 80}: re-measure the goal "
                  "frame (wtrace 0x8007C1DC) and pass --arm")
            return 2
        print(f"scorer {result['scorer']} recorded at frame {result['frame']}")
    frames = sorted(out.glob("frame_*.png"))
    shown, failed = analyse(frames, args.mode == "replay")
    print(f"captures in {out}")
    if shown < 5:
        print(f"only {shown} frames show the bar (need 5)")
        return 2
    print(f"{shown} bar frames, {failed} failed: {'PASS' if not failed else 'FAIL'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
