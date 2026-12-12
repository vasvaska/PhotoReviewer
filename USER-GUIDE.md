# Photo Review

Extract the complete Windows ZIP into a writable folder and open **PhotoReview.exe**.
Keep the executable and its `_internal` folder together. No separate Python,
ExifTool, Tesseract, or FFmpeg installation is needed by the packaged application.

Choose a photo/video folder, name the library, and select **Analyze library**.
Projects default to `Projects` beside the executable. Use **Options** to choose
a different project folder. Libraries and their review data can be moved
independently of application updates.

Analysis inventories the collection, finds duplicates, proposes dates and places,
and reads date stamps on unresolved photos. It never modifies source media.
Cancel analysis at any time; completed evidence is cached for the next run.

Slow work runs as background jobs, one at a time, in order. **Jobs** in the header
lists queued, running and finished jobs with their progress. You can remove a
queued job or cancel a running analysis there. Pressing **Analyze** or confirming a
write while another job runs adds it to the queue (the button reads **Queue
analysis**) instead of refusing. During analysis you can keep editing, saving,
taking notes, staging removals and reviewing changes. Duplicate decisions and
project actions wait for it to finish. While files are being written, editing
pauses. A queued write keeps exactly the changes you confirmed. It re-checks every
item, file and duplicate decision before it starts, and if anything changed in
the meantime it fails safely and asks you to review again. Switching libraries
waits until the queue is empty, and the queue is not kept when the app exits.

## Review

The forest green palette uses sage accents throughout the workspace and offline map.
Online street tiles retain their original cartographic colors.

The map and photos share a working scope: library, folder, and optional dates.
Choose a year in the left timeline, or **All years** to clear it.
**GPS / No GPS** in the filters row narrows by coordinates. Click the active
toggle again to include both. The media type menu next to it shows **All media**,
**Photos** (editable stills), **Videos**, **GIFs & animations**, or **Other formats**
(RAW, HEIC/AVIF, BMP, MPO and other review-only files). Year, GPS, and media type
choices do not create extra chip rows.
Undated items are included by default. Search and filters operate within that scope.

The media toolbar shows the month of the first item in view (for example
**June 2020**) and updates it as you scroll.

**Map + photos** starts with a small map and compact cards. Scroll down in the
media grid to give it the full workspace; scroll back to the top and continue
upward to restore the map. Scrolling backward partway through the grid keeps the
grid expanded. **Show map** restores it immediately, and **Pin map** keeps it
visible. Drag the divider or focus it and use the arrow keys to resize; resizing
also pins the map. The split, pin preference, and card density are remembered per
library in this browser. **Grid** and **Map** provide explicit full-area views.

Compact cards retain complete filenames, date/place, and review status. Use
**More details** for technical information on every card, or open an individual
item for full metadata. Clicking empty workspace closes the side preview;
pictures, the map, controls, and the editor itself remain interactive. Unsaved
edits require the existing discard choice before the preview closes.

While the view refreshes, **Updating view…** appears at the right of the queue bar
with a thin progress line under it. Everything stays usable while it shows; newer
clicks take over from the refresh in progress.

**Show context** displays other items within scope alongside matches. A year,
day, or period chosen in the timeline narrows both the matches and their context. Solid map
markers are matches; hollow markers and **Other** thumbnail badges identify context.
**Select matches**, page selection, and rectangle selection include matches only.
You can explicitly select context items using their checkboxes.

Select an item to edit its date, time, place, country, or coordinates. **Evidence**
is always expanded. It explains each clue, compares saved and suggested values,
and identifies matches, missing details, and conflicts. **Save** stages edits in the project.
Select several items for batch editing or comparison. Comparison provides source
selection and explicit **Copy location** and **Copy date/time** actions.

To copy metadata from one file to many, select the files (including the source),
choose **Edit**, then **Copy from a file…**. Pick the source file and the fields to
copy: **Date**, **Time**, **Location** (coordinates) and/or **Place & country**.
Fields the source does not have are greyed out. The **Changes** list shows each
file's current value struck through next to the new one; files that already match,
or that can't be edited, are listed and skipped. **Save** stages the changes like
any other edit, so they can still be reviewed or cancelled before writing.

Use **Not a duplicate** in photo details or on an individual comparison card to
exclude a false match while keeping the other copies grouped. **Not duplicates**
in the comparison footer separates the whole comparison. Decisions are saved
in the project and persist through annotation, reopening, and reanalysis.
Use the notification’s **Undo**, or **⋯ → Not duplicates**, to reverse a decision.
Unsaved annotation fields are preserved. Related duplicate-removal choices are
cleared for fresh review; independent manual removals stay queued.

Use **Set location**, then click the map once to stage coordinates for the active
item or selection. The map and grid stay together. Hold for details, or right-click,
to edit coordinates and other fields before saving. With the map focused, Enter
uses its center; Shift+Enter opens details. Dragging still pans the map. The orange
and white crosshair identifies the chosen or active item’s location.
In **Map + photos**, you can also drag a card from the grid onto the map. If the card
is selected, the whole selection moves with it. While you drag, the map is outlined
and a pin follows the pointer. Dropping opens **Set location** with the coordinates
filled in and an **Affected items** list showing each file's old and new values.
Nothing is saved until you press **Save**, and you can adjust the coordinates
first.
Place search moves the map; choosing a city never silently assigns its center.
Street tiles show roads, blocks, and buildings when internet is available. Use
**Offline / Streets** on the map to switch. Tile failures fall back to bundled
country outlines and major places, with a retry action. Only viewed map areas
are requested from OpenStreetMap; media and recognition stay local.

The vertical timeline on the left filters by year, including **Unknown year**.
Photo/video type selection is directly above the map. In the grid, **Items**
offers automatic sizing or up to 768 items per page. **Separate after** controls
time-period breaks. Day and period checkboxes select all matching items in that
day or period across pages. Shift+Click extends selection from the last item,
including across pages, while respecting the current scope and filters.

Cards display complete filenames and available capture time, place, camera/lens,
GPS, dimensions, size, duration, frame rate, and codecs. **File details** in the
editor exposes additional information without crowding the editing fields.

Duplicate comparison suggests a keeper. **Keep this version** stages the checked
copies for recoverable removal. Similar photos are candidates, not proof of equality.
Below the images, a decision list shows every file in the group with its role:
**Keeper**, **Will be queued for removal** (applies when you press **Keep this
version**), **Queued for removal** (already saved), or **Kept**. Each row has
**Make keeper**, a **Remove** checkbox, **Not a duplicate**, and **Unqueue** for
anything already queued, so you can cancel a single removal before writing. If the
keeper is also in the removal queue, a warning names the file and offers **Unqueue**
or **Keep … instead** with another available copy. **Keep this version** stays
disabled until that is resolved.
The first release detects exact video copies; it does not compare different encodings.

## Write and recover

**Remove** queues items immediately and hides them from the working grid and map.
Use **Undo** in the notification, or open **Removals** to undo queued items.
Queued removals stay separate even with **Show context** enabled. Files move only
after **Review changes → Confirm and write**.

The browser tab shows a progress bar and percentage for the write job or current analysis stage.
The completion bar shows verified updates, recovery moves, failures, and elapsed
time. **View results** lists each file, its saved changes, verification status,
and available backup or recovery paths. Draft saves are labeled separately.

**Review changes** shows approved metadata edits and staged removals across the
library. **Confirm and write** makes those changes with backups and media verification.
Duplicate copies move only after their keeper is verified and its approved writes succeed.

Use **Remove** on a card, in the editor, or for a selection to stage ordinary
photos/videos for recoverable removal. **Undo** clears a removal mark. The final
review provides **Cancel item** for each metadata edit or removal before writing.
Cancelling a removal preserves that item's pending metadata; cancelling metadata
preserves review notes and other items' changes. No removal is executed until
**Confirm and write**.

JPEG, PNG, TIFF, and WebP have embedded metadata editing. Supported videos are
MOV, MP4, M4V, 3GP, 3G2, AVI, MPG/MPEG, MKV, and WebM. Some video formats use an
adjacent `.xmp` companion; the confirmation identifies those writes. Other image
formats remain discoverable and reviewable, with available previews.

Date-only values stay date-only. Ambiguous dates need a reviewer choice. No timezone
is inferred. Folder names and neighboring media provide suggestions, not precise GPS.

Backups are under the project's `backups` folder. Removed copies are under `recovery`.
Use **Recovery** in the application menu to restore files. Restoration never overwrites
an existing file. After interruption, **Reconcile interrupted operation** restores a
consistent source state before another write is allowed; it does not replay writes.

Keep project folders when updating the application. Use **Settings → Library → Relink**
if a source folder moves; file contents are verified before relinking.

## Development

Run `python -m photoreview` with Python 3.11+ and the requirements installed.
Development uses locally installed ExifTool, Tesseract, FFmpeg and FFprobe; the
release bundles their complete required distributions.

Validation:

```powershell
python -m unittest discover -s tests -v
node --check photoreview/web/app.js
node tests/browser_workflow.cjs
node tests/browser_updates.cjs
node tests/gallery_unit.cjs
node tests/layout_unit.cjs
node tests/feedback_unit.cjs
node tests/browser_layout.cjs
```

Build:

```powershell
python -m pip install --target tools/build-deps pyinstaller
python tools/build_portable.py
```

The output is `dist/PhotoReview/PhotoReview.exe` and `dist/PhotoReview-Windows-x64.zip`.
Tests use generated media under `test-work` and `demo`. The legacy archive app and
its source albums are not imported or modified by development.

Map search accepts cities, streets, addresses, landmarks, or decimal latitude and
longitude. Press Enter or the search button, then choose a result to zoom to its
pin. From the keyboard, use the arrow keys to highlight a result, press Enter once
to select it, and press Enter again to go there. The last five places you went to
stay under the search box as quick jump-to buttons (saved with the project; **×**
clears them). Search moves the map; use **Set location** to assign coordinates to media.
Saved places, bundled cities, coordinates, and cached online results remain
available without a working connection. Online lookups use
[Photon](https://photon.komoot.io/) with OpenStreetMap data; submitted search text
is sent to that service, while photos stay local.

Long reviews show 80 entries at a time; **Show more** reveals the next batch.
The counts and **Confirm and write** cover the entire review. Opening review uses
lightweight inventory checks; full source verification still runs before writing.
Loading indicators appear while requests are in progress.

Photos with a diagnosed MakerNotes base-offset error are corrected during writing
only when their camera data can be verified, including private and unknown tags.
Backups and image/preview/thumbnail checks still apply; a failed check restores
the original and keeps the draft queued.


## Complete and archive a project

Use **⋯ → Complete project** to see the edited library, recovery files, original
backups, and their exact folders, counts, sizes, and file lists. Duplicate
candidates still in the library are separate from removed copies.

Write/cancel pending edits and removals before completing. If you keep remaining
duplicate candidates, select that choice in the completion view. Completion
exports `completion/summary.json`, `files.csv`, and `READ-ME.txt` inside the project.
**Export report** can also save an inventory before completion.

Use **Close project**, then move the **whole project folder** to its archive
location. Keep recovery, backups, notes, and the database together. Use
**Open existing project** at the new location to restore removed files or resume
work. Keep recovery with the project to preserve in-app Restore.

The edited photos and videos remain in the source library. Keep `.xmp` companions
with their media; after moving the source library, use **Settings → Relink**.
After successful verified writes, completion prompts you to **manually delete**
the original-backup copies. **Open backups folder** opens exactly
`backups/originals`; delete those copies yourself in File Explorer, then use
**Check again**. Recovery files are separate. Keep the project database and write
history. Completion never deletes files. **Reopen project** resumes work, and a
new annotation automatically clears the completed status.


Video playback uses compatible MP4 files directly. Compatible H.264 MKVs and
other containers are remuxed into a browser MP4 without re-encoding the video.
Other formats get an H.264 8-bit 4:2:0 / AAC preview. Preparation and buffering
are shown in the player; **Try compatible preview** retries with conversion.
Closing the player cancels its preparation. Preview caches never modify originals.


Files deleted outside the app after being queued are reconciled when opening the
project, reviewing writes, or opening Recovery. If source and recovery copies
are both absent on available drives, the queue is cleared and the history reads
**Removed outside the app · no recovery copy**. Notes and annotations remain in
the project. A file returning to the library becomes visible after analysis.

**Recovery → Delete for real** reviews the recovery copies and requires an
explicit permanent-deletion confirmation. It deletes only those recovery copies;
restored/library originals remain in place. Deleted items remain in history and
cannot be restored from the app. A failed/interrupted cleanup can be reviewed
again without blocking unrelated work.

After completion, **Removed files → Remove from drive** reviews all recorded
recovery copies and their size, then requires explicit permanent-deletion
confirmation. It removes only those copies, including retained restore copies.
Edited library files, original backups, untracked files, and project data stay
in place. Completion status is preserved and the exported inventory is updated.

Comparison opens two large images and uses full-size photo files where the
browser supports their format. Scroll over either image to zoom around the
pointer, drag to pan, or use **100%** / **Fit**. **Link views** keeps both
images aligned. **A/B** and **Switch A/B** (Space while inspecting an image)
alternate the images in one large pane. Use the thumbnail strip or arrows for
larger groups. **Details** reveals metadata and copy actions. Unsupported photo
formats use a labelled thumbnail fallback; videos have an explicit Play action.

Duplicate candidates have a visible **Not a duplicate** button on their grid
cards. The same action appears beside the filename in comparison, including
ordinary selected-photo comparisons, with **Details** closed. Classification
is immediate and reversible using **Undo**; it does not save in-progress edits.

Double-click a grid photo or a photo in comparison to open the large preview.
Scroll to zoom and drag to pan in the large preview. Double-click there to
toggle 100% / Fit. Click the surrounding background or press Escape to close it. Closing an
expanded comparison image returns to the same comparison and choices. Single
click still opens details, and Shift+Click still extends the selection.

Video location clearing removes GPS tags instead of writing `0, 0`. Supported
Samsung SEF footers are retained byte-for-byte, including stale index records
and local Motion Photo metadata. Audio/video packets and media payloads are
verified after writing; unrelated malformed trailing data still blocks a write.
