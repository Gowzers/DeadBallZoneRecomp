# Building

The build has three stages, all run by `tools/build_local.py`:

1. **Verify** the disc (`psxrecomp_cli.py verify-disc`): size, MD5, SHA-1 and CRC32
   of the data track against `game.toml [prepare_disc]`. A mismatch stops here.
2. **Generate** (`psxrecomp_cli.py generate`): builds the recompiler, extracts the boot
   executable from your disc, translates it to C, unpacks `GAME.PAK` (RNC ProPack) and
   translates the front end and in-game executables into a static overlay unit
   (`aot/overlays.json`). Output: `generated/` (about 120 MB of C, never committed).
3. **Compile** (CMake + Ninja): the runtime, the recompiled OpenBIOS, our plugins and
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
   git submodule foreach --recursive 'git config core.autocrlf false; git config core.eol lf'
   ```
   If you cloned without `--recursive`: `git submodule update --init --recursive`.
5. Copy your `.cue` and `.bin` into `disc/`.
6. `python tools/build_local.py`

Expect 10–30 minutes on a 4–8 core machine; most of it is compiling the generated C.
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
| `--disc PATH` | the `.cue` to use (default: the only `.cue` in `disc/`) |
| `--build-dir DIR` | build tree (default `build-release`) |
| `--debug-tools` | also enable the runtime's TCP debug server (for `tools/dbgtrace.py`) |
| `--jobs N` | parallel compile jobs (default: Ninja's choice) |
| `--log FILE` | copy everything the build prints into FILE (attach it to bug reports) |
| `--skip-generate` | reuse an existing `generated/` (after changing only `src/` or config) |

The script never downloads a compiler: it uses the CMake, Ninja and C/C++ compiler on
your PATH. It refuses to run if `disc/` is missing, if more than one `.cue` is there
and `--disc` is not given, or if the submodule is not checked out.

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
  endings. Clone again as in step 4.
- **Out of memory while compiling**: `python tools/build_local.py --jobs 2`.
- Anything else: `python tools/build_local.py --log build-log.txt` and open an issue
  with the log attached.
