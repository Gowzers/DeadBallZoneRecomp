# Developing

## Layout

| Path | What |
|---|---|
| `game.toml`, `game_options.toml` | title configuration (staged next to the exe by the build) |
| `aot/overlays.json` | static overlay profile (front end + in-game program) |
| `seeds/ghidra_funcs.txt` | extra entry points for the boot loader (one hex PC per line) |
| `symbols.toml` → `psx_symbols.h` | named addresses (`python tools/sync_symbols.py`) |
| `src/` | trusted mod plugins: widescreen, compact HUD, shared HUD map |
| `mods/preloaded/` | the mod packages that enable the plugins |
| `assets/` | icon, default key bindings |
| `cmake/` | small build helpers |
| `launcher/` | `DeadBallZone.exe`, the player's program (Win32 C, standalone CMake project; [builder.md](builder.md)) |
| `tests/input_scripts/` | scripted inputs for reproducible runs |
| `tools/` | Python tools (stdlib unless noted) |
| `patches/psxrecomp/` | our framework patches (see below) |
| `psxrecomp/` | the framework, a submodule on branch `dbz-local` |
| `disc/` | your `.cue` and `.bin`, read-only (only `README.txt` and `.gitkeep` are tracked): **never committed** |
| `prepared_disc/` | written by the build from your disc: boot files, a cue pointing at `disc/`, and files you extract for development: **never committed** |
| `generated/` | translated game C: **never committed** |

## Rules

- Nothing from `disc/`, `prepared_disc/` or `generated/` is ever committed, and no game data is pasted
  into tracked files: no disassembly listings, hex dumps, screenshots or audio.
  Addresses, checksums and short notes about behaviour are fine.
- Test runs use `tools/scripted_run.py`: fresh blank memory cards, background overlay
  compilation off. Never run tests on your own `saves/`.
- Tools stay portable (Windows and Linux): Python stdlib, `pathlib`, explicit
  encodings, no shell-only scripts.

## Tools

| Tool | Purpose |
|---|---|
| `build_local.py` | verify, generate, compile ([building.md](building.md)) |
| `check_build_args.py` | `build_local.py`'s CMake configure arguments still match the framework's `rebuild`; run by `tools/git-hooks/pre-commit` when the `psxrecomp` pin changes (`git config core.hooksPath tools/git-hooks`) |
| `measure_build.py` | wall time, CPU time and peak memory of a command (configure, build) |
| `extract_disc.py` | ISO9660 / CD-XA extractor: `python -I tools/extract_disc.py disc/<image>.bin prepared_disc/files` |
| `rnc_unpack.py` | RNC ProPack method 2 unpacker (checks both CRCs): `python -I tools/rnc_unpack.py prepared_disc/files/DBZ/GAME.PAK prepared_disc/files/GAME.EXE` |
| `psxexe.py`, `bios_calls.py`, `psyq_scan.py`, `psyq_to_project.py`, `disasm.py` | PS-X EXE headers, BIOS call thunks, PsyQ library detection, symbols, disassembly (rabbitizer) |
| `sync_symbols.py` | `symbols.toml` → `psx_symbols.h` |
| `check_code_patches.py` | the 30 fps lock's words in `game.toml` and `aot/overlays.json` agree (and are original, with `--exe prepared_disc/files/GAME.EXE`, made by the two tools above) |
| `scripted_run.py` | every test run: blank cards, input script, captures, debug server |
| `dbgtrace.py`, `parity_diff.py` | traces, timing measurements and parity comparison over the debug server ([timing.md](timing.md)) |
| `ds_refclock.py`, `ds_replay_pace.py` | the same measurements in DuckStation (GDB server) |
| `gpu_bench.py` | black-box GPU timing bench (DuckStation vs the framework) |
| `ws_bandcull.py`, `ws_msgbar_check.py` | widescreen checks: objects culled inside the wide view; the bottom message bar |

Python that reads disc data should run isolated: `python -I`.

## Debug build

`python tools/build_local.py --debug-tools` builds `build-dbg/` with the runtime's
TCP debug server, used by `dbgtrace.py`. Start it through `scripted_run.py
--debug-server`.

## Before a full regenerate: the overlay gate

Every disc file that is a PS-X EXE is also picked up by the framework's generic overlay
detector. The front end and the in-game program are owned by bounded images in
`aot/overlays.json` and listed in `generic_exclude_files`; without that, the static
build would compile tens of thousands of fragments. After editing the profile, run the
framework's `tools/aot_overlay_pipeline.py extract` (seconds) and check that no
unexpected generic records appear and that each image's dispatch entries stay well
under ~5,000 (front end ~1,280, in-game ~1,250).

## The framework and our patches

`psxrecomp/` is a fork of [PSXRecomp](https://github.com/RetroPortingToolKit/psxrecomp)
at upstream `c6d850a`, plus the patches in `patches/psxrecomp/` on branch `dbz-local`:

| Patch | Change |
|---|---|
| 0001 | recompiler test tree: configure and build fixes |
| 0002 | `rnc_propack` prepared-file method (RNC ProPack method 2) |
| 0003 | `PSX_AUDIO_BUFFER_REPORT` audio-latency diagnostic |
| 0004 | GPU drawing-time model (PSX-SPX costs plus measured terms) |
| 0005 | DMA test fixture for 0004 |
| 0006 | guarded title code patches `[[code_patch]]` and `guarded_words` |
| 0007 | widescreen `blez_sites` cull kind |
| 0008 | Gouraud reveal-edge quads |
| 0009 | title fullscreen default and Esc quit prompt |
| 0010 | vertical HUD offsets for mods |
| 0011 | native 4:3 veto predicate for mods |

Framework changes are made as clean commits on `dbz-local` and exported with
`git -C psxrecomp format-patch c6d850a..dbz-local -o ../patches/psxrecomp`. To rebuild
the branch from upstream: `git checkout c6d850a && git am ../patches/psxrecomp/*.patch`.
We intend to offer the generic patches upstream.

The framework's own `psxrecomp/CLAUDE.md` and `psxrecomp/AGENTS.md` are rules for developing the framework
itself; they don't govern this repository.
