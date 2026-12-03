#!/usr/bin/env python3
"""Reference measurement of the DBZ match clock in DuckStation, over its GDB server.

Measures the same quantities as `tools/dbgtrace.py frames` does on our runtime, but in
an independent emulator, so the two timing models can be compared on the same scene:

  per frame (one hit of GAME's DrawSync callback 0x80031360):
    vbl    GAME's vblank counter (word at gp+0x20 = 0x8007BE14, +1 per VSync callback)
    T      match clock in logic ticks (0x800AF9A0, 60 per clock second, -1 per tick)
    clock  match clock in seconds (0x8007CBB4)
    meter  GAME's draw-time meter (gp+0x10A4 = 0x8007CE98): GetRCnt(1)/2 at draw end,
           i.e. half-scanlines from GsClearVcount to the DrawSync callback (GPU time)
  per frame (one hit of the DrawSync(0) call in the match loop, optional --cpu-pc):
    the same vbl, to split a frame into CPU part and GPU wait.

Setup (DuckStation, portable): settings.ini [Debug] EnableGDBServer = true,
GDBServerPort = 2345; a pad 1 key bound to Cross (default here: X). Connecting a GDB
client pauses DuckStation, disconnecting resumes it.

Phases:
  1. navigate: every --press-every seconds, peek (connect, read, disconnect) and, until
     a match is running, press Cross in the DuckStation window (Windows only, through
     PowerShell keybd_event). TUSSLE / 1UP vs CPU / default weapons are all first items.
  2. measure: breakpoint on the DrawSync callback, read the words above at each hit,
     for --frames frames, then write JSON (--out) and print a summary.

Run with a Windows Python (e.g. MSYS2's) while DuckStation runs the game:
  python tools/ds_refclock.py --out ds-frames.json
"""
import argparse
import json
import socket
import subprocess
import sys
import threading
import time

VBL = 0x8007BE14
T_ADDR = 0x800AF9A0
CLOCK = 0x8007CBB4
METER = 0x8007CE98
GAME_SIG = (0x800241C8, 0x8F820020)  # GAME.EXE VSync callback first word
DRAWSYNC_CB = 0x80031360
SPLIT_CALL = 0x80022994  # frame routine: jal DrawSync(0)  (CPU part of the frame done)
SPLIT_SWAP = 0x800229A0  # frame routine: jal PutDispEnv   (GPU done, swap)

PRESS_PS1 = r"""
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class K {
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  [DllImport("user32.dll")] public static extern uint MapVirtualKey(uint code, uint type);
}
"@
$p = Get-Process | Where-Object { $_.ProcessName -like 'duckstation*' } | Select-Object -First 1
if (-not $p) { Write-Output 'no-process'; exit 1 }
$w = New-Object -ComObject WScript.Shell
if (-not $w.AppActivate($p.Id)) { Write-Output 'activate-failed'; exit 1 }
Start-Sleep -Milliseconds 300
$vk = [byte]VKCODE
$sc = [byte][K]::MapVirtualKey([uint32]$vk, 0)
[K]::keybd_event($vk, $sc, 0, [UIntPtr]::Zero)
Start-Sleep -Milliseconds 150
[K]::keybd_event($vk, $sc, 2, [UIntPtr]::Zero)
Write-Output 'pressed'
"""


class Gdb:
    def __init__(self, port, host="127.0.0.1"):
        self.s = socket.create_connection((host, port), timeout=30)
        self.buf = b""

    def close(self):
        self.s.close()

    def _recv_packet(self, timeout=30):
        self.s.settimeout(timeout)
        while True:
            # drop acks
            while self.buf[:1] in (b"+", b"-"):
                self.buf = self.buf[1:]
            start = self.buf.find(b"$")
            if start >= 0:
                end = self.buf.find(b"#", start)
                if end >= 0 and len(self.buf) >= end + 3:
                    data = self.buf[start + 1:end]
                    self.buf = self.buf[end + 3:]
                    self.s.sendall(b"+")
                    return data.decode("ascii", "replace")
            chunk = self.s.recv(65536)
            if not chunk:
                raise ConnectionError("gdb server closed the connection")
            self.buf += chunk

    def send(self, data):
        cs = sum(data.encode("ascii")) & 0xFF
        self.s.sendall(b"$%s#%02x" % (data.encode("ascii"), cs))

    def cmd(self, data, timeout=30):
        self.send(data)
        return self._recv_packet(timeout)

    def read32(self, addr):
        r = self.cmd("m%x,4" % addr)
        if len(r) != 8:
            raise RuntimeError("read 0x%08X failed: %r" % (addr, r))
        return int.from_bytes(bytes.fromhex(r), "little")

    def wait_stop(self, timeout):
        return self._recv_packet(timeout)


def peek(port):
    g = Gdb(port)
    try:
        g.cmd("?")
        sig = g.read32(GAME_SIG[0])
        return dict(game=(sig == GAME_SIG[1]), T=g.read32(T_ADDR), clock=g.read32(CLOCK),
                    vbl=g.read32(VBL))
    finally:
        g.close()


def press(vk):
    script = PRESS_PS1.replace("VKCODE", str(vk))
    r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout.strip()


def navigate(port, vk, every, max_seconds, presses=True):
    deadline = time.time() + max_seconds
    first_T = None
    while time.time() < deadline:
        st = peek(port)
        print("peek", st, flush=True)
        if st["game"] and 0 < st["T"] <= 3600:
            if first_T is None:
                first_T = st["T"]
            elif st["T"] < first_T:
                return st  # clock is counting down: match running
        else:
            first_T = None
        if presses and not (st["game"] and first_T is not None and first_T < 3600):
            print("press", press(vk), flush=True)
        time.sleep(every)
    raise TimeoutError("no running match within %d s" % max_seconds)


def navigate_to_game(port, vk, every, max_seconds):
    """Press Cross until GAME.EXE is loaded (do not wait for the kickoff)."""
    deadline = time.time() + max_seconds
    while time.time() < deadline:
        st = peek(port)
        print("peek", st, flush=True)
        if st["game"]:
            return st
        print("press", press(vk), flush=True)
        time.sleep(every)
    raise TimeoutError("GAME.EXE not loaded within %d s" % max_seconds)


def measure(port, frames, extra_pcs=(), kickoff_vk=None, kickoff_every=3.0, events=None):
    """kickoff_vk: keep pressing that key (background thread) until the clock first
    ticks, so recording starts before the kickoff (match_clock.txt equivalent)."""
    g = Gdb(port)
    out = []
    ticking = threading.Event()
    if kickoff_vk is not None:
        def presser():
            while not ticking.wait(kickoff_every):
                print("kickoff press", press(kickoff_vk), flush=True)
        threading.Thread(target=presser, daemon=True).start()
    else:
        ticking.set()
    try:
        g.cmd("?")
        if g.cmd("Z0,%x,4" % DRAWSYNC_CB) != "OK":
            raise RuntimeError("could not set the DrawSync callback breakpoint")
        for xp in extra_pcs:
            if g.cmd("Z0,%x,4" % xp) != "OK":
                raise RuntimeError("could not set the breakpoint at 0x%08X" % xp)
        while len(out) < frames:
            g.send("c")
            stop = g.wait_stop(60)
            if not stop.startswith(("S", "T")):
                raise RuntimeError("unexpected stop reply %r" % stop)
            # DuckStation answers a breakpoint with a bare "S05": read the pc (reg 0x25)
            pc = int.from_bytes(bytes.fromhex(g.cmd("p25")), "little")
            rec = dict(pc=pc, vbl=g.read32(VBL))
            if pc == DRAWSYNC_CB:
                rec.update(T=g.read32(T_ADDR), clock=g.read32(CLOCK), meter=g.read32(METER))
                out.append(rec)
                if not ticking.is_set() and 0 < rec["T"] < 3600:
                    ticking.set()
            if events is not None:
                events.append((pc, rec["vbl"]))
        g.cmd("z0,%x,4" % DRAWSYNC_CB)
        for xp in extra_pcs:
            g.cmd("z0,%x,4" % xp)
    finally:
        ticking.set()
        g.close()
    return out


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


def summarize(frames):
    """Clock rate from clock-second steps. The DrawSync callback fires twice per frame,
    so per-callback deltas are half-frames; frame periods come from --split."""
    steps = clock_steps([(f["vbl"], f["T"]) for f in frames])
    out = dict(clock_steps=steps)
    if steps:
        out["vblanks_per_clock_second"] = round(sum(steps) / len(steps), 1)
    return out


def split_summary(events, frames):
    """Mean CPU part (swap -> DrawSync call) and GPU wait (call -> swap), in vblanks,
    over frames whose clock ran. Quantized to whole vblanks per sample, unbiased on
    average because the phase against vblank varies from frame to frame."""
    live = set()
    for a, b in zip(frames, frames[1:]):
        if 0 < a["T"] - b["T"] <= 4:
            live.update(range(a["vbl"], b["vbl"] + 1))
    cpu, wait = [], []
    last_swap = last_call = None
    for pc, vbl in events:
        if pc == SPLIT_CALL:
            last_call = vbl
        elif pc == SPLIT_SWAP and last_call is not None:
            if last_swap is not None and last_swap in live and vbl in live and vbl - last_swap <= 6:
                cpu.append(last_call - last_swap)
                wait.append(vbl - last_call)
            last_swap = vbl
    if not cpu:
        return dict(split_frames=0)
    return dict(split_frames=len(cpu), mean_frame_vblanks=round((sum(cpu) + sum(wait)) / len(cpu), 3),
                mean_cpu_vblanks=round(sum(cpu) / len(cpu), 3),
                mean_gpu_wait_vblanks=round(sum(wait) / len(wait), 3))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=2345)
    ap.add_argument("--frames", type=int, default=1500)
    ap.add_argument("--vk", type=lambda s: int(s, 0), default=0x58, help="key bound to Cross (VK code)")
    ap.add_argument("--press-every", type=float, default=2.5)
    ap.add_argument("--max-seconds", type=int, default=400)
    ap.add_argument("--split", action="store_true",
                    help="also log the vblank counter at the frame routine's DrawSync(0) call "
                         "(0x80022994, CPU work done) and PutDispEnv call (0x800229A0, GPU done)")
    ap.add_argument("--skip-navigate", action="store_true")
    ap.add_argument("--from-kickoff", action="store_true",
                    help="press Cross until GAME loads, then record while pressing it until "
                         "the clock first ticks (same input as match_clock.txt)")
    ap.add_argument("--no-press", action="store_true",
                    help="only wait for a running match (e.g. the attract demo), never press")
    ap.add_argument("--settle", type=float, default=2.0, help="seconds to wait after kickoff")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    pcs = (SPLIT_CALL, SPLIT_SWAP) if a.split else ()
    events = []
    if a.from_kickoff:
        navigate_to_game(a.port, a.vk, a.press_every, a.max_seconds)
        frames = measure(a.port, a.frames, pcs, kickoff_vk=a.vk, events=events)
    else:
        if not a.skip_navigate:
            navigate(a.port, a.vk, a.press_every, a.max_seconds, presses=not a.no_press)
            time.sleep(a.settle)
        frames = measure(a.port, a.frames, pcs, events=events)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(dict(frames=frames, events=events), f)
    summary = summarize(frames)
    if a.split:
        summary.update(split_summary(events, frames))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    sys.exit(main())
