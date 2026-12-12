"""Browser-ready previews: direct MP4, lossless remux, then compatible conversion."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import uuid

from . import runtime
from .project import is_link

POLICY = 'v3'

def probe(path):
    result=runtime.run([runtime.executable('ffprobe'),'-v','error','-show_streams','-show_format','-of','json',str(path)],capture_output=True,timeout=20)
    if result.returncode:raise ValueError('Cannot read this video. It may be incomplete or use an unsupported format.') from ValueError(result.stderr.decode('utf8','replace')[-500:])
    data=json.loads(result.stdout)
    videos=[s for s in data.get('streams',[]) if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')]
    if not videos:raise ValueError('No playable video stream was found')
    audio=next((s for s in data['streams'] if s.get('codec_type')=='audio'),None)
    try:duration=float(data.get('format',{}).get('duration') or videos[0].get('duration') or 0)
    except (ValueError,TypeError):duration=0
    return dict(video=videos[0],audio=audio,duration=duration)

def compatible_video(stream):
    return stream.get('codec_name')=='h264' and stream.get('pix_fmt') in ('yuv420p','yuvj420p') and stream.get('profile') in ('Baseline','Constrained Baseline','Main','High')

def compatible_audio(stream):
    return stream is None or (stream.get('codec_name')=='aac' and stream.get('profile')=='LC')

class Playback:
    def __init__(self):
        self.lock=threading.RLock();self.jobs={};self.tickets={};self.history=[];self.closed=False
        self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='video-preview')

    def prepare(self,project,photo,path,force=False):
        key=(project.id,photo['id'],photo['sha256'],bool(force))
        with self.lock:
            if self.closed:raise ValueError('Video playback is stopping')
            job=self.jobs.get(key)
            if job and job['state']=='ready' and (not job['path'].is_file() or job['path'].stat().st_size<32):job=None
            if job is None or job['state'] in ('error','cancelled') or job['stop'].is_set():
                job=dict(key=key,project=project.id,photo=photo['id'],sha=photo['sha256'],state='queued',stage='Waiting to prepare video',progress=None,mode=None,error='',stop=threading.Event(),done=threading.Event(),clients=set(),process=None,path=None)
                self.jobs[key]=job;self.history.append(job)
                job['future']=self.pool.submit(self._prepare,job,project,dict(photo),Path(path),bool(force))
            ticket=uuid.uuid4().hex;self.tickets[ticket]=job;job['clients'].add(ticket)
            return dict(ticket=ticket,**self._public(job))

    def _public(self,job):
        return {k:job[k] for k in ('state','stage','progress','mode','error')}

    def status(self,project,ticket):
        with self.lock:
            job=self.tickets.get(ticket)
            if not job or job['project']!=project.id:raise ValueError('Video request expired; open the video again')
            return dict(ticket=ticket,**self._public(job))

    def ready(self,project,photo,ticket):
        with self.lock:
            job=self.tickets.get(ticket)
            if not job or job['key'][:3]!=(project.id,photo['id'],photo['sha256']):raise ValueError('Video changed; open it again')
            if job['state']!='ready':raise ValueError(job['error'] or 'Video is still being prepared')
            return job['path']

    def cancel(self,project,ticket):
        with self.lock:
            job=self.tickets.get(ticket)
            if job and job['project']!=project.id:raise ValueError('Project changed; open the video again')
            if job:
                self.tickets.pop(ticket,None)
                job['clients'].discard(ticket)
                if not job['clients'] and job['state'] not in ('ready','error','cancelled'):job['stop'].set()
        return dict(cancelled=True)

    def ensure(self,project,photo,path):
        ticket=self.prepare(project,photo,path)['ticket']
        with self.lock:job=self.tickets[ticket]
        job['done'].wait()
        try:return self.ready(project,photo,ticket)
        finally:self.cancel(project,ticket)

    def _update(self,job,**values):
        with self.lock:job.update(values)

    def _run(self,job,arguments,duration):
        if job['stop'].is_set():raise InterruptedError('Video preparation cancelled')
        with tempfile.TemporaryFile() as errors:
            process=subprocess.Popen([runtime.executable('ffmpeg'),'-nostdin','-hide_banner','-v','error','-y','-progress','pipe:1','-nostats',*arguments],stdout=subprocess.PIPE,stderr=errors,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self._update(job,process=process)
            def progress():
                for line in process.stdout:
                    key,_,value=line.strip().partition('=')
                    if key=='out_time_us' and duration>0:
                        try:self._update(job,progress=min(99,max(0,round(float(value)/1_000_000/duration*100))))
                        except ValueError:pass
            reader=threading.Thread(target=progress,daemon=True);reader.start();started=time.monotonic()
            try:
                while process.poll() is None:
                    if job['stop'].wait(.1):raise InterruptedError('Video preparation cancelled')
                    if time.monotonic()-started>max(600,min(14400,duration*3+60)):raise TimeoutError('Video preparation took too long. Retry or open the original in another player.')
                reader.join(2)
                if process.returncode:
                    errors.seek(0);detail=errors.read().decode('utf8','replace')[-400:]
                    raise ValueError('Could not prepare this video preview. Try a compatible preview.') from ValueError(detail)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(10)
                    except subprocess.TimeoutExpired:process.kill();process.wait(5)
                process.stdout.close();reader.join(2);self._update(job,process=None)

    def _prepare(self,job,project,photo,path,force):
        temporary=None
        try:
            if job['stop'].is_set():raise InterruptedError()
            self._update(job,state='preparing',stage='Checking video')
            info=probe(path);video,audio=info['video'],info['audio'];duration=info['duration']
            if job['stop'].is_set():raise InterruptedError()
            if not force and path.suffix.lower() in ('.mp4','.m4v') and video['index']==0 and compatible_video(video) and compatible_audio(audio):
                self._update(job,state='ready',stage='Ready',progress=100,mode='direct',path=path);return
            mode='remux' if not force and compatible_video(video) else 'convert'
            self._update(job,mode=mode,stage='Preparing video' if mode=='remux' else 'Creating compatible preview')
            cache_root=project.folder/'thumbnails';cache_root.mkdir(parents=True,exist_ok=True)
            if is_link(cache_root):raise ValueError('Video cache folder must not be a link')
            digest=hashlib.sha256('|'.join(map(str,job['key'])).encode()).hexdigest()
            cache=cache_root/f'playback-{POLICY}-{digest}.mp4'
            if cache.exists():
                if is_link(cache):raise ValueError('Video cache must not be a link')
                try:
                    cached=probe(cache)
                    if compatible_video(cached['video']) and compatible_audio(cached['audio']):
                        self._update(job,state='ready',stage='Ready',progress=100,path=cache);return
                except (ValueError,OSError):pass
                cache.unlink()
            temporary=cache.with_name(cache.stem+'.'+uuid.uuid4().hex+'.tmp.mp4')
            arguments=['-fflags','+genpts','-i',str(path),'-map',f"0:{video['index']}"]
            if audio:arguments+=['-map',f"0:{audio['index']}"]
            arguments+=['-sn','-dn','-map_metadata','0']
            if mode=='remux':arguments+=['-c:v','copy']
            else:arguments+=['-vf','scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1','-c:v','libx264','-pix_fmt','yuv420p','-preset','veryfast','-crf','24','-threads','2']
            if audio:
                arguments+=['-c:a','copy'] if mode=='remux' and compatible_audio(audio) else ['-c:a','aac','-profile:a','aac_low','-ac','2','-ar','48000','-b:a','128k']
            arguments+=['-avoid_negative_ts','make_zero','-movflags','+faststart',str(temporary)]
            self._run(job,arguments,duration)
            checked=probe(temporary)
            if not compatible_video(checked['video']) or not compatible_audio(checked['audio']):raise ValueError('Preview format is not supported by the browser')
            if duration>2 and checked['duration']<duration*.95:raise ValueError('The preview is incomplete; original video was kept')
            if job['stop'].is_set():raise InterruptedError()
            stat=path.stat()
            if (stat.st_size,stat.st_mtime_ns)!=(photo['size'],photo['mtime_ns']):raise ValueError('Video changed during preparation; analyze again')
            temporary.replace(cache);temporary=None
            self._update(job,state='ready',stage='Ready',progress=100,path=cache)
        except InterruptedError:self._update(job,state='cancelled',stage='Cancelled')
        except Exception as error:self._update(job,state='error',stage='Playback unavailable',error=str(error),diagnostic=str(error.__cause__ or error))
        finally:
            if temporary:
                try:temporary.unlink(missing_ok=True)
                except OSError:pass
            job['done'].set()

    def cancel_project(self,ident):
        with self.lock:
            jobs=[j for j in self.history if j['project']==ident]
            for job in jobs:job['stop'].set()
        for job in jobs:job['done'].wait()
        with self.lock:
            self.jobs={k:j for k,j in self.jobs.items() if j['project']!=ident}
            self.tickets={t:j for t,j in self.tickets.items() if j['project']!=ident}
            self.history=[j for j in self.history if j['project']!=ident]

    def close(self):
        with self.lock:
            self.closed=True
            for job in self.history:job['stop'].set()
        self.pool.shutdown(wait=True)




