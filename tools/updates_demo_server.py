"""Disposable generated library for map/timeline/grid/removal browser checks."""
import json
from pathlib import Path
import sys
import uuid

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from photoreview import runtime
from photoreview.application import Application
from photoreview.server import make_server

folder = ROOT / 'demo' / ('updates-' + uuid.uuid4().hex[:8])
source = folder / 'media'
source.mkdir(parents=True)
groups = [(54, '2020:06:15 12:00:00', '20200615'),
          (6, '2020:06:20 15:30:00', '20200620'),
          (3, '2021:08:11 09:30:00', '20210811')]
index = 0
for count, day, filename_day in groups:
    paths = []
    for number in range(count):
        path = source / 'Vienna' / f'IMG_{filename_day}_120000_{number:03d}_a-long-readable-filename-for-the-media-grid.jpg'
        path.parent.mkdir(exist_ok=True)
        image = Image.new('RGB', (480, 320), ((index*41+90)%220, (index*67+55)%220, (index*97+40)%220))
        draw = ImageDraw.Draw(image)
        draw.polygon([(0,320),(70+(index*13)%120,55),(210,250),(420,100),(480,320)], fill='#254e3a')
        draw.ellipse((350,20,400,70), fill='#f2d38f')
        draw.text((15,15), f'Generated frame {index}', fill='white')
        image.save(path, quality=90)
        paths.append(path)
        index += 1
    process = runtime.run_exif(['-overwrite_original', '-DateTimeOriginal='+day,
                               '-Make=Test Camera', '-Model=Archive Model 5', '-LensModel=35 mm Test Lens',
                               '-GPSLatitude#=48.2082', '-GPSLongitude#=16.3738', *map(str, paths)])
    if process.returncode:
        raise RuntimeError(process.stderr.decode('utf8', errors='replace'))

unknown = source / 'Vienna' / 'unknown-year-memory.jpg'
Image.new('RGB', (480, 320), '#223927').save(unknown)
runtime.run_exif(['-overwrite_original', '-Make=Test Camera', '-Model=Archive Model 5',
                  '-GPSLatitude#=48.21', '-GPSLongitude#=16.37', str(unknown)])

video = source / 'Vienna' / 'VID_20210811_100000_a-long-video-filename.mp4'
process = runtime.run([runtime.executable('ffmpeg'), '-nostdin', '-v', 'error', '-y', '-f', 'lavfi',
                       '-i', 'testsrc2=size=176x144:rate=25', '-t', '1', '-an', '-c:v', 'mpeg4', str(video)],
                      capture_output=True, timeout=45)
if process.returncode:
    raise RuntimeError(process.stderr.decode('utf8', errors='replace'))
runtime.run_exif(['-overwrite_original', '-XMP-exif:DateTimeOriginal=2021:08:11 10:00:00',
                  '-GPSLatitude#=48.209', '-GPSLongitude#=16.372', str(video)])

application = Application(folder / 'state', ROOT)
server = make_server(application)
print(json.dumps(dict(url=f'http://127.0.0.1:{server.server_port}/', source=str(source),
                      project=str(folder / 'project'), output=str(ROOT / 'demo/qa'), total=65,
                      same_day=54, unknown=1)), flush=True)
try:
    server.serve_forever()
finally:
    application.close()
    server.server_close()
