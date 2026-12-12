# ToDos

- [ ] **More convenient duplicate removal:** Make “Not a duplicate” and keeper selection directly accessible in the comparison view. Show which file is the keeper and which files are queued for removal. When a queued removal conflicts with a keeper, name the affected file and offer controls to unqueue it or select another available keeper. Keep per-item cancellation available before final writing.
- [ ] **Media type selection:** Remove the selected-type chip/pill after choosing a type. Put media type controls directly in the filter row, with choices for photos, videos, GIFs/animations, and other supported file types.
- [ ] **Background action queue:** Run slow work (for example inventory scans, duplicate analysis, and bulk reviews) as queued background jobs so the interface stays responsive. Show queued/running/completed state and progress, and let users continue working while jobs run where safe.
- [ ] **Year filters with context:** Keep year selection available when “Show context” is enabled, so users can narrow both matching items and their surrounding context to selected years.
- [ ] **Copy metadata from a file:** Let users copy selected fields (date, time, and/or location) from one chosen file to multiple selected files, with a clear preview of which values will be applied before saving.
- [ ] **Updating indicator:** Make view refreshes clearly visible with a persistent, lightweight status/progress indicator, without opening a blocking dialog or disabling unrelated controls.
- [ ] **Recent map searches:** Keep recent searched locations as quick jump-to buttons on the map, so users can return to places without searching again.
- [ ] **Drop photos on the map:** Let users drag one or more selected photos/videos onto a map point to set their location, with a clear preview of the affected items before saving.
- [ ] **Video duration in grid:** Show each video's duration on its grid card, formatted compactly and without obscuring the thumbnail or filename.
- [ ] **mDNS/local address:** Allow access through a friendly local hostname (for example, `photoreview.local`) in addition to the IP address, with clear startup status and graceful fallback when mDNS is unavailable.
- [ ] **Keyboard map search:** Support a two-step Enter flow: first Enter selects the highlighted search result; second Enter confirms it and moves the map to that location.
- [ ] **Grid scroll month indicator:** In grid mode, show the month for the media currently in view and update it as the user scrolls.
