# Source recovery notes (2026-12-12)

The original source tree was deleted by accident.
I rebuilt this tree from the last portable build (exe built 2026-12-08 20:21):

- `photoreview/*.py` was reconstructed from the compiled bytecode in the build's
  `PYZ-00.pyz` (Python 3.11). Every one of the 26 modules compiles to bytecode
  identical to the shipped build: all 536 code objects compared on code,
  constants, names, variables, flags and exception tables.
- Docstrings and logic are exact. Comments, blank lines and formatting are not
  stored in bytecode, so they were rebuilt from Codex session logs where
  available and rewritten by hand elsewhere. One legacy module-level string
  in `preservation/video_metadata.py` could not be recovered and has a
  placeholder.
- `photoreview/web/` was copied from the build's `_internal/photoreview/web`.
- `tests/`, `tools/`, `reference/`, the docs and `build/PhotoReview.spec`
  were copied from the surviving project folder.

Validation at the baseline commit: `python -m unittest discover -s tests -v`
ran 125 tests, all OK. `node tests/{feedback,gallery,layout}_unit.cjs` and
`node --check photoreview/web/app.js` passed. The browser_*.cjs tests were not run.

Local-only files (not in git): `VALIDATION.json` and `reference/` hold
evidence from the real photo library and stay on the owner's disk.
