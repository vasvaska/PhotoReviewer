"""Preserve Optio WP MakerNotes whose referenced JPEG preview is absent."""
import hashlib
import io
import struct
from PIL import Image


def missing_preview_snapshot(path, metadata, run_exif, encoded_hash):
    if (metadata.get('IFD0:Make') != 'PENTAX Corporation'
            or metadata.get('IFD0:Model') != 'PENTAX Optio WP'
            or metadata.get('Pentax:PreviewImageSize') != '640 480'):
        return None
    data = path.read_bytes()
    start = metadata.get('Pentax:PreviewImageStart')
    length = metadata.get('Pentax:PreviewImageLength')
    if type(start) is not int or type(length) is not int or start < 0 or length <= 0:
        raise ValueError('Invalid missing Pentax preview bounds')
    if start > len(data) or data[start:start + 2] == b'\xff\xd8':
        raise ValueError('Pentax preview requires ordinary verification')
    # The referenced preview is absent: make sure no embedded JPEG
    # candidate is actually a 640x480 preview stored somewhere else.
    position = data.find(b'\xff\xd8\xff', 2)
    while position >= 0:
        try:
            with Image.open(io.BytesIO(data[position:])) as image:
                if image.size == (640, 480):
                    raise ValueError('A Pentax preview candidate must be verified')
        except (OSError, SyntaxError):
            raise ValueError('Unverifiable embedded Pentax JPEG candidate')
        position = data.find(b'\xff\xd8\xff', position + 3)
    with Image.open(path) as image:
        note = image.getexif().get_ifd(34665).get(37500)
    if not isinstance(note, bytes) or not note.startswith(b'AOC\x00II') or data.count(note) != 1:
        raise ValueError('Unsupported missing Pentax preview layout')
    count = int.from_bytes(note[6:8], 'little')
    end = 8 + count * 12 + 4
    if end > len(note) or note[end - 4:end] != b'\x00\x00\x00\x00':
        raise ValueError('Unsupported Pentax MakerNotes directory')
    entries = {}
    digest = hashlib.sha256(note[:8])
    for offset in range(8, end - 4, 12):
        entry = note[offset:offset + 12]
        tag, kind, count, value = struct.unpack('<HHII', entry)
        if tag in entries:
            raise ValueError('Duplicate Pentax MakerNotes entry')
        entries[tag] = (kind, count, value)
        if tag in (4, 1022):
            # Preview offset and DataDump offset are relocatable pointers.
            digest.update(entry[:8])
            continue
        size = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}.get(kind, 0) * count
        if not 0 < size <= 4:
            raise ValueError('Unsupported Pentax MakerNotes payload')
        digest.update(entry)
    if (entries.get(3) != (4, 1, length) or entries.get(4, ())[:2] != (4, 1)
            or entries.get(1022, ())[:2] != (7, 734)):
        raise ValueError('Unsupported Pentax preview or DataDump entry')
    proc = run_exif(['-b', '-Pentax:DataDump', str(path)])
    dump = proc.stdout
    if proc.returncode or len(dump) != 734:
        raise ValueError('Cannot verify binary Pentax DataDump')
    # Everything after the directory must be the DataDump payload (or a
    # prefix of it); nothing else may hide in the MakerNotes block.
    if (note[end:] != dump[:len(note) - end]
            or len(note) - end > len(dump)):
        raise ValueError('Unaccounted Pentax MakerNotes bytes')
    digest.update(dump)
    return dict(mode='incomplete', length=length, sha256=encoded_hash(path, require_mpf=False),
                cameraNotes=digest.hexdigest())
