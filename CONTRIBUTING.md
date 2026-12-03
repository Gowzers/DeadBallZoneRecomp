# Contributing

Bug reports and pull requests are welcome.

## Ground rules

- **No game material.** Never attach or commit disc images, files extracted from the
  disc, `generated/` C, BIOS images, memory cards, save states, screenshots, video or
  audio of the game, disassembly listings or hex dumps. Addresses, checksums and short
  descriptions of behaviour are fine. Issues or pull requests asking for or containing
  a disc image are closed.
- **No GPL-derived code or values.** The framework is PolyForm Noncommercial and this
  repository is MIT; code or constants copied from GPL emulators can't go in either.
  Comparing an emulator's observable output is fine.
- Only the USA disc (SLUS-00658) is supported.

## Pull requests

- Keep tools portable: Python stdlib (unless the tool already depends on something),
  `pathlib`, explicit `encoding=`, no shell-only scripts, nothing that assumes Linux or
  Windows paths.
- Test with `tools/scripted_run.py` (fresh blank memory cards), never with your own
  `saves/`. For timing-sensitive changes, compare two runs with
  `tools/dbgtrace.py fingerprint` and `tools/parity_diff.py` ([docs/timing.md](docs/timing.md)).
- After changing `aot/overlays.json`, run the overlay gate in
  [docs/developing.md](docs/developing.md) before a full regenerate.
- After changing a `[[code_patch]]` or its `guarded_words`, run
  `python -I tools/check_code_patches.py --exe prepared_disc/files/GAME.EXE`
  (made with `extract_disc.py` and `rnc_unpack.py`, see docs/developing.md).
- After changing the HUD plugins, run `tools/ws_msgbar_check.py`.
- Framework changes go into the `psxrecomp` submodule as clean commits on
  `dbz-local`, exported to `patches/psxrecomp/` (see docs/developing.md).

By contributing you agree that your contribution to this repository is licensed MIT,
and a contribution to the framework submodule under the framework's license.
