# Timing: real-speed matches, the GPU model, parity tests

## The 30 fps match lock

**Problem.** The game's match loop has no wait for the video frame. It runs two logic
ticks per drawn frame however long that frame took, so the match clock keeps real
time only if a frame costs exactly two video frames, as it does on a console. The
recompiled CPU is still faster than the console's (its cycle model is incomplete), so
without help a 1:00 quarter lasts about 44 seconds (DuckStation, as a reference: about
55; a console: 60).

**Fix.** `game.toml [[code_patch]] match_30fps_lock` changes one call in the game's
frame routine to call a 12-instruction stub of ours, placed in 13 unused padding words
between two library objects. The stub waits for drawing to finish and then for the
second video frame. While the game's replay flag is set it returns right after the
drawing wait, so goal replays and the sponsor card keep the game's own pacing.

**Safety.** The patch is applied when the in-game executable starts, and only if every
word it touches still holds its original value (one call instruction and twelve zero
words, listed as `expected` in `game.toml`); otherwise it prints "not applied" and the
game runs unpatched. The static overlay build carries the patched variant as well
(`aot/overlays.json`, the same words as `guarded_words`).
`tools/check_code_patches.py` checks that both lists agree, and with
`--exe disc/files/GAME.EXE` that the expected words are the original ones.

**Result.** 60 video frames per clock second in every measured step (1UP match and
attract demo); every match frame exactly 2.0 video frames.

## GPU drawing time (framework patch 0004)

The framework normally treats drawing as instant. Patch 0004 gives every GPU command a
duration, so code that waits for the GPU (DrawSync, status polls, the end of a display
list DMA) sees drawing take time:

- costs from PSX-SPX "GPU Rendering Timings" and "GPU Texture Caching" (new GPU):
  polygon setup, per-line and per-pixel costs for polygons, rectangles and lines,
  fills, VRAM copies, a simulated texture cache and CLUT cache;
- terms PSX-SPX gives no figure for, measured as a black box against DuckStation with
  `tools/gpu_bench.py`: a fixed time per drawing command (polygon 50 clocks,
  rectangle 51, VRAM copy 51, line 62, fill 10) and the linked-list DMA cost per node
  (12 clocks per header, 10 more before a node's first word, then 1 per word). The
  bench found no extra time outside vblank.

No code or values from GPL emulators are used; emulators are compared only by their
outputs. With the 30 fps lock on, live match speed does not depend on this model; goal
replays (which run unlocked) do: their camera angles take about 328 / 424 / 330 video
frames against DuckStation's 376 / 476 / 370 for a comparable replay.

### The bench

`tools/gpu_bench.py build OUT` assembles a small PS-X EXE (our own code, no SDK) and a
boot disc image. The program draws controlled primitive streams through linked-list
DMA and stores timer readings. The same EXE runs in DuckStation (results read over its
GDB server) and in the framework's conformance runtime; `compare` prints both. Sets:
`main` (a primitive mix, started in vblank and mid-frame) and `sweep` (per packet, per
word, per command, per line and per pixel).

## Parity and reproducibility

Every test run goes through `tools/scripted_run.py`: fresh blank memory cards in a
temporary folder, background overlay compilation off, and a refusal to run a build
tree that holds runtime-compiled overlay shards (they change guest timing). Two runs of
the same input script are then frame-for-frame identical, and Windows and Linux builds
reach the same guest state.

Compare two runs with the debug-tools build (`--debug-tools` in `build_local.py`):

```
python tools/scripted_run.py --exe build-dbg/Dead_Ball_Zone --debug-server \
    --script tests/input_scripts/match_goal.txt -- --exit-at-frame 11400 &
python tools/dbgtrace.py fingerprint 11300 a.json
# ... same on the other build, then:
python tools/parity_diff.py fingerprint a.json b.json
```

`parity_diff.py fingerprint` names the first frame where the runs part;
`dbgtrace.py record` and `parity_diff.py record` then find the first differing memory
access inside that frame.

Other measurements: `dbgtrace.py clock` (video frames per match-clock second),
`frames --split` (CPU part and GPU wait per frame), `replay` (sponsor card length and
replay steps per video frame), and the DuckStation counterparts `tools/ds_refclock.py`
and `tools/ds_replay_pace.py` (run with a Windows Python against DuckStation's GDB
server).
