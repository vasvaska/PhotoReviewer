"""Only diagnosed MakerNotes offsets are corrected; private data remains checked."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from photoreview import library,runtime
from photoreview.operations import Operations
from photoreview.preservation import maker_notes
from photoreview.project import Project,insert_photo
from photoreview.scanner import media_details


class MakerNotesTests(unittest.TestCase):
    def test_unrelated_warnings_never_enable_offset_correction(self):
        with patch.object(maker_notes,'read',side_effect=AssertionError('unexpected repair')):
            self.assertIsNone(maker_notes.prepare(Path('irrelevant.jpg'),{'ExifTool:Warning':'[minor] Another camera warning'}))
            self.assertIsNone(maker_notes.prepare(Path('irrelevant.jpg'),{}))

    def test_diagnosed_base_uses_explicit_offset_and_private_binary_snapshot(self):
        with tempfile.NamedTemporaryFile(dir=Path(__file__).resolve().parent.parent/'test-work') as handle:
            handle.write(b'0'*5000);handle.flush();path=Path(handle.name)
            with patch.object(maker_notes,'read',side_effect=[{'Sony:FocusMode':2},{'Sony:PrivateData':'base64:YWJj','Sony:Unknown':42}]) as reader:
                repair=maker_notes.prepare(path,{'ExifTool:Warning':'[minor] Possibly incorrect maker notes offsets (fix by 4186?)'})
            self.assertEqual(repair['offset'],4186);self.assertEqual(repair['flag'],'-F4186')
            self.assertEqual(reader.call_args_list[1].args[1],['-F4186'])
            self.assertTrue(reader.call_args_list[1].kwargs['maker_only']);self.assertEqual(repair['snapshot']['tags'],2)
            with patch.object(maker_notes,'read',return_value={'Sony:PrivateData':'base64:ZGVm','Sony:Unknown':42}):
                with self.assertRaisesRegex(ValueError,'MakerNotes verification'):maker_notes.verify(path,repair)

    def test_empty_camera_snapshot_is_rejected(self):
        with patch.object(maker_notes,'read',return_value={}):
            with self.assertRaises(ValueError):maker_notes.snapshot(Path('ignored.jpg'))

    def test_failed_camera_verification_restores_original_bytes(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work') as tmp:
            root=Path(tmp);source=root/'media';source.mkdir();path=source/'photo.jpg';Image.new('RGB',(32,24),'green').save(path)
            original=path.read_bytes();project=Project.create(source,root/'project','Rollback test')
            try:
                details=media_details(path);stat=path.stat()
                with project.connect() as db:insert_photo(db,'photo',dict(rel=path.name,sha256=hashlib.sha256(original).hexdigest(),size=stat.st_size,mtime_ns=stat.st_mtime_ns,**details),'fixture')
                library.save(project,[dict(id='photo',version=0,changes={'city':'Vienna'})])
                repair=dict(offset=4186,flag='-F4186',metadata=runtime.exif_read(path),snapshot={})
                with patch.object(maker_notes,'prepare',return_value=repair),patch.object(maker_notes,'verify',side_effect=ValueError('Camera MakerNotes verification failed')):
                    worker=Operations(project);worker.start(worker.preview()['id']);worker.thread.join(20)
                self.assertFalse(worker.active);self.assertEqual(worker.job['written'],0);self.assertEqual(len(worker.job['failed']),1)
                self.assertEqual(path.read_bytes(),original)
                self.assertEqual(library.records(project,['photo'])[0]['changes'],{'city':'Vienna'})
            finally:project.close()
