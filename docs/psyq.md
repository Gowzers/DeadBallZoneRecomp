# PsyQ SDK libraries in the three executables

Generated with `tools/psyq_scan.py` against
[lab313ru/psx_psyq_signatures](https://github.com/lab313ru/psx_psyq_signatures)
(SDK versions 2.6 to 4.7) and `tools/bios_calls.py`. Raw per-executable output is in
[`psyq/`](psyq/):

- `<exe>.objs.tsv`: every library object found (address, size, LIB/OBJ, which SDK
  versions match it byte for byte, strong/weak)
- `<exe>.funcs.tsv`: public functions inside those objects, with addresses
- `summary.txt`: per-library version summary
- `bios_calls.txt`: BIOS A0/B0/C0 call thunks

To regenerate, clone the signatures and run:
```
python3 -I tools/psyq_scan.py --sigs <sigs-clone> --out-dir docs/psyq \
    disc/files/SLUS_006.58 disc/files/DBZ/FEND.EXE disc/files/GAME.EXE
```

## Result

| Executable | SDK | Evidence |
|---|---|---|
| `SLUS_006.58` (boot loader) | **PsyQ 4.3** | LIBCD matches 4.3 only; LIBGPU 4.2/4.3; LIBETC 4.3+ |
| `FEND.EXE` (front end) | **PsyQ 4.3** | LIBCD and LIBGTE match 4.3 only; everything else is consistent with 4.3 |
| `GAME.EXE` (in-game) | **PsyQ 4.1** | LIBGPU and LIBGTE match 4.1 only; LIBCD, LIBETC and LIBSPU 4.1/4.2. One outlier, see below |

The source revision strings embedded in the libraries back this up. SLUS and FEND were
linked together against one SDK release, and GAME was linked against an older one:

| Library source file | SLUS + FEND | GAME |
|---|---|---|
| libcd `bios.c` | `1.86 1997/03/28` | `1.86 1997/03/28` |
| libetc `intr.c` | `1.75 1997/02/07` | `1.76 1997/02/12` |
| libgpu `sys.c` | `1.140 1998/01/12` | `1.135 1997/09/02` |

**Outlier:** in GAME.EXE, LIBPAD `PDMAIINI.OBJ` (0x110 bytes at 0x80069290, found at one
address only) matches only the 4.6/4.7 signatures. The signature set has LIBPAD only from
4.2 onward. The likely explanation is a libpad that Sony distributed separately, whose
object is byte-identical to later SDKs. It does not mean the whole game uses SDK 4.6.

## Libraries found (public functions, strong matches only)

| Library | SLUS | FEND | GAME |
|---|---|---|---|
| LIBAPI (BIOS wrappers, events) | 5 | 16 | 5 |
| LIBC / LIBC2 | – | 3 | – |
| LIBCD (CD-ROM, CdSearchFile, CdRead) | 42 | 52 | 42 |
| LIBDS (newer CD library) | – | 4 | – |
| LIBETC (VSync, interrupts) | 13 | 13 | 13 |
| LIBGPU | 39 | 45 | 82 |
| LIBGS | – | 1 | 2 |
| LIBGTE (geometry coprocessor) | – | 27 | 15 |
| LIBPRESS (MDEC, used for FMV) | – | 12 | – |
| LIBSPU | – | 35 | 35 |
| LIBSND | – | 2 | weak only |
| LIBCARD (memory card) | – | 8 | – |
| LIBTAP (multitap, "PS-X Control TAP Driver Ver 3.0") | – | 6 | – |
| LIBPAD | – | – | 2 |
| SN start-up (`8MBYTE.OBJ`, LIBSN) | 7 | – | – |

Library code takes up 28.8% of SLUS, 4.1% of FEND and 3.1% of GAME. In the two big
executables most of the 1.6 MB is game code and data. Library objects sit in one block
per executable: FEND 0x80053440–0x800645F0, GAME 0x80021D5C–0x80069290.

## How the chain works (from BIOS calls)

- **Only SLUS_006.58 calls `Exec` (A(43h)).** It also contains `CdSearchFile` and
  `CdRead`, `_96_remove`, the strings `GAME.PAK` and `FEND.EXE` at 0x80010000 and
  0x8001000C, and an `"RNC"` string at 0x8001F5C0.
- FEND.EXE and GAME.EXE have **no `Exec` thunk**.
- SLUS is a resident loader loop. It reads FEND.EXE,
  or reads GAME.PAK and unpacks it in RAM, then `Exec`s it and gets control back when
  that program's `main` returns. Runs of the port confirm it: the loader unpacks
  GAME.PAK in RAM (byte-identical to `tools/rnc_unpack.py`'s output), starts it, and
  loads the front end again after a match.
- FEND and GAME both load at 0x80020000. SLUS's own image runs to 0x800297CA, so its
  top ~38 KB is overwritten on every load. The loader's live code and data must be
  below 0x80020000.
- FEND uses the BIOS file API (`open`, `read`, `firstfile`, `nextfile`) and the
  memory-card calls. GAME has neither, so saving happens in the front end.

## Caveats

- Matches are exact, masked-byte matches of whole object text sections. An object that
  matches at more than one address is discarded, since a library object is linked once.
  Hits under 64 bytes are marked `weak` and don't count towards the version vote.
- Library code that the game modified, or that isn't in the signature set, is not found.
  LIBSND is especially fragmented (many tiny objects), so it's under-reported.
