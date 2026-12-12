"""Exercise the extracted release with no Python/media tools in its PATH."""
import json
import os
from pathlib import Path
import re
import subprocess
import struct
import sys
import tempfile
import time
from urllib.request import urlopen, Request
import uuid
import zipfile
from PIL import Image, ImageDraw, ImageFont

ROOT=Path(__file__).resolve().parent.parent


def main():
    folder=ROOT/'test-work'/('packaged-'+uuid.uuid4().hex[:8]);folder.mkdir()
    with zipfile.ZipFile(ROOT/'dist/PhotoReview-Windows-x64.zip') as archive:
        archive.extractall(folder)
    release=folder/'PhotoReview'
    source=folder/'media';source.mkdir()
    image=Image.new('RGB',(1200,800),'#294d39');draw=ImageDraw.Draw(image)
    draw.text((745,735),'15/06/2008',fill='#ffbd52',font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',30))
    image.save(source/'undated.jpg',quality=95)
    sys.path.insert(0,str(ROOT))
    from photoreview import runtime
    video=source/'VID_20200615_120000.mpg'
    result=runtime.run([runtime.executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=176x144:rate=25','-t','1','-an','-c:v','mpeg1video',str(video)],capture_output=True,timeout=45)
    assert result.returncode==0,result.stderr
    native=source/'VID_20200615_130000.mp4'
    result=runtime.run([runtime.executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=176x144:rate=25','-t','1','-an','-c:v','mpeg4',str(native)],capture_output=True,timeout=45)
    assert result.returncode==0,result.stderr
    result=runtime.run_exif(['-overwrite_original','-UserData:GPSCoordinates=0 0',str(native)]);assert result.returncode==0
    motion_name=b'MotionPhoto_Version';motion=struct.pack('<HHI',0,0x0a31,len(motion_name))+motion_name+b'mpv3'
    sef=b'SEFH'+struct.pack('<II',107,2)+struct.pack('<HHII',0,0x0a01,native.stat().st_size+179,35)+struct.pack('<HHII',0,0x0a31,len(motion),len(motion))
    native_footer=motion+sef+struct.pack('<I',len(sef))+b'SEFT'
    with native.open('ab') as stream:stream.write(native_footer)
    from photoreview.preservation.video_metadata import mdat_snapshot
    native_payload=mdat_snapshot(native)
    environment={k:v for k,v in os.environ.items() if not k.upper().startswith(('PYTHON','TESSDATA','PHOTO_REVIEW'))}
    environment['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
    process=subprocess.Popen([str(release/'PhotoReview.exe'),'--no-browser','--state-dir',str(folder/'state')],cwd=release,env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    try:
        line=process.stdout.readline();match=re.search(r'http://127\.0\.0\.1:\d+/',line)
        if not match:raise RuntimeError(line+process.stderr.read())
        base=match.group(0);state=json.load(urlopen(base+'api/state'));token=state['token'];ident=None
        def api(route,body=None):
            if body is None:return json.load(urlopen(base+route))
            data=json.dumps(dict(project_id=ident,**body)).encode()
            return json.load(urlopen(Request(base+route,data=data,headers={'Content-Type':'application/json','X-PhotoReview-Token':token})))
        assert all(state['dependencies'].values()),state
        for asset in ('gallery.css','workspace.css','layout.css','layout.js','theme.css','map-location.js','place-search.js','video-player.js','feedback.css','feedback.js','comparison.css','comparison.js'):
            with urlopen(base+asset) as response:
                expected='text/javascript' if asset.endswith('.js') else 'text/css'
                assert response.headers['Content-Type'].startswith(expected) and len(response.read())>100
        project=api('api/project/create',dict(source=str(source),folder=str(folder/'project'),name='Packaged test'));ident=project['id']
        api('api/analyze/start',{})
        for _ in range(240):
            state=api('api/state')
            if state['job']['state'] not in ('running','cancelling'):break
            time.sleep(.25)
        assert state['job']['state']=='completed',state
        query=api('api/query',dict(filters={'queue':'all'}));assert query['total']==3,query
        stamp=next(p for p in query['items'] if p['media_type']=='photo')
        assert any(c['source']=='Date stamp' and c['values']['date']=='2008-06-15' for c in stamp['evidence']),stamp
        updates=[dict(id=p['id'],version=p['version'],changes=dict(date='2008-06-15',time='',city='София',latitude='48.2',longitude='16.3')) for p in query['items']]
        api('api/review/save',dict(updates=updates));preview=api('api/changes/preview',{})
        api('api/changes/write',dict(preview=preview['id']))
        for _ in range(240):
            state=api('api/state')
            if state['operation']['job']['state']!='running':break
            time.sleep(.25)
        job=state['operation']['job'];assert job['state']=='completed' and not job['failed'] and job['written']==3,job
        assert job['finished'] and job['elapsed_seconds']>=0
        assert (job['written_embedded'],job['written_companions'])==(2,1)
        assert len(job['results'])==3 and all(row['status']=='verified' for row in job['results'])
        assert Path(str(video)+'.xmp').is_file()
        current=api('api/query',dict(filters={'queue':'all'}))
        photo=next(p for p in current['items'] if p['media_type']=='photo')
        assert photo['thumbnail_key']!=stamp['thumbnail_key']
        thumb=urlopen(base+f'api/thumbnail?project={ident}&id={photo["id"]}');assert thumb.headers['Content-Type'].startswith('image/jpeg')
        with urlopen(base+f'api/thumbnail?project={ident}&id={photo["id"]}&v={photo["thumbnail_key"]}') as cached:
            assert 'immutable' in cached.headers['Cache-Control']
        vid=next(p for p in query['items'] if p['media_type']=='video')
        playback=urlopen(Request(base+f'api/media?project={ident}&id={vid["id"]}',headers={'Range':'bytes=0-63'}))
        assert playback.status==206 and len(playback.read())==64
        requested=api('api/playback/prepare',dict(id=vid['id']))
        for _ in range(240):
            prepared=api('api/playback/status?project='+ident+'&ticket='+requested['ticket'])
            if prepared['state'] in ('ready','error'):break
            time.sleep(.1)
        assert prepared['state']=='ready',prepared
        endpoint=base+f'api/media?project={ident}&id={vid["id"]}&playback={prepared["ticket"]}'
        suffix=urlopen(Request(endpoint,headers={'Range':'bytes=-32'}));assert suffix.status==206 and len(suffix.read())==32
        header=urlopen(Request(endpoint,method='HEAD'));assert header.headers['Content-Type']=='video/mp4' and int(header.headers['Content-Length'])>64
        api('api/playback/cancel',dict(ticket=prepared['ticket']))

        item=next(p for p in current['items'] if p['media_type']=='photo')
        staged=api('api/removals/stage',dict(updates=[dict(id=item['id'],version=item['version'])],marked=True))
        assert api('api/query',dict(filters={'queue':'all'},context=True))['total']==2
        queued=api('api/query',dict(filters={'queue':'removals'},context=True))
        assert queued['total']==1 and queued['items'][0]['id']==item['id']
        removal=next(p for p in api('api/changes/preview',{})['plans'] if p['id']==item['id'])
        assert removal['kind']=='remove' and removal['reason']=='manual'
        cancelled=api('api/changes/cancel',dict(id=item['id'],version=removal['version'],kind='remove'))
        assert not cancelled['marked'] and (source/'undated.jpg').exists()
        assert api('api/query',dict(filters={'queue':'all'}))['total']==3
        # Classification persists through real reanalysis in the bundled app.
        import shutil
        shutil.copy2(source/'undated.jpg',source/'copy.jpg')
        def analyze():
            api('api/analyze/start',{})
            for _ in range(240):
                status=api('api/state')
                if status['job']['state'] not in ('running','cancelling'):break
                time.sleep(.25)
            assert status['job']['state']=='completed',status
        analyze()
        duplicates=api('api/query',dict(filters={'queue':'duplicates'}));assert duplicates['total']==2
        group=api('api/duplicate?project='+ident+'&id='+duplicates['items'][0]['duplicate_groups'][0])
        rejected=api('api/duplicates/reject',dict(group=group['id'],signature=group['signature']))
        assert api('api/query',dict(filters={'queue':'duplicates'}))['total']==0
        analyze()
        assert api('api/query',dict(filters={'queue':'duplicates'}))['total']==0
        assert len(api('api/duplicate-rejections?project='+ident)['rejections'])==1
        api('api/duplicates/rejections/undo',dict(id=rejected['id']))
        assert api('api/query',dict(filters={'queue':'duplicates'}))['total']==2
        lookup=api('api/places/search',dict(query='Stephansplatz 3, Vienna',language='en'))
        assert lookup['places'],lookup
        assert any(abs(p['latitude']-48.208)<.02 and abs(p['longitude']-16.373)<.02 for p in lookup['places'])
        cached=api('api/places/search',dict(query='Stephansplatz 3, Vienna',language='en'))
        assert cached['cached'] and cached['places']==lookup['places']
        summary=api('api/project/completion?project='+ident)
        assert summary['counts']['kept']==4 and not summary['blockers'],summary
        assert summary['counts']['duplicates']==2
        assert summary['backup_cleanup']['eligible'] and summary['backup_cleanup']['files']>=3
        completed=api('api/project/complete',dict(revision=summary['revision'],keep_duplicates=True))
        assert completed['completed'] and Path(completed['report']['folder'],'files.csv').is_file()
        assert Path(summary['backup_cleanup']['path']).is_dir(), 'Completion must not delete originals'
        assert api('api/state')['project']['completed']
        listed=api('api/project/files?project='+ident+'&category=library&limit=2')
        assert listed['total']>=4 and len(listed['items'])==2
        api('api/project/close',{});assert api('api/state')['project'] is None
        ident=api('api/project/open',dict(folder=str(folder/'project')))['id']
        assert api('api/state')['project']['completed']
        api('api/project/reopen',{});assert not api('api/state')['project']['completed']
        media=api('api/query',dict(filters={'queue':'all'}))['items']
        copied=next(p for p in media if p['name']=='copy.jpg')
        api('api/removals/stage',dict(updates=[dict(id=copied['id'],version=copied['version'])],marked=True))
        removal_preview=api('api/changes/preview',{});api('api/changes/write',dict(preview=removal_preview['id']))
        while api('api/state')['operation']['job']['state']=='running':time.sleep(.1)
        api('api/recovery/restore',dict(id=copied['id']))
        delete_preview=api('api/recovery/delete/preview',dict(ids=[copied['id']]))
        recovery_path=folder/'project'/delete_preview['entries'][0]['files'][0]['target']
        assert recovery_path.exists()
        deleted=api('api/recovery/delete',dict(preview=delete_preview['id'],confirm=True))
        assert deleted['deleted']==1 and not recovery_path.exists() and (source/'copy.jpg').exists()
        copied=next(p for p in api('api/query',dict(filters={'queue':'all'}))['items'] if p['id']==copied['id'])
        api('api/removals/stage',dict(updates=[dict(id=copied['id'],version=copied['version'])],marked=True))
        (source/'copy.jpg').unlink()  # External deletion of a generated fixture.
        assert not api('api/changes/preview',{})['plans']
        assert api('api/query',dict(filters={'queue':'removals'}))['total']==0
        assert not api('api/recovery?project='+ident)['interrupted']
        item=next(p for p in api('api/query',dict(filters={'queue':'all'}))['items'] if p['media_type']=='photo')
        api('api/removals/stage',dict(updates=[dict(id=item['id'],version=item['version'])],marked=True))
        removal_preview=api('api/changes/preview',{});api('api/changes/write',dict(preview=removal_preview['id']))
        while api('api/state')['operation']['job']['state']=='running':time.sleep(.1)
        summary=api('api/project/completion?project='+ident)
        api('api/project/complete',dict(revision=summary['revision'],keep_duplicates=True))
        summary=api('api/project/completion?project='+ident)
        assert summary['recovery_cleanup']['files']==1
        cleanup=api('api/project/recovery/preview',dict(revision=summary['revision']))
        recovery_path=folder/'project'/cleanup['entries'][0]['files'][0]['target'];assert recovery_path.exists()
        assert api('api/project/recovery/delete',dict(preview=cleanup['id'],confirm=True))['deleted']==1
        assert not recovery_path.exists() and api('api/state')['project']['completed']
        assert native.exists() and video.exists() and Path(summary['backup_cleanup']['path']).is_dir()
        handoff=json.loads((folder/'project/completion/summary.json').read_text(encoding='utf8'))
        assert handoff['completed'] and handoff['recovery_cleanup']['files']==0
        native_row=next(p for p in api('api/query',dict(filters={'queue':'all'}))['items'] if p['name']==native.name)
        api('api/review/save',dict(updates=[dict(id=native_row['id'],version=native_row['version'],changes={'latitude':'','longitude':''})]))
        clear=api('api/changes/preview',{});assert len(clear['plans'])==1
        api('api/changes/write',dict(preview=clear['id']))
        while api('api/state')['operation']['job']['state']=='running':time.sleep(.1)
        clear_job=api('api/state')['operation']['job'];assert clear_job['written']==1 and not clear_job['failed'],clear_job
        assert not any('GPS' in key for key in runtime.exif_read(native))
        assert native.read_bytes().endswith(native_footer) and mdat_snapshot(native)==native_payload
        api('api/exit',{});process.wait(15)
        report=dict(passed=True,extracted_release=str(release),path=environment['PATH'],checks=['bundled startup','bundled gallery and timeline assets','bundled ExifTool','bundled automatic OCR','photo write','native video write','bundled Samsung footer preservation on GPS set and clear','video companion write','Unicode/date-only/GPS edits','bundled FFprobe verification','bundled FFmpeg playback','HTTP byte ranges','ordinary removal staging','per-item cancellation','not-duplicate classification','exclusions persist through native reanalysis','reversible duplicate decisions','bundled online street-address search','cached address results','project completion inventory','completion report and reopen','paged archive file lists','verified manual backup cleanup without automatic deletion','asynchronous bundled video preparation','video seeking ranges and HEAD','video preparation cancellation','external deletion clears removal queue','permanent recovery deletion preserves restored source','completed project drive removal preserves library and backups','drive cleanup updates report without reopening project'])
        (ROOT/'demo/qa/packaged-results.json').write_text(json.dumps(report,indent=2),encoding='utf8');print(json.dumps(report,indent=2))
    finally:
        if process.poll() is None:process.terminate();process.wait(15)


if __name__=='__main__':main()
