# Widescreen and compact HUD

Both are trusted static plugins in `src/`, enabled by the mod packages in
`mods/preloaded/packages/`. Addresses below are in the in-game executable (`GAME.EXE`,
loaded at `0x80020000`) unless marked otherwise.

## Decisions

- Fixed 16:9 only; the front end (menus) stays 4:3.
- The wider view is a gameplay change (you see more of the arena); accepted.
- The match HUD moves to the wide corners; the off-screen ball/player indicator is
  pinned to the new wide edges.
- One shared screen for two players (the game has no split screen).

## How it works

**Activation.** The framework's widescreen system is mod-owned: `game.toml`'s aspect
setting alone does nothing. `src/dbz_widescreen.c` calls the mod API to select a fixed
16:9 display aspect when its feature is enabled.

**Rendering.** The framework's *native-wide* mode renders extra columns on both sides
into a wider surface. During matches the game draws at 512×240 with a fixed
projection, so the reveal is 85 columns per side. At 4:3 everything is an exact
identity.

**When it applies.** `game.toml [widescreen]` gates native-wide on a game-state value
(`gameplay_state_addr` / `gameplay_state_values`): only the match is wide. The game's
2D screens between goals (the blue wipe and the sponsor card) are presented at 4:3
while the game's interstitial flag is set (framework patch 0011, a native 4:3 veto
evaluated per drawn buffer).

**Objects at the edges.** The game skips players, shadows, lamp glows and the two
player markers when they are outside its 4:3 screen. Those screen-edge tests are
widened by the live margin (the number of revealed columns) at code sites listed in
`game.toml [widescreen.cull]`. Each site is guarded by its original instruction word,
and the front end, which loads at the same address, was checked not to match any of
them. The site kinds come from the framework, plus one we added (`blez_sites`,
framework patch 0007). `tools/ws_bandcull.py` measures how many objects are still
rejected inside the 16:9 view (result: none for all four functions).

**HUD at the corners.** `src/dbz_hud_map.h` maps the match HUD's GPU packets (team
names, scores, energy bars, clock, quarter, weapon icons). The plugin marks them so
the framework shifts left-side elements to the left wide edge and right-side elements
to the right one. The translucent top band is a Gouraud quad; framework patch 0008
lets the reveal-edge logic stretch it across the full width.

**Bottom message bar.** The replay, scorer and demo messages are HUD packets too, but
they stay centred with their bar, and the compact HUD does not raise them. `tools/ws_msgbar_check.py` checks that the text and
the ball icon stay inside the bar (run it after changing either plugin).

## Compact HUD

`src/dbz_compact_hud.c` raises the match HUD into the overscan margin: it sits
`top_margin` pixels below the top of the game's 240-line frame (default 6; 22 is the
original layout), and the top band is shortened to match. It uses the framework's
vertical HUD offset service (framework patch 0010) and works at 4:3 and 16:9.

## Known differences

- With widescreen on, a match plays out differently from the same inputs at 4:3:
  objects the game used to skip are now processed, which changes timing and random
  sequences. Both are valid playthroughs.
- The game's 2D loading screens are presented wide with black side bands.
