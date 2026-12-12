"""Retry only the 75 failed, previously approved MakerNotes GPS writes."""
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
from urllib.request import Request,urlopen

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from photoreview import runtime
from photoreview.preservation import gps_metadata
from tools.validate_maker_notes import snapshot


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--executable',type=Path,required=True);parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    fixture=Path((ROOT/'demo/qa/maker-notes-fixture.txt').read_text().strip());cases=json.loads((fixture/'manifest.json').read_text(encoding='utf8'))
    previous=json.loads((ROOT/'demo/qa/latest-write-failures.json').read_text(encoding='utf8'))
    assert len(cases)==75 and {c['id'] for c in cases}=={f['id'] for f in previous['failed']}
    project=Path(r'E:\Storage\Photos\E_Photos-mx0ywo9n')
    def guard():
        con=sqlite3.connect((project/'photos.sqlite3').as_uri()+'?mode=ro',uri=True,timeout=3)
        try:
            row=con.execute('SELECT data FROM operations WHERE id=?',(previous['id'],)).fetchone();assert row
            original_job=json.loads(row[0]);assert original_job['state']=='completed'
            assert {f['id'] for f in original_job['failed']}=={c['id'] for c in cases}
            for c in cases:
                assert set(c['changes'])=={'latitude','longitude'}
                edit=con.execute('SELECT changes,version FROM edits WHERE photo_id=?',(c['id'],)).fetchone()
                assert edit and edit[1]==c['version'] and json.loads(edit[0])==c['changes'],'Review changed: '+c['rel']
                assert hashlib.sha256(Path(c['original']).read_bytes()).hexdigest()==c['sha256'],'Source changed: '+c['rel']
        finally:con.close()
    guard()
    work=ROOT/'test-work'/('maker-retry-'+uuid.uuid4().hex[:8]);work.mkdir()
    source_db=sqlite3.connect((project/'photos.sqlite3').as_uri()+'?mode=ro',uri=True)
    with sqlite3.connect(work/'photos-before.sqlite3') as backup_db:source_db.backup(backup_db)
    source_db.close()
    print(json.dumps(dict(guards_passed=True,targets=75,database_snapshot=str(work/'photos-before.sqlite3'),stage='Checking original camera data')),flush=True)
    before={c['id']:snapshot(Path(c['original']),True) for c in cases}
    executable=args.executable.resolve();env={k:v for k,v in os.environ.items() if not k.upper().startswith(('PYTHON','TESSDATA','PHOTO_REVIEW'))};env['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
    process=subprocess.Popen([str(executable),'--no-browser'],cwd=executable.parent,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    api=None;base=None
    try:
        line=process.stdout.readline();match=re.search(r'http://127\.0\.0\.1:\d+/',line)
        if not match:raise RuntimeError(line+process.stderr.read())
        base=match.group(0);token=json.load(urlopen(base+'api/state'))['token'];ident=None
        def api(route,body):return json.load(urlopen(Request(base+route,data=json.dumps(dict(project_id=ident,**body)).encode(),headers={'Content-Type':'application/json','X-PhotoReview-Token':token}),timeout=120))
        ident=api('api/project/open',dict(folder=str(project)))['id'];guard()
        preview=api('api/changes/preview',dict(ids=[c['id'] for c in cases]))
        assert len(preview['plans'])==75 and {p['id'] for p in preview['plans']}=={c['id'] for c in cases}
        for p in preview['plans']:
            c=next(c for c in cases if c['id']==p['id'])
            assert p['kind']=='write' and p['changes']==c['changes']
            assert p['signature']==dict(sha256=c['sha256'],companion=None,version=c['version'])
        if not args.apply:
            print(json.dumps(dict(guards_passed=True,targets=75,applied=False)),flush=True);return
        job=api('api/changes/write',dict(preview=preview['id']));last=-1
        while job['state']=='running':
            if job['done']//10!=last:
                last=job['done']//10;print(json.dumps(dict(done=job['done'],total=75,failed=len(job['failed']))),flush=True)
            time.sleep(.5);job=json.load(urlopen(base+'api/state',timeout=30))['operation']['job']
        assert job['state']=='completed' and job['written']==75 and not job['failed'] and not job['moved'],job
        verified=[]
        for c in cases:
            path=Path(c['original']);assert snapshot(path)==before[c['id']],'Preservation mismatch: '+c['rel']
            metadata=runtime.exif_read(path);_,expected=gps_metadata.arguments(c['changes'])
            assert all(gps_metadata.matches(metadata.get(tag),value) for tag,value in expected.items())
            result=next(p for p in job['results'] if p['id']==c['id']);backup=Path(result['backup'])
            assert hashlib.sha256(backup.read_bytes()).hexdigest()==c['sha256']
            c['original_backup']=str(backup)
            verified.append(dict(file=c['rel'],gps_verified=True,maker_and_image_content_preserved=True,backup_verified=True,backup=str(backup)))
        assert not api('api/changes/preview',dict(ids=[c['id'] for c in cases]))['plans']
        (fixture/'manifest.json').write_text(json.dumps(cases,indent=2),encoding='utf8')
        report=dict(passed=True,job=job['id'],written=75,failed=0,moved=0,photos=verified)
        (ROOT/'demo/qa/maker-notes-retry-results.json').write_text(json.dumps(report,indent=2),encoding='utf8')
        print(json.dumps(dict(passed=True,written=75,failed=0,moved=0,report='demo/qa/maker-notes-retry-results.json')),flush=True)
    finally:
        if process.poll() is None and api:
            state=json.load(urlopen(base+'api/state',timeout=30))
            if (((state.get('operation') or {}).get('job') or {}).get('state')!='running'):
                api('api/exit',{});process.wait(20)
            else:print('Write worker remains running at '+base,flush=True)

if __name__=='__main__':main()
