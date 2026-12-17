#!/usr/bin/env python3
"""Build Dead Ball Zone Recompiled from your own disc: verify, generate, compile.

Steps:
  1. find the disc: the one .cue or .chd in disc/ (or --disc);
  2. verify it (psxrecomp_cli.py verify-disc: USA SLUS-00658 only; for a .chd, the
     decoded data track must have the Redump digests);
  3. prepare: read the boot files (SLUS_006.58, SYSTEM.CNF) from the disc into
     prepared_disc/ and write prepared_disc/<cue> pointing back at your .bin. A .chd
     is decoded once into prepared_disc/<bin> (the Redump .bin, 373 MB), because the
     generate step reads raw sectors;
  4. generate: translate the disc's programs into C under generated/
     (psxrecomp_cli.py generate; builds the recompiler first if needed);
  5. configure and compile the game with CMake and Ninja;
  6. write the build stamp (<build dir>/dbz-build-stamp.txt) last.

Your disc folder is only read, never written: nothing in disc/ is created,
renamed or rewritten. Everything derived from the disc goes to prepared_disc/
and generated/ (both ignored by git).

Two ways to run it:
  - Developer build: from the repository root in the MSYS2 MINGW64 shell (Windows) or
    a Linux shell with the packages from docs/building.md. Nothing is downloaded: the
    compiler, CMake and Ninja on PATH are used.
  - Through DeadBallZone.exe (the player's program), which passes --toolchain (the
    unpacked cmake-clang-v1 pack: Clang, CMake, Ninja, Python, SDL3, zlib) and
    --progress (output for its window and for RecompLauncher's setup step).

  python tools/build_local.py [--disc PATH] [--build-dir DIR] [--debug-tools]
                              [--jobs N] [--log FILE] [--skip-generate]
                              [--toolchain PACK_DIR] [--progress] [--build-id ID] [--force]

--progress prints only lines for the launcher on stdout:
  progress <0..1> <text>        the current step (at least once a minute)
  wrong-input game <reason>     the picked file is not the USA disc (exit 3)
and, when something fails, the reason as the last line (exit 1). Everything else
goes to --log. With --progress and a stamp that matches --build-id and the disc,
it prints "progress 1 Already built" and exits 0 without building (--force builds).

The CMake configure arguments match what `psxrecomp_cli.py rebuild` passes
(REBUILD_CMAKE_ARGS); tools/check_build_args.py checks that they stay in step.
"""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "psxrecomp" / "psxrecomp_cli.py"
EXE_NAME = "Dead_Ball_Zone"
SECTOR = 2352
BOOT_FILES = ("SYSTEM.CNF",)     # read besides [prepare_disc] boot_exe
STAMP_NAME = "dbz-build-stamp.txt"

# What `psxrecomp_cli.py rebuild` passes to CMake for a release build without PGO
# (_cmake_configure + cmd_rebuild's cmake_extra), besides the generator and the
# compilers. Kept in step by tools/check_build_args.py: run it whenever the psxrecomp
# pin changes.
REBUILD_CMAKE_ARGS = [
    "-DCMAKE_BUILD_TYPE=Release",
    "-DPSX_PGO=",
    "-DBPE_FORCE_SETUP_HOST=OFF",
    "-DPSXRECOMP_FORCE_SETUP_HOST=OFF",
    "-DPSXRECOMP_ALLOW_NO_BIOS=OFF",
    "-DPSXRECOMP_REQUIRE_GAME_C=ON",
]
# Ours on top, with the reason (check_build_args.py allows exactly these):
EXTRA_CMAKE_ARGS = [
    "-DZLIB_USE_STATIC_LIBS=ON",    # MSYS2: link zlib statically, not zlib1.dll (pack: static only)
]

# Share of the bar per step (--progress). Generate and compile take the time.
P_VERIFY, P_PREPARE, P_GENERATE, P_CONFIGURE, P_COMPILE, P_END = 0.0, 0.04, 0.06, 0.56, 0.62, 0.99


class Fail(Exception):
    pass


class WrongInput(Fail):
    """The picked file is not a usable USA disc image (exit 3, wrong-input line)."""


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


def use_toolchain(pack, jobs):
    """Run every child with the cmake-clang-v1 pack only (as the pack's env.bat, on a
    bare system PATH, so no other cmake/python/compiler on the PC is picked up)."""
    pack = Path(pack).resolve()
    exe = ".exe" if os.name == "nt" else ""
    py = pack / "python" / ("python.exe" if os.name == "nt" else "bin/python3")
    for p in (pack / "bin" / f"cmake{exe}", pack / "bin" / f"ninja{exe}",
              pack / "bin" / f"clang{exe}", py):
        if not p.is_file():
            raise Fail(f"the build tools are incomplete ({p.name} missing in {pack}); "
                       "delete that folder and start again to download them")
    system = []
    if os.name == "nt":
        sr = os.environ.get("SystemRoot", r"C:\Windows")
        system = [rf"{sr}\System32", sr, rf"{sr}\System32\Wbem"]
    env = CHILD_ENV
    for k in ("PYTHONHOME", "PYTHONPATH", "CMAKE_PREFIX_PATH", "CC", "CXX"):
        env.pop(k, None)
    env.update(PATH=os.pathsep.join([str(pack / "bin"), str(py.parent), *system]),
               RETCOMM_TOOLCHAIN_DIR=str(pack), RETCOMM_PYTHON=str(py),
               PYTHONNOUSERSITE="1",
               CC=str(pack / "bin" / f"clang{exe}"), CXX=str(pack / "bin" / f"clang++{exe}"))
    if (pack / "deps" / "include" / "zlib.h").is_file():
        env["ZLIB_ROOT"] = str(pack / "deps")
    sdl = pack / "deps" / "lib" / "cmake" / "SDL3"
    if sdl.is_dir():
        env["SDL3_DIR"] = str(sdl)
    # The framework compiles through the pack's ccache. Its default cache is
    # %LOCALAPPDATA%\ccache, outside the folders the launcher may write to, so keep it
    # beside the pack (<data>\cache\toolchain\ccache under RecompLauncher). BASEDIR makes
    # paths relative to this install: a new version in a new folder reuses the objects.
    env.update(CCACHE_DIR=str(pack.parent / "ccache"), CCACHE_MAXSIZE="2G",
               CCACHE_BASEDIR=str(ROOT))
    # The release ZIP carries the source archives the framework would download
    # (make_builder_zip.py, VENDORED_DEPS): nothing may be fetched during the build.
    env["PSX_DEPS_OFFLINE"] = "1"
    if jobs:
        env["CMAKE_BUILD_PARALLEL_LEVEL"] = str(jobs)    # the CLI's emitter builds
    return {"cmake": pack / "bin" / f"cmake{exe}", "ninja": pack / "bin" / f"ninja{exe}",
            "cc": pack / "bin" / f"clang{exe}", "cxx": pack / "bin" / f"clang++{exe}",
            "python": py}


def configure_args(bdir, tools=None, debug_tools=False):
    """The CMake configure command (tools: use_toolchain()'s result, or None for PATH)."""
    cmd = [tools["cmake"] if tools else "cmake", "-S", ROOT, "-B", bdir, "-G", "Ninja"]
    if tools:
        cmd += [f"-DCMAKE_MAKE_PROGRAM={tools['ninja']}", f"-DCMAKE_C_COMPILER={tools['cc']}",
                f"-DCMAKE_CXX_COMPILER={tools['cxx']}"]
    return cmd + REBUILD_CMAKE_ARGS + EXTRA_CMAKE_ARGS + [
        f"-DPSX_DEBUG_TOOLS={'ON' if debug_tools else 'OFF'}"]


class Log:
    """Console (or, with --progress, progress lines only) plus an optional log file."""

    def __init__(self, path, progress=False):
        self.f = None
        self.progress_mode = progress
        self.lock = threading.RLock()
        self.stopped = False
        self.last_printed_frac = 0.0
        self.last = (0.0, "")
        self.last_print = 0.0
        self.step_t0 = time.monotonic()
        self.tail = []
        # The log file is meant to be attached to bug reports: the user name in paths
        # (a path segment equal to USERNAME / USER) becomes <user>.
        user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
        self.user_rx = (re.compile(r"(?<=[\\/])" + re.escape(user) + r"(?=[\\/]|$)", re.I)
                        if len(user) >= 2 else None)
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.f = open(path, "w", encoding="utf-8", newline="\n")
        self.path = path
        if progress:
            threading.Thread(target=self._heartbeat, daemon=True).start()

    def file(self, msg):
        with self.lock:
            if self.f:
                if self.user_rx:
                    msg = self.user_rx.sub("<user>", msg)
                self.f.write(msg + "\n")
                self.f.flush()

    def say(self, msg):
        """A line for people: console in normal mode, log file always."""
        if not self.progress_mode:
            print(msg, flush=True)
        self.file(msg)

    def out(self, msg):
        """A line the launcher reads (stdout in --progress mode)."""
        with self.lock:
            print(msg, flush=True)
            self.file(msg)
            self.last_print = time.monotonic()

    def stop(self):
        """No heartbeat after this: the next lines are the run's last ones."""
        with self.lock:
            self.stopped = True

    def prog(self, frac, text, force=False, step=None):
        """Report progress; printed when the step changes or the bar moves 1 %.
        step: what counts as the same step (default: the text; a counter in the text,
        like "(12/389)", does not make a new step)."""
        frac = max(0.0, min(1.0, frac))
        step = step or text
        with self.lock:
            same = step == getattr(self, "last_step", None)
            self.last_step = step
            if not force and same and frac - self.last_printed_frac < 0.01:
                self.last = (frac, text)
                return
            self.last = (frac, text)
            self.last_printed_frac = frac
        if self.progress_mode:
            self.out(f"progress {frac:.3f} {text}")

    def _heartbeat(self):
        while True:
            time.sleep(15)
            with self.lock:
                if self.stopped:
                    return
                if time.monotonic() - self.last_print >= 60:
                    frac, text = self.last
                    mins = int((time.monotonic() - self.step_t0) // 60)
                    self.out(f"progress {frac:.3f} {text} (still working, {mins} min)")

    def run(self, cmd, step, on_line=None):
        """Run cmd; every output line goes to the log (and the console in normal mode),
        and to on_line(line) if given. Raises Fail on a non-zero exit."""
        self.say(f"\n== {step}\n$ {' '.join(str(c) for c in cmd)}")
        self.step_t0 = time.monotonic()
        self.tail = []
        p = subprocess.Popen([str(c) for c in cmd], cwd=ROOT, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             errors="replace", bufsize=1, env=CHILD_ENV)
        try:
            for line in p.stdout:
                line = line.rstrip("\r\n")
                if not self.progress_mode:
                    print(line, flush=True)
                self.file(line)
                self.tail = (self.tail + [line])[-12:]
                if on_line:
                    on_line(line)
            p.wait()
            if p.returncode == 0:
                self.tail = []      # only a failed step's lines are shown on failure
        finally:
            if p.poll() is None:     # we failed while it runs: don't leave it behind
                p.kill()
                p.wait()
        self.say(f"-- {step}: exit {p.returncode}, {time.monotonic() - self.step_t0:.0f} s")
        return p.returncode

    def run_ok(self, cmd, step, on_line=None):
        rc = self.run(cmd, step, on_line)
        if rc:
            raise Fail(f"{step} failed (exit {rc})")


# Longest path the build creates below the repo root that CMake doesn't shorten itself:
# 156 characters (measured 2026-12-13, psxrecomp/recompiler/build/shared-cores/.../
# retro-presentation-targets-release.cmake; build-release/ reaches 143), plus a margin
# for other framework pins. Object files can be deeper (166 in a short root), but CMake
# hashes an object path once its full path passes CMAKE_OBJECT_PATH_MAX (250 on Windows).
DEEPEST_BUILD_PATH = 160
WIN_MAX_PATH = 259          # MAX_PATH (260) minus the terminating NUL


def windows_long_paths():
    """LongPathsEnabled (off by default; turning it on needs admin rights)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
            return winreg.QueryValueEx(k, "LongPathsEnabled")[0] == 1
    except (ImportError, OSError):
        return False


DEEPEST_IN_BUILD_DIR = 147     # build-release/ reaches 143 (same measurement), plus margin


def path_too_long(root, long_paths, bdir=None):
    """The reason the build would fail in `root` (and build folder `bdir`), or None.
    RecompLauncher tells players to shorten their library path when a step's output has
    Windows' own wording, "The filename or extension is too long"."""
    if long_paths:
        return None
    need = len(str(root)) + 1 + DEEPEST_BUILD_PATH
    where = "this folder's path"
    if bdir is not None and len(str(bdir)) + 1 + DEEPEST_IN_BUILD_DIR > need:
        need, where = len(str(bdir)) + 1 + DEEPEST_IN_BUILD_DIR, "the build folder's path"
    if need <= WIN_MAX_PATH:
        return None
    if where != "this folder's path":
        return (f"path too long (The filename or extension is too long): the build folder "
                f"{bdir} is too long; the build's files would reach {need} characters, past "
                f"Windows' limit of {WIN_MAX_PATH + 1}. Use a shorter data folder, or turn on "
                f"Windows' long paths setting")
    return (f"path too long (The filename or extension is too long): {where} is too long; "
            f"the build's files would reach {need} characters, past Windows' limit of "
            f"{WIN_MAX_PATH + 1}. Move the game folder to a shorter path (this one at most "
            f"{WIN_MAX_PATH - 1 - DEEPEST_BUILD_PATH} characters), for example "
            f"C:\\Games\\DeadBallZoneRecomp, or turn on Windows' long paths setting")


def folder_problem(root):
    """Why the build can't run in `root` (Windows), or None: a network path, or a folder
    this user can't write to (e.g. under Program Files)."""
    r = str(root)
    if r.startswith("\\\\"):
        return (f"the game folder is on a network path ({r}); the build can't run there. "
                "Copy the folder to a drive on this PC, for example C:\\Games")
    probe = Path(root) / f".dbz-write-test-{os.getpid()}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        return (f"Windows doesn't let this program write in {r} (folders like Program "
                "Files need admin rights). Move the folder somewhere you can write, "
                "for example C:\\Games")
    return None


def find_disc(arg):
    if arg:
        d = Path(arg).expanduser()
        d = d if d.is_absolute() else (Path.cwd() / d)
        if not d.is_file():
            raise WrongInput(f"There is no file at {d}. Pick the .cue file of your disc.")
        suffix = d.suffix.lower()
        if suffix == ".bin" and d.with_suffix(".cue").is_file():
            d = d.with_suffix(".cue")       # a .bin with its .cue beside it: use the .cue
        elif suffix == ".bin":
            raise WrongInput(f"{d.name} has no .cue beside it. Keep the .cue of your dump "
                             "(same name, ending in .cue) in the same folder as the .bin.")
        elif suffix not in (".cue", ".chd"):
            raise WrongInput(f"{d.name} is not a .cue or .chd file. Pick the .cue file of a "
                             "Redump .cue + .bin dump of the USA disc (SLUS-00658), or a "
                             ".chd made from one.")
        return d.resolve()
    disc_dir = ROOT / "disc"
    if not disc_dir.is_dir():
        raise Fail("no disc/ folder: create it at the repository root and put your "
                   ".cue and .bin there (see README), or pass --disc")
    cues = sorted(p for p in disc_dir.iterdir() if p.suffix.lower() in (".cue", ".chd"))
    if not cues:
        raise Fail("no .cue or .chd file in disc/ (a .cue + .bin dump, or a .chd)")
    if len(cues) > 1:
        raise Fail("several .cue/.chd files in disc/: keep one, or pass --disc")
    return cues[0].resolve()


def is_chd(disc):
    return disc.suffix.lower() == ".chd"


def check_tools(tools):
    if tools:
        return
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

def game_cfg():
    import tomllib                  # 3.11+, checked in main()
    with open(ROOT / "game.toml", "rb") as fh:
        return tomllib.load(fh)


def prep_layout():
    """(folder, cue name, boot exe) from game.toml; [game] exe/disc must point there."""
    cfg = game_cfg()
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
        raise WrongInput(f"{cue.name} is not a disc's .cue file (it names no FILE).")
    for _, p in out:
        if not p.is_file():
            raise WrongInput(f"{cue.name} names {p.name}, which is not next to it. "
                             "Keep the .cue and its .bin in the same folder.")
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


CHD_SOURCE = "chd-source.txt"      # in prepared_disc/: which .chd its .bin came from


def chd_source_fields(chd, verified):
    st = chd.stat()
    return (f"chd={chd}\nsize={st.st_size}\nmtime_ns={st.st_mtime_ns}\n"
            f"sha1={verified.get('sha1', '')}\n")


def decode_chd(chd, verified, out, log):
    """Write the Redump .bin + cue a CHD holds into out/, once per CHD. The digests were
    checked by verify; the .bin appears under its final name only when complete."""
    bin_name = game_cfg()["prepare_disc"]["bin_name"]
    target, src = out / bin_name, out / CHD_SOURCE
    want = chd_source_fields(chd, verified)
    if (target.is_file() and target.stat().st_size == verified.get("size")
            and src.is_file() and src.read_text(encoding="utf-8") == want):
        log.say(f"up to date: {out.name}/{bin_name} (from {chd.name})")
        return target
    sys.path.insert(0, str(ROOT / "psxrecomp" / "tools"))
    import psx_chd
    lib = psx_chd.find_libchdr(ROOT, ROOT / "psxrecomp")
    if lib is None:
        raise Fail("the CHD reader (libchdr) was not built; see the log")
    src.unlink(missing_ok=True)
    tmp = out / ".chd-decode"
    shutil.rmtree(tmp, ignore_errors=True)
    log.say(f"decoding {chd.name} into {out.name}/{bin_name} (via {lib.name})")
    try:
        with psx_chd.ChdDisc(chd, psx_chd.LibChdr(lib)) as d:
            layout = verified.get("chd_layout") or "single"
            psx_chd.extract(d, tmp, "disc.cue", layout=layout, bin_name=bin_name)
    except psx_chd.ChdError as e:
        raise WrongInput(f"{chd.name} could not be read: {e}") from e
    if tmp.joinpath(bin_name).stat().st_size != verified.get("size"):
        raise Fail(f"decoding {chd.name} gave a .bin of the wrong size")
    os.replace(tmp / bin_name, target)
    shutil.rmtree(tmp, ignore_errors=True)
    src.write_text(want, encoding="utf-8", newline="\n")
    return target


def prepare(disc, log, verified):
    out, cue_name, boot = prep_layout()
    if out.resolve() in disc.parents:
        raise WrongInput(f"Pick your own .cue or .chd file, not the build's copy in {out.name}/.")
    log.say(f"\n== prepare (read the disc into {out.name}/; disc/ is not written)")
    out.mkdir(exist_ok=True)
    if is_chd(disc):
        target = decode_chd(disc, verified, out, log)
        lines, files = [f'FILE "{target.name}" BINARY', "  TRACK 01 MODE2/2352",
                        "    INDEX 01 00:00:00"], [(0, target)]
    else:
        lines, files = cue_files(disc)
        # A .bin decoded from an earlier .chd is not needed any more (373 MB).
        bin_name = game_cfg()["prepare_disc"]["bin_name"]
        for stale in (out / bin_name, out / CHD_SOURCE):
            if stale.is_file() and stale.resolve() not in [f for _, f in files]:
                stale.unlink()
                log.say(f"removed: {out.name}/{stale.name} (decoded from a .chd before)")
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


# --- verify, with a reason a player can act on ------------------------------------

def verify(py, disc, log, frac):
    """Run verify-disc; return the disc's {size, sha1}. Raises WrongInput (not the USA
    dump) or Fail."""
    log.prog(frac, "Checking your disc", force=True)
    chd = is_chd(disc)
    if not chd:
        cue_files(disc)                     # WrongInput for a broken .cue
    info, errors = {}, []

    def on_line(line):
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if ev.get("event") == "disc":
            info.update(ev)
        elif ev.get("event") == "error":
            errors.append(ev)

    rc = log.run([py, CLI, "verify-disc", "--config", ROOT / "game.toml", "--project-root", ROOT,
                  "--disc", disc, "--json-progress"], "verify disc", on_line)
    if rc == 3 or any(e.get("verify_failed") for e in errors):
        known = game_cfg().get("prepare_disc", {})
        sizes, sha1s = known.get("known_sizes", []), known.get("known_sha1", [])
        why = errors[-1].get("message") if errors else "verify failed"
        if chd and not info:
            # No digests at all: the CHD reader is missing, or the file isn't a CD CHD.
            sys.path.insert(0, str(ROOT / "psxrecomp" / "tools"))
            import psx_chd
            if psx_chd.find_libchdr(ROOT, ROOT / "psxrecomp") is None:
                raise Fail(f"the CHD reader (libchdr) could not be built: {why}")
            raise WrongInput(f"{disc.name} can't be used ({why}). The .chd must be made from "
                             "the Redump .cue + .bin (chdman createcd), not from an .iso; "
                             "or pick the .cue.")
        size = info.get("size") or cue_files(disc)[1][0][1].stat().st_size
        what = "its data track" if chd else "its .bin"
        base = (f"{disc.name} is not the USA Redump dump of Dead Ball Zone (SLUS-00658), "
                "the only one accepted")
        if sizes and size not in sizes:
            raise WrongInput(f"{base}: {what} is {size:,} bytes, the USA dump's is "
                             f"{sizes[0]:,}. A PAL, Japanese, .iso-converted or trimmed "
                             "image won't work.")
        if info.get("sha1") and sha1s:
            raise WrongInput(f"{base}: same size, but its SHA-1 is {info['sha1']} instead of "
                             f"{sha1s[0]}, so the image is modified or damaged. Dump the "
                             "disc again with a Redump-compatible tool.")
        raise WrongInput(f"{base} ({why}).")
    if rc:
        msg = errors[-1].get("message") if errors else f"exit {rc}"
        raise Fail(f"checking the disc failed: {msg}")
    return {"size": info.get("size"), "sha1": info.get("sha1", ""),
            "chd_layout": (info.get("chd") or {}).get("layout")}


# --- build stamp ------------------------------------------------------------------

def read_stamp(path):
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    return dict(ln.split("=", 1) for ln in text.splitlines() if "=" in ln)


def write_stamp(path, fields):
    """Write the stamp atomically (it is the last file a build writes)."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(f"{k}={v}\n" for k, v in fields.items()), encoding="utf-8",
                   newline="\n")
    os.replace(tmp, path)


def disc_fields(disc, verified):
    """Where the disc is and what it is. DeadBallZone.exe compares the paths, sizes and
    times (no hashing) to find an unchanged disc fast; the SHA-1 is the real identity."""
    data = disc if is_chd(disc) else cue_files(disc)[1][0][1]
    cst, bst = disc.stat(), data.stat()
    return {"disc": str(disc), "disc_size": str(cst.st_size), "disc_mtime_ns": str(cst.st_mtime_ns),
            "bin": str(data), "bin_size": str(bst.st_size), "bin_mtime_ns": str(bst.st_mtime_ns),
            "disc_sha1": verified.get("sha1", "")}


def exe_path(bdir):
    for name in (EXE_NAME + ".exe", EXE_NAME):
        if (bdir / name).is_file():
            return bdir / name
    return bdir / (EXE_NAME + (".exe" if os.name == "nt" or sys.platform == "msys" else ""))


# --- main -------------------------------------------------------------------------

def utf8_console():
    """Windows: give the console the build shares with its children the UTF-8 code page.

    CMake's Ninja generator runs some custom commands through .bat files written in UTF-8,
    and cmd.exe reads a batch file in the console's code page: in a folder whose path has
    a non-ASCII character (an accented folder name) the `cd` in such a file failed ("The
    system cannot find the path specified"). Restored at exit (a terminal keeps its own).
    """
    if os.name != "nt":
        return
    import atexit
    import ctypes
    k = ctypes.windll.kernel32
    old_in, old_out = k.GetConsoleCP(), k.GetConsoleOutputCP()
    if not old_out:                     # no console: nothing to set, nothing inherits one
        return
    k.SetConsoleCP(65001)
    k.SetConsoleOutputCP(65001)
    atexit.register(lambda: (k.SetConsoleCP(old_in), k.SetConsoleOutputCP(old_out)))


def main():
    utf8_stdio()
    utf8_console()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--disc", help="the .cue or .chd file (default: the one in disc/)")
    ap.add_argument("--build-dir", help="build folder (default build-release, or build-dbg with --debug-tools)")
    ap.add_argument("--debug-tools", action="store_true", help="build with the TCP debug server (for tools/dbgtrace.py)")
    ap.add_argument("--jobs", type=int, help="parallel compile jobs (default: Ninja's choice)")
    ap.add_argument("--log", help="also write all output to this file (attach it to bug reports)")
    ap.add_argument("--skip-generate", action="store_true", help="reuse generated/ (only after a successful generate)")
    ap.add_argument("--toolchain", help="unpacked cmake-clang-v1 pack to build with (DeadBallZone.exe passes it)")
    ap.add_argument("--progress", action="store_true", help="launcher output: progress / wrong-input lines only")
    ap.add_argument("--build-id", default="dev", help="build version written to the stamp (DeadBallZone.exe passes it)")
    ap.add_argument("--force", action="store_true", help="build even if the stamp says it is built")
    a = ap.parse_args()

    if sys.version_info < (3, 11):
        print(f"Python 3.11 or newer is needed (this is {sys.version.split()[0]})")
        return 1
    log = Log(a.log, progress=a.progress)
    pm = a.progress
    try:
        bdir = ROOT / (a.build_dir or ("build-dbg" if a.debug_tools else "build-release"))
        if os.name == "nt":
            why = folder_problem(ROOT) or path_too_long(ROOT, windows_long_paths(), bdir)
            if why:
                raise Fail(why)
        tools = use_toolchain(a.toolchain, a.jobs) if a.toolchain else None
        py = str(tools["python"]) if tools else sys.executable
        check_tools(tools)
        check_submodule()
        disc = find_disc(a.disc)
        log.say(f"disc: {disc}")
        stamp = bdir / STAMP_NAME

        verified = verify(py, disc, log, P_VERIFY)
        log.prog(P_PREPARE, "Reading the game files from your disc")
        prepare(disc, log, verified)

        old = read_stamp(stamp)
        if (pm and not a.force and old.get("build") == a.build_id
                and old.get("disc_sha1") == verified["sha1"] and exe_path(bdir).is_file()):
            # Same build and same disc contents (maybe moved): prepare above re-pointed
            # prepared_disc/ at it; record where it is now.
            write_stamp(stamp, {**old, **disc_fields(disc, verified)})
            log.stop()
            log.out("progress 1 Already built")
            return 0

        if stamp.exists():
            stamp.unlink()          # from here on, a cut-short build never looks finished
        if a.skip_generate:
            if not (ROOT / "generated").is_dir():
                raise Fail("--skip-generate, but generated/ does not exist yet")
        else:
            log.prog(P_GENERATE, "Translating the game to C", force=True)
            gen = [py, CLI, "generate", "--config", ROOT / "game.toml", "--project-root", ROOT,
                   "--disc", prep_layout()[0] / prep_layout()[1] if is_chd(disc) else disc,
                   "--no-toolchain-download"]
            on_line = None
            if pm:
                gen.append("--json-progress")

                def on_line(line):
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        return
                    if ev.get("event") == "phase" and isinstance(ev.get("pct"), (int, float)):
                        log.prog(P_GENERATE + (P_CONFIGURE - P_GENERATE) * ev["pct"],
                                 "Translating the game to C")
            log.run_ok(gen, "generate (translate the game to C; the slowest step)", on_line)

        log.prog(P_CONFIGURE, "Preparing the build", force=True)
        log.run_ok(configure_args(bdir, tools, a.debug_tools), "configure")

        build = [tools["cmake"] if tools else "cmake", "--build", bdir, "--target", "psx-runtime"]
        if a.jobs:
            build += ["-j", str(a.jobs)]
        ninja_step = re.compile(r"^\[(\d+)/(\d+)\]")

        def on_build_line(line):
            m = ninja_step.match(line)
            if m and int(m.group(2)):
                done, total = int(m.group(1)), int(m.group(2))
                log.prog(P_COMPILE + (P_END - P_COMPILE) * done / total,
                         f"Compiling the game ({done}/{total})", step="compile")
        log.prog(P_COMPILE, "Compiling the game", force=True)
        log.run_ok(build, "compile", on_build_line)
        exe = exe_path(bdir)
        if not exe.is_file():
            raise Fail(f"build finished but {exe} is missing")
        write_stamp(stamp, {"build": a.build_id, **disc_fields(disc, verified),
                            "exe": exe.name, "built": time.strftime("%Y-%m-%dT%H:%M:%S")})
        log.stop()
        log.prog(1.0, "Built", force=True)
        log.say(f"\nDone: {exe}\nStart it from that folder; it reads your disc from disc/ "
                "(through prepared_disc/).")
        return 0
    except WrongInput as e:
        log.stop()
        if pm:
            log.out(f"wrong-input game {e}")
        else:
            log.say(f"\nERROR: {e}")
        return 3
    except Fail as e:
        log.stop()
        if pm:
            if log.tail:
                log.out("Last lines of the failed step:")
                for ln in log.tail[-8:]:
                    log.out("  " + ln)
            if log.path:
                log.out(f"Full log: {log.path}")
            log.out(f"The build failed: {e}")
        else:
            log.say(f"\nERROR: {e}")
        return 1
    except KeyboardInterrupt:
        log.say("\ninterrupted")
        return 130
    except Exception:
        log.stop()
        tb = traceback.format_exc()
        log.file("\nINTERNAL ERROR:\n" + tb)
        if pm:
            if log.path:
                log.out(f"Full log: {log.path}")
            log.out(f"Internal error in the build script ({tb.strip().splitlines()[-1]}). "
                    "Please report it with the full log.")
        else:
            print("\nINTERNAL ERROR (please attach this log to an issue):\n" + tb)
        return 1


if __name__ == "__main__":
    sys.exit(main())
