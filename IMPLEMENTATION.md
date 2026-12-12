# Implementation status — 29 November 2026

Implemented in `photoreview/`:

- External removal reconciliation settles missing queued files and missing recovery sets without mistaking unavailable drives for deletions. Restore preflight avoids stale restoring journals; scans surface returned files; absent confirmed removals no longer block other writes. Notes and unrelated annotations remain intact.
- Completed projects offer bulk Remove from drive for recorded recovery copies, with a paged file review, revision-bound confirmation, retained completion status, and refreshed handoff reports. Library media, original backups, and untracked recovery files are excluded.
- Recovery offers an explicit, token-bound Delete for real review with checkbox confirmation, recovery-root-only paths, file integrity checks, durable per-file deletion state, retryable failures, and history. Purging already-restored copies keeps source files visible.

- Video playback selects direct compatible MP4, lossless H.264 container remux, or a normalized H.264/yuv420p/AAC preview. Background preparation exposes progress, errors, and compatible retry, uses atomic versioned caches, supports seek byte ranges, and cancels per-viewer work on close or app/project shutdown. Real-library checks cover 23 videos and browser playback/seeking of a 2½-hour recording without touching originals.

- Manual original-backup cleanup prompt after successful verified writes, with exact-folder opening and a recheck; no automatic deletion and recovery copies remain separate.
- Not a duplicate is directly available on grid cards and in comparison headers, including ordinary selected-photo comparisons. Visible keyboard/touch controls classify without opening a preview or metadata and preserve reversible decisions and unsaved annotations.
- Grid and comparison images expand on double-click; comparison images also support Enter. Background clicks dismiss only the top preview, preserving comparison choices and unsaved edits; drag gestures and media controls do not dismiss it. Grid click arbitration protects double-clicks from inspector reflow while preserving Shift selection and immediate keyboard/touch detail access.
- Image-first comparison uses two full-size photo panes, fit/pixel-accurate zoom, pointer-anchored wheel zoom, linked/independent normalized pan, A/B switching, group filmstrip navigation with persistent keeper/target choices, optional metadata, labelled unsupported-format previews, and playback without leaving comparison.
- Complete/Reopen project with pending-work checks, explicit retention of unresolved duplicate candidates, physical storage counts/sizes, paged file lists, known-folder opening/copying, and JSON/CSV/text handoff reports. Completion keeps media in place, reopens on later annotations, and can close/release a project for moving the complete project archive. Recent libraries show completed status; recovery remains usable after a closed project moves.

- Samsung MP4 SEF footers use bounded directory/block validation, opaque byte preservation, and normal ExifTool writes on valid atoms. Footers are restored before post-write packet/payload/footer hashes and metadata checks; failed writes roll back to verified backups. No minor-error suppression is enabled. GPS clears delete tags rather than storing zero coordinates.
- Diagnosed MakerNotes base-offset corrections use the exact ExifTool offset and compare all decoded camera tags, unknown tags, and binary payloads before/after. No blanket minor-error bypass. Failed preservation checks roll back to the verified original backup. Scoped previews support retrying only selected failed edits without including newer drafts.

- Explicit-submit Photon/OpenStreetMap address/landmark search through the authenticated loopback API, with persistent bounded caching, offline city/saved-place/coordinate fallback, stale-request cancellation, search pins, keyboard access, and a popover that escapes compact-map clipping. Network waits never hold the application lock. `PHOTO_REVIEW_GEOCODER_URL` can select another HTTPS Photon server.
- Immediate request/loading feedback and review preparation/starting-write states. Review reads only draft/removal/keeper records and checks file inventory without hashing large media; every write/move still hashes its source before mutation. Review lists render in batches of 80, and writes reread only the affected media records.

- Portable Windows executable and ZIP with Python, complete ExifTool/Tesseract distributions, FFmpeg/FFprobe, offline map assets, and notices.
- One-action library creation and analysis; automatic date-stamp OCR with cached evidence and cancellable jobs.
- Persistent, reversible not-duplicate decisions per photo or comparison, with constrained grouping that prevents transitive rejoining, rejected-evidence filtering, and preservation of unsaved annotations.
- Exact photo/video copies, verified full-frame photo equality, and similar-photo candidates with keeper review.
- Local filename/folder/GPS/place/neighbor evidence and manual single/batch date, time, place, and coordinate editing.
- Map-first desktop layout, shared scope/filter queries, optional nonmatching context, mixed clusters, and synchronized map/grid focus.
- Inline GPS / No GPS toggle filtering with no redundant chips or view changes.
- Online street/block maps with offline fallback, left-side year timeline including Unknown year, and a directly visible photo/video selector.
- Full wrapping card text, richer media/camera details, automatic or 48–768-item pages, stable day/time-period grouping, and Shift+Click selection across pages.
- Adaptive split layout: compact cards by default, smaller map, scroll-to-grid focus with top-edge restoration, persistent timeline, draggable/keyboard divider, Pin map, and explicit map/grid views.
- Empty-workspace clicks dismiss the side preview while preserving editor/map/control interactions and the existing unsaved-edit guard.
- Set location keeps the split view: a click stages GPS for the selected items or active item, while a hold/right-click opens location details. Pointer movement, panning, zooming, and multi-touch cancel holds; keyboard Enter/Shift+Enter provide equivalent choices.
- Persistent orange/white crosshair location markers; expanded image-specific evidence with saved/suggested field comparisons.
- Draft-save and verified-write completion summaries, durable per-file results with timing and storage counts, and progress/status in the browser title.
- Forest green surfaces and sage accents from the layout mock, including review dialogs, native controls, map markers, and offline geography; online street tiles retain their original colors.
- One-click removal queueing with immediate grid removal, Undo, a separate Removals view, and consistent map/context/selection exclusion. Queue validation reads only the target media records.
- Ordinary photo/video removal staging and per-item metadata/removal cancellation in the final review, preserving notes and unrelated edits.
- Explicit batch targets, comparison, bulk suggestion acceptance, copy date/location, saved views, and narrow-screen details.
- One version-bound final confirmation for metadata writes and recoverable duplicate moves.
- Malformed Sony MPF records tolerate EXIF/XMP resizing while strictly preserving raw MPF, all noneditable headers and encoded/trailing image data, pixels, and thumbnails; verified against the three failed photos on isolated copies.
- Existing image/preview/metadata and encoded-video verification ported into project-aware services.
- Backups, journaled cross-volume moves, restore without overwriting, and explicit interrupted-operation reconciliation.
- Schema-1 migration with backup, preserved IDs/notes, and existing project regression coverage.
- Query snapshots reuse parsed metadata until SQLite reports a commit; mutation validation always reads fresh records. Thumbnail source checks and media preparation run outside the shared application lock, and content-versioned thumbnail URLs can be reused by the browser.
- Timeline selection stays in the timeline; rapid navigation preserves the latest intent per control, and map/grid switching stays available during reads.
- Build deployment preserves adjacent Projects/user-data and packages only application files.

Validation records are in `VALIDATION.json` and `demo/qa/`. All source media used for development tests is generated. The existing archive app, database, and original media were not imported or modified.

Deferred as agreed: existing-archive import, online/visual landmark recognition, differently encoded video matching, standard installer, and reusable recipes. Clean Windows VM, real touchscreen, and full screen-reader acceptance remain unverified; the packaged smoke test removes installed Python/media tools from PATH.
