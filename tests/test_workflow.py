"""End-to-end checks on generated media only, never the user's library."""
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from photoreview.analysis import Analyzer, date_candidates
from photoreview import library, runtime
from photoreview.operations import Operations, restore, signature
from photoreview.project import Project, digest_file
from photoreview.scanner import Scanner


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent / 'test-work')
        self.root = Path(self.temp.name)
        self.source = self.root / 'media'; self.source.mkdir()
        self.project = Project.create(self.source, self.root / 'project', 'Workflow')
        self.workers = []

    def tearDown(self):
        for worker in self.workers:
            if worker.active:
                if hasattr(worker, 'cancel'): worker.cancel()
                worker.thread.join(120)
        self.project.close(); self.temp.cleanup()

    def image(self, name='IMG_20200615_120000.jpg', color='#cf7452', gps=None):
        path = self.source / name; path.parent.mkdir(parents=True, exist_ok=True)
        im = Image.new('RGB', (160, 100), color)
        ImageDraw.Draw(im).rectangle((20, 20, 80, 70), fill='#174c35')
        im.save(path)
        if gps:
            result = runtime.run_exif(['-overwrite_original', '-GPSLatitude#='+str(gps[0]), '-GPSLongitude#='+str(gps[1]), str(path)])
            self.assertEqual(result.returncode, 0)
        return path

    def scan(self):
        scan = Scanner(self.project); self.workers.append(scan); scan.start(); scan.thread.join(90)
        self.assertFalse(scan.active); self.assertEqual(scan.status()['state'], 'completed', scan.status())
        return scan

    def analyze(self):
        scan = Scanner(self.project); worker = Analyzer(self.project, scan)
        self.workers.extend([scan, worker]); worker.start(); worker.thread.join(120)
        self.assertFalse(worker.active); self.assertEqual(worker.status()['state'], 'completed', worker.status())
        return worker

    def write(self):
        worker = Operations(self.project); self.workers.append(worker)
        preview = worker.preview(); worker.start(preview['id']); worker.thread.join(120)
        self.assertFalse(worker.active); self.assertEqual(worker.job['state'], 'completed')
        self.assertEqual(worker.job['failed'], [], worker.job)
        self.assertTrue(worker.job['finished'])
        self.assertGreaterEqual(worker.job['elapsed_seconds'],0)
        self.assertEqual(len(worker.job['results']),worker.job['total'])
        self.assertEqual(worker.job['written_embedded']+worker.job['written_companions'],worker.job['written'])
        return worker

    def test_context_scope_markers_and_selection_are_independent(self):
        self.image('Trip/IMG_20200615_120000.jpg', gps=(48.2,16.3))
        self.image('Trip/IMG_20200615_130000.jpg', color='#253a5d', gps=(48.2,16.3))
        self.image('Elsewhere/IMG_20200615_120000.jpg', color='#30bcde', gps=(50,10))
        self.analyze()
        request = dict(scope={'folder':'Trip'}, filters={'queue':'all','search':'120000'}, context=False, zoom=4)
        only = library.query(self.project, request)
        self.assertEqual((only['matching'], only['other'], only['total']), (1,1,1))
        both = library.query(self.project, {**request, 'context':True})
        self.assertEqual(both['total'],2)
        self.assertEqual(sum(c['matching'] for c in both['markers']),1)
        self.assertEqual(sum(c['other'] for c in both['markers']),1)
        targets = library.selection(self.project, request)
        self.assertEqual(len(targets),1)
        self.assertEqual(targets[0]['id'], only['items'][0]['id'])
        self.assertEqual(library.selection(self.project, {**request,'context':True}), targets)

    def test_date_candidates_preserve_ambiguity_and_precision(self):
        self.assertEqual(date_candidates('IMG_20200615_123456'), [{'date':'2020-06-15','time':'12:34:56'}])
        self.assertEqual(date_candidates('2020-06-15'), [{'date':'2020-06-15'}])
        self.assertEqual(len(date_candidates('01-02-2020')),2)
        self.assertEqual(len(date_candidates('050627_194353')),2)
        self.assertEqual(date_candidates('HPIM1706'),[])

    def test_automatic_ocr_evidence_is_cached_without_writes(self):
        path = self.image('undated.jpg'); original = digest_file(path)
        with patch.object(Analyzer, 'ocr', return_value=[dict(source='Date stamp',values={'date':'2008-06-15'},text='15/06/2008')]) as mocked:
            self.analyze(); self.assertEqual(mocked.call_count,1)
            self.analyze(); self.assertEqual(mocked.call_count,1)
        photo = library.records(self.project)[0]
        self.assertEqual(photo['evidence'][0]['source'],'Date stamp')
        self.assertEqual(photo['values']['date'],'')
        self.assertEqual(digest_file(path),original)

    def test_real_stamp_ocr(self):
        path=self.source/'stamp.jpg'
        image=Image.new('RGB',(1200,800),'#253d34')
        draw=ImageDraw.Draw(image); font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',30)
        draw.text((750,735),'15/06/2008',font=font,fill='#ffba50');image.save(path,quality=95)
        self.analyze()
        values=library.records(self.project)[0]['evidence']
        self.assertTrue(any(v['source']=='Date stamp' and v['values']['date']=='2008-06-15' for v in values),values)

    def test_local_folder_location_does_not_assign_coordinates(self):
        self.image('Vienna/IMG_20200615_120000.jpg'); self.analyze()
        photo=library.records(self.project)[0]
        locations=[c for c in photo['evidence'] if c['source']=='Place name']
        self.assertTrue(any(c['values']['city']=='Vienna' for c in locations))
        self.assertTrue(all('latitude' not in c['values'] for c in locations))
        self.assertEqual(photo['values']['latitude'],'')

    def test_preview_rejects_changed_reviews_and_source_files(self):
        path=self.image();self.scan();photo=library.records(self.project)[0]
        library.save(self.project,[dict(id=photo['id'],version=0,changes={'date':'2020-06-15'})])
        ops=Operations(self.project);preview=ops.preview()
        library.save(self.project,[dict(id=photo['id'],version=1,changes={'city':'Vienna'})])
        with self.assertRaises(ValueError):ops.start(preview['id'])
        path.write_bytes(path.read_bytes()+b'changed')
        with self.assertRaises(ValueError):ops.preview()

    def test_date_only_gps_unicode_write_preserves_image(self):
        path=self.image();self.scan();photo=library.records(self.project)[0]
        with Image.open(path) as image:before=image.tobytes()
        library.save(self.project,[dict(id=photo['id'],version=0,changes=dict(date='2008-06-15',time='',city='София',country='България',latitude='-33.865143',longitude='151.2099'))])
        self.write()
        with Image.open(path) as image:self.assertEqual(image.tobytes(),before)
        photo=library.records(self.project)[0]
        self.assertEqual(photo['values']['date'],'2008-06-15');self.assertEqual(photo['values']['time'],'')
        self.assertEqual(photo['values']['city'],'София');self.assertFalse(photo['changes'])
        self.assertTrue(list((self.project.folder/'backups/originals').rglob('*.jpg')))

    def test_duplicates_keep_evidence_and_restore_without_overwrite(self):
        first=self.image('IMG_20200615_120000.jpg');copy=self.source/'copy.jpg';shutil.copy2(first,copy)
        original=digest_file(first);self.analyze()
        with self.project.connect() as db:group=json.loads(db.execute('SELECT data FROM duplicate_groups').fetchone()[0])
        self.assertEqual(group['kind'],'Exact copies')
        photos={p['id']:p for p in library.records(self.project)}
        keep=next(i for i,p in photos.items() if p['name']==first.name)
        remove=next(i for i in group['ids'] if i!=keep)
        self.assertTrue(any(c['source']=='Duplicate' for c in photos[remove]['evidence']))
        library.keep(self.project,dict(group=group['id'],signature=group['signature'],keeper=keep,remove=[remove]))
        self.write();self.assertFalse(copy.exists());self.assertEqual(digest_file(first),original)
        restore(self.project,remove);self.assertEqual(digest_file(copy),original)
        with self.assertRaises(ValueError):restore(self.project,remove)

    def test_failed_keeper_write_retains_duplicate(self):
        first=self.image();copy=self.source/'copy.jpg';shutil.copy2(first,copy);self.analyze()
        with self.project.connect() as db:group=json.loads(db.execute('SELECT data FROM duplicate_groups').fetchone()[0])
        keeper=group['keeper'];other=next(i for i in group['ids'] if i!=keeper)
        library.save(self.project,[dict(id=keeper,version=0,changes={'city':'Vienna'})])
        library.keep(self.project,dict(group=group['id'],signature=group['signature'],keeper=keeper,remove=[other]))
        ops=Operations(self.project);self.workers.append(ops);preview=ops.preview()
        with patch('photoreview.operations.writer',side_effect=ValueError('Simulated write failure')):
            ops.start(preview['id']);ops.thread.join(60)
        self.assertEqual(len(ops.job['failed']),2);self.assertTrue(first.exists());self.assertTrue(copy.exists())

    def test_migration_retains_notes_ids_and_backup(self):
        self.image();self.scan();photo=library.records(self.project)[0]
        self.project.save_note(photo['id'],'Preserve this',0)
        folder=self.project.folder;self.project.close()
        with sqlite3.connect(folder/'photos.sqlite3') as db:db.execute("UPDATE meta SET value='1' WHERE key='schema_version'")
        db.close()
        manifest=json.loads((folder/'project.json').read_text());manifest['schema_version']=1;(folder/'project.json').write_text(json.dumps(manifest))
        self.project=Project(folder)
        p=library.records(self.project)[0];self.assertEqual(p['id'],photo['id']);self.assertEqual(p['values']['note'],'Preserve this')
        self.assertTrue(list((folder/'backups').glob('schema-1-*.sqlite3')))

    def test_interrupted_move_reconciles_to_complete_source(self):
        self.image();self.scan();photo=library.records(self.project)[0]
        from photoreview.operations import move
        with patch('pathlib.Path.unlink',side_effect=OSError('Interrupted')):
            with self.assertRaises(OSError):move(self.project,photo,'interrupted')
        ops=Operations(self.project);self.assertTrue(ops.status()['interrupted'])
        ops.reconcile();self.assertFalse(ops.status()['interrupted']);self.assertTrue(self.project.photo_path(photo).exists())

    def test_generated_videos_write_native_and_sidecar(self):
        for suffix,codec in [('.mp4','mpeg4'),('.avi','mpeg4'),('.mpg','mpeg1video'),('.3gp','h263')]:
            path=self.source/('VID_20200615_120000'+suffix)
            proc=runtime.run([runtime.executable('ffmpeg'),'-nostdin','-v','error','-y','-f','lavfi','-i','testsrc2=size=176x144:rate=25','-t','1','-an','-c:v',codec,str(path)],capture_output=True,timeout=45)
            self.assertEqual(proc.returncode,0)
        self.scan();photos=library.records(self.project)
        signatures={p['id']:video_packets(self.project.photo_path(p)) for p in photos}
        library.save(self.project,[dict(id=p['id'],version=0,changes=dict(date='2008-06-15',time='12:34:56',city='Vienna',latitude='48.2',longitude='16.3')) for p in photos])
        self.write()
        for p in library.records(self.project):
            self.assertEqual(video_packets(self.project.photo_path(p)),signatures[p['id']]);self.assertEqual(p['values']['date'],'2008-06-15');self.assertFalse(p['changes'])
        self.assertTrue((self.source/'VID_20200615_120000.mpg.xmp').is_file())

    def test_cross_volume_move_and_restore(self):
        import os
        with tempfile.TemporaryDirectory(prefix='photoreview-cross-') as temporary:
            if os.path.splitdrive(temporary)[0].casefold() == os.path.splitdrive(str(self.source))[0].casefold():
                self.skipTest('Two filesystem volumes are required')
            original=self.image();sha=digest_file(original)
            project=Project.create(self.source,Path(temporary)/'project','Cross volume')
            try:
                scan=Scanner(project);scan.start();scan.thread.join(30)
                photo=library.records(project)[0]
                from photoreview.operations import move
                move(project,photo,'cross-volume');self.assertFalse(original.exists())
                restore(project,photo['id']);self.assertEqual(digest_file(original),sha)
            finally:project.close()

    def test_interrupted_write_restores_backup_and_retains_pending_edits(self):
        path=self.image();self.scan();sha=digest_file(path);photo=library.records(self.project)[0]
        library.save(self.project,[dict(id=photo['id'],version=0,changes={'city':'Vienna'})])
        worker=Operations(self.project);preview=worker.preview();plan=preview['plans'][0]
        from photoreview.operations import writer
        writer(self.project,library.records(self.project)[0])
        self.assertNotEqual(digest_file(path),sha)
        operation=dict(id='interrupted-write',state='running',active=plan,total=1,done=0,written=0,moved=0,failed=[],succeeded=[])
        with self.project.connect() as db:db.execute('INSERT INTO operations VALUES (?,?)',(operation['id'],json.dumps(operation)))
        recovered=Operations(self.project);self.assertTrue(recovered.status()['interrupted'])
        with self.assertRaises(ValueError):recovered.preview()
        recovered.reconcile();self.assertEqual(digest_file(path),sha)
        self.assertEqual(library.records(self.project)[0]['changes']['city'],'Vienna')
        self.assertFalse(recovered.status()['interrupted'])

    def test_slow_thumbnail_source_checks_do_not_block_navigation(self):
        import threading
        from urllib.request import urlopen
        from photoreview.application import Application
        from photoreview.server import make_server
        self.image(); self.scan()
        folder=self.project.folder; self.project.close()
        application=Application(self.root/'state',self.root/'app'); application.open(folder)
        server=make_server(application)
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        base=f'http://127.0.0.1:{server.server_port}/'
        photo=library.records(application.project)[0]
        entered=threading.Event(); release=threading.Event(); errors=[]
        real_path=application.project.photo_path
        def delayed(item):
            entered.set(); release.wait(10)
            return real_path(item)
        def thumbnail():
            try:
                with urlopen(base+f'api/thumbnail?project={application.project.id}&id={photo["id"]}',timeout=15) as response:response.read()
            except Exception as exc:errors.append(str(exc))
        worker=None
        try:
            with patch.object(application.project,'photo_path',side_effect=delayed):
                worker=threading.Thread(target=thumbnail); worker.start()
                self.assertTrue(entered.wait(5))
                with urlopen(base+f'api/workspace?project={application.project.id}',timeout=2) as response:
                    self.assertEqual(response.status,200)
                self.assertFalse(release.is_set())
                release.set(); worker.join(15)
                self.assertFalse(worker.is_alive()); self.assertEqual(errors,[])
        finally:
            release.set()
            if worker:worker.join(15)
            server.shutdown(); server.server_close(); application.close(); self.project=Project(folder)

    def test_video_preparation_keeps_state_and_thumbnails_responsive(self):
        import threading
        from urllib.request import urlopen
        from photoreview.application import Application
        from photoreview.server import make_server
        self.image()
        video=self.source/'VID_20200615_120000.mpg'
        result=runtime.run([runtime.executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=176x144:rate=25','-t','1','-an','-c:v','mpeg1video',str(video)],capture_output=True,timeout=45)
        self.assertEqual(result.returncode,0);self.scan()
        folder=self.project.folder;self.project.close()
        application=Application(self.root/'state',self.root/'app');application.open(folder)
        server=make_server(application);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}/';entered=threading.Event();release=threading.Event();errors=[]
        real_run=application.playback._run
        def delayed(*args):
            entered.set();release.wait(10)
            return real_run(*args)
        photos=library.records(application.project);vid=next(p for p in photos if p['media_type']=='video');image=next(p for p in photos if p['media_type']=='photo')
        def playback():
            try:
                with urlopen(base+f'api/media?project={application.project.id}&id={vid["id"]}',timeout=20) as response:response.read()
            except Exception as exc:errors.append(str(exc))
        worker=None
        try:
            with patch.object(application.playback,'_run',side_effect=delayed):
                worker=threading.Thread(target=playback);worker.start();self.assertTrue(entered.wait(10))
                with urlopen(base+'api/state',timeout=2) as response:self.assertEqual(response.status,200)
                with urlopen(base+f'api/thumbnail?project={application.project.id}&id={image["id"]}',timeout=2) as response:self.assertEqual(response.status,200)
                release.set();worker.join(20);self.assertFalse(worker.is_alive());self.assertEqual(errors,[])
        finally:
            release.set()
            if worker:worker.join(20)
            server.shutdown();server.server_close();application.close();self.project=Project(folder)


def video_packets(path):
    from photoreview.preservation.video_metadata import packet_snapshot
    return packet_snapshot(path)
