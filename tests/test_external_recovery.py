"""External deletion and explicit permanent recovery deletion use disposable data."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from photoreview import library,recovery_delete
from photoreview.operations import Operations,move,restore
from photoreview.project import Project,insert_photo,digest_file
from photoreview.scanner import Scanner


class ExternalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root=Path(self.temp.name);self.source=self.root/'source';self.source.mkdir()
        self.project=Project.create(self.source,self.root/'project','Recovery lifecycle')
        with self.project.connect() as db:
            for ident in ('one','two'):
                path=self.source/(ident+'.jpg');Image.new('RGB',(32,24),'red').save(path);stat=path.stat()
                insert_photo(db,ident,dict(rel=path.name,sha256=digest_file(path),size=stat.st_size,mtime_ns=stat.st_mtime_ns,format='JPEG',width=32,height=24,frames=1,metadata={},error=''),'fixture')

    def tearDown(self):self.project.close();self.temp.cleanup()
    def item(self,ident='one'):return library.records(self.project,[ident])[0]
    def mark(self,ident='one'):
        p=self.item(ident);library.stage_removal(self.project,dict(updates=[dict(id=ident,version=p['version'])],marked=True))
    def record(self,ident='one'):
        with self.project.connect() as db:return json.loads(db.execute('SELECT data FROM removed WHERE photo_id=?',(ident,)).fetchone()[0])
    def removed(self,ident='one'):
        p=self.item(ident);return move(self.project,p,'fixture')
    def purge(self,ident='one'):
        preview=recovery_delete.preview(self.project,dict(ids=[ident]));return recovery_delete.delete(self.project,dict(preview=preview['id'],confirm=True))

    def test_external_removal_clears_queue_without_discarding_notes(self):
        library.save(self.project,[dict(id='one',version=0,changes={'city':'Vienna','note':'Keep note'})]);self.mark()
        (self.source/'one.jpg').unlink()
        self.assertEqual(library.reconcile_external(self.project),['one'])
        self.assertTrue(self.item()['removed']);self.assertFalse(self.item()['marked']);self.assertEqual(self.item()['values']['note'],'Keep note')
        self.assertEqual(Operations(self.project).preview()['plans'],[])
        self.assertEqual(library.query(self.project,dict(filters={'queue':'all'}))['total'],1)

    def test_stuck_restore_with_both_copies_missing_is_settled(self):
        self.mark();record=self.removed();(self.project.folder/record['files'][0]['target']).unlink()
        record['state']='restoring'
        with self.project.connect() as db:db.execute('UPDATE removed SET data=? WHERE photo_id=?',(json.dumps(record),'one'))
        ops=Operations(self.project);self.assertEqual(ops.preview()['plans'],[])
        self.assertFalse(ops.status()['interrupted']);self.assertEqual(self.record()['state'],'external')

    def test_unavailable_source_is_not_mistaken_for_external_deletion(self):
        self.mark();shutil.move(self.source,self.root/'disconnected')
        self.assertEqual(library.reconcile_external(self.project),[]);self.assertTrue(self.item()['marked'])

    def test_sidecar_is_not_abandoned_when_media_file_is_missing(self):
        self.mark();(self.source/'one.jpg').unlink();(self.source/'one.jpg.xmp').write_text('metadata')
        self.assertEqual(library.reconcile_external(self.project),[]);self.assertTrue(self.item()['marked'])

    def test_restore_preflight_missing_copy_does_not_leave_restoring(self):
        record=self.removed();(self.project.folder/record['files'][0]['target']).unlink()
        with self.assertRaisesRegex(ValueError,'unavailable'):restore(self.project,'one')
        self.assertEqual(self.record()['state'],'external');self.assertFalse(Operations(self.project).status()['interrupted'])

    def test_deletion_after_confirmation_does_not_block_other_writes(self):
        self.mark();ops=Operations(self.project);preview=ops.preview();(self.source/'one.jpg').unlink()
        ops.start(preview['id']);ops.thread.join(10)
        self.assertFalse(ops.active);self.assertFalse(ops.job['failed']);self.assertEqual(ops.job['results'][0]['status'],'already_removed')

    def test_returned_file_becomes_visible_after_scan(self):
        path=self.source/'one.jpg';original=path.read_bytes();self.mark();path.unlink();library.reconcile_external(self.project);path.write_bytes(original)
        scanner=Scanner(self.project);scanner.start();scanner.thread.join(30)
        self.assertEqual(scanner.status()['state'],'completed');self.assertFalse(self.item()['removed']);self.assertFalse(self.item()['marked'])

    def test_purge_requires_confirmation_and_only_deletes_recovery_copy(self):
        record=self.removed();path=self.project.folder/record['files'][0]['target'];kept=(self.source/'two.jpg').read_bytes()
        preview=recovery_delete.preview(self.project,dict(ids=['one']))
        with self.assertRaises(ValueError):recovery_delete.delete(self.project,dict(preview=preview['id']))
        self.assertTrue(path.exists());self.assertEqual(recovery_delete.delete(self.project,dict(preview=preview['id'],confirm=True))['deleted'],1)
        self.assertFalse(path.exists());self.assertEqual((self.source/'two.jpg').read_bytes(),kept);self.assertTrue(self.item()['removed'])
        with self.assertRaises(ValueError):restore(self.project,'one')
        with self.assertRaises(ValueError):recovery_delete.delete(self.project,dict(preview=preview['id'],confirm=True))

    def test_purging_restored_copy_keeps_original_visible(self):
        self.removed();restore(self.project,'one');before=(self.source/'one.jpg').read_bytes();self.purge()
        self.assertEqual((self.source/'one.jpg').read_bytes(),before);self.assertFalse(self.item()['removed'])

    def test_changed_recovery_copy_and_unsafe_target_are_not_deleted(self):
        record=self.removed();path=self.project.folder/record['files'][0]['target'];preview=recovery_delete.preview(self.project,dict(ids=['one']))
        path.write_bytes(b'changed recovery')
        with self.assertRaisesRegex(ValueError,'changed'):recovery_delete.delete(self.project,dict(preview=preview['id'],confirm=True))
        self.assertTrue(path.exists())
        record['files'][0]['target']='photos.sqlite3'
        with self.project.connect() as db:db.execute('UPDATE removed SET data=? WHERE photo_id=?',(json.dumps(record),'one'))
        with self.assertRaises(ValueError):recovery_delete.preview(self.project,dict(ids=['one']))
        self.assertTrue((self.project.folder/'photos.sqlite3').exists())

    def test_external_removal_can_follow_restoration_and_purge(self):
        self.removed();restore(self.project,'one');self.purge();self.mark();(self.source/'one.jpg').unlink()
        self.assertEqual(library.reconcile_external(self.project),['one']);self.assertEqual(self.record()['state'],'external')

    def test_partial_permanent_deletion_can_be_retried(self):
        record=self.removed();first=self.project.folder/record['files'][0]['target'];second=Path(str(first)+'.xmp');second.write_bytes(b'companion')
        record['files'].append(dict(target=str(second.relative_to(self.project.folder)),sha256=digest_file(second)))
        with self.project.connect() as db:db.execute('UPDATE removed SET data=? WHERE photo_id=?',(json.dumps(record),'one'))
        preview=recovery_delete.preview(self.project,dict(ids=['one']));original_unlink=Path.unlink
        def fail_second(path,*args,**kwargs):
            if path==second:raise PermissionError('locked recovery copy')
            return original_unlink(path,*args,**kwargs)
        with patch.object(Path,'unlink',fail_second):
            with self.assertRaisesRegex(ValueError,'1 recovery files deleted'):recovery_delete.delete(self.project,dict(preview=preview['id'],confirm=True))
        self.assertFalse(first.exists());self.assertTrue(second.exists());self.assertEqual(self.record()['state'],'delete_failed')
        self.assertEqual(self.purge()['deleted'],1);self.assertFalse(second.exists());self.assertTrue(self.item()['removed'])
