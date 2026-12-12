"""Timeline, pagination, and range selection operate on the complete working scope."""
import json
from pathlib import Path
import tempfile
import unittest
import uuid

from photoreview import library
from photoreview.project import Project, insert_photo


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent/'test-work')
        self.root=Path(self.temp.name);self.source=self.root/'source';self.source.mkdir()
        self.project=Project.create(self.source,self.root/'project','Timeline')

    def tearDown(self):
        self.project.close();self.temp.cleanup()

    def record(self,name,stamp='',folder='Trip'):
        ident=uuid.uuid4().hex
        metadata={'ExifIFD:DateTimeOriginal':stamp} if stamp else {}
        with self.project.connect() as db:
            insert_photo(db,ident,dict(rel=folder+'/'+name,sha256=ident,size=123,mtime_ns=0,format='JPEG',width=100,height=80,frames=1,metadata=metadata,error=''),'fixture')
        return ident

    def test_unknown_year_and_counts_ignore_active_year_filter(self):
        self.record('a.jpg','2020:06:15 12:00:00');self.record('b.jpg','2021:06:15 12:00:00');unknown=self.record('c.jpg')
        self.record('outside.jpg','2019:01:01 00:00:00','Elsewhere')
        result=library.query(self.project,dict(scope={'folder':'Trip'},filters={'queue':'all','year':'unknown'}))
        self.assertEqual([p['id'] for p in result['items']],[unknown])
        self.assertEqual([(y['year'],y['total']) for y in result['timeline']],[('2020',1),('2021',1),('unknown',1)])
        # Context stays inside the selected year.
        context=library.query(self.project,dict(scope={'folder':'Trip'},filters={'queue':'all','year':'2020'},context=True))
        self.assertEqual((context['matching'],context['other'],context['total']),(1,0,1))
        everything=library.query(self.project,dict(scope={'folder':'Trip'},filters={'queue':'all'},context=True))
        self.assertEqual((everything['matching'],everything['other'],everything['total']),(3,0,3))

    def test_year_filter_narrows_matching_items_and_their_context(self):
        keep=self.record('vienna-a.jpg','2020:06:15 12:00:00');other_2020=self.record('graz.jpg','2020:07:01 12:00:00')
        self.record('vienna-b.jpg','2021:06:15 12:00:00');self.record('linz.jpg','2021:06:16 12:00:00');self.record('undated.jpg')
        request=dict(scope={'folder':'Trip'},filters={'queue':'all','search':'vienna','year':'2020'},context=True)
        result=library.query(self.project,request)
        self.assertEqual({p['id']:p['matching'] for p in result['items']},{keep:True,other_2020:False})
        self.assertEqual((result['matching'],result['other'],result['total']),(1,1,2))
        self.assertEqual(sum(m['count'] for m in result['markers']),0)
        unknown=library.query(self.project,{**request,'filters':{'queue':'all','search':'vienna','year':'unknown'}})
        self.assertEqual([p['name'] for p in unknown['items']],['undated.jpg'])
        self.assertEqual([y['year'] for y in result['timeline']],['2020','2021','unknown'],'Every year stays selectable with context on')
        no_year=library.query(self.project,{**request,'filters':{'queue':'all','search':'vienna'}})
        self.assertEqual((no_year['matching'],no_year['other'],no_year['total']),(2,3,5))

    def test_removal_queue_is_excluded_from_context_map_and_selection_until_undo(self):
        first=self.record('a.jpg','2020:06:15 12:00:00')
        removed=self.record('b.jpg','2020:06:15 12:00:00')
        last=self.record('c.jpg','2020:06:15 12:00:00')
        with self.project.connect() as db:
            db.execute('UPDATE photos SET metadata=?',(json.dumps({'ExifIFD:DateTimeOriginal':'2020:06:15 12:00:00','Composite:GPSLatitude':48.2,'Composite:GPSLongitude':16.3}),))
        library.save(self.project,[dict(id=removed,version=0,changes={'city':'Vienna','note':'Keep this note'})])
        library.stage_removal(self.project,dict(updates=[dict(id=removed,version=1)],marked=True))
        request=dict(filters={'queue':'all'},context=True,selected=[removed])
        normal=library.query(self.project,request)
        self.assertEqual({p['id'] for p in normal['items']},{first,last})
        self.assertEqual((normal['total'],normal['other'],normal['selected_hidden']),(2,0,1))
        self.assertEqual((normal['queues']['all'],normal['queues']['removals'],normal['queues']['ready']),(2,1,1))
        self.assertEqual(sum(p['count'] for p in normal['markers']),2)
        self.assertEqual(normal['day_counts']['2020-06-15']['total'],2)
        self.assertEqual(normal['timeline'][0]['total'],2)
        self.assertEqual({p['id'] for p in library.selection(self.project,request)},{first,last})
        self.assertEqual({p['id'] for p in library.range_selection(self.project,{**request,'anchor':first,'id':last})['items']},{first,last})
        self.assertEqual(len(library.cluster(self.project,{**request,'box':[-90,-180,90,180]})['items']),2)
        queued=library.query(self.project,dict(filters={'queue':'removals'},context=True))
        self.assertEqual([p['id'] for p in queued['items']],[removed])
        self.assertEqual(sum(p['count'] for p in queued['markers']),1)
        library.cancel_pending(self.project,dict(id=removed,version=queued['items'][0]['version'],kind='remove'))
        restored=library.query(self.project,request)
        self.assertEqual(restored['total'],3)
        returned=next(p for p in restored['items'] if p['id']==removed)
        self.assertEqual(returned['changes']['city'],'Vienna')
        self.assertEqual(returned['values']['note'],'Keep this note')
        self.assertEqual(restored['queues']['removals'],0)

    def test_period_and_day_selection_cross_page_boundaries(self):
        ids=[self.record(f'{i:03}.jpg','2020:06:15 12:00:00') for i in range(60)]
        self.record('later.jpg','2020:06:15 23:00:00');self.record('next.jpg','2020:06:17 12:00:00')
        first=library.query(self.project,dict(filters={'queue':'all'},limit=48,gap=6))
        second=library.query(self.project,dict(filters={'queue':'all'},limit=48,offset=48,gap=6))
        self.assertEqual(first['items'][0]['event_id'],second['items'][0]['event_id'])
        self.assertEqual(first['items'][0]['event_count'],60)
        self.assertEqual(first['day_counts']['2020-06-15']['matching'],61)
        period=first['periods'][first['items'][0]['event_id']]
        targets=library.selection(self.project,dict(filters={'queue':'all','period':[period['start'],period['end']]}))
        self.assertEqual({p['id'] for p in targets},set(ids))
        self.assertEqual(len(library.selection(self.project,dict(filters={'queue':'all','day':'2020-06-15'}))),61)

    def test_shift_range_respects_displayed_context_and_sort_across_pages(self):
        ids=[self.record(f'{i:03}.jpg','2020:06:15 12:00:00') for i in range(60)]
        result=library.range_selection(self.project,dict(filters={'queue':'all'},sort='filename',anchor=ids[2],id=ids[55]))
        self.assertEqual(len(result['items']),54)
        other=self.record('040-context.gif','2020:06:15 12:00:00')
        later=self.record('041-other-year.gif','2021:06:15 12:00:00')
        request=dict(filters={'queue':'all','year':'2020','media':'photo'},sort='filename',anchor=ids[0],id=ids[-1])
        self.assertNotIn(other,{p['id'] for p in library.range_selection(self.project,request)['items']})
        with_context=library.range_selection(self.project,{**request,'context':True})
        self.assertIn(other,{p['id'] for p in with_context['items']})
        self.assertFalse(next(p for p in with_context['items'] if p['id']==other)['matching'])
        self.assertNotIn(later,{p['id'] for p in with_context['items']},'Context outside the selected year is not in the range')

    def test_larger_pages_and_date_only_precision(self):
        for i in range(400):self.record(f'{i:03}.jpg','2020:06:15')
        result=library.query(self.project,dict(filters={'queue':'all'},limit=384))
        self.assertEqual(len(result['items']),384)
        self.assertTrue(all(p['values']['time']=='' for p in result['items']))
        self.assertEqual(len(library.query(self.project,dict(filters={'queue':'all'},limit=768))['items']),400)
