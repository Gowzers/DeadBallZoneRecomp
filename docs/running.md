# Running and settings

Start `build-release/Dead_Ball_Zone.exe` (Linux: `build-release/Dead_Ball_Zone`). It
finds your disc in `disc/` through `prepared_disc/`, which the build writes; another
location: `--disc path/to/game.cue`. OpenBIOS
boots straight into the game, which reaches the language menu after the intro videos.

The game starts in borderless fullscreen. Alt+Return or Ctrl+F toggles it. Esc opens a
quit prompt.

## Settings (`build-release/settings.toml`)

Create the file next to the exe. Examples:

```toml
[video]
internal_resolution = "2x"   # "native", "1x", "2x", "4x" (default) ...
fullscreen = 0               # 0 windowed, 1 borderless (default), 2 exclusive
```

## Enhancements on and off (`build-release/mods/state.toml`)

Widescreen and the compact HUD are mods shipped with the port, both on by default.
Turn them off or adjust them in `mods/state.toml` next to the exe (delete the file to
return to the defaults; restart the game after editing):

```toml
format_version = 2

[[package]]
id = "dbz.enhancement.widescreen"
version = "1.0.0"

[[feature]]
package_id = "dbz.enhancement.widescreen"
id = "widescreen"
enabled = false                  # matches at 4:3

[[package]]
id = "dbz.enhancement.compact_hud"
version = "1.0.0"

[[feature]]
package_id = "dbz.enhancement.compact_hud"
id = "compact_hud"
enabled = true                   # false = original HUD layout
values = { top_margin = 10 }     # pixels from the top edge, 0-22 (22 = original)
```

A value outside 0–22 stops the start with "cannot launch with selected mods"; fix or
delete the file.

## Real-speed matches (the 30 fps lock)

The original match loop runs two logic ticks per drawn frame and relies on the
console taking two video frames to draw one. A guarded code patch makes each match
frame wait for two video frames, so a 1:00 quarter lasts one minute. Goal replays and
the sponsor card keep the game's own pacing. Details: [timing.md](timing.md).

To play without it: set `enabled = false` under `[[code_patch]]` in
`build-release/game.toml`, or start with the environment variable
`PSX_CODE_PATCHES=0`.

## Controls

### Keyboard (player 1, `build-release/keybinds.ini`)

| PS1 | Key | | PS1 | Key |
|---|---|---|---|---|
| D-pad | Arrow keys | | Start | Return |
| ✕ Cross | X | | Select | Right Shift |
| ○ Circle | S | | L1 / R1 | Q / W |
| □ Square | Z | | L2 / R2 | E / R |
| △ Triangle | A | | L3 / R3 | T / Y |

Edit `keybinds.ini` (SDL key names, an optional second binding after a comma) and
restart. The build creates it from `assets/keybinds.default.ini` only when the folder
has none, so your edits are kept. Player 2 has no keyboard binding by default.

### Gamepads (Xbox layout)

| Gamepad | PS1 | | Gamepad | PS1 |
|---|---|---|---|---|
| A | ✕ Cross | | LB / RB | L1 / R1 |
| B | ○ Circle | | LT / RT | L2 / R2 |
| X | □ Square | | Back / View | Select |
| Y | △ Triangle | | Start / Menu | Start |
| D-pad | D-pad | | Stick clicks | L3 / R3 |

The first connected gamepad is player 1, the second player 2 (reconnect to swap). The
keyboard stays live on player 1. At team select each player presses ✕ on their own
pad. The pad starts in digital mode, where the left stick also works as the D-pad.

### Hotkeys

| Key | Action |
|---|---|
| Alt+Return or Ctrl+F | Fullscreen |
| Esc (in play) | Quit prompt (arrows pick, Return confirms, Esc back, Y / N direct). Pad: Back + L3 |
| F5 / Shift+F5 | Quick save / quick load state |
| F7 | Save-state menu |
| F3 (pad: Misc) | Toggle analog mode |
| F6 | Scanlines |
| Tab (hold) / F9 | Fast forward (hold) / toggle |

## Memory cards

`saves/card1.mcd` and `card2.mcd` at the repo root, created on first start. Back them
up before experimenting.
