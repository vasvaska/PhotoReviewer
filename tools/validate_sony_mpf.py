"""Reproduce the three failed GPS writes on isolated copies, never originals."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import uuid
import argparse
import os
import re
import subprocess
import time
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from photoreview import library, runtime
from photoreview.operations import Operations
from photoreview.project import Project, insert_photo
from photoreview.preservation import image_writer
from photoreview.scanner import media_details


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--executable',type=Path)
    args=parser.parse_args()
    fixture=Path((ROOT/'demo/qa/sony-mpf-fixture.txt').read_text().strip())
    cases=json.loads((fixture/'manifest.json').read_text(encoding='utf8'))
    work=ROOT/'test-work'/('sony-mpf-verified-'+uuid.uuid4().hex[:8])
    source=work/'copies';source.mkdir(parents=True)
    before={};original_hashes={}
    for case in cases:
        original=Path(case.get('original_backup') or case['original'])
        digest=hashlib.sha256(original.read_bytes()).hexdigest()
        assert digest==case['baseline_sha'],'Original changed since diagnosis'
        original_hashes[case['id']]=digest
        target=source/case['rel'];target.parent.mkdir(parents=True,exist_ok=True)
        assert target.resolve().is_relative_to((ROOT/'test-work').resolve())
        shutil.copy2(original,target)
        metadata=runtime.exif_read(target)
        before[case['id']]=dict(pixels=image_writer.image_content_snapshot(target),
            encoded=image_writer.jpeg_preservation_hash(target),embedded=image_writer.embedded_image_hashes(target,metadata),
            thumbnail=image_writer.thumbnail_hash(target,metadata))
    project=Project.create(source,work/'project','Sony MPF regression')
    process=None
    try:
        with project.connect() as db:
            for case in cases:
                target=source/case['rel'];stat=target.stat()
                insert_photo(db,case['id'],dict(rel=case['rel'],sha256=case['baseline_sha'],size=stat.st_size,
                    mtime_ns=stat.st_mtime_ns,**media_details(target)),'fixture')
        library.save(project,[dict(id=c['id'],version=0,changes=c['changes']) for c in cases])
        if args.executable:
            project.close()
            environment={k:v for k,v in os.environ.items() if not k.upper().startswith(('PYTHON','TESSDATA','PHOTO_REVIEW'))}
            environment['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
            executable=args.executable.resolve()
            process=subprocess.Popen([str(executable),'--no-browser','--state-dir',str(work/'state')],
                cwd=executable.parent,env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            line=process.stdout.readline();match=re.search(r'http://127\.0\.0\.1:\d+/',line)
            if not match:raise RuntimeError(line+process.stderr.read())
            base=match.group(0);token=json.load(urlopen(base+'api/state'))['token'];ident=None
            def api(route,body):
                request=Request(base+route,data=json.dumps(dict(project_id=ident,**body)).encode(),
                                headers={'Content-Type':'application/json','X-PhotoReview-Token':token})
                return json.load(urlopen(request,timeout=30))
            ident=api('api/project/open',dict(folder=str(project.folder)))['id']
            api('api/changes/write',dict(preview=api('api/changes/preview',{})['id']))
            for _ in range(360):
                job=json.load(urlopen(base+'api/state'))['operation']['job']
                if job['state']!='running':break
                time.sleep(.25)
            assert job['state']=='completed' and not job['failed'],job
            api('api/exit',{});process.wait(15)
        else:
            worker=Operations(project);worker.start(worker.preview()['id']);worker.thread.join(90)
            assert not worker.active and worker.job['state']=='completed' and not worker.job['failed'],worker.job
            job=worker.job
        verified=[]
        for case in cases:
            target=source/case['rel'];metadata=runtime.exif_read(target);old=before[case['id']]
            assert image_writer.image_content_snapshot(target)==old['pixels']
            assert image_writer.jpeg_preservation_hash(target)==old['encoded']
            assert image_writer.embedded_image_hashes(target,metadata)==old['embedded']
            assert image_writer.thumbnail_hash(target,metadata)==old['thumbnail']
            assert hashlib.sha256(Path(case.get('original_backup') or case['original']).read_bytes()).hexdigest()==original_hashes[case['id']]
            verified.append(dict(file=Path(case['rel']).name,gps_write_verified=True,pixels_identical=True,
                                 mpf_and_encoded_content_identical=True,thumbnail_identical=True,original_unchanged=True))
        report=dict(passed=True,copies_folder=str(source),written=job['written'],photos=verified)
        name='sony-mpf-packaged-results.json' if args.executable else 'sony-mpf-results.json'
        (ROOT/'demo/qa'/name).write_text(json.dumps(report,indent=2),encoding='utf8')
        print(json.dumps(report,indent=2))
    finally:
        if process and process.poll() is None:process.terminate();process.wait(15)
        project.close()


if __name__=='__main__':main()
