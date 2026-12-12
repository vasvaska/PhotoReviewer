"""Navigation reuses derived metadata, but never stale or mutable review data."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from photoreview import library
from photoreview.project import Project, insert_photo


class QueryCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root = Path(self.temp.name)
        (self.root/'media').mkdir()
        self.project = Project.create(self.root/'media', self.root/'project', 'Query cache')
        with self.project.connect() as db:
            insert_photo(db, 'one', dict(rel='one.jpg', sha256='hash', size=1, mtime_ns=0,
                format='JPEG', width=100, height=80, frames=1,
                metadata={'ExifIFD:DateTimeOriginal': '2020:06:15 12:00:00'}, error=''), 'fixture')

    def tearDown(self):
        self.project.close()
        self.temp.cleanup()

    def query(self, **filters):
        return library.query(self.project, {'filters': {'queue': 'all', **filters}})

    def test_navigation_reuses_records_without_leaking_mutable_values(self):
        with patch.object(library, 'records', wraps=library.records) as records:
            first = self.query(year='2020')
            first['items'][0]['values']['city'] = 'Must not leak'
            self.assertEqual(self.query()['items'][0]['values']['city'], '')
            self.assertEqual(self.query(year='2021')['total'], 0)
            self.assertEqual(records.call_count, 1)

    def test_edit_removal_and_note_commits_invalidate_the_snapshot(self):
        self.query()
        library.save(self.project, [dict(id='one', version=0, changes={'date': '2021-06-15'})])
        edited = self.query(year='2021')['items'][0]
        self.assertEqual(self.query(year='2020')['total'], 0)
        library.stage_removal(self.project, dict(updates=[dict(id='one', version=edited['version'])], marked=True))
        self.assertEqual(self.query()['total'],0)
        marked = self.query(queue='removals')['items'][0]
        self.assertTrue(marked['marked'])
        library.cancel_pending(self.project, dict(id='one', version=marked['version'], kind='remove'))
        self.assertFalse(self.query()['items'][0]['marked'])
        self.project.save_note('one', 'New note', 0)
        self.assertEqual(self.query()['items'][0]['values']['note'], 'New note')

    def test_background_database_commits_are_seen_without_manual_invalidation(self):
        self.query()
        def update():
            with closing(sqlite3.connect(self.project.folder/'photos.sqlite3')) as db:
                with db:
                    db.execute('UPDATE photos SET metadata=? WHERE id=?',
                               (json.dumps({'ExifIFD:DateTimeOriginal': '2005:01:01 00:00:00'}), 'one'))
        worker = threading.Thread(target=update)
        worker.start(); worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.query(year='2005')['total'], 1)
        self.assertEqual(self.query(year='2020')['total'], 0)
