"""Review stays cheap while writes continue to verify source bytes fully."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from photoreview import library
from photoreview.operations import Operations
from photoreview.project import Project, insert_photo, digest_file


class FastReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root=Path(self.temp.name);(self.root/'media').mkdir()
        self.project=Project.create(self.root/'media', self.root/'project', 'Fast review')
        self.path=self.root/'media'/'one.jpg';self.path.write_bytes(b'source bytes')
        stat=self.path.stat()
        with self.project.connect() as db:
            for ident in ('one','unrelated'):
                insert_photo(db,ident,dict(rel=ident+'.jpg',sha256=digest_file(self.path),size=stat.st_size,mtime_ns=stat.st_mtime_ns,format='JPEG',width=100,height=80,frames=1,metadata={},error=''),'fixture')
        library.save(self.project,[dict(id='one',version=0,changes={'city':'Vienna'})])

    def tearDown(self):
        self.project.close();self.temp.cleanup()

    def test_preview_reads_only_drafts_and_does_not_hash_media(self):
        with patch('photoreview.operations.digest_file',side_effect=AssertionError('review should not read media bytes')), patch('photoreview.operations.records',wraps=library.records) as records:
            preview=Operations(self.project).preview()
        self.assertEqual(len(preview['plans']),1)
        self.assertEqual(records.call_args.args[1],{'one'})
        self.assertEqual(preview['plans'][0]['signature']['sha256'],digest_file(self.path))

    def test_same_size_same_timestamp_change_is_rejected_before_writer(self):
        ops=Operations(self.project);preview=ops.preview();stat=self.path.stat()
        self.path.write_bytes(b'changed data');os.utime(self.path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        with patch('photoreview.operations.writer',side_effect=AssertionError('changed bytes must never reach writer')) as writer:
            ops.start(preview['id']);ops.thread.join(5)
        self.assertFalse(ops.active);self.assertEqual(ops.job['written'],0);self.assertEqual(len(ops.job['failed']),1)
        writer.assert_not_called()

    def test_many_drafts_use_no_full_media_reads(self):
        # Shared generated media data is enough to measure the review path.
        stat=self.path.stat();sha=digest_file(self.path)
        with self.project.connect() as db:
            for index in range(500):
                ident='draft-'+str(index);path=self.root/'media'/(ident+'.jpg');path.write_bytes(b'source bytes');os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
                insert_photo(db,ident,dict(rel=path.name,sha256=sha,size=stat.st_size,mtime_ns=stat.st_mtime_ns,format='JPEG',width=100,height=80,frames=1,metadata={},error=''),'fixture')
                db.execute('INSERT INTO edits VALUES (?,?,?,?,?)',(ident,json.dumps({'city':'Vienna'}),1,0,'fixture'))
        before=time.monotonic()
        with patch('photoreview.operations.digest_file',side_effect=AssertionError('unexpected full read')):
            preview=Operations(self.project).preview()
        elapsed=time.monotonic()-before
        self.assertEqual(len(preview['plans']),501)
        (Path(__file__).resolve().parent.parent/'demo/qa/fast-review-results.json').write_text(json.dumps(dict(passed=True,drafts=501,preview_seconds=round(elapsed,3),full_media_reads=0)),encoding='utf8')

    def test_scoped_retry_excludes_unrelated_new_drafts(self):
        target=self.root/'media'/'unrelated.jpg';target.write_bytes(self.path.read_bytes())
        stat=self.path.stat();os.utime(target,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        library.save(self.project,[dict(id='unrelated',version=0,changes={'city':'Paris'})])
        preview=Operations(self.project).preview(['one'])
        self.assertEqual([p['id'] for p in preview['plans']],['one'])
        self.assertEqual(library.records(self.project,['unrelated'])[0]['changes'],{'city':'Paris'})
