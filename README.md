# Dead Ball Zone Recompiled

Dead Ball Zone (PlayStation, 1998) as a native Windows game, built on your own PC
from your own disc. Unofficial fan project.

This repository contains **no game code, no game data and no BIOS**. The game's
three executables are translated to C by [PSXRecomp](https://github.com/RetroPortingToolKit/psxrecomp)
on your machine, from your disc, and compiled into a native program there. Nothing
derived from the game is ever uploaded here.

## What you need

- The **USA disc, `SLUS-00658`**, as a `.cue` + `.bin` dump (Redump: "DBZ - Dead Ball
  Zone (USA) (En,Fr,De,Es,It)"), or a `.chd` made from it. Only this exact dump is
  accepted:

  | Data track (`.bin`) | |
  |---|---|
  | Size | 372,935,472 bytes |
  | SHA-1 | `a6a675c79dd6cc6020b721add89bcbe4bb1dc2d5` |
  | SHA-256 | `f9d6f9a03b004bc05396593025671869ac55d301e186bb44fcd8dd1630d4fe1a` |

  A `.chd` made from that dump with `chdman createcd` works too: the build checks the
  data track inside it. A `.chd` made from an `.iso` doesn't (an `.iso` has lost data
  the game needs).

  Other regions, cooked `.iso` files (they lose the XA audio and video sectors) and
  modified images are refused.
- **Windows 10/11 x64** with a GPU and current OpenGL drivers. Linux works as a
  source build (see [docs/building.md](docs/building.md)), but Windows is the target.
- About **2 GB** of free disk space (build tools and build), and an internet
  connection for the first build.
- No BIOS dump: the port runs on the free [OpenBIOS](https://github.com/grumpycoders/pcsx-redux).

## Easy build (Windows)

1. Download `DeadBallZoneRecomp-v<version>-Windows-x64.zip` from
   [Releases](https://github.com/Gowzers/DeadBallZoneRecomp/releases), right-click
   it → Properties → **Unblock**, and extract it to a short folder such as
   `C:\Games\DeadBallZoneRecomp`.
2. Double-click **`DeadBallZone.exe`**, pick your `.cue` (or `.chd`), click **Build the game** and
   wait (about 2 minutes after the 210 MB download on a fast PC, longer on an older one).
3. Click **Play**. From then on, `DeadBallZone.exe` starts the game directly; hold
   **Shift** while starting it to build again or use another disc.

No admin rights. The first build downloads a private copy of the build tools (210 MB,
once). Details, updates and how to remove it: [docs/builder.md](docs/builder.md).

### With RecompLauncher

The release carries a `recomplauncher.json`, so
[RecompLauncher](https://recomplauncher.com) sets the game up by itself: pick your
`.bin` (its `.cue` beside it) on its setup screen and it checks it against the Redump
dump ("Matches the verified USA (Redump) disc"); the `.cue` or a `.chd` works too, without
that check. It runs the same build (`DeadBallZone.exe --prepare`), then Play starts the
game. Everything the game writes (build, memory cards,
settings, logs) goes into the game's `recompdata` folder, which RecompLauncher backs up.
Windows only: there is no Linux or macOS build yet.

## Build it yourself (manual)

For developers, or if you prefer doing it by hand: install the compiler toolchain once
and run one script. Full details and troubleshooting: [docs/building.md](docs/building.md).

1. Install [MSYS2](https://www.msys2.org/). In the **MSYS2 MSYS** shell run
   `pacman -Syu` (twice, until nothing is left to update), then:
   ```
   pacman -S --needed git mingw-w64-x86_64-{toolchain,cmake,ninja,ccache,python,python-numpy,pkgconf,vulkan-headers,shaderc}
   ```
2. Open the **MSYS2 MINGW64** shell and clone with LF line endings:
   ```
   git clone -c core.autocrlf=false -c core.eol=lf --recursive https://github.com/Gowzers/DeadBallZoneRecomp.git
   cd DeadBallZoneRecomp
   ```
   The folder is now inside your MSYS2 home, e.g.
   `C:\msys64\home\<your user name>\DeadBallZoneRecomp`. `explorer .` opens it in
   Windows Explorer.
3. Copy your `.cue` and `.bin` (or your `.chd`) into its `disc` folder. The build only reads them: it
   never changes, renames or adds anything there.
4. Build:
   ```
   python tools/build_local.py
   ```
   The script checks your disc, translates the game, compiles it and prints where
   the game ended up: `build-release/Dead_Ball_Zone.exe`. It takes a few minutes on a
   recent desktop CPU, up to half an hour on an older 4-core one.
5. Start `Dead_Ball_Zone.exe` (double-click works; it finds your disc in `disc/`). If
   you later replace or rename your disc files, run step 4 again.

## Features

- **16:9 widescreen** in matches (the menus stay 4:3), with the match HUD at the wide
  corners. On by default.
- **Compact HUD**: the match HUD moves up into the overscan margin. On by default,
  adjustable.
- **Real-speed matches**: a small guarded code patch makes the match run at the
  console's 30 frames per second (goal replays keep their own pacing).
- Up to 4x internal resolution, borderless fullscreen, two gamepads, keyboard, an Esc
  quit prompt.

How to turn each of them off: [docs/running.md](docs/running.md).

## Controls

Keyboard (player 1): arrows = D-pad, **X** = ✕, **S** = ○, **Z** = □, **A** = △,
**Return** = Start, **Right Shift** = Select, Q / W / E / R = L1 / R1 / L2 / R2.
Gamepads (Xbox layout): A = ✕, B = ○, X = □, Y = △. The first gamepad is player 1,
the second is player 2. Hotkeys and rebinding: [docs/running.md](docs/running.md).

## Status and known issues

- Matches (TUSSLE, 1–2 players), the front end, goal replays and the attract demo work.
- LEAGUE mode works (a match played and the league moved on to the next one), and so
  do memory card save and load. Both were tested by hand.
- Not tested yet: analog mode.
- No rumble.
- A small self-modifying part of the front end's memory-card code runs on the
  interpreter (it is slower there, not wrong).

## Troubleshooting

- **"Wrong file"** or the build stops at the disc check: the dump is not
  the USA `SLUS-00658` Redump image (other region, a patched or modified image, a bad
  dump, or a cooked `.iso`). The checksums above tell you which.
- **The build fails**: attach the newest log from `logs\` (easy build) to an issue,
  or rerun the manual build with `python tools/build_local.py --log build-log.txt`
  and attach `build-log.txt`. Logs contain no disc data. Never attach disc files or
  anything from `disc/` or `generated/`.
- **Antivirus**: the game exe is compiled on your machine and is new to every scanner.
  Windows Defender may slow down its first start or flag it.

## How it works

PSXRecomp statically recompiles the PlayStation's MIPS code into C: the boot loader,
the front end (`FEND.EXE`) and the in-game executable (`GAME.EXE`, packed on the disc
as `GAME.PAK`). The C is compiled together with the framework's runtime, which
emulates the console hardware (GPU, sound, CD, pads) and runs the recompiled BIOS.
This repository adds the title configuration, two enhancement plugins (widescreen,
compact HUD), a guarded code patch for real-speed matches, and tools. More:
[docs/how-it-works.md](docs/how-it-works.md).

## Legal

Dead Ball Zone was developed by Rage Software and published by GT Interactive. This
project is not affiliated with or endorsed by Rage, GT Interactive, Infogrames, Atari
or any other rights holder. "Dead Ball Zone" is a trademark of its owner.

This repository contains no game code, game data or BIOS. You need your own disc. We
cannot help you obtain a disc image, and issues asking for one are closed.

## Credits

- [PSXRecomp](https://github.com/RetroPortingToolKit/psxrecomp) by Matthew Stanley and
  contributors: the recompiler and runtime this port is built on.
- [OpenBIOS](https://github.com/grumpycoders/pcsx-redux) by the PCSX-Redux authors.
- [SDL](https://www.libsdl.org/) and the other libraries listed in
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- lab313ru: [PsyQ signature set](https://github.com/lab313ru/psx_psyq_signatures) and
  [RNC ProPack source](https://github.com/lab313ru/rnc_propack_source) (format reference).
- [DuckStation](https://github.com/stenzek/duckstation), used as a black-box reference
  for timing measurements (its outputs only, no code).
- [PSX-SPX](https://problemkaputt.de/psx-spx.htm) by Martin Korth: hardware reference.

## License

| Part | License |
|---|---|
| This repository's own files (plugins, tools, config, docs) | [MIT](LICENSE) |
| PSXRecomp (the `psxrecomp/` submodule, including our patches to it) | [PolyForm Noncommercial 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0) + its `PERMISSIONS.md` |
| The game | not ours; you need your own disc |

A built game links PSXRecomp, so it is bound by PolyForm Noncommercial: you may not
sell it or charge for access to it.

## For developers

Layout, tools, tests and the framework patch stack: [docs/developing.md](docs/developing.md).
Contributions: [CONTRIBUTING.md](CONTRIBUTING.md).
