"""Video metadata interpretation, shared with the verified video writer."""
import datetime as dt, math, re
from pathlib import Path
from . import video_metadata
EXTENSIONS = {'.mpg','.mpeg','.avi','.mov','.3gp','.3g2','.mp4','.m4v','.mkv','.webm'}

def is_video(item):
    return item.get('mediaType') == 'video' or Path(item.get('name',item.get('path',''))).suffix.lower() in EXTENSIONS

def _capture(meta):
    tags=['ExifIFD:DateTimeOriginal','XMP-exif:DateTimeOriginal','XMP-photoshop:DateCreated',
          'RIFF:DateCreated','QuickTime:CreateDate','XMP-xmp:CreateDate']
    tags += [k for k in meta if k.endswith((':MediaCreateDate',':TrackCreateDate'))]
    for tag in tags:
        value=str(meta.get(tag,''));match=re.match(r'^(\d{4})[:-](\d{2})[:-](\d{2})(?:[ T](\d{2}):(\d{2}):(\d{2}))?',value)
        if not match:continue
        year,month,day,*clock=match.groups()
        try:
            date=dt.date(int(year),int(month),int(day))
            time=dt.time(*map(int,clock)).isoformat() if all(clock) else ''
        except ValueError:continue
        return date.isoformat(),time
    return '',''

def _number(value):
    try:
        result=float(value)
        return result if math.isfinite(result) and result>=0 else None
    except (TypeError,ValueError):return None

def item_from_metadata(path, ident, meta, drive):
    date,clock=_capture(meta)
    gps={k:v for k,v in meta.items() if k.endswith((':GPSLatitude',':GPSLongitude',':GPSLatitudeRef',':GPSLongitudeRef'))}
    # Editable XMP coordinates retain higher precision than old fixed-point
    # 3GP location records and take precedence over immutable camera copies.
    if meta.get('XMP-exif:GPSLatitude') is not None and meta.get('XMP-exif:GPSLongitude') is not None:
        meta={**meta,'Composite:GPSLatitude':meta['XMP-exif:GPSLatitude'],'Composite:GPSLongitude':meta['XMP-exif:GPSLongitude']}
        gps.update({'Composite:GPSLatitude':meta['XMP-exif:GPSLatitude'],'Composite:GPSLongitude':meta['XMP-exif:GPSLongitude']})
    lat=meta.get('Composite:GPSLatitude',meta.get('GPS:GPSLatitude',meta.get('XMP-exif:GPSLatitude')))
    lng=meta.get('Composite:GPSLongitude',meta.get('GPS:GPSLongitude',meta.get('XMP-exif:GPSLongitude')))
    try:
        if not math.isfinite(float(lat)) or not math.isfinite(float(lng)) or abs(float(lat))>90 or abs(float(lng))>180 or (float(lat)==0 and float(lng)==0):gps={}
    except (TypeError,ValueError):gps={}
    city=meta.get('XMP-photoshop:City',meta.get('Keys:LocationName',''))
    country=meta.get('XMP-photoshop:Country','')
    base=dict(date=date,time=clock,city=str(city),country=str(country))
    rel=str(path.relative_to(drive))
    return dict(id=ident,path=str(path),rel=rel,name=path.name,album=str(Path(rel).parent),
                mediaType='video',format=path.suffix[1:].upper(),
                duration=_number(meta.get('QuickTime:Duration',meta.get('RIFF:Duration',meta.get('Composite:Duration',meta.get('VideoProbe:Duration'))))),
                canWriteMetadata=True,metadataWriteMode='sidecar' if video_metadata.mode(path)=='sidecar' else 'embedded',
                metadataWriteReason=('Writes an XMP companion file next to this video. The video bytes are unchanged.' if video_metadata.mode(path)=='sidecar' else 'Writes metadata inside this video, with an original backup and encoded-media verification.'),
                dateSource='Existing video metadata' if date else 'Unknown',recovered=False,
                suggestions=[],suggestionAlbums=[],gps=gps,error=meta.get('ExifTool:Error',''),note='',
                suspicious=date.startswith('2000-'),fileDateClue=meta.get('System:FileModifyDate',''),
                width=meta.get('File:ImageWidth',meta.get('QuickTime:ImageWidth',meta.get('RIFF:ImageWidth',meta.get('MPEG:ImageWidth',meta.get('Track1:ImageWidth'))))),
                height=meta.get('File:ImageHeight',meta.get('QuickTime:ImageHeight',meta.get('RIFF:ImageHeight',meta.get('MPEG:ImageHeight',meta.get('Track1:ImageHeight'))))),
                baseline=base.copy(),**base)




