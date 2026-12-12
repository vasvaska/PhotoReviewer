import hashlib
import importlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image

from photoreview.application import Application
from photoreview.project import Project, digest_file
from photoreview.scanner import Scanner
from photoreview.server import make_server


class ProjectTests(unittest.TestCase):
    def setUp(self):
        workspace = Path(__file__).resolve().parent.parent / "test-work"
        workspace.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="fixture-", dir=workspace)
        self.root = Path(self.temp.name)
        self.source = self.root / "photos"
        self.source.mkdir()
        self.project = Project.create(self.source, self.root / "project", "Test collection")

    def tearDown(self):
        self.project.close()
        self.temp.cleanup()

    def image(self, name="photo.jpg", colour="red"):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (40, 30), colour).save(path)
        return path

    def scan(self, project=None):
        scanner = Scanner(project or self.project)
        scanner.start()
        scanner.thread.join(15)
        self.assertFalse(scanner.active)
        self.assertEqual(scanner.status()["state"], "completed", scanner.status())
        return scanner

    def test_create_has_no_scan_and_no_source_mutation(self):
        path = self.image()
        before = digest_file(path)
        self.assertEqual(self.project.photos()["total"], 0)
        self.scan()
        self.assertEqual(digest_file(path), before)
        self.assertEqual(self.project.photos()["items"][0]["width"], 40)
        self.assertFalse(self.project.info()["settings"]["online_maps"])

    def test_notes_settings_views_and_ids_survive_reopen_and_rescan(self):
        self.image("албум/спомен.jpg")
        self.scan()
        photo = self.project.photos()["items"][0]
        self.project.save_note(photo["id"], "A memory", 0)
        self.project.save_preferences({"page_size": 24}, {"Trips": {"query": "албум"}})
        folder = self.project.folder
        self.project.close()
        self.project = Project(folder)
        self.scan()
        after = self.project.photos()["items"][0]
        self.assertEqual((after["id"], after["note"], after["review_version"]), (photo["id"], "A memory", 1))
        self.assertEqual(self.project.info()["settings"]["page_size"], 24)
        self.assertIn("Trips", self.project.info()["views"])

    def test_recent_places_are_validated_and_survive_reopen(self):
        recent = [{"name": "Stephansplatz, Wien", "latitude": 48.20849, "longitude": 16.37312, "zoom": 18},
                  {"name": "Москва", "latitude": 55.75, "longitude": 37.62}]
        self.project.save_preferences({"recent_places": recent})
        folder = self.project.folder
        self.project.close()
        self.project = Project(folder)
        self.assertEqual(self.project.info()["settings"]["recent_places"], recent)
        for bad in ([{"name": "", "latitude": 1, "longitude": 1}],
                    [{"name": "x", "latitude": 91, "longitude": 1}],
                    [{"name": "x", "latitude": "1", "longitude": 1}],
                    [{"name": "x", "latitude": True, "longitude": 1}],
                    [{"name": "x", "latitude": 1, "longitude": 1, "zoom": 30}],
                    [{"name": "x", "latitude": 1, "longitude": 1, "extra": 1}],
                    [{"name": "x", "latitude": 1, "longitude": 1}] * 11):
            with self.assertRaises(ValueError):
                self.project.save_preferences({"recent_places": bad})
        self.assertEqual(self.project.info()["settings"]["recent_places"], recent)

    def test_unambiguous_rename_retains_review(self):
        path = self.image()
        self.scan()
        photo = self.project.photos()["items"][0]
        self.project.save_note(photo["id"], "Before rename", 0)
        path.rename(self.source / "renamed.jpg")
        self.scan()
        after = self.project.photos()["items"][0]
        self.assertEqual((after["id"], after["rel"], after["note"]), (photo["id"], "renamed.jpg", "Before rename"))

    def test_ambiguous_identical_copies_do_not_transfer_reviews(self):
        path = self.image("first.jpg")
        shutil.copy2(path, self.source / "second.jpg")
        self.scan()
        old = {p["id"] for p in self.project.photos()["items"]}
        path.rename(self.source / "third.jpg")
        (self.source / "second.jpg").unlink()
        self.scan()
        present = [p for p in self.project.photos()["items"] if p["state"] == "present"]
        self.assertNotIn(present[0]["id"], old)
        self.assertEqual(self.project.info()["counts"]["missing"], 2)

    def test_changed_path_requires_explicit_new_identity_and_keeps_old_note(self):
        self.image()
        self.scan()
        photo = self.project.photos()["items"][0]
        self.project.save_note(photo["id"], "Original review", 0)
        self.image(colour="blue")
        self.scan()
        changed = self.project.photos()["items"][0]
        self.assertEqual(changed["state"], "changed")
        with self.assertRaises(ValueError):
            self.project.save_note(photo["id"], "Wrong file", 1)
        result = self.project.resolve_replacement(photo["id"], changed["observed"]["sha256"])
        self.assertNotEqual(result["id"], photo["id"])
        with self.project.connect() as db:
            self.assertEqual(db.execute("SELECT note FROM reviews WHERE photo_id=?", (photo["id"],)).fetchone()[0], "Original review")
            self.assertEqual(db.execute("SELECT archived FROM photos WHERE id=?", (photo["id"],)).fetchone()[0], 1)

    def test_relink_verifies_bytes_and_retains_ids(self):
        self.image("trip/photo.jpg")
        self.scan()
        photo = self.project.photos()["items"][0]
        target = self.root / "moved-photos"
        shutil.copytree(self.source, target)
        self.project.relink(target)
        self.scan()
        self.assertEqual(self.project.photos()["items"][0]["id"], photo["id"])
        self.assertEqual(self.project.source, target)
        Image.new("RGB", (40, 30), "green").save(target / "trip/photo.jpg")
        with self.assertRaises(ValueError):
            self.project.relink(target)

    def test_excludes_nested_project_recovery_and_links(self):
        self.image()
        self.image("backups/backup.jpg")
        nested = Project.create(self.source, self.source / "nested-project", "Nested")
        try:
            Image.new("RGB", (20, 20)).save(nested.folder / "not-a-photo-source.jpg")
        finally:
            nested.close()
        self.scan()
        self.assertEqual(self.project.photos()["total"], 1)

    def test_unreadable_images_are_visible_and_not_dropped(self):
        (self.source / "broken.jpg").write_bytes(b"not a photograph")
        (self.source / "camera.nef").write_bytes(b"unsupported raw fixture")
        scanner = self.scan()
        self.assertEqual(self.project.photos()["total"], 2)
        self.assertEqual(scanner.status()["summary"]["unreadable_or_unsupported"], 2)
        self.assertTrue(all(p["error"] for p in self.project.photos()["items"]))

    def test_failed_scan_does_not_mark_previous_inventory_missing(self):
        self.image()
        self.scan()
        scanner = Scanner(self.project)
        with patch.object(scanner, "_walk", side_effect=PermissionError("Disconnected")):
            scanner.start()
            scanner.thread.join(10)
        self.assertEqual(scanner.status()["state"], "failed")
        self.assertEqual(self.project.info()["counts"], {"present": 1})

    def test_cancel_keeps_checkpoints_and_previous_inventory(self):
        self.image()
        self.scan()
        self.image("second.jpg", "blue")
        scanner = Scanner(self.project)
        real = scanner._walk
        def cancel_after_file(folder):
            for path in real(folder):
                yield path
                scanner.cancel_event.set()
        with patch.object(scanner, "_walk", side_effect=cancel_after_file):
            scanner.start()
            scanner.thread.join(10)
        self.assertEqual(scanner.status()["state"], "cancelled")
        self.assertEqual(self.project.photos()["total"], 1)
        with self.project.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM scan_entries WHERE job_id=?", (scanner.job_id,)).fetchone()[0], 1)

    def test_open_marks_interrupted_scan_without_replay(self):
        with self.project.connect() as db:
            db.execute("INSERT INTO jobs(id,kind,state,started,updated) VALUES ('interrupted','inventory','running','2026','2026')")
        folder = self.project.folder
        self.project.close()
        self.project = Project(folder)
        self.assertEqual(Scanner(self.project).status()["state"], "interrupted")
        self.assertEqual(self.project.photos()["total"], 0)

    def test_project_lease_blocks_second_instance(self):
        with self.assertRaisesRegex(ValueError, "already open"):
            Project(self.project.folder)

    def test_never_overwrites_existing_project_or_folder(self):
        before = (self.project.folder / "project.json").read_bytes()
        with self.assertRaises(ValueError):
            Project.create(self.source, self.project.folder, "Overwrite")
        self.assertEqual((self.project.folder / "project.json").read_bytes(), before)

    def test_optimistic_review_version(self):
        self.image()
        self.scan()
        ident = self.project.photos()["items"][0]["id"]
        self.project.save_note(ident, "First", 0)
        with self.assertRaises(ValueError):
            self.project.save_note(ident, "Stale", 0)

    def test_imports_do_not_create_or_scan_projects(self):
        with patch("photoreview.project.Path.mkdir", side_effect=AssertionError("Import made a directory")), \
             patch("photoreview.project.sqlite3.connect", side_effect=AssertionError("Import opened a database")), \
             patch("os.scandir", side_effect=AssertionError("Import scanned files")):
            for name in ("photoreview", "photoreview.project", "photoreview.scanner", "photoreview.application", "photoreview.server"):
                importlib.reload(importlib.import_module(name))

    def test_application_blocks_project_switch_during_scan(self):
        application = Application(self.root / "state", self.root / "app")
        application.scanner = type("ActiveScan", (), {"active": True})()
        with self.assertRaises(ValueError):
            application.open(self.project.folder)

    def test_http_project_flow_token_preview_and_exit(self):
        application = Application(self.root / "state", self.root / "app")
        server = make_server(application)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        def request(route, body=None, token=None, headers=None):
            supplied = dict(headers or {})
            if token:
                supplied["X-PhotoReview-Token"] = token
            req = Request(base + route, data=json.dumps(body).encode() if body is not None else None, headers=supplied)
            return urlopen(req, timeout=10)
        try:
            self.image()
            with request("/api/state") as response:
                token = json.load(response)["token"]
            with self.assertRaises(HTTPError) as rejected:
                request("/api/project/create", {"source": str(self.source), "folder": str(self.root / "http-project"), "name": "HTTP"})
            self.assertEqual(rejected.exception.code, 403)
            with request("/api/project/create", {"source": str(self.source), "folder": str(self.root / "http-project"), "name": "HTTP"}, token) as response:
                project_id = json.load(response)["id"]
            with request("/api/scan/start", {"project_id": project_id}, token):
                pass
            application.scanner.thread.join(10)
            with request("/api/photos?project=" + project_id) as response:
                photo = json.load(response)["items"][0]
            with request(f"/api/thumbnail?project={project_id}&id={photo['id']}") as response:
                self.assertEqual(response.headers["Content-Type"], "image/jpeg")
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertTrue(response.read().startswith(b"\xff\xd8"))
            with request(f"/api/thumbnail?project={project_id}&id={photo['id']}&v={photo['sha256']}") as response:
                self.assertIn('immutable', response.headers['Cache-Control'])
            with request(f"/api/thumbnail?project={project_id}&id={photo['id']}&v=outdated") as response:
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
            with self.assertRaises(HTTPError):
                request("/api/review/note", {"project_id": "stale", "id": photo["id"], "note": "stale", "expected_version": 0}, token)
            with self.assertRaises(HTTPError) as foreign:
                request("/api/scan/start", {"project_id": project_id}, token, {"Origin": "https://example.invalid"})
            self.assertEqual(foreign.exception.code, 403)
            with self.assertRaises(HTTPError) as rebinding:
                request("/api/state", headers={"Host": "example.invalid"})
            self.assertEqual(rebinding.exception.code, 403)
            with request("/api/exit", {}, token):
                pass
        finally:
            server.shutdown()
            thread.join(10)
            server.server_close()
            application.close()


if __name__ == "__main__":
    unittest.main()
