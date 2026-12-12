"""Playback strategy, compatibility, cache validity, and cancellation."""
import json
from pathlib import Path
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from photoreview import runtime
from photoreview.project import digest_file
from photoreview.video_playback import Playback,probe,compatible_video
def packet_payloads(path):
    result=runtime.run([runtime.executable('ffprobe'),'-v','error','-show_packets','-show_data_hash','sha256','-show_entries','packet=stream_index,data_hash','-of','json',str(path)],capture_output=True,timeout=20)
    data=json.loads(result.stdout);groups={}
    for packet in data['packets']:groups.setdefault(packet['stream_index'],[]).append(packet['data_hash'])
    return groups


class VideoPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        cls.root=Path(cls.temp.name);cls.source=cls.root/'source';cls.source.mkdir()
        cls.media={}
        for name,codec,pixel in [('direct.mp4','libx264','yuv420p'),('remux.mkv','libx264','yuv420p'),('444.mkv','libx264','yuv444p'),('legacy.avi','mpeg4','yuv420p')]:
            path=cls.source/name
            result=runtime.run([runtime.executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc=size=128x96:rate=12','-f','lavfi','-i','sine=frequency=330:sample_rate=48000','-t','3','-c:v',codec,'-pix_fmt',pixel,'-c:a','aac',str(path)],capture_output=True,timeout=30)
            assert result.returncode==0,result.stderr
            cls.media[name]=path

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def setUp(self):
        self.work=tempfile.TemporaryDirectory(dir=self.root)
        self.project=types.SimpleNamespace(id=Path(self.work.name).name,folder=Path(self.work.name))
        self.service=Playback()

    def tearDown(self):self.service.close();self.work.cleanup()

    def photo(self,name):
        p=self.media[name];st=p.stat()
        return dict(id=name,sha256=digest_file(p),size=st.st_size,mtime_ns=st.st_mtime_ns)

    def ready(self,name,force=False):
        photo=self.photo(name);r=self.service.prepare(self.project,photo,self.media[name],force)
        deadline=time.monotonic()+30
        while r['state'] not in ('ready','error','cancelled'):
            self.assertLess(time.monotonic(),deadline,r);time.sleep(.03);r=self.service.status(self.project,r['ticket'])
        self.assertEqual(r['state'],'ready',r)
        return r,self.service.ready(self.project,photo,r['ticket'])

    def test_compatible_mp4_served_directly_without_transcoding(self):
        with patch.object(self.service,'_run',side_effect=AssertionError('unnecessary conversion')):
            status,path=self.ready('direct.mp4')
        self.assertEqual(status['mode'],'direct');self.assertEqual(path,self.media['direct.mp4'])

    def test_mkv_remux_keeps_encoded_packets_and_source_unchanged(self):
        original=self.photo('remux.mkv')['sha256'];status,path=self.ready('remux.mkv')
        self.assertEqual(status['mode'],'remux');self.assertNotEqual(path,self.media['remux.mkv'])
        self.assertEqual(packet_payloads(path),packet_payloads(self.media['remux.mkv']))
        self.assertEqual(digest_file(self.media['remux.mkv']),original)

    def test_444_and_legacy_formats_create_browser_compatible_video(self):
        for name in ('444.mkv','legacy.avi'):
            status,path=self.ready(name);self.assertEqual(status['mode'],'convert')
            self.assertEqual(probe(path)['video']['pix_fmt'],'yuv420p');self.assertTrue(compatible_video(probe(path)['video']))

    def test_force_compatible_preview_avoids_direct_strategy(self):
        status,path=self.ready('direct.mp4',True);self.assertEqual(status['mode'],'convert');self.assertNotEqual(path,self.media['direct.mp4'])

    def test_concurrent_viewers_share_preparation_and_one_can_close(self):
        entered=threading.Event();release=threading.Event();real=self.service._run
        def delayed(*args):entered.set();release.wait(5);return real(*args)
        with patch.object(self.service,'_run',side_effect=delayed) as run:
            photo=self.photo('remux.mkv');a=self.service.prepare(self.project,photo,self.media['remux.mkv']);self.assertTrue(entered.wait(3))
            b=self.service.prepare(self.project,photo,self.media['remux.mkv']);self.service.cancel(self.project,a['ticket']);release.set()
            deadline=time.monotonic()+15
            while self.service.status(self.project,b['ticket'])['state'] not in ('ready','error'):
                self.assertLess(time.monotonic(),deadline);time.sleep(.05)
            self.assertEqual(self.service.status(self.project,b['ticket'])['state'],'ready');self.assertEqual(run.call_count,1)

    def test_cancel_cleans_temporary_files_and_does_not_publish_preview(self):
        entered=threading.Event()
        def slow(job,*args):
            entered.set();job['stop'].wait(5);raise InterruptedError()
        with patch.object(self.service,'_run',side_effect=slow):
            result=self.service.prepare(self.project,self.photo('remux.mkv'),self.media['remux.mkv']);self.assertTrue(entered.wait(3))
            self.service.cancel(self.project,result['ticket']);self.service.cancel_project(self.project.id)
        self.assertFalse(list(self.project.folder.rglob('*.mp4')))

    def test_invalid_media_reports_error_instead_of_hanging(self):
        path=self.project.folder/'broken.mp4';path.write_bytes(b'broken data');st=path.stat()
        result=self.service.prepare(self.project,dict(id='bad',sha256=digest_file(path),size=st.st_size,mtime_ns=st.st_mtime_ns),path)
        for _ in range(200):
            result=self.service.status(self.project,result['ticket'])
            if result['state']=='error':break
            time.sleep(.02)
        self.assertEqual(result['state'],'error');self.assertIn('Cannot read',result['error'])

    def test_completed_preview_cache_is_reused_after_server_restart(self):
        _,first=self.ready('remux.mkv');self.service.close();self.service=Playback()
        with patch.object(self.service,'_run',side_effect=AssertionError('cache was not reused')):
            _,second=self.ready('remux.mkv')
        self.assertEqual(first,second)

    def test_reopen_does_not_attach_to_a_cancelled_preparation(self):
        entered=threading.Event();original=self.service._run;calls=[]
        def first_cancel(job,*args):
            calls.append(job)
            if len(calls)==1:
                entered.set();job['stop'].wait(3);time.sleep(.1);raise InterruptedError()
            return original(job,*args)
        with patch.object(self.service,'_run',side_effect=first_cancel):
            photo=self.photo('remux.mkv');a=self.service.prepare(self.project,photo,self.media['remux.mkv']);self.assertTrue(entered.wait(3))
            self.service.cancel(self.project,a['ticket'])
            status,_=self.ready('remux.mkv')
            self.assertEqual(status['state'],'ready');self.assertEqual(len(calls),2)
