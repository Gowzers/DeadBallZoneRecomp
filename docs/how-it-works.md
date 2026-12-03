# How it works

## The disc's programs

| File | Role | Notes |
|---|---|---|
| `SLUS_006.58` | boot loader (PsyQ 4.3) | resident: loads the front end, or unpacks the in-game program, starts it, and gets control back when it returns |
| `DBZ/FEND.EXE` | front end: menus, videos, memory card (PsyQ 4.3) | loads at `0x80020000` |
| `DBZ/GAME.PAK` | in-game program, RNC ProPack method 2 packed (PsyQ 4.1) | unpacks to `GAME.EXE`, also loading at `0x80020000` |

The front end and the in-game program replace each other at the same address, and both
overwrite the top of the loader's own image. Library details: [psyq.md](psyq.md).

## Recompilation

PSXRecomp translates MIPS R3000A machine code into C functions that operate on an
emulated CPU state. Each recompiled function charges the guest cycles its instructions
would take, so timers, video frames and interrupts keep their timing relationships.

- **The boot loader** is the title's boot executable (`game.toml [game] exe`). It is
  translated from the entry point, the seeds in `seeds/ghidra_funcs.txt` and the
  direct calls they reach (`[recompiler] discovery = "reachable"`). Its data area and
  a packed image at its top are never treated as code.
- **The front end and the in-game program** are overlays: code that appears in RAM at
  run time. `aot/overlays.json` describes them as fixed-address images taken from the
  disc (the in-game program after unpacking, which needs the framework's RNC prepared-
  file method, patch 0002) and Generate translates them ahead of time into one static
  unit (`generated/overlays_static.c`). At run time each translated region is used only
  if the bytes in RAM match the ones it was translated from; anything else, and the
  three small regions that rewrite themselves or live in kernel RAM, runs on the
  framework's interpreter.
- **The BIOS** is OpenBIOS, itself statically recompiled by the framework.

The runtime emulates the GPU (with a drawing-time model, see [timing.md](timing.md)),
sound, CD-ROM with XA audio and video, MDEC, pads and memory cards, and renders through
OpenGL at higher internal resolutions.

## What this repository adds

- `game.toml`: disc identity and the original-disc policy, recompiler settings,
  runtime defaults, the 30 fps match lock, widescreen sites.
- `aot/overlays.json`: the overlay images and the guarded words of the lock's static
  variant.
- `src/`: the widescreen and compact HUD plugins ([widescreen.md](widescreen.md)).
- `patches/psxrecomp/`: our framework changes, also on the `dbz-local` branch of the
  submodule ([developing.md](developing.md)).
- `tools/`: disc extraction, analysis, test and measurement tools.

## Why nothing of the game is in this repository

Translated code is a derived work of the game. It is produced on your machine by the
build and stays there (`generated/` is ignored by git). The configuration here holds
addresses, checksums and a handful of original instruction words used only as guards
(a wrong or modified disc is refused instead of patched blindly).
