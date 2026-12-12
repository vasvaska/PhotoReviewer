"""Generated full-size comparison fixtures; no user library access."""
import json
from pathlib import Path
import sys
import uuid
from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parent.parent;sys.path.insert(0,str(ROOT))
from photoreview.application import Application
from photoreview.http_api import make_server
from photoreview.project import Project,insert_photo,digest_file

work=ROOT/'test-work'/('comparison-'+uuid.uuid4().hex[:8]);source=work/'media';source.mkdir(parents=True)
image=Image.new('RGB',(2400,1600),'#36534a');draw=ImageDraw.Draw(image)
for x in range(0,2400,40):draw.line((x,0,x,1600),fill='#57786a',width=2)
for y in range(0,1600,40):draw.line((0,y,2400,y),fill='#57786a',width=2)
draw.polygon([(0,1600),(600,280),(1100,1100),(1700,420),(2400,1600)],fill='#1a3028')
draw.ellipse((1770,120,2070,420),fill='#e8ca85');draw.rectangle((1090,710,1310,890),fill='#d2a061',outline='white',width=3)
image.save(source/'A-large.png');image.resize((1200,800)).save(source/'B-small.jpg',quality=75)
image.transpose(Image.Transpose.ROTATE_90).save(source/'C-portrait.jpg',quality=95)
image.save(source/'D-fallback.tif')
project=Project.create(source,work/'project','Photo comparison')
with project.connect() as db:
    for path in source.iterdir():
        stat=path.stat()
        with Image.open(path) as picture:width,height=picture.size;format=picture.format
        insert_photo(db,path.stem,dict(rel=path.name,sha256=digest_file(path),size=stat.st_size,mtime_ns=stat.st_mtime_ns,format=format,width=width,height=height,frames=1,metadata={},error=''),'fixture')
project.close();app=Application(work/'state',ROOT);app.open(work/'project');server=make_server(app)
print(json.dumps(dict(url=f'http://127.0.0.1:{server.server_port}/',project=str(work/'project'),source=str(source))),flush=True)
try:server.serve_forever()
finally:app.close();server.server_close()
