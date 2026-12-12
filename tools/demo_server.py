"""Isolated, generated library for browser acceptance checks."""
import json
from pathlib import Path
import shutil
import sys
import uuid
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from photoreview import runtime
from photoreview.application import Application
from photoreview.server import make_server

folder = ROOT / 'demo' / ('ux-' + uuid.uuid4().hex[:8])
source = folder / 'media'; source.mkdir(parents=True)
names = ['Trip/Vienna/IMG_20200615_120000.jpg', 'Trip/Vienna/IMG_20200615_130000.jpg',
         'Trip/Vienna/IMG_20200616_120000.jpg', 'Trip/Vienna/IMG_20200617_120000.jpg',
         'Elsewhere/IMG_20200615_120000.jpg', 'Elsewhere/IMG_20200616_120000.jpg']
colors = ['#bd6745','#446c75','#c2a263','#59816c','#7a596d','#4b537e']
for index, (name, color) in enumerate(zip(names, colors)):
    path = source / name; path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new('RGB',(640,420),color); draw=ImageDraw.Draw(image)
    draw.polygon([(0,420),(80+index*35,90),(240,280),(400,120+index*20),(640,420)], fill='#294d3a')
    draw.ellipse((440,35,510,105),fill='#efda9d');image.save(path,quality=92)
    day = ['2020:06:15 12:00:00','2020:06:15 13:00:00','2020:06:16 12:00:00','2020:06:17 12:00:00','2020:06:15 12:00:00','2020:06:16 12:00:00'][index]
    args=['-overwrite_original','-DateTimeOriginal='+day]
    if index != 3:
        args += ['-GPSLatitude#='+str(48.19+index*.008),'-GPSLongitude#='+str(16.30+index*.01)]
    runtime.run_exif([*args,str(path)])
shutil.copy2(source/names[0],source/'Trip/Vienna/copy.jpg')
application=Application(folder/'state',ROOT)
server=make_server(application)
print(json.dumps(dict(url=f'http://127.0.0.1:{server.server_port}/',source=str(source),project=str(folder/'project'),output=str(ROOT/'demo/qa'))),flush=True)
try:
    server.serve_forever()
finally:
    application.close();server.server_close()
