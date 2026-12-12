from .. import runtime
"""Legacy module docstring (its text is not stored in compiled code and could not be recovered)."""

from pathlib import Path
import contextlib
import collections
import datetime as dt
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
from .photo_access import temporarily_writable
from . import gps_metadata

QUICKTIME = {'.mov', '.mp4', '.m4v', '.3gp', '.3g2'}
FIELDS = ('date', 'time', 'city', 'country', 'latitude', 'longitude')

def mode(path):
    suffix=Path(path).suffix.lower()
    return 'quicktime' if suffix in QUICKTIME else 'avi' if suffix=='.avi' else 'sidecar'

def sidecar_path(path):return Path(str(path)+'.xmp')

def fingerprint(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def packet_snapshot(path):
    executable=runtime.executable('ffprobe')
    if not executable:raise ValueError('FFprobe is required to verify video writes')
    args=[executable,'-v','error','-show_packets','-show_streams','-show_data_hash','sha256',
          '-show_entries','packet=stream_index,pts,dts,duration,size,flags,data_hash:stream=index,codec_name,codec_type,codec_tag_string,width,height,sample_rate,channels,channel_layout,time_base,duration,nb_frames,extradata_hash',
          '-of','json',str(path)]
    proc=subprocess.run(args,capture_output=True,timeout=300)
    if proc.returncode:raise ValueError('Cannot verify the encoded video and audio packets')
    data=json.loads(proc.stdout)
    if not data.get('packets'):raise ValueError('No encoded video/audio packets were found')
    # ffprobe includes stream tags even with explicit field selection. Capture
    # timestamps are editable metadata, not part of the encoded stream proof.
    for stream in data.get('streams',[]):stream.pop('tags',None)
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode('utf8')).hexdigest()

def _sef_footer(data):
    """Validate the directory and any local blocks without following stale pointers."""
    if not 20<=len(data)<=65536 or data[-4:]!=b'SEFT':return False
    length=struct.unpack('<I',data[-8:-4])[0];directory=len(data)-8-length
    if directory<0 or length<12 or data[directory:directory+4]!=b'SEFH':return False
    count=struct.unpack('<I',data[directory+8:directory+12])[0]
    if length!=12+12*count:return False
    blocks=[]
    for index in range(count):
        reserved,kind,offset,size=struct.unpack_from('<HHII',data,directory+12+12*index)
        start=directory-offset
        if 0<=start<directory:blocks.append((start,size,reserved,kind))
    covered=0
    for start,size,reserved,kind in sorted(blocks):
        if start!=covered or size<8 or start+size>directory:return False
        block_reserved,block_kind,name_length=struct.unpack_from('<HHI',data,start)
        if reserved or block_reserved or kind!=block_kind or not 0<name_length<=size-8:return False
        covered=start+size
    return covered==directory

def _quicktime_layout(path):
    """Strict atom bounds, plus a bounded Samsung SEF footer.

    Exported Samsung videos may retain a directory with stale pointers, plus
    some local blocks. Preserve the whole footer; never follow/fix stale pointers.
    """
    total=path.stat().st_size;position=0;seen=set()
    with path.open('rb') as stream:
        while position<total:
            stream.seek(position);header=stream.read(8)
            if len(header)!=8:raise ValueError('Truncated QuickTime atom')
            size,kind=struct.unpack('>I4s',header);header_size=8
            if size==1:
                large=stream.read(8)
                if len(large)!=8:raise ValueError('Truncated QuickTime atom size')
                size=struct.unpack('>Q',large)[0];header_size=16
            elif size==0:size=total-position
            if size<header_size or position+size>total:
                remaining=total-position
                if {b'mdat',b'moov'}<=seen and 20<=remaining<=65536:
                    stream.seek(position);footer=stream.read(remaining)
                    if _sef_footer(footer):
                        yield position,remaining,b'SEFH',0
                        return
                raise ValueError('Invalid QuickTime atom bounds')
            yield position,size,kind,header_size
            seen.add(kind);position+=size

def mdat_snapshot(path):
    result=[]
    with path.open('rb') as stream:
        for position,size,kind,header_size in _quicktime_layout(path):
            if kind in (b'mdat',b'SEFH'):
                stream.seek(position+header_size);digest=hashlib.sha256();remaining=size-header_size
                while remaining:
                    chunk=stream.read(min(1024*1024,remaining))
                    if not chunk:raise ValueError('Truncated video payload')
                    digest.update(chunk);remaining-=len(chunk)
                record=dict(bytes=size-header_size,sha256=digest.hexdigest())
                if kind==b'SEFH':record['type']='SamsungSEFFooter'
                result.append(record)
    if not any('type' not in row for row in result):raise ValueError('No QuickTime media payload found')
    return result

def _write_quicktime(app,path,arguments):
    layout=list(_quicktime_layout(path));footer=None
    if layout and layout[-1][2]==b'SEFH':
        position,size,_,_=layout[-1]
        with path.open('rb') as stream:stream.seek(position);footer=stream.read(size)
        # The verified original backup and journal already exist at this point.
        # ExifTool edits only valid atoms; the index is restored without changes.
        with path.open('r+b') as stream:stream.truncate(position);stream.flush();os.fsync(stream.fileno())
    try:
        return app.run_exif(['-overwrite_original_in_place','-P',*arguments,str(path)])
    finally:
        if footer is not None:
            with path.open('ab') as stream:stream.write(footer);stream.flush();os.fsync(stream.fileno())

def riff_chunks(path):
    size=path.stat().st_size;chunks=[]
    with path.open('rb') as stream:
        header=stream.read(12)
        if len(header)!=12 or header[:4]!=b'RIFF' or header[8:]!=b'AVI ' or struct.unpack('<I',header[4:8])[0]+8!=size:
            raise ValueError('This AVI layout cannot be edited safely')
        position=12
        while position<size:
            stream.seek(position);header=stream.read(8)
            if len(header)!=8:raise ValueError('Truncated AVI chunk')
            kind,length=struct.unpack('<4sI',header);end=position+8+length+(length%2)
            if end>size:raise ValueError('Invalid AVI chunk bounds')
            chunks.append((position,kind,length))
            if kind==b'LIST' and stream.read(4)==b'INFO':
                child=position+12
                while child<position+8+length:
                    stream.seek(child);entry=stream.read(8)
                    if len(entry)!=8:raise ValueError('Truncated AVI INFO chunk')
                    tag,count=struct.unpack('<4sI',entry);next_child=child+8+count+count%2
                    if next_child>position+8+length:raise ValueError('Invalid AVI INFO entry')
                    if tag==b'ICRD':chunks.append((child,tag,count))
                    child=next_child
            position=end
    return chunks

def _range_digest(path, limit, omitted):
    digest=hashlib.sha256();position=0
    with path.open('rb') as stream:
        for start,end in sorted(omitted)+[(limit,limit)]:
            if start<position or end>limit:raise ValueError('Overlapping AVI metadata regions')
            remaining=start-position
            while remaining:
                chunk=stream.read(min(1024*1024,remaining))
                if not chunk:raise ValueError('Truncated protected AVI bytes')
                digest.update(chunk);remaining-=len(chunk)
            stream.seek(end);position=end
    return digest.hexdigest()

def _args(values, changed, prior, quicktime):
    args=[];expected={}
    def set_value(tag,value):
        args.append('-'+tag+'='+('' if value is None else str(value)));expected[tag.rstrip('#')]=value
    if changed.intersection(('date','time')):
        full=values['date'].replace('-',':')+' '+values['time'] if values['date'] and values['time'] else None
        set_value('XMP-exif:DateTimeOriginal',full)
        set_value('XMP-photoshop:DateCreated',full or (values['date'].replace('-',':') if values['date'] else None))
        if 'XMP-xmp:CreateDate' in prior:set_value('XMP-xmp:CreateDate',full)
        if quicktime:
            set_value('QuickTime:CreateDate',full)
            # Integer QuickTime timestamps cannot express a date without a time.
            # Such a date stays in XMP; the integer fields are cleared to zero.
            for tag in prior:
                if tag.endswith((':TrackCreateDate',':MediaCreateDate')):set_value(tag,full)
            for tag in ('Keys:CreationDate','UserData:DateTimeOriginal','UserData:ContentCreateDate'):
                if tag in prior:set_value(tag,full)
    if 'city' in changed:
        set_value('XMP-photoshop:City',values['city'] or None)
        if quicktime and 'Keys:LocationName' in prior:set_value('Keys:LocationName',values['city'] or None)
    if 'country' in changed:set_value('XMP-photoshop:Country',values['country'] or None)
    if changed.intersection(('latitude','longitude')):
        set_value('XMP-exif:GPSLatitude#',float(values['latitude']) if values['latitude'] else None)
        set_value('XMP-exif:GPSLongitude#',float(values['longitude']) if values['longitude'] else None)
        if quicktime:
            coordinates=(values['latitude']+' '+values['longitude']) if values['latitude'] else None
            set_value('Keys:GPSCoordinates',coordinates)
            for tag in ('UserData:GPSCoordinates','ItemList:GPSCoordinates'):
                if tag in prior:set_value(tag,coordinates)
            if 'UserData:LocationInformation' in prior:
                location=str(prior['UserData:LocationInformation'])
                if coordinates:
                    location,nlat=re.subn(r' Lat=[-+\d.]+',' Lat='+values['latitude'],location)
                    location,nlon=re.subn(r' Lon=[-+\d.]+',' Lon='+values['longitude'],location)
                    if nlat!=1 or nlon!=1:raise ValueError('Cannot safely update the existing 3GP location record')
                    set_value('UserData:LocationInformation',location)
                else:set_value('UserData:LocationInformation',None)
    return args,expected

def _edit_packet(app, existing, arguments):
    work=app.APP/'work';work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as folder:
        path=Path(folder)/'metadata.xmp'
        if existing:path.write_bytes(existing)
        proc=app.run_exif(['-overwrite_original',*arguments,str(path)])
        if proc.returncode or not path.exists():raise ValueError('Could not write the video XMP metadata: '+proc.stderr.decode('utf8',errors='replace')[-400:])
        packet=path.read_bytes()
        # A second independent extraction validates the generated packet.
        app.exif_read(path)
        return packet

def _avi_packet(path,chunks):
    packets=[c for c in chunks if c[1] in (b'_PMX',b'XMP ',b'XMP\0')]
    if len(packets)>1:raise ValueError('Multiple AVI XMP packets need manual reconciliation')
    if not packets:return b'',[]
    start,kind,size=packets[0]
    with path.open('rb') as stream:stream.seek(start+8);packet=stream.read(size)
    return packet,packets

def _write_avi(app,path,values,changed,arguments):
    chunks=riff_chunks(path);existing,packets=_avi_packet(path,chunks)
    packet=_edit_packet(app,existing,arguments)
    old_size=path.stat().st_size;mutable=[(4,8)]
    mutable += [(start,start+8+size+size%2) for start,kind,size in packets]
    dates=[c for c in chunks if c[1]==b'ICRD'] if changed.intersection(('date','time')) else []
    mutable += [(start,start+8+size+size%2) for start,kind,size in dates]
    protected=_range_digest(path,old_size,mutable)
    additions=b'_PMX'+struct.pack('<I',len(packet))+packet+(b'\0' if len(packet)%2 else b'')
    if changed.intersection(('date','time')) and values['date']:
        value=(values['date']+('T'+values['time'] if values['time'] else '')).encode('ascii')+b'\0'
        child=b'ICRD'+struct.pack('<I',len(value))+value+(b'\0' if len(value)%2 else b'')
        payload=b'INFO'+child;additions+=b'LIST'+struct.pack('<I',len(payload))+payload
    if old_size+len(additions)-8>=2**32:raise ValueError('AVI is too large for its RIFF size field')
    with path.open('r+b') as stream:
        # Turning replaced metadata into padding keeps every original movie and
        # index offset fixed. The replacement metadata is appended to RIFF.
        for start,kind,size in packets+dates:
            stream.seek(start);stream.write(b'JUNK');stream.seek(start+8);stream.write(b'\0'*size)
        stream.seek(0,2);stream.write(additions);stream.seek(4);stream.write(struct.pack('<I',old_size+len(additions)-8));stream.flush();os.fsync(stream.fileno())
    if _range_digest(path,old_size,mutable)!=protected:raise ValueError('Unrelated AVI bytes changed')
    return dict(protectedBytes=old_size,protectedSha256=protected,omitted=mutable)

def _verify_tags(meta,expected,quicktime):
    for tag,value in expected.items():
        actual=meta.get(tag)
        if value is None:
            if actual not in (None,'','0000:00:00 00:00:00'):raise ValueError('Video metadata deletion was not verified: '+tag)
        elif tag.endswith('LocationInformation'):
            expected_text=str(value);actual_text=str(actual)
            normalized=lambda text:re.sub(r' (Lat|Lon)=[-+\d.]+',r' \1=<coordinate>',text)
            if normalized(expected_text)!=normalized(actual_text):raise ValueError('Other 3GP location details changed')
            for coordinate in ('Lat','Lon'):
                wanted=re.search(' '+coordinate+r'=([-+\d.]+)',expected_text)
                found=re.search(' '+coordinate+r'=([-+\d.]+)',actual_text)
                if not wanted or not found or abs(float(wanted[1])-float(found[1]))>2e-5:raise ValueError('3GP native location read-back mismatch')
        elif tag.endswith('GPSCoordinates'):
            try:pair=[float(v) for v in str(actual).split()[:2]]
            except ValueError:pair=[]
            wanted=[float(v) for v in str(value).split()]
            if len(pair)!=2 or any(not math.isclose(a,b,abs_tol=1e-7,rel_tol=0) for a,b in zip(pair,wanted)):raise ValueError('Video coordinate read-back mismatch: '+tag)
        elif not gps_metadata.matches(actual,value):raise ValueError('Video metadata read-back mismatch: '+tag)

def _media_handlers(app,path):
    proc=app.run_exif(['-j','-G1:4','-s','-n','-a','-HandlerType',str(path)])
    if proc.returncode:raise ValueError('Cannot verify QuickTime media handlers')
    row=json.loads(proc.stdout)[0]
    return collections.Counter(str(value) for key,value in row.items()
                               if key.endswith(':HandlerType') and str(value) not in ('mdta','mdir'))

def apply_one(app,ident,review):
    item=app.LIBRARY[ident];path=Path(item['path']).resolve()
    if not path.is_relative_to(app.DRIVE) or path.is_relative_to(app.RECOVERY) or not path.is_file():raise ValueError('Video is no longer in its original location')
    storage=mode(path);companion=sidecar_path(path)
    if companion.is_symlink():raise ValueError('Video metadata companion must not be a symbolic link')
    base={**{k:item[k] for k in ('date','time','city','country')},**gps_metadata.coordinates(item)}
    values={**base,**{k:v for k,v in json.loads(review['changes']).items() if k in base}}
    previous={**base,**(json.loads(review['applied_values']) if review['applied_values'] else item['baseline'])}
    changed={k for k in values if values[k]!=previous.get(k,'')}
    if not changed:return dict(id=ident,backup=None,changed=False,values=values)
    before=app.exif_read(path)
    before_sidecar=app.exif_read(companion) if storage=='sidecar' and companion.exists() else {}
    prior={**before,**before_sidecar};arguments,expected=_args(values,changed,prior,storage=='quicktime')
    if not arguments:return dict(id=ident,backup=None,changed=False,values=values)
    packets=packet_snapshot(path) if storage!='sidecar' else None
    payload=mdat_snapshot(path) if storage=='quicktime' else None
    handlers=_media_handlers(app,path) if storage=='quicktime' else None
    if storage=='avi':riff_chunks(path)
    stat=path.stat();stamp=dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(4)
    backup=app.APP/'originals'/stamp/path.relative_to(app.DRIVE)
    backup.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,backup)
    digest=fingerprint(backup)
    if digest != item.get('expected_sha', digest):
        raise ValueError('Source changed while creating its backup; no metadata was written')
    record=dict(id=ident,path=str(path),backup=str(backup),sha256=digest,values=values,status='backed_up',timestamp=app.now(),
                mediaType='video',videoMetadataStorage=storage,originalReadOnly=not bool(stat.st_mode&0o200))
    sidecar_stat=None
    if storage=='sidecar':
        sidecar_stat=companion.stat() if companion.exists() else None
        record['sidecar']=dict(path=str(companion),existed=companion.exists(),backup=None)
        if companion.exists():
            sidecar_backup=Path(str(backup)+'.xmp');shutil.copy2(companion,sidecar_backup)
            record['sidecar'].update(backup=str(sidecar_backup),sha256=fingerprint(sidecar_backup))
    journal=app.APP/'apply_journal.jsonl'
    def log():
        with journal.open('a',encoding='utf8') as stream:
            stream.write(json.dumps(record,ensure_ascii=False)+'\n');stream.flush();os.fsync(stream.fileno())
    log()
    try:
        if storage=='quicktime':
            with temporarily_writable(path,stat.st_mode):proc=_write_quicktime(app,path,arguments)
            if proc.returncode:raise ValueError(proc.stderr.decode('utf8',errors='replace')[-600:])
        elif storage=='avi':
            with temporarily_writable(path,stat.st_mode):record['aviPreservation']=_write_avi(app,path,values,changed,arguments)
        else:
            packet=_edit_packet(app,companion.read_bytes() if companion.exists() else b'',arguments)
            temporary=companion.with_name(companion.name+'.'+secrets.token_hex(4)+'.tmp')
            try:
                temporary.write_bytes(packet)
                if companion.exists():
                    with temporarily_writable(companion):os.replace(temporary,companion)
                else:os.replace(temporary,companion)
            finally:temporary.unlink(missing_ok=True)
        after=app.exif_read(companion if storage=='sidecar' else path)
        if storage=='quicktime' and _media_handlers(app,path)!=handlers:raise ValueError('QuickTime media handler verification failed')
        _verify_tags(after,expected,storage=='quicktime')
        if storage=='avi' and changed.intersection(('date','time')):
            native_date,native_time=app.video_support._capture({'RIFF:DateCreated':after.get('RIFF:DateCreated','')})
            if (native_date,native_time)!=(values['date'],values['time']):raise ValueError('AVI native capture date read-back mismatch')
        if storage=='sidecar':
            if fingerprint(path)!=digest:raise ValueError('The video changed during its companion metadata write')
        else:
            if packet_snapshot(path)!=packets:raise ValueError('Encoded audio/video packet verification failed')
            if storage=='quicktime' and mdat_snapshot(path)!=payload:raise ValueError('Video media payload verification failed')
        # Check every pre-existing non-target metadata field, including unknown
        # camera data and captions. Only explicitly edited values may differ.
        allowed=set(expected)|{'System:FileSize','System:FileModifyDate','System:FileAccessDate','System:FileInodeChangeDate','System:FileCreateDate',
            'XMP-x:XMPToolkit','QuickTime:MediaDataOffset','RIFF:RIFFSize'}
        compare=before_sidecar if storage=='sidecar' else before
        for tag,value in compare.items():
            if tag in allowed or tag.startswith(('ExifTool:','Composite:')):continue
            if storage=='quicktime' and tag.endswith(':HandlerType'):continue
            if storage=='avi' and changed.intersection(('date','time')) and tag=='RIFF:DateCreated':continue
            if after.get(tag)!=value:raise ValueError('Unrelated video metadata changed: '+tag)
        # Confirm the effective capture date and coordinates from the file that
        # the catalog will actually read. This also catches stale native GPS.
        effective=app.video_support.item_from_metadata(path,ident,{**before,**after} if storage=='sidecar' else after,app.DRIVE)
        actual={**{k:effective[k] for k in ('date','time','city','country')},**gps_metadata.coordinates(effective)}
        for field in changed:
            if field in ('latitude','longitude'):
                if not values[field]:
                    if actual[field]:raise ValueError('Existing camera GPS cannot be removed safely from this video')
                elif not gps_metadata.matches(actual[field],float(values[field])):raise ValueError('Effective video GPS read-back mismatch')
            elif actual[field]!=values[field]:raise ValueError('Effective video metadata read-back mismatch: '+field)
        if storage!='sidecar':
            with temporarily_writable(path,stat.st_mode):os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        if storage=='sidecar':record['sidecar']['afterSha256']=fingerprint(companion)
        record.update(status='applied',verifiedEncodedMediaIdentical=True,verifiedPacketSha256=packets,
                      verifiedMediaPayloads=payload,afterSha256=fingerprint(path));log()
        return dict(id=ident,backup=str(backup),changed=True,values=values,metadataStorage=storage,
                    sidecar=str(companion) if storage=='sidecar' else None)
    except Exception as original_error:
        try:
            if storage!='sidecar' and fingerprint(path)!=digest:
                with temporarily_writable(path,stat.st_mode):shutil.copyfile(backup,path);shutil.copystat(backup,path)
            if storage!='sidecar':
                with temporarily_writable(path,stat.st_mode):os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
            if storage=='sidecar':
                if record['sidecar']['existed']:
                    with temporarily_writable(companion):shutil.copyfile(record['sidecar']['backup'],companion)
                    if sidecar_stat:os.chmod(companion,sidecar_stat.st_mode)
                    if fingerprint(companion)!=record['sidecar']['sha256']:raise ValueError('Companion rollback hash mismatch')
                else:companion.unlink(missing_ok=True)
            if storage!='sidecar' and fingerprint(path)!=digest:raise ValueError('Video rollback hash mismatch')
            record.update(status='rolled_back',error=str(original_error));log()
        except Exception as rollback_error:
            record.update(status='rollback_failed',error=str(original_error),rollbackError=str(rollback_error));log()
            raise RuntimeError('Video metadata write failed and needs recovery. Backup: '+str(backup)) from original_error
        raise
