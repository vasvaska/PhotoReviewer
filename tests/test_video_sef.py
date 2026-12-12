"""Samsung index footers stay byte-identical across verified video GPS edits."""
import json
from pathlib import Path
import shutil
import stat
import struct
import tempfile
import types
import unittest
from unittest.mock import patch

from photoreview import library,runtime
from photoreview.operations import Operations
from photoreview.preservation import image_writer,video_metadata
from photoreview.project import Project,digest_file,insert_photo
from photoreview.scanner import media_details


class SamsungVideoTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root=Path(self.temp.name);self.source=self.root/'media';self.source.mkdir()
        self.path=self.source/'camera.mp4'
        result=runtime.run([runtime.executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=176x144:rate=12','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','1','-c:v','mpeg4','-c:a','aac',str(self.path)],capture_output=True,timeout=30)
        self.assertEqual(result.returncode,0)
        result=runtime.run_exif(['-overwrite_original','-UserData:GPSCoordinates=0 0','-Keys:GPSCoordinates=0 0','-XMP-exif:GPSLatitude#=0','-XMP-exif:GPSLongitude#=0','-XMP-dc:Description=Keep this caption','-Keys:Model=SM-G990B2',str(self.path)])
        self.assertEqual(result.returncode,0)
        # A complete directory with stale offsets, as retained in exported videos.
        body=b'SEFH'+struct.pack('<II',107,1)+struct.pack('<HHII',0,0x0a01,self.path.stat().st_size+179,35)
        self.footer=body+struct.pack('<I',len(body))+b'SEFT'
        self.project=None

    def tearDown(self):
        if self.project:self.project.close()
        self.temp.cleanup()

    def prepare(self,footer=None):
        with self.path.open('ab') as stream:stream.write(self.footer if footer is None else footer)
        self.project=Project.create(self.source,self.root/'project','Samsung video')
        details=media_details(self.path);st=self.path.stat()
        with self.project.connect() as db:
            insert_photo(db,'video',dict(rel=self.path.name,sha256=digest_file(self.path),size=st.st_size,mtime_ns=st.st_mtime_ns,**details),'fixture')

    def write(self,changes=None):
        library.save(self.project,[dict(id='video',version=0,changes=changes or {'latitude':'','longitude':''})])
        ops=Operations(self.project);ops.start(ops.preview()['id']);ops.thread.join(30)
        self.assertFalse(ops.active)
        return ops

    def test_clear_zero_gps_preserves_footer_streams_caption_and_readonly_mode(self):
        self.prepare();before=runtime.exif_read(self.path);payload=video_metadata.mdat_snapshot(self.path);packets=video_metadata.packet_snapshot(self.path)
        self.path.chmod(stat.S_IREAD)
        ops=self.write();self.assertEqual(ops.job['failed'],[]);self.assertEqual(ops.job['written'],1)
        after=runtime.exif_read(self.path);self.assertFalse(any('GPS' in key for key in after))
        self.assertEqual(video_metadata.mdat_snapshot(self.path),payload);self.assertEqual(video_metadata.packet_snapshot(self.path),packets)
        self.assertEqual(self.path.read_bytes()[-len(self.footer):],self.footer)
        self.assertEqual(after['XMP-dc:Description'],before['XMP-dc:Description']);self.assertEqual(after['Keys:Model'],before['Keys:Model'])
        self.assertFalse(self.path.stat().st_mode&stat.S_IWRITE)
        photo=library.records(self.project,['video'])[0];self.assertEqual(photo['baseline']['latitude'],'');self.assertEqual(photo['baseline']['longitude'],'');self.assertFalse(photo['changes'])

    def test_nonzero_location_and_date_can_be_written_with_footer(self):
        self.prepare();packets=video_metadata.packet_snapshot(self.path)
        ops=self.write({'latitude':'48.2','longitude':'16.3','date':'2024-01-02','time':'12:34:56','city':'Vienna'})
        self.assertEqual(ops.job['failed'],[])
        photo=library.records(self.project,['video'])[0];self.assertEqual(photo['baseline']['latitude'],'48.2');self.assertEqual(photo['baseline']['date'],'2024-01-02')
        self.assertEqual(video_metadata.packet_snapshot(self.path),packets);self.assertEqual(self.path.read_bytes()[-len(self.footer):],self.footer)

    def test_unrecognized_trailing_data_is_still_rejected(self):
        self.prepare(b'not-a-QuickTime-atom');original=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'QuickTime atom'):video_metadata.mdat_snapshot(self.path)
        ops=self.write();self.assertEqual(ops.job['written'],0);self.assertTrue(ops.job['failed']);self.assertEqual(self.path.read_bytes(),original)

    def test_malformed_sef_directory_is_still_rejected(self):
        malformed=bytearray(self.footer);struct.pack_into('<I',malformed,8,2)
        self.prepare(malformed);original=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,'QuickTime atom'):video_metadata.mdat_snapshot(self.path)
        self.assertEqual(self.path.read_bytes(),original)

    def test_partial_sef_data_and_stale_directory_are_preserved(self):
        name=b'MotionPhoto_Version';block=struct.pack('<HHI',0,0x0a31,len(name))+name+b'mpv3'
        stale=self.footer[12:24]
        directory=b'SEFH'+struct.pack('<II',107,2)+stale+struct.pack('<HHII',0,0x0a31,len(block),len(block))
        footer=block+directory+struct.pack('<I',len(directory))+b'SEFT'
        self.prepare(footer);snapshot=video_metadata.mdat_snapshot(self.path)
        ops=self.write();self.assertEqual(ops.job['failed'],[])
        self.assertEqual(self.path.read_bytes()[-len(footer):],footer)
        self.assertEqual(video_metadata.mdat_snapshot(self.path),snapshot)

    def test_sef_signature_does_not_allow_unreferenced_junk(self):
        self.prepare(b'unrelated trailing bytes'+self.footer)
        with self.assertRaisesRegex(ValueError,'QuickTime atom'):video_metadata.mdat_snapshot(self.path)

    def test_exiftool_failure_retains_complete_original_and_pending_clear(self):
        self.prepare();original=self.path.read_bytes();original_mtime=self.path.stat().st_mtime_ns;real=image_writer.run_exif;calls=[]
        def fail_write(args):
            if '-overwrite_original_in_place' in args:
                calls.append((list(args),self.path.read_bytes().endswith(b'SEFT')))
                return types.SimpleNamespace(returncode=1,stderr=b'Injected write failure',stdout=b'')
            return real(args)
        with patch.object(image_writer,'run_exif',side_effect=fail_write):ops=self.write()
        self.assertEqual(len(calls),1);self.assertNotIn('-m',calls[0][0]);self.assertFalse(calls[0][1]);self.assertIn('Injected write failure',ops.job['failed'][0]['error'])
        self.assertEqual(ops.job['written'],0);self.assertTrue(ops.job['failed']);self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(self.path.stat().st_mtime_ns,original_mtime)
        self.assertEqual(library.records(self.project,['video'])[0]['changes'],{'latitude':'','longitude':''})
        self.assertEqual(len(Operations(self.project).preview()['plans']),1)

    def test_postwrite_preservation_failure_rolls_back_original_and_footer(self):
        self.prepare();original=self.path.read_bytes();snapshot=video_metadata.mdat_snapshot(self.path)
        with patch.object(video_metadata,'mdat_snapshot',side_effect=[snapshot,[dict(bytes=1,sha256='changed')]]):ops=self.write()
        self.assertEqual(ops.job['written'],0);self.assertTrue(ops.job['failed']);self.assertEqual(self.path.read_bytes(),original)
        journal=[json.loads(line) for line in (self.project.folder/'backups/apply_journal.jsonl').read_text(encoding='utf8').splitlines()]
        self.assertEqual(journal[-1]['status'],'rolled_back')
