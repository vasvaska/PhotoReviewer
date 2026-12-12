"""Removal staging and per-item review cancellation use disposable media only."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from photoreview import library, runtime
from photoreview.operations import Operations, restore, writer
from photoreview.project import Project, digest_file
from photoreview.scanner import Scanner


class RemovalReviewTests(unittest.TestCase):
    def setUp(self):
        work = Path(__file__).resolve().parent.parent / 'test-work'
        work.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='removal-review-', dir=work)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'; self.source.mkdir()
        self.project = Project.create(self.source, self.root / 'project', 'Removal review')
        self.workers = []

    def tearDown(self):
        for worker in self.workers:
            if worker.active:
                worker.thread.join(60)
        self.project.close()
        self.temp.cleanup()

    def image(self, name, color='red'):
        path = self.source / name
        Image.new('RGB', (64, 48), color).save(path)
        return path

    def scan(self):
        worker = Scanner(self.project); self.workers.append(worker)
        worker.start(); worker.thread.join(60)
        self.assertFalse(worker.active)
        self.assertEqual(worker.status()['state'], 'completed', worker.status())
        return library.records(self.project)

    def item(self, ident):
        return next(p for p in library.records(self.project) if p['id'] == ident)

    def mark(self, photos, marked=True):
        return library.stage_removal(self.project, dict(updates=[dict(id=p['id'], version=p['version']) for p in photos], marked=marked))

    def test_staging_and_undo_preserve_source_edits_and_note(self):
        path = self.image('photo.jpg'); original = digest_file(path)
        photo = self.scan()[0]
        library.save(self.project, [dict(id=photo['id'], version=0, changes=dict(city='Vienna', note='Keep this note'))])
        marked = self.mark([self.item(photo['id'])])['items'][0]
        self.assertTrue(marked['marked']); self.assertEqual(marked['removal_reason'], 'manual')
        self.assertEqual(digest_file(path), original)
        self.assertEqual(marked['values']['note'], 'Keep this note')
        with self.assertRaises(ValueError):
            writer(self.project, self.item(photo['id']))
        unmarked = self.mark([self.item(photo['id'])], False)['items'][0]
        self.assertFalse(unmarked['marked']); self.assertEqual(unmarked['changes']['city'], 'Vienna')
        self.assertEqual(unmarked['values']['note'], 'Keep this note')
        self.assertEqual(digest_file(path), original)

    def test_manual_confirmation_moves_and_restores_a_unique_photo(self):
        path = self.image('unique.jpg'); sha = digest_file(path)
        photo = self.scan()[0]; self.mark([photo])
        worker = Operations(self.project); self.workers.append(worker)
        preview = worker.preview()
        self.assertEqual(len(preview['plans']), 1)
        plan = preview['plans'][0]
        self.assertEqual(plan['reason'], 'manual'); self.assertNotIn('keeper', plan)
        worker.start(preview['id']); worker.thread.join(30)
        self.assertEqual(worker.job['failed'], []); self.assertEqual(worker.job['moved'], 1)
        self.assertFalse(path.exists())
        restore(self.project, photo['id'])
        self.assertEqual(digest_file(path), sha)
        restored = self.item(photo['id'])
        self.assertFalse(restored['removed']); self.assertFalse(restored['marked'])
        self.assertEqual(Operations(self.project).preview()['plans'], [])

    def test_cancel_metadata_is_per_item_and_preserves_notes(self):
        self.image('one.jpg'); self.image('two.jpg', 'blue')
        photos = self.scan()
        library.save(self.project, [dict(id=p['id'], version=0, changes={'city': 'Vienna', 'note': p['name']}) for p in photos])
        worker = Operations(self.project); preview = worker.preview()
        first = self.item(photos[0]['id'])
        result = library.cancel_pending(self.project, dict(id=first['id'], version=first['version'], kind='metadata'))
        self.assertFalse(result['changes']); self.assertEqual(result['values']['note'], first['name'])
        self.assertEqual(self.item(photos[1]['id'])['changes']['city'], 'Vienna')
        with self.assertRaises(ValueError):
            worker.start(preview['id'])
        self.assertEqual([p['id'] for p in worker.preview()['plans']], [photos[1]['id']])
        with self.assertRaises(ValueError):
            library.cancel_pending(self.project, dict(id=first['id'], version=first['version'], kind='metadata'))

    def test_cancel_removal_reveals_pending_metadata_without_losing_it(self):
        self.image('photo.jpg'); photo = self.scan()[0]
        library.save(self.project, [dict(id=photo['id'], version=0, changes={'city': 'Vienna'})])
        self.mark([self.item(photo['id'])])
        preview = Operations(self.project).preview()
        self.assertEqual([p['kind'] for p in preview['plans']], ['remove'])
        current = self.item(photo['id'])
        library.cancel_pending(self.project, dict(id=current['id'], version=current['version'], kind='remove'))
        self.assertEqual([p['kind'] for p in Operations(self.project).preview()['plans']], ['write'])
        current = self.item(photo['id']); self.assertEqual(current['changes']['city'], 'Vienna')
        self.mark([current])
        current = self.item(photo['id'])
        library.cancel_pending(self.project, dict(id=current['id'], version=current['version'], kind='metadata'))
        self.assertTrue(self.item(photo['id'])['marked'])
        self.assertFalse(self.item(photo['id'])['changes'])

    def test_stale_batch_staging_is_atomic(self):
        self.image('one.jpg'); self.image('two.jpg', 'blue'); photos = self.scan()
        library.save(self.project, [dict(id=photos[1]['id'], version=0, changes={'note': 'New review'})])
        with self.assertRaises(ValueError):
            self.mark(photos)
        self.assertFalse(any(p['marked'] for p in library.records(self.project)))
        self.assertEqual(self.item(photos[0]['id'])['version'], 0)

    def test_cancelling_one_duplicate_copy_keeps_other_decisions(self):
        original = self.image('keeper.jpg')
        shutil.copy2(original, self.source / 'copy1.jpg'); shutil.copy2(original, self.source / 'copy2.jpg')
        photos = self.scan(); ids = [p['id'] for p in photos]
        keeper = next(p['id'] for p in photos if p['name'] == 'keeper.jpg')
        copies = [i for i in ids if i != keeper]
        group = dict(id='duplicates', ids=ids, signature='fixture-signature', kind='Exact copies', keeper=keeper)
        with self.project.connect() as db:
            db.execute('INSERT INTO duplicate_groups VALUES (?,?)', (group['id'], json.dumps(group)))
        library.keep(self.project, dict(group=group['id'], signature=group['signature'], keeper=keeper, remove=copies))
        photo = self.item(copies[0])
        library.cancel_pending(self.project, dict(id=photo['id'], version=photo['version'], kind='remove'))
        self.assertFalse(self.item(copies[0])['marked']); self.assertTrue(self.item(copies[1])['marked'])
        plan = Operations(self.project).preview()['plans']
        self.assertEqual([p['id'] for p in plan], [copies[1]])
        self.assertEqual(plan[0]['keeper'], keeper)
        self.mark([self.item(keeper)])
        with self.assertRaisesRegex(ValueError, 'keeper'):
            Operations(self.project).preview()

    def test_video_companion_moves_and_restore_never_overwrites(self):
        video = self.source / 'video.mpg'
        process = runtime.run([runtime.executable('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=size=176x144:rate=25', '-t', '1', '-an', '-c:v', 'mpeg1video', str(video)], capture_output=True, timeout=30)
        self.assertEqual(process.returncode, 0)
        companion = Path(str(video) + '.xmp')
        process = runtime.run_exif(['-overwrite_original', '-XMP-photoshop:City=Vienna', str(companion)])
        self.assertEqual(process.returncode, 0)
        sha, companion_sha = digest_file(video), digest_file(companion)
        photo = self.scan()[0]; self.mark([photo])
        worker = Operations(self.project); self.workers.append(worker)
        worker.start(worker.preview()['id']); worker.thread.join(30)
        self.assertEqual(worker.job['failed'], [])
        self.assertFalse(video.exists()); self.assertFalse(companion.exists())
        video.write_bytes(b'Existing replacement')
        with self.assertRaisesRegex(ValueError, 'overwrites'):
            restore(self.project, photo['id'])
        self.assertEqual(video.read_bytes(), b'Existing replacement')
        video.unlink(); restore(self.project, photo['id'])
        self.assertEqual(digest_file(video), sha); self.assertEqual(digest_file(companion), companion_sha)

    def test_staging_persists_and_unknown_or_missing_targets_are_rejected(self):
        self.image('one.jpg'); photo = self.scan()[0]
        self.mark([photo]); folder = self.project.folder; self.project.close(); self.project = Project(folder)
        self.assertTrue(self.item(photo['id'])['marked'])
        with self.assertRaises(ValueError):
            library.stage_removal(self.project, dict(updates=[dict(id='missing', version=0)], marked=True))
        with self.project.connect() as db:
            db.execute("UPDATE photos SET state='missing' WHERE id=?", (photo['id'],))
        current = self.item(photo['id'])
        with self.assertRaises(ValueError):
            self.mark([current])
        library.cancel_pending(self.project, dict(id=current['id'], version=current['version'], kind='all'))
        self.assertFalse(self.item(photo['id'])['marked'])

    def test_public_media_details_are_enriched_without_raw_metadata(self):
        self.image('one.jpg'); photo = self.scan()[0]
        with self.project.connect() as db:
            metadata = json.loads(db.execute('SELECT metadata FROM photos WHERE id=?', (photo['id'],)).fetchone()[0])
            metadata.update({'IFD0:Make': 'Canon', 'IFD0:Model': 'Canon EOS', 'ExifIFD:LensModel': '50mm', 'duration': '125.5', 'QuickTime:VideoFrameRate': 25, 'QuickTime:CompressorName': 'H.264'})
            db.execute('UPDATE photos SET metadata=? WHERE id=?', (json.dumps(metadata), photo['id']))
        public = library.public(self.item(photo['id']))
        self.assertEqual(public['camera'], 'Canon EOS'); self.assertEqual(public['lens'], '50mm')
        self.assertEqual(public['duration'], 125.5); self.assertEqual(public['frame_rate'], 25)
        self.assertEqual(public['video_codec'], 'H.264'); self.assertNotIn('metadata', public)


if __name__ == '__main__':
    unittest.main()
