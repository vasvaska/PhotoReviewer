"""Repair diagnosed MakerNotes bases while verifying every decoded/private tag."""
import hashlib
import json
import re

from ..runtime import run_exif

def read(path, flags=(), maker_only=False):
    args=[*flags, '-j', '-G1', '-s', '-n', '-struct']
    if maker_only:
        # Include unknown tags and binary payloads, not just human-facing fields.
        args += ['-u', '-U', '-b', '-MakerNotes:all']
    result=run_exif([*args, str(path)])
    if result.returncode:
        raise ValueError(result.stderr.decode('utf8', errors='replace')[-800:])
    data=json.loads(result.stdout)[0]
    if 'ExifTool:Error' in data:
        raise ValueError(str(data['ExifTool:Error']))
    return {k:v for k,v in data.items() if k!='SourceFile'}

def snapshot(path, flags=()):
    data=read(path, flags, maker_only=True)
    data={k:v for k,v in data.items() if not k.startswith('ExifTool:')}
    if not data:
        raise ValueError('Cannot verify the camera MakerNotes before correcting offsets')
    encoded=json.dumps(data, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode('ascii')
    return dict(tags=len(data), sha256=hashlib.sha256(encoded).hexdigest())

def prepare(path, metadata):
    warning=str(metadata.get('ExifTool:Warning', ''))
    match=re.search(r'\[minor\] Possibly incorrect maker notes offsets \(fix by (-?\d+)\?\)', warning)
    if not match:
        return None
    offset=int(match[1])
    if not offset or abs(offset)>path.stat().st_size:
        raise ValueError('Cannot safely correct the diagnosed MakerNotes offset')
    flag='-F'+str(offset)
    corrected=read(path, [flag])
    if 'Possibly incorrect maker notes offsets' in str(corrected.get('ExifTool:Warning', '')):
        raise ValueError('MakerNotes offset correction could not be validated')
    return dict(offset=offset, flag=flag, metadata=corrected, snapshot=snapshot(path, [flag]))

def verify(path, repair):
    if snapshot(path)!=repair['snapshot']:
        raise ValueError('Camera MakerNotes verification failed after offset correction')




