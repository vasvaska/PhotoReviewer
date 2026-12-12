"""Isolated playback acceptance fixtures; never changes a user's library."""
import json
from pathlib import Path
import shutil
import sys
import uuid
ROOT=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT))
from photoreview import runtime
from photoreview.application import Application
from photoreview.http_api import make_server
from photoreview.project import Project,insert_photo,digest_file
from photoreview.scanner import media_details
work=ROOT/'test-work'/('video-browser-'+uuid.uuid4().hex[:8]);source=work/'media';source.mkdir(parents=True)
for name,pixel,ext in [('direct','yuv420p','mp4'),('remux','yuv420p','mkv'),('chroma','yuv444p','mkv')]:
 path=source/(name+'.'+ext)
 r=runtime.run([runtime.executable('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc=size=320x240:rate=12','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','8','-c:v','libx264','-pix_fmt',pixel,'-c:a','aac',str(path)],capture_output=True,timeout=30);assert r.returncode==0,r.stderr
(source/'broken.mp4').write_bytes(b'invalid media fixture')
real=Path(r'I:\Photos Clusterfuck\recording\2021-06-22 09-54-28.mkv')
if real.exists():shutil.copy2(real,source/'long-recording.mkv')
p=Project.create(source,work/'project','Playback acceptance')
with p.connect() as db:
 for path in source.iterdir():
  ident=path.stem;stat=path.stat()
  details=media_details(path) if ident!='broken' else dict(format='MP4',width=320,height=240,frames=1,metadata={},error='')
  insert_photo(db,ident,dict(rel=path.name,sha256=digest_file(path),size=stat.st_size,mtime_ns=stat.st_mtime_ns,**details),'fixture')
p.close();app=Application(work/'state',ROOT);app.open(work/'project');server=make_server(app)
print(json.dumps(dict(url=f'http://127.0.0.1:{server.server_port}/',project=str(work/'project'),has_long=real.exists())),flush=True)
try:server.serve_forever()
finally:app.close();server.server_close()
