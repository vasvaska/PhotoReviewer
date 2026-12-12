"""Background action queue: ordering, safe routes, cancellation and re-verification."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from PIL import Image

from photoreview import library
from photoreview.jobs import JobQueue
from photoreview.operations import Operations
from photoreview.project import Project
from photoreview.scanner import Scanner


class FakeWorker:
    def __init__(self):
        self.active = False; self.started = []; self.job_id = None; self.job = None; self.fail = None

    def finish(self, state='completed'):
        self.active = False
        if self.job: self.job['state'] = state


class FakeAnalyzer(FakeWorker):
    def start(self):
        self.active = True; self.job_id = 'analysis-%d' % len(self.started); self.started.append(self.job_id)
        self.state = 'running'; return self.job_id

    def status(self):
        return dict(state=self.state, processed=3, summary=dict(stage='Duplicates', total=9), error='')

    def cancel(self):
        self.state = 'cancelled'; self.active = False


class FakeOperations(FakeWorker):
    def require_reconciled(self):
        pass

    def start_preview(self, preview):
        if self.fail: raise ValueError(self.fail)
        self.active = True; self.started.append(preview)
        self.job = dict(id='write-%d' % len(self.started), state='running', done=0, total=len(preview['plans']), failed=[])
        return self.job


class FakeProject:
    def __init__(self, previews):
        self.previews = previews

    def connect(self):
        previews = self.previews

        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def execute(self, sql, args):
                data = previews.get(args[0])
                return type('Rows', (), {'fetchone': lambda self: (json.dumps(data),) if data else None})()
        return Connection()


class FakeApplication:
    def __init__(self):
        self.lock = threading.RLock(); self.scanner = None
        self.analyzer = FakeAnalyzer(); self.operations = FakeOperations()
        self.project = FakeProject({'p1': dict(id='p1', plans=[dict(kind='write', id='a'), dict(kind='remove', id='b')]),
                                    'p2': dict(id='p2', plans=[dict(kind='write', id='c')])})
        self.jobs = JobQueue(self)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.app = FakeApplication(); self.queue = self.app.jobs

    def tearDown(self):
        self.queue.clear()

    def states(self):
        return [(e['kind'], e['state']) for e in self.queue.list()]

    def test_jobs_run_one_at_a_time_in_order(self):
        first = self.queue.submit('analysis')
        self.assertEqual(first['state'], 'running'); self.assertEqual(first['job_id'], 'analysis-0')
        write = self.queue.submit('write', 'p1')
        self.assertEqual(write['state'], 'queued'); self.assertEqual(write['label'], 'Write changes · 1 metadata, 1 removal')
        self.assertNotIn('preview', write, 'Plans stay on the server')
        self.app.project.previews.clear()  # Later edits invalidate stored previews; the queued plans survive.
        self.assertEqual(self.app.operations.started, [])
        self.assertEqual(self.queue.list()[0]['progress'], dict(stage='Duplicates', done=3, total=9))
        self.app.analyzer.state = 'completed'; self.app.analyzer.active = False
        self.queue._pump()
        self.assertEqual(self.states(), [('analysis', 'completed'), ('write', 'running')])
        self.assertEqual([p['id'] for p in self.app.operations.started], ['p1'])
        self.app.operations.finish('completed'); self.queue._pump()
        self.assertEqual(self.states()[-1], ('write', 'completed'))

    def test_safe_routes_follow_the_running_job(self):
        self.assertTrue(self.queue.allows('/api/duplicates/keep'))
        self.queue.submit('analysis')
        for route in ('/api/review/save', '/api/review/note', '/api/removals/stage', '/api/changes/preview', '/api/selection', '/api/preferences'):
            self.assertTrue(self.queue.allows(route), route)
        for route in ('/api/duplicates/keep', '/api/project/close', '/api/project/complete'):
            self.assertFalse(self.queue.allows(route), route)
        self.app.analyzer.state = 'completed'; self.app.analyzer.active = False
        self.queue.submit('write', 'p2')
        self.assertTrue(self.queue.allows('/api/selection')); self.assertTrue(self.queue.allows('/api/preferences'))
        self.assertFalse(self.queue.allows('/api/review/save')); self.assertFalse(self.queue.allows('/api/changes/preview'))

    def test_duplicate_analysis_is_refused_and_queued_jobs_can_be_cancelled(self):
        self.queue.submit('write', 'p2')
        queued = self.queue.submit('analysis')
        with self.assertRaisesRegex(ValueError, 'already queued'):
            self.queue.submit('analysis')
        self.assertEqual(self.queue.cancel(queued['id'])['state'], 'cancelled')
        self.app.operations.finish('completed'); self.queue._pump()
        self.assertEqual(self.app.analyzer.started, [], 'A cancelled job never starts')
        with self.assertRaisesRegex(ValueError, 'cannot be stopped'):
            self.queue.submit('write', 'p1'); self.queue.cancel(self.queue.list()[-1]['id'])

    def test_running_analysis_cancels_and_failed_starts_do_not_block_the_queue(self):
        running = self.queue.submit('analysis')
        self.queue.submit('write', 'p1'); self.queue.submit('write', 'p2')
        self.app.operations.fail = 'Review changed; reopen confirmation'
        self.queue.cancel(running['id']); self.queue._pump()
        states = self.queue.list()
        self.assertEqual([e['state'] for e in states], ['cancelled', 'failed', 'failed'])
        self.assertEqual(states[1]['error'], 'Review changed; reopen confirmation')
        with self.assertRaisesRegex(ValueError, 'reopen confirmation'):
            self.queue.submit('write', 'missing')

    def test_timer_starts_the_next_job_without_a_request(self):
        self.queue.submit('analysis'); self.queue.submit('write', 'p2')
        self.app.analyzer.state = 'completed'; self.app.analyzer.active = False
        for _ in range(40):
            if self.app.operations.started: break
            time.sleep(.05)
        self.assertEqual([p['id'] for p in self.app.operations.started], ['p2'])


class QueuedWriteVerificationTests(unittest.TestCase):
    def setUp(self):
        work = Path(__file__).resolve().parent.parent / 'test-work'
        self.temp = tempfile.TemporaryDirectory(prefix='jobs-', dir=work)
        root = Path(self.temp.name); source = root / 'source'; source.mkdir()
        for name, color in (('a.jpg', 'red'), ('b.jpg', 'blue')):
            Image.new('RGB', (64, 48), color).save(source / name)
        self.project = Project.create(source, root / 'project', 'Jobs')
        scanner = Scanner(self.project); scanner.start(); scanner.thread.join(60)
        self.operations = Operations(self.project)

    def tearDown(self):
        if self.operations.active: self.operations.thread.join(60)
        self.project.close(); self.temp.cleanup()

    def test_queued_plans_are_reverified_when_they_start(self):
        a, b = sorted(library.records(self.project), key=lambda p: p['rel'])
        library.save(self.project, [dict(id=a['id'], version=a['version'], changes=dict(city='Vienna'))])
        preview = self.operations.preview()
        a = next(p for p in library.records(self.project) if p['id'] == a['id'])
        library.save(self.project, [dict(id=a['id'], version=a['version'], changes=dict(city='Graz'))])
        with self.assertRaisesRegex(ValueError, 'Review changed'):
            self.operations.start_preview(preview)
        self.assertFalse(self.operations.active)

    def test_queued_duplicate_removal_needs_its_decision(self):
        a, b = sorted(library.records(self.project), key=lambda p: p['rel'])
        plan = dict(kind='remove', id=b['id'], rel=b['rel'], version=b['version'], reason='duplicate', keeper=a['id'],
                    keeper_signature=dict(sha256=a['sha256'], companion=None, version=a['version']),
                    signature=dict(sha256=b['sha256'], companion=None, version=b['version']))
        with self.assertRaisesRegex(ValueError, 'Duplicate group changed'):
            self.operations.start_preview(dict(id='queued', plans=[plan]))
        self.assertFalse(self.operations.active)


if __name__ == '__main__':
    unittest.main()
