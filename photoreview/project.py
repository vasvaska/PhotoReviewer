"""Explicit project context and durable, source-independent photo identities."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import uuid

SCHEMA_VERSION = 2
MANIFEST = "project.json"
PHOTO_EXTENSIONS = frozenset(".jpg .jpeg .jpe .png .tif .tiff .webp .gif .bmp .heic .heif .avif .raw .dng .cr2 .cr3 .nef .arw .orf .rw2 .pef .raf .mpo".split())
EDITABLE_EXTENSIONS = frozenset(".jpg .jpeg .jpe .png .tif .tiff .webp .gif".split())
VIDEO_EXTENSIONS = frozenset('.mpg .mpeg .avi .mov .3gp .3g2 .mp4 .m4v .mkv .webm'.split())
MEDIA_EXTENSIONS = PHOTO_EXTENSIONS | VIDEO_EXTENSIONS
EXCLUDED_NAMES = frozenset({"$recycle.bin", "system volume information", "config.msi", ".dtrash", ".git", "__pycache__", "backups", "recovery", "removed_photos", "originals"})


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def digest_file(path, cancel=None):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while data := stream.read(1024 * 1024):
            if cancel and cancel.is_set():
                raise InterruptedError("Scan cancelled")
            result.update(data)
    return result.hexdigest()


def is_link(path):
    stat = Path(path).lstat()
    return Path(path).is_symlink() or bool(getattr(stat, "st_file_attributes", 0) & 0x400)


def source_directory(path):
    original = Path(path).absolute()
    if is_link(original):
        raise ValueError("Choose a real source folder, not a junction or symbolic link")
    result = original.resolve(strict=True)
    if not result.is_dir() or (result / MANIFEST).exists():
        raise ValueError("Choose a photo folder, not a Photo Review project")
    return result


SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE photos(
 id TEXT PRIMARY KEY, rel TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
 mtime_ns INTEGER NOT NULL, format TEXT, width INTEGER, height INTEGER, frames INTEGER,
 metadata TEXT NOT NULL, error TEXT, state TEXT NOT NULL DEFAULT 'present',
 observed TEXT, archived INTEGER NOT NULL DEFAULT 0, last_job TEXT NOT NULL);
CREATE UNIQUE INDEX active_paths ON photos(rel COLLATE NOCASE) WHERE archived=0;
CREATE TABLE reviews(photo_id TEXT PRIMARY KEY REFERENCES photos(id), note TEXT NOT NULL,
 version INTEGER NOT NULL, updated TEXT NOT NULL);
CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE views(name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE jobs(id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
 started TEXT NOT NULL, updated TEXT NOT NULL, processed INTEGER NOT NULL DEFAULT 0,
 current_path TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', summary TEXT);
CREATE TABLE scan_entries(job_id TEXT NOT NULL REFERENCES jobs(id), rel TEXT NOT NULL,
 data TEXT NOT NULL, PRIMARY KEY(job_id,rel));
CREATE TABLE audit(seq INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL);
"""


class Project:
    def __init__(self, folder):
        self.folder = Path(folder).resolve(strict=True)
        self.lock = threading.RLock()
        self._library_lock = threading.RLock()
        self._library_observer = None
        self._library_version = None
        self._library_records = None
        self._lease = None
        manifest = json.loads((self.folder / MANIFEST).read_text(encoding="utf-8"))
        if manifest.get("schema_version") not in (1, SCHEMA_VERSION):
            raise ValueError("Unsupported project version; use a compatible application")
        if not (self.folder / "photos.sqlite3").is_file():
            raise ValueError("Project database is missing")
        self._acquire_lease()
        try:
            from .library import migrate
            migrate(self, manifest)
            with self.connect() as db:
                meta = dict(db.execute("SELECT key,value FROM meta"))
                if meta.get("schema_version") != str(SCHEMA_VERSION) or meta.get("project_id") != manifest.get("project_id"):
                    raise ValueError("Project manifest and database do not match")
                self.id = meta["project_id"]
                self.name = meta["name"]
                self.source = Path(meta["source_root"])
                db.execute("UPDATE jobs SET state='interrupted',updated=?,error=? WHERE state IN ('running','cancelling')",
                           (now(), "Application stopped before completion. Start a new scan to retry safely."))
        except BaseException:
            self.close()
            raise

    def _acquire_lease(self):
        lease = (self.folder / ".project.lock").open("a+b")
        try:
            lease.seek(0, os.SEEK_END)
            if not lease.tell():
                lease.write(b"0")
                lease.flush()
            lease.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            lease.close()
            raise ValueError("This project is already open in another application") from exc
        self._lease = lease

    def close(self):
        with self._library_lock:
            if self._library_observer:
                self._library_observer.close()
                self._library_observer = None
            self._library_records = None
            self._library_version = None
        if self._lease:
            self._lease.close()
            self._lease = None

    def library_snapshot(self, loader):
        """Reuse derived read data until another SQLite connection commits.

        A persistent read-only observer makes data_version meaningful across
        requests, including commits made by analysis and file-operation workers.
        Nothing holds a read transaction open or delays a writer.
        """
        with self._library_lock:
            if self._library_observer is None:
                self._library_observer = sqlite3.connect(
                    (self.folder / 'photos.sqlite3').as_uri() + '?mode=ro',
                    uri=True, check_same_thread=False, timeout=30)
            observer = self._library_observer
            version = observer.execute('PRAGMA data_version').fetchone()[0]
            if self._library_records is not None and version == self._library_version:
                return self._library_records
            photos = loader(self)
            if observer.execute('PRAGMA data_version').fetchone()[0] == version:
                self._library_records, self._library_version = photos, version
            return photos

    @classmethod
    def create(cls, source, folder, name):
        source = source_directory(source)
        folder = Path(folder).absolute()
        if folder.exists():
            raise ValueError("Choose a new project folder; existing folders are never overwritten")
        folder = folder.resolve()
        if folder == source or source.is_relative_to(folder):
            raise ValueError("Keep the photo source outside the project folder")
        if not str(name).strip() or len(str(name)) > 120:
            raise ValueError("Provide a project name of 1 to 120 characters")
        folder.mkdir(parents=True, exist_ok=False)
        # A failed creation is deliberately left in place for diagnosis, never deleted.
        for child in ("thumbnails", "evidence", "jobs", "backups", "recovery", "audit"):
            (folder / child).mkdir()
        ident = uuid.uuid4().hex
        db = sqlite3.connect(folder / "photos.sqlite3")
        try:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO meta VALUES (?,?)", [
                ("schema_version", str(SCHEMA_VERSION)), ("project_id", ident),
                ("name", str(name).strip()), ("source_root", str(source)), ("created", now())])
            db.execute("INSERT INTO settings VALUES (?,?)", ("online_maps", "false"))
            db.commit()
        finally:
            db.close()
        atomic_json(folder / MANIFEST, {"schema_version": SCHEMA_VERSION, "project_id": ident,
                                      "name": str(name).strip(), "created": now()})
        return cls(folder)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.folder / "photos.sqlite3", timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def audit(self, db, action, payload):
        self._completion_inventory = None
        if action not in ("project-completed", "project-reopened", "recovery-deleted"):
            db.execute("DELETE FROM meta WHERE key='completed'")
        db.execute("INSERT INTO audit(timestamp,action,payload) VALUES (?,?,?)",
                   (now(), action, json.dumps(payload, ensure_ascii=False)))

    def info(self):
        with self.connect() as db:
            completed = db.execute("SELECT value FROM meta WHERE key='completed'").fetchone()
            counts = {row[0]: row[1] for row in db.execute("SELECT state,count(*) FROM photos WHERE archived=0 GROUP BY state")}
            settings = {row[0]: json.loads(row[1]) for row in db.execute("SELECT * FROM settings")}
            views = {row[0]: json.loads(row[1]) for row in db.execute("SELECT * FROM views")}
        return {"id": self.id, "name": self.name, "folder": str(self.folder), "source": str(self.source),
                "source_available": self.source.is_dir(),
                "completed": json.loads(completed[0]) if completed else None, "counts": counts, "settings": settings, "views": views}

    def photos(self, query="", offset=0, limit=48):
        offset, limit = max(0, int(offset)), min(192, max(1, int(limit)))
        with self.connect() as db:
            rows = db.execute("""SELECT p.*,r.note,COALESCE(r.version,0) AS review_version
                FROM photos p LEFT JOIN reviews r ON p.id=r.photo_id
                WHERE p.archived=0 AND instr(lower(p.rel),lower(?))>0 ORDER BY p.rel COLLATE NOCASE""", (query,)).fetchall()
        return {"total": len(rows), "items": [self._photo(row) for row in rows[offset:offset + limit]]}

    @staticmethod
    def _photo(row):
        result = dict(row)
        result["metadata"] = json.loads(result["metadata"])
        result["observed"] = json.loads(result["observed"]) if result["observed"] else None
        result["editing_supported"] = Path(result["rel"]).suffix.lower() in EDITABLE_EXTENSIONS | VIDEO_EXTENSIONS
        result["media_type"] = 'video' if Path(result['rel']).suffix.lower() in VIDEO_EXTENSIONS else 'photo'
        return result

    def photo(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT * FROM photos WHERE id=? AND archived=0", (ident,)).fetchone()
        if row is None:
            raise ValueError("Unknown photo")
        return self._photo(row)

    def photo_path(self, photo):
        if is_link(self.source):
            raise ValueError("Source folder became a junction or symbolic link")
        relative = Path(photo["rel"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Invalid photo path")
        current = self.source
        for part in relative.parts:
            current = current / part
            if is_link(current):
                raise ValueError("Photo path contains a junction or symbolic link")
        resolved = current.resolve(strict=True)
        if not resolved.is_relative_to(self.source.resolve(strict=True)):
            raise ValueError("Photo is outside the source folder")
        return resolved

    def save_note(self, ident, note, expected_version):
        if not isinstance(note, str) or len(note) > 5000:
            raise ValueError("Notes must contain at most 5000 characters")
        with self.lock, self.connect() as db:
            photo = db.execute("SELECT state FROM photos WHERE id=? AND archived=0", (ident,)).fetchone()
            if not photo or photo["state"] != "present":
                raise ValueError("Resolve changed or missing files before reviewing")
            old = db.execute("SELECT version FROM reviews WHERE photo_id=?", (ident,)).fetchone()
            version = old[0] if old else 0
            if type(expected_version) is not int or expected_version != version:
                raise ValueError("Review changed in another window; refresh before saving")
            db.execute("INSERT INTO reviews VALUES (?,?,?,?) ON CONFLICT(photo_id) DO UPDATE SET note=excluded.note,version=excluded.version,updated=excluded.updated",
                       (ident, note, version + 1, now()))
            self.audit(db, "review-note", {"id": ident, "version": version + 1})
        return {"version": version + 1}

    def save_preferences(self, settings=None, views=None):
        if settings is not None:
            if not isinstance(settings, dict) or set(settings) - {"online_maps", "page_size", "sort", "places", "recent_places"}:
                raise ValueError("Unknown setting")
            if 'places' in settings:
                if not isinstance(settings['places'], list) or len(settings['places']) > 200:
                    raise ValueError('Provide up to 200 places')
                for place in settings['places']:
                    if not isinstance(place, dict) or not isinstance(place.get('name'), str) or not 1 <= len(place['name']) <= 120:
                        raise ValueError('Name this place')
                    from .preservation.gps_metadata import validate
                    coordinates = {key: str(place.get(key, '')) for key in ('latitude', 'longitude')}
                    validate(coordinates)
            if 'recent_places' in settings:
                # Map search history: quick jump-to buttons, newest first.
                if not isinstance(settings['recent_places'], list) or len(settings['recent_places']) > 10:
                    raise ValueError('Provide up to 10 recent places')
                for place in settings['recent_places']:
                    if not isinstance(place, dict) or set(place) - {'name', 'latitude', 'longitude', 'zoom'}:
                        raise ValueError('Invalid recent place')
                    if not isinstance(place.get('name'), str) or not 1 <= len(place['name']) <= 250:
                        raise ValueError('Name this recent place')
                    if 'zoom' in place and (type(place['zoom']) is not int or not 1 <= place['zoom'] <= 19):
                        raise ValueError('Invalid recent place zoom')
                    for key, limit in (('latitude', 90), ('longitude', 180)):
                        value = place.get(key)
                        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > limit:
                            raise ValueError('Invalid recent place ' + key)
            if "online_maps" in settings and type(settings["online_maps"]) is not bool:
                raise ValueError("online_maps must be true or false")
            if "page_size" in settings and settings["page_size"] not in (24, 48, 96, 192):
                raise ValueError("Invalid page size")
            if "sort" in settings and settings["sort"] not in ("filename", "date"):
                raise ValueError("Invalid sort order")
        if views is not None and (not isinstance(views, dict) or len(views) > 100 or any(not isinstance(k, str) or not 1 <= len(k) <= 70 or not isinstance(v, dict) for k, v in views.items())):
            raise ValueError("Provide up to 100 named views")
        with self.lock, self.connect() as db:
            for key, value in (settings or {}).items():
                db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(value)))
            if views is not None:
                db.execute("DELETE FROM views")
                db.executemany("INSERT INTO views VALUES (?,?)", [(k, json.dumps(v)) for k, v in views.items()])

    def relink(self, source):
        target = source_directory(source)
        if target == self.folder or target.is_relative_to(self.folder):
            raise ValueError("The source cannot be inside the project folder")
        with self.lock:
            with self.connect() as db:
                photos = db.execute("SELECT * FROM photos WHERE archived=0 AND state!='missing'").fetchall()
            for photo in photos:
                current = target
                for part in Path(photo["rel"]).parts:
                    current = current / part
                    if is_link(current):
                        raise ValueError("Relink target contains a junction or symbolic link")
                expected = json.loads(photo["observed"])["sha256"] if photo["observed"] else photo["sha256"]
                if digest_file(current) != expected:
                    raise ValueError("Relink content differs: " + photo["rel"])
            with self.connect() as db:
                db.execute("UPDATE meta SET value=? WHERE key='source_root'", (str(target),))
                self.audit(db, "relink", {"previous": str(self.source), "source": str(target), "verified": len(photos)})
            self.source = target
        return self.info()

    def resolve_replacement(self, ident, expected_sha):
        with self.lock, self.connect() as db:
            old = db.execute("SELECT * FROM photos WHERE id=? AND archived=0 AND state='changed'", (ident,)).fetchone()
            if old is None:
                raise ValueError("No replacement needs review")
            candidate = json.loads(old["observed"])
            if candidate["sha256"] != expected_sha or digest_file(self.photo_path(dict(old))) != expected_sha:
                raise ValueError("File changed again; scan before resolving")
            db.execute("UPDATE photos SET archived=1,state='replaced' WHERE id=?", (ident,))
            new_id = uuid.uuid4().hex
            insert_photo(db, new_id, candidate, old["last_job"])
            self.audit(db, "replacement-accepted", {"previous_id": ident, "new_id": new_id, "rel": old["rel"]})
        return {"id": new_id}


def insert_photo(db, ident, entry, job):
    db.execute("""INSERT INTO photos(id,rel,sha256,size,mtime_ns,format,width,height,frames,metadata,error,last_job)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (ident, entry["rel"], entry["sha256"], entry["size"], entry["mtime_ns"],
        entry.get("format"), entry.get("width"), entry.get("height"), entry.get("frames"),
        json.dumps(entry.get("metadata", {})), entry.get("error", ""), job))
