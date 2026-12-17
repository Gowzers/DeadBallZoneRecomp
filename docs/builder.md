# DeadBallZone.exe: build from your disc, then play (Windows)

`DeadBallZone.exe`, at the top of the release ZIP, builds the game from your own disc
and then starts it. You install nothing by hand: on the first build it downloads its
own compiler (a pinned, checksum-verified Clang toolchain) and keeps it for later.

## What you need

- Windows 10 (version 1803 or newer) or 11, 64-bit. No admin rights.
- Your disc as `.cue` + `.bin`: the USA disc `SLUS-00658` (the Redump dump; checksums
  in the [README](../README.md)), or a `.chd` made from that dump (`chdman createcd`).
  A `.chd` takes 0.37 GB more disk space: the build unpacks it once.
- About **2 GB** of free disk space: build tools 0.8 GB (plus the 0.2 GB download
  while they unpack), the build 0.25 GB, the unpacked ZIP 0.25 GB, some margin.
- An internet connection for the first build: one **210 MB** download (the build
  tools). The build itself downloads nothing. Later rebuilds download
  nothing, and neither does a new version of the game that uses the same build tools.

## Steps

1. Download `DeadBallZoneRecomp-v<version>-Windows-x64.zip` from the Releases page.
2. **Unblock it first**: right-click the ZIP → Properties → tick **Unblock** → OK. This
   stops Windows warning about the programs inside (see below).
3. Extract it to a folder of your choice, for example `C:\Games\DeadBallZoneRecomp`.
   Spaces and accents in the path are fine, and so is a second drive. Keep the path
   under about 100 characters (Windows' path limit; the build tells you if it is too
   long), and don't use a network share, Program Files or OneDrive.
4. Double-click **`DeadBallZone.exe`**. A small window opens.
5. Click **Browse...** and pick your `.cue` (its `.bin` must be next to it) or your
   `.chd`. If you copied them into the `disc` folder first (and only one disc is
   there), it is already filled in.
6. Click **Build the game** and wait. The window shows each step (build tools, disc
   check, translating the game to C, compiling) and a log. On our test PC (a 28-thread
   desktop CPU) the build takes about **2 minutes** once the build tools are downloaded,
   and about 2.5 minutes limited to 4 parallel jobs; older or smaller PCs take longer
   (our estimate: 5 to 15 minutes on an older 4-core PC).
7. Click **Play**.

From then on, double-clicking `DeadBallZone.exe` starts the game straight away. You can
make a desktop shortcut to it yourself (right-click → Send to → Desktop).

## Where everything goes

| What | Where |
|---|---|
| The game, its build files, settings (`build-release\settings.toml`, `keybinds.ini`) | the folder you extracted |
| Your memory cards | `saves\` in that folder |
| Build logs | `logs\` in that folder |
| Build tools (Clang, CMake, Ninja, Python) and the compile cache (up to 2 GB; it makes the next version's build faster), shared by every version | `%LOCALAPPDATA%\retcomm\toolchains\dbz-pinned` |

Your disc is **read where it is**: nothing is copied, changed or added next to it. The
build keeps only a small `.cue` in `prepared_disc\` that points at your `.bin`. A `.chd`
is unpacked once into `prepared_disc\` (a 0.37 GB `.bin`: the build reads raw sectors);
picking a `.cue` again deletes that copy. Nothing
goes into Program Files, the registry, the Start menu or your PATH, and nothing changes
Windows or antivirus settings.

## Building again, or another disc

Hold **Shift** while you double-click `DeadBallZone.exe` (or run
`DeadBallZone.exe --setup`): the window opens even when the game is built. It shows
the disc of the last build (the `disc` folder is only looked at when that disc is gone).
Pick a `.cue` or `.chd` with **Browse...** and click **Build again**.

If you move, rename or delete your `.bin` after building, the game can no longer find the
disc (a `.chd` can move: the game uses the unpacked copy). The next double-click then opens
the window with "Your disc wasn't found" instead of starting the game. Pick the disc at its
new place and click **Build again**; when it is the same dump this only takes the disc
check (about 10 seconds).

An interrupted build (closed window, crash, power cut) is safe: start
`DeadBallZone.exe` again and build. A half-finished download of the build tools is
resumed, and they are checked before use.

## Updating to a new version

Extract the new ZIP to a **new folder** (next to the old one is easiest) and
double-click its `DeadBallZone.exe`. It reuses the build tools if their version is
unchanged.

When the new folder has no memory cards yet, the window looks for your older version
(a folder next to the new one, also when Windows' **Extract All** put each version inside a
folder named after its ZIP, or one the old `Build.bat` builder of v0.1.0 recorded)
and offers to copy its memory cards (`saves\`), settings (`build-release\settings.toml`),
key bindings (`build-release\keybinds.ini`) and mod choices
(`build-release\mods\state.toml`). If it doesn't find it, click **Copy saves from older
version...** and pick the old folder. Files already in the new folder are never
overwritten, and the old folder is not changed. Delete the old folder once you have
checked your saves in the new version.

## Removing everything

1. Delete the game folder (keep `saves\` if you want your memory cards).
2. Delete `%LOCALAPPDATA%\retcomm\toolchains\dbz-pinned` (paste the path into
   Explorer's address bar). Skip this if another version of the game still uses it.

## Windows warnings and antivirus

- **"Windows protected your PC"** (SmartScreen) when starting `DeadBallZone.exe`: it
  is new and unsigned. This happens when the ZIP wasn't unblocked before extracting.
  Click **More info → Run anyway**, or delete the folder, unblock the ZIP and extract
  again.
- **Microsoft Defender** scans every file the build writes, which slows it down, and
  it may quarantine the newly built `Dead_Ball_Zone.exe` (it is new and unsigned on
  every PC). If the game exe disappears: Windows Security → Virus & threat protection →
  Protection history → restore it. You may exclude the game folder from scanning
  (needs admin rights); that is your choice, nothing here does it.
- **Smart App Control** (Windows 11) may block unsigned programs such as the build
  tools or the built game. If it does, the build can't work on that PC. We don't
  recommend turning Smart App Control off: Windows can't turn it back on without a
  reinstall.
- Company PCs with application control (AppLocker, WDAC) usually block the build.

## When something fails

The window shows the reason and the last lines of the failing step. The full log is
`logs\build-<date>-<time>.log`: your Windows user name in paths is replaced by
`<user>`, and it contains no disc data. Attach it to an issue.

| Message | What to do |
|---|---|
| Wrong file: … is not the USA Redump dump … | only the USA `SLUS-00658` Redump dump works; the message says what didn't match |
| Wrong file: … is not a .cue or .chd file | pick the `.cue` (not an `.iso`), or a `.chd` |
| Wrong file: … has no .cue beside it | a `.bin` is used through its `.cue`: keep both in the same folder, with the same name |
| Wrong file: … can't be used … not from an .iso | the `.chd` was made from an `.iso`: make it from the Redump `.cue` + `.bin`, or pick the `.cue` |
| Downloading the build tools failed | check the internet connection, then build again |
| The build tools download is damaged | build again; it downloads them anew |
| The build failed: path too long … | move the game folder to a shorter path, e.g. `C:\Games\DeadBallZoneRecomp` |
| … on a network path / Windows doesn't let this program write in … | move the game folder to a folder on this PC that you own, e.g. `C:\Games` |
| The build failed: … | attach the log from `logs\` to an issue |

## Options (for scripts and advanced use)

```
DeadBallZone.exe                          start the game (the window if not built yet)
DeadBallZone.exe --setup                  the window, even when built (= Shift at start)
DeadBallZone.exe --prepare --disc=<file>  build without a window (your .cue or .chd)
DeadBallZone.exe [--disc=<cue>] [game arguments]
                                          start the game (with this disc) and arguments
DeadBallZone.exe --copy-saves-from=<folder|auto>
                                          copy memory cards and settings from an older
                                          version (never overwrites; auto = find it)
```

Options: `--data=<dir>` puts everything this program and the game write in one folder
(default: `RECOMPLAUNCHER_DATA` if set): the build tools and compile cache in
`<dir>\cache`, logs in `<dir>\logs`, the build in `<dir>\build` (with the game's
`settings.toml`, `keybinds.ini`, `input.ini` and `mods\state.toml`), memory cards in
`<dir>\saves`. The copy from an older version is not offered then. `--jobs=N` sets the number of
parallel compile jobs (default: from your CPU cores and free memory);
`--toolchain-zip=<zip>` uses a local copy of the pinned build tools ZIP instead of
downloading it; `--force` builds even when already built.

`--prepare` never opens a window or waits for input. It prints UTF-8 lines
`progress <0..1> <step>`, then exits 0. When the game is already built for this disc
and version it prints `progress 1 Already built` at once. A wrong file prints
`wrong-input game <reason>` and exits 3; any other failure exits non-zero with the
reason as the last line.
