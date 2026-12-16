# Building

The easiest way on Windows is `DeadBallZone.exe` from the release ZIP:
[builder.md](builder.md). It runs the same `tools/build_local.py` with a pinned Clang
toolchain (the `cmake-clang-v1` pack) instead of MSYS2. This page is the manual build.

The build has three stages, all run by `tools/build_local.py`:

1. **Verify** the disc (`psxrecomp_cli.py verify-disc`): size, MD5, SHA-1 and CRC32
   of the data track against `game.toml [prepare_disc]`. A mismatch stops here.
2. **Prepare**: reads the boot executable (`SLUS_006.58`) and `SYSTEM.CNF` from your
   disc into `prepared_disc/`, and writes `prepared_disc/<name>.cue`, a copy of your
   cue whose `FILE` line points back at your `.bin` in `disc/`. The game finds your
   disc through it. A `.chd` is checked by its decoded data track and unpacked once
   into `prepared_disc/` as the Redump `.bin` (generate reads raw sectors); picking a
   `.cue` again deletes that copy. **`disc/` is only read**: nothing there is created, renamed or
   rewritten, so your dump stays exactly as you copied it.
3. **Generate** (`psxrecomp_cli.py generate`): builds the recompiler, translates the
   boot executable to C, unpacks `GAME.PAK` (RNC ProPack) and
   translates the front end and in-game executables into a static overlay unit
   (`aot/overlays.json`). Output: `generated/` (about 120 MB of C, never committed).
4. **Compile** (CMake + Ninja): the runtime, the recompiled OpenBIOS, our plugins and
   the generated C into `build-release/Dead_Ball_Zone(.exe)`.

The game runs from `build-release/`. Settings, key bindings and memory cards live
next to the exe (`settings.toml`, `keybinds.ini`) and in `saves/` at the repo root.

## Windows (MSYS2)

Tested with MSYS2's MINGW64 toolchain: gcc 16.2, binutils 2.47, CMake 4.5,
Ninja 1.13, Python 3.14.

1. Install [MSYS2](https://www.msys2.org/) to a short path (e.g. `C:\msys64`).
2. In the **MSYS2 MSYS** shell: `pacman -Syu`, close the shell when asked, open it again
   and run `pacman -Syu` once more. Then:
   ```
   pacman -S --needed git mingw-w64-x86_64-{toolchain,cmake,ninja,ccache,python,python-numpy,pkgconf,vulkan-headers,shaderc}
   ```
3. Use the **MSYS2 MINGW64** shell for everything below. Its PATH has `/mingw64/bin`
   first and none of the Windows PATH, which avoids mixing toolchains.
4. Clone with LF line endings. The framework and its vendored libraries must not be
   converted to CRLF:
   ```
   git clone -c core.autocrlf=false -c core.eol=lf --recursive https://github.com/Gowzers/DeadBallZoneRecomp.git
   cd DeadBallZoneRecomp
   ```
   If you cloned without `--recursive`: `git submodule update --init --recursive`.
   The clone is in your MSYS2 home folder, e.g.
   `C:\msys64\home\<your user name>\DeadBallZoneRecomp`; `explorer .` opens it.
5. Copy your `.cue` and `.bin` (or a `.chd` made from them) into the `disc` folder (it
   holds a `README.txt`; leave it there or delete it, the build ignores it).
6. `python tools/build_local.py`

About 4 minutes on a 28-thread desktop (verify 1 s, generate 40 s, configure 1 min,
compile 2 min), 10–30 minutes on a 4–8 core machine; most of it is compiling the
generated C.
The exe needs no MSYS2 DLLs: it imports only Windows system libraries.

## Linux

Not a supported release target, but the same script works. Debian/Ubuntu packages:

```
sudo apt install build-essential cmake ninja-build pkg-config python3 python3-numpy git \
    zlib1g-dev libxext-dev libxrandr-dev libxcursor-dev libxi-dev libxfixes-dev \
    libxss-dev libxtst-dev libegl-dev libgles-dev wayland-protocols libdecor-0-dev \
    libasound2-dev libpulse-dev libpipewire-0.3-dev libdbus-1-dev libudev-dev
```

(Tested on Ubuntu with gcc 15.2, CMake 4.2, Ninja 1.13, Python 3.14.)

SDL3 is fetched and built by the framework. Without the X11/Wayland headers SDL3
refuses to configure; without the ALSA/PulseAudio/PipeWire headers it builds with no
sound. Then: `python3 tools/build_local.py`.

## build_local.py options

| Option | Meaning |
|---|---|
| `--disc PATH` | the `.cue` or `.chd` to use (default: the only one in `disc/`) |
| `--build-dir DIR` | build tree (default `build-release`) |
| `--debug-tools` | also enable the runtime's TCP debug server (for `tools/dbgtrace.py`) |
| `--jobs N` | parallel compile jobs (default: Ninja's choice) |
| `--log FILE` | copy everything the build prints into FILE (attach it to bug reports) |
| `--skip-generate` | reuse an existing `generated/` (after changing only `src/` or config) |
| `--toolchain DIR` | use an unpacked `cmake-clang-v1` pack (its Clang, CMake, Ninja, SDL3, zlib) with a minimal PATH (Windows; what `DeadBallZone.exe` does) |
| `--progress` | print only `progress <0..1> <step>` lines (detail goes to `--log`); for `DeadBallZone.exe` |
| `--build-id ID`, `--force` | write a build stamp (`<build dir>/dbz-build-stamp.txt`) and, with `--progress`, skip the build when ID and disc match it; `--force` builds anyway |

The script never downloads a compiler: it uses the CMake, Ninja and C/C++ compiler on
your PATH (or the pack given with `--toolchain`). It refuses to run if `disc/` is
missing, if more than one `.cue`/`.chd` is there and `--disc` is not given, or if the
submodule is not checked out. `--disc` may point anywhere; that folder is only read
too. After you replace, rename or move your dump, run the script again so
`prepared_disc/` points at it (`--skip-generate` is enough).

## Updating

```
git pull
git submodule update --init --recursive
python tools/build_local.py
```

`generate` rebuilds the recompiler when the framework changed and re-translates only
what changed. Your `saves/`, `settings.toml` and `keybinds.ini` are kept.

## When something fails

- **Disc check fails**: wrong dump (see the checksums in the README).
- **CMake cannot find a compiler / Ninja**: you are not in the MINGW64 shell, or a
  package from step 2 is missing.
- **Errors mentioning `\r` or "bad interpreter"**: the clone was made with CRLF line
  endings (a global `core.autocrlf true`, e.g. from Git for Windows). Clone again as
  in step 4, then also run
  `git submodule foreach --recursive 'git config core.autocrlf false; git config core.eol lf'`
  and `git submodule foreach --recursive 'git checkout -- .'`.
- **"The game can't find the disc"** after moving or renaming your `.cue`/`.bin`:
  rerun `python tools/build_local.py --skip-generate`.
- **Out of memory while compiling**: `python tools/build_local.py --jobs 2`.
- Anything else: `python tools/build_local.py --log build-log.txt` and open an issue
  with the log attached.
