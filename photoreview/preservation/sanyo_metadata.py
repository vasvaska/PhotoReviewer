"""Guard the Sanyo S7's nonexistent thumbnail entry during metadata writes."""
import hashlib
import struct
from PIL import Image

_WARNING = '[minor] Bad offset for MakerNotes SanyoThumbnail'
_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def _records(path):
    data = path.read_bytes()
    with Image.open(path) as image:
        note = image.getexif().get_ifd(34665).get(37500)
    if not isinstance(note, bytes) or not note.startswith(b'SANYO\x00\x01\x00'):
        raise ValueError('Unsupported Sanyo MakerNotes layout')
    if data.count(note) != 1:
        raise ValueError('Ambiguous Sanyo MakerNotes location')
    note_start = data.index(note)

    position = 2
    if data[:2] != b'\xff\xd8':
        raise ValueError('Sanyo repair requires a JPEG')
    tiff_base = segment_end = None
    while position + 4 <= len(data) and data[position] == 0xFF:
        marker = data[position + 1]
        if marker in (0xDA, 0xD9):
            break
        length = int.from_bytes(data[position + 2:position + 4], 'big')
        if length < 2:
            break
        end = position + 2 + length
        if marker == 0xE1 and data[position + 4:position + 10] == b'Exif\x00\x00':
            if position + 10 <= note_start and note_start + len(note) <= end:
                tiff_base, segment_end = position + 10, end
                break
        position = end
    if tiff_base is None or data[tiff_base:tiff_base + 4] != b'II*\x00':
        raise ValueError('Unsupported Sanyo EXIF layout')
    count = int.from_bytes(note[8:10], 'little')
    directory_end = 10 + 12 * count + 4
    if directory_end > len(note) or note[directory_end - 4:directory_end] != b'\x00\x00\x00\x00':
        raise ValueError('Unsupported Sanyo MakerNotes directory')

    # SpecialMode (0x0200, LONG x3) always points just past the directory;
    # it reveals how far ExifTool's offset base is shifted for this camera.
    special = [note[i:i + 12] for i in range(10, 10 + 12 * count, 12)
               if note[i:i + 8] == bytes.fromhex('0002040003000000')]
    if len(special) != 1:
        raise ValueError('Unsupported Sanyo SpecialMode entry')
    base_shift = note_start + directory_end - tiff_base - int.from_bytes(special[0][8:12], 'little')
    records = {}
    seen = set()
    bad_thumbnail = False
    for index in range(count):
        entry = note[10 + index * 12:22 + index * 12]
        tag, kind, size = struct.unpack('<HHI', entry[:8])
        if tag in seen or kind not in _SIZES or not size:
            raise ValueError('Unsupported Sanyo MakerNotes entry')
        seen.add(tag)
        length = _SIZES[kind] * size
        if length <= 4:
            value = entry[8:8 + length]
        else:
            start = tiff_base + int.from_bytes(entry[8:12], 'little') + base_shift
            if tag == 0x0100:
                # SanyoThumbnail: the S7 writes a pointer to a preview that
                # was never stored. Accept only that exact known record.
                if kind != 7 or size != 10313 or start + length <= segment_end:
                    raise ValueError('Sanyo thumbnail is not the known absent record')
                bad_thumbnail = True
                continue
            if start < note_start + directory_end or start + length > note_start + len(note):
                raise ValueError('Sanyo MakerNotes payload is outside its block')
            value = data[start:start + length]
        records[tag] = (kind, size, hashlib.sha256(value).hexdigest())
    return bad_thumbnail, records


def repair_snapshot(path, metadata):
    if (metadata.get('ExifTool:Warning') != _WARNING
            or metadata.get('IFD0:Make') != 'SANYO Electric Co.,Ltd.'
            or metadata.get('IFD0:Model') != 'S7'):
        return None
    bad_thumbnail, records = _records(path)
    if not bad_thumbnail:
        raise ValueError('Missing malformed Sanyo thumbnail record')
    return records


def verify_repair(path, expected):
    bad_thumbnail, records = _records(path)
    if bad_thumbnail or records != expected:
        raise ValueError('Sanyo MakerNotes content verification failed')
