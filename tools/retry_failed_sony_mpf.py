"""Retry only the three previously confirmed Sony GPS edits, with strict guards."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
import uuid
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from photoreview import runtime
from photoreview.preservation import image_writer, gps_metadata


def snapshot(path):
    metadata=runtime.exif_read(path)
    return dict(pixels=image_writer.image_content_snapshot(path),encoded=image_writer.jpeg_preservation_hash(path),
                thumbnail=image_writer.thumbnail_hash(path,metadata),date=metadata.get('ExifIFD:DateTimeOriginal'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--executable',type=Path,required=True)
    parser.add_argument('--apply',action='store_true',help='Apply the already-confirmed GPS edits after all guards pass.')
    args=parser.parse_args()
    fixture=Path((ROOT/'demo/qa/sony-mpf-fixture.txt').read_text().strip())
    cases=json.loads((fixture/'manifest.json').read_text(encoding='utf8'))
    assert len(cases)==3 and len({p['id'] for p in cases})==3
    folder=Path(json.loads((ROOT/'dist/PhotoReview/user-data/recent.json').read_text(encoding='utf8'))[0]['folder'])
    db=sqlite3.connect((folder/'photos.sqlite3').as_uri()+'?mode=ro',uri=True)
    try:
        jobs=[json.loads(r[0]) for r in db.execute('SELECT data FROM operations ORDER BY rowid DESC LIMIT 20')]
        assert any(j['state']=='completed' and j['total']==3 and {p.get('id') for p in j.get('failed',[])}=={c['id'] for c in cases} for j in jobs),'No matching prior confirmation'
        for case in cases:
            assert set(case['changes'])=={'latitude','longitude'},'Only the approved GPS fields may change'
            stored=db.execute('SELECT changes,version FROM edits WHERE photo_id=?',(case['id'],)).fetchone()
            assert stored and stored[1]==case['version'] and json.loads(stored[0])==case['changes'],'Review changed since diagnosis'
            assert hashlib.sha256(Path(case['original']).read_bytes()).hexdigest()==case['baseline_sha'],'Source changed since diagnosis'
    finally:db.close()
    before={case['id']:snapshot(Path(case['original'])) for case in cases}
    work=ROOT/'test-work'/('sony-retry-'+uuid.uuid4().hex[:8]);work.mkdir()
    executable=args.executable.resolve()
    environment={k:v for k,v in os.environ.items() if not k.upper().startswith(('PYTHON','TESSDATA','PHOTO_REVIEW'))}
    environment['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
    process=subprocess.Popen([str(executable),'--no-browser','--state-dir',str(work/'state')],cwd=executable.parent,
        env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    api=None;base=None
    try:
        line=process.stdout.readline();match=re.search(r'http://127\.0\.0\.1:\d+/',line)
        if not match:raise RuntimeError(line+process.stderr.read())
        base=match.group(0);token=json.load(urlopen(base+'api/state'))['token'];ident=None
        def api(route,body):
            return json.load(urlopen(Request(base+route,data=json.dumps(dict(project_id=ident,**body)).encode(),
                headers={'Content-Type':'application/json','X-PhotoReview-Token':token}),timeout=120))
        ident=api('api/project/open',dict(folder=str(folder)))['id']
        state=json.load(urlopen(base+'api/state'));assert not state['operation']['interrupted']
        preview=api('api/changes/preview',{})
        assert {p['id'] for p in preview['plans']}=={c['id'] for c in cases} and len(preview['plans'])==3,'Pending targets changed'
        for plan in preview['plans']:
            case=next(c for c in cases if c['id']==plan['id'])
            assert plan['kind']=='write' and plan['changes']==case['changes']
            assert plan['signature']==dict(sha256=case['baseline_sha'],companion=None,version=case['version'])
        if not args.apply:
            print(json.dumps(dict(guards_passed=True,targets=[Path(c['rel']).name for c in cases],applied=False)));return
        api('api/changes/write',dict(preview=preview['id']))
        for _ in range(720):
            job=json.load(urlopen(base+'api/state',timeout=30))['operation']['job']
            if job['state']!='running':break
            time.sleep(.25)
        assert job['state']=='completed' and job['written']==3 and not job['failed'] and job['moved']==0,job
        verified=[]
        for case in cases:
            path=Path(case['original']);assert snapshot(path)==before[case['id']],'Preserved image content changed'
            metadata=runtime.exif_read(path)
            _,expected=gps_metadata.arguments(case['changes'])
            assert all(gps_metadata.matches(metadata.get(tag),value) for tag,value in expected.items())
            result=next(p for p in job['results'] if p['id']==case['id'])
            assert result['backup'] and hashlib.sha256(Path(result['backup']).read_bytes()).hexdigest()==case['baseline_sha']
            verified.append(dict(file=path.name,gps_verified=True,image_and_thumbnail_identical=True,
                                 capture_timestamp_preserved=True,original_backup_verified=True,backup=result['backup']))
        assert not api('api/changes/preview',{})['plans'],'Unexpected pending file changes'
        report=dict(passed=True,job=job['id'],written=3,photos=verified)
        (ROOT/'demo/qa/sony-mpf-retry-results.json').write_text(json.dumps(report,indent=2),encoding='utf8')
        print(json.dumps(report,indent=2))
    finally:
        # Never terminate a process while it may still be writing originals.
        if process.poll() is None and api:
            state=json.load(urlopen(base+'api/state',timeout=30))
            if ((state.get('operation') or {}).get('job') or {}).get('state')!='running':
                api('api/exit',{});process.wait(20)
            else:print('Write worker remains running at '+base)


if __name__=='__main__':main()
