# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.1.0] - 2026-12-12

### Added
- The app version is shown in the startup console line, in `--version`, in
  `/api/state`, at the bottom of the application menu, and in
  `BUILD-MANIFEST.json`, which is now `{"version": ..., "files": {...}}`.
  `tools/validate_release.py` accepts both manifest layouts.
- `photoreview.__version__` is now `1.0.0`.
- Keyboard map search: after a search, the first result is highlighted and focus stays in the search box. Arrow keys move the highlight, the first Enter selects the highlighted place, and a second Enter moves the map there. Mouse clicks still go there immediately. The search box and its results now use combobox/listbox roles for screen readers.
- Recent map searches: the last five places you jumped to appear as buttons under the map search box. Clicking one returns to that place. They are saved with the project as the new `recent_places` setting (validated, up to 10), and **×** clears them.
- Grid scroll month indicator: the media toolbar shows the month of the first item in view (for example "June 2020", or "Unknown date") and updates it as you scroll. It is announced politely to screen readers.
- Copy metadata from a file: in the batch editor, **Copy from a file…** copies date, time, location and/or place & country from one chosen file in the selection to the others. A per-file preview (old → new, already matches, skipped) is shown before saving. Changes are staged like other edits.
- Drop photos on the map: in Map + photos, drag a grid card (or the whole selection, if the card is selected) onto the map. A pin follows the pointer and the map shows a drop outline. Dropping opens **Set location** with the coordinates filled in and a per-item old → new preview; nothing is saved until you confirm.
- Background action queue: analysis and verified writes run as queued background jobs, one at a time. A **Jobs** panel in the header shows queued/running/finished jobs with progress, lets you remove queued jobs and cancel a running analysis. Starting work while a job runs queues it instead of failing. During analysis, editing, notes, removals and change previews stay available (server-side route allowlist); writes still pause editing. Queued writes keep the approved plans and re-verify item versions, file signatures and duplicate decisions when they start.
### Changed
- Video duration in grid: compact grid cards now show the duration (for example `▶ 2:05`) in the thumbnail's bottom-right corner instead of a bare ▶ icon. Videos with no known duration keep a plain ▶ marker.
- Media type selection: the media type menu in the filter row now offers All media, Photos (editable stills), Videos, GIFs & animations, and Other formats (RAW, HEIC/AVIF, BMP, MPO…). Choosing a type no longer adds a "Media: …" chip. Items carry a new `media_kind` field, and the server rejects unknown media filter values.
- Updating indicator: view refreshes now show a persistent inline status ("Updating view…" with a spinner) at the right of the queue bar, plus a thin animated progress line. It appears after 120 ms, so instant refreshes don't flicker, and stays at least 450 ms. Grid and map are marked aria-busy. No controls are disabled and no dialog opens. The floating notice is now used only outside a library. Reduced-motion users get static versions.
- More convenient duplicate removal: duplicate comparisons now include a decision list showing every file's role (Keeper / Will be queued for removal / Queued for removal / Kept / In removal queue). Each row has Make keeper, Remove, Not a duplicate, and a per-item Unqueue that cancels a pending removal before writing. A keeper that is also in the removal queue shows a named conflict with Unqueue and "Keep … instead" buttons, and blocks Keep this version until resolved.
### Fixed
- Year filters with context: with **Show context** on, the selected year (or day/period) now narrows the context items as well as the matches. Previously context ignored the year and showed the whole scope. The "Other" count, map markers, cluster lists and Shift-range selection follow the same rule.

## [1.0.0] - 2026-12-08

### Added
- Recovered baseline. It matches the portable build of 2026-12-08.

### Notes
- The original source tree was lost. This release's Python source was rebuilt
  from the shipped bytecode and verified identical to it, module by module
  (see `RECOVERY.md`). Comments and formatting were reconstructed. The
  baseline still reported its old internal version `0.1.0`.

[Unreleased]: https://github.com/vasvaska/PhotoReviewer/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/vasvaska/PhotoReviewer/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/vasvaska/PhotoReviewer/releases/tag/v1.0.0
