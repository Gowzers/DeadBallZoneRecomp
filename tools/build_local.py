#!/usr/bin/env python3
"""Build Dead Ball Zone Recompiled from your own disc: verify, generate, compile.

Steps:
  1. find the disc: the one .cue in disc/ (or --disc);
  2. verify it (psxrecomp_cli.py verify-disc: USA SLUS-00658 only);
  3. prepare: read the boot files (SLUS_006.58, SYSTEM.CNF) from the disc into
     prepared_disc/ and write prepared_disc/<cue> pointing back at your .bin;
  4. generate: translate the disc's programs into C under generated/
     (psxrecomp_cli.py generate; builds the recompiler first if needed);
  5. configure and compile the game with CMake and Ninja.

Your disc folder is only read, never written: nothing in disc/ is created,
renamed or rewritten. Everything derived from the disc goes to prepared_disc/
and generated/ (both ignored by git).

Run from the repository root in the MSYS2 MINGW64 shell (Windows) or a Linux shell
with the packages from docs/building.md. Nothing is downloaded: the compiler,
CMake and Ninja on PATH are used.

  python tools/build_local.py [--disc PATH] [--build-dir DIR] [--debug-tools]
                              [--jobs N] [--log FILE] [--skip-generate]
"""
import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "psxrecomp" / "psxrecomp_cli.py"
EXE_NAME = "Dead_Ball_Zone"
SECTOR = 2352
BOOT_FILES = ("SYSTEM.CNF",)     # read besides [prepare_disc] boot_exe


class Fail(Exception):
    pass


def utf8_stdio():
    # On Windows, Python writes cp1252 to anything that is not a console (a pipe,
    # a file, some terminals), and the framework prints non-ASCII characters.
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


# Child processes (the framework's Python tools) print UTF-8 too.
CHILD_ENV = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")


class Log:
    def __init__(self, path):
        self.f = None
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.f = open(path, "w", encoding="utf-8", newline="\n")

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
                             errors="replace", bufsize=1, env=CHILD_ENV)
        try:
            for line in p.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                if self.f:
                    self.f.write(line)
                    self.f.flush()
            p.wait()
        finally:
            if p.poll() is None:     # we failed while it runs: don't leave it behind
                p.kill()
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
    return cues[0].resolve()


def check_tools():
    missing = [t for t in ("cmake", "ninja", "git") if not shutil.which(t)]
    if not (shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")):
        missing.append("a C compiler (gcc or clang)")
    if missing:
        raise Fail("not found on PATH: " + ", ".join(missing) +
                   " (Windows: use the MSYS2 MINGW64 shell; see docs/building.md)")


def check_submodule():
    if not CLI.is_file():
        raise Fail("psxrecomp/ is empty: run  git submodule update --init --recursive")
    marker = ROOT / "psxrecomp" / "external" / "shared-cores"
    if marker.is_dir() and not any(marker.iterdir()):
        raise Fail("psxrecomp's own submodules are missing: run  "
                   "git submodule update --init --recursive")


# --- prepare: read-only use of the player's dump ---------------------------------

def prep_layout():
    """(folder, cue name, boot exe) from game.toml; [game] exe/disc must point there."""
    import tomllib                  # 3.11+, checked in main()
    with open(ROOT / "game.toml", "rb") as fh:
        cfg = tomllib.load(fh)
    prep, game = cfg.get("prepare_disc", {}), cfg.get("game", {})
    out = prep.get("out_dir", "")
    cue, boot = prep.get("cue_name", ""), prep.get("boot_exe", "")
    if (not out or Path(out).is_absolute() or Path(out).parts[0] == "disc"
            or game.get("exe") != f"{out}/{boot}" or game.get("disc") != f"{out}/{cue}"):
        raise Fail("game.toml: [prepare_disc] out_dir must be a folder other than disc/, "
                   "with [game] exe = out_dir/boot_exe and disc = out_dir/cue_name")
    return ROOT / out, cue, boot


CUE_FILE = re.compile(r'^(\s*FILE\s+)(?:"([^"]+)"|(\S+))(\s+\S+\s*)$', re.I)


def cue_files(cue):
    """[(line index, absolute path)] of the cue's FILE entries."""
    lines = cue.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for i, ln in enumerate(lines):
        m = CUE_FILE.match(ln)
        if m:
            out.append((i, (cue.parent / (m.group(2) or m.group(3))).resolve()))
    if not out:
        raise Fail(f"{cue.name} names no FILE")
    for _, p in out:
        if not p.is_file():
            raise Fail(f"{cue.name} names {p.name}, which is not next to it")
    return lines, out


def iso_root_files(bin_path, names):
    """Read root-directory files (ISO9660, MODE2/2352) from the data track."""
    with open(bin_path, "rb") as f:
        def user(lba):
            f.seek(lba * SECTOR)
            r = f.read(SECTOR)
            if len(r) < SECTOR:
                raise Fail(f"{bin_path.name}: sector {lba} is past the end of the file")
            return r[16:16 + 2048] if r[15] == 1 else r[24:24 + 2048]

        pvd = user(16)
        if pvd[1:6] != b"CD001":
            raise Fail(f"{bin_path.name}: no ISO9660 volume (not a MODE2/2352 data track)")
        root_lba, root_size = struct.unpack_from("<I", pvd, 156 + 2)[0], struct.unpack_from("<I", pvd, 156 + 10)[0]
        entries = {}
        for s in range((root_size + 2047) // 2048):
            buf, off = user(root_lba + s), 0
            while off < 2048 and buf[off]:
                ln = buf[off]
                lba, size = struct.unpack_from("<I", buf, off + 2)[0], struct.unpack_from("<I", buf, off + 10)[0]
                name = buf[off + 33:off + 33 + buf[off + 32]].decode("ascii", "replace").split(";")[0]
                if not buf[off + 25] & 2:
                    entries[name.upper()] = (lba, size)
                off += ln
        out = {}
        for n in names:
            if n.upper() not in entries:
                raise Fail(f"{n} not found on the disc")
            lba, size = entries[n.upper()]
            out[n] = b"".join(user(lba + i) for i in range((size + 2047) // 2048))[:size]
        return out


def write_if_changed(path, data):
    if path.is_file() and path.read_bytes() == data:
        return False
    path.write_bytes(data)
    return True


def prepare(disc, log):
    out, cue_name, boot = prep_layout()
    if out.resolve() in disc.parents:
        raise Fail(f"give your own .cue, not the build's copy in {out.name}/")
    log.say(f"\n== prepare (read the disc into {out.name}/; disc/ is not written)")
    lines, files = cue_files(disc)
    out.mkdir(exist_ok=True)
    for name, data in iso_root_files(files[0][1], (boot, *BOOT_FILES)).items():
        changed = write_if_changed(out / name, data)
        log.say(f"{'wrote' if changed else 'up to date'}: {out.name}/{name} ({len(data)} bytes)")
    # A copy of the player's cue whose FILE entries point back at their .bin files.
    for i, target in files:
        try:
            ref = Path(os.path.relpath(target, out)).as_posix()
        except ValueError:          # another drive (Windows): keep it absolute
            ref = target.as_posix()
        m = CUE_FILE.match(lines[i])
        lines[i] = f'{m.group(1)}"{ref}"{m.group(4)}'
    changed = write_if_changed(out / cue_name, ("\n".join(lines) + "\n").encode("utf-8"))
    log.say(f"{'wrote' if changed else 'up to date'}: {out.name}/{cue_name} -> {files[0][1].name}")


def main():
    utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", help="the .cue file (default: the one .cue in disc/)")
    ap.add_argument("--build-dir", help="build folder (default build-release, or build-dbg with --debug-tools)")
    ap.add_argument("--debug-tools", action="store_true", help="build with the TCP debug server (for tools/dbgtrace.py)")
    ap.add_argument("--jobs", type=int, help="parallel compile jobs (default: Ninja's choice)")
    ap.add_argument("--log", help="also write all output to this file (attach it to bug reports)")
    ap.add_argument("--skip-generate", action="store_true", help="reuse generated/ (only after a successful generate)")
    a = ap.parse_args()

    if sys.version_info < (3, 11):
        print(f"Python 3.11 or newer is needed (this is {sys.version.split()[0]})")
        return 1
    log = Log(a.log)
    try:
        check_tools()
        check_submodule()
        disc = find_disc(a.disc)
        log.say(f"disc: {disc}")
        py = sys.executable
        cfg = ["--config", ROOT / "game.toml", "--project-root", ROOT]
        log.run([py, CLI, "verify-disc", *cfg, "--disc", disc], "verify disc")
        prepare(disc, log)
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
        log.say(f"\nDone: {exe}\nStart it from that folder; it reads your disc from disc/ "
                "(through prepared_disc/).")
        return 0
    except Fail as e:
        log.say(f"\nERROR: {e}")
        return 1
    except KeyboardInterrupt:
        log.say("\ninterrupted")
        return 130
    except Exception:
        log.say("\nINTERNAL ERROR (please attach this log to an issue):\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
