"""False duplicate matches remain excluded without losing annotations or safety."""
import json
from pathlib import Path
import tempfile
import unittest

from photoreview import library
from photoreview.analysis import Analyzer
from photoreview.project import Project, insert_photo


class DuplicateRejectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root=Path(self.temp.name);(self.root/'source').mkdir()
        self.project=Project.create(self.root/'source',self.root/'project','Duplicate decisions')
        with self.project.connect() as db:
            for ident in ('a','b','c'):
                insert_photo(db,ident,dict(rel=ident+'.jpg',sha256='same',size=100,mtime_ns=0,
                    format='JPEG',width=100,height=80,frames=1,metadata={},error=''),'fixture')
                candidate=dict(source='Duplicate',source_id='c',values={'date':'2020-06-15'},text='c.jpg')
                db.execute('INSERT INTO analysis VALUES (?,?,?)',(ident,'same',json.dumps({'candidates':[candidate]})))
        self.rebuild()

    def tearDown(self):
        self.project.close();self.temp.cleanup()

    def rebuild(self):
        photos=library.records(self.project)
        groups=Analyzer(self.project,None).group(photos,{p['id']:{} for p in photos},progress=False)
        with self.project.connect() as db:
            db.execute('DELETE FROM duplicate_groups')
            for group in groups:db.execute('INSERT INTO duplicate_groups VALUES (?,?)',(group['id'],json.dumps(group)))
        return groups

    def group(self):
        with self.project.connect() as db:return json.loads(db.execute('SELECT data FROM duplicate_groups LIMIT 1').fetchone()[0])

    def reject(self,photo=None):
        group=self.group()
        return library.reject_duplicates(self.project,dict(group=group['id'],signature=group['signature'],**({'photo_id':photo} if photo else {})))

    def test_single_false_match_preserves_real_copies_and_annotations(self):
        library.save(self.project,[dict(id='c',version=0,changes={'city':'Vienna','note':'Keep annotation'})])
        group=self.group()
        library.keep(self.project,dict(group=group['id'],signature=group['signature'],keeper='a',remove=['b','c']))
        library.stage_removal(self.project,dict(updates=[dict(id='b',version=1)],marked=True))
        decision=self.reject('c')
        self.assertEqual(set(self.group()['ids']),{'a','b'})
        photos={p['id']:p for p in library.records(self.project)}
        self.assertFalse(photos['c']['duplicate_groups']);self.assertFalse(photos['c']['marked'])
        self.assertTrue(photos['b']['marked'],'Independent manual removal stays queued')
        self.assertEqual(photos['c']['values']['city'],'Vienna');self.assertEqual(photos['c']['values']['note'],'Keep annotation')
        self.assertFalse(photos['a']['evidence'],'Rejected duplicate evidence must not keep suggesting another image’s date')
        with self.project.connect() as db:self.assertFalse(db.execute('SELECT * FROM duplicate_decisions').fetchall())
        library.undo_duplicate_rejection(self.project,decision)
        self.assertEqual(set(self.group()['ids']),{'a','b','c'})

    def test_whole_group_exclusion_survives_reopen_metadata_edits_and_reanalysis(self):
        decision=self.reject()
        self.assertEqual(library.query(self.project,dict(filters={'queue':'duplicates'}))['total'],0)
        library.save(self.project,[dict(id='a',version=0,changes={'note':'Continuing annotation'})])
        folder=self.project.folder;self.project.close();self.project=Project(folder)
        # Metadata writes change the file checksum but retain the photo identity.
        with self.project.connect() as db:db.execute("UPDATE photos SET sha256='updated-metadata' WHERE id='a'")
        photos=library.records(self.project)
        features={p['id']:{'feature':dict(pixel='same-pixels',dhash=0,aspect=1,frames=1,vector=[0]*192)} for p in photos}
        with self.project.connect() as db:
            for ident,data in features.items():db.execute('UPDATE analysis SET data=? WHERE photo_id=?',(json.dumps(data),ident))
        self.assertEqual(Analyzer(self.project,None).group(photos,features,progress=False),[])
        library.undo_duplicate_rejection(self.project,decision)
        self.assertEqual(set(self.group()['ids']),{'a','b','c'})
        self.assertEqual(library.records(self.project,['a'])[0]['values']['note'],'Continuing annotation')

    def test_rejected_pair_cannot_rejoin_through_a_third_similar_image(self):
        photos=library.records(self.project)
        for p in photos:p['sha256']=p['id']
        features={p['id']:{'feature':dict(pixel=p['id'],dhash=0,aspect=1,frames=1,vector=[0]*192)} for p in photos}
        rules=[dict(id='separation',groups=[['a'],['c']])]
        groups=Analyzer(self.project,None).group(photos,features,progress=False,exclusions=rules)
        self.assertTrue(groups)
        self.assertFalse(any({'a','c'}<=set(group['ids']) for group in groups))

    def test_stale_or_outside_targets_do_not_create_decisions(self):
        group=self.group()
        for payload in [dict(group=group['id'],signature='stale'),dict(group=group['id'],signature=group['signature'],photo_id='outside')]:
            with self.assertRaises(ValueError):library.reject_duplicates(self.project,payload)
        with self.project.connect() as db:self.assertEqual(library.read_rules(db),[])
