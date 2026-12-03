#!/usr/bin/env python3
"""Start the runtime for an unattended / scripted test run on fresh blank memory cards.

Every test run (input scripts, captures, clock and parity measurements, debug-server
traces) goes through this wrapper, so that no run ever reads or writes the player's
own cards in <repo>/saves/. A save on the card changes what the game loads at boot and
therefore how a match plays out (W5, docs/timing.md).

What it does:
  - creates an empty card directory (a new temporary one by default, removed after the
    run unless --keep-cards) and passes it as --memcard-dir; the runtime formats fresh
    card1.mcd / card2.mcd there. --memcard-dir also moves the game-options file and
    savestates there and overrides any card paths in settings.toml;
  - refuses a --cards directory that is inside <repo>/saves/ or not empty;
  - checks that the runtime reports that directory ("CLI writable-state directory");
  - hashes the files in <repo>/saves/ before and after the run and fails if any changed;
  - refuses to run when the exe's cache/ holds runtime-compiled overlay shards
    (.so / .dll / .dylib): they still load with autocompile off and charge different
    guest time than the interpreter, so the run would not match a build without them
    (W5: Linux release vs Windows). --allow-shard-cache runs anyway with a warning.
    It checks again after the run and warns if shards appeared (e.g. --autocompile);
  - sets PSX_OVERLAY_AUTOCOMPILE_OFF=1 (byte-reproducible runs) unless --autocompile,
    and PSX_DEBUG_SERVER=1 with --debug-server;
  - runs the exe from its own directory with --no-launcher --hidden-window, the repo's
    disc image (the single disc/*.cue unless --disc), --input-script if given, and any
    further runtime arguments after "--".

Exit status: the runtime's, or 2 (bad arguments, or a shard cache without
--allow-shard-cache), 3 (saves/ changed), 4 (the runtime did not take the card directory).

Examples (repo root):
  python3 tools/scripted_run.py --exe build-release/Dead_Ball_Zone \\
      --script tests/input_scripts/match_roundtrip.txt -- \\
      --capture-out /abs/out --capture-every 300 --exit-at-frame 15000 --capture-format png
  python3 tools/scripted_run.py --exe build-dbg/Dead_Ball_Zone --debug-server \\
      --script tests/input_scripts/match_clock.txt -- --exit-at-frame 20000 &
  python3 tools/dbgtrace.py clock 7500 8400
On Windows the same, with the Windows Python and Dead_Ball_Zone.exe.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SAVES = REPO / "saves"
CARD_LINE = "CLI writable-state directory = "


def hash_tree(root):
    """{relative path: sha1} of every file under root (empty if root is missing)."""
    out = {}
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            if p.is_file():
                out[p.relative_to(root).as_posix()] = hashlib.sha1(p.read_bytes()).hexdigest()
    return out


def is_inside(path, root):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


SHARD_SUFFIXES = (".so", ".dll", ".dylib")


def shard_files(exe_dir):
    """Runtime-compiled overlay shards under <exe dir>/cache/ (empty folders are fine)."""
    cache = exe_dir / "cache"
    if not cache.is_dir():
        return []
    return sorted(p for p in cache.rglob("*") if p.is_file() and p.suffix.lower() in SHARD_SUFFIXES)


def card_used_blocks(path):
    """Directory frames 1..15 of a 128 KiB card image not marked free (0xA0)."""
    data = path.read_bytes()
    if len(data) != 131072 or data[:2] != b"MC":
        return None
    return [i for i in range(1, 16) if data[i * 128] != 0xA0]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", required=True, help="runtime executable")
    ap.add_argument("--script", help="input script (--input-script)")
    ap.add_argument("--disc", help="disc image (.cue); default: the single disc/*.cue")
    ap.add_argument("--cards", help="card directory to use: must be new or empty and "
                                    "outside saves/ (default: a fresh temporary one)")
    ap.add_argument("--keep-cards", action="store_true",
                    help="keep the temporary card directory after the run")
    ap.add_argument("--debug-server", action="store_true", help="set PSX_DEBUG_SERVER=1")
    ap.add_argument("--autocompile", action="store_true",
                    help="leave background overlay autocompile on (not reproducible)")
    ap.add_argument("--visible", action="store_true", help="omit --hidden-window")
    ap.add_argument("--allow-shard-cache", action="store_true",
                    help="run even if the exe's cache/ holds compiled overlay shards (warns)")
    ap.add_argument("--log", help="also write the runtime's output to this file")
    ap.add_argument("runtime_args", nargs=argparse.REMAINDER,
                    help="after --: further runtime arguments")
    a = ap.parse_args()

    exe = Path(a.exe).resolve()
    if not exe.is_file():
        ap.error("no such executable: %s" % exe)
    if a.disc:
        disc = Path(a.disc).resolve()
    else:
        cues = sorted((REPO / "disc").glob("*.cue"))
        if len(cues) != 1:
            ap.error("give --disc: found %d .cue files in %s" % (len(cues), REPO / "disc"))
        disc = cues[0]
    shards = shard_files(exe.parent)
    if shards:
        msg = ("%d runtime-compiled overlay shard(s) in %s (e.g. %s). They change guest "
               "timing, so this run will not match a build without them (W5). Delete that "
               "cache/ folder, or pass --allow-shard-cache."
               % (len(shards), exe.parent / "cache", shards[0].name))
        if not a.allow_shard_cache:
            ap.error(msg)
        print("scripted_run: WARNING: " + msg, file=sys.stderr, flush=True)
    script = Path(a.script).resolve() if a.script else None
    if script and not script.is_file():
        ap.error("no such input script: %s" % script)

    temp_cards = a.cards is None
    if temp_cards:
        cards = Path(tempfile.mkdtemp(prefix="dbz-cards-")).resolve()
    else:
        cards = Path(a.cards).resolve()
        if is_inside(cards, SAVES) or is_inside(SAVES, cards):
            ap.error("--cards must be outside %s (the player's saves)" % SAVES)
        if cards.exists() and any(cards.iterdir()):
            ap.error("--cards must be a new or empty directory: %s" % cards)
        cards.mkdir(parents=True, exist_ok=True)

    args = [str(exe), "--disc", str(disc), "--memcard-dir", str(cards), "--no-launcher"]
    if not a.visible:
        args.append("--hidden-window")
    if script:
        args += ["--input-script", str(script)]
    extra = a.runtime_args[1:] if a.runtime_args[:1] == ["--"] else a.runtime_args
    args += extra
    env = dict(os.environ)
    if not a.autocompile:
        env["PSX_OVERLAY_AUTOCOMPILE_OFF"] = "1"
    if a.debug_server:
        env["PSX_DEBUG_SERVER"] = "1"

    before = hash_tree(SAVES)
    print("scripted_run: cards %s" % cards, flush=True)
    seen_cards = False
    log = open(a.log, "w", encoding="utf-8", newline="\n") if a.log else None
    try:
        proc = subprocess.Popen(args, cwd=str(exe.parent), env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
        for line in proc.stdout:
            sys.stdout.write(line)
            if log:
                log.write(line)
            if CARD_LINE in line:
                reported = Path(line.split(CARD_LINE, 1)[1].strip()).resolve()
                seen_cards = reported == cards
        rc = proc.wait()
    finally:
        if log:
            log.close()

    status = rc
    after = hash_tree(SAVES)
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    if changed:
        print("scripted_run: ERROR: files in %s changed during the run: %s"
              % (SAVES, ", ".join(changed)), file=sys.stderr)
        status = 3
    if not seen_cards:
        print("scripted_run: ERROR: the runtime did not report the card directory %s"
              % cards, file=sys.stderr)
        if status == rc:
            status = 4
    new_shards = sorted(set(shard_files(exe.parent)) - set(shards))
    if new_shards:
        print("scripted_run: WARNING: %d overlay shard(s) were compiled into %s during the "
              "run; later runs will load them (delete that cache/ folder to keep runs "
              "comparable)" % (len(new_shards), exe.parent / "cache"), file=sys.stderr)
    for name in ("card1.mcd", "card2.mcd"):
        p = cards / name
        used = card_used_blocks(p) if p.is_file() else None
        print("scripted_run: %s: %s" % (name, "missing or not a card image" if used is None
              else "blank" if not used else "blocks in use after the run: %s" % used))
    if temp_cards and not a.keep_cards:
        shutil.rmtree(cards, ignore_errors=True)
    print("scripted_run: runtime exit %d" % rc)
    return status


if __name__ == "__main__":
    sys.exit(main())
