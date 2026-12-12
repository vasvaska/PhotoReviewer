"""Background action queue: slow work runs as one job at a time, in order.

Analysis (inventory + evidence + duplicates) and verified writes are queued
instead of refused while another job runs. The interface keeps working where
that is safe: during analysis, review edits, notes, removals and change
previews stay available; during writes only read-only requests and
preferences do. A queued write keeps the exact plans the user approved and is
re-verified (item versions, file signatures, duplicate decisions) when it
starts, so anything edited in the meantime fails safely instead of writing.
"""
import json
import threading
import uuid

from .project import now

# Routes that remain safe while a job of the given kind runs.
SAFE_WHILE = {
    'analysis': {'/api/selection', '/api/preferences', '/api/review/note', '/api/review/save',
                 '/api/removals/stage', '/api/changes/cancel', '/api/changes/preview'},
    'write': {'/api/selection', '/api/preferences'},
}
FINISHED = ('completed', 'failed', 'cancelled')
HISTORY = 20


class JobQueue:
    def __init__(self, application):
        self.app = application
        self.lock = threading.RLock()
        self.entries = []
        self.timer = None

    # -- state -----------------------------------------------------------
    def running_kind(self):
        """Kind of the job currently running, whether or not it was queued."""
        app = self.app
        if app.operations and app.operations.active:
            return 'write'
        if (app.analyzer and app.analyzer.active) or (app.scanner and app.scanner.active):
            return 'analysis'
        return None

    def allows(self, route):
        kind = self.running_kind()
        return kind is None or route in SAFE_WHILE[kind]

    def list(self):
        with self.lock:
            self._refresh()
            return [self._public(e) for e in self.entries]

    @staticmethod
    def _public(entry):
        return {k: v for k, v in entry.items() if k != 'preview'}

    # -- submission --------------------------------------------------------
    def submit(self, kind, preview_id=None):
        if kind not in ('analysis', 'write'):
            raise ValueError('Unknown background job')
        with self.lock:
            self._refresh()
            if kind == 'analysis' and any(e['kind'] == 'analysis' and e['state'] in ('queued', 'running') for e in self.entries):
                raise ValueError('Analysis is already queued or running')
            entry = dict(id=uuid.uuid4().hex, kind=kind, state='queued', created=now(), started=None, finished=None,
                         error='', label='Analyze library', progress=None)
            if kind == 'write':
                entry['preview'] = self._preview(preview_id)
                plans = entry['preview']['plans']
                writes = sum(p['kind'] == 'write' for p in plans)
                removals = len(plans) - writes
                entry['label'] = 'Write changes · ' + ', '.join(
                    part for part in (f'{writes} metadata' if writes else '', f'{removals} removal{"s" * (removals != 1)}' if removals else '') if part)
            self.entries.append(entry)
            self._trim()
            self._pump()
            return self._public(entry)

    def _preview(self, preview_id):
        if not isinstance(preview_id, str):
            raise ValueError('Changes changed; reopen confirmation')
        with self.app.project.connect() as db:
            row = db.execute('SELECT data FROM previews WHERE id=?', (preview_id,)).fetchone()
        if not row:
            raise ValueError('Changes changed; reopen confirmation')
        preview = json.loads(row[0])
        if not preview['plans']:
            raise ValueError('No approved changes')
        return preview

    def cancel(self, ident):
        with self.lock:
            self._refresh()
            entry = next((e for e in self.entries if e['id'] == ident), None)
            if not entry:
                raise ValueError('Unknown background job')
            if entry['state'] == 'queued':
                entry.update(state='cancelled', finished=now(), error='Cancelled before it started')
                entry.pop('preview', None)
            elif entry['state'] == 'running' and entry['kind'] == 'analysis':
                self.app.analyzer.cancel()
            elif entry['state'] == 'running':
                raise ValueError('Verified writes finish the current batch; they cannot be stopped midway')
            return self._public(entry)

    def clear(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.timer = None
            self.entries = []

    # -- scheduling --------------------------------------------------------
    def _pump(self):
        with self.lock:
            self._refresh()
            if self.running_kind() is None:
                for entry in self.entries:
                    if entry['state'] != 'queued':
                        continue
                    try:
                        self._start(entry)
                    except Exception as exc:  # A job that cannot start fails alone; the queue continues.
                        entry.update(state='failed', finished=now(), error=str(exc))
                        entry.pop('preview', None)
                        continue
                    break
            waiting = any(e['state'] in ('queued', 'running') for e in self.entries)
            if waiting and not (self.timer and self.timer.is_alive()):
                self.timer = threading.Timer(0.4, self._tick)
                self.timer.daemon = True
                self.timer.start()

    def _tick(self):
        with self.lock:
            self.timer = None
        # Same lock order as request handlers (application, then queue), so a
        # queued job never starts in the middle of an edit request.
        try:
            with self.app.lock:
                if self.app.jobs is self:
                    self._pump()
        except Exception:
            pass

    def _start(self, entry):
        app = self.app
        app.operations.require_reconciled()
        if entry['kind'] == 'analysis':
            entry['job_id'] = app.analyzer.start()
        else:
            entry['job_id'] = app.operations.start_preview(entry.pop('preview'))['id']
        entry.update(state='running', started=now())

    def _refresh(self):
        """Mirror the worker's progress into the running entry."""
        for entry in self.entries:
            if entry['state'] != 'running':
                continue
            if entry['kind'] == 'analysis':
                status = self.app.analyzer.status() if self.app.analyzer and self.app.analyzer.job_id == entry.get('job_id') else None
                if not status:
                    continue
                summary = status.get('summary') or {}
                entry['progress'] = dict(stage=summary.get('stage', ''), done=status.get('processed') or 0, total=summary.get('total') or 0)
                state = status['state']
                if state in FINISHED and not self.app.analyzer.active:
                    entry.update(state=state, finished=now(), error=status.get('error') or '')
            else:
                job = self.app.operations.job if self.app.operations else None
                if not job or job.get('id') != entry.get('job_id'):
                    continue
                entry['progress'] = dict(stage='Writing', done=job.get('done', 0), total=job.get('total', 0))
                if job['state'] != 'running' and not self.app.operations.active:
                    failed = len(job.get('failed') or [])
                    entry.update(state='completed' if job['state'] == 'completed' and not failed else 'failed', finished=now(),
                                 error=f'{failed} item{"s" * (failed != 1)} failed' if failed else ('' if job['state'] == 'completed' else job['state']))

    def _trim(self):
        finished = [e for e in self.entries if e['state'] in FINISHED]
        for entry in finished[:max(0, len(finished) - HISTORY)]:
            self.entries.remove(entry)
