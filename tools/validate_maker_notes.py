"""Verify MakerNotes offset fixes and approved GPS edits on isolated copies."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from photoreview import library,runtime
from photoreview.operations import Operations
from photoreview.preservation import image_writer,maker_notes
from photoreview.project import Project,insert_photo
from photoreview.scanner import media_details


def snapshot(path, corrected=False):
    metadata=runtime.exif_read(path)
    repair=maker_notes.prepare(path,metadata) if corrected else None
    if repair:metadata=repair['metadata']
    return dict(pixels=image_writer.image_content_snapshot(path),
                embedded=image_writer.embedded_image_hashes(path,metadata),
                thumbnail=image_writer.thumbnail_hash(path,metadata),
                previews=image_writer.preview_image_hashes(path,metadata),
                maker=repair['snapshot'] if repair else maker_notes.snapshot(path),
                capture=metadata.get('ExifIFD:DateTimeOriginal'))


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--executable',type=Path);parser.add_argument('--limit',type=int,default=0);args=parser.parse_args()
    fixture=Path((ROOT/'demo/qa/maker-notes-fixture.txt').read_text().strip())
    cases=json.loads((fixture/'manifest.json').read_text(encoding='utf8'))
    if args.limit:cases=cases[:args.limit]
    work=ROOT/'test-work'/('maker-verified-'+uuid.uuid4().hex[:8]);source=work/'copies';source.mkdir(parents=True)
    before={}
    for c in cases:
        original=Path(c['copy']);assert hashlib.sha256(original.read_bytes()).hexdigest()==c['sha256']
        target=source/c['rel'];target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(original,target)
        before[c['id']]=snapshot(target,True)
    project=Project.create(source,work/'project','MakerNotes regression');process=None;api=None
    try:
        with project.connect() as db:
            for c in cases:
                target=source/c['rel'];stat=target.stat()
                insert_photo(db,c['id'],dict(rel=c['rel'],sha256=c['sha256'],size=stat.st_size,mtime_ns=stat.st_mtime_ns,**media_details(target)),'fixture')
        library.save(project,[dict(id=c['id'],version=0,changes=c['changes']) for c in cases])
        if args.executable:
            project.close();executable=args.executable.resolve()
            env={k:v for k,v in os.environ.items() if not k.upper().startswith(('PYTHON','TESSDATA','PHOTO_REVIEW'))};env['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
            process=subprocess.Popen([str(executable),'--no-browser','--state-dir',str(work/'state')],cwd=executable.parent,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            line=process.stdout.readline();match=re.search(r'http://127\.0\.0\.1:\d+/',line)
            if not match:raise RuntimeError(line+process.stderr.read())
            base=match.group(0);token=json.load(urlopen(base+'api/state'))['token'];ident=None
            def api(route,body):return json.load(urlopen(Request(base+route,data=json.dumps(dict(project_id=ident,**body)).encode(),headers={'Content-Type':'application/json','X-PhotoReview-Token':token}),timeout=60))
            ident=api('api/project/open',dict(folder=str(project.folder)))['id'];api('api/changes/write',dict(preview=api('api/changes/preview',{})['id']))
            while True:
                job=json.load(urlopen(base+'api/state'))['operation']['job']
                if job['state']!='running':break
                time.sleep(.5)
        else:
            worker=Operations(project);worker.start(worker.preview()['id'])
            while worker.active:worker.thread.join(1)
            job=worker.job
        assert job['state']=='completed' and job['written']==len(cases) and not job['failed'],job
        verified=[]
        for c in cases:
            target=source/c['rel'];assert snapshot(target)==before[c['id']],c['rel']
            assert hashlib.sha256(Path(c['copy']).read_bytes()).hexdigest()==c['sha256']
            verified.append(dict(file=c['rel'],gps_write_verified=True,maker_tags_and_private_payloads_identical=True,pixels_thumbnails_previews_identical=True,capture_timestamp_preserved=True))
        report=dict(passed=True,written=job['written'],copies=str(source.resolve()),photos=verified)
        name='maker-notes-packaged-results.json' if args.executable else 'maker-notes-results.json'
        (ROOT/'demo/qa'/name).write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(dict(passed=True,written=job['written'],report=name)),flush=True)
    finally:
        if process and process.poll() is None and api:api('api/exit',{});process.wait(20)
        project.close()

if __name__=='__main__':main()
