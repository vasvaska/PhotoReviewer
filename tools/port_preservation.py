"""Copy the verified legacy writers without importing or running the legacy app.

Run only when deliberately refreshing preservation code. The generated modules
have no dependency on a legacy database, fixed drive, or running web server.
"""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEGACY = ROOT.parent / '_PhotoRecovery_2026-11-14' / 'review_app'
DEST = ROOT / 'photoreview' / 'preservation'
DEST.mkdir(exist_ok=True)
(DEST / '__init__.py').write_text('"""Verified legacy preservation algorithms; no import-time file operations."""\n', encoding='utf-8')
for name in ('gps_metadata', 'photo_access', 'sanyo_metadata', 'pentax_metadata', 'video_metadata'):
    source = (LEGACY / (name + '.py')).read_text(encoding='utf-8-sig')
    source = source.replace('from photo_access import ', 'from .photo_access import ')
    source = source.replace('import gps_metadata', 'from . import gps_metadata')
    if name == 'video_metadata':
        source = source.replace("executable=shutil.which('ffprobe')", "executable=runtime.executable('ffprobe')")
        source = 'from .. import runtime\n' + source
        source = source.replace('digest=fingerprint(backup)', "digest=fingerprint(backup)\n    if digest != item.get('expected_sha', digest):raise ValueError('Source changed while creating its backup')")
    (DEST / (name + '.py')).write_text(source, encoding='utf-8')

source = (LEGACY / 'server.py').read_text(encoding='utf-8-sig')
tree = ast.parse(source)
names = {'pixel_hash', 'image_content_snapshot', 'jpeg_preservation_hash', 'embedded_image_hashes',
         'thumbnail_hash', 'thumbnail_crosses_exif_segment', 'misplaced_pentax_preview',
         'preview_image_hashes', 'metadata_args', 'apply_one'}
header = '''"""Image preservation and verified writes, extracted without legacy startup code."""
import collections, datetime as dt, hashlib, io, json, os, re, secrets, shutil
from pathlib import Path
from PIL import Image, ImageOps
from . import gps_metadata, sanyo_metadata, pentax_metadata, video_metadata
from .photo_access import temporarily_writable
from ..runtime import run_exif, exif_read
'''
pieces = [ast.get_source_segment(source, node).replace("digest=hashlib.sha256(backup.read_bytes()).hexdigest()", "digest=hashlib.sha256(backup.read_bytes()).hexdigest()\n    if digest != item.get('expected_sha', digest):raise ValueError('Source changed while creating its backup')") for node in tree.body
          if isinstance(node, ast.FunctionDef) and node.name in names]
(DEST / 'image_writer.py').write_text(header + '\n\n'.join(pieces) + '\n', encoding='utf-8')
source = (LEGACY / 'video_support.py').read_text(encoding='utf-8-sig')
tree = ast.parse(source)
pieces = [ast.get_source_segment(source, node) for node in tree.body
          if isinstance(node, ast.FunctionDef) and node.name in {'_capture', '_number', 'item_from_metadata', 'is_video'}]
pieces = [piece.replace('            if not 1900<=date.year<=2100:continue\n', '') for piece in pieces]
header = '''"""Video metadata interpretation, shared with the verified video writer."""
import datetime as dt, math, re
from pathlib import Path
from . import video_metadata
EXTENSIONS = {'.mpg','.mpeg','.avi','.mov','.3gp','.3g2','.mp4','.m4v','.mkv','.webm'}
'''
(DEST / 'video_support.py').write_text(header + '\n\n'.join(pieces) + '\n', encoding='utf-8')

# Local offline assets; do not depend on the legacy server at runtime.
import shutil
shutil.copytree(LEGACY / 'vendor', ROOT / 'photoreview' / 'web' / 'vendor', dirs_exist_ok=True)
print('Ported preservation modules and offline map assets')
