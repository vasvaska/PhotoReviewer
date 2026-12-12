"""GIF metadata editing via embedded XMP with .gif.xmp sidecar fallback."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil

from PIL import Image, ImageSequence

from . import gps_metadata, video_metadata, video_support
from .photo_access import temporarily_writable
from ..project import is_link


def gif_frames_snapshot(path):
    """Capture decoded frames, sizes, modes, timing, disposal, transparency, and loop count."""
    with Image.open(path) as image:
        if image.format != 'GIF':
            raise ValueError('Not a GIF image')
        loop = image.info.get('loop')
        frames = []
        for frame in ImageSequence.Iterator(image):
            frame.load()
            frames.append((
                frame.size,
                frame.mode,
                frame.info.get('duration'),
                getattr(frame, 'disposal_method', None),
                frame.info.get('transparency'),
                hashlib.sha256(frame.tobytes()).hexdigest(),
            ))
        return loop, len(frames), tuple(frames)


def gif_preservation_hash(path):
    """Hash all GIF headers, image descriptors, LZW data, timing/loop extensions, and trailer.

    Only the 1-byte version digit ('7'/'9' in GIF87a/GIF89a) and any editable
    'XMP DataXMP' Application Extension block are excluded.
    """
    data = path.read_bytes()
    if len(data) < 13 or data[:3] != b'GIF' or data[3:6] not in (b'87a', b'89a'):
        raise ValueError('Unsupported or corrupt GIF header')
    digest = hashlib.sha256(data[:3] + data[4:6])
    packed = data[10]
    gct_len = 3 * (1 << ((packed & 0x07) + 1)) if packed & 0x80 else 0
    pos = 13 + gct_len
    if pos > len(data):
        raise ValueError('Truncated GIF global color table')
    digest.update(data[6:pos])

    while pos < len(data):
        introducer = data[pos]
        if introducer == 0x3B:
            digest.update(data[pos:])
            return digest.hexdigest()
        if introducer == 0x2C:
            if pos + 10 > len(data):
                raise ValueError('Truncated GIF image descriptor')
            img_packed = data[pos + 9]
            lct_len = 3 * (1 << ((img_packed & 0x07) + 1)) if img_packed & 0x80 else 0
            sub_pos = pos + 10 + lct_len + 1
            if sub_pos > len(data):
                raise ValueError('Truncated GIF image data')
            while sub_pos < len(data):
                size = data[sub_pos]
                sub_pos += 1
                if size == 0:
                    break
                sub_pos += size
                if sub_pos > len(data):
                    raise ValueError('Truncated GIF image sub-block')
            digest.update(data[pos:sub_pos])
            pos = sub_pos
        elif introducer == 0x21:
            if pos + 2 >= len(data):
                raise ValueError('Truncated GIF extension block')
            label = data[pos + 1]
            sub_pos = pos + 2
            while sub_pos < len(data):
                size = data[sub_pos]
                sub_pos += 1
                if size == 0:
                    break
                sub_pos += size
                if sub_pos > len(data):
                    raise ValueError('Truncated GIF extension sub-block')
            is_xmp = (
                label == 0xFF
                and pos + 14 <= sub_pos
                and data[pos + 2] == 11
                and data[pos + 3:pos + 14] == b'XMP DataXMP'
            )
            if not is_xmp:
                digest.update(data[pos:sub_pos])
            pos = sub_pos
        else:
            raise ValueError('Unsupported or corrupt GIF block')
    raise ValueError('Missing GIF trailer')


def _xmp_args(values, changed_fields, prior):
    args = []
    expected = {}
    if 'date' in changed_fields or 'time' in changed_fields:
        if values['date'] and values['time']:
            value = values['date'].replace('-', ':') + ' ' + values['time']
            args += ['-XMP-exif:DateTimeOriginal=' + value]
            expected['XMP-exif:DateTimeOriginal'] = value
            if prior.get('XMP-photoshop:DateCreated'):
                args += ['-XMP-photoshop:DateCreated=' + value]
                expected['XMP-photoshop:DateCreated'] = value
        elif values['date']:
            args += ['-XMP-exif:DateTimeOriginal=', '-XMP-photoshop:DateCreated=' + values['date']]
            expected['XMP-exif:DateTimeOriginal'] = None
            expected['XMP-photoshop:DateCreated'] = values['date'].replace('-', ':')
        else:
            args += ['-XMP-exif:DateTimeOriginal=', '-XMP-photoshop:DateCreated=']
            expected['XMP-exif:DateTimeOriginal'] = None
            expected['XMP-photoshop:DateCreated'] = None
    if 'city' in changed_fields:
        args.append('-XMP-photoshop:City=' + values['city'])
        expected['XMP-photoshop:City'] = values['city'] or None
    if 'country' in changed_fields:
        args.append('-XMP-photoshop:Country=' + values['country'])
        expected['XMP-photoshop:Country'] = values['country'] or None
    if changed_fields.intersection(gps_metadata.FIELDS):
        gps_args, gps_expected = gps_metadata.arguments(values)
        args += [a for a in gps_args if a.startswith('-XMP-exif:')]
        expected.update({k: v for k, v in gps_expected.items() if k.startswith('XMP-exif:')})
    return args, expected


def _verify_expected(after, expected):
    for tag, value in expected.items():
        actual = after.get(tag)
        if value is None:
            if actual not in (None, ''):
                raise ValueError('Metadata deletion was not verified: ' + tag)
        elif not gps_metadata.matches(actual, value):
            raise ValueError('Metadata read-back mismatch: ' + tag)


def _verify_effective(values, changed_fields, metadata):
    day, clock = video_support._capture(metadata)
    try:
        coords = gps_metadata.coordinates({'gps': metadata})
    except (TypeError, ValueError):
        coords = dict.fromkeys(gps_metadata.FIELDS, '')
    actual = {'date': day, 'time': clock,
              'city': str(metadata.get('XMP-photoshop:City', '')),
              'country': str(metadata.get('XMP-photoshop:Country', '')), **coords}
    for field in changed_fields:
        if field in gps_metadata.FIELDS:
            if not values[field]:
                if actual[field]:
                    raise ValueError('GPS coordinate removal was not verified')
            elif not gps_metadata.matches(actual[field], float(values[field])):
                raise ValueError('Effective GIF GPS read-back mismatch')
        elif actual[field] != values[field]:
            raise ValueError('Effective GIF metadata read-back mismatch: ' + field)


def _sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def apply_one(ctx, ident, review):
    item = ctx.LIBRARY[ident]
    p = Path(item['path']).resolve()
    if not p.is_relative_to(ctx.DRIVE) or p.is_relative_to(ctx.RECOVERY) or not p.is_file():
        raise ValueError('GIF is no longer in its original location')
    base = {**{k: item[k] for k in ('date', 'time', 'city', 'country')}, **gps_metadata.coordinates(item)}
    values = {**base, **{k: v for k, v in json.loads(review['changes']).items() if k in base}}
    previous = {**base, **(json.loads(review['applied_values']) if review['applied_values'] else item['baseline'])}
    changed_fields = {k for k in values if values[k] != previous.get(k, '')}
    if not changed_fields:
        return {'id': ident, 'backup': None, 'changed': False, 'values': values}
    if item['error']:
        raise ValueError('Unreadable/empty images cannot be edited safely')
    companion = Path(str(p) + '.xmp')
    if companion.is_symlink() or companion.exists() and is_link(companion):
        raise ValueError('GIF metadata companion must not be a link')

    before = ctx.exif_read(p)
    before_sidecar = ctx.exif_read(companion) if companion.is_file() else {}
    prior = {**before, **before_sidecar}
    args, expected = _xmp_args(values, changed_fields, prior)
    if not args:
        return {'id': ident, 'backup': None, 'changed': False, 'values': values}

    stat = p.stat()
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3)
    backup = ctx.APP / 'originals' / stamp / p.relative_to(ctx.DRIVE)
    backup.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, backup)
    digest = _sha256(backup)
    if digest != item.get('expected_sha', digest):
        raise ValueError('Source changed while creating its backup; no metadata was written')

    sidecar_stat = companion.stat() if companion.is_file() else None
    record = dict(
        id=ident, path=str(p), backup=str(backup), sha256=digest, values=values,
        status='backed_up', timestamp=ctx.now(), mediaType='gif',
        originalReadOnly=not bool(stat.st_mode & 0o200),
        sidecar=dict(path=str(companion), existed=companion.is_file(), backup=None),
    )
    if companion.is_file():
        sidecar_backup = Path(str(backup) + '.xmp')
        shutil.copy2(companion, sidecar_backup)
        record['sidecar'].update(backup=str(sidecar_backup), sha256=_sha256(sidecar_backup))

    journal = ctx.APP / 'apply_journal.jsonl'
    def log():
        with journal.open('a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
            f.flush()
            os.fsync(f.fileno())
    log()

    def restore_gif():
        if _sha256(p) != digest:
            with temporarily_writable(p, stat.st_mode):
                shutil.copyfile(backup, p)
        with temporarily_writable(p, stat.st_mode):
            os.utime(p, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        if _sha256(p) != digest:
            raise ValueError('Restored GIF backup hash mismatch')

    storage = 'sidecar' if companion.is_file() else 'embedded'
    embedded_error = None
    if storage == 'embedded':
        try:
            frames_before = gif_frames_snapshot(p)
            stream_before = gif_preservation_hash(p)
            with temporarily_writable(p, stat.st_mode):
                try:
                    with p.open('r+b'):
                        pass
                except PermissionError as exc:
                    raise PermissionError('Cannot write this GIF. Close other programs using it and check file access: ' + str(p)) from exc
                proc = ctx.run_exif(['-overwrite_original_in_place', '-P', *args, str(p)])
            if proc.returncode:
                raise ValueError(proc.stderr.decode('utf-8', errors='replace')[-800:])
            if gif_frames_snapshot(p) != frames_before:
                raise ValueError('GIF frame, timing, transparency, or loop verification failed')
            if gif_preservation_hash(p) != stream_before:
                raise ValueError('GIF binary stream verification failed')
            after = ctx.exif_read(p)
            _verify_expected(after, expected)
            _verify_effective(values, changed_fields, after)
            ignored = set(expected) | {'System:FileSize', 'System:FileModifyDate', 'System:FileAccessDate',
                                       'System:FileInodeChangeDate', 'XMP-x:XMPToolkit', 'XMP-xmpNote:HasExtendedXMP'}
            # ExifTool upgrades GIF87a files to GIF89a when it adds the XMP
            # Application Extension; the version digit is excluded from the
            # stream hash above, so accept exactly that header change here.
            if before.get('GIF:GIFVersion') == '87a' and after.get('GIF:GIFVersion') == '89a':
                ignored.add('GIF:GIFVersion')
            for tag, value in before.items():
                if tag not in ignored and not tag.startswith(('ExifTool:', 'Composite:', 'System:')) and after.get(tag) != value:
                    raise ValueError('Unrelated metadata changed: ' + tag)
            with temporarily_writable(p, stat.st_mode):
                os.utime(p, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            record.update(
                status='applied', metadataStorage='embedded',
                verifiedGifFrames=frames_before[1], verifiedGifLoop=frames_before[0],
                verifiedGifStreamSha256=stream_before, afterSha256=_sha256(p),
            )
            log()
            return {'id': ident, 'backup': str(backup), 'changed': True, 'values': values, 'metadataStorage': 'embedded'}
        except Exception as exc:
            embedded_error = str(exc)
            try:
                restore_gif()
            except Exception as rollback_error:
                record.update(status='rollback_failed', error=embedded_error, rollbackError=str(rollback_error))
                log()
                raise RuntimeError('GIF edit failed: ' + embedded_error + '. Could not restore automatically: ' + str(rollback_error) + '. Original backup retained at ' + str(backup)) from exc
            storage = 'sidecar'

    # Embedded XMP was unavailable or failed verification: write a .gif.xmp companion.
    try:
        packet = video_metadata._edit_packet(ctx, companion.read_bytes() if companion.is_file() else b'', args)
        temporary = companion.with_name(companion.name + '.' + secrets.token_hex(4) + '.tmp')
        try:
            temporary.write_bytes(packet)
            if companion.exists():
                with temporarily_writable(companion):
                    os.replace(temporary, companion)
            else:
                os.replace(temporary, companion)
        finally:
            temporary.unlink(missing_ok=True)
        if _sha256(p) != digest:
            raise ValueError('The GIF changed during its companion metadata write')
        after = ctx.exif_read(companion)
        _verify_expected(after, expected)
        _verify_effective(values, changed_fields, {**before, **after})
        allowed = set(expected) | {'System:FileSize', 'System:FileModifyDate', 'System:FileAccessDate',
                                   'System:FileInodeChangeDate', 'XMP-x:XMPToolkit', 'XMP-xmpNote:HasExtendedXMP'}
        # Existing companion fields that the reviewer did not touch must
        # survive the rewrite unchanged.
        for tag, value in before_sidecar.items():
            if tag not in allowed and not tag.startswith(('ExifTool:', 'Composite:', 'System:')) and after.get(tag) != value:
                raise ValueError('Unrelated GIF companion metadata changed: ' + tag)
        record['sidecar']['afterSha256'] = _sha256(companion)
        record.update(
            status='applied', metadataStorage='sidecar',
            embeddedFallbackReason=embedded_error, afterSha256=_sha256(p),
        )
        log()
        return {'id': ident, 'backup': str(backup), 'changed': True, 'values': values,
                'metadataStorage': 'sidecar', 'sidecar': str(companion)}
    except Exception as original_error:
        try:
            restore_gif()
            if record['sidecar']['existed']:
                with temporarily_writable(companion):
                    shutil.copyfile(record['sidecar']['backup'], companion)
                if sidecar_stat:
                    os.chmod(companion, sidecar_stat.st_mode)
                if _sha256(companion) != record['sidecar']['sha256']:
                    raise ValueError('Companion rollback hash mismatch')
            else:
                companion.unlink(missing_ok=True)
            record.update(status='rolled_back', error=str(original_error), embeddedFallbackReason=embedded_error)
            log()
        except Exception as rollback_error:
            record.update(status='rollback_failed', error=str(original_error), rollbackError=str(rollback_error))
            log()
            raise RuntimeError('GIF edit failed: ' + str(original_error) + '. Could not restore automatically: ' + str(rollback_error) + '. Original backup retained at ' + str(backup)) from original_error
        raise
