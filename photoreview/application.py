"""One open project at a time, with independent application preferences."""
import json
from pathlib import Path
import threading
import re
import uuid

from . import __version__
from .project import Project, atomic_json, now
from .scanner import Scanner
from .analysis import Analyzer
from .operations import Operations
from .jobs import JobQueue
from .place_search import PlaceSearch
from .video_playback import Playback
from .runtime import dependencies


class Application:
    def __init__(self, state_folder, app_folder):
        self.state_folder = Path(state_folder).resolve()
        self.app_folder = Path(app_folder).resolve()
        self.project = None
        self.scanner = None
        self.analyzer = None
        self.operations = None
        self.lock = threading.RLock()
        self.jobs = JobQueue(self)
        self.place_search = PlaceSearch(self.state_folder)
        self.playback = Playback()

    def recent(self):
        try:
            value = json.loads((self.state_folder / "recent.json").read_text(encoding="utf-8"))
            return value if isinstance(value, list) else []
        except (FileNotFoundError, ValueError):
            return []

    def _remember(self):
        project = self.project
        self.state_folder.mkdir(parents=True, exist_ok=True)
        items = [r for r in self.recent() if r.get("folder") != str(project.folder)]
        atomic_json(self.state_folder / "recent.json", [{"name": project.name, "folder": str(project.folder), "opened": now(), "completed": project.info().get("completed")}, *items][:12])

    def require_idle(self, route=None):
        """Refuse work that is unsafe while a background job runs; `route` may be safe for that job."""
        if route is not None and self.jobs.allows(route):
            return
        if any(worker and worker.active for worker in (self.scanner, self.analyzer, self.operations)):
            raise ValueError("Wait for the current operation to finish, or cancel analysis")
        if route is None and any(e['state'] == 'queued' for e in self.jobs.list()):
            raise ValueError("Background jobs are queued; cancel them or wait for them to finish")

    def require_project(self):
        if self.project is None:
            raise ValueError("Open or create a project first")
        return self.project

    def open(self, folder):
        with self.lock:
            self.require_idle()
            if self.project and Path(folder).resolve() == self.project.folder:
                return self.project.info()
            project = Project(folder)
            self._activate(project)
            return project.info()

    def create(self, source, folder=None, name=None):
        with self.lock:
            self.require_idle()
            name = name or Path(source).name or 'Library'
            folder = folder or self.app_folder / 'Projects' / (re.sub(r'[^\w -]', '', name)[:70] + '-' + uuid.uuid4().hex[:8])
            project = Project.create(source, folder, name)
            self._activate(project)
            return project.info()

    def _activate(self, project):
        if self.project:
            self.playback.cancel_project(self.project.id)
            self.project.close()
        self.jobs.clear()
        self.project = project
        from .library import reconcile_external
        reconcile_external(project)
        self.scanner = Scanner(project, (self.app_folder, self.state_folder))
        self.analyzer = Analyzer(project, self.scanner)
        self.operations = Operations(project)
        self._remember()

    def deactivate(self):
        with self.lock:
            self.require_idle()
            if self.project:
                self._remember()
                self.playback.cancel_project(self.project.id)
                self.project.close()
            self.project = None; self.scanner = None; self.analyzer = None; self.operations = None
            self.jobs.clear()
        return {"closed": True}

    def close(self):
        with self.lock:
            self.jobs.clear()
            self.playback.close()
            if self.analyzer and self.analyzer.active:
                self.analyzer.cancel()
                self.analyzer.thread.join()
            if self.scanner and self.scanner.active:
                self.scanner.cancel()
                self.scanner.thread.join()
            if self.operations and self.operations.active:
                self.operations.thread.join()
            if self.project:
                self.project.close()

    def state(self):
        return {"project": self.project.info() if self.project else None, "recent": self.recent(),
                "job": (self.analyzer.status() if self.analyzer and self.analyzer.job_id else self.scanner.status() if self.scanner else None),
                "operation": self.operations.status() if self.operations else None, "dependencies": dependencies(),
                "jobs": self.jobs.list() if self.project else [],
                "version": __version__}
