# Photo Review implementation scope

Implemented workflow: choose library → inventory/deduplication → local date/location recognition and automatic photo stamp OCR → map-centered manual review → one final confirm-and-write operation.

See `IMPLEMENTATION.md` for delivered behavior, `USER-GUIDE.md` for use/build instructions, and `VALIDATION.json` for verification evidence.

The application targets new libraries. Projects default to `Projects` beside the executable. The current archive service and saved reviews remain untouched. Recognition stays local; unknown precision/timezones and ambiguous date interpretations require explicit review. Similar photos are candidates, and videos use exact-copy matching.

The main workspace contains a large map and a shared thumbnail grid. Scope is library/folder/date window. Search and metadata/review filters distinguish matching and optional context items within that scope. Context never implicitly expands batch selection. Advanced details appear on demand, without marketing copy or repeated instructions.

The map uses online street tiles when available, with offline fallback, and a vertical year timeline at left including Unknown year. The media grid wraps filenames, exposes richer details, supports configurable larger pages and time-gap/day grouping, and supports Shift+Click ranges across pages. Ordinary removals and per-item cancellation are available before final writing. Builds preserve existing project data beside the executable.

The split is now grid-first: a compact map resizes via a divider, downward media scrolling expands the grid, and upward movement at the top restores the map. Pin map disables automatic changes. Compact cards expose full metadata on demand. Clicking empty background closes the side preview with unsaved-edit protection.

Online/visual landmark recognition, similar-video analysis, archive import, installers, and recipes are deferred.

See `ToDos.md` for pending future work.
