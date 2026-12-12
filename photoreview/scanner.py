"""Read-only inventory. Publish only a complete scan; checkpoints survive interruption."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import threading
import uuid

from PIL import Image

from .project import EXCLUDED_NAMES, MANIFEST, MEDIA_EXTENSIONS, VIDEO_EXTENSIONS, digest_file, insert_photo, is_link, now
from . import runtime


def image_details(path):
    result = {"metadata": {}, "error": "", "format": path.suffix.lstrip(".").upper()}
    try:
        with Image.open(path) as image:
            result.update(format=image.format, width=image.width, height=image.height,
                          frames=getattr(image, "n_frames", 1))
            exif = image.getexif()
            result["metadata"] = {"orientation": exif.get(274), "capture_date_raw": str(exif.get(36867, "")),
                                  "has_colour_profile": bool(image.info.get("icc_profile"))}
            # Decoding catches truncated/corrupt data that a header read alone misses.
            image.load()
    except Exception as exc:
        result["error"] = type(exc).__name__ + ": " + str(exc)
    return result


def media_details(path):
    result = image_details(path) if path.suffix.lower() not in VIDEO_EXTENSIONS else {
        'metadata': {}, 'error': '', 'format': path.suffix[1:].upper()}
    if runtime.executable('exiftool', required=False):
        try:
            metadata = runtime.exif_read(path)
            if path.suffix.lower() in {'.mpg', '.mpeg', '.mkv', '.webm', '.gif'}:
                companion = Path(str(path) + '.xmp')
                if companion.is_symlink() or (companion.exists() and is_link(companion)):
                    raise ValueError('Metadata companion must not be a link')
                if companion.is_file():
                    metadata.update(runtime.exif_read(companion))
                    result['companion_sha256'] = digest_file(companion)
            result['metadata'].update(metadata)
            if metadata.get('ExifTool:Error'):
                result['error'] = str(metadata['ExifTool:Error'])
        except Exception as exc:
            result['error'] = str(exc)
    if path.suffix.lower() in VIDEO_EXTENSIONS:
        try:
            probe = runtime.run([runtime.executable('ffprobe'), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)], capture_output=True, timeout=45)
            if probe.returncode:
                raise ValueError(probe.stderr.decode('utf8', errors='replace')[-300:])
            values = json.loads(probe.stdout)
            stream = next(s for s in values['streams'] if s.get('codec_type') == 'video')
            result.update(width=stream.get('width'), height=stream.get('height'), frames=1)
            result['metadata']['duration'] = values.get('format', {}).get('duration', '')
            result['metadata']['VideoProbe:Codec'] = stream.get('codec_name', '')
            rate = stream.get('avg_frame_rate') or stream.get('r_frame_rate') or '0/1'
            numerator, _, denominator = rate.partition('/')
            result['metadata']['VideoProbe:FrameRate'] = float(numerator) / float(denominator or 1) if float(denominator or 1) else 0
            audio = next((s for s in values['streams'] if s.get('codec_type') == 'audio'), {})
            result['metadata']['VideoProbe:AudioCodec'] = audio.get('codec_name', '')
        except Exception as exc:
            result['error'] = str(exc)
    if 'companion_sha256' in result:
        result['metadata']['companion_sha256'] = result.pop('companion_sha256')
    return result


class Scanner:
    def __init__(self, project, excluded_roots=()):
        self.project = project
        self.excluded_roots = tuple(Path(p).resolve() for p in (*excluded_roots, project.folder))
        self.cancel_event = threading.Event()
        self.thread = None
        self.job_id = None

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.active:
            raise ValueError("A scan is already running")
        if not self.project.source.is_dir():
            raise ValueError("Source folder is unavailable; reconnect or relink it first")
        self.cancel_event.clear()
        self.job_id = uuid.uuid4().hex
        with self.project.connect() as db:
            db.execute("INSERT INTO jobs(id,kind,state,started,updated) VALUES (?,'inventory','running',?,?)",
                       (self.job_id, now(), now()))
        self.thread = threading.Thread(target=self._run, name="photo-inventory", daemon=False)
        self.thread.start()
        return self.job_id

    def cancel(self):
        self.cancel_event.set()
        if self.job_id:
            with self.project.connect() as db:
                db.execute("UPDATE jobs SET state='cancelling',updated=? WHERE id=? AND state='running'", (now(), self.job_id))

    def status(self):
        with self.project.connect() as db:
            row = db.execute("SELECT * FROM jobs ORDER BY started DESC LIMIT 1").fetchone()
        if not row:
            return None
        result = dict(row)
        result["summary"] = json.loads(result["summary"]) if result["summary"] else None
        return result

    def _walk(self, folder):
        if self.cancel_event.is_set():
            raise InterruptedError("Scan cancelled")
        if is_link(folder):
            raise ValueError("Source folder became a junction or symbolic link")
        # Any inaccessible directory fails the scan, preventing false 'missing' records.
        with os.scandir(folder) as entries:
            for entry in entries:
                if self.cancel_event.is_set():
                    raise InterruptedError("Scan cancelled")
                path = Path(entry.path)
                if entry.name.casefold() in EXCLUDED_NAMES or is_link(path):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if any(path.resolve() == root for root in self.excluded_roots) or (path / MANIFEST).exists():
                        continue
                    yield from self._walk(path)
                elif entry.is_file(follow_symlinks=False) and path.suffix.lower() in MEDIA_EXTENSIONS:
                    yield path

    def _run(self):
        processed = 0
        try:
            for path in self._walk(self.project.source):
                before = path.stat()
                entry = {"rel": path.relative_to(self.project.source).as_posix(), "size": before.st_size,
                         "mtime_ns": before.st_mtime_ns, "sha256": digest_file(path, self.cancel_event)}
                entry.update(media_details(path))
                after = path.stat()
                if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                    raise ValueError("File changed during scanning: " + entry["rel"])
                processed += 1
                with self.project.connect() as db:
                    db.execute("INSERT INTO scan_entries VALUES (?,?,?)", (self.job_id, entry["rel"], json.dumps(entry)))
                    db.execute("UPDATE jobs SET processed=?,current_path=?,updated=? WHERE id=?",
                               (processed, entry["rel"], now(), self.job_id))
            if self.cancel_event.is_set():
                raise InterruptedError("Scan cancelled")
            if not self.project.source.is_dir():
                raise OSError("Source disconnected during scanning")
            self._publish()
        except Exception as exc:
            state = "cancelled" if isinstance(exc, InterruptedError) else "failed"
            with self.project.connect() as db:
                db.execute("UPDATE jobs SET state=?,error=?,updated=? WHERE id=?", (state, str(exc), now(), self.job_id))

    def _publish(self):
        with self.project.lock, self.project.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            entries = [json.loads(row[0]) for row in db.execute("SELECT data FROM scan_entries WHERE job_id=?", (self.job_id,))]
            old = {row["rel"].casefold(): dict(row) for row in db.execute("SELECT * FROM photos WHERE archived=0")}
            found = {entry["rel"].casefold() for entry in entries}
            if len(found) != len(entries):
                raise ValueError("Case-ambiguous filenames require separate source folders")
            missing_by_hash = defaultdict(list)
            for key, row in old.items():
                if key not in found:
                    missing_by_hash[row["sha256"]].append(row)
            new_counts = Counter(entry["sha256"] for entry in entries if entry["rel"].casefold() not in old)
            summary = {"photos": len(entries), "new": 0, "renamed": 0, "changed": 0, "missing": 0,
                       "unreadable_or_unsupported": sum(bool(e["error"]) for e in entries),
                       "formats": dict(Counter(e["format"] for e in entries))}
            seen = set()
            for entry in entries:
                if self.cancel_event.is_set():
                    raise InterruptedError("Scan cancelled")
                row = old.get(entry["rel"].casefold())
                if row is None:
                    candidates = missing_by_hash[entry["sha256"]]
                    # Never transfer a review from one of several identical copies.
                    if len(candidates) == 1 and new_counts[entry["sha256"]] == 1:
                        row = candidates[0]
                        db.execute("UPDATE photos SET rel=? WHERE id=?", (entry["rel"], row["id"]))
                        summary["renamed"] += 1
                    else:
                        ident = uuid.uuid4().hex
                        insert_photo(db, ident, entry, self.job_id)
                        seen.add(ident)
                        summary["new"] += 1
                        continue
                ident = row["id"]
                removal = db.execute("SELECT data FROM removed WHERE photo_id=?", (ident,)).fetchone()
                if removal:
                    from .library import is_removed, _clear_removal, _touch_review
                    record = json.loads(removal[0])
                    if is_removed(record):
                        record.update(state="returned", source_removed=False)
                        db.execute("UPDATE removed SET data=? WHERE photo_id=?", (json.dumps(record), ident))
                        _clear_removal(db, ident)
                        _touch_review(db, ident)
                seen.add(ident)
                if row["sha256"] != entry["sha256"]:
                    db.execute("UPDATE photos SET state='changed',observed=?,last_job=? WHERE id=?",
                               (json.dumps(entry), self.job_id, ident))
                    summary["changed"] += 1
                else:
                    db.execute("""UPDATE photos SET rel=?,size=?,mtime_ns=?,format=?,width=?,height=?,frames=?,metadata=?,
                        error=?,state='present',observed=NULL,last_job=? WHERE id=?""",
                        (entry["rel"], entry["size"], entry["mtime_ns"], entry["format"], entry.get("width"), entry.get("height"),
                         entry.get("frames"), json.dumps(entry["metadata"]), entry["error"], self.job_id, ident))
            for row in old.values():
                if row["id"] not in seen:
                    db.execute("UPDATE photos SET state='missing',last_job=? WHERE id=?", (self.job_id, row["id"]))
                    summary["missing"] += 1
            db.execute("UPDATE jobs SET state='completed',current_path='',summary=?,updated=? WHERE id=?",
                       (json.dumps(summary), now(), self.job_id))
            self.project.audit(db, "scan-completed", {"job": self.job_id, **summary})
        from .library import reconcile_external
        reconcile_external(self.project)
