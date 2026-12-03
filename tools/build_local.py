#!/usr/bin/env python3
"""Build Dead Ball Zone Recompiled from your own disc: verify, generate, compile.

Steps:
  1. find the disc: the one .cue in disc/ (or --disc);
  2. verify it (psxrecomp_cli.py verify-disc: USA SLUS-00658 only);
  3. generate: translate the disc's programs into C under generated/
     (psxrecomp_cli.py generate; builds the recompiler first if needed);
  4. configure and compile the game with CMake and Ninja.

Run from the repository root in the MSYS2 MINGW64 shell (Windows) or a Linux shell
with the packages from docs/building.md. Nothing is downloaded: the compiler,
CMake and Ninja on PATH are used.

  python tools/build_local.py [--disc PATH] [--build-dir DIR] [--debug-tools]
                              [--jobs N] [--log FILE] [--skip-generate]
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "psxrecomp" / "psxrecomp_cli.py"
EXE_NAME = "Dead_Ball_Zone"


class Fail(Exception):
    pass


class Log:
    def __init__(self, path):
        self.f = open(path, "w", encoding="utf-8", newline="\n") if path else None

    def say(self, msg):
        print(msg, flush=True)
        if self.f:
            self.f.write(msg + "\n")
            self.f.flush()

    def run(self, cmd, step):
        self.say(f"\n== {step}\n$ {' '.join(str(c) for c in cmd)}")
        t0 = time.monotonic()
        p = subprocess.Popen([str(c) for c in cmd], cwd=ROOT, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", bufsize=1)
        for line in p.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            if self.f:
                self.f.write(line)
        p.wait()
        self.say(f"-- {step}: exit {p.returncode}, {time.monotonic() - t0:.0f} s")
        if p.returncode:
            raise Fail(f"{step} failed (exit {p.returncode})")


def find_disc(arg):
    if arg:
        d = Path(arg).expanduser()
        d = d if d.is_absolute() else (Path.cwd() / d)
        if not d.is_file():
            raise Fail(f"disc not found: {d}")
        if d.suffix.lower() != ".cue":
            raise Fail("give the .cue file (only .cue/.bin images are supported)")
        return d.resolve()
    disc_dir = ROOT / "disc"
    if not disc_dir.is_dir():
        raise Fail("no disc/ folder: create it at the repository root and put your "
                   ".cue and .bin there (see README), or pass --disc")
    cues = sorted(p for p in disc_dir.iterdir() if p.suffix.lower() == ".cue")
    if not cues:
        raise Fail("no .cue file in disc/ (only .cue/.bin images are supported)")
    if len(cues) > 1:
        raise Fail("several .cue files in disc/: keep one, or pass --disc")
    return cues[0]


def check_tools():
    missing = [t for t in ("cmake", "ninja", "git") if not shutil.which(t)]
    if not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")):
        missing.append("a C compiler (gcc or clang)")
    if missing:
        raise Fail("not found on PATH: " + ", ".join(missing) +
                   " (Windows: use the MSYS2 MINGW64 shell; see docs/building.md)")
    if sys.version_info < (3, 11):
        raise Fail(f"Python 3.11 or newer is needed (this is {sys.version.split()[0]})")


def check_submodule():
    if not CLI.is_file():
        raise Fail("psxrecomp/ is empty: run  git submodule update --init --recursive")
    marker = ROOT / "psxrecomp" / "external" / "shared-cores"
    if marker.is_dir() and not any(marker.iterdir()):
        raise Fail("psxrecomp's own submodules are missing: run  "
                   "git submodule update --init --recursive")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", help="the .cue file (default: the one .cue in disc/)")
    ap.add_argument("--build-dir", help="build folder (default build-release, or build-dbg with --debug-tools)")
    ap.add_argument("--debug-tools", action="store_true", help="build with the TCP debug server (for tools/dbgtrace.py)")
    ap.add_argument("--jobs", type=int, help="parallel compile jobs (default: Ninja's choice)")
    ap.add_argument("--log", help="also write all output to this file (attach it to bug reports)")
    ap.add_argument("--skip-generate", action="store_true", help="reuse generated/ (only after a successful generate)")
    a = ap.parse_args()

    log = Log(a.log)
    try:
        check_tools()
        check_submodule()
        disc = find_disc(a.disc)
        log.say(f"disc: {disc}")
        py = sys.executable
        cfg = ["--config", ROOT / "game.toml", "--project-root", ROOT]
        log.run([py, CLI, "verify-disc", *cfg, "--disc", disc], "verify disc")
        if a.skip_generate:
            if not (ROOT / "generated").is_dir():
                raise Fail("--skip-generate, but generated/ does not exist yet")
        else:
            log.run([py, CLI, "generate", *cfg, "--disc", disc, "--no-toolchain-download"],
                    "generate (translate the game to C; the slowest step)")
        bdir = ROOT / (a.build_dir or ("build-dbg" if a.debug_tools else "build-release"))
        conf = ["cmake", "-S", ROOT, "-B", bdir, "-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release",
                "-DPSXRECOMP_REQUIRE_GAME_C=ON", "-DZLIB_USE_STATIC_LIBS=ON"]
        if a.debug_tools:
            conf.append("-DPSX_DEBUG_TOOLS=ON")
        log.run(conf, "configure")
        build = ["cmake", "--build", bdir, "--target", "psx-runtime"]
        if a.jobs:
            build += ["-j", str(a.jobs)]
        log.run(build, "compile")
        exe = bdir / (EXE_NAME + (".exe" if os.name == "nt" or sys.platform == "msys" else ""))
        if not exe.is_file():
            alt = bdir / (EXE_NAME + ".exe")
            exe = alt if alt.is_file() else exe
        if not exe.is_file():
            raise Fail(f"build finished but {exe} is missing")
        log.say(f"\nDone: {exe}\nStart it from that folder; it finds the disc in disc/.")
        return 0
    except Fail as e:
        log.say(f"\nERROR: {e}")
        return 1
    except KeyboardInterrupt:
        log.say("\ninterrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
