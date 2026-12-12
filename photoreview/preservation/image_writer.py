"""Image preservation and verified writes, extracted without legacy startup code."""
import collections, datetime as dt, hashlib, io, json, os, re, secrets, shutil
from pathlib import Path
from PIL import Image, ImageOps
from . import gps_metadata, sanyo_metadata, pentax_metadata, video_metadata, maker_notes, gif_metadata
from .photo_access import temporarily_writable
from ..runtime import run_exif, exif_read
def pixel_hash(p):
    with Image.open(p) as im:
        im.load()
        h = hashlib.sha256(repr((im.size,im.mode)).encode())
        h.update(im.tobytes()); h.update(im.info.get('icc_profile', b''))
        return h.hexdigest()

def image_content_snapshot(p):
    try:
        return dict(mode='pixels',sha256=pixel_hash(p))
    except OSError as exc:
        # Preserve every encoded byte of an already truncated JPEG. Never ask
        # Pillow to synthesize missing pixels or enable permissive decoding.
        if not re.fullmatch(r'image file is truncated \(\d+ bytes not processed\)',str(exc)):
            raise
        with Image.open(p) as image:
            if image.format!='JPEG':raise
        return dict(mode='preserved-truncated-jpeg',
                    sha256=jpeg_preservation_hash(p,require_mpf=False))

def jpeg_preservation_hash(p, *, require_mpf=True):
    """Preserve malformed MPF tables and all encoded/trailing JPEG data verbatim.

    Only EXIF and XMP APP1 blocks may change. All other header segments and
    everything from the first scan onwards (including any appended data) are
    hashed. This does not assert that a missing MPF image exists or repair it.
    """
    data=p.read_bytes()
    if data[:2]!=b'\xff\xd8':raise ValueError('Malformed MPF can only be preserved in a JPEG')
    digest=hashlib.sha256(data[:2]);offset=2;has_mpf=False
    while offset<len(data):
        start=offset
        if data[offset]!=255:break
        while offset<len(data) and data[offset]==255:offset+=1
        if offset>=len(data):break
        marker=data[offset];offset+=1
        if marker in (0,1,216,217) or 208<=marker<=215:break
        if offset+2>len(data):break
        length=int.from_bytes(data[offset:offset+2],'big')
        if length<2 or offset+length>len(data):break
        payload=data[offset+2:offset+length]
        if marker==218:
            if require_mpf and not has_mpf:break
            digest.update(data[start:]);return digest.hexdigest()
        if marker==226 and payload.startswith(b'MPF\x00'):has_mpf=True
        editable=marker==225 and payload.startswith((b'Exif\x00\x00',b'http://ns.adobe.com/xap/1.0/\x00',b'http://ns.adobe.com/xmp/extension/\x00'))
        if not editable:digest.update(data[start:offset+length])
        offset+=length
    raise ValueError('Cannot verify JPEG content for malformed image records')

def embedded_image_hashes(p,metadata):
    """Verify MPF payloads by content, independent of their relocatable offsets."""
    result={};size=p.stat().st_size;preserved_jpeg=None
    with p.open('rb') as stream:
        for tag,start in metadata.items():
            match=re.fullmatch(r'(MPImage[1-9]\d*):MPImageStart',tag)
            if not match:continue
            group=match.group(1)
            if start==0:continue # The primary image is checked through decoded pixels.
            length=metadata.get(group+':MPImageLength')
            if type(start) is not int or type(length) is not int or start<0 or length<=0:
                raise ValueError('Invalid embedded image bounds: '+group)
            if start+length>size:
                # Pre-existing, out-of-file MPF pointers do not describe a
                # verifiable image. Preserve the entire encoded JPEG and MPF
                # table instead; don't silently discard the malformed record.
                if preserved_jpeg is None:preserved_jpeg=jpeg_preservation_hash(p)
                # This pointer already describes a missing/incomplete image.
                # Its absolute position and distance from EOF change when APP1
                # metadata is resized. The hash preserves the raw MPF table,
                # every non-editable header, and all scan/trailing bytes instead.
                result[group]=dict(mode='preserved-malformed-mpf',length=length,sha256=preserved_jpeg)
                continue
            stream.seek(start);digest=hashlib.sha256();remaining=length
            while remaining:
                chunk=stream.read(min(1024*1024,remaining))
                if not chunk:raise ValueError('Truncated embedded image: '+group)
                digest.update(chunk);remaining-=len(chunk)
            result[group]=dict(length=length,sha256=digest.hexdigest())
    return result

def thumbnail_hash(p,metadata):
    if 'IFD1:ThumbnailOffset' not in metadata:return None
    proc=run_exif(['-b','-IFD1:ThumbnailImage',str(p)])
    length=metadata.get('IFD1:ThumbnailLength')
    # Some stitched panoramas retain an IFD1 pointer with a zero-byte thumbnail.
    # Verify that absence explicitly; the unused pointer may relocate on write.
    if proc.returncode or (not proc.stdout and not (type(length) is int and length==0)):
        raise ValueError('Cannot verify embedded EXIF thumbnail')
    if length is not None and (type(length) is not int or length<0 or len(proc.stdout)!=length):
        raise ValueError('Cannot verify embedded EXIF thumbnail length')
    return (len(proc.stdout),hashlib.sha256(proc.stdout).hexdigest())

def thumbnail_crosses_exif_segment(p,metadata,length):
    """ExifTool can truncate a camera thumbnail at the EXIF segment boundary."""
    with p.open('rb') as stream:
        if stream.read(2)!=bytes.fromhex('ffd8'):return False
        while stream.read(1)==b'\xff':
            marker=stream.read(1)
            while marker==b'\xff':marker=stream.read(1)
            if marker in (b'',b'\xda',b'\xd9'):break
            size=int.from_bytes(stream.read(2),'big')
            if size<2:break
            end=stream.tell()+size-2
            if marker==b'\xe1' and size>=8 and stream.read(6)==b'Exif\0\0':
                start=metadata['IFD1:ThumbnailOffset']
                return type(start) is int and stream.tell()<=start<end<start+length
            stream.seek(end)
    return False

def misplaced_pentax_preview(p,metadata):
    """Find one complete matching JPEG inside a Pentax AOC MakerNote."""
    with p.open('rb') as stream:
        if stream.read(4)!=bytes.fromhex('ffd8ffe1'):return
        length=int.from_bytes(stream.read(2),'big')
        if length<8:return
        segment=stream.read(length-2)
    if not segment.startswith(b'Exif\0\0'):return
    with Image.open(p) as image:
        note=image.getexif().get_ifd(34665).get(37500)
    if not isinstance(note,bytes) or not note.startswith(b'AOC\0MM') or segment.count(note)!=1:return
    entries=int.from_bytes(note[6:8],'big')
    directory_end=8+12*entries
    if directory_end>len(note):return
    # Check the typed PreviewImageStart entry and its TIFF-relative value
    # against ExifTool's independently resolved absolute file offset.
    slots=[i+8 for i in range(8,directory_end,12)
           if note[i:i+8]==bytes.fromhex('0004000400000001')]
    if len(slots)!=1:return
    slot=slots[0]
    tiff_base=12
    if int.from_bytes(note[slot:slot+4],'big')+tiff_base!=metadata['Pentax:PreviewImageStart']:return
    signature=bytes.fromhex('ffd8ff')
    if note.count(signature)!=1:return
    start=note.index(signature)
    size=metadata['Pentax:PreviewImageLength']
    preview=note[start:start+size]
    if start<directory_end or len(preview)!=size or not preview.endswith(bytes.fromhex('ffd9')):return
    with Image.open(io.BytesIO(preview)) as image:
        image.load()
        if '%d %d'%image.size!=metadata.get('Pentax:PreviewImageSize'):return
    note_offset=6+segment.index(note)
    return note_offset+slot,(note_offset+start-tiff_base).to_bytes(4,'big'),preview

def malformed_other_image_repair(p, start, length):
    """Locate a bogus ExifIFD:OtherImageLength (0x0202) that extends past EXIF APP1."""
    if type(start) is not int or start < 0 or type(length) is not int or length <= 0:
        return None
    data = p.read_bytes()
    if data[:2] != b'\xff\xd8' or data[start:start + 2] == b'\xff\xd8':
        return None
    pos = 2; tiff_base = app1_end = None
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker in (0xDA, 0xD9): break
        seg_len = int.from_bytes(data[pos + 2:pos + 4], 'big')
        if seg_len < 2: break
        end = pos + 2 + seg_len
        if marker == 0xE1 and data[pos + 4:pos + 10] == b'Exif\x00\x00':
            tiff_base = pos + 10; app1_end = end; break
        pos = end
    if tiff_base is None or start + length <= app1_end:
        return None
    endian = '<' if data[tiff_base:tiff_base + 4] == b'II*\x00' else '>' if data[tiff_base:tiff_base + 4] == b'MM\x00*' else None
    if endian is None: return None
    ifd0 = tiff_base + int.from_bytes(data[tiff_base + 4:tiff_base + 8], 'little' if endian == '<' else 'big')
    if ifd0 + 2 > app1_end: return None
    byte_order = 'little' if endian == '<' else 'big'
    n0 = int.from_bytes(data[ifd0:ifd0 + 2], byte_order)
    exif_ifd = None
    for i in range(n0):
        off = ifd0 + 2 + 12 * i
        if off + 12 > app1_end: break
        if int.from_bytes(data[off:off + 2], byte_order) == 0x8769 and int.from_bytes(data[off + 2:off + 4], byte_order) == 4 and int.from_bytes(data[off + 4:off + 8], byte_order) == 1:
            exif_ifd = tiff_base + int.from_bytes(data[off + 8:off + 12], byte_order)
            break
    if exif_ifd is None or exif_ifd + 2 > app1_end: return None
    n_ex = int.from_bytes(data[exif_ifd:exif_ifd + 2], byte_order)
    slot_0201 = slot_0202 = None
    for i in range(n_ex):
        off = exif_ifd + 2 + 12 * i
        if off + 12 > app1_end: break
        tag = int.from_bytes(data[off:off + 2], byte_order)
        typ = int.from_bytes(data[off + 2:off + 4], byte_order)
        cnt = int.from_bytes(data[off + 4:off + 8], byte_order)
        val = int.from_bytes(data[off + 8:off + 12], byte_order)
        if tag == 0x0201 and typ == 4 and cnt == 1: slot_0201 = val
        elif tag == 0x0202 and typ == 4 and cnt == 1: slot_0202 = (off + 8, val)
    if slot_0201 is None or slot_0202 is None or tiff_base + slot_0201 != start or slot_0202[1] != length:
        return None
    return (slot_0202[0], b'\x00\x00\x00\x00')


def jpeg_scan_hash(p):
    """Hash everything from the first JPEG scan (SOS) onwards."""
    data = p.read_bytes()
    if data[:2] != b'\xff\xd8': raise ValueError('JPEG scan hash requires a JPEG')
    offset = 2
    while offset < len(data):
        if data[offset] != 0xFF: break
        while offset < len(data) and data[offset] == 0xFF: offset += 1
        if offset >= len(data): break
        marker = data[offset]; offset += 1
        if marker == 0xDA: return hashlib.sha256(data[offset - 2:]).hexdigest()
        if marker in (0x00, 0x01, 0xD8, 0xD9) or 0xD0 <= marker <= 0xD7: break
        if offset + 2 > len(data): break
        length = int.from_bytes(data[offset:offset + 2], 'big')
        if length < 2 or offset + length > len(data): break
        offset += length
    raise ValueError('Cannot locate JPEG scan data')


def other_image_hash(p, metadata, repairs=None):
    if 'ExifIFD:OtherImageStart' not in metadata: return None
    length = metadata.get('ExifIFD:OtherImageLength')
    if type(length) is not int or length < 0: raise ValueError('Invalid ExifIFD:OtherImageLength')
    proc = run_exif(['-b', '-ExifIFD:OtherImage', str(p)])
    if length == 0:
        if proc.returncode or proc.stdout: raise ValueError('Cannot verify empty ExifIFD:OtherImage')
        return dict(mode='empty', length=0, sha256=hashlib.sha256(b'').hexdigest())
    if not proc.returncode and len(proc.stdout) == length:
        return dict(mode='image', length=length, sha256=hashlib.sha256(proc.stdout).hexdigest())
    if repairs is not None and not proc.stdout:
        repair = malformed_other_image_repair(p, metadata['ExifIFD:OtherImageStart'], length)
        if repair:
            repairs.append(repair)
            return dict(mode='malformed-absent', length=length, sha256=jpeg_scan_hash(p))
    raise ValueError('Cannot verify ExifIFD:OtherImage')


def preview_image_hashes(p,metadata,repairs=None):
    result={}
    for tag in metadata:
        match=re.fullmatch(r'([^:]+):PreviewImageStart',tag)
        if not match:continue
        group=match.group(1);length=metadata.get(group+':PreviewImageLength')
        if type(length) is not int or length<0:raise ValueError('Invalid embedded preview length: '+group)
        proc=run_exif(['-b','-'+group+':PreviewImage',str(p)])
        size=p.stat().st_size
        start=metadata[tag]
        # Some Olympus MakerNotes still describe a full preview after it was
        # truncated or removed. ExifTool may normalize the stale pointer
        # to EOF. Preserve all scan/trailing bytes and reject partial JPEGs.
        if (group=='Olympus' and not proc.returncode and not proc.stdout and
                type(start) is int and start>=0 and length>0 and start+length>size):
            with p.open('rb') as stream:
                stream.seek(start)
                if stream.read(2)==b'\xff\xd8':raise ValueError('Truncated embedded Olympus JPEG preview')
            result[group]=dict(mode='incomplete',length=length,
                               sha256=jpeg_preservation_hash(p,require_mpf=False))
            continue
        if (repairs is not None and group=='Pentax' and not proc.returncode and not proc.stdout
                and b'PreviewImage is not a valid JPEG image' in proc.stderr):
            repair=misplaced_pentax_preview(p,metadata)
            if repair:
                offset,pointer,preview=repair
                repairs.append((offset,pointer))
                result[group]=dict(length=length,sha256=hashlib.sha256(preview).hexdigest())
                continue
        if (group=='Pentax' and not proc.returncode and not proc.stdout and
                (b'PreviewImage is not a valid JPEG image' in proc.stderr or
                 b'Error reading PreviewImage' in proc.stderr)):
            missing=pentax_metadata.missing_preview_snapshot(p,metadata,run_exif,jpeg_preservation_hash)
            if missing is not None:
                result[group]=missing
                continue
        if proc.returncode or len(proc.stdout)!=length:raise ValueError('Cannot verify embedded preview image: '+group)
        result[group]=dict(length=length,sha256=hashlib.sha256(proc.stdout).hexdigest())
    return result

def metadata_args(values, prior):
    args=[]; expected={}
    # Date-only records have no fabricated midnight. They use date-only XMP.
    if values['date'] and values['time']:
        value=values['date'].replace('-',':')+' '+values['time']
        expected={'ExifIFD:DateTimeOriginal':value,'XMP-exif:DateTimeOriginal':value}
        args += ['-ExifIFD:DateTimeOriginal='+value,'-XMP-exif:DateTimeOriginal='+value]
        if prior.get('XMP-photoshop:DateCreated'):
            args += ['-XMP-photoshop:DateCreated='+value]
            expected['XMP-photoshop:DateCreated']=value
    elif values['date']:
        args += ['-ExifIFD:DateTimeOriginal=','-XMP-exif:DateTimeOriginal=','-XMP-photoshop:DateCreated='+values['date']]
        expected={'ExifIFD:DateTimeOriginal':None,'XMP-exif:DateTimeOriginal':None,'XMP-photoshop:DateCreated':values['date'].replace('-',':')}
    else:
        args += ['-ExifIFD:DateTimeOriginal=','-XMP-exif:DateTimeOriginal=','-XMP-photoshop:DateCreated=']
        expected={'ExifIFD:DateTimeOriginal':None,'XMP-exif:DateTimeOriginal':None,'XMP-photoshop:DateCreated':None}
    for field,tags in [('city',['XMP-photoshop:City','IPTC:City']),('country',['XMP-photoshop:Country','IPTC:Country-PrimaryLocationName'])]:
        for tag in tags:
            args.append('-'+tag+'='+values[field]);expected[tag]=values[field] or None
    gps_args,gps_expected=gps_metadata.arguments(values)
    args+=gps_args;expected.update(gps_expected)
    # GPS changes require an explicit coordinate edit; other metadata is retained.
    return args, expected

def apply_one(ident, review):
    if video_support.is_video(LIBRARY[ident]):return video_metadata.apply_one(file_context(),ident,review)
    item=LIBRARY[ident]; p=Path(item['path']).resolve()
    if p.suffix.lower()=='.gif':return gif_metadata.apply_one(file_context(),ident,review)
    if not p.is_relative_to(DRIVE) or p.is_relative_to(RECOVERY) or not p.exists():
        raise ValueError('Photo is no longer in its original location')
    base={**{k:item[k] for k in ['date','time','city','country']},**gps_metadata.coordinates(item)}
    values={**base,**{k:v for k,v in json.loads(review['changes']).items() if k in base}}
    previous={**base,**(json.loads(review['applied_values']) if review['applied_values'] else item['baseline'])}
    if values == previous:
        return {'id':ident,'backup':None,'changed':False,'values':values}
    if item['error']:
        raise ValueError('Unreadable/empty images cannot be edited safely')
    if p.suffix.lower() not in ('.jpg','.jpeg','.png','.tif','.tiff','.webp'):
        raise ValueError('This format remains review-only; export its confirmed metadata instead')
    before=exif_read(p); maker_repair=maker_notes.prepare(p,before)
    if maker_repair is not None:before=maker_repair['metadata']
    pixels=image_content_snapshot(p); embedded=embedded_image_hashes(p,before); thumbnail=thumbnail_hash(p,before); preview_repairs=[]; previews=preview_image_hashes(p,before,preview_repairs); other_image=other_image_hash(p,before,preview_repairs); stat=p.stat()
    sanyo_repair=sanyo_metadata.repair_snapshot(p,before)
    stamp=dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(3)
    backup=APP/'originals'/stamp/p.relative_to(DRIVE)
    backup.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,backup)
    digest=hashlib.sha256(backup.read_bytes()).hexdigest()
    if digest != item.get('expected_sha', digest):
        raise ValueError('Source changed while creating its backup; no metadata was written')
    args,expected=metadata_args(values,before)
    # Only write fields the reviewer actually changed; preserve unrelated metadata representations.
    changed_fields={k for k in values if values[k] != previous.get(k,'')}
    prefixes=[]
    if 'date' in changed_fields or 'time' in changed_fields:prefixes+=['ExifIFD:DateTimeOriginal','XMP-exif:DateTimeOriginal','XMP-photoshop:DateCreated']
    if 'city' in changed_fields:prefixes+=['XMP-photoshop:City','IPTC:City']
    if 'country' in changed_fields:prefixes+=['XMP-photoshop:Country','IPTC:Country-PrimaryLocationName']
    if changed_fields.intersection(gps_metadata.FIELDS):prefixes+=list(gps_metadata.TAGS)
    args=[a for a in args if a[1:].split('=',1)[0].rstrip('#') in prefixes]
    expected={k:v for k,v in expected.items() if k in prefixes}
    if p.suffix.lower() not in ('.jpg','.jpeg','.tif','.tiff'):
        args=[a for a in args if not a.startswith('-IPTC:')]
        expected={k:v for k,v in expected.items() if not k.startswith('IPTC:')}
    # ExifTool may drop a now-empty ExifIFD and its default structural tags.
    # Retain those existing values when the capture timestamp is removed.
    retain=[]
    if changed_fields.intersection(gps_metadata.FIELDS) and not values['latitude'] and 'GPS:GPSVersionID' in before:
        version=before['GPS:GPSVersionID']
        if isinstance(version,list):version=' '.join(map(str,version))
        retain.append('-GPS:GPSVersionID='+str(version))
    if ('date' in changed_fields or 'time' in changed_fields) and not values['time']:
        for tag in ['ExifIFD:ExifVersion','ExifIFD:FlashpixVersion','ExifIFD:ColorSpace','ExifIFD:ComponentsConfiguration']:
            if tag in before:
                v=before[tag]
                if isinstance(v,list):v=' '.join(map(str,v))
                retain.append('-'+tag+'='+str(v))
    journal=APP/'apply_journal.jsonl'
    record=dict(id=ident,path=str(p),backup=str(backup),sha256=digest,values=values,status='backed_up',timestamp=now(),originalReadOnly=not bool(stat.st_mode&0o200))
    def log():
        with journal.open('a',encoding='utf-8') as f:
            f.write(json.dumps(record,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
    log()
    write_attempted=False
    try:
        iptc_options=['-tagsFromFile','@','-IPTC:all','-IPTC:CodedCharacterSet=UTF8'] if any(a.startswith('-IPTC:') for a in args) else []
        if thumbnail and thumbnail[0] and thumbnail_crosses_exif_segment(p,before,thumbnail[0]):
            retain+=['-tagsFromFile',str(backup),'-IFD1:ThumbnailImage']
        with temporarily_writable(p,stat.st_mode):
            try:
                with p.open('r+b'):pass
            except PermissionError as exc:
                raise PermissionError('Cannot write this photo. Close other programs using it and check file access: '+str(p)) from exc
            write_attempted=True
            if preview_repairs:
                with p.open('r+b') as stream:
                    for offset,pointer in preview_repairs:
                        stream.seek(offset)
                        stream.write(pointer)
            proc=run_exif(['-overwrite_original_in_place','-P',*([maker_repair['flag']] if maker_repair is not None else []),*(['-m'] if sanyo_repair is not None else []),*iptc_options,*retain,*args,str(p)])
        if proc.returncode:raise ValueError(proc.stderr.decode('utf-8',errors='replace')[-800:])
        after=exif_read(p)
        if maker_repair is not None:maker_notes.verify(p,maker_repair)
        if sanyo_repair is not None:sanyo_metadata.verify_repair(p,sanyo_repair)
        if image_content_snapshot(p)!=pixels:raise ValueError('Image-pixel verification failed')
        if embedded_image_hashes(p,after)!=embedded:raise ValueError('Embedded image content verification failed')
        if thumbnail_hash(p,after)!=thumbnail:raise ValueError('Embedded thumbnail content verification failed')
        if preview_image_hashes(p,after)!=previews:raise ValueError('Embedded preview content verification failed')
        if other_image is not None:
            if other_image['mode']=='malformed-absent':
                if after.get('ExifIFD:OtherImageLength')!=0:
                    raise ValueError('Malformed ExifIFD:OtherImageLength was not cleared')
                if jpeg_scan_hash(p)!=other_image['sha256']:
                    raise ValueError('Malformed ExifIFD:OtherImage content verification failed')
            elif other_image_hash(p,after)!=other_image:
                raise ValueError('ExifIFD:OtherImage content verification failed')
        for group,value in previews.items():
            if value.get('mode')=='incomplete':
                tag=group+':PreviewImageStart'
                delta=after[tag]-p.stat().st_size
                if delta not in (0,before[tag]-stat.st_size):
                    raise ValueError('Unexpected incomplete preview relocation: '+group)
        for tag,value in expected.items():
            actual=after.get(tag)
            if value is None:
                if actual not in (None,''):raise ValueError('Metadata deletion was not verified: '+tag)
            elif not gps_metadata.matches(actual,value):raise ValueError('Metadata read-back mismatch: '+tag)
        ignored=set(expected)|{'System:FileSize','System:FileModifyDate','System:FileAccessDate','System:FileInodeChangeDate','XMP-x:XMPToolkit','Photoshop:IPTCDigest','File:CurrentIPTCDigest','IPTC:CodedCharacterSet','XMP-xmpNote:HasExtendedXMP'}
        # ExifTool relocates intact MPF images when metadata grows or shrinks.
        # Only verified non-primary offsets may change; lengths and all other
        # MPF metadata remain subject to the ordinary preservation check.
        ignored.update(group+':MPImageStart' for group in embedded)
        ignored.update(group+':PreviewImageStart' for group in previews)
        if thumbnail is not None:ignored.add('IFD1:ThumbnailOffset')
        if other_image is not None:
            ignored.add('ExifIFD:OtherImageStart')
            if other_image['mode']=='malformed-absent':ignored.update(('ExifIFD:OtherImageLength','ExifIFD:OtherImage'))
        for tag,value in before.items():
            if tag not in ignored and not tag.startswith(('ExifTool:','Composite:')) and after.get(tag)!=value:
                raise ValueError('Unrelated metadata changed: '+tag)
        with temporarily_writable(p,stat.st_mode):os.utime(p,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        if maker_repair is not None:record['repairedMakerNotesOffsets']=dict(offset=maker_repair['offset'],**maker_repair['snapshot'])
        if sanyo_repair is not None:record['repairedSanyoThumbnail']=True
        malformed=[group for group,value in embedded.items() if value.get('mode')=='preserved-malformed-mpf']
        record.update(status='applied',verifiedPixelIdentical=pixels['mode']=='pixels',verifiedEncodedImageIdentical=pixels['mode']=='preserved-truncated-jpeg',imageVerification=pixels['mode'],verifiedEmbeddedImages=len(embedded)-len(malformed),preservedMalformedMPF=malformed,verifiedPreviewImages=sum(v.get('mode')!='incomplete' for v in previews.values()),preservedIncompletePreviews=[g for g,v in previews.items() if v.get('mode')=='incomplete'],preservedMalformedOtherImage=bool(other_image and other_image['mode']=='malformed-absent'),verifiedThumbnail=thumbnail is not None and thumbnail[0]>0,verifiedThumbnailBytes=thumbnail[0] if thumbnail is not None else None);log()
        return {'id':ident,'backup':str(backup),'changed':True,'values':values}
    except Exception as original_error:
        try:
            unchanged=not write_attempted or p.exists() and hashlib.sha256(p.read_bytes()).hexdigest()==digest
            if not unchanged:
                with temporarily_writable(p,stat.st_mode):
                    shutil.copyfile(backup,p);os.utime(p,ns=(stat.st_atime_ns,stat.st_mtime_ns))
                if hashlib.sha256(p.read_bytes()).hexdigest()!=digest:raise ValueError('Restored backup hash mismatch')
            record.update(status='failed_original_unchanged' if unchanged else 'rolled_back',error=str(original_error));log()
        except Exception as rollback_error:
            record.update(status='rollback_failed',error=str(original_error),rollbackError=str(rollback_error));log()
            raise RuntimeError('Photo edit failed: '+str(original_error)+'. Could not restore automatically: '+str(rollback_error)+'. Original backup retained at '+str(backup)) from original_error
        raise
