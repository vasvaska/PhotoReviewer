"""Completion is explicit, preserves media, and reports actual archive locations."""
import csv
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from photoreview import completion,library,recovery_delete
from photoreview.operations import Operations,move,restore
from photoreview.project import Project,insert_photo,digest_file


class CompletionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root=Path(self.temp.name);self.source=self.root/'media';self.source.mkdir()
        self.project=Project.create(self.source,self.root/'project','Archive test')
        with self.project.connect() as db:
            for ident in ('one','two'):
                path=self.source/(ident+'.jpg');path.write_bytes(b'fixture image '+ident.encode());stat=path.stat()
                insert_photo(db,ident,dict(rel=path.name,sha256=digest_file(path),size=stat.st_size,mtime_ns=stat.st_mtime_ns,format='JPEG',width=100,height=80,frames=1,metadata={},error=''),'fixture')

    def tearDown(self):
        self.project.close();self.temp.cleanup()

    def test_inventory_separates_library_backups_and_removed_duplicates(self):
        photo=library.records(self.project,['two'])[0]
        move(self.project,photo,'fixture',dict(reason='duplicate',keeper='one'))
        backup=self.project.folder/'backups/originals/day/one.jpg';backup.parent.mkdir(parents=True);backup.write_bytes(b'old original')
        summary=completion.summary(self.project)
        self.assertEqual(summary['counts']['kept'],1)
        recovery=next(f for f in summary['folders'] if f['key']=='recovery')
        self.assertEqual(recovery['files'],1);self.assertEqual(recovery['bytes'],photo['size'])
        listing=completion.files(self.project,'recovery');self.assertEqual(listing['items'][0]['status'],'Removed duplicate')
        self.assertTrue((self.source/'one.jpg').exists());self.assertFalse((self.source/'two.jpg').exists())
        completion.complete(self.project,dict(revision=summary['revision']))
        self.assertEqual(completion.files(self.project,'recovery')['total'],1)
        self.assertTrue(backup.exists(),'Completion must not move/delete backup data')
        self.assertTrue(self.project.info()['completed'])

    def test_pending_writes_and_removals_block_completion_without_changing_them(self):
        library.save(self.project,[dict(id='one',version=0,changes={'city':'Vienna'})])
        library.stage_removal(self.project,dict(updates=[dict(id='two',version=0)],marked=True))
        summary=completion.summary(self.project)
        self.assertEqual({b['kind'] for b in summary['blockers']},{'writes','removals'})
        with self.assertRaises(ValueError):completion.complete(self.project,dict(revision=summary['revision']))
        self.assertFalse(self.project.info()['completed']);self.assertEqual(len(Operations(self.project).preview()['plans']),2)

    def test_candidates_are_not_extras_and_require_explicit_keep(self):
        with self.project.connect() as db:db.execute('INSERT INTO duplicate_groups VALUES (?,?)',('similar',json.dumps(dict(id='similar',ids=['one','two']))))
        summary=completion.summary(self.project);self.assertEqual(summary['counts']['duplicates'],2)
        self.assertEqual(next(f for f in summary['folders'] if f['key']=='recovery')['files'],0)
        with self.assertRaises(ValueError):completion.complete(self.project,dict(revision=summary['revision']))
        completion.complete(self.project,dict(revision=summary['revision'],keep_duplicates=True))
        self.assertTrue((self.source/'one.jpg').exists() and (self.source/'two.jpg').exists())

    def test_completion_persists_and_new_annotation_reopens(self):
        summary=completion.summary(self.project);completion.complete(self.project,dict(revision=summary['revision']))
        folder=self.project.folder;self.project.close();self.project=Project(folder)
        self.assertTrue(self.project.info()['completed'])
        library.save(self.project,[dict(id='one',version=0,changes={'note':'A later annotation'})])
        self.assertIsNone(self.project.info()['completed'])
        self.assertEqual(library.records(self.project,['one'])[0]['values']['note'],'A later annotation')

    def test_reports_include_companions_and_full_paths_and_allow_reopen(self):
        (self.source/'one.jpg.xmp').write_text('<xmp/>')
        summary=completion.summary(self.project);result=completion.complete(self.project,dict(revision=summary['revision']))
        rows=list(csv.DictReader(io.StringIO((Path(result['report']['folder'])/'files.csv').read_text(encoding='utf-8-sig'))))
        self.assertEqual(len(rows),3);self.assertTrue(any(r['path'].endswith('.xmp') and r['status']=='Keep with media' for r in rows))
        self.assertTrue(all(Path(r['path']).is_absolute() for r in rows))
        self.assertIn('whole project',(Path(result['report']['folder'])/'READ-ME.txt').read_text())
        completion.reopen(self.project);self.assertIsNone(self.project.info()['completed'])

    def test_stale_review_or_changed_file_blocks_completion(self):
        summary=completion.summary(self.project)
        self.project.save_note('one','New note',0)
        with self.assertRaisesRegex(ValueError,'changed'):completion.complete(self.project,dict(revision=summary['revision']))
        (self.source/'one.jpg').write_bytes(b'changed source')
        self.assertTrue(completion.summary(self.project)['blockers'])

    def test_export_failure_does_not_mark_complete_and_unknown_folder_is_rejected(self):
        summary=completion.summary(self.project)
        with patch.object(completion,'_export',side_effect=PermissionError('read-only')):
            with self.assertRaises(PermissionError):completion.complete(self.project,dict(revision=summary['revision']))
        self.assertIsNone(self.project.info()['completed'])
        with self.assertRaises(ValueError):completion.open_folder(self.project,'../outside')

    def test_closed_project_can_move_whole_and_restore_recovery(self):
        move(self.project,library.records(self.project,['two'])[0],'fixture')
        summary=completion.summary(self.project);completion.complete(self.project,dict(revision=summary['revision']))
        folder=self.project.folder;self.project.close();destination=self.root/'archive'/'project';destination.parent.mkdir()
        shutil.move(folder,destination);self.project=Project(destination)
        self.assertTrue(self.project.info()['completed'])
        restore(self.project,'two');self.assertTrue((self.source/'two.jpg').exists())
        self.assertIsNone(self.project.info()['completed'])

    def test_close_releases_project_for_archiving_and_keeps_recent_status(self):
        from photoreview.application import Application
        folder=self.project.folder;self.project.close()
        app=Application(self.root/'state',self.root/'app');app.open(folder)
        try:
            summary=completion.summary(app.project);completion.complete(app.project,dict(revision=summary['revision']))
            app.deactivate();self.assertIsNone(app.project);self.assertTrue(app.recent()[0]['completed'])
            self.project=Project(folder)
        finally:app.close()

    def test_successful_writes_prompt_manual_backup_cleanup_without_deletion(self):
        backup=self.project.folder/'backups/originals/stamp/one.jpg';backup.parent.mkdir(parents=True);backup.write_bytes(b'original')
        with self.project.connect() as db:db.execute('INSERT INTO operations VALUES (?,?)',('written',json.dumps(dict(state='completed',results=[dict(id='one',kind='write',status='verified')]))))
        summary=completion.summary(self.project);self.assertTrue(summary['backup_cleanup']['eligible'])
        completion.complete(self.project,dict(revision=summary['revision']))
        self.assertTrue(backup.exists(),'App must leave deletion to the user')
        self.assertEqual(Path(summary['backup_cleanup']['path']),self.project.folder/'backups/originals')
        backup.unlink()  # Simulate the user deleting a generated backup manually.
        self.assertEqual(completion.summary(self.project)['backup_cleanup']['files'],0)
        self.assertTrue((self.source/'one.jpg').exists())

    def test_unverified_latest_write_never_claims_backups_ready_to_delete(self):
        backup=self.project.folder/'backups/originals/stamp/one.jpg';backup.parent.mkdir(parents=True);backup.write_bytes(b'original')
        with self.project.connect() as db:
            for ident,status in [('older','verified'),('latest','failed')]:db.execute('INSERT INTO operations VALUES (?,?)',(ident,json.dumps(dict(state='completed',results=[dict(id='one',kind='write',status=status)]))))
        summary=completion.summary(self.project)
        self.assertFalse(summary['backup_cleanup']['eligible']);self.assertEqual(summary['backup_cleanup']['unverified_files'],1)
        self.assertTrue(backup.exists())

    def test_older_verified_writes_use_journal_when_operation_has_no_results(self):
        backup=self.project.folder/'backups/originals/stamp/one.jpg';backup.parent.mkdir(parents=True);backup.write_bytes(b'original')
        journal=self.project.folder/'backups/apply_journal.jsonl'
        journal.write_text(json.dumps(dict(id='one',status='applied',verifiedPixelIdentical=True))+'\n',encoding='utf8')
        self.assertTrue(completion.summary(self.project)['backup_cleanup']['eligible'])
        # A later operation failure must not be hidden by older journal success.
        with self.project.connect() as db:db.execute('INSERT INTO operations VALUES (?,?)',('failed',json.dumps(dict(state='completed',results=[dict(id='one',kind='write',status='failed')]))))
        self.assertFalse(completion.summary(self.project)['backup_cleanup']['eligible'])

    def finish(self):
        summary=completion.summary(self.project)
        completion.complete(self.project,dict(revision=summary['revision'],keep_duplicates=True))
        return completion.summary(self.project)

    def test_drive_cleanup_requires_completion_and_current_review(self):
        record=move(self.project,library.records(self.project,['two'])[0],'fixture')
        with self.assertRaisesRegex(ValueError,'Complete the project'):
            completion.preview_recovery_cleanup(self.project,dict(revision=completion.summary(self.project)['revision']))
        summary=self.finish()
        with self.assertRaisesRegex(ValueError,'changed'):
            completion.preview_recovery_cleanup(self.project,dict(revision=summary['revision']-1))
        preview=completion.preview_recovery_cleanup(self.project,dict(revision=summary['revision']))
        completion.reopen(self.project)
        with self.assertRaisesRegex(ValueError,'changed'):
            completion.remove_recovery_copies(self.project,dict(preview=preview['id'],confirm=True))
        self.assertTrue((self.project.folder/record['files'][0]['target']).exists())

    def test_drive_cleanup_deletes_recorded_copies_and_preserves_completed_library(self):
        first=move(self.project,library.records(self.project,['one'])[0],'fixture');restore(self.project,'one')
        library.stage_removal(self.project,dict(updates=[dict(id='two',version=0)],marked=True))
        second=move(self.project,library.records(self.project,['two'])[0],'fixture')
        companion=self.source/'one.jpg.xmp';companion.write_bytes(b'current metadata')
        backup=self.project.folder/'backups/originals/day/one.jpg';backup.parent.mkdir(parents=True);backup.write_bytes(b'original backup')
        untracked=self.project.folder/'recovery/unknown.jpg';untracked.write_bytes(b'untracked recovery')
        kept=(self.source/'one.jpg').read_bytes();summary=self.finish();completed=self.project.info()['completed']
        self.assertEqual(summary['recovery_cleanup']['files'],2)
        preview=completion.preview_recovery_cleanup(self.project,dict(revision=summary['revision']))
        copies=[self.project.folder/r['files'][0]['target'] for r in (first,second)]
        with self.assertRaisesRegex(ValueError,'Confirm'):
            completion.remove_recovery_copies(self.project,dict(preview=preview['id']))
        self.assertTrue(all(p.exists() for p in copies),'Review/cancel cannot delete files')
        result=completion.remove_recovery_copies(self.project,dict(preview=preview['id'],confirm=True))
        self.assertEqual(result['deleted'],2);self.assertFalse(any(p.exists() for p in copies))
        self.assertEqual((self.source/'one.jpg').read_bytes(),kept);self.assertEqual(companion.read_bytes(),b'current metadata')
        self.assertEqual(backup.read_bytes(),b'original backup');self.assertEqual(untracked.read_bytes(),b'untracked recovery')
        self.assertEqual(self.project.info()['completed'],completed)
        self.assertEqual(library.query(self.project,dict(filters={'queue':'all'}))['total'],1)
        after=completion.summary(self.project);self.assertEqual(after['recovery_cleanup']['files'],0)
        saved=json.loads((self.project.folder/'completion/summary.json').read_text(encoding='utf8'))
        self.assertEqual(saved['recovery_cleanup']['files'],0);self.assertTrue(saved['completed'])
        self.assertEqual(next(f for f in saved['folders'] if f['key']=='recovery')['files'],1)

    def test_drive_cleanup_changed_copy_keeps_all_files(self):
        records=[move(self.project,library.records(self.project,[ident])[0],'fixture') for ident in ('one','two')]
        summary=self.finish();preview=completion.preview_recovery_cleanup(self.project,dict(revision=summary['revision']))
        paths=[self.project.folder/r['files'][0]['target'] for r in records];paths[1].write_bytes(b'changed recovery')
        with self.assertRaisesRegex(ValueError,'changed'):
            completion.remove_recovery_copies(self.project,dict(preview=preview['id'],confirm=True))
        self.assertTrue(all(p.exists() for p in paths));self.assertTrue(self.project.info()['completed'])

    def test_drive_cleanup_failure_can_retry_without_reopening_project(self):
        records=[move(self.project,library.records(self.project,[ident])[0],'fixture') for ident in ('one','two')]
        summary=self.finish();preview=completion.preview_recovery_cleanup(self.project,dict(revision=summary['revision']))
        paths=[self.project.folder/r['files'][0]['target'] for r in records];original_unlink=Path.unlink
        def fail_second(path,*args,**kwargs):
            if path==paths[1]:raise PermissionError('file in use')
            return original_unlink(path,*args,**kwargs)
        with patch.object(Path,'unlink',fail_second):
            with self.assertRaisesRegex(ValueError,'1 recovery files deleted'):
                completion.remove_recovery_copies(self.project,dict(preview=preview['id'],confirm=True))
        self.assertFalse(paths[0].exists());self.assertTrue(paths[1].exists());self.assertTrue(self.project.info()['completed'])
        summary=completion.summary(self.project);self.assertFalse(summary['blockers'])
        retry=completion.preview_recovery_cleanup(self.project,dict(revision=summary['revision']))
        self.assertEqual(retry['files'],1)
        self.assertEqual(completion.remove_recovery_copies(self.project,dict(preview=retry['id'],confirm=True))['deleted'],1)
        self.assertTrue(self.project.info()['completed']);self.assertFalse(any(p.exists() for p in paths))

    def test_drive_cleanup_rejects_a_per_item_recovery_token(self):
        record=move(self.project,library.records(self.project,['two'])[0],'fixture');self.finish()
        preview=recovery_delete.preview(self.project,dict(ids=['two']))
        with self.assertRaisesRegex(ValueError,'completed project recovery'):
            completion.remove_recovery_copies(self.project,dict(preview=preview['id'],confirm=True))
        self.assertTrue((self.project.folder/record['files'][0]['target']).exists())
