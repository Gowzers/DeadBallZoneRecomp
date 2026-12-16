# Third-party notices

## In this repository

- `tools/rnc_unpack.py` is our own Python implementation of RNC ProPack method 2
  decompression, written with lab313ru's
  [rnc_propack_source](https://github.com/lab313ru/rnc_propack_source) as format
  reference. Credit to Dr. MefistO (lab313ru).
- `tools/psyq_scan.py` reads lab313ru's
  [psx_psyq_signatures](https://github.com/lab313ru/psx_psyq_signatures) JSON set,
  which you clone separately; no signatures are included here.
- `tools/disasm.py` uses [rabbitizer](https://github.com/Decompollaborate/rabbitizer)
  (MIT), vendored in the framework.

## In a built game

A build links the PSXRecomp framework (`psxrecomp/`, PolyForm Noncommercial 1.0.0
plus `psxrecomp/PERMISSIONS.md`) and the libraries it bundles or uses: OpenBIOS (MIT),
SDL 3 (zlib), json11 (MIT), libchdr (BSD-3-Clause) with its decompressors, zlib, and
others. The full list, with notices, is the framework's
[THIRD_PARTY_ATTRIBUTION.md](psxrecomp/THIRD_PARTY_ATTRIBUTION.md); the license texts
the build stages are in `psxrecomp/runtime/licenses/`. Keep them with any copy of the
built game you pass on.

The release ZIP also carries libwebp's unmodified source archive (BSD-3-Clause) in
`psxrecomp/third_party/`, so the build downloads nothing but the compiler toolchain.

## References (no code or values taken)

- [PSX-SPX](https://problemkaputt.de/psx-spx.htm) by Martin Korth: hardware
  documentation, source of the GPU drawing costs in framework patch 0004.
- [DuckStation](https://github.com/stenzek/duckstation): run unmodified as a black-box
  reference; only its observable outputs were compared.
