# One-click builder (Windows)

`Build.bat` builds the game from your own disc without you installing anything by
hand. It uses the same compiler as the manual build in [building.md](building.md)
(MSYS2 with gcc), pinned to the exact package versions we tested.

## What you need

- Windows 10 or 11, 64-bit. No admin rights.
- Your disc as `.cue` + `.bin`: the USA disc `SLUS-00658` (the Redump dump; checksums
  in the [README](../README.md)).
- About **5 GB** of free disk space on the first run (MSYS2 1.9 GB once installed, more
  while it installs; the build 0.9 GB; the disc copy 0.4 GB; some margin), less on later
  runs.
- An internet connection on the first run: about **0.35 GB** of downloads (MSYS2 and
  the compiler packages 0.33 GB, plus SDL3 and two small libraries during the build).
  Later rebuilds download nothing.

## Steps

1. Download `DeadBallZoneRecomp-v<version>-windows.zip` from the Releases page.
2. **Unblock it first**: right-click the ZIP → Properties → tick **Unblock** → OK. This
   stops Windows warning about every file inside (see below).
3. Extract it to a **short folder without spaces or accents**, for example
   `C:\Games\DeadBallZoneRecomp`. Not inside OneDrive, Program Files or a network
   drive. The builder checks this and offers to copy the folder to
   `C:\DBZRecomp\` if needed.
4. Double-click **`Build.bat`**. A window lists what will happen and asks to continue.
5. Pick your `.cue` in the file dialog. Its `.bin` must be next to it.
6. Wait. The window shows each step: toolchain (first run only), disc, build. The
   first run took **11 to 15 minutes** on our test PC (a 28-thread desktop CPU and a
   fast connection: toolchain about 7 minutes, build 4 to 7 minutes); a slower PC or
   connection takes longer. A later rebuild took about a minute, an update to a new version
   about 4 minutes.
7. At the end a **Dead Ball Zone** shortcut is on your desktop, and the builder offers
   to start the game.

## Where everything goes

| What | Where |
|---|---|
| The game, its build files, your memory cards (`saves\`), logs (`logs\`) | the folder you extracted |
| A copy of your `.cue` and `.bin` | `disc\` in that folder (your original stays where it is) |
| MSYS2 (compiler, Python, CMake), shared by all versions of this builder | `%LOCALAPPDATA%\DeadBallZoneRecomp\msys64` (if your user name has spaces or accents: `C:\DBZRecomp\shared\msys64`) |
| Builder state (which disc each install used) | `%LOCALAPPDATA%\DeadBallZoneRecomp\builder.json` |
| Shortcut | your desktop, `Dead Ball Zone` |

Nothing goes into Program Files, the registry, the Start menu or your PATH, and the
builder never changes Windows or antivirus settings.

## Running it again

Double-click `Build.bat` again. When the folder already has a build you get a menu:

1. **Rebuild**: after a change; reuses MSYS2 and the disc.
2. **Use a different disc**: picks a new `.cue`. The builder removes only the copies
   it made itself in `disc\`; files you put there yourself are left alone (it stops
   and lists them).
3. **Repair the toolchain**: reinstalls the pinned MSYS2 packages, then rebuilds. Use
   it after an interrupted first run or if the build complains about missing tools.

An interrupted run (closed window, crash, power cut) is safe: run `Build.bat` again;
finished downloads and the disc copy are checked and reused.

## Updating to a new version

Extract the new ZIP to a **new folder** and run its `Build.bat`. It reuses MSYS2 when the
pinned versions are unchanged (otherwise it updates it) and offers to copy your memory
cards (`saves\`), `settings.toml`, `keybinds.ini` and mod settings from the previous
folder. Delete the old folder afterwards.

## Low on disk space

`Build.bat -InPlace` reads the disc where it is instead of copying it (saves 0.4 GB).
Then don't move or rename your `.cue`/`.bin` afterwards, or run `Build.bat` again
with "Use a different disc".

## Removing everything

1. Delete the game folder (keep `saves\` if you want your memory cards).
2. Delete `%LOCALAPPDATA%\DeadBallZoneRecomp` (MSYS2 and the builder state; paste the
   path into Explorer's address bar). Skip this if another version of the game still
   uses it. If the builder used `C:\DBZRecomp\shared`, delete that instead.
3. Delete the `Dead Ball Zone` shortcut on the desktop.

## Windows warnings and antivirus

- **"Windows protected your PC"** (SmartScreen) when starting `Build.bat`: happens when
  the ZIP wasn't unblocked before extracting. Click **More info → Run anyway**, or
  delete the folder, unblock the ZIP and extract again.
- **Microsoft Defender** scans every file the build writes, which slows it down, and
  it may quarantine the newly built `Dead_Ball_Zone.exe` (it is new and unsigned on
  every PC). If the game exe disappears: Windows Security → Virus & threat protection →
  Protection history → restore it. You may exclude the game folder from scanning
  (needs admin rights); that is your choice, the builder never does it.
- **Smart App Control** (Windows 11) may block unsigned programs such as MSYS2's tools
  or the built game. If it does, the builder can't work on that PC. We don't recommend
  turning Smart App Control off: Windows can't turn it back on without a reinstall.
- Company PCs with application control (AppLocker, WDAC) usually block the build.

## When something fails

The window names the failing step and the log file, `logs\builder-<date>.txt` (and
`logs\build-<date>.txt` for the build itself). Your Windows user name and PC name are
replaced by placeholders in both, and they contain no disc data. Attach them to an
issue.

| Message | What to do |
|---|---|
| not the supported disc | only the USA `SLUS-00658` Redump dump works |
| Could not download … | check the internet connection, run `Build.bat` again |
| Not enough disk space | free space, or use `-InPlace` |
| The game folder's path doesn't work | move it to a short path without spaces or accents |
| A file was blocked | antivirus; see above |

## Options (for scripts and advanced use)

`Build.bat [-Disc file.cue] [-InPlace] [-Action rebuild|disc|repair]
[-ImportFrom old-folder] [-SharedDir folder] [-Yes] [-NoShortcut] [-NoStart]`.
`-Yes` asks nothing and fails instead of asking; with it, set
`DBZ_BUILDER_NOPAUSE=1` to skip the final "Press any key".
